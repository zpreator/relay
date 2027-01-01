"""Instagram home feed (friends + discovery), read from the JSON the web app loads for its timeline."""

from __future__ import annotations

from typing import Any

from .base import Collector, Post, fit, iso_from_unix, walk

AD_KEYS = {"ad": "promoted", "is_ad": "promoted", "ad_id": "promoted", "ad_metadata": "promoted", "injected": "promoted", "is_paid_partnership_ad": "promoted"}


def _best(candidates: list[dict] | None) -> dict | None:
    if not candidates:
        return None
    return max(candidates, key=lambda c: (c.get("width") or 0) * (c.get("height") or 0))


def _media_of(m: dict) -> list[dict[str, Any]]:
    items = m.get("carousel_media") or [m]
    out = []
    for it in items:
        video = _best(it.get("video_versions"))
        image = fit((it.get("image_versions2") or {}).get("candidates"))
        if video:
            out.append({"type": "video", "url": video.get("url"), "poster": image.get("url") if image else None,
                        "w": video.get("width"), "h": video.get("height")})
        elif image:
            out.append({"type": "image", "url": image.get("url"), "w": image.get("width"), "h": image.get("height")})
    return [o for o in out if o.get("url")]


class InstagramFeed(Collector):
    name = "instagram"
    source = "instagram"
    feed_url = "https://www.instagram.com/"
    max_posts = 60

    def wants(self, url: str) -> bool:
        return "instagram.com" in url and ("/graphql" in url or "/api/v1/feed/" in url)

    def from_page(self, page) -> list[Post]:
        # The first screen of the feed ships inside the page's <script type="application/json"> tags;
        # later pages arrive as /graphql responses. Read the embedded part once per page load.
        if getattr(page, "_relay_embedded_done", False):
            return []
        page._relay_embedded_done = True
        posts = []
        for blob in self.embedded_json(page):
            posts.extend(self.parse(blob))
        return posts

    def parse(self, data: Any) -> list[Post]:
        posts = []
        for node, flags in walk(data, flag_keys=AD_KEYS):
            # A media item: has a shortcode, a timestamp and an owner.
            if not (isinstance(node.get("code"), str) and node.get("taken_at") and isinstance(node.get("user"), dict)):
                continue
            if "promoted" in flags or node.get("ad_id") or node.get("is_paid_partnership_ad"):
                continue
            user = node["user"]
            following = (user.get("friendship_status") or {}).get("following")
            caption = node.get("caption") or {}
            posts.append(Post(
                source="instagram",
                external_id=str(node.get("pk") or node.get("id") or node["code"]).split("_")[0],
                url=f"https://www.instagram.com/p/{node['code']}/",
                author={"name": user.get("full_name") or None, "handle": user.get("username")},
                text=caption.get("text") if isinstance(caption, dict) else None,
                posted_at=iso_from_unix(node.get("taken_at")),
                media=_media_of(node),
                metrics={k: v for k, v in (("likes", node.get("like_count")), ("comments", node.get("comment_count"))) if isinstance(v, int)},
                found_via="follow" if following is True else "discovery" if following is False else "unknown",
            ))
        return posts
