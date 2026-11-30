"""STEP 13 test 3: Analyst RULES gate, including Activity 'Analyst (rules)'."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.analyst import Analyst, rules_gate, rules_scores
from bus import Bus
from config import Config
from db import DB


def passing_pair(**over):
    pair = {
        "priceUsd": "0.001",
        "liquidityUsd": 80_000,
        "volume": {"h1": 25_000, "m5": 3_000},
        "txns": {"h1": {"buys": 150, "sells": 40}, "m5": {"buys": 20, "sells": 5}},
        "priceChange": {"m5": 0.5, "h1": 10},
    }
    pair.update(over)
    return pair


class TestGate(unittest.TestCase):
    def setUp(self):
        self.cfg = Config()
        self.assertEqual(self.cfg.get("analyst.mode"), "rules")

    def test_rules_pass_with_healthy_dex_numbers(self):
        scores = rules_scores(passing_pair(), bundled=0, cfg=self.cfg)
        self.assertGreaterEqual(scores["alive_6h"], 0.70)
        self.assertGreaterEqual(scores["organic"], 0.65)
        self.assertLessEqual(scores["chase"], 0.30)
        self.assertGreaterEqual(scores["score"], 70)
        ok, failed = rules_gate(scores, self.cfg)
        self.assertTrue(ok, failed)
        self.assertEqual(failed, [])

    def test_rules_fail_chase(self):
        scores = rules_scores(passing_pair(priceChange={"m5": 0, "h1": 80}), bundled=0, cfg=self.cfg)
        self.assertGreater(scores["chase"], 0.30)
        ok, failed = rules_gate(scores, self.cfg)
        self.assertFalse(ok)
        self.assertTrue(any("chase" in f for f in failed), failed)

    def test_rules_fail_alive(self):
        scores = rules_scores(passing_pair(volume={"h1": 0, "m5": 0}), bundled=0, cfg=self.cfg)
        self.assertLess(scores["alive_6h"], 0.70)
        ok, failed = rules_gate(scores, self.cfg)
        self.assertFalse(ok)
        self.assertTrue(any("alive" in f for f in failed), failed)

    def test_activity_says_analyst_rules(self):
        tmp = Path(tempfile.mkdtemp()) / "desk.sqlite"
        db = DB(tmp)
        bus = Bus()
        analyst = Analyst(db, self.cfg, bus, sources=None)
        audit = {
            "mint": "TestMint1111111111111111111111111111111111",
            "name": "TESTCOIN",
            "symbol": "TEST",
            "pool": "Pool111",
            "passed": True,
            "bundled": 0,
            "scan": passing_pair(),
            "layers": [],
        }

        async def go():
            return await analyst.analyze(audit, pair=passing_pair())

        result = asyncio.run(go())
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["model"], "rules")
        items = db.activity()
        self.assertTrue(items, "expected activity row")
        titles = [i["title"] for i in items]
        self.assertTrue(any("Analyst (rules)" in t for t in titles), titles)
        db.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
