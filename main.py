"""One asyncio desk process (STEP 3 skeleton). Agents are not running yet."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

from api import PlanBWriter
from bus import Bus
from config import Config, load
from db import DB, flatten_settings

ROOT = Path("/workspace/desk")
DATA_LOCAL = Path("/workspace/desk-data-local")
LOG_PATH = ROOT / "logs" / "desk.log"
PID_PATH = ROOT / "logs" / "desk.pid"

log = logging.getLogger("desk")


def setup_logging():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[
            logging.FileHandler(LOG_PATH),
            logging.StreamHandler(sys.stdout),
        ],
    )


def persist_config(db: DB, cfg: Config):
    db.save_settings(flatten_settings(cfg.public_dict()))
    for item in cfg.flush_changelog():
        db.log_setting_change(item["key"], item["old"], item["new"], item["ts"])


def _canonical_hash(root: Path) -> str:
    """Hash published JSON ignoring updated_at so a quiet desk does not push every minute."""
    import hashlib, json
    h = hashlib.sha256()
    if not root.exists():
        return h.hexdigest()

    def strip(obj):
        if isinstance(obj, dict):
            return {k: strip(v) for k, v in obj.items() if k != "updated_at"}
        if isinstance(obj, list):
            return [strip(x) for x in obj]
        return obj

    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix == ".json"):
        h.update(path.relative_to(root).as_posix().encode())
        h.update(b"\0")
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError:
            data = path.read_bytes().decode("utf-8", "replace")
        h.update(json.dumps(strip(data), sort_keys=True, default=str).encode())
    return h.hexdigest()


async def publisher_loop(writer: PlanBWriter, interval: int, stop: asyncio.Event):
    from pages_publish import publish

    last_hash = None
    first = True
    while not stop.is_set():
        try:
            writer.write_all()
            digest = _canonical_hash(writer.data_root)
            if digest == last_hash:
                if first:
                    log.info("pages publish: skipped (unchanged)")
                first = False
            else:
                result = publish(writer.data_root, message="desk pages")
                last_hash = digest
                log.info("pages publish: %s", result)
                first = False
        except Exception:
            log.exception("pages publish failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


async def run() -> None:
    setup_logging()
    cfg = load()
    db = DB()
    bus = Bus()  # unused until agents start; kept so the process shape is complete
    _ = bus
    # PAPER balance starts at paper_start_stack and stays there until Risk/Executor run.
    start = float(cfg.get("desk.paper_start_stack"))
    balance = db.paper_balance(start)
    ticket = cfg.ticket_check(balance)
    persist_config(db, cfg)
    if ticket.get("message"):
        log.info("ticket check: %s", ticket["message"])
        db.add_activity(
            kind="system",
            agent="desk",
            title="Ticket check",
            detail=ticket["message"],
        )

    writer = PlanBWriter(db, cfg, DATA_LOCAL / "json")
    writer.write_all()
    log.info(
        "desk starting mode=%s balance=%.2f agents_running=false notifier=%s analyst=%s",
        cfg.get("desk.mode"),
        balance,
        cfg.get("desk.notifier"),
        cfg.get("analyst.mode"),
    )

    interval = int(cfg.get("desk.pages_push_s"))
    stop = asyncio.Event()

    def _stop(*_):
        stop.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _stop)
        except NotImplementedError:
            pass

    PID_PATH.write_text(str(os.getpid()))
    try:
        await publisher_loop(writer, interval, stop)
    finally:
        try:
            PID_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        db.close()
        log.info("desk stopped at %s", datetime.now(timezone.utc).isoformat())


def main():
    parser = argparse.ArgumentParser(description="FOMO paper trading desk")
    parser.add_argument("--once", action="store_true", help="write JSON once and exit (no push)")
    args = parser.parse_args()
    if args.once:
        setup_logging()
        cfg = load()
        db = DB()
        start = float(cfg.get("desk.paper_start_stack"))
        db.paper_balance(start)
        persist_config(db, cfg)
        PlanBWriter(db, cfg, DATA_LOCAL / "json").write_all()
        db.close()
        return
    asyncio.run(run())


if __name__ == "__main__":
    main()
