"""Resolve configured models into a pinned, exact download manifest."""

from __future__ import annotations

import fnmatch
import time
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

from offline_model_archive.config import Config, ModelSpec
from offline_model_archive.events import read_json, write_json_atomic
from offline_model_archive.paths import UnsafePathError, safe_join

WEIGHT_SUFFIXES = (".gguf", ".safetensors", ".bin", ".pt", ".pth", ".onnx", ".mlx", ".npz")


@dataclass(frozen=True)
class FileEntry:
    path: str
    size: int
    sha256: str | None = None  # LFS files
    blob_id: str | None = None  # small git files: sha1 of "blob <size>\0<content>"
    url: str | None = None  # direct download URL (runtime components); None = model repo source

    @property
    def is_weight(self) -> bool:
        return self.path.endswith(WEIGHT_SUFFIXES)


@dataclass
class ManifestModel:
    id: str
    name: str
    tier: str
    tier_label: str
    repo: str
    min_hw: str = ""
    score: float | None = None
    plot_gb: float | None = None
    revision: str | None = None
    gated: bool = False
    license: str | None = None
    status: str = "planned"  # planned | needs-review
    error: str | None = None
    upstream: str | None = None  # the original model repo this build derives from
    origin: str = "config"  # config | scan
    provenance: dict[str, Any] = field(default_factory=dict)  # where score/size/weights came from
    kind: str = "model"  # model | runtime
    source: str = "huggingface"
    arch: str | None = None  # GGUF architecture (models)
    provides: list[str] = field(default_factory=list)  # architectures a runtime can run
    requires: list[str] = field(default_factory=list)  # runtime ids this model needs
    vram_gb: float | None = None  # config override of the VRAM estimate
    files: list[FileEntry] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["total_bytes"] = self.total_bytes
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> ManifestModel:
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d and k != "files"}
        files = [
            FileEntry(
                path=f["path"],
                size=int(f["size"]),
                sha256=f.get("sha256"),
                blob_id=f.get("blob_id"),
                url=f.get("url"),
            )
            for f in d.get("files", [])
        ]
        return cls(**known, files=files)


class RepoFile(Protocol):
    path: str
    size: int | None


def _matches(path: str, patterns: Iterable[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(name, p) for p in patterns)


def select_files(tree: Iterable[Any], spec: ModelSpec, docs: Iterable[str]) -> list[FileEntry]:
    """Pick files from a repo listing: (include and not exclude) or extra or docs.

    Paths that could escape the model folder are rejected outright.
    """
    docs = tuple(docs)
    chosen: list[FileEntry] = []
    for f in tree:
        size = getattr(f, "size", None)
        if size is None:  # folders
            continue
        p = str(f.path)
        selected = (
            (_matches(p, spec.include) and not _matches(p, spec.exclude))
            or _matches(p, spec.extra)
            or _matches(p, docs)
        )
        if not selected:
            continue
        try:
            safe_join(Path("/archive"), p)
        except UnsafePathError as e:
            raise UnsafePathError(f"{spec.repo}: {e}") from e
        lfs = getattr(f, "lfs", None)
        sha = getattr(lfs, "sha256", None) if lfs is not None else None
        chosen.append(
            FileEntry(path=p, size=int(size), sha256=sha, blob_id=getattr(f, "blob_id", None))
        )
    return sorted(chosen, key=lambda e: (e.size, e.path))


class HubApi(Protocol):
    def model_info(self, repo_id: str, revision: str | None = ...) -> Any: ...

    def list_repo_tree(self, repo_id: str, **kwargs: Any) -> Iterable[Any]: ...


def resolve_model(api: HubApi, spec: ModelSpec, config: Config) -> ManifestModel:
    entry = ManifestModel(
        id=spec.id,
        name=spec.name,
        tier=spec.tier,
        tier_label=config.tiers[spec.tier],
        repo=spec.repo,
        min_hw=spec.min_hw,
        score=spec.score,
        plot_gb=spec.plot_gb,
        status="needs-review",
        upstream=spec.upstream,
        origin=spec.origin,
        provenance=dict(spec.provenance or {}),
        kind=spec.kind,
        source=spec.source,
        vram_gb=spec.vram_gb,
    )
    if spec.source != "huggingface":
        return resolve_runtime(spec, entry)
    try:
        info = api.model_info(spec.repo, revision=spec.revision)
        entry.revision = info.sha
        entry.gated = bool(getattr(info, "gated", False))
        card = getattr(info, "card_data", None) or {}
        entry.license = (
            card.get("license") if hasattr(card, "get") else None
        ) or "see LICENSE/README"
        if not entry.upstream:
            base = card.get("base_model") if hasattr(card, "get") else None
            if isinstance(base, list):
                base = base[0] if base else None
            entry.upstream = (
                str(base) if base else (None if "gguf" in spec.repo.lower() else spec.repo)
            )
        gguf = getattr(info, "gguf", None)
        arch = (
            gguf.get("architecture")
            if isinstance(gguf, dict)
            else getattr(gguf, "architecture", None)
        )
        entry.arch = str(arch) if arch else None
        tree = api.list_repo_tree(spec.repo, recursive=True, revision=info.sha, expand=True)
        entry.files = select_files(tree, spec, config.archive.docs)
        entry.provenance.setdefault(
            "size",
            {"source": "Hugging Face API", "url": f"https://huggingface.co/{spec.repo}/tree/{info.sha}",
             "bytes": sum(f.size for f in entry.files)},
        )  # fmt: skip
        if spec.score is not None:
            entry.provenance.setdefault(
                "score",
                {"value": spec.score, "metric": config.score_label, "source": "config file"},
            )
        entry.provenance.setdefault("weights", list(config.archive.mirrors))
    except UnsafePathError as e:
        entry.error = str(e)
        return entry
    except Exception as e:  # network or hub errors: surface them on the dashboard, keep going
        entry.error = f"{type(e).__name__}: {str(e)[:200]}"
        return entry
    if any(f.is_weight for f in entry.files):
        entry.status = "planned"
    else:
        entry.error = "no weight files matched the include patterns"
    return entry


def resolve_runtime(spec: ModelSpec, entry: ManifestModel) -> ManifestModel:
    """Resolve a GitHub-release or PyPI-wheelhouse runtime component into pinned files."""
    from offline_model_archive import runtimes

    try:
        if spec.source == "github":
            release = runtimes.resolve_release(spec)
            entry.revision = release["tag_name"]
            raw = runtimes.github_files(spec, release)
            entry.license = "see the project's LICENSE (in the source archive)"
            entry.provides = runtimes.supported_architectures(spec.repo, entry.revision)
            page = (
                release.get("html_url")
                or f"https://github.com/{spec.repo}/releases/tag/{entry.revision}"
            )
            entry.provenance.setdefault("size", {"source": "GitHub releases API", "url": page,
                                                 "bytes": sum(int(f["size"]) for f in raw)})  # fmt: skip
        else:
            raw = runtimes.resolve_wheels(spec)
            entry.revision = "pip-" + time.strftime("%Y%m%d")
            entry.license = "per package (see each wheel's metadata)"
            entry.provenance.setdefault("size", {"source": "PyPI / package indexes via pip report",
                                                 "bytes": sum(int(f["size"]) for f in raw)})  # fmt: skip
            entry.provenance["requirements"] = list(spec.requirements)
        entry.provenance.setdefault("weights", [spec.source])
        files = []
        for f in raw:
            safe_join(Path("/archive"), f["path"])
            files.append(
                FileEntry(path=f["path"], size=int(f["size"]), sha256=f.get("sha256"), url=f["url"])
            )
        entry.files = files
    except UnsafePathError as e:
        entry.error = str(e)
        return entry
    except Exception as e:  # network, GitHub or pip errors: surface them, keep going
        entry.error = f"{type(e).__name__}: {str(e)[:200]}"
        return entry
    if entry.files:
        entry.status = "planned"
    else:
        entry.error = "no release assets or wheels matched"
    return entry


def load_manifest(path: Path) -> list[ManifestModel]:
    data = read_json(path, {})
    return [ManifestModel.from_dict(m) for m in data.get("models", [])]


def save_manifest(path: Path, models: list[ManifestModel]) -> None:
    write_json_atomic(
        path,
        {"built": time.strftime("%Y-%m-%dT%H:%M:%S"), "models": [m.to_dict() for m in models]},
    )


def build_manifest(
    config: Config, api: HubApi | None = None, only: set[str] | None = None
) -> list[ManifestModel]:
    """Resolve every configured model (or just ``only``), reusing earlier entries for the rest."""
    if api is None:
        from huggingface_hub import HfApi

        api = cast(HubApi, HfApi())
    from offline_model_archive.scan.store import effective_models

    old = {m.id: m for m in load_manifest(config.paths.manifest)}
    out: list[ManifestModel] = []
    for spec in effective_models(config):
        if only and spec.id not in only and spec.id in old:
            out.append(old[spec.id])
        else:
            out.append(resolve_model(api, spec, config))
    from offline_model_archive.runtimes import assign_requirements

    assign_requirements(config, out)
    return out
