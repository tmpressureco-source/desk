"""Resolve the Solana RPC URL at runtime. The API key never enters settings or logs."""

from __future__ import annotations

import os
import re
from pathlib import Path

SECRETS_ENV = Path("/workspace/desk-secrets/.env")

# Value stored in settings, changelog, and published JSON.
RPC_ALIAS = "helius"
HELIUS_RPC_BASE = "https://mainnet.helius-rpc.com/"

_API_KEY_RE = re.compile(r"(?i)([?&]api-key=)[^&\s'\"\\]+")
_HELIUS_URL_RE = re.compile(
    r"https?://mainnet\.helius-rpc\.com/\?api-key=[^&\s'\"\\]+",
    re.I,
)


class RpcConfigError(RuntimeError):
    pass


def _load_dotenv(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def load_helius_key() -> str:
    key = os.environ.get("HELIUS_API_KEY") or _load_dotenv(SECRETS_ENV).get("HELIUS_API_KEY")
    if not key:
        raise RpcConfigError(
            "HELIUS_API_KEY is missing. Add it to /workspace/desk-secrets/.env "
            "(chmod 600) or the process environment."
        )
    return key


def redact_rpc_setting(value: str | None) -> str:
    """Settings/changelog form. Any Helius URL or api-key URL becomes 'helius'."""
    if value is None or str(value).strip() == "":
        return RPC_ALIAS
    s = str(value).strip()
    lower = s.lower()
    if lower == RPC_ALIAS or "helius-rpc.com" in lower or "api-key=" in lower:
        return RPC_ALIAS
    return s


def resolve_rpc_url(setting: str | None = None) -> str:
    """Build the live RPC URL from the redacted setting + the secret file/env."""
    alias = redact_rpc_setting(setting)
    if alias == RPC_ALIAS:
        return f"{HELIUS_RPC_BASE}?api-key={load_helius_key()}"
    if alias.startswith("http://") or alias.startswith("https://"):
        if "api-key=" in alias.lower():
            return f"{HELIUS_RPC_BASE}?api-key={load_helius_key()}"
        return alias
    raise RpcConfigError(f"unknown rpc_url setting {alias!r}")


def mask_rpc_text(text: str, key: str | None = None) -> str:
    """Strip api-key query values and the raw key from any log or error string."""
    if text is None:
        return text
    s = str(text)
    s = _HELIUS_URL_RE.sub("https://mainnet.helius-rpc.com/?api-key=***", s)
    s = _API_KEY_RE.sub(r"\1***", s)
    secret = key
    if not secret:
        try:
            secret = os.environ.get("HELIUS_API_KEY") or _load_dotenv(SECRETS_ENV).get("HELIUS_API_KEY")
        except Exception:
            secret = None
    if secret:
        s = s.replace(secret, "***")
    return s
