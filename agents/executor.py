"""Executor stub. Not started in STEP 3; the night pipeline is off."""

from __future__ import annotations

import asyncio

from bus import Bus
from config import Config
from db import DB


class Executor:
    name = "executor"

    def __init__(self, db: DB, cfg: Config, bus: Bus):
        self.db = db
        self.cfg = cfg
        self.bus = bus
        self.running = False

    async def run(self):
        self.running = True
        try:
            while self.running:
                self.db.heartbeat(self.name)
                await asyncio.sleep(30)
        finally:
            self.running = False
