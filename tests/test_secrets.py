"""STEP 13 test 7: secret values must not appear in the repo, web, logs, or plan B JSON."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path("/workspace/desk")
SECRETS_ENV = Path("/workspace/desk-secrets/.env")
WEB = ROOT / "web"
LOGS = ROOT / "logs"
LOCAL_JSON = Path("/workspace/desk-data-local/json")
PAGES = Path("/workspace/desk-pages")

SKIP_DIR_NAMES = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "logs",  # searched explicitly with more care
}
SKIP_SUFFIXES = {".sqlite", ".sqlite-wal", ".sqlite-shm", ".png", ".jpg", ".ico", ".woff", ".woff2", ".pyc"}

# Names that must not be present as keys in published/source surfaces.
FORBIDDEN_KEY_NAMES = ("TYPESAFE_API_KEY", "TG_TOKEN")


def _load_env(path: Path) -> dict[str, str]:
    out = {}
    if not path.is_file():
        return out
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _iter_files(*roots: Path):
    for root in roots:
        if not root.exists():
            continue
        if root.is_file():
            yield root
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES and d != "desk-secrets"]
            # Never walk the secrets directory even if a root points near it.
            if Path(dirpath).resolve() == Path("/workspace/desk-secrets").resolve():
                dirnames[:] = []
                continue
            for name in filenames:
                p = Path(dirpath) / name
                if p.suffix.lower() in SKIP_SUFFIXES:
                    continue
                yield p


class TestSecrets(unittest.TestCase):
    def test_forbidden_key_names_absent_from_surfaces(self):
        roots = [ROOT, WEB, LOCAL_JSON, PAGES]
        hits = []
        tests_dir = ROOT / "tests"
        for path in _iter_files(*roots):
            try:
                if path.resolve().is_relative_to(tests_dir.resolve()):
                    continue
            except Exception:
                pass
            try:
                text = path.read_text(errors="replace")
            except Exception:
                continue
            for name in FORBIDDEN_KEY_NAMES:
                if name in text:
                    hits.append(f"{path}: {name}")
        self.assertEqual(hits, [])

    def test_secret_values_absent_from_surfaces(self):
        env = _load_env(SECRETS_ENV)
        # Also honor process env (values are not printed).
        names = [
            "VAPID_PRIVATE_KEY",
            "APP_TOKEN",
            "INKBOX_API_KEY",
            "GITHUB_TOKEN",
            "HELIUS_API_KEY",
            "TYPESAFE_API_KEY",
            "TG_TOKEN",
        ]
        values = []
        for name in names:
            val = env.get(name) or os.environ.get(name)
            if val and len(val) >= 8:
                values.append((name, val))
        # logs/ included; secrets dir excluded; sqlite skipped.
        roots = [ROOT, WEB, LOGS, LOCAL_JSON, PAGES]
        hits = []
        for path in _iter_files(*roots):
            # skip the secrets env itself if a walk ever reached it
            try:
                if path.resolve().is_relative_to(Path("/workspace/desk-secrets")):
                    continue
            except Exception:
                pass
            try:
                data = path.read_bytes()
            except Exception:
                continue
            for name, val in values:
                if val.encode() in data:
                    hits.append(f"{name} found in {path}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
