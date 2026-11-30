"""SQLite WAL store. Full STEP 4 schema for coins, scans, audits, prices, positions, activity."""

from __future__ import annotations

import json
import sqlite3
import threading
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
        self._lock = threading.RLock()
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

    def night_key(self, now=None) -> str:
        from zoneinfo import ZoneInfo
        from datetime import datetime, timezone
        now = now or datetime.now(timezone.utc)
        return now.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()

    def upsert_coin(self, mint: str, **kw):
        with self._lock:
            existing = self.coin(mint)
            now = _now()
            if existing:
                sets = []
                vals = []
                for k, v in kw.items():
                    if v is None:
                        continue
                    sets.append(f"{k}=?")
                    vals.append(v)
                if sets:
                    vals.append(mint)
                    self.conn.execute(f"UPDATE coins SET {', '.join(sets)} WHERE mint=?", vals)
                    self.conn.commit()
                return
            self.conn.execute(
                "INSERT INTO coins(mint, name, symbol, pool, chain, creator, creator_balance_at_migration, migrated_at, first_seen_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    mint,
                    kw.get("name"),
                    kw.get("symbol"),
                    kw.get("pool"),
                    kw.get("chain") or "solana",
                    kw.get("creator"),
                    kw.get("creator_balance_at_migration"),
                    kw.get("migrated_at"),
                    now,
                ),
            )
            self.conn.commit()

    def waiting_enter(self, mint: str, migrated_at: str):
        with self._lock:
            self.conn.execute(
                "INSERT INTO waiting_room(mint, migrated_at, entered_at) VALUES(?,?,?) "
                "ON CONFLICT(mint) DO NOTHING",
                (mint, migrated_at, _now()),
            )
            self.conn.commit()

    def waiting_active(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT w.*, c.name, c.symbol, c.pool, c.creator, c.creator_balance_at_migration, c.chain "
                "FROM waiting_room w LEFT JOIN coins c ON c.mint=w.mint "
                "WHERE w.dropped_at IS NULL"
            ).fetchall()
            return [dict(r) for r in rows]

    def waiting_drop(self, mint: str, reason: str):
        with self._lock:
            self.conn.execute(
                "UPDATE waiting_room SET dropped_at=?, drop_reason=? WHERE mint=? AND dropped_at IS NULL",
                (_now(), reason, mint),
            )
            self.conn.commit()

    def add_price(self, mint: str, price_usd, volume_m5, ts: str | None = None):
        with self._lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO prices(mint, ts, price_usd, volume_m5) VALUES(?,?,?,?)",
                (mint, ts or _now(), price_usd, volume_m5),
            )
            self.conn.commit()

    def add_scan(self, mint, ts, liquidity_usd, top10_pct, h1_change_pct, age_min, verdict, reason, payload=None):
        with self._lock:
            self.conn.execute(
                "INSERT INTO scans(mint, ts, liquidity_usd, top10_pct, h1_change_pct, age_min, verdict, reason, payload) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (mint, ts, liquidity_usd, top10_pct, h1_change_pct, age_min, verdict, reason, json.dumps(payload) if payload is not None else None),
            )
            self.conn.commit()

    def already_passed(self, mint: str) -> bool:
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM scans WHERE mint=? AND verdict='pass' LIMIT 1", (mint,)
            ).fetchone()
            return bool(row)

    def scan_counts_by_reason(self) -> dict[str, int]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT COALESCE(reason,'pass') AS reason, COUNT(*) AS n FROM scans GROUP BY reason"
            ).fetchall()
            return {r["reason"]: r["n"] for r in rows}

    def scans_today(self) -> list[dict]:
        key = self.night_key()
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM scans WHERE ts LIKE ? OR ts >= ?", (f"{key}%", key)
            ).fetchall()
            # ts is UTC ISO; filter in python by LA date
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        out = []
        for r in rows:
            d = dict(r)
            try:
                ts = datetime.fromisoformat(d["ts"].replace("Z", "+00:00"))
                if ts.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() == key:
                    out.append(d)
            except Exception:
                out.append(d)
        return out if False else self._scans_for_night(key)

    def _scans_for_night(self, key: str) -> list[dict]:
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        with self._lock:
            rows = [dict(r) for r in self.conn.execute("SELECT * FROM scans").fetchall()]
        out = []
        for d in rows:
            try:
                ts = datetime.fromisoformat(str(d["ts"]).replace("Z", "+00:00"))
                if ts.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() == key:
                    out.append(d)
            except Exception:
                continue
        return out

    def runners_today(self, threshold_pct: float) -> list[dict]:
        """Coins seen today whose h24 change was >= threshold (from last known scan/price metadata)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT mint, name, symbol FROM coins"
            ).fetchall()
            # runner flag stored in meta or we use a column in scans payload — use meta JSON
            raw = self.meta_get("runners_" + self.night_key(), "[]")
            try:
                flagged = json.loads(raw)
            except Exception:
                flagged = []
        return flagged

    def mark_runner(self, mint: str, name: str | None, symbol: str | None, h24: float):
        key = "runners_" + self.night_key()
        with self._lock:
            raw = self.meta_get(key, "[]")
            try:
                flagged = json.loads(raw)
            except Exception:
                flagged = []
            if not any(x.get("mint") == mint for x in flagged):
                flagged.append({"mint": mint, "name": name, "symbol": symbol, "h24": h24})
                self.meta_set(key, json.dumps(flagged))

    def add_audit(self, mint, ts, passed, layers_checked, reason, holders, layers, payload=None) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO audits(mint, ts, passed, layers_checked, reason, holders, payload) VALUES(?,?,?,?,?,?,?)",
                (mint, ts, 1 if passed else 0, layers_checked, reason, holders, json.dumps(payload) if payload is not None else None),
            )
            audit_id = cur.lastrowid
            for layer in layers or []:
                self.conn.execute(
                    "INSERT INTO audit_layers(audit_id, n, name, pass, value, source, ms) VALUES(?,?,?,?,?,?,?)",
                    (audit_id, layer.get("n"), layer.get("name"), None if layer.get("pass") is None else (1 if layer.get("pass") else 0),
                     layer.get("value"), layer.get("source"), layer.get("ms")),
                )
            self.conn.commit()
            return audit_id

    def rejected_audit_tonight(self, mint: str) -> bool:
        key = self.night_key()
        with self._lock:
            rows = self.conn.execute("SELECT ts, passed FROM audits WHERE mint=?", (mint,)).fetchall()
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        for r in rows:
            if r["passed"]:
                continue
            try:
                ts = datetime.fromisoformat(str(r["ts"]).replace("Z", "+00:00"))
                if ts.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() == key:
                    return True
            except Exception:
                return True
        return False

    def latest_audit(self, mint: str) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM audits WHERE mint=? ORDER BY id DESC LIMIT 1", (mint,)).fetchone()
            if not row:
                return None
            d = dict(row)
            layers = self.conn.execute("SELECT n, name, pass, value, source, ms FROM audit_layers WHERE audit_id=? ORDER BY n", (d["id"],)).fetchall()
            d["layers"] = [dict(x) for x in layers]
            return d

    def add_analysis(self, **kw) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO analyses(mint, ts, model, score, passed, failed, answers, input_tokens, state_hash, payload) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    kw.get("mint"), kw.get("ts") or _now(), kw.get("model"), kw.get("score"),
                    1 if kw.get("passed") else 0, json.dumps(kw.get("failed")), json.dumps(kw.get("answers")),
                    kw.get("input_tokens") or 0, kw.get("state_hash"), json.dumps(kw.get("payload")) if kw.get("payload") is not None else None,
                ),
            )
            self.conn.commit()
            return cur.lastrowid

    def add_execution(self, **kw) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO executions(mint, ts, signal_price, size_usd, stack_pct, link, mode, status, reason, payload) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    kw.get("mint"), kw.get("ts") or _now(), kw.get("signal_price"), kw.get("size_usd"),
                    kw.get("stack_pct"), kw.get("link"), kw.get("mode"), kw.get("status"), kw.get("reason"),
                    json.dumps(kw.get("payload")) if kw.get("payload") is not None else None,
                ),
            )
            self.conn.commit()
            return cur.lastrowid

    def execution_tonight(self, mint: str) -> bool:
        """True if this mint already had a PAPER fill tonight (PT date)."""
        from datetime import datetime, timezone
        key = self.night_key()
        with self._lock:
            rows = self.conn.execute(
                "SELECT ts, status FROM executions WHERE mint=?", (mint,)
            ).fetchall()
        for r in rows:
            if r["status"] != "filled":
                continue
            try:
                ts = datetime.fromisoformat(str(r["ts"]).replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if self.night_key(ts) == key:
                return True
        return False

    def open_position_for(self, mint: str) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM positions WHERE mint=? AND status IN ('open','exiting') ORDER BY id DESC LIMIT 1",
                (mint,),
            ).fetchone()
            return dict(row) if row else None

    def open_position(self, **kw) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO positions(mint, name, mode, status, opened_at, entry_price, peak_price, size_usd, stop_pct, trail_pct, trail_active, link) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    kw["mint"], kw.get("name"), kw["mode"], kw.get("status") or "open",
                    kw.get("opened_at") or _now(), kw["entry_price"], kw.get("peak_price") or kw["entry_price"],
                    kw["size_usd"], kw["stop_pct"], kw.get("trail_pct"), 1 if kw.get("trail_active") else 0,
                    kw.get("link"),
                ),
            )
            self.conn.commit()
            return cur.lastrowid

    def update_position(self, pos_id: int, **kw):
        with self._lock:
            if not kw:
                return
            sets = ", ".join(f"{k}=?" for k in kw)
            vals = list(kw.values()) + [pos_id]
            self.conn.execute(f"UPDATE positions SET {sets} WHERE id=?", vals)
            self.conn.commit()

    def position(self, pos_id: int) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM positions WHERE id=?", (pos_id,)).fetchone()
            return dict(row) if row else None

    def add_skip(self, mint: str, reason: str):
        with self._lock:
            self.conn.execute(
                "INSERT INTO skips(mint, reason, ts) VALUES(?,?,?) ON CONFLICT(mint) DO UPDATE SET reason=excluded.reason, ts=excluded.ts",
                (mint, reason, _now()),
            )
            self.conn.commit()

    def clear_skips(self):
        with self._lock:
            self.conn.execute("DELETE FROM skips")
            self.conn.commit()

    def log_reconnect(self, agent: str, detail: str):
        with self._lock:
            self.conn.execute("INSERT INTO ws_reconnects(ts, agent, detail) VALUES(?,?,?)", (_now(), agent, detail))
            self.conn.commit()

    def reconnects_last_hour(self) -> int:
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS n FROM ws_reconnects WHERE ts >= datetime('now', '-1 hour')"
            ).fetchone()
            return int(row["n"]) if row else 0

    def kill_counts(self) -> dict[str, int]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT reason, COUNT(*) AS n FROM scans WHERE verdict='kill' GROUP BY reason"
            ).fetchall()
            return {r["reason"] or "unknown": r["n"] for r in rows}

    def audit_refusals(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT mint, ts, reason FROM audits WHERE passed=0 ORDER BY id DESC"
            ).fetchall()]

    def latest_prices(self, mints: list[str]) -> dict[str, dict]:
        out = {}
        with self._lock:
            for mint in mints:
                row = self.conn.execute(
                    "SELECT price_usd, volume_m5, ts FROM prices WHERE mint=? ORDER BY id DESC LIMIT 1",
                    (mint,),
                ).fetchone()
                if row:
                    out[mint] = dict(row)
        return out


    def closed_positions(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM positions WHERE status='closed' ORDER BY closed_at, id"
            ).fetchall()
            return [dict(r) for r in rows]

    def equity_series(self, start: float) -> list[dict]:
        """Paper equity curve from start stack and closed fills/exits."""
        points = []
        # Seed with first activity / first position open, else now.
        closed = self.closed_positions()
        with self._lock:
            first = self.conn.execute(
                "SELECT opened_at FROM positions ORDER BY id ASC LIMIT 1"
            ).fetchone()
        t0 = first["opened_at"] if first else None
        if t0:
            points.append({"t": t0, "v": float(start)})
        cash = float(start)
        # Replay: at each open, cash -= size; at each close, cash += gross - fees
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM positions ORDER BY opened_at, id"
            ).fetchall()
        events = []
        for r in rows:
            r = dict(r)
            events.append(("open", r["opened_at"], r))
            if r.get("closed_at"):
                events.append(("close", r["closed_at"], r))
        events.sort(key=lambda e: (e[1] or "", 0 if e[0] == "open" else 1))
        for kind, ts, r in events:
            if kind == "open":
                cash -= float(r["size_usd"] or 0)
            else:
                entry = float(r["entry_price"] or 0)
                exit_px = float(r.get("exit_price") or entry)
                size = float(r["size_usd"] or 0)
                fees = float(r.get("fees_usd") or 0)
                gross = size * (exit_px / entry) if entry else size
                cash += gross - fees
            points.append({"t": ts, "v": round(cash, 4)})
        if not points:
            from db import _now
            points = [{"t": _now(), "v": float(start)}]
        # Current mark
        points.append({"t": _now(), "v": float(self.paper_balance(start))})
        return points


def flatten_settings(data: dict, prefix: str = "") -> dict[str, Any]:
    out = {}
    for k, v in data.items():
        key = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            out.update(flatten_settings(v, key))
        else:
            out[key] = v
    return out
