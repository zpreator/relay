"""Collectors for the sites that need a logged-in session. Read-only: they open a feed and scroll."""

from .instagram import InstagramFeed
from .linkedin import LinkedInFeed
from .x import XFollowing, XForYou

COLLECTORS = {c.name: c for c in (InstagramFeed, XFollowing, XForYou, LinkedInFeed)}
