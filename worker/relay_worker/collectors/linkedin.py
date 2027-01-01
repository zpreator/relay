"""LinkedIn home feed.

LinkedIn's web app renders the feed into the page with no feed JSON, so
posts are read from the page markup (from_page). The Voyager JSON parser stays for any feed JSON
that does arrive: posts there sit in an `included` list as entities with a `commentary`.
Time comes from the activity id when one is present (its top 41 bits are ms since the Unix epoch),
otherwise from the "8h •" label, which makes it approximate.
"""

from __future__ import annotations

import base64
import hashlib
import re
import time
from typing import Any

from .base import Collector, Post, iso_from_unix, walk

ACTIVITY = re.compile(r"urn:li:(?:activity|share|ugcPost):(\d+)")


def _text(v: Any) -> str | None:
    if isinstance(v, dict):
        t = v.get("text")
        if isinstance(t, dict):
            return _text(t)
        return t if isinstance(t, str) else None
    return v if isinstance(v, str) else None


def _images(update: dict) -> list[dict[str, Any]]:
    out = []
    for node, _ in walk(update.get("content") or {}):
        vec = node.get("vectorImage") if isinstance(node.get("vectorImage"), dict) else None
        if not vec or not vec.get("rootUrl") or not vec.get("artifacts"):
            continue
        best = max(vec["artifacts"], key=lambda a: a.get("width") or 0)
        out.append({"type": "image", "url": vec["rootUrl"] + best.get("fileIdentifyingUrlPathSegment", ""),
                    "w": best.get("width"), "h": best.get("height")})
    return out


# LinkedIn renders the feed into the page (no feed JSON). Since early December 2026 the data-view-name markers
# are gone; posts are list items named "update-card-focus...", and labels written for screen readers carry
# the rest. This runs in the page and returns plain fields; nothing is clicked.
_DOM_JS = r"""
() => Array.from(document.querySelectorAll('[role="listitem"][componentkey^="update-card-focus"]'), u => {
  const comments = '[data-testid*="commentList"], [componentkey*="commentList"]';
  const own = (sel) => Array.from(u.querySelectorAll(sel)).filter(e => !e.closest(comments));
  const labels = own('[aria-label]').map(e => e.getAttribute('aria-label'));
  const by = labels.map(l => l.match(/post by (.+)$/)).find(Boolean);
  if (!by) return null;  // job suggestions, "recommended for you", ads without an author
  const name = by[1].trim();
  const plain = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const actor = own('a[href*="/in/"], a[href*="/company/"], a[href*="/school/"], a[href*="/showcase/"]')
    .find(a => plain(a).startsWith(name) || (a.getAttribute('aria-label') || '').startsWith(name));
  const texts = own('[data-testid="expandable-text-box"]').map(b => {
    const c = b.cloneNode(true);
    c.querySelectorAll('button').forEach(x => x.remove());  // drop the "…more" toggle
    c.querySelectorAll('br').forEach(x => x.replaceWith('\n'));
    return c.textContent.replace(/[ \t]+\n/g, '\n').trim();
  }).filter(Boolean);
  const lines = own('p').map(plain);
  const age = lines.map(l => l.match(/^(\d+)\s*(s|m|h|d|w|mo|yr|y)\s*•/)).find(Boolean);
  const pic = (src) => /\/image\/(?:sync\/)?v2\//.test(src) && !/profile-|company-logo|videocover|InFeedBackground/.test(src);
  const images = own('img').filter(i => pic(i.src)).map(i => ({
      type: 'image', url: i.currentSrc || i.src, w: i.naturalWidth || null, h: i.naturalHeight || null }));
  const videos = own('video').map(v => {
      const cover = own('img').find(i => /videocover|\/playlist\/vid\//.test(i.src));
      return { type: 'video', url: null, poster: v.getAttribute('poster') || (cover ? cover.src : null) };
  });
  const tool = Array.from(u.querySelectorAll('[id*="-replaceableCommentTools"]'), e => e.id.split('-replaceableCommentTools')[0])[0];
  const actorAt = lines.findIndex(l => l.startsWith(name));
  return {
    actor_href: actor ? actor.getAttribute('href') : null,
    actor_name: name,
    text: texts.join('\n\n') || null,
    age: age ? [parseInt(age[1]), age[2]] : null,
    images, videos,
    header: actorAt > 0 ? lines.slice(0, actorAt).join(' ') : '',  // "Jane Doe likes this"
    can_follow: labels.includes('Follow ' + name),
    promoted: lines.some(l => /^Promoted( by |$)/.test(l)),
    key: tool || null,
  };
}).filter(Boolean)
"""


def post_urn(key: str | None) -> tuple[str, int] | None:
    """LinkedIn names a post's comment box after its id: base64 of a small protobuf message whose field is
    1 for an activity or 2 for a ugcPost, holding the id as a zigzag varint. Returns (kind, id)."""
    try:
        raw = base64.b64decode((key or "") + "=" * (-len(key or "") % 4))
        kind = {0x0A: "activity", 0x12: "ugcPost"}[raw[0]]
        if raw[2] != 0x08:
            return None
        value = shift = 0
        for c in raw[3:]:
            value |= (c & 0x7F) << shift
            shift += 7
            if c < 0x80:
                break
    except (ValueError, KeyError, IndexError):
        return None
    number = value >> 1
    return (kind, number) if value % 2 == 0 and len(str(number)) == 19 else None


_AGE_S = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 7 * 86400, "mo": 30 * 86400, "yr": 365 * 86400, "y": 365 * 86400}


class LinkedInFeed(Collector):
    name = "linkedin"
    source = "linkedin"
    feed_url = "https://www.linkedin.com/feed/"
    max_posts = 80
    scroll_delay_s = (4.0, 8.0)  # slower than the others, per the handoff doc

    def wants(self, url: str) -> bool:
        if "messaging" in url.lower():
            return False
        return "linkedin.com/voyager/api/" in url and ("feed" in url.lower() or "graphql" in url)

    def from_page(self, page) -> list[Post]:
        now = time.time()
        posts = []
        for u in page.evaluate(_DOM_JS):
            if u["promoted"] or not (u["text"] or u["images"] or u["videos"]):
                continue
            handle = re.search(r"/(?:in|company|school|showcase)/([^/?]+)", u["actor_href"] or "")
            name = (u["actor_name"] or "").split("•")[0].strip() or None
            urn = post_urn(u["key"])
            if urn:
                ext = str(urn[1])
                posted = iso_from_unix((urn[1] >> 22) / 1000)
            else:
                # No id in the page: key on author + text, and date it from "8h •" (approximate).
                key = f"{handle.group(1) if handle else name}|{(u['text'] or '')[:300]}"
                ext = "h" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
                posted = iso_from_unix(now - u["age"][0] * _AGE_S.get(u["age"][1], 0)) if u["age"] else None
            posts.append(Post(
                source="linkedin",
                external_id=ext,
                url=f"https://www.linkedin.com/feed/update/urn:li:{urn[0]}:{urn[1]}/" if urn else None,
                author={"name": name, "handle": handle.group(1) if handle else None},
                text=u["text"],
                posted_at=posted,
                media=[m for m in u["images"] + u["videos"] if m.get("url") or m.get("poster")],
                found_via="discovery" if (u["can_follow"] or re.search(r"suggested|recommended", u["header"], re.I)) else "follow",
            ))
        return posts

    def parse(self, data: Any) -> list[Post]:
        posts = []
        for node, _ in walk(data):
            if not isinstance(node.get("commentary"), dict) or not isinstance(node.get("actor"), dict):
                continue
            actor = node["actor"]
            sub = (_text(actor.get("subDescription")) or "") + " " + (_text(actor.get("description")) or "")
            if "Promoted" in sub:
                continue
            urn = ((node.get("metadata") or {}).get("backendUrn")) or node.get("entityUrn") or ""
            m = ACTIVITY.search(urn) or ACTIVITY.search(str(node.get("updateMetadata") or ""))
            if not m:
                continue
            activity_id = int(m.group(1))
            target = ((actor.get("navigationContext") or {}).get("actionTarget")) or ""
            handle = re.search(r"/(?:in|company)/([^/?]+)", target)
            header = _text((node.get("header") or {}).get("text")) or ""
            posts.append(Post(
                source="linkedin",
                external_id=str(activity_id),
                url=f"https://www.linkedin.com/feed/update/urn:li:activity:{activity_id}/",
                author={"name": _text(actor.get("name")), "handle": handle.group(1) if handle else None},
                text=_text(node["commentary"]),
                posted_at=iso_from_unix((activity_id >> 22) / 1000),
                media=_images(node),
                found_via="discovery" if re.search(r"suggested|recommended", header, re.I) else "follow",
            ))
        return posts
