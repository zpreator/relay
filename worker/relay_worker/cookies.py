"""`once export-cookies`: write the worker profile's cookies to secrets\\cookies.txt for gallery-dl.

gallery-dl can't decrypt Chrome's cookie store on Windows itself, so the cookies are read through
Playwright (context.cookies()) and written in Netscape format. Only counts and cookie NAMES are
ever printed; values go to the file and nowhere else.
"""

from __future__ import annotations

import os
from pathlib import Path

from .browser import SITES, ProfileBusy, WrongUser, open_profile, session_cookie_names
from .config import Config


def _site_of(domain: str) -> str | None:
    d = domain.lstrip(".").lower()
    for name, site in SITES.items():
        if any(d == root or d.endswith("." + root) for root in site["domains"]):  # type: ignore[union-attr]
            return name
    return None


def to_netscape(cookies: list[dict]) -> str:
    lines = ["# Netscape HTTP Cookie File", "# Written by relay-worker export-cookies. Do not share or commit.", ""]
    for c in cookies:
        domain = c["domain"]
        prefix = "#HttpOnly_" if c.get("httpOnly") else ""
        include_sub = "TRUE" if domain.startswith(".") else "FALSE"
        exp = c.get("expires", -1)
        expires = int(exp) if exp and exp > 0 else 0  # 0 = session cookie
        lines.append(
            "\t".join([
                prefix + domain,
                include_sub,
                c.get("path") or "/",
                "TRUE" if c.get("secure") else "FALSE",
                str(expires),
                c["name"],
                c["value"],
            ])
        )
    return "\n".join(lines) + "\n"


def _write_private(path: Path, text: str) -> None:
    """Write via a temp file in the same folder (so it inherits secrets\\ permissions), then swap in."""
    # Not tempfile.mkstemp: on Windows it retries forever on "access denied" (os.access can't see ACLs).
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("x", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def export_cookies(cfg: Config) -> int:
    try:
        with open_profile(cfg, headless=True) as context:
            all_cookies = context.cookies()
    except ProfileBusy as e:
        print(f"Can't open the profile: {e}. Close the login browser first.")
        return 1
    except WrongUser as e:
        print(f"Can't open the profile: {e}")
        return 1

    kept = [c for c in all_cookies if _site_of(c["domain"])]
    out = cfg.secrets_dir / "cookies.txt"
    try:
        _write_private(out, to_netscape(kept))
    except PermissionError:
        print(f"Can't write {out}: only the relay user can write to {cfg.secrets_dir}.")
        return 1

    print(f"Wrote {out}")
    signed_out = []
    for name, site in SITES.items():
        mine = [c for c in kept if _site_of(c["domain"]) == name]
        signed_in = any(c["name"] in session_cookie_names(site) for c in mine)
        if not signed_in:
            signed_out.append(name)
        print(f"  {name:<10} {len(mine):>3} cookies   signed in: {'yes' if signed_in else 'NO'}")
        if not signed_in and mine:
            # Names only, never values: shows whether the site uses a different session cookie.
            print(f"             cookie names: {', '.join(sorted({c['name'] for c in mine}))}")
    if signed_out:
        print("Not signed in: " + ", ".join(signed_out) + ". Run login again as the relay user.")
        return 1
    return 0
