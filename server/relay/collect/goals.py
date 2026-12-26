"""Activity goals from the settings page, checked against your own Strava activities.

When you're behind the pace a goal needs, a card goes to the top of People and Mix with what's left
and a suggested session; it disappears once you're back on track.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from .. import settings as relay_settings

SPORT_WORD = {"run": "run", "ride": "ride", "swim": "swim", "walk": "walk", "hike": "hike"}


def period_bounds(period: str, now: datetime) -> tuple[datetime, datetime]:
    if period == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = (start + timedelta(days=32)).replace(day=1)
    else:  # week, Monday to Monday
        start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=7)
    return start, end


def check(goal: dict, done_km: float, now: datetime) -> dict:
    start, end = period_bounds(goal.get("period", "week"), now)
    total = (end - start).total_seconds()
    elapsed = max(0.0, min(1.0, (now - start).total_seconds() / total))
    target = float(goal["km"])
    expected = target * elapsed
    days_left = max(1, round((end - now).total_seconds() / 86400))
    remaining = max(0.0, target - done_km)
    return {
        "sport": goal.get("sport", "run"), "period": goal.get("period", "week"), "target_km": target,
        "done_km": round(done_km, 1), "expected_km": round(expected, 1), "remaining_km": round(remaining, 1),
        "days_left": days_left, "behind": done_km + 0.05 < expected and remaining > 0,
        # spread what's left over the days left, but never suggest less than a short session
        "suggest_km": round(max(3.0, remaining / days_left), 1) if remaining > 0 else 0,
        "period_start": start.isoformat(),
    }


def run(conn, cfg: dict) -> int:
    prefs = relay_settings.load(conn)
    tz = ZoneInfo((cfg.get("sports") or {}).get("timezone", "America/Denver"))
    now = datetime.now(tz)
    keep, shown = [], 0
    for g in prefs.get("goals") or []:
        try:
            sport, km = str(g.get("sport", "run")).lower(), float(g["km"])
        except (KeyError, TypeError, ValueError):
            continue
        if km <= 0:
            continue
        start, _ = period_bounds(g.get("period", "week"), now)
        done = conn.execute(
            """SELECT coalesce(sum((metrics->>'distance_m')::float), 0) / 1000 AS km FROM items
               WHERE source = 'strava' AND own AND lower(metrics->>'sport') = %s AND posted_at >= %s""",
            (sport, start),
        ).fetchone()["km"]
        st = check({**g, "sport": sport, "km": km}, done, now)
        if not st["behind"]:
            continue
        ext = f"goal-{sport}-{st['period']}-{start:%Y%m%d}"
        keep.append(ext)
        word = SPORT_WORD.get(sport, sport)
        title = f"Behind on your {st['period']}ly {word} goal: {st['done_km']:g} of {km:g} km"
        body = (f"{st['remaining_km']:g} km to go with {st['days_left']} day{'s' if st['days_left'] != 1 else ''} left. "
                f"A {st['suggest_km']:g} km {word} today gets you back on pace.")
        conn.execute(
            """INSERT INTO items (id, collector, source, external_id, kind, tabs, title, body, posted_at, metrics, weight, lang, topics_at)
               VALUES (%s, 'goals', 'relay', %s, 'goal', '{mixed,personal}', %s, %s, now(), %s, 2.0, 'und', now())
               ON CONFLICT (source, external_id) DO UPDATE SET title = EXCLUDED.title, body = EXCLUDED.body,
                 metrics = EXCLUDED.metrics, posted_at = now()""",
            (f"relay-{ext}", ext, title, body, Jsonb({"goal": st})),
        )
        shown += 1
    # Goals you're back on track for (or deleted) stop showing.
    conn.execute("DELETE FROM items WHERE collector = 'goals' AND NOT (external_id = ANY(%s))", (keep,))
    return shown
