"""`relay-worker run`: the long-running worker that Task Scheduler starts at boot as the relay user.

Two threads:
- main: the game guard every 30 s and the heartbeat every 60 s;
- collectors: runs one collector at a time when it is due (config.toml [schedule]), with random jitter.

The LLM ranking loop belongs here too; it is on hold, so it isn't started.
The process lowers itself to below-normal priority (Chromium inherits it) and logs to logs\\worker.log.
Nothing secret is logged.
"""

from __future__ import annotations

import logging
import logging.handlers
import random
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

from .browser import WrongUser
from .collectors import COLLECTORS
from .config import Config
from .guard import CHECK_EVERY_S, Guard
from .send import (NEEDS_OWNER, gpu_info, heartbeat_collectors, load_state, run_collector, save_run,
                   set_next_due)
from .server import ServerError, TokenUnavailable, WorkerAPI

HEARTBEAT_EVERY_S = 60
GAP_BETWEEN_RUNS_S = (120, 300)  # breathing room between two collector runs
RATE_LIMIT_BACKOFF = timedelta(hours=6)

log = logging.getLogger("relay_worker")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def setup_logging(cfg: Config) -> None:
    cfg.logs_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    file = logging.handlers.RotatingFileHandler(cfg.logs_dir / "worker.log", maxBytes=1_000_000, backupCount=5,
                                                encoding="utf-8")
    file.setFormatter(fmt)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    log.handlers[:] = [file, console]
    log.setLevel(logging.INFO)
    log.propagate = False


def lower_priority() -> None:
    """Below-normal CPU priority for this process and everything it starts (Chromium inherits it)."""
    try:
        import ctypes

        BELOW_NORMAL_PRIORITY_CLASS = 0x4000
        k32 = ctypes.windll.kernel32
        k32.SetPriorityClass(k32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
    except (AttributeError, OSError):
        pass


class SingleInstance:
    """A lock in state\\ so a manual `run` can't fight the scheduled one over the browser profile."""

    def __init__(self, cfg: Config):
        self.path = cfg.state_dir / "worker.lock"
        self.fh = None

    def acquire(self) -> bool:
        import msvcrt

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+")
        try:
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            self.fh.close()
            return False


# ------------------------------------------------------------------ scheduling

def interval(cfg: Config, name: str) -> timedelta | None:
    n = cfg.runs_per_day.get(name, 0)
    return timedelta(hours=24 / n) if n and n > 0 else None


def due_at(cfg: Config, name: str, entry: dict, now: datetime) -> datetime | None:
    """When this collector should next run; None when it's off or waiting for the owner to run login."""
    every = interval(cfg, name)
    if every is None or entry.get("note") in NEEDS_OWNER:
        return None
    if entry.get("next_due"):
        return datetime.fromisoformat(entry["next_due"])
    if entry.get("last_run"):
        return datetime.fromisoformat(entry["last_run"]) + every
    return now


def next_job(cfg: Config, now: datetime) -> tuple[str | None, datetime | None]:
    """The most overdue collector, or (None, when the next one is due)."""
    state = load_state(cfg)
    dues = {name: due_at(cfg, name, state.get(name, {}), now) for name in COLLECTORS}
    dues = {n: d for n, d in dues.items() if d is not None}
    if not dues:
        return None, None
    name = min(dues, key=dues.get)
    return (name, dues[name]) if dues[name] <= now else (None, dues[name])


def after_run(cfg: Config, name: str, code: int, now: datetime) -> datetime:
    every = interval(cfg, name) or timedelta(hours=24)
    jitter = timedelta(minutes=random.uniform(-cfg.jitter_min, cfg.jitter_min))
    if code == 8:  # profile busy: the owner has login open
        return now + timedelta(minutes=10)
    if code == 7:  # server trouble: try again sooner than a full interval
        return now + timedelta(minutes=30)
    nxt = now + every + jitter
    if code == 4:
        nxt = max(nxt, now + RATE_LIMIT_BACKOFF)
    return nxt


# ------------------------------------------------------------------ the worker

class Worker:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.stop = threading.Event()
        self.guard = Guard(cfg)
        self.current: str | None = None  # collector running now
        self.error: str | None = None  # fatal problem to show in the heartbeat

    # collectors thread
    def collector_loop(self) -> None:
        while not self.stop.is_set():
            now = _now()
            name, when = next_job(self.cfg, now)
            if name is None:
                wait = 300 if when is None else min(300, max(5, (when - now).total_seconds()))
                self.stop.wait(wait)
                continue
            self.current = name
            code = self._run_one(name)
            self.current = None
            if code is None:
                return  # fatal: stop collecting, keep heartbeating the error
            set_next_due(self.cfg, name, after_run(self.cfg, name, code, _now()))
            self.stop.wait(random.uniform(*GAP_BETWEEN_RUNS_S))

    def _run_one(self, name: str) -> int | None:
        log.info("collector %s: starting", name)
        try:
            with WorkerAPI(self.cfg) as api:
                r = run_collector(self.cfg, COLLECTORS[name](), api)
        except WrongUser as e:
            self.error = "WRONG WINDOWS USER"
            log.error("can't open the profile: %s", e)
            return None
        except (TokenUnavailable, ServerError) as e:
            log.warning("collector %s: can't reach the server: %s", name, e)
            return 7
        except Exception as e:  # a site change, a browser crash: record it and move on
            log.exception("collector %s: failed", name)
            save_run(self.cfg, name, "down", f"ERROR: {type(e).__name__}"[:80], 0)
            return 1
        (log.info if r.code in (0, 5, 8) else log.warning)("%s", r.summary)
        return r.code

    # main thread
    def state(self) -> tuple[str, str | None]:
        if self.error:
            return "error", self.error
        if self.guard.paused:
            return "paused", "GAME DETECTED"
        return "running", (f"COLLECTING {self.current.upper()}" if self.current else None)

    def heartbeat(self, api: WorkerAPI | None) -> WorkerAPI | None:
        try:
            api = api or WorkerAPI(self.cfg)
            state, note = self.state()
            api.heartbeat(state, note, heartbeat_collectors(self.cfg), gpu_info())
        except (TokenUnavailable, ServerError) as e:
            log.warning("heartbeat failed: %s", e)
        return api

    def run(self) -> int:
        threading.Thread(target=self.collector_loop, name="collectors", daemon=True).start()
        api = None
        next_guard = next_beat = 0.0
        try:
            while not self.stop.is_set():
                t = time.monotonic()
                if t >= next_guard:
                    was = self.guard.paused
                    self.guard.check()
                    for e in self.guard.events:
                        log.info("guard %s", e)
                    self.guard.events.clear()
                    if was != self.guard.paused:
                        next_beat = 0  # tell the server straight away
                    next_guard = t + CHECK_EVERY_S
                if t >= next_beat:
                    api = self.heartbeat(api)
                    next_beat = t + HEARTBEAT_EVERY_S
                self.stop.wait(1)
        except KeyboardInterrupt:
            log.info("stopping (Ctrl+C)")
        finally:
            self.stop.set()
            if api is not None:
                api.close()
        return 0


def run(cfg: Config) -> int:
    setup_logging(cfg)
    lock = SingleInstance(cfg)
    if not lock.acquire():
        print("relay-worker is already running (state\\worker.lock is held). Stop that one first.")
        return 9
    lower_priority()
    log.info("relay-worker starting; schedule %s runs/day; LLM %s",
             {k: v for k, v in cfg.runs_per_day.items() if k in COLLECTORS},
             "on" if cfg.llm_enabled else "on hold")
    return Worker(cfg).run()
