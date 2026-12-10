"""Command-line interface: `oma <command>`."""

from __future__ import annotations

import argparse
import logging
import sys
from importlib import resources
from pathlib import Path

from offline_model_archive import __version__
from offline_model_archive.config import Config, ConfigError, default_config_path, load_config
from offline_model_archive.events import human

log = logging.getLogger("offline_model_archive")


def _load(args: argparse.Namespace) -> Config:
    return load_config(args.config)


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.output).expanduser() if args.output else default_config_path()
    if target.exists() and not args.force:
        print(f"{target} already exists (use --force to overwrite)", file=sys.stderr)
        return 1
    text = (
        resources.files("offline_model_archive").joinpath("templates/oma.example.toml").read_text()
    )
    if args.root:
        root = str(Path(args.root).expanduser().resolve())
        text = text.replace('root = "/path/to/archive"', f"root = {root!r}".replace("'", '"'))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    print(
        f"wrote {target}\nnext: edit the [[models]] list, then run `oma build-manifest --dry-run`"
    )
    return 0


def cmd_build_manifest(args: argparse.Namespace) -> int:
    from offline_model_archive.manifest import build_manifest, save_manifest

    cfg = _load(args)
    only = set(args.only.split(",")) if args.only else None
    models = build_manifest(cfg, only=only)
    for m in models:
        if only and m.id not in only:
            continue
        print(f"\n== {m.id} [{m.status}] {m.repo}@{(m.revision or '?')[:10]} {human(m.total_bytes)}"
              f"  gated={m.gated} license={m.license}")  # fmt: skip
        if m.error:
            print(f"   ERROR: {m.error}")
        if args.verbose:
            for f in m.files:
                print(f"   {human(f.size):>10}  {f.path}")
    total = sum(m.total_bytes for m in models)
    review = [m.id for m in models if m.status == "needs-review"]
    print(
        f"\nTOTAL {human(total)} across {len(models)} models"
        + (f"; needs review: {', '.join(review)}" if review else "")
    )
    if not args.dry_run:
        cfg.paths.state_dir.mkdir(parents=True, exist_ok=True)
        save_manifest(cfg.paths.manifest, models)
        print(f"wrote {cfg.paths.manifest}")
    return 1 if review else 0


def cmd_run(args: argparse.Namespace) -> int:
    from offline_model_archive.manager import run_manager

    return run_manager(_load(args))


def cmd_dashboard(args: argparse.Namespace) -> int:
    from offline_model_archive.dashboard.server import serve

    cfg = None if args.demo else _load(args)
    host = args.host or (cfg.dashboard.host if cfg else "127.0.0.1")
    port = args.port or (cfg.dashboard.port if cfg else 8765)
    serve(cfg, host, port, demo=args.demo)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from offline_model_archive.control import status_text

    print(status_text(_load(args).paths))
    return 0


def cmd_events(args: argparse.Namespace) -> int:
    from offline_model_archive.control import events_text

    print(events_text(_load(args).paths, args.n))
    return 0


def cmd_control(args: argparse.Namespace) -> int:
    from offline_model_archive.control import apply

    cfg = _load(args)
    known = {m.id for m in cfg.models}
    unknown = [i for i in args.ids if i not in known]
    if unknown:
        print(f"unknown model id(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    if args.command in ("skip", "unskip", "prioritize", "retry") and not args.ids:
        print(f"`oma {args.command}` needs at least one model id", file=sys.stderr)
        return 2
    apply(cfg.paths, args.command, args.ids)
    print(f"ok: {args.command} {' '.join(args.ids)}".rstrip())
    return 0


def cmd_plot(args: argparse.Namespace) -> int:
    from offline_model_archive.plot import make_plot

    out_path = Path(args.output) if args.output else None
    if args.demo:
        from offline_model_archive.demo import demo_perf

        out = make_plot(
            None,
            out_path or Path("perf_vs_size.png"),
            demo_perf(),
            "AA Intelligence Index v5 (Dec 2026)",
        )
    else:
        out = make_plot(_load(args), out_path)
    print(out)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from offline_model_archive.verify import verify_models

    results = verify_models(_load(args), args.ids or None)
    if not results:
        print("no completed models to verify")
    for r in results:
        mark = "OK  " if r.passed else "FAIL"
        print(f"{mark} {r.model_id}: {len(r.ok)} ok, {len(r.bad)} bad, {len(r.missing)} missing")
        for p in r.bad:
            print(f"     bad: {p}")
        for p in r.missing:
            print(f"     missing: {p}")
    return 0 if all(r.passed for r in results) else 1


def cmd_service(args: argparse.Namespace) -> int:
    from offline_model_archive import service
    from offline_model_archive.config import find_config

    if args.action == "install":
        cfg_path = find_config(args.config).resolve()
        load_config(cfg_path)  # validate before installing
        for p in service.install(cfg_path, linger=args.linger):
            print(f"wrote {p}")
        print("services enabled: oma (downloader) and oma-dashboard")
    elif args.action == "uninstall":
        service.uninstall()
        print("services removed (downloaded files are untouched)")
    else:
        print(service.status())
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="oma",
        description="Build a verified, crash-safe offline library of open-weight LLMs.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument(
        "-c",
        "--config",
        help="config file (default: $OMA_CONFIG, ./oma.toml, ~/.config/offline-model-archive/oma.toml)",
    )
    p.add_argument("-v", "--verbose", action="store_true", help="more output")
    sub = p.add_subparsers(dest="command", required=True, metavar="<command>")

    s = sub.add_parser("init", help="write a starter config")
    s.add_argument("--root", help="archive directory (e.g. a mount point of an external drive)")
    s.add_argument("-o", "--output", help="where to write the config")
    s.add_argument("--force", action="store_true", help="overwrite an existing config")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("build-manifest", help="resolve repos and pin the exact files to download")
    s.add_argument(
        "--dry-run", action="store_true", help="print the plan without writing manifest.json"
    )
    s.add_argument("--only", help="comma-separated model ids to (re)resolve")
    s.set_defaults(func=cmd_build_manifest)

    s = sub.add_parser("run", help="run the download manager in the foreground")
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("dashboard", help="serve the live dashboard")
    s.add_argument("--host", help="bind address (default 127.0.0.1)")
    s.add_argument("--port", type=int, help="port (default 8765)")
    s.add_argument(
        "--demo", action="store_true", help="serve synthetic demo data (no config needed)"
    )
    s.set_defaults(func=cmd_dashboard)

    s = sub.add_parser("status", help="show progress for every model")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("events", help="show recent events")
    s.add_argument("-n", type=int, default=20, help="number of lines")
    s.set_defaults(func=cmd_events)

    for name, help_ in [
        ("pause", "pause everything, or the given models"),
        ("resume", "resume everything, or the given models"),
        ("skip", "remove models from the queue (files are kept)"),
        ("unskip", "put skipped models back in the queue"),
        ("prioritize", "move models to the front of the queue"),
        ("retry", "clear an error/blocked state and try again"),
    ]:
        s = sub.add_parser(name, help=help_)
        s.add_argument("ids", nargs="*", metavar="model-id")
        s.set_defaults(func=cmd_control)

    s = sub.add_parser("plot", help="write the score-vs-size chart (needs the [plot] extra)")
    s.add_argument("-o", "--output", help="PNG path (default: <root>/_manager/perf_vs_size.png)")
    s.add_argument("--demo", action="store_true", help="plot the built-in example data")
    s.set_defaults(func=cmd_plot)

    s = sub.add_parser("verify", help="re-check SHA256SUMS of completed models (works offline)")
    s.add_argument("ids", nargs="*", metavar="model-id")
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser("service", help="manage systemd user services (Linux)")
    s.add_argument("action", choices=["install", "uninstall", "status"])
    s.add_argument(
        "--linger",
        action="store_true",
        help="keep running when logged out (loginctl enable-linger)",
    )
    s.set_defaults(func=cmd_service)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        rc: int = args.func(args)
        return rc
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
