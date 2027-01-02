"""Client for the server's /api/worker/* endpoints (server/relay/api.py).

The worker only makes outgoing calls to the server over the LAN. The token is read from
secrets\\worker-token.txt at the moment of use and never logged or printed.
"""

from __future__ import annotations

import hashlib
import time
from typing import Any
from urllib.parse import urlsplit

from .config import Config


class TokenUnavailable(Exception):
    """The worker token file is missing, empty or unreadable. The message never contains the token."""


class ServerError(Exception):
    """The server answered with an error, or could not be reached after retries."""


def read_token(cfg: Config) -> str:
    """Read the worker token at the moment of use. Never log or print the return value."""
    try:
        token = cfg.token_file.read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        raise TokenUnavailable(f"{cfg.token_file} does not exist") from None
    except PermissionError:
        raise TokenUnavailable(f"{cfg.token_file} is not readable by this user") from None
    if not token:
        raise TokenUnavailable(f"{cfg.token_file} is empty")
    bad = sum(not (0x21 <= ord(ch) <= 0x7E) for ch in token)
    if bad:
        # A control character (often a paste artifact) makes the server reject the request as malformed.
        raise TokenUnavailable(f"{cfg.token_file} has {bad} invisible or non-ASCII character(s); write it again")
    return token


def server_configured(cfg: Config) -> bool:
    """True once config.toml holds a real http(s) URL with a port."""
    parts = urlsplit(cfg.server_url)
    try:
        port = parts.port
    except ValueError:  # e.g. the example's "<port>" placeholder
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and port is not None


class WorkerAPI:
    """Thin client with retries for network errors and 5xx; 4xx are raised at once (they won't fix themselves)."""

    def __init__(self, cfg: Config, retries: int = 3):
        import httpx

        if not server_configured(cfg):
            raise ServerError("no server URL with a port in config.toml")
        self._httpx = httpx
        self._retries = retries
        self._client = httpx.Client(
            base_url=cfg.server_url,
            timeout=cfg.server_timeout_s,
            headers={"Authorization": f"Bearer {read_token(cfg)}"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "WorkerAPI":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _call(self, method: str, path: str, **kw) -> Any:
        last = ""
        for attempt in range(self._retries):
            try:
                r = self._client.request(method, path, **kw)
            except self._httpx.HTTPError as e:
                last = type(e).__name__
            else:
                if r.status_code < 400:
                    return r.json() if r.content else None
                detail = r.text[:200]
                if r.status_code < 500:
                    raise ServerError(f"{method} {path}: HTTP {r.status_code} {detail}")
                last = f"HTTP {r.status_code} {detail}"
            time.sleep(2 ** attempt)
        raise ServerError(f"{method} {path}: {last}")

    def heartbeat(self, state: str, note: str | None, collectors: list[dict], gpu: dict | None = None) -> None:
        self._call("POST", "/api/worker/heartbeat", json={
            "state": state, "note": note, "node": "WINDOWS", "gpu": gpu, "collectors": collectors,
        })

    def upload_media(self, data: bytes, ext: str) -> str:
        """Upload one file; returns its server URL (/media/...). The server dedupes by sha256."""
        digest = hashlib.sha256(data).hexdigest()
        out = self._call("POST", "/api/worker/media",
                         files={"file": (f"{digest}.{ext}", data)}, data={"sha256": digest},
                         timeout=max(60.0, len(data) / 1_000_000))
        return out["url"]

    def worker_config(self) -> dict:
        """What to follow, from the settings page: subreddits, people, topics_follow, topics_avoid."""
        return self._call("GET", "/api/worker/config") or {}

    def send_following(self, source: str, accounts: list[dict]) -> dict:
        """Accounts the owner follows; safe to resend, and the server never removes any."""
        received, total = 0, 0
        for i in range(0, len(accounts), 1000):
            out = self._call("POST", "/api/worker/following", json={"source": source, "accounts": accounts[i:i + 1000]})
            received += out.get("received", 0)
            total = out.get("total", 0)
        return {"received": received, "total": total}

    def send_comments(self, source: str, threads: list[dict]) -> int:
        """Comment threads for posts already ingested. Returns how many the server stored."""
        stored = 0
        for i in range(0, len(threads), 20):
            out = self._call("POST", "/api/worker/comments", json={"source": source, "threads": threads[i:i + 20]})
            stored += out.get("stored", 0)
        return stored

    def ingest(self, source: str, items: list[dict]) -> dict:
        total = {"accepted": 0, "duplicates": 0}
        for i in range(0, len(items), 200):
            out = self._call("POST", "/api/worker/ingest", json={"source": source, "items": items[i:i + 200]})
            total["accepted"] += out.get("accepted", 0)
            total["duplicates"] += out.get("duplicates", 0)
        return total
