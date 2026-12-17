"""Persistent scan state in ``<root>/_manager/``.

* ``discovered.json`` - models the scanner added (merged with the config's models) and ignores
* ``scan.json``       - the latest scan report (shown on the dashboard and by ``oma discoveries``)

The user's config file is never edited by the scanner.
"""

from __future__ import annotations

import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from offline_model_archive.config import RUNTIME_TIER, Config, ModelSpec
from offline_model_archive.events import read_json, write_json_atomic


def discovered_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "discovered.json"


def report_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "scan.json"


def scan_status_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "scan_status.json"


def write_scan_status(
    cfg: Config,
    *,
    active: bool,
    phase: str,
    source: str = "",
    done: int = 0,
    total: int = 0,
) -> None:
    """Persist lightweight live scan progress for the dashboard."""
    if not cfg.paths.available():
        return
    write_json_atomic(
        scan_status_path(cfg),
        {
            "active": active,
            "phase": phase,
            "source": source,
            "done": done,
            "total": total,
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "updated_epoch": time.time(),
        },
    )


def next_scan_info(cfg: Config, report: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return next scheduled scan epoch/ISO string from systemd oma-scan.timer or interval fallback."""
    try:
        out = subprocess.check_output(
            [
                "systemctl",
                "--user",
                "show",
                "oma-scan.timer",
                "-p",
                "NextElapseUSecRealtime",
                "--value",
            ],
            text=True,
            timeout=2.0,
            stderr=subprocess.DEVNULL,
        ).strip()
        if out and out != "n/a":
            # systemd format: "Sun 2026-12-13 10:43:37 HST" -> parse date+time
            parts = out.split()
            if len(parts) >= 3:
                dt = datetime.strptime(f"{parts[1]} {parts[2]}", "%Y-%m-%d %H:%M:%S")
                return {
                    "next_scan_epoch": dt.timestamp(),
                    "next_scan_at": dt.strftime("%Y-%m-%dT%H:%M:%S"),
                }
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    if report and report.get("epoch"):
        nxt = float(report["epoch"]) + float(cfg.scan.interval_hours) * 3600.0
        return {
            "next_scan_epoch": nxt,
            "next_scan_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(nxt)),
        }
    return {"next_scan_epoch": None, "next_scan_at": None}


def load_discovered(cfg: Config) -> dict[str, Any]:
    data: dict[str, Any] = read_json(discovered_path(cfg), {})
    data.setdefault("models", [])
    data.setdefault("ignored", [])
    data.setdefault("retired", [])
    return data


def save_discovered(cfg: Config, data: dict[str, Any]) -> None:
    write_json_atomic(discovered_path(cfg), data)


def largest_tier(cfg: Config) -> str:
    """The last model tier. The runtimes tier (appended after it) is for software only."""
    return [t for t in cfg.tiers if t != RUNTIME_TIER][-1]


def spec_from_discovered(d: dict[str, Any], cfg: Config) -> ModelSpec:
    tier = d["tier"] if d.get("tier") in cfg.tiers else largest_tier(cfg)
    return ModelSpec(
        id=d["id"],
        name=d["name"],
        tier=tier,
        repo=d["repo"],
        include=tuple(d.get("include", [])),
        exclude=tuple(d.get("exclude", [])),
        extra=tuple(d.get("extra", [])),
        min_hw=d.get("min_hw", ""),
        score=d.get("score"),
        plot_gb=d.get("plot_gb"),
        revision=d.get("revision"),
        upstream=d.get("upstream"),
        origin="scan",
        provenance=d.get("provenance") or {},
    )


def effective_models(cfg: Config) -> list[ModelSpec]:
    """The config's models plus models the scanner added (config wins on id clashes).

    Each added model goes right after the last configured model of its own tier, so a small
    edge model found by the scan isn't queued behind terabytes of server-class models.
    """
    disc = load_discovered(cfg)
    retired = set(disc["retired"])  # replaced by approval; overrides the config without editing it
    ids = {m.id for m in cfg.models}
    extra = [
        spec_from_discovered(d, cfg)
        for d in disc["models"]
        if d.get("id") not in ids and d.get("id") not in retired
    ]
    merged = [m for m in cfg.models if m.id not in retired]
    tier_rank = {t: i for i, t in enumerate(cfg.tiers)}
    for spec in extra:
        rank = tier_rank.get(spec.tier, len(tier_rank))
        # after the last model whose tier is at or before this one's (runtimes are placed by need)
        pos = 0
        for i, m in enumerate(merged):
            if m.kind != "runtime" and tier_rank.get(m.tier, len(tier_rank)) <= rank:
                pos = i + 1
        merged.insert(pos, spec)
    return merged
