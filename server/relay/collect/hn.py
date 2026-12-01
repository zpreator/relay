"""Hacker News front page via the official Firebase API."""
from datetime import datetime, timezone

import httpx

from .. import db

API = "https://hacker-news.firebaseio.com/v0"


def run(conn, cfg: dict) -> int:
    c = cfg.get("hn") or {}
    top_n, min_points = int(c.get("top", 60)), int(c.get("min_points", 100))
    items = []
    with httpx.Client(timeout=15) as client:
        ids = client.get(f"{API}/topstories.json").json()[:top_n]
        for i in ids:
            s = client.get(f"{API}/item/{i}.json").json() or {}
            if s.get("type") != "story" or s.get("dead") or s.get("deleted"):
                continue
            if (s.get("score") or 0) < min_points:
                continue
            discussion = f"https://news.ycombinator.com/item?id={i}"
            items.append({
                "source": "hn",
                "external_id": str(i),
                "kind": "post",
                "tabs": ["tech", "mixed"],
                "title": s.get("title"),
                "body": None,
                "url": s.get("url") or discussion,
                "author_name": "news.ycombinator.com",
                "author_handle": None,
                "posted_at": datetime.fromtimestamp(s.get("time", 0), timezone.utc),
                "metrics": {"score": s.get("score"), "comments": s.get("descendants")},
                "weight": float(c.get("weight", 1.0)),
                "discovery": True,
            })
    return db.upsert_items(conn, "hn", items, update=True)
