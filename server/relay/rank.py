"""Heuristic ranking until the GPU worker supplies quality scores.

score = source weight x freshness x engagement x quality, then a diversity pass so one
author or source can't flood a page.
"""
import math
from datetime import datetime, timedelta

TABS = ("mixed", "shorts", "personal", "news", "sports", "tech")
HALF_LIFE_H = {"mixed": 18, "shorts": 96, "personal": 72, "news": 10, "sports": 12, "tech": 36}
WINDOW = {
    "mixed": timedelta(days=4),
    "shorts": timedelta(days=30),
    "personal": timedelta(days=14),
    "news": timedelta(days=3),
    "sports": timedelta(days=3),
    "tech": timedelta(days=7),
}
MIXED_SHORTS_CAP = 8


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
        return 1.4 * 0.5 ** (max(0.0, hours - 3) / 10) if hours < 48 else 0.0
    return 0.0


def base_score(row: dict, tab: str, as_of: datetime) -> float:
    if row["kind"] == "score":
        return float(row["weight"] or 1) * game_factor((row["metrics"] or {}).get("board") or {}, as_of)
    age_h = max(0.0, (as_of - row["posted_at"]).total_seconds() / 3600)
    fresh = 0.5 ** (age_h / HALF_LIFE_H[tab])
    m = row["metrics"] or {}
    eng = 1 + math.log10(1 + (m.get("score") or m.get("likes") or 0)) / 3
    q = (row["llm"] or {}).get("quality")
    qf = 0.4 + 0.2 * float(q) if q else 1.0  # 1..5 -> 0.6..1.4
    ev = 1.5 if row["kind"] == "event" else 1.0
    return float(row["weight"] or 1) * fresh * eng * qf * ev


def diversify(scored: list[tuple[float, dict]]) -> list[dict]:
    """Greedy re-rank: each repeat of an author costs 25%, of a source 10%."""
    pool = sorted(scored, key=lambda x: x[0], reverse=True)[:400]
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
    return out


def rank(rows: list[dict], tab: str, as_of: datetime) -> list[str]:
    scored = [(base_score(r, tab, as_of), r) for r in rows]
    scored = [x for x in scored if x[0] > 0]  # e.g. games far in the future or long over
    if tab == "mixed":
        shorts = sorted((x for x in scored if x[1]["kind"] == "short"), key=lambda x: x[0], reverse=True)
        keep = {id(x[1]) for x in shorts[:MIXED_SHORTS_CAP]}
        scored = [x for x in scored if x[1]["kind"] != "short" or id(x[1]) in keep]
    return [r["id"] for r in diversify(scored)]
