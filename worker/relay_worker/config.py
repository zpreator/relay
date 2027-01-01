"""Load config.toml. Secrets never live here; they are read from <root>/secrets at the moment of use."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ROOT = Path(r"C:\relay")
ENV_VAR = "RELAY_CONFIG"
DEFAULT_RUNS_PER_DAY = {"instagram": 2, "x": 4, "x-foryou": 0, "linkedin": 1, "reddit": 12, "strava": 8}


class ConfigError(Exception):
    """config.toml exists but can't be read or parsed."""


@dataclass
class Config:
    root: Path = DEFAULT_ROOT
    server_url: str = ""
    server_timeout_s: float = 10.0
    llm_enabled: bool = False
    games: list[str] = field(default_factory=list)
    gpu_busy_percent: int = 70  # GPU use above this (median, two checks running), not Ollama's, counts as a game
    resume_after_min: float = 10.0  # resume this long after the last sign of a game
    # Collector runs per day; each run is spaced 24 h / n apart with +-jitter_min of random jitter.
    runs_per_day: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_RUNS_PER_DAY))
    jitter_min: float = 20.0
    follow_only: bool = True  # keep only posts from accounts you follow (and your own); drop suggestions
    source: Path | None = None  # the file it was loaded from; None = built-in defaults

    @property
    def profile_dir(self) -> Path:
        return self.root / "profile"

    @property
    def browsers_dir(self) -> Path:
        """Playwright's Chromium, shared by every Windows user (default is per-user AppData)."""
        return self.root / "browsers"

    @property
    def secrets_dir(self) -> Path:
        return self.root / "secrets"

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def token_file(self) -> Path:
        return self.secrets_dir / "worker-token.txt"


def config_path(explicit: str | None = None) -> Path:
    """--config wins, then $RELAY_CONFIG, then C:\\relay\\config.toml."""
    if explicit:
        return Path(explicit)
    if os.environ.get(ENV_VAR):
        return Path(os.environ[ENV_VAR])
    return DEFAULT_ROOT / "config.toml"


def load(explicit: str | None = None) -> Config:
    """Load the config file; a missing file gives the defaults (doctor reports it)."""
    path = config_path(explicit)
    if not path.exists():
        return Config()
    try:
        # utf-8-sig: Windows PowerShell 5.1 and some editors save TOML with a BOM, which tomllib rejects.
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from None
    paths = data.get("paths", {})
    server = data.get("server", {})
    llm = data.get("llm", {})
    guard = data.get("guard", {})
    schedule = data.get("schedule", {})
    collect = data.get("collect", {})
    runs = dict(DEFAULT_RUNS_PER_DAY)
    runs.update({k: float(v) for k, v in schedule.get("runs_per_day", {}).items()})
    return Config(
        root=Path(paths.get("root", DEFAULT_ROOT)),
        server_url=str(server.get("url", "")).rstrip("/"),
        server_timeout_s=float(server.get("timeout_s", 10.0)),
        llm_enabled=bool(llm.get("enabled", False)),
        games=[str(g).lower() for g in guard.get("games", [])],
        gpu_busy_percent=int(guard.get("gpu_busy_percent", 70)),
        resume_after_min=float(guard.get("resume_after_min", 10)),
        runs_per_day=runs,
        jitter_min=float(schedule.get("jitter_min", 20)),
        follow_only=bool(collect.get("follow_only", True)),
        source=path,
    )
