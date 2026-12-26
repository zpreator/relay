"""Connection pool, schema setup and the shared item upsert."""
import hashlib
import os
import pathlib
from datetime import datetime, timezone

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .lang import detect_for as detect_lang

pool = ConnectionPool(
    os.environ.get("DATABASE_URL", ""),
    min_size=1,
    max_size=8,
    kwargs={"row_factory": dict_row},
    open=False,
)


def init() -> None:
    pool.open(wait=True, timeout=90)
    sql = (pathlib.Path(__file__).parent / "schema.sql").read_text()
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_lock(7310)")
        try:
            conn.execute(sql)
        finally:
            conn.execute("SELECT pg_advisory_unlock(7310)")


def item_id(source: str, external_id: str) -> str:
    return f"{source}-{hashlib.sha1(external_id.encode()).hexdigest()[:16]}"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


_UPSERT = """
INSERT INTO items (id, collector, source, external_id, kind, tabs, title, body, url,
                   author_name, author_handle, posted_at, media, metrics, discovery, weight, context, lang, own)
VALUES (%(id)s, %(collector)s, %(source)s, %(external_id)s, %(kind)s, %(tabs)s, %(title)s, %(body)s,
        %(url)s, %(author_name)s, %(author_handle)s, %(posted_at)s, %(media)s, %(metrics)s,
        %(discovery)s, %(weight)s, %(context)s, %(lang)s, %(own)s)
ON CONFLICT (source, external_id) DO {action}
RETURNING (xmax = 0) AS inserted
"""
_ON_UPDATE = ("UPDATE SET metrics = EXCLUDED.metrics, title = EXCLUDED.title, media = EXCLUDED.media, "
              "weight = EXCLUDED.weight, context = COALESCE(EXCLUDED.context, items.context)")


def upsert_items(conn, collector: str, items: list[dict], update: bool = False) -> int:
    """Insert items; on conflict optionally refresh metrics. Returns how many were new."""
    sql = _UPSERT.format(action=_ON_UPDATE if update else "NOTHING")
    now = utcnow()
    new = 0
    with conn.cursor() as cur:
        for it in items:
            posted = it.get("posted_at") or now
            if posted > now:
                posted = now
            row = {
                "id": item_id(it["source"], it["external_id"]),
                "collector": collector,
                "source": it["source"],
                "external_id": it["external_id"],
                "kind": it.get("kind", "post"),
                "tabs": sorted(set(it.get("tabs") or ["mixed"])),
                "title": it.get("title"),
                "body": it.get("body"),
                "url": it.get("url"),
                "author_name": it.get("author_name"),
                "author_handle": it.get("author_handle"),
                "posted_at": posted,
                "media": Jsonb(it.get("media") or []),
                "metrics": Jsonb(it.get("metrics") or {}),
                "discovery": bool(it.get("discovery")),
                "weight": float(it.get("weight", 1.0)),
                "context": Jsonb(it["context"]) if it.get("context") else None,
                "lang": detect_lang(it["source"], it.get("title"), it.get("body")),
                "own": bool(it.get("own")),
            }
            cur.execute(sql, row)
            r = cur.fetchone()
            if r and r["inserted"]:
                new += 1
    return new
