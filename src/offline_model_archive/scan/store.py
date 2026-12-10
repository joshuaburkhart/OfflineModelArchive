"""Persistent scan state in ``<root>/_manager/``.

* ``discovered.json`` - models the scanner added (merged with the config's models) and ignores
* ``scan.json``       - the latest scan report (shown on the dashboard and by ``oma discoveries``)

The user's config file is never edited by the scanner.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from offline_model_archive.config import Config, ModelSpec
from offline_model_archive.events import read_json, write_json_atomic


def discovered_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "discovered.json"


def report_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "scan.json"


def load_discovered(cfg: Config) -> dict[str, Any]:
    data: dict[str, Any] = read_json(discovered_path(cfg), {})
    data.setdefault("models", [])
    data.setdefault("ignored", [])
    data.setdefault("retired", [])
    return data


def save_discovered(cfg: Config, data: dict[str, Any]) -> None:
    write_json_atomic(discovered_path(cfg), data)


def spec_from_discovered(d: dict[str, Any], cfg: Config) -> ModelSpec:
    tier = d["tier"] if d.get("tier") in cfg.tiers else list(cfg.tiers)[-1]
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
    """The config's models followed by models the scanner added (config wins on id clashes)."""
    disc = load_discovered(cfg)
    retired = set(disc["retired"])  # replaced by approval; overrides the config without editing it
    ids = {m.id for m in cfg.models}
    extra = [
        spec_from_discovered(d, cfg)
        for d in disc["models"]
        if d.get("id") not in ids and d.get("id") not in retired
    ]
    return [m for m in [*cfg.models, *extra] if m.id not in retired]
