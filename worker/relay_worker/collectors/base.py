"""Shared collector machinery: open the feed, scroll gently, capture the site's own JSON, parse it.

Safety rules from the handoff doc, enforced here for every collector:
- read only: the only actions are opening the feed URL, an optional tab selection, and scrolling;
- stop at once on a login wall, checkpoint or CAPTCHA (LoginNeeded) and on HTTP 429 (RateLimited);
- random delays between scrolls and a hard cap on posts and on scrolls;
- zero items: save the page HTML and the captured JSON to logs\\snapshots\\ so the parser can be fixed.
"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ..browser import block_notifications, open_profile
from ..config import Config

# Page URLs that mean the session is gone. Checked after the feed loads and after every scroll.
LOGIN_WALL = re.compile(r"/accounts/login|/challenge|checkpoint|/i/flow/login|/login\b|authwall|/uas/login|captcha", re.I)


# How far the feed has scrolled: the window plus any inner scrolling panel (some apps scroll a <main>, not the window).
_SCROLL_POS_JS = """
() => {
  let total = window.scrollY || 0;
  for (const el of document.querySelectorAll('main, [role="main"], div')) {
    if (el.scrollHeight > el.clientHeight + 200 && el.scrollTop > 0) total += el.scrollTop;
  }
  return total;
}
"""

PRIVATE_KEYS = re.compile(r"mailbox|thread|inbox|direct|messag|share_sheet|conversation", re.I)


def is_private(data: Any) -> bool:
    """True for GraphQL responses about messaging (top-level `data` keys name it)."""
    if not isinstance(data, dict):
        return False
    inner = data.get("data")
    if isinstance(inner, dict) and isinstance(inner.get("data"), dict):  # LinkedIn nests data.data
        inner = inner["data"]
    return isinstance(inner, dict) and any(PRIVATE_KEYS.search(k) for k in inner)


PHOTO_WIDTH = 1080  # sharp on a phone; originals (3072 x 4096 from Instagram) take seconds to load and draw


def fit(sizes: list[dict], w: str = "width", h: str = "height") -> dict | None:
    """The smallest version at least PHOTO_WIDTH wide with the same shape as the largest one (sites also list
    square crops); the largest when none is big enough."""
    sizes = [s for s in sizes or [] if isinstance(s, dict)]
    if not sizes:
        return None
    big = max(sizes, key=lambda s: (s.get(w) or 0) * (s.get(h) or 0))
    if not big.get(w) or not big.get(h):
        return big
    shape = big[h] / big[w]
    same = [s for s in sizes if (s.get(w) or 0) >= PHOTO_WIDTH and abs((s.get(h) or 0) / s[w] - shape) < 0.02 * shape]
    return min(same, key=lambda s: s[w], default=big)


def wanted(cfg: Config, post: Post) -> bool:
    """With follow_only, suggested posts (and any the site doesn't label) are dropped before media downloads."""
    return not cfg.follow_only or post.found_via in ("follow", "self")


class LoginNeeded(Exception):
    pass


class RateLimited(Exception):
    pass


class PopupBlocking(Exception):
    """A modal covers the feed and Escape doesn't close it."""


@dataclass
class Post:
    source: str
    external_id: str
    url: str | None
    author: dict[str, str | None]  # {name, handle}
    text: str | None
    posted_at: str | None  # ISO 8601 UTC
    media: list[dict[str, Any]] = field(default_factory=list)  # [{type: image|video, url, w?, h?}]
    metrics: dict[str, int] = field(default_factory=dict)
    found_via: str = "unknown"  # follow | discovery | self (your own, e.g. Strava) | unknown
    title: str | None = None
    # Posts this one answers, quotes or reposts: [{kind: reply_to|quote|repost, external_id, url,
    # author, text, posted_at, media}] with media as source URLs (uploaded like the post's own).
    context: list[dict[str, Any]] = field(default_factory=list)


def iso_from_unix(ts: float | int | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat().replace("+00:00", "Z")


def walk(obj: Any, flags: frozenset[str] = frozenset(), flag_keys: dict[str, str] | None = None) -> Iterator[tuple[dict, frozenset[str]]]:
    """Yield every dict inside obj with the flags of its ancestors (e.g. 'promoted' under an ad wrapper)."""
    if isinstance(obj, dict):
        yield obj, flags
        if flag_keys:
            hit = {flag for key, flag in flag_keys.items() if obj.get(key)}
            if hit:
                flags = flags | hit
        for v in obj.values():
            yield from walk(v, flags, flag_keys)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v, flags, flag_keys)


class Collector:
    name = "base"
    source = "base"
    feed_url = ""
    max_posts = 50
    max_scrolls = 30
    scroll_delay_s = (2.5, 6.0)

    def wants(self, url: str) -> bool:
        """True for response URLs whose JSON holds feed items."""
        raise NotImplementedError

    def parse(self, data: Any) -> list[Post]:
        raise NotImplementedError

    def open_feed(self, page) -> None:
        """Navigate to the feed. Subclasses may add one tab selection; nothing else."""
        page.goto(self.feed_url, wait_until="domcontentloaded")

    def from_page(self, page) -> list[Post]:
        """Posts the site renders into the page itself rather than fetching as JSON. Default: none."""
        return []

    @staticmethod
    def embedded_json(page) -> list[Any]:
        """The JSON blobs a page ships inside <script type="application/json"> tags."""
        blobs = page.evaluate(
            "() => Array.from(document.querySelectorAll('script[type=\"application/json\"]'), s => s.textContent)"
        )
        out = []
        for b in blobs:
            try:
                out.append(json.loads(b))
            except (TypeError, ValueError):
                pass
        return out

    # ------------------------------------------------------------------

    def _close_popup(self, page) -> None:
        """A modal over the feed (e.g. Instagram's "Turn on Notifications") blocks scrolling.
        Escape dismisses it without choosing either button, so no setting changes."""
        dialogs = page.locator('[role="dialog"]:visible')
        if dialogs.count() == 0:
            return
        page.keyboard.press("Escape")
        page.wait_for_timeout(random.uniform(800, 1500))
        if dialogs.count() > 0:
            # Collectors never click, so a pop-up Escape can't close is for the owner to dismiss in `login`.
            heading = (dialogs.first.inner_text(timeout=2000) or "").strip().split("\n")[0][:60]
            raise PopupBlocking(heading or "a pop-up")
        self.stats["popups_closed"] += 1

    def _check_page(self, page) -> None:
        if LOGIN_WALL.search(page.url):
            raise LoginNeeded(page.url.split("?")[0])

    def _scroll_feed(self, page, posts, drain, harvest_page) -> None:
        self.open_feed(page)
        page.wait_for_timeout(random.uniform(3000, 5000))
        self._check_page(page)
        drain()
        harvest_page(page)
        # Scroll from the middle of the feed: at (0, 0) the wheel lands on fixed sidebars and nothing moves.
        vp = page.viewport_size or {"width": 1280, "height": 900}
        page.mouse.move(vp["width"] * 0.5, vp["height"] * 0.6)
        scrolls = 0
        self.stats = {"scrolls": 0, "moved": 0, "page_down": 0, "popups_closed": 0}
        while len(posts) < self.max_posts and scrolls < self.max_scrolls:
            self._close_popup(page)
            before = page.evaluate(_SCROLL_POS_JS)
            page.mouse.wheel(0, random.randint(900, 1600))
            page.wait_for_timeout(random.uniform(*self.scroll_delay_s) * 1000)
            if page.evaluate(_SCROLL_POS_JS) <= before:
                # The wheel landed on something that swallowed it (a video, a fixed panel): page down instead.
                page.keyboard.press("PageDown")
                page.wait_for_timeout(random.uniform(1500, 3000))
                self.stats["page_down"] += 1
            if page.evaluate(_SCROLL_POS_JS) > before:
                self.stats["moved"] += 1
            scrolls += 1
            self.stats["scrolls"] = scrolls
            self._check_page(page)
            drain()
            harvest_page(page)

    @staticmethod
    def _save_failure(page, failure_dir: Path | None) -> None:
        if failure_dir is None:
            return
        try:
            failure_dir.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(failure_dir / "page.png"))
            (failure_dir / "page.html").write_text(page.content(), encoding="utf-8")
            (failure_dir / "page-url.txt").write_text(page.url, encoding="utf-8")
        except Exception:
            pass  # diagnostics only; never mask the real failure

    def collect(self, cfg: Config, snapshot_dir: Path | None = None, on_done=None, failure_dir: Path | None = None) -> list[Post]:
        """Collect posts. `on_done(context, posts)` runs before the browser closes (media downloads
        need the signed-in session, and some media links expire within hours).
        `failure_dir`: on a pop-up, login wall or zero posts, save a screenshot and the page there."""
        posts: dict[str, Post] = {}
        pending: list = []  # matching Response objects; bodies are read outside the event handler
        n_saved = 0
        self.dropped = {}  # suggested posts left out by follow_only: id -> found_via

        def add(post: Post) -> None:
            if wanted(cfg, post):
                posts.setdefault(post.external_id, post)
            else:
                self.dropped[post.external_id] = post.found_via

        def on_response(resp) -> None:
            if self.wants(resp.url):
                pending.append(resp)

        def drain() -> None:
            nonlocal n_saved
            while pending:
                resp = pending.pop(0)
                if resp.status == 429:
                    raise RateLimited(resp.url.split("?")[0])
                try:
                    body = resp.text()
                except Exception:
                    continue  # body no longer available
                try:
                    data = json.loads(body.removeprefix("for (;;);"))
                except ValueError:
                    data = None
                if is_private(data):
                    continue  # direct messages, inboxes, contact pickers: never parsed or saved
                if snapshot_dir is not None:
                    snapshot_dir.mkdir(parents=True, exist_ok=True)
                    n_saved += 1
                    (snapshot_dir / f"{n_saved:03d}.json").write_text(
                        json.dumps({"url": resp.url, "status": resp.status, "body": data if data is not None else body[:200_000]},
                                   ensure_ascii=False),
                        encoding="utf-8",
                    )
                if data is None:
                    continue
                for post in self.parse(data):
                    add(post)

        def harvest_page(page) -> None:
            for post in self.from_page(page):
                add(post)

        with open_profile(cfg, headless=True) as context:
            page = context.pages[0] if context.pages else context.new_page()
            block_notifications(context, page)
            page.on("response", on_response)
            try:
                self._scroll_feed(page, posts, drain, harvest_page)
            except (PopupBlocking, LoginNeeded):
                self._save_failure(page, failure_dir)
                raise
            if not posts:
                self._save_failure(page, failure_dir)
            if snapshot_dir is not None:
                snapshot_dir.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(snapshot_dir / "end.png"))
            if not posts and snapshot_dir is not None:
                snapshot_dir.mkdir(parents=True, exist_ok=True)
                (snapshot_dir / "page.html").write_text(page.content(), encoding="utf-8")
                (snapshot_dir / "page-url.txt").write_text(page.url, encoding="utf-8")

            for post in list(posts.values()):  # collectors may add posts of their own while scrolling
                if not wanted(cfg, post):
                    self.dropped[post.external_id] = posts.pop(post.external_id).found_via
            result = list(posts.values())[: self.max_posts]
            result.sort(key=lambda p: p.posted_at or "", reverse=True)
            if on_done is not None:
                page.remove_listener("response", on_response)
                on_done(context, result)
        return result


def run_dry(cfg: Config, collector: Collector) -> int:
    """`once <collector> --dry-run`: collect, write JSON to logs\\dryrun\\, print a summary. Sends nothing."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    snapshot_dir = cfg.logs_dir / "snapshots" / f"{collector.name}-{stamp}"
    started = time.monotonic()
    try:
        posts = collector.collect(cfg, snapshot_dir=snapshot_dir, failure_dir=snapshot_dir)
    except LoginNeeded as e:
        print(f"{collector.name}: LOGIN NEEDED (landed on {e}). Stopped. Run login again as relay.")
        return 3
    except RateLimited as e:
        print(f"{collector.name}: RATE LIMITED ({e}). Stopped; back off for 6 hours.")
        return 4
    except PopupBlocking as e:
        print(f'{collector.name}: BLOCKED BY POP-UP ("{e}"). Stopped. Run login as relay and dismiss it once.')
        return 6

    out_dir = cfg.logs_dir / "dryrun"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{collector.name}-{stamp}.json"
    out.write_text(json.dumps([asdict(p) for p in posts], ensure_ascii=False, indent=2), encoding="utf-8")

    took = time.monotonic() - started
    with_media = sum(bool(p.media) for p in posts)
    with_text = sum(bool(p.text) for p in posts)
    with_time = sum(bool(p.posted_at) for p in posts)
    print(f"{collector.name}: {len(posts)} posts in {took:.0f} s -> {out}")
    print(f"  with text {with_text}, with time {with_time}, with media {with_media}; raw JSON in {snapshot_dir}")
    via: dict[str, int] = {}
    for p in posts:
        via[p.found_via] = via.get(p.found_via, 0) + 1
    print("  found via " + ", ".join(f"{k} {v}" for k, v in sorted(via.items())))
    st = getattr(collector, "stats", {})
    if st:
        print(f"  scrolls {st['scrolls']}, page moved on {st['moved']}, needed Page Down {st['page_down']}, "
              f"pop-ups closed {st['popups_closed']}")
    if getattr(collector, "dropped", None):
        print(f"  left out {len(collector.dropped)} suggested posts (follow_only)")
    if getattr(collector, "ordinary", 0):
        print(f"  left out {collector.ordinary} ordinary activities (indoors, no photos or a default name)")
    if getattr(collector, "threads", None):
        print(f"  read comments for {len(collector.threads)} posts, {sum(len(t['comments']) for t in collector.threads)} comments")
    for s in getattr(collector, "skipped", None) or []:
        print(f"  skipped {s}")
    for p in posts[:3]:
        who = p.author.get("handle") or p.author.get("name") or "?"
        snippet = (p.text or "").replace("\n", " ")[:60]
        print(f"  {p.posted_at or '?':<20}  {who:<20}  {snippet}")
    return 0 if posts else 5
