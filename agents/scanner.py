"""Scanner, agent 1 of 5. Counts and cuts PumpSwap graduates. Never judges quality."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone

from agents.common import age_min, fmt_liq, is_copycat, now_iso, setup_agent_log
from bus import Bus
from config import Config
from db import DB
from fields import extract_migration
from sources import PUMP_CURVE_PROGRAM, PUMPPORTAL_WS, RateLimit, SourceError, Sources

log = setup_agent_log("scanner")


class Scanner:
    name = "scanner"

    def __init__(self, db: DB, cfg: Config, bus: Bus, sources: Sources):
        self.db = db
        self.cfg = cfg
        self.bus = bus
        self.sources = sources
        self.running = False
        self._seen: set[str] = set()
        self._poll_task = None

    async def run(self):
        self.running = True
        backoff = 1
        silent_s = int(self.cfg.get("scanner.poll_s")) and 120
        while self.running:
            try:
                await self._session()
                backoff = 1
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("websocket error: %s", e)
                self.db.log_reconnect(self.name, str(e)[:300])
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def _session(self):
        log.info("connecting %s", PUMPPORTAL_WS)
        # aiohttp heartbeat pings keep the socket alive. Do not reconnect
        # just because the market is quiet (migrations can be minutes apart).
        async with self.sources.session.ws_connect(PUMPPORTAL_WS, heartbeat=30) as ws:
            await ws.send_json({"method": "subscribeMigration"})
            log.info("subscribed subscribeMigration")
            poll = asyncio.create_task(self._poll_loop())
            try:
                while self.running:
                    msg = await ws.receive()
                    from aiohttp import WSMsgType

                    if msg.type in (WSMsgType.CLOSED, WSMsgType.CLOSE, WSMsgType.ERROR):
                        raise ConnectionError(f"ws {msg.type}")
                    if msg.type != WSMsgType.TEXT:
                        continue
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(data, dict) and list(data.keys()) == ["message"]:
                        continue
                    if isinstance(data, dict) and data.get("txType") == "migrate" or (isinstance(data, dict) and data.get("mint")):
                        await self._on_migration(data)
            finally:
                poll.cancel()
                try:
                    await poll
                except asyncio.CancelledError:
                    pass

    async def _on_migration(self, raw: dict):
        mig = extract_migration(raw)
        mint = mig.get("mint")
        if not mint or mint in self._seen:
            return
        self._seen.add(mint)
        ts = now_iso()
        self.db.upsert_coin(mint, migrated_at=ts, chain="solana")
        self.db.waiting_enter(mint, ts)
        # Creator is not in the PumpPortal message. Try RugCheck once.
        try:
            report = await self.sources.rug_report(mint)
        except Exception as e:
            log.info("rugcheck creator lookup failed %s: %s", mint[:8], e)
            report = None
        creator = (report or {}).get("creator") if report else None
        creator_bal = None
        if creator:
            creator_bal = await self._creator_balance_pct(creator, mint)
        self.db.upsert_coin(
            mint,
            creator=creator,
            creator_balance_at_migration=creator_bal,
        )
        log.info("waiting %s creator=%s bal=%s", mint, creator, creator_bal)
        self.db.heartbeat(self.name)

    async def _creator_balance_pct(self, creator: str, mint: str) -> float | None:
        try:
            supply = await self.sources.get_token_supply(mint)
            if not supply:
                return None
            raw_supply = int(supply.get("amount") or 0)
            if raw_supply <= 0:
                return None
            accts = await self.sources.get_token_accounts_by_owner(creator, mint)
            bal = 0
            for a in accts:
                try:
                    amt = a["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]
                    bal += int(amt or 0)
                except Exception:
                    continue
            return 100.0 * bal / raw_supply
        except Exception as e:
            log.info("creator balance failed %s: %s", mint[:8], e)
            return None

    async def _poll_loop(self):
        interval = int(self.cfg.get("scanner.poll_s"))
        while self.running:
            try:
                await self.poll_once()
            except RateLimit as e:
                log.info("429 %s, wait %ss, keeping waiting room", e.source, e.retry_s)
                self.db.heartbeat(self.name)
                await asyncio.sleep(e.retry_s)
                continue
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("scanner poll failed")
            self.db.heartbeat(self.name)
            await asyncio.sleep(interval)

    async def poll_once(self):
        room = self.db.waiting_active()
        if not room:
            return
        mints = [r["mint"] for r in room]
        pairs = await self.sources.dex_tokens(mints)
        runners = self.db.runners_today(float(self.cfg.get("scanner.runner_h24_pct")))
        min_liq = float(self.cfg.get("scanner.min_liquidity_usd"))
        max_top = float(self.cfg.get("scanner.max_top10_pct"))
        max_h1 = float(self.cfg.get("scanner.max_h1_change_pct"))
        min_age = int(self.cfg.get("scanner.min_pool_age_min"))
        max_wait = int(self.cfg.get("scanner.max_wait_min"))

        for row in room:
            mint = row["mint"]
            pair = pairs.get(mint)
            if pair:
                # Persist DexScreener identity; pool is pairAddress, not PumpPortal "pump-amm".
                self.db.upsert_coin(
                    mint,
                    name=pair.get("name"),
                    symbol=pair.get("symbol"),
                    pool=pair.get("pairAddress"),
                )
                if pair.get("priceUsd") is not None:
                    try:
                        self.db.add_price(mint, float(pair["priceUsd"]), pair["volume"].get("m5") if pair.get("volume") else None)
                    except (TypeError, ValueError):
                        self.db.add_price(mint, float(pair["priceUsd"]), None)
                h24 = (pair.get("priceChange") or {}).get("h24")
                if h24 is not None and float(h24) >= float(self.cfg.get("scanner.runner_h24_pct")):
                    self.db.mark_runner(mint, pair.get("name"), pair.get("symbol"), float(h24))

            age = age_min(row["migrated_at"])
            if age >= max_wait:
                await self._kill(row, pair, "never qualified", age)
                continue

            # Never pass a coin DexScreener doesn't know yet.
            if not pair:
                continue

            liq = pair.get("liquidityUsd")
            h1 = (pair.get("priceChange") or {}).get("h1")
            try:
                top10 = await self._top10_pct(mint, pair.get("pairAddress"))
            except RateLimit as e:
                # Don't abort the rest of the room. Liquidity kills can
                # still fire; a pass still requires a real top-10.
                log.info("429 %s on top10 %s, defer", e.source, mint[:8])
                top10 = None

            reason = None
            if liq is not None and float(liq) < min_liq:
                reason = f"liq {fmt_liq(float(liq))}"
            elif top10 is not None and top10 > max_top:
                reason = f"top 10 hold {top10:.0f}%"
            elif h1 is not None and float(h1) > max_h1:
                reason = f"+{float(h1):.0f}% in 1h"
            else:
                copy_of = is_copycat(pair.get("name"), pair.get("symbol"), runners)
                if copy_of:
                    reason = f"copycat of {copy_of}"

            if reason:
                await self._kill(row, pair, reason, age, top10)
                continue

            # Do not pass until liquidity and top-10 are both known.
            if liq is None or top10 is None:
                log.info("%s waiting on data liq=%s top10=%s age=%s", mint[:8], liq, top10, age)
                continue

            if age >= min_age and not self.db.already_passed(mint):
                await self._pass(row, pair, age, top10)

    async def _top10_pct(self, mint: str, pool: str | None) -> float | None:
        try:
            supply = await self.sources.get_token_supply(mint)
            if not supply:
                return None
            raw_supply = int(supply.get("amount") or 0)
            if raw_supply <= 0:
                return None
            largest = await self.sources.get_token_largest(mint)
            addrs = []
            amts = []
            for item in largest:
                addr = item.get("address")
                amt = int(item.get("amount") or 0)
                if not addr or amt <= 0:
                    continue
                addrs.append(addr)
                amts.append(amt)
            infos = await self.sources.get_multiple_accounts(addrs)
            held = []
            for amt, value in zip(amts, infos):
                owner = None
                if value:
                    try:
                        owner = value["data"]["parsed"]["info"]["owner"]
                    except Exception:
                        owner = None
                if owner and pool and owner == pool:
                    continue
                if owner == PUMP_CURVE_PROGRAM:
                    continue
                held.append(amt)
            held.sort(reverse=True)
            top = sum(held[:10])
            return 100.0 * top / raw_supply
        except RateLimit:
            raise
        except Exception as e:
            log.info("top10 failed %s: %s", mint[:8], e)
            return None

    async def _kill(self, row, pair, reason: str, age: int, top10=None):
        mint = row["mint"]
        ts = now_iso()
        liq = pair.get("liquidityUsd") if pair else None
        h1 = (pair.get("priceChange") or {}).get("h1") if pair else None
        payload = {
            "agent": "scanner",
            "mint": mint,
            "name": (pair or {}).get("name") or row.get("name"),
            "symbol": (pair or {}).get("symbol") or row.get("symbol"),
            "pool": (pair or {}).get("pairAddress") or row.get("pool"),
            "liquidityUsd": liq,
            "top10Pct": top10,
            "h1ChangePct": h1,
            "ageMin": age,
            "verdict": "kill",
            "reason": reason,
            "ts": ts,
        }
        self.db.add_scan(mint, ts, liq, top10, h1, age, "kill", reason, payload)
        self.db.waiting_drop(mint, reason)
        name = payload["name"] or payload["symbol"] or mint[:8]
        self.db.add_activity(kind="scan_kill", mint=mint, name=name, agent="scanner", title=f"{name}", detail=reason)
        log.info("%s %s kill %s liq=%s top10=%s h1=%s age=%s", ts, mint, reason, liq, top10, h1, age)

    async def _pass(self, row, pair, age: int, top10):
        mint = row["mint"]
        ts = now_iso()
        liq = pair.get("liquidityUsd")
        h1 = (pair.get("priceChange") or {}).get("h1")
        payload = {
            "agent": "scanner",
            "mint": mint,
            "name": pair.get("name") or row.get("name"),
            "symbol": pair.get("symbol") or row.get("symbol"),
            "pool": pair.get("pairAddress") or row.get("pool"),
            "liquidityUsd": liq,
            "top10Pct": top10,
            "h1ChangePct": h1,
            "ageMin": age,
            "verdict": "pass",
            "reason": None,
            "ts": ts,
            "priceUsd": pair.get("priceUsd"),
            "creator": row.get("creator"),
            "creator_balance_at_migration": row.get("creator_balance_at_migration"),
            "migratedAt": row.get("migrated_at"),
        }
        self.db.add_scan(mint, ts, liq, top10, h1, age, "pass", None, payload)
        self.db.waiting_drop(mint, "passed")
        name = payload["name"] or payload["symbol"] or mint[:8]
        self.db.add_activity(
            kind="scan_pass",
            mint=mint,
            name=name,
            agent="scanner",
            title=f"{name} · liq {fmt_liq(float(liq or 0))} · → auditor",
            detail="passed",
            link=None,
        )
        log.info("%s %s pass liq=%s top10=%s h1=%s age=%s", ts, mint, liq, top10, h1, age)
        await self.bus.publish("auditor", payload)
