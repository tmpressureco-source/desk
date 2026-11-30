"""Auditor, agent 2 of 5. Eight layers in order. One red layer and the coin is dead."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from agents.common import age_min, now_iso, setup_agent_log
from bus import Bus
from config import Config
from db import DB
from fields import bundled_group_size, extract_mint_info, lp_locked_pct, market_for_pool
from sources import RateLimit, SourceError, Sources, amount_of_parsed_account, delegate_of_parsed_account

log = setup_agent_log("auditor")

LAYER_NAMES = {
    1: "Mint authority",
    2: "Freeze authority",
    3: "Dev wallet",
    4: "Top 10 holders",
    5: "Liquidity",
    6: "Pool age",
    7: "Bundled wallets",
    8: "Delegations",
}


class Auditor:
    name = "auditor"
    layer8_down = False

    def __init__(self, db: DB, cfg: Config, bus: Bus, sources: Sources):
        self.db = db
        self.cfg = cfg
        self.bus = bus
        self.sources = sources
        self.running = False

    async def run(self):
        self.running = True
        while self.running:
            try:
                item = await asyncio.wait_for(self.bus.auditor.get(), timeout=15)
            except asyncio.TimeoutError:
                self.db.heartbeat(self.name)
                continue
            except asyncio.CancelledError:
                raise
            try:
                await self.audit(item)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("audit failed %s", (item or {}).get("mint"))
            self.db.heartbeat(self.name)

    async def audit(self, scan: dict, *, mint_info: dict | None = None, report: dict | None = None, graph=None) -> dict:
        """Run 8 layers. Optional injected mint_info/report/graph for tests."""
        mint = scan["mint"]
        if self.db.rejected_audit_tonight(mint):
            log.info("%s already rejected tonight, skip", mint)
            return {"mint": mint, "passed": False, "reason": "already rejected"}
        if not self.cfg.get("auditor.enabled"):
            return {"mint": mint, "passed": False, "reason": "auditor disabled"}

        ts = now_iso()
        layers = []
        failed_at = None
        reason = None
        holders = None
        retries = int(self.cfg.get("auditor.retries"))

        async def retry(fn):
            last = None
            for i in range(max(1, retries)):
                try:
                    return await fn()
                except RateLimit:
                    raise
                except Exception as e:
                    last = e
                    if i + 1 < retries:
                        await asyncio.sleep(2)
            raise last or SourceError("retry failed")

        # Fetch shared sources once (unless injected).
        if mint_info is None:
            try:
                raw = await retry(lambda: self.sources.get_account_info(mint))
                mint_info = extract_mint_info(raw) if raw else {}
            except Exception as e:
                mint_info = {"_error": str(e)}
        if report is None:
            try:
                report = await retry(lambda: self.sources.rug_report(mint))
            except Exception:
                report = None
        if graph is None:
            try:
                graph = await retry(lambda: self.sources.rug_graph(mint))
            except Exception:
                graph = None

        coin = self.db.coin(mint) or {}
        pool = scan.get("pool") or coin.get("pool")
        migrated_at = scan.get("migratedAt") or coin.get("migrated_at")
        scan_liq = scan.get("liquidityUsd")

        async def layer(n, source, factory):
            nonlocal failed_at, reason
            name = LAYER_NAMES[n]
            if failed_at is not None:
                entry = {"n": n, "name": name, "pass": None, "value": "not checked", "source": source, "ms": 0}
                layers.append(entry)
                await self.bus.emit({"type": "audit_layer", "mint": mint, "layer": entry})
                return
            t0 = datetime.now(timezone.utc)
            try:
                ok, value = await factory()
            except Exception:
                ok, value = False, f"no data: {name.lower()}"
            ms = int((datetime.now(timezone.utc) - t0).total_seconds() * 1000)
            entry = {"n": n, "name": name, "pass": bool(ok), "value": value, "source": source, "ms": ms}
            layers.append(entry)
            await self.bus.emit({"type": "audit_layer", "mint": mint, "layer": entry})
            if not ok:
                failed_at = n
                reason = value
            log.info("%s layer %s %s %s %sms", mint, n, "ok" if ok else "RED", value, ms)

        # 1 Mint authority
        async def l1():
            if not mint_info or mint_info.get("_error"):
                return False, "no data: mint authority"
            auth = mint_info.get("mintAuthority")
            if auth in (None, "", "null"):
                return True, "Revoked"
            return False, "mint not revoked"

        # 2 Freeze authority
        async def l2():
            if not mint_info or mint_info.get("_error"):
                return False, "no data: freeze authority"
            auth = mint_info.get("freezeAuthority")
            if auth in (None, "", "null"):
                return True, "Revoked"
            return False, "freeze not revoked"

        # 3 Dev wallet
        async def l3():
            supply_raw = mint_info.get("supply")
            try:
                supply = int(supply_raw) if supply_raw is not None else 0
            except (TypeError, ValueError):
                supply = 0
            if supply <= 0:
                # try RPC supply
                try:
                    s = await self.sources.get_token_supply(mint)
                    supply = int((s or {}).get("amount") or 0)
                except Exception:
                    supply = 0
            if supply <= 0:
                return False, "no supply"
            creator = coin.get("creator") or (report or {}).get("creator")
            if not creator:
                return False, "no data: dev"
            max_dev = float(self.cfg.get("auditor.max_dev_pct"))
            try:
                accts = await self.sources.get_token_accounts_by_owner(creator, mint)
                bal = 0
                for a in accts:
                    try:
                        bal += int(a["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"] or 0)
                    except Exception:
                        continue
            except Exception:
                return False, "no data: dev"
            pct = 100.0 * bal / supply
            at_mig = coin.get("creator_balance_at_migration")
            sold = at_mig is not None and pct < float(at_mig) - 1e-9
            if sold:
                return False, "dev sold"
            if pct >= max_dev:
                return False, f"dev holds {pct:.0f}%"
            sold_bit = "sold 0" if at_mig is None or abs(pct - float(at_mig)) < 0.05 or pct >= float(at_mig) - 1e-9 else "sold"
            return True, f"{pct:.1f}% · {sold_bit}"

        # 4 Top 10
        async def l4():
            max_top = float(self.cfg.get("auditor.max_top10_pct"))
            # Prefer a fresh RPC top-10, same exclusion as Scanner.
            try:
                from sources import PUMP_CURVE_PROGRAM

                supply_info = await self.sources.get_token_supply(mint)
                raw_supply = int((supply_info or {}).get("amount") or 0)
                if raw_supply <= 0:
                    return False, "no supply"
                largest = await self.sources.get_token_largest(mint)
                held = []
                for item in largest:
                    addr = item.get("address")
                    amt = int(item.get("amount") or 0)
                    if not addr or amt <= 0:
                        continue
                    info = await self.sources.get_account_info(addr)
                    owner = None
                    if info:
                        try:
                            owner = info["result"]["value"]["data"]["parsed"]["info"]["owner"]
                        except Exception:
                            owner = None
                    if owner and pool and owner == pool:
                        continue
                    if owner == PUMP_CURVE_PROGRAM:
                        continue
                    held.append(amt)
                held.sort(reverse=True)
                pct = 100.0 * sum(held[:10]) / raw_supply
            except Exception:
                return False, "no data: top 10 holders"
            if pct >= max_top:
                return False, f"top 10 hold {pct:.0f}%"
            return True, f"{pct:.1f}%"

        # 5 Liquidity — match market.pubkey to Scanner pool (DexScreener pairAddress).
        # Locked % is markets[].lp.lpLockedPct. There is no burned-percent key.
        async def l5():
            if not report:
                return False, "no data: liquidity"
            if not pool:
                return False, "no data: liquidity"
            pct = lp_locked_pct(report, pool)
            if pct is None:
                return False, "no data: liquidity"
            need = float(self.cfg.get("auditor.min_lp_locked_pct"))
            if float(pct) < need:
                return False, "liquidity unlocked"
            # liquidity not down > 50% since Scanner
            try:
                # totalMarketLiquidity or the matching market quote/base USD
                m = market_for_pool(report, pool)
                now_liq = None
                if m and isinstance(m.get("lp"), dict):
                    now_liq = m["lp"].get("lpLockedUSD") or m["lp"].get("quoteUSD")
                if now_liq is None:
                    now_liq = report.get("totalMarketLiquidity")
                if scan_liq and now_liq is not None and float(scan_liq) > 0:
                    if float(now_liq) < float(scan_liq) * 0.5:
                        return False, "liquidity pulled"
            except Exception:
                pass
            # UI string: we do not invent a burned field. Report locked %.
            if float(pct) >= 99.5:
                return True, f"{pct:.0f}% locked"
            return True, f"{pct:g}% locked"

        # 6 Pool age
        async def l6():
            if not migrated_at:
                return False, "no data: pool age"
            mins = age_min(migrated_at)
            need = int(self.cfg.get("auditor.min_pool_age_min"))
            if mins < need:
                return False, "pool too young"
            return True, f"{mins}m"

        # 7 Bundled wallets — uses graph `links`, not `edges` (STEP 2 deviation).
        async def l7():
            size = bundled_group_size(graph)
            if size is None:
                return False, "no data: bundles"
            max_b = int(self.cfg.get("auditor.max_bundled"))
            if size >= max_b:
                return False, f"{size} bundled wallets"
            return True, "None" if size <= 1 else str(size)

        # 8 Delegations
        async def l8():
            nonlocal holders
            try:
                token, token2022 = await self.sources.get_program_accounts_for_mint(mint)
            except Exception as e:
                Auditor.layer8_down = True
                log.error("layer 8 down: %s", e)
                return False, "no data: delegations"
            Auditor.layer8_down = False
            accts = list(token) + list(token2022)
            holders = 0
            by_delegate = {}
            for acc in accts:
                amt = amount_of_parsed_account(acc)
                if amt > 0:
                    holders += 1
                d = delegate_of_parsed_account(acc)
                if d:
                    by_delegate[d] = by_delegate.get(d, 0) + 1
            cap = int(self.cfg.get("auditor.max_delegated_accounts"))
            if by_delegate:
                worst, n = max(by_delegate.items(), key=lambda kv: kv[1])
                if n > cap:
                    short = worst[:4] + "..." + worst[-3:] if len(worst) > 10 else worst
                    return False, f"{n} wallets → {short}"
            return True, "None"

        await layer(1, "rpc", l1)
        await layer(2, "rpc", l2)
        await layer(3, "rpc", l3)
        await layer(4, "rpc", l4)
        await layer(5, "rugcheck", l5)
        await layer(6, "rpc", l6)
        await layer(7, "rugcheck", l7)
        await layer(8, "rpc", l8)

        passed = failed_at is None
        layers_checked = failed_at or 8
        name = scan.get("name") or coin.get("name") or scan.get("symbol") or mint[:8]
        result = {
            "agent": "auditor",
            "mint": mint,
            "name": name,
            "symbol": scan.get("symbol") or coin.get("symbol"),
            "pool": pool,
            "ts": ts,
            "passed": passed,
            "layersChecked": layers_checked,
            "layers": layers,
            "holders": holders,
            "reason": reason,
            "bundled": bundled_group_size(graph) if graph is not None else None,
            "scan": scan,
        }
        self.db.add_audit(mint, ts, passed, layers_checked, reason, holders, layers, result)
        if passed:
            await self.bus.publish("analyst", result)
        else:
            self.db.add_activity(
                kind="audit_reject",
                mint=mint,
                name=name,
                agent="auditor",
                title=f"Rejected {name}",
                detail=f"Auditor · {reason} / Skipped",
            )
            # push_rejects is false: do not iMessage rejects.
        return result
