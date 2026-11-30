"""
fields.py — draft field map from STEP 2 raw samples.

Rule: only keys actually seen in saved JSON. Never guess a missing key.
Raw samples live in logs/raw/. The live mint used for most samples:

  Dx7YzRpxZa1yDDvRZSMnXhrkbavhdSxj6JnKuQMpump  (AI BUBBLE / BUBBLE)
  PumpPortal migration received 2026-11-29 23:39 America/Los_Angeles

Insiders-graph *schema* was empty (`[]`) for that mint. A nonempty schema
sample was saved separately from a different mint (see GRAPH_SCHEMA_MINT).
Do not treat that sample as data for the live coin.

Important mismatches vs the master prompt:
  - PumpPortal `pool` is the literal string "pump-amm", not a base58 pair
    address. The PumpSwap pair is DexScreener `pairAddress` (and RugCheck
    `markets[].pubkey`). Layer 5 must match on that pair address, not on
    PumpPortal `pool`.
  - PumpPortal has no `creator` field. Creator comes from RugCheck `creator`.
  - RugCheck insiders graph has `links` (source/target), not `edges`.
  - RugCheck has `lp.lpLockedPct` but no key named burned / lpBurnedPct.
"""

from __future__ import annotations

from typing import Any

# Path hints (not loaded at import time)
RAW_DIR = "logs/raw"

LIVE_MINT = "Dx7YzRpxZa1yDDvRZSMnXhrkbavhdSxj6JnKuQMpump"
GRAPH_SCHEMA_MINT = "CcpN5RXTEjbRqbtuHoxyiMZorzsghbfpeyYQjSvTgS27"

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"


def _get(obj: Any, path: str, default=None):
    """Walk a dotted path, including list indexes like markets.0.lp.lpLockedPct.
    Returns default if any step is missing. Does not invent keys."""
    cur = obj
    for part in path.split("."):
        if cur is None:
            return default
        if part.isdigit():
            idx = int(part)
            if not isinstance(cur, list) or idx >= len(cur):
                return default
            cur = cur[idx]
        elif isinstance(cur, dict):
            if part not in cur:
                return default
            cur = cur[part]
        else:
            return default
    return cur


# ---------------------------------------------------------------------------
# Mapping table
# field agents need -> (source, exact key path, observed value type / notes)
# path None means the key was not present in the raw sample.
# ---------------------------------------------------------------------------

MAPPING = {
    # --- PumpPortal subscribeMigration message (pumpportal_migration.json) ---
    "migration.signature": {
        "source": "pumpportal",
        "path": "signature",
        "found": True,
        "notes": "base58 tx signature",
    },
    "migration.mint": {
        "source": "pumpportal",
        "path": "mint",
        "found": True,
        "notes": "base58 mint",
    },
    "migration.txType": {
        "source": "pumpportal",
        "path": "txType",
        "found": True,
        "notes": "observed value: 'migrate'",
    },
    "migration.pool": {
        "source": "pumpportal",
        "path": "pool",
        "found": True,
        "notes": "observed value is the literal string 'pump-amm', NOT a base58 pool address",
    },
    "migration.creator": {
        "source": "pumpportal",
        "path": None,
        "found": False,
        "notes": "no creator/dev/wallet key in the migration message; store null",
    },
    # --- DexScreener GET /tokens/v1/solana/{mint} (array of pairs) ---
    # Use the pumpswap pair (dexId == 'pumpswap'); if several, highest liquidity.usd
    "pair.dexId": {"source": "dexscreener", "path": "dexId", "found": True},
    "pair.pairAddress": {
        "source": "dexscreener",
        "path": "pairAddress",
        "found": True,
        "notes": "this is the PumpSwap pool address to keep as 'pool'",
    },
    "pair.priceUsd": {"source": "dexscreener", "path": "priceUsd", "found": True, "notes": "string"},
    "pair.liquidity.usd": {"source": "dexscreener", "path": "liquidity.usd", "found": True, "notes": "number"},
    "pair.marketCap": {"source": "dexscreener", "path": "marketCap", "found": True},
    "pair.fdv": {"source": "dexscreener", "path": "fdv", "found": True},
    "pair.volume.m5": {"source": "dexscreener", "path": "volume.m5", "found": True},
    "pair.volume.h1": {"source": "dexscreener", "path": "volume.h1", "found": True},
    "pair.volume.h24": {"source": "dexscreener", "path": "volume.h24", "found": True},
    "pair.txns.m5.buys": {"source": "dexscreener", "path": "txns.m5.buys", "found": True},
    "pair.txns.m5.sells": {"source": "dexscreener", "path": "txns.m5.sells", "found": True},
    "pair.txns.h1.buys": {"source": "dexscreener", "path": "txns.h1.buys", "found": True},
    "pair.txns.h1.sells": {"source": "dexscreener", "path": "txns.h1.sells", "found": True},
    "pair.priceChange.m5": {"source": "dexscreener", "path": "priceChange.m5", "found": True},
    "pair.priceChange.h1": {"source": "dexscreener", "path": "priceChange.h1", "found": True},
    "pair.priceChange.h24": {"source": "dexscreener", "path": "priceChange.h24", "found": True},
    "pair.pairCreatedAt": {
        "source": "dexscreener",
        "path": "pairCreatedAt",
        "found": True,
        "notes": "unix ms",
    },
    "pair.baseToken.address": {"source": "dexscreener", "path": "baseToken.address", "found": True},
    "pair.baseToken.name": {"source": "dexscreener", "path": "baseToken.name", "found": True},
    "pair.baseToken.symbol": {"source": "dexscreener", "path": "baseToken.symbol", "found": True},
    "pair.chainId": {"source": "dexscreener", "path": "chainId", "found": True},
    # --- RPC getAccountInfo(mint, jsonParsed) ---
    "mint.mintAuthority": {
        "source": "rpc_getAccountInfo",
        "path": "result.value.data.parsed.info.mintAuthority",
        "found": True,
        "notes": "null means revoked",
    },
    "mint.freezeAuthority": {
        "source": "rpc_getAccountInfo",
        "path": "result.value.data.parsed.info.freezeAuthority",
        "found": True,
        "notes": "null means revoked",
    },
    "mint.supply": {
        "source": "rpc_getAccountInfo",
        "path": "result.value.data.parsed.info.supply",
        "found": True,
        "notes": "string, raw integer",
    },
    "mint.decimals": {
        "source": "rpc_getAccountInfo",
        "path": "result.value.data.parsed.info.decimals",
        "found": True,
    },
    "mint.isInitialized": {
        "source": "rpc_getAccountInfo",
        "path": "result.value.data.parsed.info.isInitialized",
        "found": True,
    },
    "mint.tokenProgram": {
        "source": "rpc_getAccountInfo",
        "path": "result.value.owner",
        "found": True,
        "notes": "this live mint is Token-2022 (TokenzQdB...)",
    },
    # --- RPC getTokenSupply ---
    "supply.amount": {"source": "rpc_getTokenSupply", "path": "result.value.amount", "found": True},
    "supply.decimals": {"source": "rpc_getTokenSupply", "path": "result.value.decimals", "found": True},
    "supply.uiAmount": {"source": "rpc_getTokenSupply", "path": "result.value.uiAmount", "found": True},
    "supply.uiAmountString": {
        "source": "rpc_getTokenSupply",
        "path": "result.value.uiAmountString",
        "found": True,
    },
    # --- RPC getTokenLargestAccounts ---
    "largestAccounts": {
        "source": "rpc_getTokenLargestAccounts",
        "path": None,
        "found": False,
        "notes": "default public RPC returned 429 Too many requests; keys not observed on this mint",
    },
    # --- RPC getProgramAccounts jsonParsed (layer 8) ---
    "tokenAccount.pubkey": {
        "source": "rpc_getProgramAccounts",
        "path": "pubkey",
        "found": True,
    },
    "tokenAccount.owner": {
        "source": "rpc_getProgramAccounts",
        "path": "account.data.parsed.info.owner",
        "found": True,
        "notes": "wallet that owns the token account",
    },
    "tokenAccount.mint": {
        "source": "rpc_getProgramAccounts",
        "path": "account.data.parsed.info.mint",
        "found": True,
    },
    "tokenAccount.state": {
        "source": "rpc_getProgramAccounts",
        "path": "account.data.parsed.info.state",
        "found": True,
        "notes": "observed: 'initialized'",
    },
    "tokenAccount.amount": {
        "source": "rpc_getProgramAccounts",
        "path": "account.data.parsed.info.tokenAmount.amount",
        "found": True,
    },
    "tokenAccount.uiAmount": {
        "source": "rpc_getProgramAccounts",
        "path": "account.data.parsed.info.tokenAmount.uiAmount",
        "found": True,
    },
    "tokenAccount.delegate": {
        "source": "rpc_getProgramAccounts",
        "path": None,
        "found": False,
        "notes": (
            "168 Token-2022 accounts for the live mint: info keys were "
            "extensions, isNative, mint, owner, state, tokenAmount only. "
            "No 'delegate' or 'delegatedAmount' key was present on any account. "
            "Classic Token jsonParsed often includes those keys; not observed here."
        ),
    },
    "tokenAccount.extensions": {
        "source": "rpc_getProgramAccounts",
        "path": "account.data.parsed.info.extensions",
        "found": True,
        "notes": "list of {extension: name, state?: ...}; observed only immutableOwner",
    },
    # --- RugCheck report ---
    "rugcheck.creator": {"source": "rugcheck_report", "path": "creator", "found": True},
    "rugcheck.creatorBalance": {"source": "rugcheck_report", "path": "creatorBalance", "found": True},
    "rugcheck.mintAuthority": {"source": "rugcheck_report", "path": "mintAuthority", "found": True},
    "rugcheck.freezeAuthority": {"source": "rugcheck_report", "path": "freezeAuthority", "found": True},
    "rugcheck.token.supply": {"source": "rugcheck_report", "path": "token.supply", "found": True},
    "rugcheck.token.decimals": {"source": "rugcheck_report", "path": "token.decimals", "found": True},
    "rugcheck.tokenProgram": {"source": "rugcheck_report", "path": "tokenProgram", "found": True},
    "rugcheck.tokenMeta.name": {"source": "rugcheck_report", "path": "tokenMeta.name", "found": True},
    "rugcheck.tokenMeta.symbol": {"source": "rugcheck_report", "path": "tokenMeta.symbol", "found": True},
    "rugcheck.topHolders": {
        "source": "rugcheck_report",
        "path": "topHolders",
        "found": True,
        "notes": "list of {address, amount, decimals, pct, uiAmount, uiAmountString, owner, insider}",
    },
    "rugcheck.totalHolders": {"source": "rugcheck_report", "path": "totalHolders", "found": True},
    "rugcheck.markets": {"source": "rugcheck_report", "path": "markets", "found": True},
    "rugcheck.market.pubkey": {
        "source": "rugcheck_report",
        "path": "markets[].pubkey",
        "found": True,
        "notes": "match to DexScreener pairAddress",
    },
    "rugcheck.market.marketType": {
        "source": "rugcheck_report",
        "path": "markets[].marketType",
        "found": True,
        "notes": "observed: 'pump_fun_amm'",
    },
    "rugcheck.lp.lpLockedPct": {
        "source": "rugcheck_report",
        "path": "markets[].lp.lpLockedPct",
        "found": True,
        "notes": "number 0-100; this is the locked percent",
    },
    "rugcheck.lp.lpLocked": {"source": "rugcheck_report", "path": "markets[].lp.lpLocked", "found": True},
    "rugcheck.lp.lpUnlocked": {"source": "rugcheck_report", "path": "markets[].lp.lpUnlocked", "found": True},
    "rugcheck.lp.lpLockedUSD": {"source": "rugcheck_report", "path": "markets[].lp.lpLockedUSD", "found": True},
    "rugcheck.lp.burnedPct": {
        "source": "rugcheck_report",
        "path": None,
        "found": False,
        "notes": (
            "no key named burned, lpBurned, or lpBurnedPct. Related observed keys: "
            "lp.currentSupply, lp.lpCurrentSupply, lp.lpTotalSupply, mintLPAccount.supply "
            "(this sample: currentSupply=0, mintLPAccount.supply=0, lpLockedPct=100). "
            "Do not treat those as a burned-percent field."
        ),
    },
    "rugcheck.graphInsidersDetected": {
        "source": "rugcheck_report",
        "path": "graphInsidersDetected",
        "found": True,
    },
    "rugcheck.insiderNetworks": {
        "source": "rugcheck_report",
        "path": "insiderNetworks",
        "found": True,
        "notes": "observed null on the live mint",
    },
    # --- RugCheck insiders graph ---
    "graph.live_mint": {
        "source": "rugcheck_insiders_graph",
        "path": None,
        "found": False,
        "notes": "GET .../insiders/graph for the live mint returned HTTP 200 body []",
    },
    "graph.networks": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "$ (top-level JSON array)",
        "found": True,
        "notes": f"schema from mint {GRAPH_SCHEMA_MINT}, not the live mint",
    },
    "graph.net_id": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].net_id",
        "found": True,
    },
    "graph.network_type": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].network_type",
        "found": True,
        "notes": "observed: 'transfer'",
    },
    "graph.nodes": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].nodes",
        "found": True,
        "notes": "each node: {id, participant, holdings}",
    },
    "graph.nodes.id": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].nodes[].id",
        "found": True,
        "notes": "wallet address",
    },
    "graph.nodes.participant": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].nodes[].participant",
        "found": True,
    },
    "graph.nodes.holdings": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].nodes[].holdings",
        "found": True,
        "notes": "raw token amount; 0 or missing should be dropped when filtering holders",
    },
    "graph.links": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].links",
        "found": True,
        "notes": "THIS is the edge list. Each link: {source, target}. There is no 'edges' key.",
    },
    "graph.links.source": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].links[].source",
        "found": True,
    },
    "graph.links.target": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].links[].target",
        "found": True,
    },
    "graph.relatedMint": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": "[].relatedMint",
        "found": True,
        "notes": "key exists; observed value was null",
    },
    "graph.edges": {
        "source": "rugcheck_insiders_graph_schema_sample",
        "path": None,
        "found": False,
        "notes": "no 'edges' key anywhere in the nonempty schema sample; use links",
    },
}


def pick_pumpswap_pair(dex_payload: Any) -> dict | None:
    """DexScreener /tokens/v1/solana/{mint} returns a list of pairs.
    Prefer dexId == 'pumpswap', then highest liquidity.usd. None if unknown."""
    if not isinstance(dex_payload, list) or not dex_payload:
        return None
    pumpswap = [p for p in dex_payload if isinstance(p, dict) and p.get("dexId") == "pumpswap"]
    pool = pumpswap or [p for p in dex_payload if isinstance(p, dict)]
    if not pool:
        return None

    def liq(p):
        v = _get(p, "liquidity.usd")
        return v if isinstance(v, (int, float)) else -1

    return max(pool, key=liq)


def market_for_pool(report: dict, pair_address: str) -> dict | None:
    """RugCheck market whose pubkey equals the DexScreener pairAddress."""
    if not isinstance(report, dict) or not pair_address:
        return None
    for m in report.get("markets") or []:
        if isinstance(m, dict) and m.get("pubkey") == pair_address:
            return m
    return None


def lp_locked_pct(report: dict, pair_address: str):
    """Return lp.lpLockedPct for the matching market, or None if missing."""
    market = market_for_pool(report, pair_address)
    if not market:
        return None
    lp = market.get("lp")
    if not isinstance(lp, dict) or "lpLockedPct" not in lp:
        return None
    return lp.get("lpLockedPct")


def extract_migration(msg: dict) -> dict:
    return {
        "signature": msg.get("signature"),
        "mint": msg.get("mint"),
        "txType": msg.get("txType"),
        "pool": msg.get("pool"),  # likely 'pump-amm', not a pair address
        "creator": None,  # not in the PumpPortal message
    }


def extract_pair(pair: dict) -> dict:
    return {
        "dexId": pair.get("dexId"),
        "pairAddress": pair.get("pairAddress"),
        "priceUsd": pair.get("priceUsd"),
        "liquidityUsd": _get(pair, "liquidity.usd"),
        "marketCap": pair.get("marketCap"),
        "volume": {
            "m5": _get(pair, "volume.m5"),
            "h1": _get(pair, "volume.h1"),
            "h24": _get(pair, "volume.h24"),
        },
        "txns": {
            "m5": {"buys": _get(pair, "txns.m5.buys"), "sells": _get(pair, "txns.m5.sells")},
            "h1": {"buys": _get(pair, "txns.h1.buys"), "sells": _get(pair, "txns.h1.sells")},
        },
        "priceChange": {
            "m5": _get(pair, "priceChange.m5"),
            "h1": _get(pair, "priceChange.h1"),
            "h24": _get(pair, "priceChange.h24"),
        },
        "pairCreatedAt": pair.get("pairCreatedAt"),
        "name": _get(pair, "baseToken.name"),
        "symbol": _get(pair, "baseToken.symbol"),
        "mint": _get(pair, "baseToken.address"),
    }


def extract_mint_info(rpc_account: dict) -> dict:
    info = _get(rpc_account, "result.value.data.parsed.info") or {}
    return {
        "mintAuthority": info.get("mintAuthority") if "mintAuthority" in info else None,
        "freezeAuthority": info.get("freezeAuthority") if "freezeAuthority" in info else None,
        "supply": info.get("supply"),
        "decimals": info.get("decimals"),
        "tokenProgram": _get(rpc_account, "result.value.owner"),
        "isInitialized": info.get("isInitialized"),
    }


def bundled_group_size(graph_payload) -> int | None:
    """Biggest connected component among nodes that hold this mint.

    Returns None if the graph is missing or has no links key (empty list
    is a valid graph with size 0, not 'no data').
    Uses `links`, not `edges` — `edges` was not in the raw schema.
    """
    if graph_payload is None:
        return None
    if graph_payload == []:
        return 0
    if not isinstance(graph_payload, list):
        return None

    # Union of all networks? Auditor says: nodes = wallets, edges = who
    # funded or sent tokens. A group = holders joined by edges (component).
    # Bundled = size of the biggest group. We treat each network in the
    # top-level list as a candidate group, and also compute components
    # inside a network in case a network is not already one component.
    best = 0
    saw_links_key = False
    for net in graph_payload:
        if not isinstance(net, dict):
            continue
        if "links" in net:
            saw_links_key = True
        nodes = [n for n in (net.get("nodes") or []) if isinstance(n, dict)]
        holders = {n["id"] for n in nodes if n.get("id") and (n.get("holdings") or 0) > 0}
        if not holders:
            continue
        parent = {w: w for w in holders}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for link in net.get("links") or []:
            if not isinstance(link, dict):
                continue
            a, b = link.get("source"), link.get("target")
            if a in holders and b in holders:
                union(a, b)
        sizes = {}
        for w in holders:
            r = find(w)
            sizes[r] = sizes.get(r, 0) + 1
        if sizes:
            best = max(best, max(sizes.values()))
        else:
            best = max(best, 1)
    if not saw_links_key:
        return None  # no data: bundles
    return best


def mapping_table_rows() -> list[tuple[str, str, str, str]]:
    """Rows for a human table: field, source, exact key, found?"""
    rows = []
    for field, meta in MAPPING.items():
        path = meta["path"] if meta["path"] is not None else "NOT FOUND"
        found = "yes" if meta["found"] else "no (null)"
        notes = meta.get("notes") or ""
        rows.append((field, meta["source"], path, found + (f" — {notes}" if notes else "")))
    return rows


if __name__ == "__main__":
    for field, source, path, found in mapping_table_rows():
        print(f"{field:32} {source:42} {path:48} {found}")
