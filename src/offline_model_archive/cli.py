"""Command-line interface: `oma <command>`."""

from __future__ import annotations

import argparse
import logging
import sys
from importlib import resources
from pathlib import Path
from typing import Any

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
    from offline_model_archive.scan.store import effective_models

    cfg = _load(args)
    known = {m.id for m in effective_models(cfg)}  # includes models the scan added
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
        from offline_model_archive.demo import demo_frontier

        out = make_plot(None, out_path or Path("frontier.png"), demo_frontier(), args.highlight)
    else:
        out = make_plot(_load(args), out_path, highlight=args.highlight)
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


def cmd_scan(args: argparse.Namespace) -> int:
    from offline_model_archive.scan.scanner import run_scan

    cfg = _load(args)
    if not cfg.paths.available():
        print(
            "archive not available (drive unplugged, or run `oma build-manifest` first)",
            file=sys.stderr,
        )
        return 1
    report = run_scan(cfg, add=False if args.dry_run else None)
    print_report(report, limit=args.n)
    return 0


def print_report(report: dict[str, Any], limit: int = 15) -> None:
    print(
        f"scan {report['time']} · metric: {report['metric_label']} · auto_add={report['auto_add']}"
    )
    for s in report["sources"]:
        state = "ok " if s["ok"] else "-- "
        extra = s.get("error") or s.get("note") or ""
        print(
            f"  {state} {s['name']:<26} {s['items']:>5} items{' (cached)' if s.get('from_cache') else ''}  {extra}"
        )
    print(
        "  archive frontier: "
        + ", ".join(f"{p['name']} {p['score']:g}@{p['gb']:.0f}GB" for p in report["frontier"])
    )
    for c in report["candidates"][:limit]:
        size = (
            f"{c['gb']:.1f} GB"
            if c.get("gb")
            else (f"≈{c['estimated_gb']:.0f} GB" if c.get("estimated_gb") else "?")
        )
        print(
            f"  {c['decision']:<8} {c['name'][:34]:<34} score {c['score']:>6g}  {size:>9}  {c['reason']}"
        )
    if len(report["candidates"]) > limit:
        print(f"  … {len(report['candidates']) - limit} more (oma discoveries -n 100)")


def cmd_discoveries(args: argparse.Namespace) -> int:
    from offline_model_archive.events import read_json
    from offline_model_archive.scan.store import report_path

    report = read_json(report_path(_load(args)), None)
    if not report:
        print("no scan yet: run `oma scan` (or enable the scan timer with `oma service install`)")
        return 1
    print_report(report, limit=args.n)
    return 0


def cmd_ignore(args: argparse.Namespace) -> int:
    from offline_model_archive.scan.store import load_discovered, save_discovered

    cfg = _load(args)
    d = load_discovered(cfg)
    keys = {k.lower() for k in args.keys}
    if args.command == "ignore":
        d["ignored"] = sorted(set(d["ignored"]) | keys)
    else:
        d["ignored"] = sorted(set(d["ignored"]) - keys)
    save_discovered(cfg, d)
    print(f"ok: {args.command} {' '.join(sorted(keys))}")
    return 0


def cmd_replacements(args: argparse.Namespace) -> int:
    from offline_model_archive.scan import replace

    cfg = _load(args)
    picture = replace.compute(cfg)
    limit = picture["storage_limit_gb"]
    print(
        f"archive {picture['archive_gb']:g} GB"
        + (f" of a {limit:g} GB limit" if limit else " (no storage limit set)")
    )
    if not picture["proposals"]:
        print("no replacements: every scored model sits on the frontier surface")
    for p in picture["proposals"]:
        print(f"\n[{p['status']}] {p['id']}\n  {p['explanation']}")
    if picture["unscored"]:
        print(f"\nnot judged (no score yet): {', '.join(picture['unscored'])}")
    return 0


def cmd_storage(args: argparse.Namespace) -> int:
    from offline_model_archive.storage import save_settings, usage

    cfg = _load(args)
    if not cfg.paths.available():
        print("the archive drive is not available", file=sys.stderr)
        return 2
    try:
        changes: dict[str, float | None] = {}
        if args.allocation_gb is not None:
            none = args.allocation_gb.lower() == "none"
            changes["allocation_gb"] = None if none else float(args.allocation_gb)
        if args.swap_gb is not None:
            changes["swap_gb"] = args.swap_gb
        if args.min_free_gb is not None:
            changes["min_free_gb"] = args.min_free_gb
        u = save_settings(cfg, changes) if changes else usage(cfg)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    s = u["settings"]
    limit = "no limit" if s["allocation_gb"] is None else f"{s['allocation_gb']:,.1f} GB"
    print(
        f"archive       {u['kept_gb']:,.1f} GB used, {limit}\n"
        f"swap space    {u['swap_used_gb']:,.1f} GB used of {s['swap_gb']:,.1f} GB\n"
        f"minimum free  {s['min_free_gb']:,.1f} GB\n"
        f"drive         {u['free_gb']:,.1f} GB free of {u['total_gb']:,.1f} GB, "
        f"{u['remaining_gb']:,.1f} GB still to download"
    )
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    from offline_model_archive.scan import replace

    cfg = _load(args)
    try:
        if args.command == "approve":
            if not args.yes:
                p = replace.find(cfg, args.proposal)
                answer = input(
                    f"{p['explanation']}\nApprove? This will delete {p['remove']['name']} later. [y/N] "
                )
                if answer.strip().lower() not in ("y", "yes"):
                    print("not approved")
                    return 1
            p = replace.approve(cfg, args.proposal)
        else:
            p = replace.reject(cfg, args.proposal)
    except KeyError:
        print(f"no proposal {args.proposal!r} (see `oma replacements`)", file=sys.stderr)
        return 2
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    print(f"{p['id']}: {p['status']}")
    return 0


def cmd_service(args: argparse.Namespace) -> int:
    from offline_model_archive import service
    from offline_model_archive.config import find_config

    if args.action == "install":
        cfg_path = find_config(args.config).resolve()
        cfg = load_config(cfg_path)  # validate before installing
        interval = cfg.scan.interval_hours if cfg.scan.enabled else None
        for p in service.install(cfg_path, linger=args.linger, scan_interval_hours=interval):
            print(f"wrote {p}")
        extra = f", and oma-scan.timer (every {interval:g} h)" if interval else ""
        print(f"services enabled: oma (downloader), oma-dashboard{extra}")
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

    s = sub.add_parser(
        "plot", help="write the 3D frontier chart: score x storage x VRAM (needs the [plot] extra)"
    )
    s.add_argument("-o", "--output", help="PNG path (default: <root>/_manager/perf_vs_size.png)")
    s.add_argument("--demo", action="store_true", help="plot the built-in example data")
    s.add_argument(
        "--highlight", help="replacement proposal id to highlight (see `oma replacements`)"
    )
    s.set_defaults(func=cmd_plot)

    s = sub.add_parser("verify", help="re-check SHA256SUMS of completed models (works offline)")
    s.add_argument("ids", nargs="*", metavar="model-id")
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser("scan", help="look for new models that improve the score-per-GB frontier")
    s.add_argument(
        "--dry-run", action="store_true", help="report only; never add models to the queue"
    )
    s.add_argument("-n", type=int, default=15, help="candidates to print")
    s.set_defaults(func=cmd_scan)

    s = sub.add_parser("discoveries", help="show the latest scan report")
    s.add_argument("-n", type=int, default=15, help="candidates to print")
    s.set_defaults(func=cmd_discoveries)

    for name, help_ in [
        ("ignore", "never suggest or add these candidates (key or upstream repo)"),
        ("unignore", "allow ignored candidates again"),
    ]:
        s = sub.add_parser(name, help=help_)
        s.add_argument("keys", nargs="+", metavar="candidate")
        s.set_defaults(func=cmd_ignore)

    s = sub.add_parser(
        "replacements", help="models inside the frontier surface and what would replace them"
    )
    s.set_defaults(func=cmd_replacements)
    s = sub.add_parser("storage", help="show or change the archive allocation and swap space")
    s.add_argument("--allocation-gb", metavar="GB", help="most space for kept models, or 'none'")
    s.add_argument("--swap-gb", type=float, metavar="GB", help="space reserved for replacements")
    s.add_argument("--min-free-gb", type=float, metavar="GB", help="space never used")
    s.set_defaults(func=cmd_storage)
    s = sub.add_parser(
        "approve",
        help="approve a replacement (the old model is deleted after the new one verifies)",
    )
    s.add_argument("proposal")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
    s.set_defaults(func=cmd_decide)
    s = sub.add_parser("reject", help="keep the model; don't propose this replacement again")
    s.add_argument("proposal")
    s.set_defaults(func=cmd_decide)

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
