"""STEP 13 test 5: ticket bump vs skip, skip warning, $40k liq cap $800."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.executor import Executor, compute_ticket
from bus import Bus
from config import Config
from db import DB


class TestTicketMath(unittest.TestCase):
    def test_stack_200_bump_to_min_ticket(self):
        cfg = Config()
        self.assertEqual(cfg.get("executor.below_min"), "bump")
        s = compute_ticket(cfg, stack=200.0, liquidity_usd=100_000)
        self.assertFalse(s["skipped"], s)
        self.assertTrue(s["bumped"], s)
        self.assertAlmostEqual(s["ticket_usd"], 47.50)
        self.assertAlmostEqual(s["raw_ticket_usd"], 16.0)
        self.assertIn("tickets bumped to $47.50", s["reason"])
        self.assertAlmostEqual(s["effective_stack_pct"], 23.75)

    def test_stack_16_cannot_bump(self):
        cfg = Config()
        s = compute_ticket(cfg, stack=16.0, liquidity_usd=100_000)
        self.assertTrue(s["skipped"], s)
        self.assertIn("under min ticket", s["reason"])

    def test_skip_mode_warns(self):
        cfg = Config()
        cfg.set("executor.below_min", "skip")
        s = compute_ticket(cfg, stack=200.0, liquidity_usd=100_000)
        self.assertTrue(s["skipped"], s)
        self.assertIn("skipped", s["reason"])
        # ticket_check warning at night start
        check = cfg.ticket_check(200.0)
        self.assertTrue(check["warn"])
        self.assertIn("every coin will be skipped", check["message"])

    def test_40k_liq_caps_at_800(self):
        cfg = Config()
        # Large stack so 8% would exceed the 2% pool cap.
        s = compute_ticket(cfg, stack=40_000.0, liquidity_usd=40_000.0)
        self.assertFalse(s["skipped"], s)
        self.assertAlmostEqual(s["liq_cap_usd"], 800.0)
        self.assertAlmostEqual(s["ticket_usd"], 800.0)


class TestExecutorFill(unittest.TestCase):
    def test_paper_fill_does_not_call_a_broker(self):
        tmp = Path(tempfile.mkdtemp()) / "desk.sqlite"
        db = DB(tmp)
        cfg = Config()
        db.set_paper_balance(200.0)
        ex = Executor(db, cfg, Bus(), sources=None)
        analysis = {
            "mint": "ExecMint111111111111111111111111111111111",
            "name": "EXEC",
            "symbol": "EXEC",
            "priceUsd": 0.01,
            "liquidityUsd": 80_000,
            "scan": {"priceUsd": 0.01, "liquidityUsd": 80_000},
        }

        async def go():
            with patch("agents.executor.send_paper", new_callable=AsyncMock) as mock_send:
                mock_send.return_value = {"id": "fake"}
                result = await ex.execute(analysis, pair=analysis["scan"])
                self.assertEqual(result["status"], "filled")
                self.assertAlmostEqual(result["size_usd"], 47.50)
                self.assertTrue(mock_send.called)
                text = mock_send.call_args.args[0]
                self.assertTrue(text.startswith("PAPER · BUY"))
                # balance reserved
                self.assertAlmostEqual(db.paper_balance(200.0), 200.0 - 47.50)
                pos = db.open_position_for(analysis["mint"])
                self.assertIsNotNone(pos)
                self.assertEqual(pos["mode"], "PAPER")
                return result

        asyncio.run(go())
        db.close()

    def test_live_mode_never_fills(self):
        tmp = Path(tempfile.mkdtemp()) / "desk.sqlite"
        db = DB(tmp)
        cfg = Config()
        cfg.set("desk.mode", "LIVE")
        ex = Executor(db, cfg, Bus(), sources=None)

        async def go():
            with patch("agents.executor.send_paper", new_callable=AsyncMock) as mock_send:
                result = await ex.execute({"mint": "x", "name": "x", "priceUsd": 1, "scan": {}})
                self.assertEqual(result["status"], "skipped")
                self.assertIn("PAPER", result["reason"])
                self.assertFalse(mock_send.called)

        asyncio.run(go())
        db.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
