"""STEP 13 test 2: send exactly one PAPER test iMessage. Do not retry on 429."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from links import coin_url
from notifier import NotifierSendError, format_alert, send

MINT = "Dx7YzRpxZa1yDDvRZSMnXhrkbavhdSxj6JnKuQMpump"


class TestNotify(unittest.TestCase):
    def test_format_puts_coin_url_on_own_line(self):
        text = format_alert("PAPER · test_notify", mint=MINT, chain="solana")
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("PAPER · "))
        self.assertEqual(lines[-1], coin_url(MINT, "solana"))
        self.assertIn("r=savipww", lines[-1])
        self.assertIn("source=share_link", lines[-1])
        self.assertTrue(lines[-1].startswith("https://fomo.family/coin?"))

    def test_send_exactly_one_paper_imessage(self):
        body = "PAPER · test_notify"
        try:
            msg = send(body, mint=MINT, chain="solana")
        except NotifierSendError as e:
            if e.status == 429:
                self.fail(
                    f"Inkbox 429 (unanswered quota or rate limit); not retried. body={e.body!r}"[:400]
                )
            raise
        self.assertIsInstance(msg, dict)
        self.assertTrue(msg.get("id"), msg)
        # Confirm the payload we built is the one that went out.
        text = msg.get("text") or msg.get("body") or ""
        if text:
            self.assertIn("PAPER · test_notify", text)
            self.assertIn(coin_url(MINT, "solana"), text)
            self.assertIn("r=savipww", text)
        print(f"test_notify sent id={msg.get('id')} status={msg.get('_http_status')}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
