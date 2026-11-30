"""One asyncio desk process. Five agents + the Pages publisher, PAPER only."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

from agents.analyst import Analyst
from agents.auditor import Auditor
from agents.executor import Executor
from agents.risk import Risk
from agents.scanner import Scanner
from api import PlanBWriter
from bus import Bus
from config import Config, load
from db import DB, flatten_settings
from rpc import RPC_ALIAS, resolve_rpc_url
from sources import Sources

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
    bus = Bus()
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
    # Setting stays 'helius'; the real URL is built from HELIUS_API_KEY.
    if str(cfg.get("desk.rpc_url")) != RPC_ALIAS:
        cfg.set("desk.rpc_url", RPC_ALIAS)
        persist_config(db, cfg)
    rpc_url = resolve_rpc_url(cfg.get("desk.rpc_url"))
    agents = []
    tasks: list[asyncio.Task] = []
    try:
        async with Sources(rpc_url=rpc_url) as sources:
            scanner = Scanner(db, cfg, bus, sources)
            auditor = Auditor(db, cfg, bus, sources)
            analyst = Analyst(db, cfg, bus, sources)
            executor = Executor(db, cfg, bus, sources)
            risk = Risk(db, cfg, bus, sources)
            agents = [scanner, auditor, analyst, executor, risk]
            for a in agents:
                db.heartbeat(a.name)
            writer.agents_running = True
            writer.write_all()
            log.info(
                "desk starting mode=%s balance=%.2f agents_running=true notifier=%s analyst=%s",
                cfg.get("desk.mode"),
                balance,
                cfg.get("desk.notifier"),
                cfg.get("analyst.mode"),
            )
            for a in agents:
                tasks.append(asyncio.create_task(a.run(), name=a.name))
            tasks.append(asyncio.create_task(publisher_loop(writer, interval, stop), name="publisher"))
            await stop.wait()
    finally:
        writer.agents_running = False
        for a in agents:
            a.running = False
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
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
