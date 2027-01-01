"""X home timelines: Following (chronological) and For You (discovery), from the web app's GraphQL JSON."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .base import Collector, Post, is_private, walk

_STATIC = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".woff", ".woff2", ".ico", ".webp", ".mp4", ".m4s", ".m3u8", ".ts")
# Never captured, even in a dry run: direct messages, chat, calls and notifications.
_PRIVATE_URL = re.compile(r"dm_|/dm|direct|messag|chat|inbox|conversation|notification|call|account|settings|auth", re.I)
_PRIVATE_QUERY = re.compile(r"messag|mailbox|inbox|conversation", re.I)
_IDS_JS = """() => [...new Set([...document.querySelectorAll('article a[href*="/status/"]')]
  .map(a => (a.getAttribute('href').match(/\\/status\\/(\\d{15,})/) || [])[1]).filter(Boolean))]"""

# "nested": a tweet quoted or reposted inside another; it belongs to the outer post, not the feed.
AD_KEYS = {"promotedMetadata": "promoted", "quoted_status_result": "nested", "retweeted_status_result": "nested"}


def _x_time(s: str | None) -> str | None:
    if not s:
        return None
    try:
        dt = datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y")
    except ValueError:
        return None
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _user(tweet: dict) -> tuple[dict, dict]:
    res = (((tweet.get("core") or {}).get("user_results") or {}).get("result")) or {}
    legacy = res.get("legacy") or {}
    core = res.get("core") or {}  # newer responses moved name/screen_name here
    return {"name": core.get("name") or legacy.get("name"), "handle": core.get("screen_name") or legacy.get("screen_name")}, (
        res.get("relationship_perspectives") or legacy
    )


def _unwrap(node: Any) -> dict:
    """Tweets limited by X's visibility rules arrive wrapped; the tweet is inside."""
    if isinstance(node, dict) and node.get("__typename") == "TweetWithVisibilityResults":
        return node.get("tweet") or {}
    return node if isinstance(node, dict) else {}


_TCO = re.compile(r"https://t\.co/\w+")


def _modernize(obj: Any) -> Any:
    """X's web app since about 2026-12-31 sends posts with `details`, `counts` and `*_entities` instead of
    one `legacy` block. Rebuild `legacy` (on a copy), so the rest of this file reads both formats."""
    if isinstance(obj, list):
        return [_modernize(v) for v in obj]
    if not isinstance(obj, dict):
        return obj
    node = {k: _modernize(v) for k, v in obj.items()}
    details = node.get("details")
    if not isinstance(details, dict) or "full_text" not in details:
        return node
    text, counts, old = details["full_text"] or "", node.get("counts") or {}, node.get("legacy") or {}
    urls = node.get("url_entities") or []
    media = []
    for m in node.get("media_entities2") or []:
        start, end = (m.get("indices") or [0, 0])[:2]
        link = text[start:end]
        media.append({**m, "url": link if _TCO.fullmatch(link) else None})
    legacy = {
        "full_text": text,
        "entities": {"urls": urls, "media": media},
        "extended_entities": {"media": media},
        "favorite_count": counts.get("favorite_count"),
        "reply_count": counts.get("reply_count"),
        "retweet_count": counts.get("retweet_count"),
    }
    ms = details.get("created_at_ms")
    if ms:
        legacy["created_at"] = datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%a %b %d %H:%M:%S %z %Y")
    parent = (node.get("reply_to_results") or {}).get("rest_id")
    if parent:
        legacy["in_reply_to_status_id_str"] = str(parent)
        user = ((node.get("reply_to_user_results") or {}).get("result")) or {}
        legacy["in_reply_to_screen_name"] = (user.get("core") or {}).get("screen_name")
    quoted = node.pop("quoted_tweet_results", None) or {}
    if quoted:
        node["quoted_status_result"] = quoted
    permalink = dict(old.get("quoted_status_permalink") or {})
    if quoted.get("rest_id") or permalink:
        found = re.search(r"/status/(\d+)", permalink.get("expanded") or "")
        legacy["quoted_status_id_str"] = str(quoted.get("rest_id") or (found.group(1) if found else "")) or None
        # The quoted post's own short link is no longer labelled: it's the one nothing else accounts for.
        known = {u.get("url") for u in urls} | {m["url"] for m in media}
        permalink["url"] = next((u for u in reversed(_TCO.findall(text)) if u not in known), None)
        legacy["quoted_status_permalink"] = permalink
    if old.get("retweeted_status_results"):
        legacy["retweeted_status_result"] = old["retweeted_status_results"]
    node["legacy"] = legacy
    return node


def _is_tweet(node: dict) -> bool:
    legacy = node.get("legacy")
    return isinstance(legacy, dict) and "full_text" in legacy and bool(node.get("rest_id"))


def _text(node: dict) -> str | None:
    """Post text with t.co links expanded. Links that only point at the post's own media or at
    the quoted post are removed, because Relay shows those directly."""
    legacy = node.get("legacy") or {}
    note = ((node.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {}
    text = note.get("text") or legacy.get("full_text")
    if not text:
        return None
    ents = legacy.get("entities") or {}
    permalink = legacy.get("quoted_status_permalink") or {}
    for drop in [m.get("url") for m in ents.get("media") or []] + [permalink.get("url")]:
        if drop:
            text = text.replace(drop, "")
    urls = list(ents.get("urls") or []) + list((note.get("entity_set") or {}).get("urls") or [])
    for u in urls:
        if u.get("url") and u.get("expanded_url"):
            text = text.replace(u["url"], u["expanded_url"])
    if permalink.get("expanded"):
        text = text.replace(permalink["expanded"], "")
    if legacy.get("in_reply_to_status_id_str"):
        text = re.sub(r"^(?:@\w+\s+)+", "", text.strip())  # the card already says who it replies to
    return text.strip() or None


def _summary(node: Any) -> dict | None:
    """The fields Relay shows for a quoted, replied-to or reposted tweet."""
    node = _unwrap(node)
    if not _is_tweet(node):
        return None
    author, _ = _user(node)
    legacy = node["legacy"]
    return {
        "external_id": str(node["rest_id"]),
        "url": f"https://x.com/{author['handle'] or 'i'}/status/{node['rest_id']}",
        "author": author,
        "text": _text(node),
        "posted_at": _x_time(legacy.get("created_at")),
        "media": _media(legacy)[:4],
    }


def _context(node: dict, index: dict[str, dict]) -> list[dict]:
    """Reply parent and quoted post. The parent is filled in when X shipped it in the same response
    (the Following timeline usually does); otherwise it's a link."""
    legacy = node["legacy"]
    out = []
    pid = legacy.get("in_reply_to_status_id_str")
    if pid:
        entry = _summary(index.get(str(pid))) or {
            "external_id": str(pid),
            "url": f"https://x.com/{legacy.get('in_reply_to_screen_name') or 'i'}/status/{pid}",
            "author": {"name": None, "handle": legacy.get("in_reply_to_screen_name")},
            "text": None, "posted_at": None, "media": [],
        }
        out.append({"kind": "reply_to", **entry})
    quoted = (node.get("quoted_status_result") or {}).get("result")
    qid = legacy.get("quoted_status_id_str")
    entry = _summary(quoted) or (_summary(index.get(str(qid))) if qid else None)
    if not entry and qid:
        link = (legacy.get("quoted_status_permalink") or {}).get("expanded")
        entry = {"external_id": str(qid), "url": link or f"https://x.com/i/status/{qid}",
                 "author": {"name": None, "handle": None}, "text": None, "posted_at": None, "media": []}
    if entry:
        out.append({"kind": "quote", **entry})
    return out


def _media(legacy: dict) -> list[dict[str, Any]]:
    out = []
    for m in (legacy.get("extended_entities") or legacy.get("entities") or {}).get("media") or []:
        size = (m.get("original_info") or {})
        if m.get("type") in ("video", "animated_gif"):
            variants = [v for v in (m.get("video_info") or {}).get("variants", []) if v.get("content_type") == "video/mp4"]
            best = max(variants, key=lambda v: v.get("bitrate") or 0, default=None)
            if best:
                out.append({"type": "video", "url": best["url"], "poster": m.get("media_url_https"),
                            "w": size.get("width"), "h": size.get("height")})
        elif m.get("media_url_https"):
            out.append({"type": "image", "url": m["media_url_https"], "w": size.get("width"), "h": size.get("height")})
    return out


class TabNotSelected(Exception):
    pass


class _Capture:
    """Dry runs only: finds which responses carry the posts on screen, since X changes its web app.
    A body is saved only if it contains the id of a post visible in the feed; for everything else only
    the host and path are noted. Message, chat, notification and account URLs are ignored entirely."""

    def __init__(self, page, folder: Path, ids_js: str = _IDS_JS, domain: str = "x.com", need: int = 1):
        self.page, self.folder = page, folder
        self.ids_js, self.domain, self.need = ids_js, domain, need  # need: ids a body must contain to be saved
        self.finished: list = []
        self.unmatched: list[tuple[str, str]] = []  # (host + path, body), retried once more posts are on screen
        self.saved: list[str] = []
        page.on("requestfinished", self._on_finished)

    def _on_finished(self, request) -> None:
        parts = urlsplit(request.url)
        host = parts.hostname or ""
        if (host == self.domain or host.endswith("." + self.domain)) and not parts.path.lower().endswith(_STATIC) \
                and not _PRIVATE_URL.search(parts.path) and not _PRIVATE_QUERY.search(parts.query):
            self.finished.append(request)

    def save(self) -> None:
        while self.finished:
            request = self.finished.pop(0)
            parts = urlsplit(request.url)
            try:
                self.unmatched.append((f"{parts.hostname}{parts.path}", request.response().text()))
            except Exception:
                continue  # no body, or no longer available
        ids = self.page.evaluate(self.ids_js)
        left = []
        for where, body in self.unmatched:
            if sum(i in body for i in ids) < self.need:
                left.append((where, body))
                continue
            try:
                private = is_private(json.loads(body))
            except ValueError:
                private = False
            if private:
                continue
            self.folder.mkdir(parents=True, exist_ok=True)
            name = f"capture-{len(self.saved) + 1:03d}.txt"
            (self.folder / name).write_text(f"{where}\n{body}", encoding="utf-8")
            self.saved.append(f"{name}: {where}")
        self.unmatched = left

    def report(self) -> list[str]:
        self.page.remove_listener("requestfinished", self._on_finished)
        if self.folder.exists() or self.unmatched:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / "capture-index.txt").write_text(
                "WITH POSTS\n" + "\n".join(self.saved) + "\n\nWITHOUT POSTS (paths only)\n"
                + "\n".join(sorted({w for w, _ in self.unmatched})), encoding="utf-8")
        return [] if self.saved else ["capture: no response contained the posts on screen"]


class _XTimeline(Collector):
    source = "x"
    feed_url = "https://x.com/home"
    tab_name = ""
    operation = ""

    def wants(self, url: str) -> bool:
        # x.com/i/api/graphql/<id>/HomeLatestTimeline until 2026-12-31; api.x.com/graphql/<id>/HomeLatestTimelineQuery since
        parts = urlsplit(url)
        host = parts.hostname or ""
        return (host == "x.com" or host.endswith(".x.com")) and "/graphql/" in parts.path \
            and parts.path.rsplit("/", 1)[-1].startswith(self.operation)

    def open_feed(self, page) -> None:
        page.goto(self.feed_url, wait_until="domcontentloaded")
        tab = page.get_by_role("tab", name=self.tab_name)
        tab.wait_for(timeout=20_000)
        # Selecting the feed tab is the one click allowed besides scrolling. The page is drawn by the
        # server before its scripts run, so an early click does nothing: check that it took.
        for _ in range(6):
            if tab.get_attribute("aria-selected") == "true":
                return
            tab.click()
            page.wait_for_timeout(2500)
        if tab.get_attribute("aria-selected") != "true":
            raise TabNotSelected(f"the {self.tab_name!r} tab did not open")

    def collect(self, cfg, snapshot_dir: Path | None = None, on_done=None, failure_dir: Path | None = None) -> list[Post]:
        self._snapshot_dir = snapshot_dir
        return super().collect(cfg, snapshot_dir=snapshot_dir, on_done=on_done, failure_dir=failure_dir)

    def _scroll_feed(self, page, posts, drain, harvest_page) -> None:
        self.skipped: list[str] = []
        capture = _Capture(page, self._snapshot_dir) if self._snapshot_dir else None

        def drain_all() -> None:
            drain()
            if capture:
                capture.save()

        try:
            super()._scroll_feed(page, posts, drain_all, harvest_page)
        except TabNotSelected as e:
            self.skipped.append(str(e))  # never read the wrong feed as if it were people you follow
        if capture:
            self.skipped += capture.report()

    def parse(self, data: Any) -> list[Post]:
        data = _modernize(data)
        # Every tweet in the response by id, nested ones included, so replies can find their parent.
        index: dict[str, dict] = {}
        for node, _ in walk(data):
            node = _unwrap(node)
            if _is_tweet(node):
                index.setdefault(str(node["rest_id"]), node)
        posts = []
        for node, flags in walk(data, flag_keys=AD_KEYS):
            node = _unwrap(node)
            if not _is_tweet(node) or "promoted" in flags or "nested" in flags:
                continue
            author, rel = _user(node)
            if self.name == "x":
                # The feed also shows the post a followed account replied to; its author may be a stranger.
                found = "discovery" if rel.get("following") is False else "follow"
            else:
                found = "follow" if rel.get("following") is True else "discovery" if rel.get("following") is False else "unknown"
            # A repost's own text is X's truncated "RT @user: ..."; show the original instead.
            original = _unwrap((node["legacy"].get("retweeted_status_result") or {}).get("result"))
            shown = original if _is_tweet(original) else node
            legacy = shown["legacy"]
            shown_author = _user(shown)[0] if shown is original else author
            context = _context(shown, index)
            if shown is original:
                context.insert(0, {"kind": "repost", "external_id": str(node["rest_id"]),
                                   "url": f"https://x.com/{author['handle'] or 'i'}/status/{node['rest_id']}",
                                   "author": author, "text": None, "posted_at": _x_time(node["legacy"].get("created_at")),
                                   "media": []})
            posts.append(Post(
                source="x",
                external_id=str(shown["rest_id"]),
                url=f"https://x.com/{shown_author['handle'] or 'i'}/status/{shown['rest_id']}",
                author=shown_author,
                text=_text(shown),
                posted_at=_x_time(legacy.get("created_at")),
                media=_media(legacy),
                metrics={k: legacy[v] for k, v in (("likes", "favorite_count"), ("comments", "reply_count"), ("reposts", "retweet_count"))
                         if isinstance(legacy.get(v), int)},
                found_via=found,
                context=context,
            ))
        return posts


class XFollowing(_XTimeline):
    name = "x"
    tab_name = "Following"
    operation = "HomeLatestTimeline"
    max_posts = 150


class XForYou(_XTimeline):
    name = "x-foryou"
    tab_name = "For you"
    operation = "HomeTimeline"
    max_posts = 100
