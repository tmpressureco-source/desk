"""Desk notifier: iMessage to Tim via the Inkbox REST API.

The desk process sends on its own. This is a plain-text channel: the full
links.coin_url string goes on its own line under the message, unshortened,
with r=savipww.

Auth: an Inkbox API key (ApiKey_...) from https://inkbox.ai/console, sent as
header X-API-Key. Load it from INKBOX_API_KEY in the environment or
/workspace/desk-secrets/.env. Do not put the key in this repo.

Endpoint (docs: https://inkbox.ai/docs/api/imessage):
  POST https://inkbox.ai/api/v1/imessage/messages
  Body uses conversation_id (existing thread) OR to (E.164), not both.
  Optional ?agent_identity_id= for organization admin keys.
  Send Idempotency-Key + Prefer: idempotency-replay on retries of the same send.

Python SDK equivalent (optional, same key):
  from inkbox import Inkbox
  with Inkbox(api_key=...) as client:
      identity = client.get_identity("motion")
      identity.send_imessage(conversation_id=CONVERSATION_ID, text=..., idempotency_key=...)

If INKBOX_API_KEY is missing, send() raises NotifierConfigError and does not send.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from links import coin_url

NOTIFIER = "imessage"
RECIPIENT = "+19166985671"
CONVERSATION_ID = "a84f2732-1fa7-48b3-854b-73eb9d949a80"
# Motion identity that owns the iMessage channel this desk talks on.
AGENT_IDENTITY_ID = "f24851cc-5c70-4045-9dcd-a51eb9798b0d"
AGENT_HANDLE = "motion"

API_BASE = "https://inkbox.ai/api/v1/imessage"
SEND_URL = f"{API_BASE}/messages"
SECRETS_ENV = Path("/workspace/desk-secrets/.env")


class NotifierConfigError(RuntimeError):
    pass


class NotifierSendError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status = status
        self.body = body


def _load_dotenv(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def load_api_key() -> str:
    key = os.environ.get("INKBOX_API_KEY") or os.environ.get("INKBOX_IMESSAGE_API_KEY")
    if not key:
        key = _load_dotenv(SECRETS_ENV).get("INKBOX_API_KEY")
    if not key:
        raise NotifierConfigError(
            "INKBOX_API_KEY is missing. Add an Inkbox API key (ApiKey_...) from "
            "https://inkbox.ai/console to /workspace/desk-secrets/.env as INKBOX_API_KEY "
            "(chmod 600). Prefer an identity-scoped key for agent handle 'motion' "
            f"(id {AGENT_IDENTITY_ID}), which can send as that identity without "
            "agent_identity_id. An organization admin key also works; this module "
            "then passes agent_identity_id. The desk process cannot send iMessage "
            "alerts until that key is present."
        )
    return key


def format_alert(text: str, mint: str | None = None, chain: str = "solana") -> str:
    """Plain-text push body. coin_url sits on its own line, unshortened."""
    body = (text or "").rstrip()
    if mint:
        body = f"{body}\n{coin_url(mint, chain)}"
    return body


def send(
    text: str,
    mint: str | None = None,
    chain: str = "solana",
    *,
    conversation_id: str = CONVERSATION_ID,
    idempotency_key: str | None = None,
    timeout: float = 30.0,
) -> dict:
    """Send one iMessage on the existing Tim thread. Returns the API message object."""
    api_key = load_api_key()
    body_text = format_alert(text, mint=mint, chain=chain)
    payload = {
        "conversation_id": conversation_id,
        "text": body_text,
    }
    headers = {
        "X-API-Key": api_key,
        "Content-Type": "application/json",
        "Idempotency-Key": idempotency_key or str(uuid.uuid4()),
        "Prefer": "idempotency-replay",
        "Accept": "application/json",
        "User-Agent": "desk-notifier/1.0",
    }
    query = urlencode({"agent_identity_id": AGENT_IDENTITY_ID})
    url = f"{SEND_URL}?{query}"
    req = Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except HTTPError as e:
        err_body = e.read().decode("utf-8", "replace") if e.fp else ""
        raise NotifierSendError(
            f"Inkbox iMessage send failed: HTTP {e.code} {err_body[:500]}",
            status=e.code,
            body=err_body,
        ) from e
    except URLError as e:
        raise NotifierSendError(f"Inkbox iMessage send failed: {e}") from e

    try:
        data = json.loads(raw.decode() or "{}")
    except json.JSONDecodeError as e:
        raise NotifierSendError(
            f"Inkbox iMessage send returned non-JSON (HTTP {status})",
            status=status,
            body=raw.decode("utf-8", "replace")[:500],
        ) from e
    # POST /messages may wrap the object as {"message": {...}}.
    if isinstance(data, dict) and isinstance(data.get("message"), dict) and "id" in data["message"]:
        data = data["message"]
    data["_http_status"] = status
    return data


if __name__ == "__main__":
    # Config check only — does not send.
    try:
        load_api_key()
        print("INKBOX_API_KEY present; ready to send")
    except NotifierConfigError as e:
        print(e)
        raise SystemExit(2)
