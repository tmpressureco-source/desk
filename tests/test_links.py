"""STEP 6 link contract tests."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from links import CHAIN_ID, SIGNUP_URL, coin_url, profile_url


MINT = "Dx7YzRpxZa1yDDvRZSMnXhrkbavhdSxj6JnKuQMpump"


class TestLinks(unittest.TestCase):
    def test_signup_url(self):
        self.assertEqual(SIGNUP_URL, "https://fomo.family/r/savipww")
        self.assertIn("r/savipww", SIGNUP_URL)

    def test_coin_url_solana_exact(self):
        got = coin_url(MINT, "solana")
        expected = (
            f"https://fomo.family/coin?address={MINT}"
            f"&chainId={CHAIN_ID['solana']}&r=savipww&source=share_link"
        )
        self.assertEqual(got, expected)
        self.assertEqual(
            got,
            "https://fomo.family/coin?address=Dx7YzRpxZa1yDDvRZSMnXhrkbavhdSxj6JnKuQMpump"
            "&chainId=1399811149&r=savipww&source=share_link",
        )

    def test_coin_url_default_chain_is_solana(self):
        self.assertEqual(coin_url(MINT), coin_url(MINT, "solana"))

    def test_coin_url_known_chains(self):
        for chain, cid in CHAIN_ID.items():
            got = coin_url(MINT, chain)
            self.assertEqual(
                got,
                f"https://fomo.family/coin?address={MINT}&chainId={cid}&r=savipww&source=share_link",
                chain,
            )
            self.assertIn("r=savipww", got)
            self.assertIn("source=share_link", got)
            self.assertTrue(got.startswith("https://fomo.family/coin?"))

    def test_coin_url_unknown_chain_logs_and_returns_signup(self):
        with self.assertLogs("links", level="WARNING") as cm:
            got = coin_url(MINT, "unknown-chain")
        self.assertEqual(got, SIGNUP_URL)
        self.assertTrue(any("unknown-chain" in line for line in cm.output))

    def test_coin_url_never_shortened(self):
        url = coin_url(MINT, "solana")
        for bad in ("bit.ly", "t.co", "tinyurl", "goo.gl", "is.gd", "/r/r/", "redirect"):
            self.assertNotIn(bad, url)

    def test_profile_url_exact(self):
        self.assertEqual(
            profile_url("TimT32258"),
            "https://fomo.family/profile/TimT32258?source=share_link&r=savipww",
        )

    def test_profile_url_strips_at(self):
        self.assertEqual(
            profile_url("@TimT32258"),
            "https://fomo.family/profile/TimT32258?source=share_link&r=savipww",
        )
        self.assertIn("r=savipww", profile_url("TimT32258"))
        self.assertIn("source=share_link", profile_url("TimT32258"))

    def test_every_fomo_url_carries_referral(self):
        urls = [
            SIGNUP_URL,
            coin_url(MINT, "solana"),
            coin_url(MINT, "base"),
            profile_url("TimT32258"),
        ]
        for url in urls:
            self.assertIn("savipww", url)
            self.assertTrue(url.startswith("https://fomo.family/"))


    def test_repo_referral_and_no_shorteners(self):
        """Every FOMO URL in the desk source carries r=savipww; no shorteners."""
        import os
        root = Path(__file__).resolve().parents[1]
        skip_dirs = {".git", "__pycache__", "logs", "node_modules"}
        suffixes = {".py", ".js", ".html", ".css", ".json", ".md", ".txt"}
        shorteners = ("bit.ly", "t.co/", "tinyurl.com", "goo.gl", "is.gd")
        bad = []
        missing = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            # tests themselves may mention shorteners as strings to forbid — skip this file's "bad" list
            for name in filenames:
                path = Path(dirpath) / name
                if path.suffix.lower() not in suffixes:
                    continue
                text = path.read_text(errors="replace")
                if path.parent.resolve() == Path(__file__).resolve().parent:
                    # Test files mention host prefixes and shortener names on purpose.
                    continue
                lower = text.lower()
                for s in shorteners:
                    if s in lower:
                        bad.append(f"{path}: {s}")
                # Any fomo.family URL (except maybe comments) must carry the referral.
                for line in text.splitlines():
                    if "fomo.family" in line and "savipww" not in line and "fomo.family/" in line:
                        # allow mentions of the host alone, or path fragments without a full URL
                        if "https://fomo.family/" in line or "http://fomo.family/" in line:
                            missing.append(f"{path}: {line.strip()[:160]}")
        self.assertEqual(bad, [])
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
