"""In-process asyncio queues between agents. One process, not routines."""

from __future__ import annotations

import asyncio
from typing import Any


class Bus:
    def __init__(self):
        self.auditor: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.analyst: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.executor: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def publish(self, topic: str, payload: dict[str, Any]):
        queue = getattr(self, topic, None)
        if queue is None:
            raise KeyError(f"unknown bus topic {topic}")
        await queue.put(payload)

    async def emit(self, event: dict[str, Any]):
        await self.events.put(event)
