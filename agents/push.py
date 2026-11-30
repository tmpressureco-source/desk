"""iMessage helper for PAPER buys/exits. Retries, then the caller still fills."""

from __future__ import annotations

import asyncio
import logging

import notifier
from notifier import NotifierConfigError, NotifierSendError

log = logging.getLogger("push")


async def send_paper(text: str, mint: str | None = None, chain: str = "solana", retries: int = 3):
    """Send one iMessage. Returns the API object or None after retries fail."""
    last = None
    for attempt in range(max(1, retries)):
        try:
            return await asyncio.to_thread(notifier.send, text, mint, chain)
        except (NotifierSendError, NotifierConfigError, OSError) as e:
            last = e
            log.warning("imessage attempt %s/%s failed: %s", attempt + 1, retries, e)
            if attempt + 1 < retries:
                await asyncio.sleep(1.5 * (attempt + 1))
    log.error("imessage failed after %s attempts: %s", retries, last)
    return None
