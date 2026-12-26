"""Server-side collector loop: `python -m relay.collect` (or `... once <job>`)."""
import logging
import pathlib
import sys
import time
from datetime import timedelta

import yaml

from .. import db
from . import articles, cachecow, espn, goals, hn, langtag, rss
from .. import topics

log = logging.getLogger("relay.collect")
CONFIG = pathlib.Path(__file__).resolve().parents[2] / "config" / "sources.yml"

JOBS = {
    # id: (display name, seconds between runs, function)
    "cachecow": ("CACHECOW", 600, cachecow.run),
    "rss": ("RSS / NEWS", 900, rss.run),
    "hn": ("HACKER NEWS", 1200, hn.run),
    "espn": ("SPORTS NEWS", 300, espn.run),
    "scores": ("LIVE SCORES", 60, espn.run_scores),
    "articles": ("ARTICLE READER", 300, articles.run),
    "langtag": ("LANGUAGE FILTER", 120, langtag.run),
    "topics": ("TOPIC TAGGER", 180, topics.run),
    "goals": ("STRAVA GOALS", 1800, goals.run),
}


def load_cfg() -> dict:
    return yaml.safe_load(CONFIG.read_text()) or {}


def record(conn, jid: str, state: str, note: str | None, every: int) -> None:
    # Jobs that create no items report what they did instead.
    if jid == "langtag":  # posts hidden as non-English
        q, args = "SELECT count(*) AS n FROM items WHERE lang NOT IN ('en', 'und') AND fetched_at > now() - interval '24 hours'", ()
    elif jid == "topics":  # posts tagged with topics
        q, args = "SELECT count(*) AS n FROM items WHERE topics_at > now() - interval '24 hours'", ()
    elif jid == "goals":  # goal cards showing
        q, args = "SELECT count(*) AS n FROM items WHERE collector = 'goals'", ()
    elif jid == "articles":  # articles read
        q, args = ("SELECT count(*) AS n FROM items WHERE article_at > now() - interval '24 hours' "
                   "AND (article IS NOT NULL OR excerpt IS NOT NULL)"), ()
    else:
        q, args = "SELECT count(*) AS n FROM items WHERE collector = %s AND fetched_at > now() - interval '24 hours'", (jid,)
    n = conn.execute(q, args).fetchone()["n"]
    now = db.utcnow()
    conn.execute(
        """INSERT INTO collectors (id, name, node, last_run, next_run, state, note, items_24h)
           VALUES (%s, %s, 'SRV', %s, %s, %s, %s, %s)
           ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, last_run = EXCLUDED.last_run,
             next_run = EXCLUDED.next_run, state = EXCLUDED.state, note = EXCLUDED.note,
             items_24h = EXCLUDED.items_24h""",
        (jid, JOBS[jid][0], now, now + timedelta(seconds=every), state, note, n),
    )


def run_job(jid: str) -> None:
    name, every, fn = JOBS[jid]
    t0 = time.time()
    with db.pool.connection() as conn:
        try:
            with conn.transaction():
                res = fn(conn, load_cfg())
            # A job returns its new-item count, or (count, state, note) when partly failing.
            new, state, note = res if isinstance(res, tuple) else (res, "ok", None)
        except Exception as e:  # noqa: BLE001
            new, state, note = 0, "down", type(e).__name__.upper()[:40]
            log.exception("%s failed", jid)
        record(conn, jid, state, note, every)
    log.info("%s: %d new, %s, %.1fs", jid, new, state, time.time() - t0)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "anthropic"):  # one line per HTTP request otherwise
        logging.getLogger(noisy).setLevel(logging.WARNING)
    db.init()
    if len(sys.argv) == 3 and sys.argv[1] == "once":
        run_job(sys.argv[2])
        return
    due = {j: 0.0 for j in JOBS}
    while True:
        for jid, (_, every, _) in JOBS.items():
            if time.time() >= due[jid]:
                run_job(jid)
                due[jid] = time.time() + every
        time.sleep(15)


if __name__ == "__main__":
    main()
