"""Analyst, agent 3 of 5. RULES mode (Jev skipped). Never trades."""

from __future__ import annotations

import asyncio

from agents.common import clamp, now_iso, setup_agent_log
from bus import Bus
from config import Config
from db import DB
from sources import RateLimit, Sources

log = setup_agent_log("analyst")


def rules_scores(pair: dict, bundled: int | None, cfg: Config) -> dict:
    """Four 0–1 scores from DexScreener-shaped numbers + bundled size.

    alive   — hourly volume vs analyst.rules.alive_volume_h1
    organic — hourly buys vs organic_buys_h1, minus a penalty when the
              bundled group is at least bundled_penalty_wallets
    flush   — 1 if the 5-minute print has not dropped; 0 when the drop
              reaches flush_drop_m5_pct
    chase   — 1 when h1 % change reaches chase_h1_pct (already pumped)
    """
    rules = cfg.data["analyst"]["rules"]
    vol_h1 = float(((pair or {}).get("volume") or {}).get("h1") or 0)
    buys_h1 = float((((pair or {}).get("txns") or {}).get("h1") or {}).get("buys") or 0)
    chg = (pair or {}).get("priceChange") or {}
    try:
        m5 = float(chg.get("m5") or 0)
    except (TypeError, ValueError):
        m5 = 0.0
    try:
        h1 = float(chg.get("h1") or 0)
    except (TypeError, ValueError):
        h1 = 0.0

    alive_den = max(float(rules["alive_volume_h1"]), 1e-9)
    buy_den = max(float(rules["organic_buys_h1"]), 1e-9)
    flush_den = max(float(rules["flush_drop_m5_pct"]), 1e-9)
    chase_den = max(float(rules["chase_h1_pct"]), 1e-9)

    alive = clamp(vol_h1 / alive_den, 0.0, 1.0)
    organic = clamp(buys_h1 / buy_den, 0.0, 1.0)
    if bundled is not None and bundled >= int(rules["bundled_penalty_wallets"]):
        organic = clamp(organic * (1.0 - float(rules["bundled_penalty"])), 0.0, 1.0)
    drop = max(0.0, -m5)
    flush = clamp(1.0 - drop / flush_den, 0.0, 1.0)
    chase = clamp(max(0.0, h1) / chase_den, 0.0, 1.0)
    score = int(round(100 * (alive + organic + flush + (1.0 - chase)) / 4.0))
    return {
        "alive_6h": alive,
        "organic": organic,
        "flush": flush,
        "chase": chase,
        "score": score,
        "volume_h1": vol_h1,
        "buys_h1": buys_h1,
        "price_change_m5": m5,
        "price_change_h1": h1,
        "bundled": bundled,
    }


def rules_gate(scores: dict, cfg: Config) -> tuple[bool, list[str]]:
    failed = []
    if scores["alive_6h"] < float(cfg.get("analyst.min_alive_6h")):
        failed.append(f"alive {scores['alive_6h']:.2f} < {float(cfg.get('analyst.min_alive_6h')):.2f}")
    if scores["organic"] < float(cfg.get("analyst.min_organic")):
        failed.append(f"organic {scores['organic']:.2f} < {float(cfg.get('analyst.min_organic')):.2f}")
    if scores["chase"] > float(cfg.get("analyst.max_chase")):
        failed.append(f"chase {scores['chase']:.2f} > {float(cfg.get('analyst.max_chase')):.2f}")
    if scores["score"] < int(cfg.get("analyst.min_score")):
        failed.append(f"score {scores['score']} < {int(cfg.get('analyst.min_score'))}")
    return (len(failed) == 0), failed


class Analyst:
    name = "analyst"

    def __init__(self, db: DB, cfg: Config, bus: Bus, sources: Sources | None = None):
        self.db = db
        self.cfg = cfg
        self.bus = bus
        self.sources = sources
        self.running = False

    async def run(self):
        self.running = True
        while self.running:
            try:
                item = await asyncio.wait_for(self.bus.analyst.get(), timeout=15)
            except asyncio.TimeoutError:
                self.db.heartbeat(self.name)
                continue
            except asyncio.CancelledError:
                raise
            try:
                await self.analyze(item)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("analyze failed %s", (item or {}).get("mint"))
            self.db.heartbeat(self.name)

    async def analyze(self, audit: dict, pair: dict | None = None) -> dict:
        mint = audit["mint"]
        name = audit.get("name") or (audit.get("scan") or {}).get("name") or mint[:8]
        mode = str(self.cfg.get("analyst.mode"))
        ts = now_iso()
        scan = audit.get("scan") or {}

        if mode != "rules":
            # Jev was skipped; do not call an external model.
            result = {
                "agent": "analyst",
                "mint": mint,
                "name": name,
                "ts": ts,
                "model": mode,
                "score": 0,
                "passed": False,
                "failed": [f"analyst mode {mode} is not configured"],
                "answers": {},
            }
            self._store(result)
            return result

        if pair is None:
            pair = await self._refresh_pair(mint, scan)

        bundled = audit.get("bundled")
        if bundled is None:
            for layer in audit.get("layers") or []:
                if layer.get("n") == 7:
                    val = layer.get("value")
                    if val in ("None", None):
                        bundled = 0
                    else:
                        try:
                            bundled = int(val)
                        except (TypeError, ValueError):
                            bundled = None
        scores = rules_scores(pair or {}, bundled, self.cfg)
        passed, failed = rules_gate(scores, self.cfg)
        result = {
            "agent": "analyst",
            "mint": mint,
            "name": name,
            "symbol": audit.get("symbol") or scan.get("symbol"),
            "pool": audit.get("pool") or scan.get("pool"),
            "ts": ts,
            "model": "rules",
            "score": scores["score"],
            "passed": passed,
            "failed": failed,
            "answers": scores,
            "priceUsd": (pair or {}).get("priceUsd") or scan.get("priceUsd"),
            "liquidityUsd": (pair or {}).get("liquidityUsd") or scan.get("liquidityUsd"),
            "scan": scan,
            "audit": {"layersChecked": audit.get("layersChecked"), "holders": audit.get("holders")},
        }
        self._store(result)
        title = f"Analyst (rules) · {name} · {scores['score']}"
        if passed:
            self.db.add_activity(
                kind="analysis_pass",
                mint=mint,
                name=name,
                agent="analyst",
                title=title,
                detail="passed",
                pct=scores["score"],
            )
            await self.bus.publish("executor", result)
        else:
            self.db.add_activity(
                kind="analysis_reject",
                mint=mint,
                name=name,
                agent="analyst",
                title=title,
                detail=" · ".join(failed) or "rejected",
                pct=scores["score"],
            )
            # push_rejects is false: no iMessage on rejects.
        return result

    def _store(self, result: dict):
        self.db.add_analysis(
            mint=result["mint"],
            ts=result["ts"],
            model=result["model"],
            score=result["score"],
            passed=result["passed"],
            failed=result.get("failed"),
            answers=result.get("answers"),
            input_tokens=0,
            payload=result,
        )
        log.info(
            "%s %s score=%s passed=%s failed=%s",
            result["mint"],
            result["model"],
            result["score"],
            result["passed"],
            result.get("failed"),
        )

    async def _refresh_pair(self, mint: str, scan: dict) -> dict:
        if self.sources is not None:
            try:
                pairs = await self.sources.dex_tokens([mint])
                if mint in pairs:
                    return pairs[mint]
            except RateLimit:
                log.info("analyst dex 429, using scan snapshot for %s", mint[:8])
            except Exception:
                log.exception("analyst dex refresh failed %s", mint[:8])
        # Fall back to fields already on the scanner payload (tests inject these).
        if scan.get("volume") or scan.get("txns") or scan.get("priceChange"):
            return scan
        return {
            "priceUsd": scan.get("priceUsd"),
            "liquidityUsd": scan.get("liquidityUsd"),
            "volume": scan.get("volume") or {},
            "txns": scan.get("txns") or {},
            "priceChange": {"h1": scan.get("h1ChangePct"), "m5": None},
        }
