"""Runtime components: the software needed to run archived models, downloaded like models.

* ``source = "github"`` - release assets (e.g. llama.cpp builds) with GitHub's published sha256
  digests, plus optionally the tagged source tarball (measured and hashed when the manifest is
  built).
* ``source = "pypi"``   - a Python wheelhouse resolved by pip for several platforms; each wheel's
  URL and sha256 come from pip's installation report.

``assign_requirements`` links every model to the runtime it needs, and marks models whose GGUF
architecture the archived llama.cpp build doesn't support.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Sequence
from typing import Any
from urllib.parse import unquote

import httpx

from offline_model_archive.config import Config, ModelSpec

GITHUB_API = "https://api.github.com/repos/{repo}"
ARCH_URL = "https://raw.githubusercontent.com/{repo}/{tag}/src/llama-arch.cpp"
ARCH_RE = re.compile(r'\{\s*LLM_ARCH_[A-Z0-9_]+,\s*"([^"]+)"\s*\}')

GetJson = Callable[[str], Any]
GetBytes = Callable[[str], bytes]


def _client_get(url: str) -> httpx.Response:
    from offline_model_archive.scan.http import USER_AGENT

    r = httpx.get(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
                  follow_redirects=True, timeout=120)  # fmt: skip
    r.raise_for_status()
    return r


def http_json(url: str) -> Any:
    return _client_get(url).json()


def http_bytes(url: str) -> bytes:
    return _client_get(url).content


def _match(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def resolve_release(spec: ModelSpec, get_json: GetJson = http_json) -> dict[str, Any]:
    """The GitHub release for ``spec.release`` (a tag, or ``latest-build`` = newest b#### build)."""
    base = GITHUB_API.format(repo=spec.repo)
    if spec.release and spec.release != "latest-build":
        rel: dict[str, Any] = get_json(f"{base}/releases/tags/{spec.release}")
        return rel
    for rel in get_json(f"{base}/releases?per_page=20"):
        if re.fullmatch(r"b\d+", rel.get("tag_name", "")) and rel.get("assets"):
            return dict(rel)
    raise LookupError(f"{spec.repo}: no build release with assets found")


def github_files(
    spec: ModelSpec, release: dict[str, Any], get_bytes: GetBytes = http_bytes
) -> list[dict[str, Any]]:
    """File entries (path, size, sha256, url) for the selected release assets and source."""
    tag = release["tag_name"]
    out = []
    for a in release.get("assets", []):
        name = a["name"]
        if (_match(name, spec.include) and not _match(name, spec.exclude)) or _match(
            name, spec.extra
        ):
            digest = (a.get("digest") or "").removeprefix("sha256:") or None
            out.append(
                {
                    "path": name,
                    "size": int(a["size"]),
                    "sha256": digest,
                    "url": a["browser_download_url"],
                }
            )
    if spec.include_source:
        url = f"https://github.com/{spec.repo}/archive/refs/tags/{tag}.tar.gz"
        body = get_bytes(url)  # tag archives are stable; hash once so downloads can be verified
        name = f"{spec.repo.split('/')[-1]}-{tag}-source.tar.gz"
        out.append(
            {
                "path": name,
                "size": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
                "url": url,
            }
        )
    return sorted(out, key=lambda f: f["path"])


def supported_architectures(repo: str, tag: str, get_bytes: GetBytes = http_bytes) -> list[str]:
    """GGUF architecture names a llama.cpp build can load, read from its source at that tag."""
    text = get_bytes(ARCH_URL.format(repo=repo, tag=tag)).decode("utf-8", "replace")
    return sorted(set(ARCH_RE.findall(text)))


def pip_command() -> list[str]:
    """pip for resolution (the running interpreter's, or a pip on PATH if it has none)."""
    probe = subprocess.run(
        [sys.executable, "-m", "pip", "--version"], capture_output=True, check=False
    )
    if probe.returncode == 0:
        return [sys.executable, "-m", "pip"]
    exe = shutil.which("pip3") or shutil.which("pip")
    if not exe:
        raise RuntimeError("pip is needed to resolve the Python wheelhouse")
    return [exe]


def resolve_wheels(
    spec: ModelSpec,
    run: Callable[[Sequence[str]], str] | None = None,
    head_size: Callable[[str], int] | None = None,
) -> list[dict[str, Any]]:
    """Resolve ``spec.requirements`` for each platform with pip; return wheel file entries."""
    run = run or _run_pip_report
    head_size = head_size or _head_size
    wheels: dict[str, dict[str, Any]] = {}
    for group in spec.platforms:
        # One group per target machine; pip takes tags literally, so list compatible tags
        # (e.g. "manylinux_2_28_x86_64,manylinux_2_17_x86_64") in one comma-separated group.
        tags = [t.strip() for t in group.split(",") if t.strip()]
        args = ["install", "--dry-run", "--ignore-installed", "--only-binary=:all:", "--quiet",
                "--python-version", spec.python, "--report", "-"]  # fmt: skip
        for tag in tags:
            args += ["--platform", tag]
        for idx in spec.index_urls:
            args += ["--extra-index-url", idx]
        report = json.loads(run([*args, *spec.requirements]))
        for item in report.get("install", []):
            info = item.get("download_info") or {}
            url = info.get("url", "")
            # Index URLs percent-encode local versions (torch-2.1%2Bcpu); pip needs the real
            # file name (torch-2.1+cpu) to install from a local folder.
            name = unquote(url.rsplit("/", 1)[-1].split("#")[0].split("?")[0])
            sha = ((info.get("archive_info") or {}).get("hashes") or {}).get("sha256")
            if not name.endswith(".whl") or name in wheels:
                continue
            wheels[name] = {"path": name, "url": url, "sha256": sha}
    for w in wheels.values():
        w["size"] = head_size(w["url"])
    return sorted(wheels.values(), key=lambda w: w["path"])


def _run_pip_report(args: Sequence[str]) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run(
            [*pip_command(), *args], capture_output=True, text=True, cwd=tmp, check=False
        )
    if r.returncode != 0:
        raise RuntimeError(f"pip could not resolve the wheelhouse: {r.stderr.strip()[-300:]}")
    return r.stdout


def _head_size(url: str) -> int:
    from offline_model_archive.scan.http import USER_AGENT

    r = httpx.head(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=60)
    r.raise_for_status()
    return int(r.headers.get("Content-Length") or 0)


def runtime_readme(
    spec_name: str,
    kind_source: str,
    files: Sequence[str],
    tag: str | None,
    requirements: Sequence[str],
) -> list[str]:
    """RUN.md body for a runtime component."""
    if kind_source == "pypi":
        return [
            "Offline Python packages (wheels) for converting or serving full-precision checkpoints.",
            "",
            "```",
            "python3 -m venv venv && . venv/bin/activate",
            "pip install --no-index --find-links . -r requirements.txt",
            "```",
            "",
            "Convert a safetensors checkpoint to GGUF with llama.cpp's `convert_hf_to_gguf.py`",
            "(in the llama.cpp source archive), then quantize with `llama-quantize`.",
            "",
            "Requirements: " + ", ".join(f"`{r}`" for r in requirements),
        ]
    builds = [f for f in files if "-bin-" in f]
    return [
        f"{spec_name} {tag or ''}: runs every GGUF model in this archive whose architecture it supports.",
        "",
        "Pick the build for the machine, unpack it, and point it at a model folder's GGUF file:",
        "",
        "| Machine | File |",
        "|---|---|",
        *[f"| {_describe(f)} | `{f}` |" for f in builds],
        "",
        "```",
        "tar -xzf <build>.tar.gz            # Windows: unzip <build>.zip (and the cudart zip for CUDA)",
        "llama-b*/llama-server -m <model.gguf> -c 32768 -ngl 99 --jinja    # local web chat + API",
        'llama-b*/llama-completion -m <model.gguf> -p "Hello" -n 64       # one-shot prompt',
        "```",
        "",
        "GPU builds need the machine's driver (NVIDIA for CUDA; a Vulkan driver for Vulkan).",
        "The `*-source.tar.gz` file builds llama.cpp for anything else: `cmake -B build && cmake --build build -j`.",
    ]


def _describe(name: str) -> str:
    n = name.lower()
    osname = "Windows" if "-win-" in n else "macOS" if "macos" in n else "Linux"
    arch = "ARM64" if "arm64" in n else "x86-64"
    accel = (
        "NVIDIA CUDA"
        if "cuda" in n
        else "Vulkan GPU"
        if "vulkan" in n
        else "Metal"
        if "macos" in n and "arm64" in n
        else "CPU"
    )
    extra = " (CUDA runtime libraries)" if n.startswith("cudart") else ""
    return f"{osname} {arch}, {accel}{extra}"


def assign_requirements(cfg: Config, models: list[Any]) -> None:
    """Fill ``requires`` and mark unsupported architectures, in place (ManifestModel list)."""
    specs = {s.id: s for s in cfg.models}
    runtimes = [m for m in models if m.kind == "runtime"]
    llama = next((r for r in runtimes if r.provides), None)
    wheels = next((r for r in runtimes if r.source == "pypi"), None)
    for m in models:
        if m.kind == "runtime":
            m.requires = []
            continue
        spec = specs.get(m.id)
        if spec and spec.requires:
            m.requires = list(spec.requires)
            continue
        is_gguf = any(f.path.endswith(".gguf") for f in m.files)
        if is_gguf and llama:
            m.requires = [llama.id]
            if m.arch and llama.provides and m.arch not in llama.provides and m.status == "planned":
                m.status = "needs-runtime"
                m.error = f"architecture '{m.arch}' isn't supported by {llama.name}; waiting for a newer runtime"
        elif not is_gguf and wheels and any(f.path.endswith(".safetensors") for f in m.files):
            m.requires = [wheels.id]
        else:
            m.requires = []
        if m.status == "needs-runtime" and llama and (not m.arch or m.arch in llama.provides):
            m.status, m.error = "planned", None
