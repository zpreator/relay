"""Import CacheCow downloads by scanning its folder tree (its SQLite DB lives in another LXC).

Layouts seen on disk:
  YouTube: <tag>/<channel>/<channel> - Shorts|Videos|Live/<channel> - <title>.mp4  (+ .webp thumb)
  TikTok:  <tag>/<handle>/<handle>/<handle> - <caption>.mp4                       (no thumb)
"""
import os
import pathlib
from datetime import datetime, timezone
from urllib.parse import quote

from .. import db

ROOT = pathlib.Path(os.environ.get("CACHECOW_DIR", "/cachecow"))
URL_BASE = "/media/YouTube/"
TECH_TAGS = {"education", "science", "science and tech"}


def _url(rel: pathlib.PurePath) -> str:
    return URL_BASE + quote(rel.as_posix())


def parse(rel: pathlib.PurePath) -> dict | None:
    """Turn a relative .mp4 path into an item dict, or None to skip."""
    parts = rel.parts
    if len(parts) != 4 or rel.suffix.lower() != ".mp4" or parts[3].startswith("._"):
        return None
    tag, owner, sub, fname = parts
    stem = fname[: -len(rel.suffix)]
    title = stem.split(" - ", 1)[1] if " - " in stem else stem
    if sub.endswith(" - Shorts"):
        source, kind = "youtube", "short"
    elif sub.endswith(" - Videos") or sub.endswith(" - Live") or sub.endswith(" - Streams"):
        source, kind = "youtube", "video"
    elif sub == owner:
        source, kind = "tiktok", "short"
    else:
        return None
    tabs = ["mixed"]
    if kind == "short":
        tabs.append("shorts")
    elif tag.lower() in TECH_TAGS:
        tabs.append("tech")
    thumb = rel.with_suffix(".webp")
    media = {"type": "video", "url": _url(rel)}
    if (ROOT / thumb).exists():
        media["poster"] = _url(thumb)
    return {
        "source": source,
        "external_id": rel.as_posix(),
        "kind": kind,
        "tabs": tabs,
        "title": None if kind == "short" else title,
        "body": title if kind == "short" else None,
        "author_name": owner,
        "author_handle": f"@{owner}" if source == "tiktok" else owner,
        "media": [media],
        "weight": 1.0 if kind == "short" else 0.8,
    }


def run(conn, cfg: dict) -> int:
    if not ROOT.is_dir() or not any(ROOT.iterdir()):
        raise RuntimeError(f"{ROOT} missing or empty")
    items, keep = [], set()
    for dirpath, _dirs, files in os.walk(ROOT):
        for f in files:
            if not f.lower().endswith(".mp4"):
                continue
            full = pathlib.Path(dirpath, f)
            rel = full.relative_to(ROOT)
            it = parse(rel)
            if not it:
                continue
            it["posted_at"] = datetime.fromtimestamp(full.stat().st_mtime, timezone.utc)
            items.append(it)
            keep.add(db.item_id(it["source"], it["external_id"]))
    new = db.upsert_items(conn, "cachecow", items)
    # Files CacheCow deleted disappear from the feed too (only when the scan found files).
    if keep:
        conn.execute("DELETE FROM items WHERE collector = 'cachecow' AND NOT (id = ANY(%s))", (list(keep),))
    return new
