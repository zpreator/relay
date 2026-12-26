"""The worker's one persistent Chromium profile (C:\\relay\\profile) and the `login` command.

Chromium encrypts saved cookies with the current Windows user's key (DPAPI), so every command that
opens this profile must run as the same user: the relay user. Opened as anyone else, the sites
look signed out.
"""

from __future__ import annotations

import getpass
from contextlib import contextmanager
from typing import Iterator

from .config import Config

# The sites the worker reads, and the cookie whose presence means "signed in".
SITES: dict[str, dict[str, object]] = {
    "instagram": {"login_url": "https://www.instagram.com/accounts/login/", "domains": ("instagram.com",), "session_cookie": "sessionid"},
    "x": {"login_url": "https://x.com/i/flow/login", "domains": ("x.com", "twitter.com"), "session_cookie": "auth_token"},
    "linkedin": {"login_url": "https://www.linkedin.com/login", "domains": ("linkedin.com",), "session_cookie": "li_at"},
    "reddit": {"login_url": "https://www.reddit.com/login/", "domains": ("reddit.com",), "session_cookie": "reddit_session"},
    # Strava signs in with a session-only cookie, which the browser drops when it closes; `keep_session`
    # makes login re-save it with an expiry. Either its remember-me cookie or the session cookie counts.
    "strava": {"login_url": "https://www.strava.com/login", "domains": ("strava.com",),
               "session_cookie": ("strava_remember_id", "_strava4_session"), "keep_session": True},
}
KEEP_SESSION_DAYS = 30


def session_cookie_names(site: dict) -> tuple[str, ...]:
    names = site["session_cookie"]
    return (names,) if isinstance(names, str) else tuple(names)


def _keep_sessions(context, done: set) -> None:
    """Re-save the session-only cookies of `keep_session` sites with an expiry, so they survive the
    browser closing. Only the expiry changes; the cookie stays the site's own, in this profile."""
    import time

    roots = [d for s in SITES.values() if s.get("keep_session") for d in s["domains"]]
    fresh = []
    for c in context.cookies():
        dom = c["domain"].lstrip(".")
        if c.get("expires", -1) not in (-1, None) and c["expires"] > 0:
            continue  # already persistent
        if not any(dom == r or dom.endswith("." + r) for r in roots):
            continue
        key = (c["name"], c["domain"], c["path"], c["value"])
        if key in done:
            continue
        done.add(key)
        fresh.append({k: c[k] for k in ("name", "value", "domain", "path", "httpOnly", "secure", "sameSite") if k in c}
                     | {"expires": time.time() + KEEP_SESSION_DAYS * 86400})
    if fresh:
        context.add_cookies(fresh)
SITE_NAMES = {"instagram": "Instagram", "x": "X", "linkedin": "LinkedIn", "reddit": "Reddit", "strava": "Strava"}

# Keeps the sites' sign-in pages from showing the "controlled by automated software" state.
_LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled"]
_IGNORE_DEFAULT_ARGS = ["--enable-automation"]


PROFILE_USER = "relay"

# Origins whose notification permission the worker's browser sets to "blocked".
_NOTIFY_ORIGINS = ("https://www.instagram.com", "https://x.com", "https://www.linkedin.com",
                   "https://www.reddit.com", "https://www.strava.com")


def block_notifications(context, page) -> None:
    """Set this browser's notification permission for the sites to "blocked", as if chosen in Chrome's
    site settings. Instagram asks "Turn on Notifications?" on every visit while the browser hasn't
    decided, and collectors never click, so the question would block the feed. Nothing is sent to the site."""
    try:
        cdp = context.new_cdp_session(page)
        for origin in _NOTIFY_ORIGINS:
            cdp.send("Browser.setPermission",
                     {"permission": {"name": "notifications"}, "setting": "denied", "origin": origin})
        cdp.detach()
    except Exception:
        pass  # best effort; a pop-up that still shows is reported as PopupBlocking


class ProfileBusy(Exception):
    """The profile is already open in another Chromium (only one session at a time)."""


class WrongUser(Exception):
    """Opened as a Windows user other than relay: the profile's encryption key would be the wrong user's."""


@contextmanager
def open_profile(cfg: Config, *, headless: bool) -> Iterator["BrowserContext"]:  # noqa: F821
    from playwright.sync_api import Error, sync_playwright

    user = getpass.getuser()
    if user.lower() != PROFILE_USER:
        raise WrongUser(
            f"running as '{user}'. The browser profile must only be opened as '{PROFILE_USER}': "
            f"Chromium locks its saved cookies to the Windows user who first opens it."
        )
    cfg.profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        extra: dict = {}
        if headless:
            # Full Chromium's own headless mode, presenting the same user agent as the visible browser the
            # owner signed in with, so the sites see one consistent device rather than "HeadlessChrome".
            probe = p.chromium.launch(headless=True, channel="chromium")
            major = probe.version.split(".")[0]
            probe.close()
            extra = {
                "channel": "chromium",
                "user_agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36",
                "viewport": {"width": 1280, "height": 900},
            }
        try:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(cfg.profile_dir),
                headless=headless,
                args=_LAUNCH_ARGS,
                ignore_default_args=_IGNORE_DEFAULT_ARGS,
                no_viewport=not headless,
                **extra,
            )
        except Error as e:
            if "ProcessSingleton" in str(e) or "already in use" in str(e).lower():
                raise ProfileBusy(f"{cfg.profile_dir} is already open in another Chromium window") from None
            raise
        try:
            yield context
        finally:
            try:
                context.close()
            except Error:
                pass  # the user already closed the window


def login(cfg: Config) -> int:
    """Open a visible Chromium on the worker profile with each site's sign-in page; wait for it to close."""
    try:
        with open_profile(cfg, headless=False) as context:
            first = context.pages[0] if context.pages else context.new_page()
            for i, site in enumerate(SITES.values()):
                page = first if i == 0 else context.new_page()
                page.goto(str(site["login_url"]))
            block_notifications(context, first)
            names = [SITE_NAMES.get(n, n) for n in SITES]
            print(f"Sign in to {', '.join(names[:-1])} and {names[-1]} in the browser window (one tab each;")
            print("tabs already signed in show their feed). Finish any 2FA, keep \"remember me\" ticked,")
            print("dismiss any pop-ups, then close the browser window.")
            # Wait for the window to close, re-saving session-only cookies (see keep_session) as they appear.
            import time

            from playwright.sync_api import Error as PwError

            done: set = set()
            while True:
                try:
                    _keep_sessions(context, done)
                except PwError:
                    break  # the browser was closed
                time.sleep(2)
    except ProfileBusy as e:
        print(f"Can't open the profile: {e}. Close it and try again.")
        return 1
    except WrongUser as e:
        print(f"Can't open the profile: {e}")
        return 1
    print("Browser closed. Next: python -m relay_worker once export-cookies")
    return 0
