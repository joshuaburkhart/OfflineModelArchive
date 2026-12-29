"""Find a downloadable build of a model and measure it, with cross-checks from other sources.

* Hugging Face API   - authoritative: the upstream repo, or a GGUF build by a trusted publisher
                       (found through Hugging Face's ``base_model:quantized:<repo>`` links)
* ModelScope API     - corroborates sizes and shows whether a mirror copy exists
* Ollama registry    - corroborates the size when a model has an Ollama tag (``ollama = "x:y"``)
"""

from __future__ import annotations

import fnmatch
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from offline_model_archive.scan.http import Fetcher

QUANT_RE = re.compile(
    r"(UD-)?(IQ\d_[A-Z0-9]+(?:_[A-Z]+)?|Q\d_K_[A-Z]+|Q\d_K|Q\d_\d|Q\d_[A-Z]+|MXFP4(?:_MOE)?|NVFP4|BF16|F16)",
    re.I,
)
SKIP_DIRS = ("MTP/", "mtp/", "engram/", "dspark/", "draft/")
MODELSCOPE_FILES = "https://www.modelscope.cn/api/v1/models/{repo}/repo/files?Recursive=true"
OLLAMA_MANIFEST = "https://registry.ollama.ai/v2/library/{name}/manifests/{tag}"


class HubApi(Protocol):
    def list_models(self, **kwargs: Any) -> Iterable[Any]: ...

    def model_info(self, repo_id: str, **kwargs: Any) -> Any: ...

    def list_repo_tree(self, repo_id: str, **kwargs: Any) -> Iterable[Any]: ...


@dataclass
class Build:
    repo: str
    revision: str
    quant: str
    include: list[str]
    extra: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    size_bytes: int = 0
    files: int = 0
    license: str | None = None
    gated: bool = False
    arch: str | None = None  # GGUF architecture reported by Hugging Face
    checks: list[dict[str, Any]] = field(default_factory=list)  # corroborating size sources

    @property
    def gb(self) -> float:
        return self.size_bytes / 1e9

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def quant_tag(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    m = QUANT_RE.search(name)
    return m.group(0).upper().replace("UD-", "UD-") if m else None


def gguf_groups(tree: Iterable[Any]) -> dict[str, list[tuple[str, int]]]:
    """Main-weight GGUF files grouped by quantization tag (shards together)."""
    groups: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for f in tree:
        size = getattr(f, "size", None)
        path = str(getattr(f, "path", ""))
        if (
            size is None
            or not path.endswith(".gguf")
            or "mmproj" in path.lower()
            or path.startswith(SKIP_DIRS)
        ):
            continue
        tag = quant_tag(path)
        if tag:
            groups[tag].append((path, int(size)))
    return groups


def projector(tree: Iterable[Any]) -> tuple[str, int] | None:
    files = {
        str(f.path): int(f.size)
        for f in tree
        if getattr(f, "size", None) and "mmproj" in str(f.path).lower()
    }
    for pref in ("F16", "BF16", "Q8_0"):
        for p, s in files.items():
            if p.rsplit("/", 1)[-1].upper().endswith(f"-{pref}.GGUF") or p.upper().endswith(
                f"{pref}.GGUF"
            ):
                return p, s
    return next(iter(files.items()), None)


def pick_quant(groups: dict[str, list[tuple[str, int]]], preferences: Sequence[str]) -> str | None:
    upper = {k.upper(): k for k in groups}
    for pref in preferences:
        if pref.upper() in upper:
            return upper[pref.upper()]
    return None


def _card_license(info: Any) -> str | None:
    card = getattr(info, "card_data", None) or {}
    return (card.get("license") if hasattr(card, "get") else None) or None


def _gguf_arch(info: Any) -> str | None:
    gguf = getattr(info, "gguf", None)
    arch = (
        gguf.get("architecture") if isinstance(gguf, dict) else getattr(gguf, "architecture", None)
    )
    return str(arch) if arch else None


def build_from_repo(hub: HubApi, repo: str, preferences: Sequence[str]) -> Build | None:
    info = hub.model_info(repo)
    tree = [
        f
        for f in hub.list_repo_tree(repo, recursive=True, revision=info.sha)
        if getattr(f, "size", None) is not None
    ]
    groups = gguf_groups(tree)
    tag = pick_quant(groups, preferences)
    if tag is None:
        return None
    files = groups[tag]
    proj = projector(tree)
    build = Build(
        repo=repo,
        revision=info.sha,
        quant=tag,
        include=[f"*{tag}*.gguf"],
        exclude=["*mmproj*", *SKIP_DIRS_GLOBS],
        extra=[proj[0]] if proj else [],
        size_bytes=sum(s for _, s in files) + (proj[1] if proj else 0),
        files=len(files) + (1 if proj else 0),
        license=_card_license(info),
        gated=bool(getattr(info, "gated", False)),
        arch=_gguf_arch(info),
    )
    # Do not let a broader tag (e.g. Q4_K) also catch UD-/other variants sharing the substring.
    others = [t for t in groups if t != tag and tag in t]
    build.exclude += [f"*{t}*" for t in others]
    return build


SKIP_DIRS_GLOBS = [d + "*" for d in SKIP_DIRS]


def original_build(hub: HubApi, repo: str) -> Build | None:
    """Fallback when no GGUF build exists: the upstream safetensors checkpoint."""
    info = hub.model_info(repo)
    tree = [
        f
        for f in hub.list_repo_tree(repo, recursive=True, revision=info.sha)
        if getattr(f, "size", None) is not None
    ]
    weights = [f for f in tree if str(f.path).endswith(".safetensors")]
    if not weights:
        return None
    extras = [
        f
        for f in tree
        if fnmatch.fnmatch(str(f.path).rsplit("/", 1)[-1], "*.json") or "tokenizer" in str(f.path)
    ]
    return Build(
        repo=repo, revision=info.sha, quant="original (safetensors)",
        include=["*.safetensors", "*.json", "*tokenizer*", "*.jinja", "*.txt"],
        size_bytes=sum(int(f.size) for f in weights + extras), files=len(weights) + len(extras),
        license=_card_license(info), gated=bool(getattr(info, "gated", False)),
    )  # fmt: skip


def find_build(
    hub: HubApi,
    upstream: str,
    publishers: Sequence[str],
    preferences: Sequence[str],
    allow_original: bool = True,
) -> tuple[Build | None, list[str]]:
    """Best build for ``upstream``: the official repo if it ships GGUF, then trusted publishers.

    Returns the build and a log of what was checked (shown in the scan report).
    """
    log: list[str] = []
    candidates: list[str] = [upstream]
    org, name = upstream.split("/", 1)
    candidates.append(f"{org}/{name}-GGUF")
    for pub in publishers:
        try:
            found = [
                m.id
                for m in hub.list_models(
                    author=pub, filter=f"base_model:quantized:{upstream}", limit=10
                )
            ]
        except Exception as e:  # listing failures shouldn't hide other publishers
            log.append(f"{pub}: listing failed ({type(e).__name__})")
            continue
        gguf = [r for r in found if "gguf" in r.lower()] or found
        candidates += gguf[:2]
    seen: set[str] = set()
    for repo in candidates:
        if repo in seen:
            continue
        seen.add(repo)
        try:
            b = build_from_repo(hub, repo, preferences)
        except Exception as e:
            log.append(f"{repo}: {type(e).__name__}")
            continue
        if b:
            log.append(f"{repo}: chose {b.quant} ({b.gb:.1f} GB)")
            return b, log
        log.append(f"{repo}: no preferred GGUF quant")
    if allow_original:
        try:
            b = original_build(hub, upstream)
            if b:
                log.append(f"{upstream}: using original checkpoint ({b.gb:.1f} GB)")
                return b, log
        except Exception as e:
            log.append(f"{upstream}: {type(e).__name__}")
    return None, log


def _matches(path: str, patterns: Sequence[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(name, p) for p in patterns)


def check_modelscope(f: Fetcher, build: Build) -> dict[str, Any]:
    """Look up the same files on ModelScope; record the size it reports and whether it matches."""
    url = MODELSCOPE_FILES.format(repo=build.repo)
    check: dict[str, Any] = {
        "source": "ModelScope",
        "url": f"https://www.modelscope.cn/models/{build.repo}",
    }
    try:
        data, _, _ = f.get_json(url)
    except Exception as e:
        return {**check, "available": False, "error": type(e).__name__}
    files = (data.get("Data") or {}).get("Files") or []
    if data.get("Code") not in (200, "200", None) or not files:
        return {**check, "available": False}
    total = 0
    for item in files:
        path = str(item.get("Path") or "")
        selected = (
            _matches(path, build.include) and not _matches(path, build.exclude)
        ) or _matches(path, build.extra)
        if selected and item.get("Type", "blob") != "tree":
            total += int(item.get("Size") or 0)
    return {
        **check,
        "available": total > 0,
        "size_bytes": total,
        "matches": total == build.size_bytes,
    }


def check_ollama(f: Fetcher, tag: str) -> dict[str, Any]:
    """Size of an Ollama library tag (weights + projector layers) from the public registry."""
    name, _, version = tag.partition(":")
    url = OLLAMA_MANIFEST.format(name=name, tag=version or "latest")
    check: dict[str, Any] = {
        "source": "Ollama registry",
        "url": f"https://ollama.com/library/{tag}",
    }
    try:
        data, _, _ = f.get_json(
            url, {"Accept": "application/vnd.docker.distribution.manifest.v2+json"}
        )
    except Exception as e:
        return {**check, "available": False, "error": type(e).__name__}
    layers = data.get("layers") or []
    size = sum(
        int(layer.get("size") or 0)
        for layer in layers
        if str(layer.get("mediaType", "")).endswith((".model", ".projector"))
    )
    return {**check, "available": size > 0, "size_bytes": size}
