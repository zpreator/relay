"""Entry point: python -m relay_worker <command>  (run from C:\\relay\\app\\worker)."""

from __future__ import annotations

import argparse
import os
import sys

from . import __version__, config, doctor


def not_built(step: str):
    def handler(_cfg, _args) -> int:
        print(f"Not built yet: comes in build step {step} of the handoff doc.", file=sys.stderr)
        return 2

    return handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="relay_worker", description="Relay Windows worker")
    parser.add_argument("--config", help="path to config.toml (default: $RELAY_CONFIG or C:\\relay\\config.toml)")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check this machine is ready").set_defaults(handler=lambda c, a: doctor.run(c))
    sub.add_parser("login", help="open the worker's browser profile to sign in").set_defaults(handler=not_built("5"))
    once = sub.add_parser("once", help="run one job once")
    once.add_argument("job")
    once.set_defaults(handler=not_built("4-6"))
    sub.add_parser("run", help="run the worker loop").set_defaults(handler=not_built("7"))

    args = parser.parse_args(argv)
    try:
        cfg = config.load(args.config)
    except config.ConfigError as e:
        print(f"Bad config: {e}", file=sys.stderr)
        return 1
    # Must be set before Playwright starts, so relay and the owner both use C:\relay\browsers.
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(cfg.browsers_dir))
    return args.handler(cfg, args)


if __name__ == "__main__":
    sys.exit(main())
