"""`python -m relay_worker doctor`: check this machine is ready, without changing anything.

Each check returns OK, WARN, FAIL or SKIP. Only FAIL makes the exit code non-zero: things that
are expected to be missing at this stage (the server, the token) are WARN.
Nothing secret is ever printed: the token check reports only whether the file is usable.
"""

from __future__ import annotations

import getpass
import importlib.util
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .server import TokenUnavailable, read_token, server_configured

OK, WARN, FAIL, SKIP = "OK", "WARN", "FAIL", "SKIP"


@dataclass
class Result:
    name: str
    status: str
    detail: str


def check_python() -> Result:
    v = sys.version_info
    version = f"{v.major}.{v.minor}.{v.micro}"
    in_venv = sys.prefix != sys.base_prefix
    if (v.major, v.minor) < (3, 12):
        return Result("python", FAIL, f"{version}; need 3.12 or newer")
    if not in_venv:
        return Result("python", WARN, f"{version}, but not in a virtualenv (expected C:\\relay\\venv)")
    return Result("python", OK, f"{version} in {sys.prefix}")


def check_packages() -> Result:
    needed = ["httpx", "playwright", "gallery_dl"]
    missing = [m for m in needed if importlib.util.find_spec(m) is None]
    if missing:
        return Result("packages", FAIL, "missing: " + ", ".join(missing) + " (pip install -r worker\\requirements.txt)")
    return Result("packages", OK, ", ".join(needed))


def check_chromium() -> Result:
    if importlib.util.find_spec("playwright") is None:
        return Result("chromium", SKIP, "playwright not installed")
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = Path(p.chromium.executable_path)
    except Exception as e:  # driver failed to start
        return Result("chromium", FAIL, f"playwright driver error: {e}")
    if not exe.exists():
        return Result("chromium", FAIL, "not installed (python -m playwright install chromium)")
    return Result("chromium", OK, str(exe))


def check_config(cfg: Config) -> Result:
    if cfg.source is None:
        return Result("config", WARN, "no config.toml found; using defaults (copy worker\\config.toml.example)")
    return Result("config", OK, str(cfg.source))


def check_gpu() -> Result:
    if shutil.which("nvidia-smi") is None:
        return Result("gpu", WARN, "nvidia-smi not found")
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=15, check=True,
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError) as e:
        return Result("gpu", WARN, f"nvidia-smi failed: {e}")
    return Result("gpu", OK, out.replace("\n", " | "))


def check_ollama(cfg: Config) -> Result:
    if not cfg.llm_enabled:
        return Result("ollama", SKIP, "LLM layer on hold (llm.enabled = false)")
    if shutil.which("ollama") is None:
        return Result("ollama", FAIL, "llm.enabled = true but ollama is not installed")
    return Result("ollama", OK, shutil.which("ollama"))


def check_dir_writable(name: str, path: Path) -> Result:
    if not path.is_dir():
        return Result(name, FAIL, f"{path} does not exist")
    try:
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError:
        return Result(name, FAIL, f"{path} is not writable by {getpass.getuser()}")
    return Result(name, OK, str(path))


def check_token(cfg: Config) -> Result:
    try:
        read_token(cfg)  # value deliberately discarded, never printed
    except TokenUnavailable as e:
        if "not readable" in str(e):
            return Result("token", WARN, f"{e} ({getpass.getuser()}); run doctor as the relay user")
        if "write it again" in str(e):
            return Result("token", FAIL, str(e))
        return Result("token", WARN, f"{e}; the server session generates it")
    return Result("token", OK, f"{cfg.token_file} present")


def check_server(cfg: Config) -> Result:
    if not server_configured(cfg):
        return Result("server", WARN, "server not built yet (no server URL with a port in config.toml)")
    import httpx

    try:
        r = httpx.get(cfg.server_url + "/api/health", timeout=cfg.server_timeout_s)
    except httpx.ConnectError:
        return Result("server", WARN, f"server not built yet (nothing listening at {cfg.server_url})")
    except httpx.TimeoutException:
        return Result("server", WARN, f"server not built yet ({cfg.server_url} timed out)")
    except httpx.HTTPError as e:
        return Result("server", FAIL, f"{cfg.server_url}: {type(e).__name__}")
    if r.status_code != 200:
        return Result("server", FAIL, f"{cfg.server_url}/api/health answered HTTP {r.status_code}")
    return Result("server", OK, f"{cfg.server_url}/api/health ok")


def run(cfg: Config) -> int:
    results = [
        check_python(),
        check_packages(),
        check_chromium(),
        check_config(cfg),
        check_gpu(),
        check_ollama(cfg),
        check_dir_writable("profile", cfg.profile_dir),
        check_dir_writable("state", cfg.state_dir),
        check_dir_writable("logs", cfg.logs_dir),
        check_token(cfg),
        check_server(cfg),
    ]
    width = max(len(r.name) for r in results)
    for r in results:
        print(f"[{r.status:<4}] {r.name:<{width}}  {r.detail}")
    fails = sum(r.status == FAIL for r in results)
    warns = sum(r.status == WARN for r in results)
    print(f"\n{fails} failed, {warns} warnings")
    return 1 if fails else 0
