"""RSS/Atom feeds from config/sources.yml (news, sports, tech blogs, arXiv)."""
import calendar
import html
import logging
import re
from datetime import datetime, timezone

import feedparser
import httpx

from .. import db

log = logging.getLogger("relay.collect.rss")

UA = "relay-feed/0.1 (personal reader; +https://github.com/zpreator/relay)"
_TAG = re.compile(r"<[^>]+>")
_ARXIV = re.compile(r"^arXiv:\S+\s+Announce Type:\s*\S+\s+Abstract:\s*", re.I)


def clean(s: str | None, limit: int = 1500) -> str:
    s = html.unescape(_TAG.sub(" ", s or ""))
    s = _ARXIV.sub("", re.sub(r"\s+", " ", s).strip())
    return s[:limit]


def _when(e) -> datetime | None:
    t = e.get("published_parsed") or e.get("updated_parsed")
    return datetime.fromtimestamp(calendar.timegm(t), timezone.utc) if t else None


def _image(e) -> str | None:
    for key in ("media_thumbnail", "media_content"):
        for m in e.get(key) or []:
            u = m.get("url")
            if u and (key == "media_thumbnail" or str(m.get("medium", "image")) == "image"):
                return u
    for l in e.get("links") or []:
        if l.get("rel") == "enclosure" and str(l.get("type", "")).startswith("image/"):
            return l.get("href")
    return None


def fetch_feed(client: httpx.Client, f: dict) -> list[dict]:
    r = client.get(f["url"])
    r.raise_for_status()
    parsed = feedparser.parse(r.content)
    out = []
    for e in parsed.entries[: f.get("cap", 30)]:
        link = e.get("link")
        ext = e.get("id") or link
        title = clean(e.get("title"), 300)
        if not ext or not title:
            continue
        img = _image(e)
        body = clean(e.get("summary") or e.get("description")) or None
        if body and body.lower().startswith(title.lower()):
            body = body[len(title):].lstrip(" :-\u2013\u2014") or None  # feeds that repeat the title
        out.append({
            "source": "rss",
            "external_id": f"{f['name']}|{ext}",
            "kind": "post",
            "tabs": list(f.get("tabs", [])) + ["mixed"],
            "title": title,
            "body": body,
            "url": link,
            "author_name": f["name"],
            "posted_at": _when(e),
            # Remote images are hot-linked; they're public news thumbnails.
            "media": [{"type": "image", "url": img, "alt": ""}] if img else [],
            "weight": float(f.get("weight", 1.0)),
            "discovery": bool(f.get("discovery", False)),
        })
    return out


def run(conn, cfg: dict) -> int:
    feeds = cfg.get("rss") or []
    new, failed = 0, []
    with httpx.Client(headers={"User-Agent": UA}, timeout=20, follow_redirects=True) as client:
        for f in feeds:
            try:
                entries = fetch_feed(client, f)
                with conn.transaction():  # savepoint: a bad feed can't poison the others
                    new += db.upsert_items(conn, "rss", entries)
            except Exception as e:  # noqa: BLE001 - one bad feed must not stop the rest
                failed.append(f"{f['name']}: {type(e).__name__}")
    if failed and len(failed) == len(feeds):
        raise RuntimeError("all feeds failed: " + "; ".join(failed))
    if failed:
        log.warning("feeds failing: %s", "; ".join(failed))
        return new, "stale", f"{len(failed)} FEED(S) FAILING"
    return new
