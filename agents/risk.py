"""Risk, agent 5 of 5. Watches open PAPER positions. Never loosens a stop. Never places an order."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from agents.common import now_iso, parse_iso, setup_agent_log
from agents.push import send_paper
from bus import Bus
from config import Config
from db import DB
from fees import round_trip_fees
from links import coin_url
from sources import RateLimit, Sources

log = setup_agent_log("risk")


def allowed_stop(open_stop_pct: float, new_stop_pct: float) -> float:
    """Never loosen an open stop. A larger stop_pct is a looser stop."""
    return float(open_stop_pct) if float(new_stop_pct) > float(open_stop_pct) else float(new_stop_pct)


def pnl_pct(entry: float, price: float) -> float:
    if not entry:
        return 0.0
    return (float(price) / float(entry) - 1.0) * 100.0


def decide(pos: dict, price: float, now: datetime | None = None) -> dict | None:
    """Return an exit decision or None. Uses the position's frozen stops."""
    now = now or datetime.now(timezone.utc)
    entry = float(pos["entry_price"])
    peak = float(pos.get("peak_price") or entry)
    if price > peak:
        peak = price
    stop_pct = float(pos["stop_pct"])
    trail_pct = float(pos.get("trail_pct") or 0)
    trail_active = bool(pos.get("trail_active"))
    # trail_start lives on config; once trail_active is set it stays on.
    change = pnl_pct(entry, price)

    # Hard stop vs entry.
    if price <= entry * (1.0 - stop_pct / 100.0):
        return {"reason": "stop", "exit_price": price, "peak": peak, "pnl_pct": change, "trail_active": trail_active}

    # Trail: exit if  trail_pct  off the peak, once armed.
    if trail_active and trail_pct > 0 and price <= peak * (1.0 - trail_pct / 100.0):
        return {"reason": "trail", "exit_price": price, "peak": peak, "pnl_pct": change, "trail_active": True}

    # Timeout is applied by the caller with timeout_h / timeout_min_gain_pct
    # (needs config). decide() itself only handles price path + peak update.
    return {"reason": None, "exit_price": None, "peak": peak, "pnl_pct": change, "trail_active": trail_active}


def should_arm_trail(pos: dict, price: float, trail_start_pct: float) -> bool:
    if pos.get("trail_active"):
        return True
    return pnl_pct(float(pos["entry_price"]), price) >= float(trail_start_pct)


def timed_out(pos: dict, now: datetime, timeout_h: float, timeout_min_gain_pct: float, price: float) -> bool:
    opened = parse_iso(pos["opened_at"])
    if opened.tzinfo is None:
        opened = opened.replace(tzinfo=timezone.utc)
    age_h = (now - opened).total_seconds() / 3600.0
    if age_h < float(timeout_h):
        return False
    return pnl_pct(float(pos["entry_price"]), price) < float(timeout_min_gain_pct)


class Risk:
    name = "risk"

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
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except RateLimit as e:
                log.info("429 %s, wait %ss", e.source, e.retry_s)
                await asyncio.sleep(e.retry_s)
            except Exception:
                log.exception("risk poll failed")
            self.db.heartbeat(self.name)
            try:
                await asyncio.sleep(int(self.cfg.get("risk.poll_s")))
            except asyncio.CancelledError:
                raise

    def tighten_open_stops(self):
        """Apply a tighter (never looser) setting to every open position."""
        new = float(self.cfg.get("risk.stop_pct"))
        for pos in self.db.open_positions():
            kept = allowed_stop(pos["stop_pct"], new)
            if kept != float(pos["stop_pct"]):
                self.db.update_position(pos["id"], stop_pct=kept)
                log.info("tightened stop on %s %s -> %s", pos["mint"], pos["stop_pct"], kept)

    async def poll_once(self, prices: dict[str, float] | None = None, now: datetime | None = None) -> list[dict]:
        self.tighten_open_stops()
        positions = self.db.open_positions()
        if not positions:
            return []
        now = now or datetime.now(timezone.utc)
        if prices is None:
            prices = await self._prices([p["mint"] for p in positions])
        exits = []
        trail_start = float(self.cfg.get("risk.trail_start_pct"))
        timeout_h = float(self.cfg.get("risk.timeout_h"))
        timeout_gain = float(self.cfg.get("risk.timeout_min_gain_pct"))
        for pos in positions:
            price = prices.get(pos["mint"])
            if price is None:
                continue
            try:
                price = float(price)
            except (TypeError, ValueError):
                continue
            self.db.add_price(pos["mint"], price, None)
            armed = should_arm_trail(pos, price, trail_start)
            decision = decide(pos, price, now)
            peak = decision["peak"] if decision else max(float(pos.get("peak_price") or 0), price)
            updates = {"peak_price": peak, "trail_active": 1 if armed else int(pos.get("trail_active") or 0)}
            # Re-run decide with trail armed if we just crossed the start.
            if armed and not pos.get("trail_active"):
                pos = {**pos, "trail_active": 1, "peak_price": peak}
                decision = decide(pos, price, now)
            reason = decision.get("reason") if decision else None
            if not reason and timed_out(pos, now, timeout_h, timeout_gain, price):
                reason = "timeout"
                decision = {"reason": "timeout", "exit_price": price, "peak": peak, "pnl_pct": pnl_pct(float(pos["entry_price"]), price), "trail_active": armed}
            if reason:
                closed = await self._close(pos, price, reason, now)
                exits.append(closed)
            else:
                self.db.update_position(pos["id"], **updates)
        return exits

    async def _close(self, pos: dict, price: float, reason: str, now: datetime) -> dict:
        """PAPER closes immediately at the polled price. No live order is sent."""
        ts = now.isoformat()
        entry = float(pos["entry_price"])
        size = float(pos["size_usd"])
        discount = float(self.cfg.get("desk.fees_ref_discount"))
        fees = round_trip_fees(size, discount)
        gross = size * (price / entry) if entry else size
        pnl = gross - size - fees
        pct = pnl_pct(entry, price)
        start = float(self.cfg.get("desk.paper_start_stack"))
        stack = self.db.paper_balance(start)
        self.db.set_paper_balance(stack + gross - fees)
        self.db.update_position(
            pos["id"],
            status="closed",
            closed_at=ts,
            exit_price=price,
            peak_price=max(float(pos.get("peak_price") or entry), price),
            exit_reason=reason,
            pnl_usd=pnl,
            fees_usd=fees,
        )
        mint = pos["mint"]
        name = pos.get("name") or mint[:8]
        link = pos.get("link") or coin_url(mint)
        sign = "+" if pnl >= 0 else ""
        signp = "+" if pct >= 0 else ""
        header = f"PAPER · SELL {name}  {signp}{pct:.1f}%  {sign}${pnl:.2f}  ({reason})"
        # Only real PAPER exits get an iMessage (no rejects).
        msg = await send_paper(header, mint=mint, chain="solana", retries=3)
        self.db.add_activity(
            kind="paper_sell",
            mint=mint,
            name=name,
            agent="risk",
            title=header.split("  (")[0],
            detail=f"{reason} · fees ${fees:.2f}",
            amount_usd=pnl,
            pct=pct,
            link=link,
        )
        log.info("PAPER exit %s %s pnl=%.2f pct=%.2f fees=%.2f pushed=%s", mint, reason, pnl, pct, fees, bool(msg))
        return {
            "position_id": pos["id"],
            "mint": mint,
            "reason": reason,
            "exit_price": price,
            "pnl_usd": pnl,
            "fees_usd": fees,
            "pct": pct,
            "pushed": bool(msg),
        }

    async def _prices(self, mints: list[str]) -> dict[str, float]:
        out: dict[str, float] = {}
        if not mints:
            return out
        if self.sources is not None:
            try:
                pairs = await self.sources.dex_tokens(mints)
                for mint, pair in pairs.items():
                    if pair.get("priceUsd") is not None:
                        out[mint] = float(pair["priceUsd"])
            except RateLimit:
                raise
            except Exception:
                log.exception("risk price poll failed")
        # Fall back to last stored prices.
        missing = [m for m in mints if m not in out]
        if missing:
            for mint, row in (self.db.latest_prices(missing) or {}).items():
                try:
                    out[mint] = float(row["price_usd"] if isinstance(row, dict) else row)
                except (TypeError, ValueError, KeyError):
                    continue
        return out
