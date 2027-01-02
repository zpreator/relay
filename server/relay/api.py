"""Relay HTTP API. Contract: docs/api.md (feed/status/feedback/seen) and the
Windows worker section of the handoff doc (/api/worker/*)."""
import base64
import hashlib
import hmac
import html
import json
import os
import pathlib
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Literal

import httpx
import yaml
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from . import db
from . import settings as relay_settings
from . import thumbs
from . import topics as relay_topics
from .collect import espn
from .rank import TABS, WINDOW, person_key, rank

app = FastAPI(title="Relay", docs_url=None, redoc_url=None)
MEDIA_DIR = pathlib.Path(os.environ.get("MEDIA_DIR", "/data/media"))
PROFILE = pathlib.Path(__file__).resolve().parent.parent / "config" / "profile.md"
SOURCES = PROFILE.with_name("sources.yml")


@app.on_event("startup")
def _startup() -> None:
    db.init()


# ---------------------------------------------------------------- feed

_rank_cache: dict[tuple[str, str], tuple[float, list[str], dict[str, list[str]]]] = {}
_rank_lock = threading.Lock()

_CANDIDATES = """
SELECT id, source, kind, author_handle, author_name, posted_at, weight, metrics, llm, discovery,
       (SELECT array_agg(t.state) FROM item_topics it JOIN topics t ON t.id = it.topic_id
        WHERE it.item_id = i.id) AS tstates
FROM items i
WHERE (%(tab)s = ANY(tabs)
       OR (%(tab)s = 'personal' AND (source || ':' || lower(ltrim(coalesce(author_handle, ''), '@')) = ANY(%(people)s)
                                     OR source || ':' || lower(coalesce(author_name, '')) = ANY(%(people)s))))
  AND NOT EXISTS (SELECT 1 FROM item_topics it JOIN topics t ON t.id = it.topic_id
                  WHERE it.item_id = i.id AND t.state = 'avoid')
  -- Strava: only the activities the worker marked as worth showing. The rest still count toward goals.
  AND (source <> 'strava' OR metrics->>'highlight' = 'true')
  AND (%(tab)s <> 'mixed' OR coalesce((%(mix)s::jsonb ->> source)::float, 1) > 0)
  AND posted_at > %(since)s AND posted_at <= %(as_of)s + interval '1 hour'
  AND NOT EXISTS (SELECT 1 FROM dropped d WHERE d.item_id = i.id)
  AND (NOT EXISTS (SELECT 1 FROM seen s WHERE s.item_id = i.id AND s.seen_at < %(as_of)s - interval '30 minutes')
       -- a game that is still upcoming or live keeps changing, so seeing it once doesn't hide it
       OR (kind = 'score' AND COALESCE(metrics->'board'->>'status', '') <> 'final'))
  AND (author_handle IS NULL OR author_handle NOT IN (SELECT handle FROM mutes))
  AND COALESCE((llm->>'slop')::boolean, false) = false
  AND COALESCE(lang, 'und') IN ('en', 'und')
ORDER BY posted_at DESC
LIMIT 10000
"""

# Shorts: newest first. Unwatched shorts that arrived since your last session come first, then a
# "caught up" marker, then everything else (already watched, or older), still newest first.
CAUGHT_UP = "caught-up"
_SHORTS = """
SELECT i.id, i.posted_at, s.seen_at
FROM items i LEFT JOIN seen s ON s.item_id = i.id
WHERE i.kind = 'short' AND 'shorts' = ANY(i.tabs)
  AND i.posted_at > %(since)s AND i.posted_at <= %(as_of)s + interval '1 hour'
  AND NOT EXISTS (SELECT 1 FROM dropped d WHERE d.item_id = i.id)
  AND (i.author_handle IS NULL OR i.author_handle NOT IN (SELECT handle FROM mutes))
  AND COALESCE(i.lang, 'und') IN ('en', 'und')
ORDER BY i.posted_at DESC
LIMIT 4000
"""
_LAST_SHORTS_SESSION = """
SELECT max(s.seen_at) AS t FROM seen s JOIN items i ON i.id = s.item_id
WHERE i.kind = 'short' AND s.seen_at < %(cut)s
"""


def _shorts_order(conn, as_of: datetime) -> list[str]:
    cut = as_of - timedelta(minutes=30)  # anything watched after this is this session
    rows = conn.execute(_SHORTS, {"as_of": as_of, "since": as_of - timedelta(days=60)}).fetchall()
    last = conn.execute(_LAST_SHORTS_SESSION, {"cut": cut}).fetchone()["t"]
    new, rest = [], []
    for r in rows:
        unwatched = r["seen_at"] is None or r["seen_at"] >= cut
        (new if unwatched and (last is None or r["posted_at"] > last) else rest).append(r["id"])
    return new + [CAUGHT_UP] + rest


def _ranked(tab: str, as_of: datetime) -> tuple[list[str], dict[str, list[str]]]:
    """Item ids best first, and the same order split by source (shorts aside) for the source buttons."""
    key = (tab, as_of.isoformat())
    with _rank_lock:
        hit = _rank_cache.get(key)
        if hit:
            return hit[1], hit[2]
    with db.pool.connection() as conn:
        if tab == "shorts":
            ids = _shorts_order(conn, as_of)
            by_source: dict[str, list[str]] = {}
        else:
            prefs = relay_settings.load(conn)
            people = sorted({person_key(src, h) for src, hs in (prefs.get("people") or {}).items() for h in hs or []})
            prefs["people_keys"] = set(people)
            rows = conn.execute(_CANDIDATES, {"tab": tab, "as_of": as_of, "since": as_of - WINDOW[tab],
                                              "people": people, "mix": Jsonb(prefs.get("mix") or {})}).fetchall()
            ids = rank(rows, tab, as_of, prefs)
            source_of = {r["id"]: r["source"] for r in rows if r["kind"] != "short"}
            by_source = {}
            for i in ids:
                if i in source_of:
                    by_source.setdefault(source_of[i], []).append(i)
    with _rank_lock:
        _rank_cache[key] = (time.time(), ids, by_source)
        if len(_rank_cache) > 64:
            oldest = min(_rank_cache, key=lambda k: _rank_cache[k][0])
            _rank_cache.pop(oldest, None)
    return ids, by_source


def _enc(as_of: datetime, offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"t": as_of.isoformat(), "o": offset}).encode()).decode()


def _dec(cursor: str) -> tuple[datetime, int]:
    try:
        d = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return datetime.fromisoformat(d["t"]), int(d["o"])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, "bad cursor") from e


def _with_thumbs(media: list[dict] | None) -> list[dict]:
    out = []
    for m in media or []:
        t = thumbs.thumb_url(m.get("poster") if m.get("type") == "video" else m.get("url"))
        out.append({**m, "thumb": t} if t else m)
    return out


def to_api(r: dict) -> dict:
    llm = r["llm"] or {}
    kind = "post" if r["kind"] == "video" else r["kind"]
    out = {
        "id": r["id"],
        "kind": kind,
        "source": r["source"],
        "tabs": r["tabs"],
        "posted_at": r["posted_at"].isoformat(),
        "author": {"name": r["author_name"], "handle": r["author_handle"]},
        "title": r["title"],
        "text": r["body"],
        "url": r["url"],
        "media": _with_thumbs(r["media"]),
        "metrics": r["metrics"],
        "discovery": r["discovery"],
        "llm": {k: llm[k] for k in ("quality", "summary", "why", "tags") if llm.get(k) is not None},
        "excerpt": r.get("excerpt"),
        "context": [{**c, "media": _with_thumbs(c.get("media"))} for c in r.get("context") or []],
        "has_article": bool(r.get("article")),
        "own": bool(r.get("own")),
    }
    if kind == "score":
        out["score"] = (r["metrics"] or {}).get("board") or {}
        out["metrics"] = {}
    if kind == "event":
        out["event"] = {"label": llm.get("life_event") or "LIFE EVENT"}
    if kind == "goal":
        out["goal"] = (r["metrics"] or {}).get("goal") or {}
        out["metrics"] = {}
    return out


@app.get("/api/feed")
def feed(
    tab: str = "mixed",
    cursor: str | None = None,
    limit: int = Query(8, ge=1, le=50),
    source: str | None = Query(None, max_length=40),
    heads: int = Query(0, ge=0, le=12),
):
    """One page. `source` keeps one source; `heads` also returns the first few posts of every source, so the
    app can switch between sources without asking again."""
    if tab not in TABS:
        raise HTTPException(400, "unknown tab")
    as_of, offset = _dec(cursor) if cursor else (db.utcnow().replace(microsecond=0), 0)
    ids, by_source = _ranked(tab, as_of)
    if source:
        ids = by_source.get(source, [])
    page = ids[offset: offset + limit]
    tops = {s: v[:heads] for s, v in by_source.items()} if heads and not source else {}
    wanted = list({*page, *(i for v in tops.values() for i in v)})
    rows: dict[str, dict] = {}
    if wanted:
        with db.pool.connection() as conn:
            for r in conn.execute(
                """SELECT * FROM items i WHERE id = ANY(%s)
                   AND NOT EXISTS (SELECT 1 FROM dropped d WHERE d.item_id = i.id)
                   AND (author_handle IS NULL OR author_handle NOT IN (SELECT handle FROM mutes))""",
                (wanted,),
            ):
                rows[r["id"]] = r
    nxt = offset + limit
    link_context(list(rows.values()))
    out = []
    for i in page:
        if i == CAUGHT_UP:
            out.append({"id": CAUGHT_UP, "kind": "marker", "marker": "caught_up", "new_count": ids.index(CAUGHT_UP)})
        elif i in rows:
            out.append(to_api(rows[i]))
    res = {"items": out, "next_cursor": _enc(as_of, nxt) if nxt < len(ids) else None}
    if heads:
        res["sources"] = [{"source": s, "count": len(by_source[s]), "items": [to_api(rows[i]) for i in top if i in rows],
                           "next_cursor": _enc(as_of, heads) if heads < len(by_source[s]) else None}
                          for s, top in tops.items()]
    return res


def link_context(rows: list[dict]) -> None:
    """Give reply/quote context an in-app item id when Relay also holds that post."""
    keys = {(r["source"], c.get("external_id")) for r in rows for c in (r.get("context") or []) if c.get("external_id")}
    if not keys:
        return
    with db.pool.connection() as conn:
        found = {(f["source"], f["external_id"]): f["id"] for f in conn.execute(
            "SELECT id, source, external_id FROM items WHERE (source, external_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
            ([k[0] for k in keys], [k[1] for k in keys]))}
    for r in rows:
        for c in r.get("context") or []:
            c["item_id"] = found.get((r["source"], c.get("external_id")))


@app.get("/api/items/{item_id}")
def item_detail(item_id: str):
    with db.pool.connection() as conn:
        r = conn.execute("SELECT * FROM items WHERE id = %s", (item_id,)).fetchone()
    if not r:
        raise HTTPException(404, "not found")
    link_context([r])
    out = to_api(r)
    out["article"] = r["article"]
    out["comments_available"] = r["source"] in ("hn", "reddit")
    with db.pool.connection() as conn:
        out["topics"] = conn.execute(
            """SELECT t.id, t.label, t.category, t.state FROM item_topics it JOIN topics t ON t.id = it.topic_id
               WHERE it.item_id = %s ORDER BY t.category, t.label""", (item_id,)).fetchall()
    return out


_comment_cache: dict[str, tuple[float, dict]] = {}
_TAG = re.compile(r"<[^>]+>")


def _hn_text(h: str | None) -> str:
    h = re.sub(r"<p>", "\n\n", h or "", flags=re.I)
    h = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>[^<]*</a>', lambda m: html.unescape(m.group(1)), h)
    return html.unescape(_TAG.sub("", h)).strip()


@app.get("/api/items/{item_id}/comments")
def item_comments(item_id: str):
    """Comment threads: Hacker News via its public Algolia API (cached 5 min), Reddit as the worker stored them."""
    with db.pool.connection() as conn:
        r = conn.execute("SELECT source, external_id, url FROM items WHERE id = %s", (item_id,)).fetchone()
    if not r:
        raise HTTPException(404, "not found")
    if r["source"] == "reddit":
        with db.pool.connection() as conn:
            t = conn.execute("SELECT total, thread, fetched_at FROM comments WHERE item_id = %s", (item_id,)).fetchone()
        if not t:
            return {"comments": [], "total": 0, "url": r["url"], "note": "Comments for this post haven't been collected yet."}
        return {"comments": t["thread"], "total": t["total"], "url": r["url"], "fetched_at": t["fetched_at"].isoformat()}
    if r["source"] != "hn":
        return {"comments": [], "total": 0, "url": r["url"], "note": "Comments for this source aren't collected yet."}
    hit = _comment_cache.get(item_id)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        tree = httpx.get(f"https://hn.algolia.com/api/v1/items/{r['external_id']}", timeout=15).json()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, "Hacker News didn't answer") from e
    flat: list[dict] = []

    def walk(node: dict, depth: int) -> None:
        for c in node.get("children") or []:
            if len(flat) >= 200:
                return
            if c.get("author") and c.get("text"):
                flat.append({"id": str(c["id"]), "author": c["author"], "text": _hn_text(c["text"]),
                             "posted_at": c.get("created_at"), "depth": min(depth, 6)})
            walk(c, depth + 1)

    walk(tree, 0)
    out = {"comments": flat, "total": len(flat),
           "url": f"https://news.ycombinator.com/item?id={r['external_id']}"}
    _comment_cache[item_id] = (time.time(), out)
    if len(_comment_cache) > 200:
        _comment_cache.pop(min(_comment_cache, key=lambda k: _comment_cache[k][0]), None)
    return out


@app.get("/api/items")
def items(ids: str = Query(..., max_length=5000)):
    """Fresh copies of specific items (used to update live score cards in place)."""
    wanted = [i for i in ids.split(",") if i][:50]
    with db.pool.connection() as conn:
        rows = conn.execute("SELECT * FROM items WHERE id = ANY(%s)", (wanted,)).fetchall()
    link_context(rows)
    return {"items": [to_api(r) for r in rows]}


_refresh_lock = threading.Lock()
_last_forced = 0.0


@app.post("/api/refresh")
def refresh_now(tab: str = "mixed"):
    """Pull-to-refresh: fetch scoreboards right away (at most every 20 s) before the app reloads."""
    global _last_forced
    if tab not in ("sports", "mixed") or not _refresh_lock.acquire(blocking=False):
        return {"scores_refreshed": False}
    try:
        if time.time() - _last_forced < 20:
            return {"scores_refreshed": False}
        _last_forced = time.time()
        cfg = yaml.safe_load(SOURCES.read_text()) or {}
        with db.pool.connection() as conn, conn.transaction():
            espn.run_scores(conn, cfg, force=True)
        return {"scores_refreshed": True}
    except Exception:  # noqa: BLE001 - a failed fetch just means the app shows what's stored
        return {"scores_refreshed": False}
    finally:
        _refresh_lock.release()


# ---------------------------------------------------------------- settings + topics

class SettingsIn(BaseModel):
    mix: dict[str, float] | None = None
    discovery: dict[str, float] | None = None
    people: dict[str, list[str]] | None = None
    subreddits: list[str] | None = Field(default=None, max_length=200)
    goals: list[dict] | None = Field(default=None, max_length=20)


@app.get("/api/settings")
def get_settings():
    with db.pool.connection() as conn:
        return relay_settings.load(conn)


@app.put("/api/settings")
def put_settings(body: SettingsIn):
    with db.pool.connection() as conn:
        cur = relay_settings.load(conn)
        if body.mix is not None:
            cur["mix"].update({k: max(0.0, min(3.0, float(v))) for k, v in body.mix.items() if k in relay_settings.SOURCES})
        if body.discovery is not None:
            cur["discovery"].update({k: max(0.0, min(2.0, float(v))) for k, v in body.discovery.items() if k in ("topic", "other")})
        if body.people is not None:
            for src, hs in body.people.items():
                if src in relay_settings.PEOPLE_SOURCES:
                    cur["people"][src] = sorted({relay_settings.clean_handle(h) for h in hs if h and h.strip()})[:500]
        if body.subreddits is not None:
            cur["subreddits"] = sorted({re.sub(r"^/?r/", "", s.strip()).lower() for s in body.subreddits if s.strip()})
        if body.goals is not None:
            goals = []
            for g in body.goals:
                try:
                    goals.append({"sport": str(g.get("sport", "run")).lower()[:20],
                                  "period": "month" if g.get("period") == "month" else "week",
                                  "km": max(0.0, min(10000.0, float(g["km"])))})
                except (KeyError, TypeError, ValueError):
                    continue
            cur["goals"] = goals
        relay_settings.save(conn, cur)
    with _rank_lock:
        _rank_cache.clear()
    return cur


_TOPIC_STATS = """
SELECT t.id, t.label, t.category, t.state,
       count(DISTINCT i.id) AS posts,
       count(DISTINCT s.item_id) AS seen,
       count(DISTINCT f.item_id) AS kept
FROM topics t
LEFT JOIN item_topics it ON it.topic_id = t.id
LEFT JOIN items i ON i.id = it.item_id AND i.fetched_at > now() - make_interval(days => %(days)s)
LEFT JOIN seen s ON s.item_id = i.id
LEFT JOIN feedback f ON f.item_id = i.id AND f.action IN ('up', 'more', 'open')
GROUP BY t.id
HAVING count(DISTINCT i.id) > 0 OR t.state <> 'neutral'
ORDER BY count(DISTINCT s.item_id) DESC, count(DISTINCT i.id) DESC
LIMIT 600
"""


@app.get("/api/topics")
def get_topics(days: int = Query(30, ge=1, le=365)):
    """Topics you've been seeing, grouped by category, busiest first."""
    with db.pool.connection() as conn:
        rows = conn.execute(_TOPIC_STATS, {"days": days}).fetchall()
        untagged = conn.execute(
            "SELECT count(*) AS n FROM items WHERE topics_at IS NULL AND source = ANY(%s) AND fetched_at > now() - interval '3 days'",
            (list(relay_topics.TAGGED_SOURCES),)).fetchone()["n"]
    cats: dict[str, dict] = {}
    for r in rows:
        c = cats.setdefault(r["category"], {"category": r["category"], "seen": 0, "kept": 0, "posts": 0, "topics": []})
        c["topics"].append({k: r[k] for k in ("id", "label", "state", "posts", "seen", "kept")})
        for k in ("seen", "kept", "posts"):
            c[k] += r[k]
    groups = sorted(cats.values(), key=lambda c: (c["seen"], c["posts"]), reverse=True)
    return {"days": days, "tagger": relay_topics.available(), "untagged": untagged, "categories": groups}


class TopicState(BaseModel):
    state: Literal["neutral", "follow", "avoid"]


@app.put("/api/topics/{topic_id}")
def put_topic(topic_id: int, body: TopicState):
    with db.pool.connection() as conn:
        n = conn.execute("UPDATE topics SET state = %s WHERE id = %s", (body.state, topic_id)).rowcount
    if not n:
        raise HTTPException(404, "not found")
    with _rank_lock:
        _rank_cache.clear()
    return {"ok": True}


class NewTopic(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    category: str = Field(default="Custom", max_length=40)
    state: Literal["neutral", "follow", "avoid"] = "follow"


@app.post("/api/topics")
def add_topic(body: NewTopic):
    """A topic you type in yourself. Posts get it when the tagger next sees one that fits."""
    label = body.label.strip()
    with db.pool.connection() as conn:
        r = conn.execute(
            """INSERT INTO topics (key, label, category, state) VALUES (%s, %s, %s, %s)
               ON CONFLICT (key) DO UPDATE SET state = EXCLUDED.state RETURNING id""",
            (re.sub(r"\s+", " ", label).lower(), label, body.category.strip() or "Custom", body.state),
        ).fetchone()
    with _rank_lock:
        _rank_cache.clear()
    return {"id": r["id"]}


def _tag_now(item_id: str) -> None:
    """Keep/More on a post the tagger hasn't reached yet: tag it straight away (in the background)."""
    if not relay_topics.available():
        return
    try:
        with db.pool.connection() as conn:
            row = conn.execute(
                "SELECT id, source, title, body, excerpt, context, author_name FROM items WHERE id = %s AND topics_at IS NULL",
                (item_id,)).fetchone()
            if row and relay_topics._has_text(row):
                with conn.transaction():
                    relay_topics.tag(conn, [row])
    except Exception:  # noqa: BLE001 - the background tagger will retry it
        pass


# ---------------------------------------------------------------- status

@app.get("/api/status")
def status():
    with db.pool.connection() as conn:
        cs = conn.execute("SELECT * FROM collectors ORDER BY node DESC, name").fetchall()
        w = conn.execute("SELECT * FROM worker WHERE id = 1").fetchone()
        queue = conn.execute("SELECT count(*) AS n FROM items WHERE llm IS NULL AND kind <> 'short'").fetchone()["n"]
    now = db.utcnow()
    worker = None
    if w:
        alive = w["at"] and now - w["at"] < timedelta(minutes=5)
        worker = {
            "node": w["node"] or "WINDOWS GPU",
            "state": w["state"] if alive else "down",
            "note": w["note"] if alive else "NO HEARTBEAT",
            "queue": queue,
        }
    nexts = [c["next_run"] for c in cs if c["node"] == "SRV" and c["next_run"]]
    return {
        "next_sweep": min(nexts).isoformat() if nexts else None,
        "collectors": [
            {"id": c["id"], "name": c["name"], "node": c["node"],
             "last_run": c["last_run"].isoformat() if c["last_run"] else None,
             "items_24h": c["items_24h"], "state": c["state"], "note": c["note"]}
            for c in cs
        ],
        "worker": worker,
    }


# ---------------------------------------------------------------- feedback

class Feedback(BaseModel):
    item_id: str = Field(max_length=200)
    action: Literal["up", "unup", "down", "undo", "more", "mute", "unmute", "open"]
    author: str | None = Field(default=None, max_length=200)


@app.post("/api/feedback")
def feedback(fb: Feedback):
    with db.pool.connection() as conn:
        conn.execute("INSERT INTO feedback (item_id, action, author) VALUES (%s, %s, %s)",
                     (fb.item_id, fb.action, fb.author))
        if fb.action in ("up", "more"):
            threading.Thread(target=_tag_now, args=(fb.item_id,), daemon=True).start()
        if fb.action == "down":
            conn.execute("""INSERT INTO dropped (item_id) SELECT id FROM items WHERE id = %s
                            ON CONFLICT DO NOTHING""", (fb.item_id,))
        elif fb.action == "undo":
            conn.execute("DELETE FROM dropped WHERE item_id = %s", (fb.item_id,))
        elif fb.action == "mute" and fb.author:
            conn.execute("INSERT INTO mutes (handle) VALUES (%s) ON CONFLICT DO NOTHING", (fb.author,))
        elif fb.action == "unmute" and fb.author:
            conn.execute("DELETE FROM mutes WHERE handle = %s", (fb.author,))
    return {"ok": True}


class Seen(BaseModel):
    item_ids: list[str] = Field(max_length=500)


@app.post("/api/seen", status_code=204)
def seen(body: Seen):
    with db.pool.connection() as conn:
        conn.execute("""INSERT INTO seen (item_id) SELECT id FROM items WHERE id = ANY(%s)
                        ON CONFLICT DO NOTHING""", (body.item_ids,))
    return Response(status_code=204)


@app.get("/api/health")
def health():
    with db.pool.connection() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


# ---------------------------------------------------------------- Windows worker

def worker_auth(authorization: str = Header(default="")) -> None:
    token = os.environ.get("WORKER_TOKEN", "")
    if not token:
        raise HTTPException(503, "worker token not configured")
    if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "bad token")


class WCollector(BaseModel):
    id: str = Field(max_length=40)
    name: str = Field(max_length=40)
    last_run: datetime | None = None
    items_24h: int = 0
    state: Literal["ok", "stale", "down"] = "ok"
    note: str | None = Field(default=None, max_length=80)


class Heartbeat(BaseModel):
    state: Literal["running", "paused", "error"]
    note: str | None = Field(default=None, max_length=80)
    node: str = Field(default="WINDOWS GPU", max_length=40)
    gpu: dict | None = None
    collectors: list[WCollector] = []


@app.post("/api/worker/heartbeat", dependencies=[Depends(worker_auth)])
def heartbeat(hb: Heartbeat):
    with db.pool.connection() as conn:
        conn.execute(
            """INSERT INTO worker (id, node, state, note, gpu, at) VALUES (1, %s, %s, %s, %s, now())
               ON CONFLICT (id) DO UPDATE SET node = EXCLUDED.node, state = EXCLUDED.state,
                 note = EXCLUDED.note, gpu = EXCLUDED.gpu, at = EXCLUDED.at""",
            (hb.node, hb.state, hb.note, Jsonb(hb.gpu) if hb.gpu else None),
        )
        for c in hb.collectors:
            conn.execute(
                """INSERT INTO collectors (id, name, node, last_run, state, note, items_24h)
                   VALUES (%s, %s, 'WIN', %s, %s, %s, %s)
                   ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, node = 'WIN',
                     last_run = EXCLUDED.last_run, state = EXCLUDED.state, note = EXCLUDED.note,
                     items_24h = EXCLUDED.items_24h""",
                (c.id, c.name.upper(), c.last_run, c.state, c.note, c.items_24h),
            )
    return {"ok": True}


_MEDIA_EXT = {"jpg", "jpeg", "png", "webp", "gif", "mp4", "webm"}


@app.post("/api/worker/media", dependencies=[Depends(worker_auth)])
async def media(file: UploadFile = File(...), sha256: str = Form(...)):
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in _MEDIA_EXT:
        raise HTTPException(400, "unsupported file type")
    data = await file.read(200 * 1024 * 1024 + 1)
    if len(data) > 200 * 1024 * 1024:
        raise HTTPException(413, "file too large")
    digest = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(digest, sha256.lower()):
        raise HTTPException(400, "sha256 mismatch")
    rel = f"social/{digest[:2]}/{digest}.{ext}"
    path = MEDIA_DIR / rel
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(path)
    if thumbs.NAME.fullmatch(f"{digest[:2]}/{digest}.{ext}"):
        for w in thumbs.WIDTHS:  # ready before the post shows up in the feed
            await run_in_threadpool(thumbs.make, MEDIA_DIR, f"{digest[:2]}/{digest}.{ext}", w)
    return {"url": f"/media/Relay/{rel}"}


@app.get("/api/thumb/{name:path}")
def thumb(name: str, w: int = 1080):
    if w not in thumbs.WIDTHS or not thumbs.NAME.fullmatch(name):
        raise HTTPException(404, "not found")
    path = thumbs.make(MEDIA_DIR, name, w)
    if path is None:
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/webp" if path.suffix == ".webp" else None,
                        headers={"Cache-Control": "public, max-age=2592000, immutable"})


class WAuthor(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    handle: str | None = Field(default=None, max_length=200)


class WContext(BaseModel):
    """The post a reply answers, or the post a quote embeds."""
    kind: Literal["reply_to", "quote", "repost"]
    external_id: str | None = Field(default=None, max_length=500)
    url: str | None = Field(default=None, max_length=2000)
    author: WAuthor = WAuthor()
    text: str | None = Field(default=None, max_length=5000)
    posted_at: datetime | None = None
    media: list[dict] = Field(default=[], max_length=4)


class WItem(BaseModel):
    external_id: str = Field(max_length=500)
    url: str | None = Field(default=None, max_length=2000)
    author: WAuthor = WAuthor()
    title: str | None = Field(default=None, max_length=1000)
    text: str | None = Field(default=None, max_length=20000)
    posted_at: datetime | None = None
    media: list[dict] = Field(default=[], max_length=20)
    metrics: dict = {}
    found_via: Literal["follow", "feed", "self"] = "follow"  # self = your own activity (Strava)
    kind: Literal["post", "short", "event"] = "post"
    tabs: list[str] = []
    context: list["WContext"] = Field(default=[], max_length=3)


class Ingest(BaseModel):
    source: Literal["x", "instagram", "linkedin", "reddit", "bluesky", "tiktok", "youtube", "strava"]
    items: list[WItem] = Field(max_length=1000)


@app.post("/api/worker/ingest", dependencies=[Depends(worker_auth)])
def ingest(body: Ingest):
    items = [{
        "source": body.source,
        "external_id": it.external_id,
        "kind": it.kind,
        "tabs": [t for t in it.tabs if t in TABS] + ["mixed"] + (["personal"] if it.found_via == "self" else []),
        "title": it.title,
        "body": it.text,
        "url": it.url,
        "author_name": it.author.name,
        "author_handle": it.author.handle,
        "posted_at": it.posted_at,
        "media": [m for m in it.media if str(m.get("url", "")).startswith("/media/")],
        "metrics": it.metrics,
        "discovery": it.found_via == "feed",
        "own": it.found_via == "self",
        "context": [{
            "kind": c.kind, "external_id": c.external_id, "url": c.url,
            "author": c.author.model_dump(), "text": c.text,
            "posted_at": c.posted_at.isoformat() if c.posted_at else None,
            "media": [m for m in c.media if str(m.get("url", "")).startswith("/media/")],
        } for c in it.context],
    } for it in body.items]
    with db.pool.connection() as conn:
        new = db.upsert_items(conn, f"win-{body.source}", items, update=True)
    return {"accepted": new, "duplicates": len(items) - new}


class WComment(BaseModel):
    id: str = Field(max_length=40)
    author: str | None = Field(default=None, max_length=200)
    text: str = Field(max_length=10000)
    score: int | None = None
    posted_at: datetime | None = None
    depth: int = Field(default=0, ge=0, le=20)


class WThread(BaseModel):
    external_id: str = Field(max_length=500)
    total: int = Field(default=0, ge=0)
    comments: list[WComment] = Field(max_length=300)


class Threads(BaseModel):
    source: Literal["reddit"]
    threads: list[WThread] = Field(max_length=50)


@app.post("/api/worker/comments", dependencies=[Depends(worker_auth)])
def worker_comments(body: Threads):
    """Comment threads for posts already ingested; a newer copy replaces the old one. Unknown posts are skipped."""
    stored = 0
    with db.pool.connection() as conn:
        for t in body.threads:
            stored += conn.execute(
                """INSERT INTO comments (item_id, total, thread)
                   SELECT id, %s, %s FROM items WHERE source = %s AND external_id = %s
                   ON CONFLICT (item_id) DO UPDATE SET total = EXCLUDED.total, thread = EXCLUDED.thread, fetched_at = now()""",
                (t.total, Jsonb([c.model_dump(mode="json") for c in t.comments]), body.source, t.external_id)).rowcount
    return {"stored": stored}


class WFollowed(BaseModel):
    handle: str = Field(min_length=1, max_length=200)
    name: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=2000)
    kind: Literal["person", "page"] = "person"


class Following(BaseModel):
    source: Literal["x", "instagram", "linkedin", "strava"]
    accounts: list[WFollowed] = Field(max_length=1000)


@app.post("/api/worker/following", dependencies=[Depends(worker_auth)])
def following(body: Following):
    """Accounts the owner follows. Safe to resend: known ones are refreshed, and nothing is ever removed here."""
    rows = {}
    for a in body.accounts:
        h = relay_settings.clean_handle(a.handle)
        if h:
            old = rows.get(h)  # a repeat without a name or link doesn't wipe the one that had it
            rows[h] = (body.source, h, a.name or (old and old[2]), a.url or (old and old[3]), a.kind)
    with db.pool.connection() as conn:
        for row in rows.values():
            conn.execute(
                """INSERT INTO following (source, handle, name, url, kind) VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (source, handle) DO UPDATE SET name = COALESCE(EXCLUDED.name, following.name),
                     url = COALESCE(EXCLUDED.url, following.url), kind = EXCLUDED.kind, last_seen = now()""", row)
        total = conn.execute("SELECT count(*) AS n FROM following WHERE source = %s", (body.source,)).fetchone()["n"]
    return {"received": len(rows), "total": total}


@app.get("/api/worker/config", dependencies=[Depends(worker_auth)])
def worker_config():
    """What the Windows collectors should follow, from the settings page."""
    with db.pool.connection() as conn:
        prefs = relay_settings.load(conn)
        follow = conn.execute("SELECT label FROM topics WHERE state = 'follow' ORDER BY label").fetchall()
        avoid = conn.execute("SELECT label FROM topics WHERE state = 'avoid' ORDER BY label").fetchall()
    return {"subreddits": prefs.get("subreddits") or [], "people": prefs.get("people") or {},
            "topics_follow": [r["label"] for r in follow], "topics_avoid": [r["label"] for r in avoid]}


@app.get("/api/worker/batch", dependencies=[Depends(worker_auth)])
def batch(limit: int = Query(64, ge=1, le=256)):
    with db.pool.connection() as conn:
        rows = conn.execute(
            """UPDATE items SET lease_until = now() + interval '10 minutes'
               WHERE id IN (SELECT id FROM items
                            WHERE llm IS NULL AND kind <> 'short'
                              AND (lease_until IS NULL OR lease_until < now())
                            ORDER BY fetched_at DESC LIMIT %s FOR UPDATE SKIP LOCKED)
               RETURNING id, source, title, body, author_name, author_handle, url, left(article, 8000) AS article""",
            (limit,),
        ).fetchall()
    profile = PROFILE.read_text() if PROFILE.exists() else ""
    return {
        "batch_id": str(uuid.uuid4()),
        "profile": profile,
        "items": [{"id": r["id"], "source": r["source"], "title": r["title"], "text": r["body"],
                   "author": {"name": r["author_name"], "handle": r["author_handle"]}, "url": r["url"],
                   "article": r["article"]}
                  for r in rows],
    }


class WResult(BaseModel):
    id: str = Field(max_length=200)
    embedding: list[float] | None = Field(default=None, max_length=4096)
    quality: int | None = Field(default=None, ge=1, le=5)
    slop: bool = False
    tags: list[str] = Field(default=[], max_length=20)
    tabs: list[str] = []
    why: str | None = Field(default=None, max_length=200)
    summary: str | None = Field(default=None, max_length=2000)
    life_event: str | None = Field(default=None, max_length=40)


class Results(BaseModel):
    batch_id: str
    model: dict = {}
    results: list[WResult] = Field(max_length=256)


@app.post("/api/worker/results", dependencies=[Depends(worker_auth)])
def results(body: Results):
    n = 0
    with db.pool.connection() as conn:
        for r in body.results:
            llm = {"quality": r.quality, "slop": r.slop, "tags": r.tags, "why": r.why,
                   "summary": r.summary, "life_event": r.life_event, "model": body.model}
            emb = "[" + ",".join(f"{x:.6g}" for x in r.embedding) + "]" if r.embedding else None
            tabs = [t for t in r.tabs if t in TABS] or None
            cur = conn.execute(
                """UPDATE items SET llm = %(llm)s, embedding = %(emb)s::vector, lease_until = NULL,
                     kind = CASE WHEN %(event)s THEN 'event' ELSE kind END,
                     tabs = CASE WHEN %(tabs)s::text[] IS NULL THEN tabs
                                 ELSE ARRAY(SELECT DISTINCT unnest(tabs || %(tabs)s::text[])) END
                   WHERE id = %(id)s""",
                {"llm": Jsonb(llm), "emb": emb, "event": bool(r.life_event), "tabs": tabs, "id": r.id},
            )
            n += cur.rowcount
    return {"ok": True, "updated": n}
