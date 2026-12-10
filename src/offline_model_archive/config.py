"""Load and validate the TOML configuration."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised on Python 3.10 only
    import tomli as tomllib

from offline_model_archive.paths import ArchivePaths

KNOWN_MIRRORS = ("huggingface", "modelscope")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
DEFAULT_DOCS = ("README.md", "LICENSE*", "LICENCE*", "NOTICE*", "USE_POLICY*")


class ConfigError(ValueError):
    """The configuration file is missing or invalid."""


def default_config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "offline-model-archive" / "oma.toml"


def find_config(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the config file: --config, then $OMA_CONFIG, ./oma.toml, then the user default."""
    candidates: list[Path] = []
    if explicit:
        return Path(explicit).expanduser()
    if os.environ.get("OMA_CONFIG"):
        candidates.append(Path(os.environ["OMA_CONFIG"]).expanduser())
    candidates += [Path.cwd() / "oma.toml", default_config_path()]
    for c in candidates:
        if c.is_file():
            return c
    raise ConfigError(
        "no config found. Run `oma init --root /path/to/archive` or pass --config "
        f"(looked in: {', '.join(str(c) for c in candidates)})"
    )


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    tier: str
    repo: str
    include: tuple[str, ...]
    exclude: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()
    min_hw: str = ""
    score: float | None = None
    plot_gb: float | None = None
    revision: str | None = None


@dataclass(frozen=True)
class ReferenceModel:
    name: str
    score: float
    size_gb: float


@dataclass(frozen=True)
class ArchiveSettings:
    root: Path
    min_free_gb: float = 500.0
    file_workers: int = 4
    stall_seconds: int = 300
    slow_bytes_per_second: int = 50 * 1024
    max_failures: int = 6
    backoff_seconds: tuple[int, ...] = (60, 120, 300, 900, 1800)
    mirrors: tuple[str, ...] = KNOWN_MIRRORS
    docs: tuple[str, ...] = DEFAULT_DOCS


@dataclass(frozen=True)
class DashboardSettings:
    host: str = "127.0.0.1"
    port: int = 8765


@dataclass(frozen=True)
class Config:
    archive: ArchiveSettings
    dashboard: DashboardSettings = field(default_factory=DashboardSettings)
    tiers: Mapping[str, str] = field(default_factory=dict)
    models: tuple[ModelSpec, ...] = ()
    reference: tuple[ReferenceModel, ...] = ()
    score_label: str = "Score"
    source: Path | None = None

    @property
    def paths(self) -> ArchivePaths:
        return ArchivePaths(self.archive.root)

    def model(self, model_id: str) -> ModelSpec:
        for m in self.models:
            if m.id == model_id:
                return m
        raise KeyError(model_id)


def _strs(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(value)
    raise ConfigError(f"{where}: expected a string or list of strings")


def _num(value: Any, where: str, *, allow_none: bool = True) -> float | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}: expected a number")
    return float(value)


def parse_config(data: Mapping[str, Any], source: Path | None = None) -> Config:
    """Validate a parsed TOML document and build a :class:`Config`."""
    arch = data.get("archive")
    if not isinstance(arch, Mapping) or "root" not in arch:
        raise ConfigError('[archive] section with `root = "/path/to/archive"` is required')
    root = Path(str(arch["root"])).expanduser()
    if not root.is_absolute():
        base = source.parent if source else Path.cwd()
        root = (base / root).resolve()
    mirrors = _strs(arch.get("mirrors", list(KNOWN_MIRRORS)), "archive.mirrors")
    for mirror in mirrors:
        if mirror not in KNOWN_MIRRORS:
            raise ConfigError(
                f"archive.mirrors: unknown mirror {mirror!r} (known: {KNOWN_MIRRORS})"
            )
    if "huggingface" not in mirrors:
        raise ConfigError("archive.mirrors must include 'huggingface' (it pins revisions)")
    try:
        settings = ArchiveSettings(
            root=root,
            min_free_gb=float(arch.get("min_free_gb", 500)),
            file_workers=int(arch.get("file_workers", 4)),
            stall_seconds=int(arch.get("stall_seconds", 300)),
            slow_bytes_per_second=int(arch.get("slow_bytes_per_second", 50 * 1024)),
            max_failures=int(arch.get("max_failures", 6)),
            backoff_seconds=tuple(
                int(x) for x in arch.get("backoff_seconds", [60, 120, 300, 900, 1800])
            ),
            mirrors=mirrors,
            docs=_strs(arch.get("docs", list(DEFAULT_DOCS)), "archive.docs"),
        )
    except (TypeError, ValueError) as e:
        raise ConfigError(f"[archive]: {e}") from e
    if settings.file_workers < 1 or settings.stall_seconds < 10 or not settings.backoff_seconds:
        raise ConfigError(
            "[archive]: file_workers >= 1, stall_seconds >= 10, backoff_seconds non-empty"
        )

    dash = data.get("dashboard", {})
    dashboard = DashboardSettings(
        host=str(dash.get("host", "127.0.0.1")), port=int(dash.get("port", 8765))
    )

    tiers_raw = data.get("tiers", {})
    if not isinstance(tiers_raw, Mapping) or not tiers_raw:
        raise ConfigError('[tiers] must map tier ids to labels, e.g. t0-edge = "Edge / CPU"')
    tiers = {str(k): str(v) for k, v in tiers_raw.items()}
    for tier_id in tiers:
        if not ID_RE.match(tier_id):
            raise ConfigError(
                f"tier id {tier_id!r}: use lowercase letters, digits, '.', '_' or '-'"
            )

    models: list[ModelSpec] = []
    seen: set[str] = set()
    for i, raw in enumerate(data.get("models", [])):
        where = f"models[{i}]"
        for key in ("id", "name", "tier", "repo", "include"):
            if key not in raw:
                raise ConfigError(f"{where}: missing required key {key!r}")
        mid = str(raw["id"])
        where = f"model {mid!r}"
        if not ID_RE.match(mid):
            raise ConfigError(f"{where}: id must be lowercase letters, digits, '.', '_' or '-'")
        if mid in seen:
            raise ConfigError(f"{where}: duplicate id")
        seen.add(mid)
        if raw["tier"] not in tiers:
            raise ConfigError(f"{where}: tier {raw['tier']!r} is not defined in [tiers]")
        if not re.match(r"^[\w.-]+/[\w.-]+$", str(raw["repo"])):
            raise ConfigError(f"{where}: repo must look like 'owner/name'")
        include = _strs(raw["include"], f"{where}.include")
        if not include:
            raise ConfigError(f"{where}: include must list at least one pattern")
        models.append(
            ModelSpec(
                id=mid,
                name=str(raw["name"]),
                tier=str(raw["tier"]),
                repo=str(raw["repo"]),
                include=include,
                exclude=_strs(raw.get("exclude"), f"{where}.exclude"),
                extra=_strs(raw.get("extra"), f"{where}.extra"),
                min_hw=str(raw.get("min_hw", "")),
                score=_num(raw.get("score"), f"{where}.score"),
                plot_gb=_num(raw.get("plot_gb"), f"{where}.plot_gb"),
                revision=str(raw["revision"]) if raw.get("revision") else None,
            )
        )
    if not models:
        raise ConfigError("add at least one [[models]] entry")

    reference = []
    for i, raw in enumerate(data.get("reference", [])):
        try:
            reference.append(
                ReferenceModel(str(raw["name"]), float(raw["score"]), float(raw["size_gb"]))
            )
        except (KeyError, TypeError, ValueError) as e:
            raise ConfigError(f"reference[{i}]: needs name, score and size_gb ({e})") from e

    return Config(
        archive=settings,
        dashboard=dashboard,
        tiers=tiers,
        models=tuple(models),
        reference=tuple(reference),
        score_label=str(data.get("score_label", "Score")),
        source=source,
    )


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    p = find_config(path)
    try:
        with p.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError as e:
        raise ConfigError(f"config file not found: {p}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{p}: invalid TOML: {e}") from e
    return parse_config(data, source=p)
