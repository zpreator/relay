"""Client for the server's /api/worker/* endpoints (built in step 7)."""

from __future__ import annotations

from urllib.parse import urlsplit

from .config import Config


class TokenUnavailable(Exception):
    """The worker token file is missing, empty or unreadable. The message never contains the token."""


def read_token(cfg: Config) -> str:
    """Read the worker token at the moment of use. Never log or print the return value."""
    try:
        token = cfg.token_file.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise TokenUnavailable(f"{cfg.token_file} does not exist") from None
    except PermissionError:
        raise TokenUnavailable(f"{cfg.token_file} is not readable by this user") from None
    if not token:
        raise TokenUnavailable(f"{cfg.token_file} is empty")
    return token


def server_configured(cfg: Config) -> bool:
    """True once config.toml holds a real http(s) URL with a port (the port is fixed by the server session)."""
    parts = urlsplit(cfg.server_url)
    try:
        port = parts.port
    except ValueError:  # e.g. the example's "<port>" placeholder
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and port is not None
