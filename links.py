"""FOMO links used by every push, button, Account tab, and morning Page.

Never shorten, wrap, or redirect these URLs. Every FOMO URL carries r=savipww
(SIGNUP_URL has it as /r/savipww). coin_url on an unknown chain logs and
returns SIGNUP_URL.
"""

from __future__ import annotations

import logging

log = logging.getLogger("links")

SIGNUP_URL = "https://fomo.family/r/savipww"

CHAIN_ID = {
    "solana": 1399811149,
    "base": 8453,
    "bnb": 56,
    "bsc": 56,
    "monad": 143,
    "robinhood": 4663,
    "arc": 5042,
    "ethereum": 1,
    "eth": 1,
}


def coin_url(address: str, chain: str = "solana") -> str:
    """Direct FOMO coin link. Unknown chain logs and returns SIGNUP_URL."""
    if chain not in CHAIN_ID:
        log.warning("unknown chain %r; coin_url returning SIGNUP_URL", chain)
        return SIGNUP_URL
    return f"https://fomo.family/coin?address={address}&chainId={CHAIN_ID[chain]}&r=savipww&source=share_link"


def profile_url(h: str) -> str:
    """Public FOMO profile link. h may include a leading @."""
    h = (h or "").strip().lstrip("@")
    return f"https://fomo.family/profile/{h}?source=share_link&r=savipww"
