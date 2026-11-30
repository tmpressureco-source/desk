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


async def publisher_loop(writer: PlanBWriter, interval: int, stop: asyncio.Event):
    from pages_publish import publish

    first = True
    while not stop.is_set():
        try:
            writer.write_all()
            result = publish(writer.data_root, message="desk pages")
            if first or result.get("pushed"):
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
