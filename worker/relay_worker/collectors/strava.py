"""Strava: friends' activities from the dashboard's following feed, and the owner's own recent activities.

Where the data comes from (found in a probe snapshot, 2026-12-26):
- The dashboard renders its first few entries as HTML only. Older ones arrive as JSON from
  /dashboard/feed?feed_type=following&athlete_id=<you>&before=<unix s>&cursor=<rank>, which the page calls
  when you scroll. We open the dashboard, scroll a little, then ask that same endpoint for the newest page
  (before = now) and follow its cursor for a few pages. Feed stats are display strings ("11.58 mi",
  "2h 14m"), so they're converted to meters and seconds here.
- The owner's own activities come from /athlete/training_activities (the training page's JSON, raw meters
  and seconds), sent as found_via "self" for the last 30 days. The server counts those toward goals.

Only significant activities become posts: outdoors (a route map, not virtual or on a trainer), with photos, and
named by the person rather than by Strava ("Morning Run"). They're sent with metrics.highlight. The owner's own
activities are always sent, because the server counts them toward goals, but the training list doesn't say whether
they have photos, so without highlight the server keeps them out of the feed.

Read-only, like every collector: it opens pages, scrolls and reads JSON the site already serves to this
session. It never gives kudos, comments or follows.
"""

from __future__ import annotations

import html
import random
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit

from .base import LOGIN_WALL, Collector, LoginNeeded, Post, RateLimited

BASE = "https://www.strava.com"
_SKIP = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".woff", ".woff2", ".ico", ".webp", ".mp4", ".yml")
_XHR = {"Accept": "application/json, text/javascript, */*; q=0.01", "X-Requested-With": "XMLHttpRequest"}

# Strava's activity types folded into the sports the goal card knows; anything else is the type, lowercased.
_SPORT = {
    "run": "run", "trailrun": "run", "virtualrun": "run",
    "ride": "ride", "gravelride": "ride", "mountainbikeride": "ride", "virtualride": "ride",
    "ebikeride": "ride", "emountainbikeride": "ride", "velomobile": "ride",
    "walk": "walk", "hike": "hike", "swim": "swim",
}
_TO_M = {"miles": 1609.344, "mile": 1609.344, "kilometers": 1000.0, "kilometer": 1000.0,
         "meters": 1.0, "meter": 1.0, "feet": 0.3048, "foot": 0.3048, "yards": 0.9144, "yard": 0.9144}
_TO_S = {"hour": 3600, "hours": 3600, "minute": 60, "minutes": 60, "second": 1, "seconds": 1}
_UNIT = re.compile(r"([\d.,:]+)\s*<abbr[^>]*title='([^']+)'", re.I)
_TAG = re.compile(r"<[^>]+>")
# Names Strava gives an activity nobody named: a time of day and the sport ("Lunch Run", "Morning Gravel Ride").
_DAYPART = re.compile(r"(?:early |late )?(?:morning|lunch|midday|noon|afternoon|evening|night)\s+(.+)", re.I)
_SPORT_WORDS = {
    "run", "trail", "ride", "gravel", "mountain", "bike", "e", "ebike", "electric", "virtual", "walk", "hike", "swim",
    "open", "water", "pool", "ski", "alpine", "backcountry", "nordic", "roller", "snowboard", "snowshoe", "skate",
    "ice", "inline", "weight", "training", "workout", "activity", "crossfit", "yoga", "pilates", "elliptical",
    "stair", "stepper", "row", "rowing", "kayak", "kayaking", "canoe", "canoeing", "surf", "surfing", "kitesurf",
    "windsurf", "sail", "golf", "rock", "climb", "climbing", "soccer", "tennis", "pickleball", "padel", "badminton",
    "squash", "racquetball", "table", "hiit", "wheelchair", "handcycle", "velomobile", "skateboard", "stand", "up",
    "paddling", "paddle", "treadmill", "track", "long", "race", "commute", "basketball", "volleyball", "cricket", "dance",
}


def sport(kind: str | None) -> str:
    k = (kind or "").replace(" ", "").lower()
    return _SPORT.get(k, k or "activity")


def default_name(name: str | None) -> bool:
    """True when the activity still has the name Strava (or nobody) gave it."""
    name = (name or "").strip()
    m = _DAYPART.fullmatch(name)
    words = re.findall(r"[a-z]+", (m.group(1) if m else name).lower())
    if m:
        return bool(words) and all(w in _SPORT_WORDS for w in words) and not re.search(r"[^\w\s\-]", m.group(1))
    return not name or (len(words) <= 2 and name.isascii() and bool(words) and all(w in _SPORT_WORDS for w in words))


def significant(a: dict) -> bool:
    """An outdoor activity with photos and a name of its own."""
    shown = a.get("mapAndPhotos") or {}
    outdoors = bool((shown.get("activityMap") or {}).get("url")) and not a.get("isVirtual") \
        and "virtual" not in (a.get("type") or "").lower()
    return outdoors and bool(shown.get("photoList")) and not default_name(a.get("activityName"))


def _num(s: str) -> float | None:
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def stat_meters(value: str) -> float | None:
    """'11.58<abbr title='miles'> mi</abbr>' -> 18636.2"""
    m = _UNIT.search(value or "")
    if not m or m.group(2).lower() not in _TO_M:
        return None
    n = _num(m.group(1))
    return None if n is None else n * _TO_M[m.group(2).lower()]


def stat_seconds(value: str) -> int | None:
    """'2<abbr title='hour'>h</abbr> 14<abbr title='minute'>m</abbr>' -> 8040"""
    total, seen = 0.0, False
    for num, unit in _UNIT.findall(value or ""):
        if unit.lower() in _TO_S and (n := _num(num)) is not None:
            total += n * _TO_S[unit.lower()]
            seen = True
    return int(total) if seen else None


def plain(text: str | None) -> str | None:
    """Feed descriptions are HTML (<p>, <br />, mention links); keep the words."""
    if not text:
        return None
    t = re.sub(r"\s*(?:<br\s*/?>|</p>\s*<p>)\s*", "\n", text, flags=re.I)  # Strava writes "\n<br />"
    t = html.unescape(_TAG.sub("", t))
    t = re.sub(r"[ \t]+\n", "\n", t).strip()
    return t or None


def _iso(ts: str | None) -> str | None:
    """'2026-12-26T21:33:59Z' or '2026-12-26T20:28:14+0000' -> '2026-12-26T21:33:59+00:00'"""
    if not ts:
        return None
    try:
        return datetime.strptime(ts.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z").astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def _photos(photo_list: list | None) -> list[dict]:
    out = []
    for p in photo_list or []:
        if not isinstance(p, dict):
            continue
        dims = (p.get("dimensions") or {}).get("large") or {}
        if p.get("video"):
            out.append({"type": "video", "url": p["video"], "poster": p.get("large"),
                        "w": dims.get("width"), "h": dims.get("height")})
        elif p.get("large"):
            out.append({"type": "image", "url": p["large"], "w": dims.get("width"), "h": dims.get("height")})
    return out[:20]


class StravaFeed(Collector):
    name = "strava"
    source = "strava"
    feed_url = f"{BASE}/dashboard"
    training_url = f"{BASE}/athlete/training"
    max_posts = 150
    max_scrolls = 3
    scroll_delay_s = (3.0, 6.0)
    feed_pages = 4
    own_pages = 3
    own_days = 30
    request_gap_s = (2.0, 4.0)

    def __init__(self) -> None:
        self._reset()

    def _reset(self) -> None:
        self.athlete_id: str | None = None
        self.owner_name: str | None = None
        self.cursor: dict | None = None
        self.has_more = False
        self.skipped: list[str] = []
        self.ordinary = 0  # friends' activities left out as not significant

    def wants(self, url: str) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        return (host == "strava.com" or host.endswith(".strava.com")) and host != "c.strava.com" \
            and not parts.path.lower().endswith(_SKIP)

    # ------------------------------------------------------------ parsing

    def parse(self, data: Any) -> list[Post]:
        if not isinstance(data, dict):
            return []
        if isinstance(data.get("currentAthlete"), dict):
            me = data["currentAthlete"]
            self.athlete_id = str(me.get("id") or "") or self.athlete_id
            self.owner_name = " ".join(x for x in (me.get("firstname"), me.get("lastname")) if x) or self.owner_name
            return []
        if isinstance(data.get("entries"), list):
            return self.parse_feed(data)
        if isinstance(data.get("models"), list) and "perPage" in data:
            return self.parse_own(data["models"])
        return []

    def parse_feed(self, data: dict) -> list[Post]:
        out = []
        entries = [e for e in data["entries"] if isinstance(e, dict)]
        self.has_more = bool((data.get("pagination") or {}).get("hasMore"))
        if entries and isinstance(entries[-1].get("cursorData"), dict):
            self.cursor = entries[-1]["cursorData"]
        for e in entries:
            va = e.get("viewingAthlete") or {}
            if va.get("id") and not self.athlete_id:
                self.athlete_id = str(va["id"])
                self.owner_name = self.owner_name or va.get("name")
            if e.get("entity") != "Activity" or not isinstance(e.get("activity"), dict):
                self.skipped.append(f"feed entry of kind {e.get('entity')!r}")
                continue
            a = e["activity"]
            if not significant(a):
                self.ordinary += 0 if a.get("ownedByCurrentAthlete") else 1
                continue  # your own still arrive from the training list, for goals
            if post := self.feed_activity(a):
                out.append(post)
        return out

    def feed_activity(self, a: dict) -> Post | None:
        aid = str(a.get("id") or "")
        if not aid.isdigit():
            return None
        ath = a.get("athlete") or {}
        stats = {s.get("key"): s.get("value") or "" for s in a.get("stats") or [] if isinstance(s, dict)}
        metrics: dict[str, Any] = {"sport": sport(a.get("type"))}
        for slot in ("stat_one", "stat_two", "stat_three", "stat_four"):
            label, value = (stats.get(f"{slot}_subtitle") or "").lower(), stats.get(slot) or ""
            if label == "distance" and (m := stat_meters(value)) is not None:
                metrics["distance_m"] = round(m)
            elif label == "elev gain" and (m := stat_meters(value)) is not None:
                metrics["elev_m"] = round(m)
            elif label == "time" and (s := stat_seconds(value)) is not None:
                metrics["moving_s"] = s
        kc = a.get("kudosAndComments") or {}
        metrics["likes"] = int(kc.get("kudosCount") or 0)
        metrics["comments"] = len(kc.get("comments") or [])
        metrics["highlight"] = True
        if place := (a.get("timeAndLocation") or {}).get("location"):
            metrics["location"] = place
        shown = a.get("mapAndPhotos") or {}
        route = {"type": "image", "role": "map", "url": shown["activityMap"]["url"]}
        via = "self" if a.get("ownedByCurrentAthlete") else "follow"
        suggested = a.get("activitySuggestionType") or a.get("activityContextHeader")
        return Post(
            source=self.source, external_id=aid, url=f"{BASE}/activities/{aid}",
            author={"name": ath.get("athleteName"), "handle": str(ath.get("athleteId") or "") or None},
            title=a.get("activityName"), text=plain(a.get("description")),
            posted_at=_iso(a.get("startDate")),
            media=[route, *_photos(shown.get("photoList"))][:20],
            metrics=metrics, found_via="discovery" if suggested else via,
        )

    def parse_own(self, models: list) -> list[Post]:
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.own_days)
        out = []
        for m in models:
            if not isinstance(m, dict) or not str(m.get("id") or "").isdigit():
                continue
            posted = _iso(m.get("start_time"))
            if posted is None or datetime.fromisoformat(posted) < cutoff:
                continue
            aid = str(m["id"])
            metrics: dict[str, Any] = {"sport": sport(m.get("sport_type") or m.get("activity_type_display_name"))}
            if m.get("distance_raw"):
                metrics["distance_m"] = round(float(m["distance_raw"]))
            if m.get("moving_time_raw"):
                metrics["moving_s"] = int(m["moving_time_raw"])
            if m.get("elevation_gain_raw"):
                metrics["elev_m"] = round(float(m["elevation_gain_raw"]))
            out.append(Post(
                source=self.source, external_id=aid, url=f"{BASE}/activities/{aid}",
                author={"name": self.owner_name, "handle": self.athlete_id},
                title=m.get("name"), text=(m.get("description") or "").strip() or None,
                posted_at=posted, metrics=metrics, found_via="self",
            ))
        return out

    @staticmethod
    def oldest_own(models: list) -> datetime | None:
        times = [t for m in models if isinstance(m, dict) and (t := _iso(m.get("start_time")))]
        return min((datetime.fromisoformat(t) for t in times), default=None)

    # ------------------------------------------------------------ fetching

    def _get(self, page, url: str) -> Any:
        r = page.request.get(url, headers=_XHR, timeout=30_000, fail_on_status_code=False, max_redirects=3)
        if r.status == 429:
            raise RateLimited(url.split("?")[0])
        if LOGIN_WALL.search(r.url) or r.status == 401:
            raise LoginNeeded(r.url.split("?")[0])
        if not r.ok:
            self.skipped.append(f"{url.split('?')[0]} (HTTP {r.status})")
            return None
        try:
            return r.json()
        except Exception:
            self.skipped.append(f"{url.split('?')[0]} (not JSON)")
            return None

    @staticmethod
    def _add(posts: dict, new: list[Post]) -> int:
        added = 0
        for p in new:
            if p.external_id not in posts:
                posts[p.external_id] = p
                added += 1
        return added

    def _scroll_feed(self, page, posts, drain, harvest_page) -> None:
        self._reset()
        super()._scroll_feed(page, posts, drain, harvest_page)  # dashboard, a few scrolls; picks up who you are

        # Friends: the feed endpoint from the top, then its cursor.
        if self.athlete_id:
            before, cursor = int(time.time()), int(time.time() * 1000)
            for _ in range(self.feed_pages):
                time.sleep(random.uniform(*self.request_gap_s))
                q = urlencode({"feed_type": "following", "athlete_id": self.athlete_id,
                               "before": before, "cursor": cursor})
                self.cursor, self.has_more = None, False
                data = self._get(page, f"{BASE}/dashboard/feed?{q}")
                if not isinstance(data, dict) or not isinstance(data.get("entries"), list) or not data["entries"]:
                    break
                self._add(posts, self.parse_feed(data))
                c = self.cursor or {}
                if not self.has_more or c.get("updated_at") is None or c.get("rank") is None:
                    break
                before, cursor = int(c["updated_at"]), int(float(c["rank"]))
        else:
            self.skipped.append("following feed (couldn't tell which athlete is signed in)")

        # Yours: the training page (its own XHR is harvested by drain), then pages until 30 days back.
        page.goto(self.training_url, wait_until="domcontentloaded")
        page.wait_for_timeout(random.uniform(4000, 6000))
        self._check_page(page)
        drain()
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.own_days)
        base_q = {"keywords": "", "sport_type": "", "tags": "", "commute": "", "private_activities": "",
                  "trainer": "", "gear": "", "new_activity_only": "false"}
        for n in range(1, self.own_pages + 1):
            time.sleep(random.uniform(*self.request_gap_s))
            data = self._get(page, f"{BASE}/athlete/training_activities?{urlencode({**base_q, 'page': n})}")
            models = data.get("models") if isinstance(data, dict) else None
            if not isinstance(models, list) or not models:
                break
            added = self._add(posts, self.parse_own(models))
            oldest = self.oldest_own(models)
            if oldest is None or oldest < cutoff or (n > 1 and added == 0):
                break
