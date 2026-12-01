"""X home timelines: Following (chronological) and For You (discovery), from the web app's GraphQL JSON."""

from __future__ import annotations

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
        posts = []
        for node, flags in walk(data, flag_keys=AD_KEYS):
            if node.get("__typename") == "TweetWithVisibilityResults":
                node = node.get("tweet") or {}
            legacy = node.get("legacy")
            if not (isinstance(legacy, dict) and "full_text" in legacy and node.get("rest_id")):
                continue
            if "promoted" in flags or "nested" in flags:
                continue
            author, rel = _user(node)
            note = (((node.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {}).get("text")
            if self.name == "x":
                found = "follow"
            else:
                found = "follow" if rel.get("following") is True else "discovery" if rel.get("following") is False else "unknown"
            posts.append(Post(
                source="x",
                external_id=str(node["rest_id"]),
                url=f"https://x.com/{author['handle'] or 'i'}/status/{node['rest_id']}",
                author=author,
                text=note or legacy.get("full_text"),
                posted_at=_x_time(legacy.get("created_at")),
                media=_media(legacy),
                metrics={k: legacy[v] for k, v in (("likes", "favorite_count"), ("comments", "reply_count"), ("reposts", "retweet_count"))
                         if isinstance(legacy.get(v), int)},
                found_via=found,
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
