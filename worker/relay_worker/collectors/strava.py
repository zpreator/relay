"""Strava: friends' activities from the dashboard's following feed, and the owner's own recent activities.

PROBE STAGE: the parser isn't written yet. The handoff doc says to find the feed's data source from a
snapshot rather than guess, so for now a dry run (`once strava --dry-run`) opens the dashboard, scrolls a
few times, then opens the training page, and saves every Strava response it sees to logs\\snapshots\\.
Read-only, like every collector: it opens pages and scrolls; it never gives kudos, comments or follows.
"""

from __future__ import annotations

import random
from typing import Any
from urllib.parse import urlsplit

from .base import Collector, Post

_SKIP = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".woff", ".woff2", ".ico", ".webp", ".mp4")


class StravaFeed(Collector):
    name = "strava"
    source = "strava"
    feed_url = "https://www.strava.com/dashboard"
    training_url = "https://www.strava.com/athlete/training"
    max_posts = 100
    max_scrolls = 8
    scroll_delay_s = (3.0, 6.0)

    def wants(self, url: str) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        return (host == "strava.com" or host.endswith(".strava.com")) and not parts.path.lower().endswith(_SKIP)

    def parse(self, data: Any) -> list[Post]:
        return []  # probe stage

    def _scroll_feed(self, page, posts, drain, harvest_page) -> None:
        super()._scroll_feed(page, posts, drain, harvest_page)
        page.goto(self.training_url, wait_until="domcontentloaded")
        page.wait_for_timeout(random.uniform(4000, 6000))
        self._check_page(page)
        drain()
        harvest_page(page)
