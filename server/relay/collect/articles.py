"""Fetch linked articles (Hacker News, RSS) and keep their readable text and a short excerpt.

The full text powers the in-app reader; the excerpt fills title-only cards until the
ranking worker writes an AI summary. Personal-use reader view only, never republished.
"""
import logging
import re
from concurrent.futures import ThreadPoolExecutor

import httpx
import trafilatura

log = logging.getLogger("relay.collect.articles")
UA = "Mozilla/5.0 (X11; Linux x86_64) relay-reader/0.1 (personal reader)"
MAX_BYTES = 3_000_000
SKIP_HOSTS = ("youtube.com", "youtu.be", "x.com", "twitter.com", "news.ycombinator.com")
_SENT = re.compile(r"(?<=[.!?])\s+")

TODO = """SELECT id, url FROM items
          WHERE article_at IS NULL AND url IS NOT NULL AND collector IN ('hn', 'rss')
            AND posted_at > now() - interval '4 days'
          ORDER BY fetched_at DESC LIMIT %s"""


def excerpt_from(text: str, limit: int = 320) -> str:
    out = ""
    for s in _SENT.split(text.strip()):
        if len(out) + len(s) > limit:
            break
        out = f"{out} {s}".strip()
    return out or text[:limit].rsplit(" ", 1)[0] + "…"


def extract(client: httpx.Client, url: str) -> tuple[str | None, str | None]:
    """Return (article text, excerpt); (None, None) when there's nothing readable."""
    if any(h in url for h in SKIP_HOSTS) or url.lower().endswith(".pdf"):
        return None, None
    with client.stream("GET", url) as r:
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return None, None
        body = b""
        for chunk in r.iter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                return None, None
    html = body.decode(r.encoding or "utf-8", errors="replace")
    text = trafilatura.extract(html, url=url, include_comments=False, include_tables=False,
                               favor_precision=True, deduplicate=True)
    meta = trafilatura.extract_metadata(html)
    desc = (meta.description or "").strip() if meta else ""
    if text and len(text) < 400:  # navigation scraps, cookie walls, paywall stubs
        text = None
    excerpt = desc if len(desc) >= 60 else (excerpt_from(text) if text else None)
    excerpt = re.sub(r"\s+", " ", excerpt).strip()[:400] if excerpt else None
    return (text[:60_000] if text else None), excerpt


def run(conn, cfg: dict) -> int:
    rows = conn.execute(TODO, (int((cfg.get("articles") or {}).get("per_run", 30)),)).fetchall()
    if not rows:
        return 0
    done = 0
    with httpx.Client(headers={"User-Agent": UA}, timeout=15, follow_redirects=True) as client:
        def one(r):
            try:
                return r["id"], *extract(client, r["url"])
            except Exception as e:  # noqa: BLE001 - one bad site must not stop the rest
                log.info("article %s: %s", r["url"][:80], type(e).__name__)
                return r["id"], None, None
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(one, rows))
    for item_id, text, excerpt in results:
        conn.execute("UPDATE items SET article = %s, excerpt = %s, article_at = now() WHERE id = %s",
                     (text, excerpt, item_id))
        done += 1 if (text or excerpt) else 0
    return done
