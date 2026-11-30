"""SQLite WAL store. Full STEP 4 schema for coins, scans, audits, prices, positions, activity."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

DB_PATH = Path("/workspace/desk/logs/desk.sqlite")

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings_changelog (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT NOT NULL,
  old_value TEXT,
  new_value TEXT NOT NULL,
  ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS coins (
  mint TEXT PRIMARY KEY,
  name TEXT,
  symbol TEXT,
  pool TEXT,
  chain TEXT NOT NULL DEFAULT 'solana',
  creator TEXT,
  creator_balance_at_migration REAL,
  migrated_at TEXT,
  first_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS waiting_room (
  mint TEXT PRIMARY KEY,
  migrated_at TEXT NOT NULL,
  entered_at TEXT NOT NULL,
  dropped_at TEXT,
  drop_reason TEXT
);

CREATE TABLE IF NOT EXISTS prices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mint TEXT NOT NULL,
  ts TEXT NOT NULL,
  price_usd REAL,
  volume_m5 REAL,
  UNIQUE(mint, ts)
);

CREATE TABLE IF NOT EXISTS scans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mint TEXT NOT NULL,
  ts TEXT NOT NULL,
  liquidity_usd REAL,
  top10_pct REAL,
  h1_change_pct REAL,
  age_min INTEGER,
  verdict TEXT NOT NULL,
  reason TEXT,
  payload TEXT
);

CREATE TABLE IF NOT EXISTS audits (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mint TEXT NOT NULL,
  ts TEXT NOT NULL,
  passed INTEGER,
  layers_checked INTEGER,
  reason TEXT,
  holders INTEGER,
  payload TEXT
);

CREATE TABLE IF NOT EXISTS audit_layers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  audit_id INTEGER NOT NULL,
  n INTEGER NOT NULL,
  name TEXT NOT NULL,
  pass INTEGER,
  value TEXT,
  source TEXT,
  ms INTEGER,
  FOREIGN KEY (audit_id) REFERENCES audits(id)
);

CREATE TABLE IF NOT EXISTS analyses (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mint TEXT NOT NULL,
  ts TEXT NOT NULL,
  model TEXT,
  score INTEGER,
  passed INTEGER,
  failed TEXT,
  answers TEXT,
  input_tokens INTEGER,
  state_hash TEXT,
  payload TEXT
);

CREATE TABLE IF NOT EXISTS executions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mint TEXT NOT NULL,
  ts TEXT NOT NULL,
  signal_price REAL,
  size_usd REAL,
  stack_pct REAL,
  link TEXT,
  mode TEXT,
  status TEXT,
  reason TEXT,
  payload TEXT
);

CREATE TABLE IF NOT EXISTS positions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mint TEXT NOT NULL,
  name TEXT,
  mode TEXT NOT NULL,
  status TEXT NOT NULL,
  opened_at TEXT NOT NULL,
  closed_at TEXT,
  entry_price REAL NOT NULL,
  exit_price REAL,
  peak_price REAL,
  size_usd REAL NOT NULL,
  stop_pct REAL NOT NULL,
  trail_pct REAL,
  trail_active INTEGER NOT NULL DEFAULT 0,
  exit_reason TEXT,
  pnl_usd REAL,
  fees_usd REAL,
  link TEXT
);

CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,
  mint TEXT,
  name TEXT,
  agent TEXT,
  title TEXT NOT NULL,
  detail TEXT,
  amount_usd REAL,
  pct REAL,
  link TEXT,
  read_at TEXT
);

CREATE TABLE IF NOT EXISTS skips (
  mint TEXT PRIMARY KEY,
  reason TEXT,
  ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS heartbeats (
  agent TEXT PRIMARY KEY,
  ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ws_reconnects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  agent TEXT,
  detail TEXT
);

CREATE INDEX IF NOT EXISTS idx_prices_mint_ts ON prices(mint, ts);
CREATE INDEX IF NOT EXISTS idx_scans_mint_ts ON scans(mint, ts);
CREATE INDEX IF NOT EXISTS idx_activity_ts ON activity(ts);
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DB:
    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def meta_get(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def meta_set(self, key: str, value: str):
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    def save_settings(self, flat: dict[str, Any]):
        ts = _now()
        for k, v in flat.items():
            self.conn.execute(
                "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (k, json.dumps(v), ts),
            )
        self.conn.commit()

    def log_setting_change(self, key: str, old, new, ts: str | None = None):
        self.conn.execute(
            "INSERT INTO settings_changelog(key, old_value, new_value, ts) VALUES(?,?,?,?)",
            (key, json.dumps(old), json.dumps(new), ts or _now()),
        )
        self.conn.commit()

    def change_log(self, limit: int = 100) -> list[dict]:
        rows = self.conn.execute(
            "SELECT key, old_value, new_value, ts FROM settings_changelog ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def paper_balance(self, start: float) -> float:
        stored = self.meta_get("paper_balance")
        if stored is None:
            self.meta_set("paper_balance", str(start))
            return float(start)
        return float(stored)

    def set_paper_balance(self, value: float):
        self.meta_set("paper_balance", str(value))

    def open_positions(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM positions WHERE status IN ('open','exiting') ORDER BY opened_at"
        ).fetchall()
        return [dict(r) for r in rows]

    def activity(self, limit: int = 100) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def prices_for(self, mint: str, limit: int = 500) -> list[dict]:
        rows = self.conn.execute(
            "SELECT ts, price_usd, volume_m5 FROM prices WHERE mint=? ORDER BY ts ASC LIMIT ?",
            (mint, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def coin(self, mint: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM coins WHERE mint=?", (mint,)).fetchone()
        return dict(row) if row else None

    def coins(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM coins ORDER BY first_seen_at DESC")]

    def heartbeat(self, agent: str):
        self.conn.execute(
            "INSERT INTO heartbeats(agent, ts) VALUES(?,?) ON CONFLICT(agent) DO UPDATE SET ts=excluded.ts",
            (agent, _now()),
        )
        self.conn.commit()

    def heartbeats(self) -> dict[str, str]:
        return {r["agent"]: r["ts"] for r in self.conn.execute("SELECT agent, ts FROM heartbeats")}

    def add_activity(self, **kw):
        kw = {"ts": _now(), **kw}
        cols = ["ts", "kind", "mint", "name", "agent", "title", "detail", "amount_usd", "pct", "link", "read_at"]
        self.conn.execute(
            f"INSERT INTO activity({','.join(cols)}) VALUES({','.join('?' for _ in cols)})",
            [kw.get(c) for c in cols],
        )
        self.conn.commit()


def flatten_settings(data: dict, prefix: str = "") -> dict[str, Any]:
    out = {}
    for k, v in data.items():
        key = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            out.update(flatten_settings(v, key))
        else:
            out[key] = v
    return out
