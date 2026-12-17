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
    upstream: str | None = None  # original (non-quantized) repo, e.g. "Qwen/Qwen3.8-27B"
    ollama: str | None = None  # optional Ollama tag used to cross-check the size, e.g. "qwen3.5:2b"
    origin: str = "config"  # config | scan
    provenance: Mapping[str, Any] | None = None
    kind: str = "model"  # model | runtime
    source: str = "huggingface"  # huggingface | github | pypi
    release: str | None = None  # github: a tag, or "latest-build"
    include_source: bool = False  # github: also archive the tagged source tarball
    requirements: tuple[str, ...] = ()  # pypi: requirement specifiers
    platforms: tuple[str, ...] = ()  # pypi: wheel platform tags
    python: str = "3.10"  # pypi: target Python version
    index_urls: tuple[str, ...] = ()  # pypi: extra package indexes
    requires: tuple[str, ...] = ()  # override automatic runtime requirements
    vram_gb: float | None = None  # override the VRAM estimate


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
    storage_limit_gb: float | None = None  # pause the queue when the archive reaches this size
    swap_gb: float = 0.0  # reserved for replacements while the old model is still there


RUNTIME_TIER = "runtimes"
SOURCES = ("huggingface", "github", "pypi")

DEFAULT_QUANTS = (
    "UD-Q4_K_XL",
    "Q4_K_M",
    "MXFP4_MOE",
    "MXFP4",
    "UD-Q3_K_XL",
    "Q4_0",
    "IQ4_XS",
    "Q8_0",
)
DEFAULT_PUBLISHERS = ("unsloth", "ggml-org", "bartowski", "lmstudio-community")
KNOWN_SCAN_SOURCES = ("openrouter", "artificial_analysis", "epoch", "epoch_eci", "lmarena")


@dataclass(frozen=True)
class ScanSettings:
    """Automatic discovery of new models that improve the score-per-GB frontier."""

    enabled: bool = True
    interval_hours: float = 24
    metric: str = "aa_intelligence_index"  # aa_intelligence_index | epoch_eci | lmarena_text_elo
    auto_add: bool = True
    max_model_gb: float = 400.0
    budget_gb: float | None = None  # cap on the whole archive; None = limited by free space only
    min_score: float | None = None
    quant_preference: tuple[str, ...] = DEFAULT_QUANTS
    publishers: tuple[str, ...] = DEFAULT_PUBLISHERS
    licenses: tuple[str, ...] = ()  # allowed licenses; empty = any
    allow_original: bool = False  # fall back to full safetensors checkpoints when no GGUF exists
    sources: tuple[str, ...] = KNOWN_SCAN_SOURCES
    tier_max_gb: Mapping[str, float] = field(
        default_factory=dict
    )  # tier id -> largest size placed there
    max_lookups: int = 40  # repo lookups per scan (politeness)
    aa_api_key_env: str = "ARTIFICIAL_ANALYSIS_API_KEY"
    aa_api_key_file: Path | None = None

    def aa_api_key(self) -> str | None:
        key = os.environ.get(self.aa_api_key_env)
        if not key and self.aa_api_key_file and self.aa_api_key_file.is_file():
            key = self.aa_api_key_file.read_text().strip()
        return key or None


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
    scan: ScanSettings = field(default_factory=ScanSettings)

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
            storage_limit_gb=_num(arch.get("storage_limit_gb"), "archive.storage_limit_gb"),
            swap_gb=float(arch.get("swap_gb", 0)),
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
    tiers.setdefault(RUNTIME_TIER, "Runtimes · software needed to run the models")
    for tier_id in tiers:
        if not ID_RE.match(tier_id):
            raise ConfigError(
                f"tier id {tier_id!r}: use lowercase letters, digits, '.', '_' or '-'"
            )

    models: list[ModelSpec] = []
    seen: set[str] = set()
    for i, raw in enumerate(data.get("models", [])):
        where = f"models[{i}]"
        kind = str(raw.get("kind", "model"))
        src = str(raw.get("source", "huggingface"))
        if kind not in ("model", "runtime"):
            raise ConfigError(f"{where}: kind must be 'model' or 'runtime'")
        if src not in SOURCES:
            raise ConfigError(f"{where}: source must be one of {SOURCES}")
        if kind == "runtime":
            raw = {"tier": RUNTIME_TIER, **raw}
        required = ["id", "name", "tier"] + ([] if src == "pypi" else ["repo", "include"])
        for key in required:
            if key not in raw:
                raise ConfigError(f"{where}: missing required key {key!r}")
        if src == "pypi" and not raw.get("requirements"):
            raise ConfigError(f"{where}: a pypi runtime needs `requirements`")
        mid = str(raw["id"])
        where = f"model {mid!r}"
        if not ID_RE.match(mid):
            raise ConfigError(f"{where}: id must be lowercase letters, digits, '.', '_' or '-'")
        if mid in seen:
            raise ConfigError(f"{where}: duplicate id")
        seen.add(mid)
        if raw["tier"] not in tiers:
            raise ConfigError(f"{where}: tier {raw['tier']!r} is not defined in [tiers]")
        if src != "pypi" and not re.match(r"^[\w.-]+/[\w.-]+$", str(raw["repo"])):
            raise ConfigError(f"{where}: repo must look like 'owner/name'")
        include = _strs(raw.get("include", ["*.whl"]), f"{where}.include")
        if not include:
            raise ConfigError(f"{where}: include must list at least one pattern")
        models.append(
            ModelSpec(
                id=mid,
                name=str(raw["name"]),
                tier=str(raw["tier"]),
                repo=str(raw.get("repo", "pypi")),
                include=include,
                exclude=_strs(raw.get("exclude"), f"{where}.exclude"),
                extra=_strs(raw.get("extra"), f"{where}.extra"),
                min_hw=str(raw.get("min_hw", "")),
                score=_num(raw.get("score"), f"{where}.score"),
                plot_gb=_num(raw.get("plot_gb"), f"{where}.plot_gb"),
                revision=str(raw["revision"]) if raw.get("revision") else None,
                upstream=str(raw["upstream"]) if raw.get("upstream") else None,
                ollama=str(raw["ollama"]) if raw.get("ollama") else None,
                kind=kind,
                source=src,
                release=str(raw["release"]) if raw.get("release") else None,
                include_source=bool(raw.get("include_source", False)),
                requirements=_strs(raw.get("requirements"), f"{where}.requirements"),
                platforms=_strs(
                    raw.get("platforms", ["manylinux_2_28_x86_64"]), f"{where}.platforms"
                ),
                python=str(raw.get("python", "3.10")),
                index_urls=_strs(raw.get("index_urls"), f"{where}.index_urls"),
                requires=_strs(raw.get("requires"), f"{where}.requires"),
                vram_gb=_num(raw.get("vram_gb"), f"{where}.vram_gb"),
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

    scan = parse_scan(data.get("scan", {}), tiers, source)

    return Config(
        archive=settings,
        dashboard=dashboard,
        tiers=tiers,
        models=tuple(models),
        reference=tuple(reference),
        score_label=str(data.get("score_label", "Score")),
        source=source,
        scan=scan,
    )


def parse_scan(
    raw: Mapping[str, Any], tiers: Mapping[str, str], source: Path | None
) -> ScanSettings:
    if not isinstance(raw, Mapping):
        raise ConfigError("[scan] must be a table")
    metric = str(raw.get("metric", "aa_intelligence_index"))
    if metric not in ("aa_intelligence_index", "epoch_eci", "lmarena_text_elo"):
        raise ConfigError(f"scan.metric: unknown metric {metric!r}")
    sources = _strs(raw.get("sources", list(KNOWN_SCAN_SOURCES)), "scan.sources")
    for s in sources:
        if s not in KNOWN_SCAN_SOURCES:
            raise ConfigError(f"scan.sources: unknown source {s!r} (known: {KNOWN_SCAN_SOURCES})")
    tier_max = raw.get("tier_max_gb", {})
    if not isinstance(tier_max, Mapping):
        raise ConfigError("scan.tier_max_gb must map tier ids to sizes in GB")
    for t in tier_max:
        if t not in tiers:
            raise ConfigError(f"scan.tier_max_gb: tier {t!r} is not defined in [tiers]")
    key_file = raw.get("aa_api_key_file")
    key_path = Path(str(key_file)).expanduser() if key_file else None
    if key_path and not key_path.is_absolute() and source:
        key_path = source.parent / key_path
    try:
        return ScanSettings(
            enabled=bool(raw.get("enabled", True)),
            interval_hours=float(raw.get("interval_hours", 24)),
            metric=metric,
            auto_add=bool(raw.get("auto_add", True)),
            max_model_gb=float(raw.get("max_model_gb", 400)),
            budget_gb=_num(raw.get("budget_gb"), "scan.budget_gb"),
            min_score=_num(raw.get("min_score"), "scan.min_score"),
            quant_preference=_strs(
                raw.get("quant_preference", list(DEFAULT_QUANTS)), "scan.quant_preference"
            ),
            publishers=_strs(raw.get("publishers", list(DEFAULT_PUBLISHERS)), "scan.publishers"),
            licenses=tuple(s.lower() for s in _strs(raw.get("licenses", []), "scan.licenses")),
            allow_original=bool(raw.get("allow_original", False)),
            sources=sources,
            tier_max_gb={str(k): float(v) for k, v in tier_max.items()},
            max_lookups=int(raw.get("max_lookups", 40)),
            aa_api_key_env=str(raw.get("aa_api_key_env", "ARTIFICIAL_ANALYSIS_API_KEY")),
            aa_api_key_file=key_path,
        )
    except (TypeError, ValueError) as e:
        raise ConfigError(f"[scan]: {e}") from e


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
