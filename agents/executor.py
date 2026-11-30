"""Executor, agent 4 of 5. PAPER fills only. Never places a real order. Never touches funds."""

from __future__ import annotations

import asyncio

from agents.common import fmt_liq, now_iso, setup_agent_log
from agents.push import send_paper
from bus import Bus
from config import Config
from db import DB
from fees import fee_usd
from links import coin_url
from sources import RateLimit, Sources

log = setup_agent_log("executor")


def compute_ticket(cfg: Config, stack: float, liquidity_usd: float | None) -> dict:
    """Size a ticket against stack, min ticket, below_min, and the pool cap."""
    stack_pct = float(cfg.get("executor.stack_pct"))
    min_ticket = float(cfg.get("executor.min_ticket_usd"))
    below_min = cfg.get("executor.below_min")
    max_pool_pct = float(cfg.get("executor.max_pool_pct"))
    raw = float(stack) * (stack_pct / 100.0)
    liq_cap = None
    if liquidity_usd is not None:
        liq_cap = float(liquidity_usd) * (max_pool_pct / 100.0)
        ticket = min(raw, liq_cap)
    else:
        ticket = raw
    bumped = False
    skipped = False
    reason = None
    if ticket < min_ticket:
        if below_min == "bump":
            # Can only bump if the stack and the pool cap can both cover min_ticket.
            if stack + 1e-9 < min_ticket:
                skipped = True
                reason = f"stack ${stack:.2f} under min ticket ${min_ticket:.2f}"
            elif liq_cap is not None and liq_cap + 1e-9 < min_ticket:
                skipped = True
                reason = f"pool cap ${liq_cap:.2f} under min ticket ${min_ticket:.2f}"
            else:
                ticket = min_ticket
                bumped = True
                reason = f"tickets bumped to ${min_ticket:.2f} = {(min_ticket / stack) * 100.0:.2f}% of stack"
        else:
            skipped = True
            reason = f"every coin will be skipped, ticket ${ticket:.2f} under ${min_ticket:.2f}"
    return {
        "ticket_usd": 0.0 if skipped else round(ticket, 2),
        "raw_ticket_usd": raw,
        "liq_cap_usd": liq_cap,
        "stack_usd": stack,
        "stack_pct": stack_pct,
        "effective_stack_pct": 0.0 if skipped or stack <= 0 else (ticket / stack) * 100.0,
        "bumped": bumped,
        "skipped": skipped,
        "reason": reason,
        "min_ticket_usd": min_ticket,
        "below_min": below_min,
        "max_pool_pct": max_pool_pct,
    }


class Executor:
    name = "executor"

    def __init__(self, db: DB, cfg: Config, bus: Bus, sources: Sources | None = None):
        self.db = db
        self.cfg = cfg
        self.bus = bus
        self.sources = sources
        self.running = False

    async def run(self):
        self.running = True
        while self.running:
            try:
                item = await asyncio.wait_for(self.bus.executor.get(), timeout=15)
            except asyncio.TimeoutError:
                self.db.heartbeat(self.name)
                continue
            except asyncio.CancelledError:
                raise
            try:
                await self.execute(item)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("execute failed %s", (item or {}).get("mint"))
            self.db.heartbeat(self.name)

    async def execute(self, analysis: dict, pair: dict | None = None) -> dict:
        mint = analysis["mint"]
        name = analysis.get("name") or mint[:8]
        ts = now_iso()
        mode = str(self.cfg.get("desk.mode"))
        # The desk never places LIVE orders. LIVE would wait for a human
        # tap on FOMO; we refuse to open anything in LIVE here.
        if mode != "PAPER":
            result = {
                "mint": mint,
                "status": "skipped",
                "reason": f"mode is {mode}; executor only fills PAPER",
            }
            self.db.add_execution(mint=mint, ts=ts, mode=mode, status="skipped", reason=result["reason"], payload=result)
            self.db.add_skip(mint, result["reason"])
            return result

        if self.db.execution_tonight(mint):
            result = {"mint": mint, "status": "skipped", "reason": "already executed tonight"}
            log.info("%s %s", mint, result["reason"])
            return result
        if self.db.open_position_for(mint):
            result = {"mint": mint, "status": "skipped", "reason": "already in a position"}
            return result

        start = float(self.cfg.get("desk.paper_start_stack"))
        stack = self.db.paper_balance(start)
        scan = analysis.get("scan") or {}
        if pair is None:
            pair = await self._refresh_pair(mint, scan, analysis)
        liq = None
        price = None
        if pair:
            liq = pair.get("liquidityUsd")
            try:
                price = float(pair["priceUsd"]) if pair.get("priceUsd") is not None else None
            except (TypeError, ValueError):
                price = None
        if price is None:
            try:
                price = float(analysis.get("priceUsd") or scan.get("priceUsd"))
            except (TypeError, ValueError):
                price = None
        if liq is None:
            liq = analysis.get("liquidityUsd") or scan.get("liquidityUsd")

        skip_reason = self._recheck(scan, analysis, pair, price, liq)
        if skip_reason:
            return self._skip(mint, name, ts, skip_reason, price)

        sizing = compute_ticket(self.cfg, stack, float(liq) if liq is not None else None)
        if sizing["skipped"]:
            return self._skip(mint, name, ts, sizing["reason"], price)

        if price is None or price <= 0:
            return self._skip(mint, name, ts, "no signal price", price)

        ticket = float(sizing["ticket_usd"])
        if ticket > stack + 1e-9:
            return self._skip(mint, name, ts, f"ticket ${ticket:.2f} exceeds stack ${stack:.2f}", price)

        link = coin_url(mint, "solana")
        symbol = analysis.get("symbol") or scan.get("symbol") or name
        header = f"PAPER · BUY ${ticket:.2f} of {name} ({symbol})"
        if sizing["bumped"]:
            header += f"\n{sizing['reason']}"
        # Fill at the signal price when the push goes out. If iMessage
        # fails after 3 retries, PAPER still fills.
        msg = await send_paper(header, mint=mint, chain="solana", retries=3)
        pushed = bool(msg)
        fill_ts = now_iso()
        stop_pct = float(self.cfg.get("risk.stop_pct"))
        trail_pct = float(self.cfg.get("risk.trail_pct"))
        pid = self.db.open_position(
            mint=mint,
            name=name,
            mode="PAPER",
            status="open",
            opened_at=fill_ts,
            entry_price=price,
            peak_price=price,
            size_usd=ticket,
            stop_pct=stop_pct,
            trail_pct=trail_pct,
            trail_active=False,
            link=link,
        )
        self.db.set_paper_balance(stack - ticket)
        self.db.add_execution(
            mint=mint,
            ts=fill_ts,
            signal_price=price,
            size_usd=ticket,
            stack_pct=sizing["effective_stack_pct"],
            link=link,
            mode="PAPER",
            status="filled",
            reason=sizing["reason"],
            payload={
                "sizing": sizing,
                "pushed": pushed,
                "imessage_id": (msg or {}).get("id") if isinstance(msg, dict) else None,
                "position_id": pid,
            },
        )
        self.db.add_activity(
            kind="paper_buy",
            mint=mint,
            name=name,
            agent="executor",
            title=f"PAPER · BUY ${ticket:.2f} of {name}",
            detail=sizing["reason"] or f"liq {fmt_liq(float(liq or 0))}",
            amount_usd=ticket,
            link=link,
        )
        log.info("PAPER fill %s ticket=%.2f price=%s pushed=%s pos=%s", mint, ticket, price, pushed, pid)
        return {
            "mint": mint,
            "status": "filled",
            "position_id": pid,
            "size_usd": ticket,
            "entry_price": price,
            "pushed": pushed,
            "sizing": sizing,
            "link": link,
        }

    def _recheck(self, scan, analysis, pair, price, liq) -> str | None:
        drop_lim = float(self.cfg.get("executor.recheck_liq_drop_pct"))
        up_lim = float(self.cfg.get("executor.recheck_price_up_pct"))
        scan_liq = scan.get("liquidityUsd") or analysis.get("liquidityUsd")
        scan_px = scan.get("priceUsd") or analysis.get("priceUsd")
        try:
            if liq is not None and scan_liq not in (None, "") and float(scan_liq) > 0:
                if float(liq) < float(scan_liq) * (1.0 - drop_lim / 100.0):
                    return f"liq dropped {((1 - float(liq)/float(scan_liq)) * 100):.0f}% since scan"
        except (TypeError, ValueError):
            pass
        try:
            if price is not None and scan_px not in (None, "") and float(scan_px) > 0:
                if float(price) > float(scan_px) * (1.0 + up_lim / 100.0):
                    return f"price up {((float(price)/float(scan_px) - 1) * 100):.0f}% since signal"
        except (TypeError, ValueError):
            pass
        return None

    def _skip(self, mint, name, ts, reason, price) -> dict:
        self.db.add_execution(
            mint=mint, ts=ts, signal_price=price, mode="PAPER", status="skipped", reason=reason, payload={"reason": reason}
        )
        self.db.add_skip(mint, reason)
        self.db.add_activity(
            kind="paper_skip",
            mint=mint,
            name=name,
            agent="executor",
            title=f"Skipped {name}",
            detail=reason,
        )
        log.info("skip %s %s", mint, reason)
        return {"mint": mint, "status": "skipped", "reason": reason}

    async def _refresh_pair(self, mint: str, scan: dict, analysis: dict) -> dict:
        if self.sources is not None:
            try:
                pairs = await self.sources.dex_tokens([mint])
                if mint in pairs:
                    return pairs[mint]
            except RateLimit:
                log.info("executor dex 429, using signal snapshot")
            except Exception:
                log.exception("executor dex refresh failed %s", mint[:8])
        out = dict(scan or {})
        if analysis.get("priceUsd") is not None:
            out.setdefault("priceUsd", analysis["priceUsd"])
        if analysis.get("liquidityUsd") is not None:
            out.setdefault("liquidityUsd", analysis["liquidityUsd"])
        return out
