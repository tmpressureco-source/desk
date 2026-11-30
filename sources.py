"""External sources used by the agents: DexScreener, Solana RPC, RugCheck, PumpPortal."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import aiohttp

from rpc import mask_rpc_text
from fields import (
    TOKEN_2022_PROGRAM,
    TOKEN_PROGRAM,
    extract_mint_info,
    extract_pair,
    pick_pumpswap_pair,
)

log = logging.getLogger("sources")

DEX_TOKENS = "https://api.dexscreener.com/tokens/v1/solana/{mints}"
RUG_REPORT = "https://api.rugcheck.xyz/v1/tokens/{mint}/report"
RUG_GRAPH = "https://api.rugcheck.xyz/v1/tokens/{mint}/insiders/graph"
PUMPPORTAL_WS = "wss://pumpportal.fun/api/data"
DEFAULT_RPC = "https://api.mainnet-beta.solana.com"

# Pump.fun bonding-curve program; exclude its token accounts from top-10.
PUMP_CURVE_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPSWAP_PROGRAM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"


class RateLimit(Exception):
    def __init__(self, source: str, retry_s: float = 30):
        super().__init__(f"{source} 429, wait {retry_s}s")
        self.source = source
        self.retry_s = retry_s


class SourceError(Exception):
    pass


class DexLimiter:
    """Stay under 250 DexScreener requests/minute (their cap is ~300)."""

    def __init__(self, max_per_min: int = 250):
        self.max = max_per_min
        self._hits: list[float] = []

    async def acquire(self):
        now = time.monotonic()
        self._hits = [t for t in self._hits if now - t < 60]
        if len(self._hits) >= self.max:
            wait = 60 - (now - self._hits[0]) + 0.05
            await asyncio.sleep(max(wait, 0.05))
        self._hits.append(time.monotonic())


class Sources:
    def __init__(self, rpc_url: str = DEFAULT_RPC, session: aiohttp.ClientSession | None = None):
        self.rpc_url = rpc_url
        self._session = session
        self.dex_limiter = DexLimiter()
        self._own_session = False

    async def __aenter__(self):
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120, sock_connect=20))
            self._own_session = True
        return self

    async def __aexit__(self, *exc):
        if self._own_session and self._session:
            await self._session.close()

    @property
    def session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("Sources must be used as an async context manager or given a session")
        return self._session

    async def dex_tokens(self, mints: list[str]) -> dict[str, dict]:
        """Return mint -> extracted PumpSwap pair (or best pair). Empty if unknown."""
        if not mints:
            return {}
        out: dict[str, dict] = {}
        # DexScreener allows comma-separated mints; keep batches modest.
        for i in range(0, len(mints), 20):
            batch = mints[i : i + 20]
            await self.dex_limiter.acquire()
            url = DEX_TOKENS.format(mints=",".join(batch))
            async with self.session.get(url) as resp:
                if resp.status == 429:
                    raise RateLimit("dexscreener", 30)
                if resp.status != 200:
                    raise SourceError(f"dexscreener HTTP {resp.status}")
                payload = await resp.json(content_type=None)
            pairs = payload if isinstance(payload, list) else []
            by_mint: dict[str, list] = {}
            for p in pairs:
                if not isinstance(p, dict):
                    continue
                mint = (p.get("baseToken") or {}).get("address")
                if mint:
                    by_mint.setdefault(mint, []).append(p)
            for mint, group in by_mint.items():
                picked = pick_pumpswap_pair(group)
                if picked:
                    out[mint] = extract_pair(picked)
        return out

    async def rpc(self, method: str, params: list, timeout: float = 30) -> Any:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        try:
            async with self.session.post(self.rpc_url, json=body, timeout=timeout) as resp:
                status = resp.status
                if status == 429:
                    raise RateLimit("rpc", 30)
                payload = await resp.json(content_type=None)
        except RateLimit:
            raise
        except Exception as e:
            raise SourceError(f"rpc {method}: {mask_rpc_text(str(e))}") from None
        if not isinstance(payload, dict):
            raise SourceError("rpc: bad payload")
        if payload.get("error"):
            err = payload["error"]
            msg = err.get("message", "") if isinstance(err, dict) else str(err)
            msg = mask_rpc_text(msg)
            if status == 429 or "429" in str(err) or "Too many requests" in msg:
                raise RateLimit("rpc", 30)
            raise SourceError(f"rpc {method}: {msg}")
        return payload.get("result")

    async def get_account_info(self, address: str) -> dict | None:
        result = await self.rpc("getAccountInfo", [address, {"encoding": "jsonParsed"}])
        if not result or result.get("value") is None:
            return None
        # wrap so extract_mint_info can use result.value...
        return {"result": result}

    async def get_token_supply(self, mint: str) -> dict | None:
        result = await self.rpc("getTokenSupply", [mint])
        if not result:
            return None
        return (result or {}).get("value") if isinstance(result, dict) else None

    async def get_token_largest(self, mint: str) -> list[dict]:
        result = await self.rpc("getTokenLargestAccounts", [mint])
        if not result:
            return []
        return (result or {}).get("value") or []

    async def get_multiple_accounts(self, addresses: list[str]) -> list:
        if not addresses:
            return []
        result = await self.rpc("getMultipleAccounts", [addresses, {"encoding": "jsonParsed"}])
        if not result:
            return [None] * len(addresses)
        return (result or {}).get("value") or [None] * len(addresses)

    async def get_token_accounts_by_owner(self, owner: str, mint: str) -> list[dict]:
        accounts = []
        for program in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
            try:
                result = await self.rpc(
                    "getTokenAccountsByOwner",
                    [owner, {"mint": mint}, {"encoding": "jsonParsed"}],
                )
                # The RPC method doesn't take program; the accounts come back for the mint.
                # Calling twice would duplicate — call once.
                val = (result or {}).get("value") or []
                accounts.extend(val)
                break
            except SourceError:
                continue
        return accounts

    async def get_program_accounts_for_mint(self, mint: str) -> tuple[list[dict], list[dict]]:
        """Layer 8: Token + Token-2022 accounts for this mint. jsonParsed."""
        token: list[dict] = []
        token2022: list[dict] = []
        # Classic token accounts are 165 bytes.
        try:
            result = await self.rpc(
                "getProgramAccounts",
                [
                    TOKEN_PROGRAM,
                    {
                        "encoding": "jsonParsed",
                        "filters": [
                            {"dataSize": 165},
                            {"memcmp": {"offset": 0, "bytes": mint}},
                        ],
                    },
                ],
                timeout=90,
            )
            token = result or []
        except Exception as e:
            raise SourceError(f"getProgramAccounts Token: {e}") from e
        try:
            result = await self.rpc(
                "getProgramAccounts",
                [
                    TOKEN_2022_PROGRAM,
                    {
                        "encoding": "jsonParsed",
                        "filters": [{"memcmp": {"offset": 0, "bytes": mint}}],
                    },
                ],
                timeout=90,
            )
            token2022 = result or []
        except Exception as e:
            raise SourceError(f"getProgramAccounts Token-2022: {e}") from e
        return token, token2022

    async def rug_report(self, mint: str) -> dict | None:
        url = RUG_REPORT.format(mint=mint)
        async with self.session.get(url) as resp:
            if resp.status == 429:
                raise RateLimit("rugcheck", 15)
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
        return data if isinstance(data, dict) else None

    async def rug_graph(self, mint: str):
        url = RUG_GRAPH.format(mint=mint)
        async with self.session.get(url) as resp:
            if resp.status == 429:
                raise RateLimit("rugcheck", 15)
            if resp.status != 200:
                return None
            return await resp.json(content_type=None)


def owner_of_parsed_account(acc: dict) -> str | None:
    try:
        info = acc["account"]["data"]["parsed"]["info"]
        return info.get("owner")
    except Exception:
        return None


def amount_of_parsed_account(acc: dict) -> int:
    try:
        info = acc["account"]["data"]["parsed"]["info"]
        tok = info.get("tokenAmount") or {}
        return int(tok.get("amount") or 0)
    except Exception:
        return 0


def delegate_of_parsed_account(acc: dict) -> str | None:
    try:
        info = acc["account"]["data"]["parsed"]["info"]
    except Exception:
        return None
    if not isinstance(info, dict):
        return None
    d = info.get("delegate")
    if d:
        return d
    for ext in info.get("extensions") or []:
        if isinstance(ext, dict) and ext.get("extension") in ("permanentDelegate", "delegate"):
            state = ext.get("state") or {}
            return state.get("delegate") or state.get("authority")
    return None
