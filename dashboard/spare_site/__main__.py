"""python -m spare_site [serve|doctor]"""
from __future__ import annotations

import argparse
import json
import shutil
import sys

from . import config, contract, devfixture
from .bridge import Bridge
from . import server as server_mod
from .server import make_server


def serve(args: argparse.Namespace | None = None) -> int:
    cfg = config.load()
    preview = args is not None and args.fixture is not None
    if preview:
        cfg = devfixture.fixture_config(cfg, args.fixture, args.simulate_error, args.after_first)
    if args is not None and args.port is not None:
        from dataclasses import replace
        cfg = replace(cfg, port=args.port)
    bridge = Bridge(cfg)
    print("=" * 72)
    if preview:
        print(f"PREVIEW: serving the sample snapshot {args.fixture!r} from contract/. No real state is read.")
        if args.simulate_error:
            print(f"Simulating exporter failure: {args.simulate_error}"
                  + (" (after the first load)" if args.after_first else ""))
    else:
        print(f"This site will RUN CODE from: {bridge.rt.spare_path}"
              + ("  (set by the SPARE_REPO environment variable)" if cfg.spare_path_from_env else ""))
        print(f"python: {bridge.rt.python}")
        print(f"git:    {bridge.rt.git}")
        print("Only point it at a spare-change copy you trust.")
    print("=" * 72)
    try:
        server = make_server(cfg, bridge)
    except OSError as e:
        print(f"Could not listen on 127.0.0.1:{cfg.port} ({e.strerror or e}). The port is busy or not "
              "allowed. Nothing was started; there is no fallback port. Close the other program or "
              "change port in site.toml.", file=sys.stderr)
        return 2
    print(f"Spare Change site on http://127.0.0.1:{server.server_address[1]}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


def doctor() -> int:
    problems = 0

    def line(ok: bool | None, text: str) -> None:
        nonlocal problems
        if ok is False:
            problems += 1
        print(f"[{'ok' if ok else 'warn' if ok is None else 'FAIL'}] {text}")

    line(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]} (3.11+ needed)")
    try:
        cfg = config.load()
    except config.ConfigError as e:
        line(False, f"site.toml: {e}")
        return 1
    line((cfg.site_root / "site.toml").is_file() or None, "site.toml present (defaults used if missing)")
    line(cfg.spare_path.is_dir(), f"spare_path {cfg.spare_path}")
    line(shutil.which("git") is not None, "git on PATH")
    line((cfg.web_dir / "index.html").is_file(), "web/index.html present")
    line(cfg.expected_remote is not None or None, "expected_remote set")
    try:
        compat = json.loads((cfg.site_root / "contract" / "COMPAT.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        compat = {}
        line(None, "contract/COMPAT.json unreadable")
    line(compat.get("snapshot_schema_major") in contract.SUPPORTED_MAJORS,
         f"site supports snapshot majors {contract.SUPPORTED_MAJORS}")
    try:
        env = Bridge(cfg).get()
    except config.ConfigError as e:
        line(False, f"bridge setup: {e}")
        return 1
    if env["snapshot"] is not None and env["error"] is None:
        prod = env["snapshot"]["producer"]
        tested = compat.get("tested_spare_change_commit")
        line(True, f"exporter ran: schema {env['snapshot']['schema_version']}.{env['snapshot']['schema_minor']}, "
                   f"producer {prod.get('name')} {prod.get('version')}")
        if tested and prod.get("commit") != tested:
            line(None, "producer commit differs from contract/COMPAT.json")
    else:
        err = env["error"] or {}
        line(False, f"exporter failed: {err.get('code')}: {err.get('message')}")
    return 1 if problems else 0


def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m spare_site", description="Local Spare Change dashboard.")
    p.add_argument("command", nargs="?", default="serve", choices=["serve", "doctor"])
    p.add_argument("--fixture", metavar="NAME", choices=devfixture.FIXTURES,
                   help="preview a sample snapshot: " + ", ".join(devfixture.FIXTURES))
    p.add_argument("--simulate-error", metavar="CODE", choices=list(devfixture.FAILURES),
                   help="with --fixture: make the exporter fail: " + ", ".join(devfixture.FAILURES))
    p.add_argument("--after-first", action="store_true",
                   help="with --simulate-error: succeed once, then fail (shows the stale banner)")
    p.add_argument("--port", type=int, help="override the port (1024-65535)")
    args = p.parse_args(argv)
    if (args.simulate_error or args.after_first) and not args.fixture:
        p.error("--simulate-error and --after-first need --fixture")
    if args.after_first and not args.simulate_error:
        p.error("--after-first needs --simulate-error")
    if args.fixture and args.command == "doctor":
        p.error("--fixture only works with serve")
    if args.port is not None and not 1024 <= args.port <= 65535:
        p.error("--port must be 1024 to 65535")
    return args


def main(argv: list[str]) -> int:
    try:
        args = parse(argv)
    except SystemExit as e:
        return int(e.code or 0)
    try:
        if args.command == "serve":
            return serve(args)
        if args.command == "doctor":
            return doctor()
    except config.ConfigError as e:
        print(f"Config problem: {e}", file=sys.stderr)
        return 2
    except (OSError, server_mod.StaticError) as e:
        print(f"Could not start: {getattr(e, 'strerror', None) or e}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
