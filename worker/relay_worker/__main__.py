"""Entry point: python -m relay_worker <command>  (run from C:\\relay\\app\\worker)."""

from __future__ import annotations

import argparse
import os
import sys

from . import __version__, browser, config, cookies, doctor


def run_once(cfg, args) -> int:
    if args.job == "export-cookies":
        return cookies.export_cookies(cfg)
    if args.job == "guard":
        from .guard import run_once

        return run_once(cfg)
    if args.job == "following":
        from .following import SITES, run

        if args.site not in SITES:
            print(f"Which site? once following <{' | '.join(SITES)}> [--dry-run]", file=sys.stderr)
            return 2
        return run(cfg, args.site, args.dry_run)
    if args.site:
        print(f"'{args.job}' takes no site.", file=sys.stderr)
        return 2
    from .collectors import COLLECTORS

    if args.job in COLLECTORS:
        if not args.dry_run:
            from .send import run_send

            return run_send(cfg, COLLECTORS[args.job]())
        from .browser import WrongUser
        from .collectors.base import run_dry

        try:
            return run_dry(cfg, COLLECTORS[args.job]())
        except WrongUser as e:
            print(f"Can't open the profile: {e}", file=sys.stderr)
            return 1
    print(f"Unknown job '{args.job}'.", file=sys.stderr)
    return 2


def run_login(cfg, _args) -> int:
    code = browser.login(cfg)
    from .send import clear_owner_blocks

    cleared = clear_owner_blocks(cfg)
    if cleared:
        print("These collectors will run again on the worker's next pass: " + ", ".join(cleared))
    return code


def run_worker(cfg, _args) -> int:
    from .runner import run

    return run(cfg)


def not_built(step: str):
    def handler(_cfg, _args) -> int:
        print(f"Not built yet: comes in build step {step} of the handoff doc.", file=sys.stderr)
        return 2

    return handler


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # an emoji in a post must not crash a redirected console
    parser = argparse.ArgumentParser(prog="relay_worker", description="Relay Windows worker")
    parser.add_argument("--config", help="path to config.toml (default: $RELAY_CONFIG or C:\\relay\\config.toml)")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check this machine is ready").set_defaults(handler=lambda c, a: doctor.run(c))
    sub.add_parser("login", help="open the worker's browser profile to sign in (run as relay)").set_defaults(
        handler=run_login
    )
    once = sub.add_parser("once", help="run one job once")
    once.add_argument("job", help="export-cookies | guard | instagram | x | x-foryou | linkedin | reddit | strava | following <site>")
    once.add_argument("site", nargs="?", help="following only: x | instagram | linkedin | strava")
    once.add_argument("--dry-run", action="store_true",
                      help="collectors: write JSON to logs\\dryrun\\ and send nothing (default: send to the server)")
    once.set_defaults(handler=run_once)
    sub.add_parser("run", help="run the worker loop (Task Scheduler starts this at boot)").set_defaults(
        handler=run_worker)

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
