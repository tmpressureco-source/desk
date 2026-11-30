"""rpc_url stays redacted in settings, changelog, and published JSON."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import Config
from rpc import RPC_ALIAS, mask_rpc_text, redact_rpc_setting, resolve_rpc_url


class TestRpcRedaction(unittest.TestCase):
    def test_setting_is_alias(self):
        cfg = Config()
        self.assertEqual(cfg.get("desk.rpc_url"), RPC_ALIAS)
        self.assertEqual(cfg.public_dict()["desk"]["rpc_url"], RPC_ALIAS)

    def test_full_url_is_not_stored(self):
        cfg = Config()
        url = resolve_rpc_url(RPC_ALIAS)
        cfg.data["desk"]["rpc_url"] = "public"
        cfg.set("desk.rpc_url", url)
        self.assertEqual(cfg.get("desk.rpc_url"), RPC_ALIAS)
        items = cfg.flush_changelog()
        self.assertTrue(items)
        for item in items:
            blob = " ".join(str(v) for v in item.values())
            self.assertNotIn("api-key=", blob)
            self.assertEqual(item["old"], "public")
            self.assertEqual(item["new"], RPC_ALIAS)

    def test_mask_strips_key_from_text(self):
        url = resolve_rpc_url(RPC_ALIAS)
        masked = mask_rpc_text("failed POST " + url)
        self.assertIn("api-key=***", masked)
        self.assertNotIn(url.split("api-key=", 1)[-1], masked)
        self.assertEqual(redact_rpc_setting(url), RPC_ALIAS)

    def test_public_dict_never_has_api_key(self):
        cfg = Config()
        dumped = str(cfg.public_dict())
        self.assertNotIn("api-key=", dumped)
        self.assertIn("'rpc_url': 'helius'", dumped.replace('"', "'"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
