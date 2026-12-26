"""The personal algorithm's settings: one JSON document, edited from the app's settings page."""
from psycopg.types.json import Jsonb

SOURCES = ("x", "instagram", "linkedin", "reddit", "strava", "hn", "rss", "espn", "youtube", "tiktok")
PEOPLE_SOURCES = ("x", "instagram", "linkedin", "strava", "reddit")

DEFAULTS = {
    # Multiplier per source on the ranking score (1 = normal, 0 = hide).
    "mix": {s: 1.0 for s in SOURCES},
    # How much discovery (posts from accounts you don't follow) reaches the feed, relative to follows (1.0).
    # "topic": discovery that matches a topic you look for; "other": everything else.
    "discovery": {"topic": 0.7, "other": 0.2},
    # Handles whose posts go to the People tab, per platform (without @).
    "people": {s: [] for s in PEOPLE_SOURCES},
    "subreddits": [],
    # Activity goals checked against your own Strava activities, e.g.
    # {"sport": "run", "period": "week", "km": 25}
    "goals": [],
}


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = _merge(base[k], v) if isinstance(base.get(k), dict) and isinstance(v, dict) else v
    return out


def load(conn) -> dict:
    row = conn.execute("SELECT value FROM settings WHERE key = 'algorithm'").fetchone()
    return _merge(DEFAULTS, row["value"] if row else {})


def save(conn, value: dict) -> dict:
    conn.execute(
        """INSERT INTO settings (key, value) VALUES ('algorithm', %s)
           ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""",
        (Jsonb(value),),
    )
    return value


def clean_handle(h: str) -> str:
    return h.strip().lstrip("@").lower()
