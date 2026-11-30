"""Plan B JSON writer. Publishes only desk numbers, never keys or tokens.

Files:
  state.json, chart.json, activity.json, coin/{mint}.json
under a local root that the Pages publisher copies to /d/{DATA_PATH}/.
DATA_PATH itself is not written into these files or into web/ source.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import Config
from db import DB
from links import SIGNUP_URL


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str))
    tmp.replace(path)


class PlanBWriter:
    def __init__(self, db: DB, cfg: Config, data_root: Path):
        self.db = db
        self.cfg = cfg
        self.data_root = Path(data_root)
        self.agents_running = False

    def write_all(self) -> Path:
        root = self.data_root
        root.mkdir(parents=True, exist_ok=True)
        _json(root / "state.json", self.state())
        _json(root / "chart.json", self.chart())
        _json(root / "activity.json", self.activity())
        coins_dir = root / "coin"
        coins_dir.mkdir(exist_ok=True)
        # Remove stale coin files for mints no longer present? keep history.
        for coin in self.db.coins():
            mint = coin["mint"]
            _json(coins_dir / f"{mint}.json", self.coin(mint))
        # Empty marker so /d/<path>/ exists even with no coins; no index.html here.
        return root

    def state(self) -> dict[str, Any]:
        start = float(self.cfg.get("desk.paper_start_stack"))
        balance = self.db.paper_balance(start)
        ticket = self.cfg.ticket_check(balance)
        heartbeats = self.db.heartbeats()
        agents = {}
        for name in ("scanner", "auditor", "analyst", "executor", "risk"):
            agents[name] = {
                "status": "off" if name not in heartbeats else "idle",
                "heartbeat": heartbeats.get(name),
            }
        settings = self.cfg.public_dict()
        return {
            "mode": self.cfg.get("desk.mode"),
            "balance_usd": balance,
            "stack_usd": balance,
            "paper_start_stack": start,
            "fomo_handle": self.cfg.get("desk.fomo_handle"),
            "notifier": self.cfg.get("desk.notifier"),
            "analyst_mode": self.cfg.get("analyst.mode"),
            "agents_running": bool(self.agents_running),
            "agents": agents,
            "positions": self.db.open_positions(),
            "ticket": ticket,
            "settings": settings,
            "signup_url": SIGNUP_URL,
            "updated_at": _now(),
        }

    def chart(self) -> dict[str, Any]:
        start = float(self.cfg.get("desk.paper_start_stack"))
        series = self.db.equity_series(start)
        return {
            "title": "Paper stack",
            "series": series,
            "updated_at": _now(),
        }

    def activity(self) -> dict[str, Any]:
        return {"items": self.db.activity(200), "updated_at": _now()}

    def coin(self, mint: str) -> dict[str, Any]:
        row = self.db.coin(mint) or {"mint": mint}
        from links import coin_url

        chain = row.get("chain") or "solana"
        audit = self.db.latest_audit(mint)
        return {
            "coin": row,
            "prices": self.db.prices_for(mint),
            "link": coin_url(mint, chain),
            "audit": audit,
            "updated_at": _now(),
        }
