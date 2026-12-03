"""Sports from ESPN's public site API: team news, game cards (live/final/upcoming), F1 results.

Config: `sports:` in config/sources.yml. Team weights carry the owner's order of significance.
"""
import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from .. import db

log = logging.getLogger("relay.collect.espn")
API = "https://site.api.espn.com/apis/site/v2/sports"
UA = "relay-feed/0.1 (personal reader)"
EASTERN = ZoneInfo("America/New_York")  # ESPN's scoreboard "day"
F1_SESSIONS = {"Qual": "Qualifying", "Race": "Race"}


def _dt(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _news(client: httpx.Client, league: str, team: dict | None, weight: float, label: str) -> list[dict]:
    q = {"limit": 12}
    if team:
        q["team"] = team["id"]
    arts = client.get(f"{API}/{league}/news", params=q).json().get("articles", [])
    out = []
    for a in arts:
        link = ((a.get("links") or {}).get("web") or {}).get("href")
        if not link or not a.get("headline") or a.get("type") == "Media":
            continue
        img = next((i.get("url") for i in a.get("images") or [] if i.get("url")), None)
        text = f"{a['headline']} {a.get('description') or ''}".lower()
        named = not team or any(k.lower() in text for k in team.get("keywords") or [team["name"]])
        out.append({
            "source": "espn",
            "external_id": f"news-{a.get('id') or link}",
            "kind": "post",
            "tabs": ["sports", "mixed"],
            "title": a["headline"],
            "body": a.get("description"),
            "url": link,
            "author_name": team["name"] if team else label,
            "posted_at": _dt(a.get("published")),
            "media": [{"type": "image", "url": img, "alt": ""}] if img else [],
            "weight": weight if named else weight * 0.4,
        })
    return out


def _side(c: dict, show_score: bool) -> dict:
    rec = next((r.get("summary") for r in c.get("records") or [] if r.get("summary")), None)
    return {
        "name": c["team"].get("displayName", "").upper(),
        "score": int(c["score"]) if show_score and str(c.get("score", "")).isdigit() else None,
        "record": rec,
    }


def _games(client: httpx.Client, league: str, label: str, teams: dict[str, float], tz: ZoneInfo) -> list[dict]:
    today = datetime.now(EASTERN).date()
    out, seen = [], set()
    for day in (today - timedelta(days=1), today):
        events = client.get(f"{API}/{league}/scoreboard", params={"dates": day.strftime("%Y%m%d")}).json().get("events", [])
        for e in events:
            comp = (e.get("competitions") or [{}])[0]
            cs = comp.get("competitors") or []
            ids = {c["team"]["id"] for c in cs if c.get("team")}
            mine = [teams[i] for i in ids if i in teams]
            if not mine or e["id"] in seen or len(cs) != 2:
                continue
            seen.add(e["id"])
            st = e["status"]["type"]
            start = _dt(e.get("date"))
            state = {"pre": "scheduled", "in": "live", "post": "final"}.get(st.get("state"), "scheduled")
            if state == "scheduled" and start:
                loc = start.astimezone(tz)
                period = f"{loc:%a} {loc:%I:%M %p}".replace(" 0", " ").upper() + f" {loc.tzname()}"
            else:
                period = (st.get("shortDetail") or st.get("detail") or "").upper()
            home = next(c for c in cs if c.get("homeAway") == "home")
            away = next(c for c in cs if c.get("homeAway") == "away")
            board = {
                "league": label, "status": state, "period": period,
                "start": start.isoformat() if start else None,
                "away": _side(away, state != "scheduled"), "home": _side(home, state != "scheduled"),
            }
            out.append({
                "source": "espn",
                "external_id": f"game-{league}-{e['id']}",
                "kind": "score",
                "tabs": ["sports", "mixed"],
                "title": e.get("name"),
                "url": next((l.get("href") for l in e.get("links") or [] if "summary" in (l.get("rel") or [])), None),
                "author_name": label,
                "posted_at": start,
                "metrics": {"board": board},
                "weight": max(mine),
            })
    return out


def _f1_results(client: httpx.Client, weight: float) -> list[dict]:
    out = []
    for e in client.get(f"{API}/racing/f1/scoreboard").json().get("events", []):
        name = e.get("name", "").replace("Qatar Airways ", "").strip()
        for c in e.get("competitions") or []:
            abbr = (c.get("type") or {}).get("abbreviation")
            if abbr not in F1_SESSIONS or (c.get("status") or {}).get("type", {}).get("state") != "post":
                continue
            order = sorted(c.get("competitors") or [], key=lambda x: x.get("order", 99))[:10]
            if not order:
                continue
            lines = [f"{x.get('order')}. {x['athlete']['displayName']}" for x in order]
            out.append({
                "source": "espn",
                "external_id": f"f1-{e['id']}-{abbr}",
                "kind": "post",
                "tabs": ["sports", "mixed"],
                "title": f"{F1_SESSIONS[abbr]} result: {name}",
                "body": "\n".join(lines),
                "author_name": "Formula 1",
                "posted_at": _dt(c.get("date")),
                "weight": weight * (1.2 if abbr == "Race" else 0.8),
            })
    return out


def run(conn, cfg: dict) -> int | tuple:
    sp = cfg.get("sports") or {}
    tz = ZoneInfo(sp.get("timezone", "America/Denver"))
    items, failed = [], []
    with httpx.Client(headers={"User-Agent": UA}, timeout=20, follow_redirects=True) as client:
        for lg in sp.get("leagues") or []:
            league, label = lg["league"], lg["label"]
            teams = lg.get("teams") or []
            try:
                if teams:
                    for t in teams:
                        items += _news(client, league, t, float(t.get("weight", 1)), label)
                else:
                    items += _news(client, league, None, float(lg.get("weight", 1)), label)
                if league == "racing/f1":
                    items += _f1_results(client, float(lg.get("weight", 1)))
            except Exception as e:  # noqa: BLE001 - one league failing must not stop the rest
                failed.append(f"{label}: {type(e).__name__}")
    # The same article can be tagged with two of your teams; keep the first (highest-priority) copy.
    uniq = {}
    for it in items:
        uniq.setdefault(it["external_id"], it)
    new = db.upsert_items(conn, "espn", list(uniq.values()), update=True)
    if failed and not items:
        raise RuntimeError("all leagues failed: " + "; ".join(failed))
    if failed:
        log.warning("leagues failing: %s", "; ".join(failed))
        return new, "stale", f"{len(failed)} LEAGUE(S) FAILING"
    return new


# Scoreboards: every minute while one of your games is live or about to start, else every 10 minutes.
_last_quiet_run = 0.0
_HOT = """SELECT 1 FROM items WHERE kind = 'score' AND (
            metrics->'board'->>'status' = 'live'
            OR (metrics->'board'->>'status' = 'scheduled'
                AND (metrics->'board'->>'start')::timestamptz < now() + interval '20 minutes'))
          LIMIT 1"""


def run_scores(conn, cfg: dict, force: bool = False) -> int | tuple:
    global _last_quiet_run
    hot = conn.execute(_HOT).fetchone() is not None
    if not force and not hot and time.time() - _last_quiet_run < 600:
        return 0
    _last_quiet_run = time.time()
    sp = cfg.get("sports") or {}
    tz = ZoneInfo(sp.get("timezone", "America/Denver"))
    items, failed = [], []
    with httpx.Client(headers={"User-Agent": UA}, timeout=20, follow_redirects=True) as client:
        for lg in sp.get("leagues") or []:
            teams = lg.get("teams") or []
            if not teams:
                continue
            try:
                items += _games(client, lg["league"], lg["label"],
                                {str(t["id"]): float(t.get("weight", 1)) for t in teams}, tz)
            except Exception as e:  # noqa: BLE001
                failed.append(f"{lg['label']}: {type(e).__name__}")
    new = db.upsert_items(conn, "scores", items, update=True)
    if failed and not items:
        raise RuntimeError("all scoreboards failed: " + "; ".join(failed))
    if failed:
        log.warning("scoreboards failing: %s", "; ".join(failed))
        return new, "stale", f"{len(failed)} SCOREBOARD(S) FAILING"
    return new
