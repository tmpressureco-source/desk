"""STEP 13: Auditor on a mint with freeze authority set — layer 2 red, 3–8 not checked."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.auditor import Auditor
from bus import Bus
from config import Config
from db import DB


class FrozenSources:
    """If layers 3–8 were incorrectly run, these would be called."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        async def boom(*a, **k):
            self.calls.append(name)
            raise AssertionError(f"source {name} should not be called after a red layer 2")

        return boom


class TestAuditorFreeze(unittest.TestCase):
    def test_freeze_authority_stops_at_layer_2(self):
        tmp = Path(tempfile.mkdtemp()) / "desk.sqlite"
        db = DB(tmp)
        src = FrozenSources()
        auditor = Auditor(db, Config(), Bus(), sources=src)
        mint = "FreezeMint11111111111111111111111111111111"
        mint_info = {
            "mintAuthority": None,
            "freezeAuthority": "SomeFreezeAuthority11111111111111111111111",
            "supply": "1000000000",
            "decimals": 6,
        }
        scan = {
            "mint": mint,
            "name": "FROZEN",
            "symbol": "FRZ",
            "pool": "PoolFreeze",
            "liquidityUsd": 80_000,
            "migratedAt": "2026-11-30T00:00:00+00:00",
        }

        async def go():
            return await auditor.audit(scan, mint_info=mint_info, report={}, graph=[])

        result = asyncio.run(go())
        self.assertFalse(result["passed"])
        layers = result["layers"]
        self.assertEqual(len(layers), 8)
        self.assertEqual(layers[0]["n"], 1)
        self.assertTrue(layers[0]["pass"])
        self.assertEqual(layers[0]["value"], "Revoked")
        self.assertEqual(layers[1]["n"], 2)
        self.assertFalse(layers[1]["pass"])
        self.assertEqual(layers[1]["value"], "freeze not revoked")
        for layer in layers[2:]:
            self.assertIsNone(layer["pass"], layer)
            self.assertEqual(layer["value"], "not checked")
        self.assertEqual(result["layersChecked"], 2)
        self.assertEqual(src.calls, [])
        db.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
