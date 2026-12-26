"""Tag the language of posts collected before tagging existed (new posts are tagged on insert)."""
from ..lang import detect_for


def run(conn, cfg: dict) -> int:
    rows = conn.execute("SELECT id, source, title, body FROM items WHERE lang IS NULL LIMIT 4000").fetchall()
    for r in rows:
        conn.execute("UPDATE items SET lang = %s WHERE id = %s", (detect_for(r["source"], r["title"], r["body"]), r["id"]))
    return len(rows)
