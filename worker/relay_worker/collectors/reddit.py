"""Reddit: the JSON listings Reddit serves to its own signed-in web users, fetched through the worker's
browser session (context.request shares the profile's cookies). No API key, no page scrolling.

Per run, at most MAX_REQUESTS listing requests, at least 2 s apart:
- /api/me.json first, to check the session is signed in;
- the home feed (/best.json) and each followed subreddit's hot list, sent as found_via "follow";
- r/popular, sent as discovery, only when follow_only is off.
Subreddits and avoided topics come from the server's settings page (GET /api/worker/config).
Topic search isn't used: Reddit answers /search.json with HTTP 403 for a signed-in browser session
(seen on every attempt on 2026-12-26).
- after the listings, the comment threads (/comments/<id>.json) of up to MAX_THREADS of the posts just found:
  ones never read first, then ones whose comment count has grown by half. What was read is remembered in
  state\\reddit-comments.json. Reddit refuses these to anyone not signed in, so the server can't fetch them.
Stickied, NSFW and promoted posts are skipped, and so is anything matching an avoided topic.
"""

from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path
from typing import Any

from ..browser import open_profile
from ..config import Config
from .base import Collector, LoginNeeded, Post, RateLimited, iso_from_unix, fit

BASE = "https://www.reddit.com"
MAX_REQUESTS = 40
MAX_THREADS = 40  # comment threads per run
MAX_COMMENTS = 200  # kept per thread, in the order Reddit shows them
MAX_DEPTH = 6


def _clean(url: str | None) -> str | None:
    return url.replace("&amp;", "&") if url else url  # raw_json=1 should already do this


def parse_thread(data: Any) -> list[dict[str, Any]]:
    """A thread as a flat list in reading order, each comment with its depth (0 = answers the post)."""
    out: list[dict[str, Any]] = []

    def walk(listing: Any, depth: int) -> None:
        children = ((listing or {}).get("data") or {}).get("children") or [] if isinstance(listing, dict) else []
        for child in children:
            c = child.get("data") or {}
            if child.get("kind") != "t1" or len(out) >= MAX_COMMENTS:
                continue  # "more" stubs hold only ids
            if depth == 0 and c.get("stickied"):
                continue  # moderator notices
            replies = c.get("replies") if isinstance(c.get("replies"), dict) else None
            text = (c.get("body") or "").strip()
            gone = text in ("", "[deleted]", "[removed]")
            if gone and not replies:
                continue
            out.append({
                "id": str(c.get("id") or ""), "author": None if c.get("author") in (None, "[deleted]") else f"u/{c['author']}",
                "text": ("[deleted]" if gone else text)[:10000],
                "score": None if c.get("score_hidden") or gone else c.get("score"),
                "posted_at": iso_from_unix(c.get("created_utc")), "depth": depth,
            })
            if depth < MAX_DEPTH:
                walk(replies, depth + 1)

    if isinstance(data, list) and len(data) == 2:
        walk(data[1], 0)
    return out


def pick_threads(posts: list[Post], read: dict[str, int]) -> list[Post]:
    """Posts whose comments to read this run: never read first (busiest first), then the ones that grew most."""
    def count(p: Post) -> int:
        return p.metrics.get("comments") or 0
    new = sorted((p for p in posts if p.external_id not in read and count(p)), key=count, reverse=True)
    grown = sorted((p for p in posts if p.external_id in read and count(p) >= max(5, read[p.external_id] * 1.5)),
                   key=lambda p: count(p) / max(1, read[p.external_id]), reverse=True)
    return (new + grown)[:MAX_THREADS]


def _media(d: dict) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    shown = ((d.get("preview") or {}).get("images") or [{}])[0]
    preview = fit([shown.get("source") or {}, *(shown.get("resolutions") or [])]) or {}
    poster = _clean(preview.get("url"))
    video = ((d.get("secure_media") or d.get("media") or {}).get("reddit_video") or {})
    if video.get("fallback_url"):
        out.append({"type": "video", "url": _clean(video["fallback_url"]), "poster": poster,
                    "w": video.get("width"), "h": video.get("height")})
        return out
    meta = d.get("media_metadata") or {}
    for g in (d.get("gallery_data") or {}).get("items") or []:
        item = meta.get(g.get("media_id")) or {}
        s = item.get("s") or {}
        if s.get("u"):  # a still photo; animated ones have no smaller version that moves
            s = fit([s, *(item.get("p") or [])], "x", "y")
        url = _clean(s.get("u") or s.get("gif"))
        if url:
            out.append({"type": "image", "url": url, "w": s.get("x"), "h": s.get("y")})
    if out:
        return out
    if poster:
        out.append({"type": "image", "url": poster, "w": preview.get("width"), "h": preview.get("height")})
    return out


class RedditFeed(Collector):
    name = "reddit"
    source = "reddit"
    max_posts = 400  # 25 per subreddit; listing requests are the real cap
    request_gap_s = (2.0, 3.5)

    def __init__(self, settings: dict | None = None):
        self.settings = settings  # None: fetched from the server at collect time
        self.threads: list[dict] = []  # comment threads read this run, sent after the posts

    # ------------------------------------------------------------------ planning

    def plan(self, settings: dict, follow_only: bool = False) -> list[tuple[str, str]]:
        """(url, found_via) for this run, within MAX_REQUESTS - 1 (the sign-in check uses one)."""
        follow = [(f"{BASE}/best.json?limit=50&raw_json=1", "follow")]
        subs = [s for s in settings.get("subreddits") or [] if re.fullmatch(r"[A-Za-z0-9_]{2,21}", s)]
        random.shuffle(subs)  # over the cap, a different subset each run
        follow += [(f"{BASE}/r/{s}/hot.json?limit=25&raw_json=1", "follow") for s in subs]
        discover = [] if follow_only else [(f"{BASE}/r/popular.json?limit=25&raw_json=1", "discovery")]
        budget = MAX_REQUESTS - 1
        keep = follow[: max(1, budget - len(discover))]
        return keep + discover[: budget - len(keep)]

    # ------------------------------------------------------------------ parsing

    def parse(self, data: Any, found_via: str = "follow", avoid: list[str] | None = None) -> list[Post]:
        avoid_re = re.compile("|".join(re.escape(a) for a in avoid), re.I) if avoid else None
        posts = []
        for child in ((data or {}).get("data") or {}).get("children") or []:
            if child.get("kind") != "t3":
                continue
            d = child.get("data") or {}
            if d.get("stickied") or d.get("over_18") or d.get("promoted") or not d.get("name"):
                continue
            title, body = d.get("title") or "", d.get("selftext") or ""
            if avoid_re and avoid_re.search(f"{title}\n{body}"):
                continue
            text = body or None
            link = d.get("url_overridden_by_dest")
            if not text and link and not d.get("is_self") and not _media(d):
                text = link  # a link post: show where it goes
            posts.append(Post(
                source="reddit",
                external_id=d["name"],
                url=BASE + d["permalink"] if d.get("permalink") else None,
                author={"name": f"r/{d.get('subreddit')}", "handle": f"u/{d.get('author')}"},
                title=title or None,
                text=text,
                posted_at=iso_from_unix(d.get("created_utc")),
                media=_media(d),
                metrics={"score": d.get("ups") or 0, "comments": d.get("num_comments") or 0},
                found_via=found_via,
            ))
        return posts

    # ------------------------------------------------------------------ the run

    def _settings(self, cfg: Config) -> dict:
        if self.settings is not None:
            return self.settings
        from ..server import ServerError, TokenUnavailable, WorkerAPI

        try:
            with WorkerAPI(cfg) as api:
                return api.worker_config() or {}
        except (ServerError, TokenUnavailable):
            return {}  # still collect the home feed and r/popular

    def _get(self, context, url: str, *, auth_check: bool = False):
        """One listing. A refused listing (e.g. search, which Reddit doesn't serve to cookie sessions as JSON)
        is skipped; only the sign-in check itself turns a refusal into LOGIN NEEDED."""
        r = context.request.get(url, headers={"Accept": "application/json"}, timeout=30_000,
                                fail_on_status_code=False, max_redirects=3)
        if r.status == 429:
            raise RateLimited(url.split("?")[0])
        refused = r.status in (401, 403) or "/login" in r.url
        if refused and auth_check:
            raise LoginNeeded(r.url.split("?")[0])
        if refused or not r.ok:
            self.skipped.append(f"{url.split('?')[0]} (HTTP {r.status})")
            return None
        try:
            return r.json()
        except Exception:
            return None  # an HTML page instead of JSON (e.g. a block page): skip it

    @staticmethod
    def _read_file(cfg: Config) -> Path:
        return cfg.state_dir / "reddit-comments.json"

    def read_threads(self, cfg: Config, context, posts: list[Post], snapshot_dir: Path | None) -> None:
        self.threads = []
        try:
            read = json.loads(self._read_file(cfg).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            read = {}
        for n, p in enumerate(pick_threads(posts, read), start=1):
            time.sleep(random.uniform(*self.request_gap_s))
            data = self._get(context, f"{BASE}/comments/{p.external_id.removeprefix('t3_')}.json"
                                      f"?limit={MAX_COMMENTS}&depth={MAX_DEPTH + 1}&sort=confidence&raw_json=1")
            if data is None:
                continue
            if snapshot_dir is not None and n <= 3:
                snapshot_dir.mkdir(parents=True, exist_ok=True)
                (snapshot_dir / f"comments-{n:03d}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            self.threads.append({"external_id": p.external_id, "total": p.metrics.get("comments") or 0,
                                 "comments": parse_thread(data)})

    def threads_sent(self, cfg: Config) -> None:
        """Remember what the server now has, so the next run reads other threads."""
        try:
            read = json.loads(self._read_file(cfg).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            read = {}
        for t in self.threads:
            read.pop(t["external_id"], None)  # newest last
            read[t["external_id"]] = t["total"]
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._read_file(cfg).with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(list(read.items())[-5000:])), encoding="utf-8")
        tmp.replace(self._read_file(cfg))

    def collect(self, cfg: Config, snapshot_dir: Path | None = None, on_done=None,
                failure_dir: Path | None = None) -> list[Post]:
        settings = self._settings(cfg)
        avoid = list(settings.get("topics_avoid") or [])
        plan = self.plan(settings, cfg.follow_only)
        posts: dict[str, Post] = {}
        self.skipped: list[str] = []
        with open_profile(cfg, headless=True) as context:
            me = self._get(context, f"{BASE}/api/me.json?raw_json=1", auth_check=True) or {}
            if not (me.get("data") or {}).get("name"):
                raise LoginNeeded("reddit session (api/me has no user)")
            for n, (url, via) in enumerate(plan, start=1):
                time.sleep(random.uniform(*self.request_gap_s))
                data = self._get(context, url)
                if snapshot_dir is not None and data is not None:
                    snapshot_dir.mkdir(parents=True, exist_ok=True)
                    (snapshot_dir / f"{n:03d}.json").write_text(json.dumps({"url": url, "body": data}, ensure_ascii=False),
                                                                encoding="utf-8")
                for p in self.parse(data, via, avoid):
                    posts.setdefault(p.external_id, p)  # followed beats discovery: follow URLs come first
            result = sorted(posts.values(), key=lambda p: p.posted_at or "", reverse=True)[: self.max_posts]
            try:
                self.read_threads(cfg, context, result, snapshot_dir)
            except RateLimited:  # keep the posts; the next run tries the comments again
                self.skipped.append("comments (Reddit asked to slow down)")
            if on_done is not None:
                on_done(context, result)
        return result
