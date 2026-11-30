"""Shared agent helpers."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path("/workspace/desk")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def age_min(migrated_at: str, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    start = parse_iso(migrated_at)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    return max(0, int((now - start).total_seconds() // 60))


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def norm_name(s: str | None) -> str:
    """Lowercase, strip spaces, digits, emoji."""
    out = []
    for ch in (s or "").lower():
        if ch.isspace() or ch.isdigit():
            continue
        o = ord(ch)
        if o > 0x24F:  # keep basic latin / latin-1 letters only
            continue
        if ch.isalpha():
            out.append(ch)
    return "".join(out)


def is_copycat(name: str | None, symbol: str | None, runners: list[dict]) -> str | None:
    candidates = [norm_name(name), norm_name(symbol)]
    candidates = [c for c in candidates if c]
    for r in runners:
        others = [norm_name(r.get("name")), norm_name(r.get("symbol"))]
        others = [o for o in others if o]
        for a in candidates:
            for b in others:
                if a == b or (len(a) >= 3 and len(b) >= 3 and (a in b or b in a)):
                    return r.get("symbol") or r.get("name") or r.get("mint")
    return None


def fmt_liq(usd: float) -> str:
    if usd >= 1_000_000:
        return f"${usd/1_000_000:.1f}M"
    if usd >= 1_000:
        return f"${usd/1_000:.1f}K"
    return f"${usd:.0f}"


def setup_agent_log(name: str) -> logging.Logger:
    log = logging.getLogger(name)
    if not any(isinstance(h, logging.FileHandler) and getattr(h, "_desk_agent", False) for h in log.handlers):
        path = ROOT / "logs" / f"{name}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(path)
        fh.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        fh._desk_agent = True  # type: ignore[attr-defined]
        log.addHandler(fh)
        log.setLevel(logging.INFO)
        log.propagate = True
    return log
