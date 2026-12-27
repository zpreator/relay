"""Collectors for the sites that need a logged-in session. Read-only: they open a feed and scroll,
or (Reddit) read the JSON listings the site serves its signed-in users."""

from .instagram import InstagramFeed
from .linkedin import LinkedInFeed
from .reddit import RedditFeed
from .strava import StravaFeed
from .x import XFollowing, XForYou

COLLECTORS = {c.name: c for c in (InstagramFeed, XFollowing, XForYou, LinkedInFeed, RedditFeed, StravaFeed)}
