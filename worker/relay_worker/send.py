"""`once <collector>`: collect, upload media, ingest into the server, report in the heartbeat.

Per-collector run history lives in <root>\\state\\collectors.json; the heartbeat reports from it,
so the app's UPLINK panel shows each Windows collector with its last run, 24 h count and state.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .browser import ProfileBusy, WrongUser
from .collectors.base import Collector, LoginNeeded, PopupBlocking, Post, RateLimited
from .config import Config
from .server import ServerError, TokenUnavailable, WorkerAPI

IMAGE_MAX = 15 * 1024 * 1024
VIDEO_MAX = 60 * 1024 * 1024
_EXT = {"image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
        "video/mp4": "mp4", "video/webm": "webm"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ local run history

def _state_file(cfg: Config) -> Path:
    return cfg.state_dir / "collectors.json"


def load_state(cfg: Config) -> dict[str, Any]:
    try:
        return json.loads(_state_file(cfg).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_run(cfg: Config, name: str, state: str, note: str | None, accepted: int) -> None:
    data = load_state(cfg)
    entry = data.setdefault(name, {"runs": []})
    now = _now()
    cutoff = now - timedelta(hours=24)
    entry["runs"] = [r for r in entry["runs"] if datetime.fromisoformat(r["at"]) > cutoff]
    entry["runs"].append({"at": now.isoformat(), "accepted": accepted})
    entry.update(last_run=now.isoformat(), state=state, note=note)
    _write_state(cfg, data)


def set_next_due(cfg: Config, name: str, when: datetime | None) -> None:
    data = load_state(cfg)
    data.setdefault(name, {"runs": []})["next_due"] = when.isoformat() if when else None
    _write_state(cfg, data)


def _write_state(cfg: Config, data: dict) -> None:
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    tmp = _state_file(cfg).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(_state_file(cfg))


def heartbeat_collectors(cfg: Config) -> list[dict]:
    cutoff = _now() - timedelta(hours=24)
    out = []
    for name, e in sorted(load_state(cfg).items()):
        if cfg.runs_per_day.get(name) == 0:  # turned off on purpose: not stale
            e = {**e, "state": "ok", "note": "TURNED OFF"}
        out.append({
            "id": f"win-{name}"[:40],
            "name": name.upper()[:40],
            "last_run": e.get("last_run"),
            "items_24h": sum(r["accepted"] for r in e.get("runs", []) if datetime.fromisoformat(r["at"]) > cutoff),
            "state": e.get("state", "ok"),
            "note": ((e.get("note") or None) and e["note"][:80]) if e.get("last_run") else "NOT RUN YET",
        })
    return out


def gpu_info() -> dict | None:
    if shutil.which("nvidia-smi") is None:
        return None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15, check=True,
        ).stdout.strip().splitlines()[0]
        name, used, total = [s.strip() for s in out.split(",")]
        return {"name": name, "memory_used_mb": int(used), "memory_total_mb": int(total)}
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return None


# ------------------------------------------------------------------ media

class MediaUploader:
    """Downloads media through the signed-in browser session and uploads it to the server."""

    def __init__(self, api: WorkerAPI):
        self.api = api
        self.cache: dict[str, str | None] = {}  # source URL -> server URL (None = failed)
        self.uploaded = 0
        self.failed = 0

    def _one(self, context, url: str | None, kind: str) -> str | None:
        if not url or not url.startswith("http"):
            return None
        if url in self.cache:
            return self.cache[url]
        server_url = None
        try:
            r = context.request.get(url, timeout=60_000, fail_on_status_code=False)
            ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
            ext = _EXT.get(ctype)
            if r.ok and ext:
                body = r.body()
                limit = VIDEO_MAX if ext in ("mp4", "webm") else IMAGE_MAX
                if len(body) <= limit:
                    server_url = self.api.upload_media(body, ext)
        except ServerError:
            raise  # auth or server trouble: stop the run, don't silently drop everything
        except Exception:
            server_url = None
        self.cache[url] = server_url
        if server_url:
            self.uploaded += 1
        else:
            self.failed += 1
        return server_url

    def post_media(self, context, post: Post) -> list[dict]:
        return self.media_list(context, post.media)

    def context_entries(self, context, post: Post) -> list[dict]:
        """Reply/quote/repost context with its media uploaded the same way as the post's own."""
        out = []
        for c in post.context[:3]:
            author = c.get("author") or {}
            out.append({
                "kind": c["kind"], "external_id": c.get("external_id"), "url": c.get("url"),
                "author": {"name": author.get("name"), "handle": author.get("handle")},
                "text": (c.get("text") or None) and c["text"][:5000],
                "posted_at": c.get("posted_at"),
                "media": self.media_list(context, c.get("media") or [])[:4],
            })
        return out

    def media_list(self, context, media: list[dict]) -> list[dict]:
        out = []
        for m in media:
            poster = self._one(context, m.get("poster"), "image") if m.get("poster") else None
            if m.get("type") == "video":
                video = self._one(context, m.get("url"), "video")
                if video:
                    out.append({"type": "video", "url": video, "poster": poster, "w": m.get("w"), "h": m.get("h")})
                elif poster:  # e.g. LinkedIn's streamed video, or a video over the size cap
                    out.append({"type": "image", "url": poster, "w": m.get("w"), "h": m.get("h")})
            else:
                image = self._one(context, m.get("url"), "image")
                if image:
                    out.append({"type": "image", "url": image, "w": m.get("w"), "h": m.get("h"),
                                **({"role": m["role"]} if m.get("role") else {})})
        return out[:20]


def to_ingest(post: Post, media: list[dict], context: list[dict] | None = None) -> dict:
    return {
        "external_id": post.external_id,
        "url": post.url,
        "author": {"name": post.author.get("name"), "handle": post.author.get("handle")},
        "title": post.title,
        "text": (post.text or None) and post.text[:20000],
        "posted_at": post.posted_at,
        "media": media,
        "metrics": post.metrics,
        "found_via": {"discovery": "feed", "self": "self"}.get(post.found_via, "follow"),
        "kind": "post",
        "tabs": [],  # tabs are assigned by ranking; until the LLM layer exists, posts land in MIX
        "context": context or [],
    }


# ------------------------------------------------------------------ the run

# States the loop must not retry on its own: the owner has to run `login` again first.
NEEDS_OWNER = ("LOGIN NEEDED", "POP-UP: RUN LOGIN")


@dataclass
class RunResult:
    code: int  # 0 ok, 3 login, 4 rate limited, 5 no posts, 6 pop-up, 7 server, 8 profile busy
    summary: str
    state: str | None = None  # None when nothing was recorded (e.g. profile busy)
    note: str | None = None


def run_collector(cfg: Config, collector: Collector, api: WorkerAPI) -> RunResult:
    """Collect, upload media, ingest, record the run. No printing and no heartbeat (callers do that).
    Raises WrongUser: running as the wrong Windows user is never recoverable inside the run."""
    name = collector.name
    uploader = MediaUploader(api)
    items: list[dict] = []

    def on_done(context, posts: list[Post]) -> None:
        for p in posts:
            items.append(to_ingest(p, uploader.post_media(context, p), uploader.context_entries(context, p)))

    started = time.monotonic()
    state, note, code, detail = "ok", None, 0, ""
    failure_dir = cfg.logs_dir / "failures" / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    _prune_failures(cfg)
    try:
        collector.collect(cfg, on_done=on_done, failure_dir=failure_dir)
    except ProfileBusy:
        return RunResult(8, f"{name}: the browser profile is open elsewhere (login running?); will retry")
    except LoginNeeded as e:
        state, note, code, detail = "down", "LOGIN NEEDED", 3, f"landed on {e}"
    except RateLimited:
        state, note, code = "down", "RATE LIMITED", 4
    except PopupBlocking as e:
        state, note, code, detail = "down", "POP-UP: RUN LOGIN", 6, f'pop-up "{e}"'
    except ServerError as e:
        save_run(cfg, name, "down", "SERVER ERROR", 0)
        return RunResult(7, f"{name}: server error during media upload: {e}", "down", "SERVER ERROR")

    result = {"accepted": 0, "duplicates": 0}
    if items:
        try:
            result = api.ingest(collector.source, items)
        except ServerError as e:
            state, note, code = "down", "INGEST FAILED", 7
            save_run(cfg, name, state, note, 0)
            return RunResult(code, f"{name}: ingest failed: {e}", state, note)
    elif code == 0 and "discovery" in (getattr(collector, "dropped", None) or {}).values():
        pass  # the feed loaded and was all suggestions: nothing from people you follow, not a failure
    elif code == 0:
        state, note, code = "stale", "NO POSTS", 5

    comments = ""
    if getattr(collector, "threads", None):
        try:
            stored = api.send_comments(collector.source, collector.threads)
            collector.threads_sent(cfg)
            comments = f"; comments for {stored} posts"
        except ServerError as e:  # the posts are in; the next run reads these threads again
            comments = f"; comments not sent ({e})"

    save_run(cfg, name, state, note, result["accepted"])
    took = time.monotonic() - started
    summary = (f"{name}: {len(items)} posts in {took:.0f} s; server accepted {result['accepted']} new, "
               f"{result['duplicates']} already known; media uploaded {uploader.uploaded}, failed {uploader.failed}"
               + comments
               + (f"; left out {collector.ordinary} ordinary activities" if getattr(collector, "ordinary", 0) else "")
               + (f"; left out {len(collector.dropped)} suggested" if getattr(collector, "dropped", None) else "")
               + (f"; state {state.upper()} ({note})" if note else "")
               + (f"; {detail}" if detail else "")
               + (f"; screenshot in {failure_dir}" if failure_dir.exists() else ""))
    return RunResult(code, summary, state, note)


def _prune_failures(cfg: Config, keep_days: int = 14) -> None:
    """Failure screenshots older than two weeks go: they hold page content and add up."""
    root = cfg.logs_dir / "failures"
    if not root.is_dir():
        return
    cutoff = time.time() - keep_days * 86400
    for d in root.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d)
        except OSError:
            pass


def run_send(cfg: Config, collector: Collector) -> int:
    """`once <collector>`: one run, then a heartbeat so the UPLINK panel shows it straight away."""
    try:
        api = WorkerAPI(cfg)  # fails fast on a missing token or server before touching any site
    except (TokenUnavailable, ServerError) as e:
        print(f"{collector.name}: can't reach the server: {e}")
        return 7
    with api:
        try:
            r = run_collector(cfg, collector, api)
        except WrongUser as e:
            print(f"Can't open the profile: {e}")
            return 1
        print(r.summary)
        try:
            api.heartbeat("running", None, heartbeat_collectors(cfg), gpu_info())
        except ServerError as e:
            print(f"{collector.name}: heartbeat failed: {e}")
    return r.code


def clear_owner_blocks(cfg: Config) -> list[str]:
    """After `login`: collectors stopped for LOGIN NEEDED or a pop-up may run again on the next loop pass."""
    data = load_state(cfg)
    cleared = []
    for name, e in data.items():
        if e.get("note") in NEEDS_OWNER:
            e.update(state="stale", note="SIGNED IN AGAIN; NEXT RUN SOON", next_due=_now().isoformat())
            cleared.append(name)
    if cleared:
        _write_state(cfg, data)
    return cleared
