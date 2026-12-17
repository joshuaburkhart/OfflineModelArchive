"""Storage allocation: how much of the drive the archive may use, and for what.

Three amounts, editable on the dashboard or with ``oma storage``:

* **allocation** - the most space kept models may use (None = no limit)
* **swap** - space set aside for replacements, which need room for the new model while the old one
  is still on the drive; ordinary downloads never use it
* **minimum free** - space the downloader never touches

Edits are saved in ``<root>/_manager/storage.json`` and override the config file's ``[archive]``
values. The config file itself is never edited.
"""

from __future__ import annotations

import math
import shutil
import threading
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from offline_model_archive.config import Config
from offline_model_archive.events import EventLog, read_json, write_json_atomic
from offline_model_archive.manifest import ManifestModel, load_manifest

FIELDS = ("allocation_gb", "swap_gb", "min_free_gb")
GB = 1e9
_lock = threading.Lock()


@dataclass(frozen=True)
class StorageSettings:
    allocation_gb: float | None = None
    swap_gb: float = 0.0
    min_free_gb: float = 0.0


def settings_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "storage.json"


def parse_settings(data: Mapping[str, Any], base: StorageSettings) -> StorageSettings:
    """``base`` updated with the fields present in ``data``; ValueError if one is invalid."""
    values: dict[str, Any] = asdict(base)
    for key in data:
        if key not in FIELDS:
            raise ValueError(f"unknown setting {key!r}")
        v = data[key]
        if v is None and key == "allocation_gb":
            values[key] = None
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise ValueError(f"{key} must be a number of GB, zero or more")
        values[key] = float(v)
    if values["allocation_gb"] == 0:
        raise ValueError("allocation_gb must be more than zero (leave it empty for no limit)")
    return StorageSettings(**values)


def load_settings(cfg: Config) -> StorageSettings:
    """Saved settings over the config's. An unreadable value falls back to the config."""
    base = StorageSettings(
        cfg.archive.storage_limit_gb, cfg.archive.swap_gb, cfg.archive.min_free_gb
    )
    saved = read_json(settings_path(cfg), {})
    try:
        return parse_settings(saved, base) if isinstance(saved, dict) else base
    except ValueError:
        return base


def usage(
    cfg: Config,
    models: list[ManifestModel] | None = None,
    disk_usage: Callable[[str], Any] = shutil.disk_usage,
) -> dict[str, Any]:
    """Where the drive's space goes, in GB. Progress comes from the manager's last state."""
    from offline_model_archive.scan.replace import removal_targets, swap_targets

    if models is None:
        models = load_manifest(cfg.paths.manifest)
    s = load_settings(cfg)
    removing, swapping = removal_targets(cfg), swap_targets(cfg)
    state = read_json(cfg.paths.state, {})
    done = {m["id"]: int(m["done_bytes"]) for m in state.get("models", [])}
    kept = kept_planned = swap_done = swap_committed = remaining = 0
    for m in models:
        have = min(done.get(m.id, 0), m.total_bytes)
        will = have if m.id in removing else m.total_bytes  # a model being replaced stops here
        remaining += will - have
        if m.id in swapping:
            swap_done += have
            swap_committed += will
        else:
            kept += have
            kept_planned += will
    du = disk_usage(str(cfg.paths.root))
    other = max(0, du.used - kept - swap_done)
    return {
        "settings": asdict(s),
        "total_gb": du.total / GB,
        "free_gb": du.free / GB,
        "other_gb": other / GB,
        "kept_gb": kept / GB,
        "kept_planned_gb": kept_planned / GB,
        "remaining_gb": remaining / GB,
        "swap_used_gb": swap_done / GB,
        "swap_committed_gb": swap_committed / GB,
    }


def check_settings(s: StorageSettings, u: Mapping[str, Any]) -> None:
    """ValueError when the amounts cannot all fit on the drive, or cut a running replacement."""
    if s.swap_gb < u["swap_committed_gb"] and s.swap_gb < u["settings"]["swap_gb"]:
        raise ValueError(
            f"a running replacement needs {u['swap_committed_gb']:,.1f} GB of swap space; "
            "wait for it to finish before making swap smaller than that"
        )

    def needed(x: StorageSettings) -> float:
        archive = max(x.allocation_gb or 0, u["kept_planned_gb"])
        return float(archive + x.swap_gb + x.min_free_gb + u["other_gb"])

    archive = max(s.allocation_gb or 0, u["kept_planned_gb"])
    need = needed(s)
    # An overfull drive must not block changes that make things better.
    if need > u["total_gb"] and need >= needed(StorageSettings(**u["settings"])):
        raise ValueError(
            f"these amounts exceed the drive by {need - u['total_gb']:,.1f} GB: "
            f"archive {archive:,.1f} + swap {s.swap_gb:,.1f} + minimum free {s.min_free_gb:,.1f} "
            f"+ other data {u['other_gb']:,.1f} = {need:,.1f} GB of {u['total_gb']:,.1f} GB"
        )


def save_settings(
    cfg: Config,
    changes: Mapping[str, Any],
    disk_usage: Callable[[str], Any] = shutil.disk_usage,
) -> dict[str, Any]:
    """Validate and save changed settings; the manager applies them on its next tick."""
    if not cfg.paths.available():
        raise ValueError("the archive drive is not available")
    with _lock:
        old = load_settings(cfg)
        new = parse_settings(changes, old)
        check_settings(new, usage(cfg, disk_usage=disk_usage))
        write_json_atomic(settings_path(cfg), asdict(new))
    if new != old:
        limit = "no limit" if new.allocation_gb is None else f"{new.allocation_gb:g} GB"
        EventLog(cfg.paths.events).emit(
            "INFO",
            None,
            f"storage settings saved: archive {limit}, swap {new.swap_gb:g} GB, "
            f"minimum free {new.min_free_gb:g} GB",
        )
    return usage(cfg, disk_usage=disk_usage)


def replacement_fit(u: Mapping[str, Any], old_gb: float, download_gb: float) -> dict[str, Any]:
    """Whether a replacement can download while the old model stays on the drive."""

    def no(reason: str) -> dict[str, Any]:
        return {"ok": False, "reason": reason}

    if download_gb <= 0:
        return {"ok": True, "reason": "The replacement is already in the archive."}
    s = u["settings"]
    swap_left = max(0.0, s["swap_gb"] - u["swap_committed_gb"])
    if s["swap_gb"] and download_gb > swap_left:
        busy = (
            f" ({u['swap_committed_gb']:,.1f} GB is in use by another replacement)"
            if u["swap_committed_gb"]
            else ""
        )
        return no(
            f"Needs {download_gb:,.1f} GB of swap space, but {swap_left:,.1f} GB is available{busy}."
        )
    room = u["free_gb"] - u["remaining_gb"] - s["min_free_gb"]
    if download_gb > room:
        return no(
            f"Needs {download_gb:,.1f} GB, but only {max(0.0, room):,.1f} GB is free after queued "
            f"downloads and the {s['min_free_gb']:,.1f} GB minimum."
        )
    after = u["kept_planned_gb"] - old_gb + download_gb
    if s["allocation_gb"] is not None and download_gb > old_gb and after > s["allocation_gb"]:
        return no(
            f"The archive would grow to {after:,.1f} GB, over its {s['allocation_gb']:,.1f} GB allocation."
        )
    where = (
        f"{swap_left:,.1f} GB of swap space" if s["swap_gb"] else f"{room:,.1f} GB of free space"
    )
    return {"ok": True, "reason": f"Fits: {download_gb:,.1f} GB of {where}."}
