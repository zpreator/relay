"""Heuristic ranking until the GPU worker supplies quality scores.

score = source weight x freshness x engagement x quality, then a diversity pass so one
author or source can't flood a page. Freshness fades to a floor instead of zero, so posts stay
in the feed, below newer ones, until they leave the one-month window.
"""
import math
from datetime import datetime, timedelta

TABS = ("mixed", "shorts", "personal", "news", "sports", "tech")
HALF_LIFE_H = {"mixed": 18, "shorts": 96, "personal": 72, "news": 10, "sports": 12, "tech": 36}
WINDOW = {
    "mixed": timedelta(days=30),
    "shorts": timedelta(days=30),
    "personal": timedelta(days=30),
    "news": timedelta(days=30),
    "sports": timedelta(days=30),
    "tech": timedelta(days=30),
}
MIN_FRESH = 0.05  # an old post keeps this share of its score
DIVERSIFY_TOP = 400  # the diversity pass is quadratic; posts below this rank follow by plain score
MIXED_SHORTS_CAP = 8
# Platforms where "discovery" means strangers' posts; HN/RSS discovery flags are sources you picked.
SOCIAL = {"x", "instagram", "linkedin", "reddit", "bluesky", "strava"}


def game_factor(board: dict, as_of: datetime) -> float:
    """Live games first, today's upcoming games next, finals fade over a day."""
    try:
        start = datetime.fromisoformat(board["start"])
    except (KeyError, TypeError, ValueError):
        return 0.0
    hours = (as_of - start).total_seconds() / 3600  # negative = still to come
    st = board.get("status")
    if st == "live":
        return 3.0
    if st == "scheduled":
        return 1.6 if -18 <= hours <= 3 else 0.0
    if st == "final":
        return 1.4 * 0.5 ** (max(0.0, hours - 3) / 16) if hours < 48 else 0.0
    return 0.0


def person_key(source: str, handle: str | None) -> str:
    return f"{source}:{(handle or '').strip().lstrip('@').lower()}"


def pref_factor(row: dict, prefs: dict | None) -> float:
    """The settings page's mix: source weights, discovery tiers, and a lift for your People."""
    if not prefs:
        return 1.0
    f = float((prefs.get("mix") or {}).get(row["source"], 1.0))
    if prefs.get("people_keys") and (person_key(row["source"], row.get("author_handle")) in prefs["people_keys"]
                                     or person_key(row["source"], row.get("author_name")) in prefs["people_keys"]):
        return f * 1.5
    if row.get("discovery") and row["source"] in SOCIAL:
        tier = "topic" if "follow" in (row.get("tstates") or []) else "other"
        f *= float((prefs.get("discovery") or {}).get(tier, 1.0))
    elif "follow" in (row.get("tstates") or []):
        f *= 1.15  # a followed account posting about a topic you look for
    return f


def base_score(row: dict, tab: str, as_of: datetime, prefs: dict | None = None) -> float:
    if row["kind"] == "goal":
        return 3.0  # behind on a goal: top of the feed until you're back on pace
    if row["kind"] == "score":
        return float(row["weight"] or 1) * game_factor((row["metrics"] or {}).get("board") or {}, as_of)
    age_h = max(0.0, (as_of - row["posted_at"]).total_seconds() / 3600)
    fresh = MIN_FRESH + (1 - MIN_FRESH) * 0.5 ** (age_h / HALF_LIFE_H[tab])
    m = row["metrics"] or {}
    eng = 1 + math.log10(1 + (m.get("score") or m.get("likes") or 0)) / 3
    q = (row["llm"] or {}).get("quality")
    qf = 0.4 + 0.2 * float(q) if q else 1.0  # 1..5 -> 0.6..1.4
    ev = 1.5 if row["kind"] == "event" else 1.0
    return float(row["weight"] or 1) * fresh * eng * qf * ev * pref_factor(row, prefs)


def diversify(scored: list[tuple[float, dict]]) -> list[dict]:
    """Greedy re-rank: each repeat of an author costs 25%, of a source 10%."""
    ordered = sorted(scored, key=lambda x: x[0], reverse=True)
    pool, rest = ordered[:DIVERSIFY_TOP], ordered[DIVERSIFY_TOP:]
    by_author: dict[str, int] = {}
    by_source: dict[str, int] = {}
    out: list[dict] = []
    while pool:
        best_i, best_v = 0, -1.0
        for i, (s, r) in enumerate(pool):
            a = r["author_handle"] or r["author_name"] or ""
            v = s * 0.75 ** by_author.get(a, 0) * 0.9 ** by_source.get(r["source"], 0)
            if v > best_v:
                best_i, best_v = i, v
        _, r = pool.pop(best_i)
        a = r["author_handle"] or r["author_name"] or ""
        by_author[a] = by_author.get(a, 0) + 1
        by_source[r["source"]] = by_source.get(r["source"], 0) + 1
        out.append(r)
    return out + [r for _, r in rest]


def rank(rows: list[dict], tab: str, as_of: datetime, prefs: dict | None = None) -> list[str]:
    scored = [(base_score(r, tab, as_of, prefs), r) for r in rows]
    scored = [x for x in scored if x[0] > 0]  # e.g. games far in the future or long over
    if tab == "mixed":
        shorts = sorted((x for x in scored if x[1]["kind"] == "short"), key=lambda x: x[0], reverse=True)
        keep = {id(x[1]) for x in shorts[:MIXED_SHORTS_CAP]}
        scored = [x for x in scored if x[1]["kind"] != "short" or id(x[1]) in keep]
    return [r["id"] for r in diversify(scored)]
