"""STEP 13 test 4: Risk trail, stop, timeout, never loosen an open stop."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.risk import Risk, allowed_stop, decide, pnl_pct, should_arm_trail, timed_out
from bus import Bus
from config import Config
from db import DB


def pos(**kw):
    now = datetime.now(timezone.utc).isoformat()
    base = {
        "id": 1,
        "mint": "RiskMint111111111111111111111111111111111",
        "name": "RISK",
        "mode": "PAPER",
        "status": "open",
        "opened_at": now,
        "entry_price": 1.0,
        "peak_price": 1.0,
        "size_usd": 47.50,
        "stop_pct": 6.0,
        "trail_pct": 12.0,
        "trail_active": 0,
        "link": "https://fomo.family/r/savipww",
    }
    base.update(kw)
    return base


class TestRiskHelpers(unittest.TestCase):
    def test_loosening_stop_never_moves_open_stop_down(self):
        # new -8% is looser than open -6%; keep 6.
        self.assertEqual(allowed_stop(6.0, 8.0), 6.0)
        # tightening to 4% is allowed
        self.assertEqual(allowed_stop(6.0, 4.0), 4.0)
        # same stays
        self.assertEqual(allowed_stop(6.0, 6.0), 6.0)

    def test_stop_fires_at_minus_6_1(self):
        d = decide(pos(), 0.939)  # -6.1%
        self.assertEqual(d["reason"], "stop")

    def test_stop_does_not_fire_just_inside(self):
        d = decide(pos(), 0.941)  # -5.9%
        self.assertIsNone(d["reason"])

    def test_trail_25_then_13_off_top(self):
        p = pos(peak_price=1.0, trail_active=0)
        self.assertTrue(should_arm_trail(p, 1.25, trail_start_pct=20))
        armed = {**p, "trail_active": 1, "peak_price": 1.25}
        # 13% off 1.25 = 1.0875; trail is 12% off top (1.10)
        d = decide(armed, 1.25 * 0.87)
        self.assertEqual(d["reason"], "trail")
        # 11% off top should still hold
        d_hold = decide(armed, 1.25 * 0.89)
        self.assertIsNone(d_hold["reason"])

    def test_timeout_3h_plus_4pct(self):
        opened = datetime.now(timezone.utc) - timedelta(hours=3, minutes=1)
        p = pos(opened_at=opened.isoformat())
        now = datetime.now(timezone.utc)
        self.assertTrue(timed_out(p, now, timeout_h=3, timeout_min_gain_pct=5, price=1.04))
        self.assertFalse(timed_out(p, now, timeout_h=3, timeout_min_gain_pct=5, price=1.06))
        # too new
        fresh = pos()
        self.assertFalse(timed_out(fresh, now, 3, 5, 1.04))


class TestRiskPoll(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "desk.sqlite"
        self.db = DB(self.tmp)
        self.cfg = Config()
        self.bus = Bus()
        self.risk = Risk(self.db, self.cfg, self.bus, sources=None)
        self.mint = "RiskMint111111111111111111111111111111111"

    def tearDown(self):
        self.db.close()

    def _open(self, **kw):
        body = dict(
            mint=self.mint,
            name="RISK",
            mode="PAPER",
            entry_price=1.0,
            size_usd=47.50,
            stop_pct=6.0,
            trail_pct=12.0,
            trail_active=False,
        )
        body.update(kw)
        return self.db.open_position(**body)

    def test_poll_trail_and_stop_and_timeout_and_loosen(self):
        async def go():
            with patch("agents.risk.send_paper", new_callable=AsyncMock) as mock_send:
                mock_send.return_value = {"id": "fake"}
                # 1) trail: +25% then 13% off top
                pid = self._open()
                exits = await self.risk.poll_once(prices={self.mint: 1.25})
                self.assertEqual(exits, [])
                row = self.db.position(pid)
                self.assertEqual(row["trail_active"], 1)
                self.assertAlmostEqual(row["peak_price"], 1.25)
                exits = await self.risk.poll_once(prices={self.mint: 1.25 * 0.87})
                self.assertEqual(len(exits), 1)
                self.assertEqual(exits[0]["reason"], "trail")
                self.assertEqual(self.db.position(pid)["status"], "closed")

                # 2) hard stop -6.1%
                pid2 = self._open(mint=self.mint + "s")
                exits = await self.risk.poll_once(prices={self.mint + "s": 0.939})
                self.assertEqual(exits[0]["reason"], "stop")

                # 3) timeout 3h +4%
                old = (datetime.now(timezone.utc) - timedelta(hours=3, minutes=2)).isoformat()
                pid3 = self._open(mint=self.mint + "t", opened_at=old)
                exits = await self.risk.poll_once(prices={self.mint + "t": 1.04})
                self.assertEqual(exits[0]["reason"], "timeout")

                # 4) loosening setting does not move an open 6% stop to 8%
                pid4 = self._open(mint=self.mint + "l", stop_pct=6.0)
                self.cfg.set("risk.stop_pct", 8)
                self.risk.tighten_open_stops()
                row = self.db.position(pid4)
                self.assertEqual(float(row["stop_pct"]), 6.0)

                self.assertGreaterEqual(mock_send.await_count, 3)

        asyncio.run(go())


if __name__ == "__main__":
    unittest.main(verbosity=2)
