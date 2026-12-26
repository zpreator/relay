"""X home timelines: Following (chronological) and For You (discovery), from the web app's GraphQL JSON."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from .base import Collector, Post, walk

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


class _XTimeline(Collector):
    source = "x"
    feed_url = "https://x.com/home"
    tab_name = ""
    operation = ""

    def wants(self, url: str) -> bool:
        return "/i/api/graphql/" in url and f"/{self.operation}" in url

    def open_feed(self, page) -> None:
        page.goto(self.feed_url, wait_until="domcontentloaded")
        tab = page.get_by_role("tab", name=self.tab_name)
        tab.wait_for(timeout=20_000)
        if tab.get_attribute("aria-selected") != "true":
            tab.click()  # selecting the feed tab is the one click allowed besides scrolling

    def parse(self, data: Any) -> list[Post]:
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
                found = "follow"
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
