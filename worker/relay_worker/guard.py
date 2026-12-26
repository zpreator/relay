"""Game guard: games come first.

A game counts as running when either is true:
- a process whose name is in config.toml's [guard] games list is running, or
- the GPU is busier than [guard] gpu_busy_percent on two checks in a row, and the load isn't Ollama's.

The GPU reading is the median of a few samples a second apart, because ordinary desktop use (a browser,
video, Discord) spikes briefly; a game holds the GPU high. While a game runs the worker reports
"paused" with the note "GAME DETECTED", starts no new ranking batches and unloads the Ollama models.
It resumes resume_after_min minutes after the last sign of a game. Collectors use almost no GPU and
keep running.
"""

from __future__ import annotations

import csv
import io
import shutil
import statistics
import subprocess
import time
from dataclasses import dataclass, field

from .config import Config

CHECK_EVERY_S = 30
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def running_processes() -> set[str]:
    """Lower-cased image names of every running process (any user's; names only, no paths)."""
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                             timeout=20, check=True, creationflags=_NO_WINDOW).stdout
    except (subprocess.SubprocessError, OSError):
        return set()
    return {row[0].lower() for row in csv.reader(io.StringIO(out)) if row}


def gpu_percent(samples: int = 5, gap_s: float = 0.8) -> int | None:
    """Median GPU utilisation over a few samples; None when nvidia-smi isn't available."""
    if shutil.which("nvidia-smi") is None:
        return None
    readings = []
    for i in range(samples):
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=15, check=True,
                                 creationflags=_NO_WINDOW).stdout
            readings.append(int(out.strip().splitlines()[0]))
        except (subprocess.SubprocessError, OSError, ValueError, IndexError):
            pass
        if i < samples - 1:
            time.sleep(gap_s)
    return int(statistics.median(readings)) if readings else None


def ollama_busy(cfg: Config) -> bool:
    """True when Ollama has a model loaded, so the GPU load may be ours. Always False with the LLM on hold."""
    if not cfg.llm_enabled:
        return False
    import httpx

    try:
        return bool(httpx.get("http://127.0.0.1:11434/api/ps", timeout=3).json().get("models"))
    except (httpx.HTTPError, ValueError):
        return False


def unload_models(cfg: Config) -> list[str]:
    """Ask Ollama to drop every loaded model from video memory (keep_alive 0). Returns the names unloaded."""
    if not cfg.llm_enabled:
        return []
    import httpx

    try:
        models = [m["name"] for m in httpx.get("http://127.0.0.1:11434/api/ps", timeout=3).json().get("models", [])]
        for name in models:
            httpx.post("http://127.0.0.1:11434/api/generate", json={"model": name, "keep_alive": 0}, timeout=30)
        return models
    except (httpx.HTTPError, ValueError, KeyError):
        return []


@dataclass
class Reading:
    games: list[str]  # listed game processes found running
    gpu: int | None  # median GPU %
    gpu_busy: bool  # above the threshold and not Ollama's
    ollama: bool


@dataclass
class Guard:
    cfg: Config
    clock: callable = time.monotonic
    paused: bool = False
    last_game_at: float | None = None
    busy_streak: int = 0  # consecutive checks with a busy GPU
    last: Reading | None = None
    events: list[str] = field(default_factory=list)

    def read(self) -> Reading:
        procs = running_processes()
        games = sorted(g for g in self.cfg.games if g in procs)
        gpu = gpu_percent()
        ollama = ollama_busy(self.cfg)
        busy = gpu is not None and gpu > self.cfg.gpu_busy_percent and not ollama
        return Reading(games, gpu, busy, ollama)

    def update(self, r: Reading) -> bool:
        """Feed one reading; returns whether the worker should be paused now."""
        self.last = r
        self.busy_streak = self.busy_streak + 1 if r.gpu_busy else 0
        detected = bool(r.games) or self.busy_streak >= 2
        now = self.clock()
        if detected:
            self.last_game_at = now
            if not self.paused:
                self.paused = True
                why = ", ".join(r.games) if r.games else f"GPU {r.gpu}%"
                unloaded = unload_models(self.cfg)
                self.events.append(f"paused: game detected ({why})"
                                   + (f"; unloaded {', '.join(unloaded)}" if unloaded else ""))
        elif self.paused and now - (self.last_game_at or now) >= self.cfg.resume_after_min * 60:
            self.paused = False
            self.events.append(f"resumed: no game for {self.cfg.resume_after_min:g} min")
        return self.paused

    def check(self) -> bool:
        return self.update(self.read())

    def describe(self) -> str:
        r = self.last
        if r is None:
            return "no reading yet"
        parts = [f"games running: {', '.join(r.games) if r.games else 'none'}"
                 + ("" if self.cfg.games else " (no games listed in config.toml)"),
                 f"GPU {r.gpu if r.gpu is not None else '?'}% (busy above {self.cfg.gpu_busy_percent}%, "
                 f"{self.busy_streak} busy check(s) in a row)"]
        if r.ollama:
            parts.append("Ollama has a model loaded, so GPU load is not counted")
        if self.paused and self.last_game_at is not None:
            left = self.cfg.resume_after_min * 60 - (self.clock() - self.last_game_at)
            parts.append(f"PAUSED; resumes {max(0, left) / 60:.0f} min after the game closes")
        else:
            parts.append("RUNNING")
        return "; ".join(parts)


def run_once(cfg: Config) -> int:
    """`once guard`: two readings CHECK_EVERY_S apart would take a minute, so take two quick ones."""
    g = Guard(cfg)
    g.check()
    time.sleep(2)
    g.check()
    print(g.describe())
    for e in g.events:
        print("  " + e)
    return 0
