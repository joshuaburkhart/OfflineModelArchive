import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeHub, make_config
from test_manager import PLENTY, run_until

from offline_model_archive.config import ConfigError, ModelSpec, parse_config
from offline_model_archive.manager import Manager
from offline_model_archive.manifest import FileEntry, ManifestModel, save_manifest
from offline_model_archive.runtimes import (
    assign_requirements,
    github_files,
    resolve_release,
    resolve_wheels,
    supported_architectures,
)

LLAMA = ModelSpec(
    id="llama.cpp-b1", name="llama.cpp", tier="runtimes", repo="ggml-org/llama.cpp",
    include=("*bin-ubuntu-x64.tar.gz", "*bin-macos-arm64*"), exclude=("*cuda*",),
    kind="runtime", source="github", release="b1", include_source=True,
)  # fmt: skip

RELEASE = {
    "tag_name": "b1",
    "html_url": "https://github.com/ggml-org/llama.cpp/releases/tag/b1",
    "assets": [
        {"name": "llama-b1-bin-ubuntu-x64.tar.gz", "size": 10, "digest": "sha256:" + "a" * 64, "browser_download_url": "https://x/1"},
        {"name": "llama-b1-bin-ubuntu-cuda-x64.tar.gz", "size": 99, "digest": "sha256:" + "b" * 64, "browser_download_url": "https://x/2"},
        {"name": "llama-b1-bin-macos-arm64.tar.gz", "size": 7, "digest": None, "browser_download_url": "https://x/3"},
        {"name": "llama-b1-bin-win-cpu-x64.zip", "size": 5, "digest": "sha256:" + "c" * 64, "browser_download_url": "https://x/4"},
    ],
}  # fmt: skip


def test_github_assets_selected_with_digests_and_source() -> None:
    files = github_files(LLAMA, RELEASE, get_bytes=lambda url: b"source-bytes")
    by = {f["path"]: f for f in files}
    assert set(by) == {
        "llama-b1-bin-ubuntu-x64.tar.gz",
        "llama-b1-bin-macos-arm64.tar.gz",
        "llama.cpp-b1-source.tar.gz",
    }
    assert by["llama-b1-bin-ubuntu-x64.tar.gz"]["sha256"] == "a" * 64
    assert (
        by["llama-b1-bin-macos-arm64.tar.gz"]["sha256"] is None
    )  # no digest published: size-checked only
    src = by["llama.cpp-b1-source.tar.gz"]
    assert src["sha256"] == hashlib.sha256(b"source-bytes").hexdigest() and src["size"] == 12
    assert src["url"].endswith("/archive/refs/tags/b1.tar.gz")


def test_latest_build_picks_newest_build_release_with_assets() -> None:
    releases = [
        {"tag_name": "v1.1.1", "assets": [{}]},
        {"tag_name": "b9", "assets": []},
        {"tag_name": "b8", "assets": [{}]},
    ]
    spec = replace(LLAMA, release="latest-build")
    assert resolve_release(spec, get_json=lambda url: releases)["tag_name"] == "b8"
    assert (
        resolve_release(LLAMA, get_json=lambda url: {"tag_name": url.rsplit("/", 1)[-1]})[
            "tag_name"
        ]
        == "b1"
    )


def test_supported_architectures_parsed_from_source() -> None:
    src = b'static const std::map<llm_arch, const char *> LLM_ARCH_NAMES = {\n { LLM_ARCH_QWEN3, "qwen3" },\n {LLM_ARCH_GEMMA4,"gemma4"},\n};'
    assert supported_architectures("o/r", "b1", get_bytes=lambda url: src) == ["gemma4", "qwen3"]


def test_wheels_resolved_per_platform_and_deduplicated() -> None:
    spec = ModelSpec(id="wh", name="wheels", tier="runtimes", repo="pypi", include=("*.whl",), kind="runtime",
                     source="pypi", requirements=("numpy",), platforms=("linux_a,linux_b", "mac"))  # fmt: skip

    def run(args: Any) -> str:
        plat = args[args.index("--platform") + 1].split("_")[0]
        items = [{"download_info": {"url": f"https://files/numpy-2-{plat}.whl", "archive_info": {"hashes": {"sha256": plat * 3}}}},
                 {"download_info": {"url": "https://download.pytorch.org/whl/cpu/torch-2.1%2Bcpu-cp310-none-any.whl", "archive_info": {"hashes": {"sha256": "t"}}}},
                 {"download_info": {"url": "https://files/pure-1-py3-none-any.whl", "archive_info": {"hashes": {"sha256": "p"}}}}]  # fmt: skip
        return json.dumps({"install": items})

    wheels = resolve_wheels(spec, run=run, head_size=lambda url: 100)
    assert [w["path"] for w in wheels] == [
        "numpy-2-linux.whl",
        "numpy-2-mac.whl",
        "pure-1-py3-none-any.whl",
        "torch-2.1+cpu-cp310-none-any.whl",  # decoded, so pip can install it from the folder
    ]
    torch = wheels[-1]
    assert torch["url"].endswith("torch-2.1%2Bcpu-cp310-none-any.whl")  # the URL stays encoded
    assert all(w["size"] == 100 for w in wheels)


def _model(
    mid: str,
    files: list[str],
    arch: str | None = None,
    kind: str = "model",
    source: str = "huggingface",
) -> ManifestModel:
    return ManifestModel(id=mid, name=mid, tier="t0" if kind == "model" else "runtimes", tier_label="t", repo="o/" + mid,
                         kind=kind, source=source, arch=arch, files=[FileEntry(p, 1) for p in files])  # fmt: skip


def test_requirements_and_unsupported_architecture(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    llama = _model("llama.cpp-b1", ["a.tar.gz"], kind="runtime", source="github")
    llama.provides = ["qwen3"]
    wheels = _model("wheels", ["x.whl"], kind="runtime", source="pypi")
    ok, new, master = (
        _model("ok", ["m.gguf"], "qwen3"),
        _model("new", ["m.gguf"], "ernie5_5"),
        _model("bf16", ["m.safetensors"]),
    )
    models = [llama, wheels, ok, new, master]
    assign_requirements(cfg, models)
    assert ok.requires == ["llama.cpp-b1"] and ok.status == "planned"
    assert new.status == "needs-runtime" and "ernie5_5" in (new.error or "")
    assert master.requires == ["wheels"]
    llama.provides.append("ernie5_5")  # a newer runtime arrives
    assign_requirements(cfg, models)
    assert new.status == "planned" and new.error is None


def test_runtime_is_queued_before_its_first_dependent(tmp_path: Path) -> None:
    cfg = make_config(tmp_path)
    mgr = Manager(cfg, sources={}, disk_usage=PLENTY)
    a, b = _model("a", ["a.txt"]), _model("b", ["b.gguf"])
    rt = _model("rt", ["r"], kind="runtime", source="github")
    b.requires = ["rt"]
    mgr.models = [rt, a, b]
    assert [m.id for m in mgr.ordered({})] == ["a", "rt", "b"]
    a.requires = ["rt"]
    assert [m.id for m in mgr.ordered({})] == ["rt", "a", "b"]  # everyone needs it: first
    assert [m.id for m in mgr.ordered({"priority": ["b"]})] == ["rt", "b", "a"]


def test_runtime_downloads_from_its_url_and_adopts_existing_files(
    hub: FakeHub, tmp_path: Path
) -> None:
    data, other = os.urandom(30_000), os.urandom(20_000)
    cfg = make_config(tmp_path / "archive")
    rt = ManifestModel(id="llama.cpp-b1", name="llama.cpp", tier="runtimes", tier_label="Runtimes", repo="ggml-org/llama.cpp",
                       revision="b1", kind="runtime", source="github", provides=["qwen3"],
                       files=[FileEntry("bin.tar.gz", len(data), hashlib.sha256(data).hexdigest(), url=f"{hub.base}/bin.tar.gz"),
                              FileEntry("old.zip", len(other), hashlib.sha256(other).hexdigest(), url=f"{hub.base}/old.zip")])  # fmt: skip
    hub.add("bin.tar.gz", data)
    cfg.paths.state_dir.mkdir(parents=True)
    save_manifest(cfg.paths.manifest, [rt])
    existing = cfg.paths.runtimes / "llama.cpp-b1" / "old.zip"  # downloaded earlier by another tool
    existing.parent.mkdir(parents=True)
    existing.write_bytes(other)
    mgr = Manager(cfg, sources={}, disk_usage=PLENTY)
    run_until(mgr, lambda: mgr.status.get("llama.cpp-b1") == "done")
    assert [p for p, _ in hub.requests] == [
        "bin.tar.gz"
    ]  # the existing file was adopted, not re-fetched
    d = cfg.paths.runtimes / "llama.cpp-b1"
    assert (
        "llama-server" in (d / "RUN.md").read_text()
        and (d / "SHA256SUMS").read_text().count("\n") == 2
    )


def test_runtime_config_validation() -> None:
    base: dict[str, Any] = {"archive": {"root": "/tmp/x"}, "tiers": {"t0": "T0"}}
    good = {**base, "models": [
        {"id": "llama", "name": "llama.cpp", "kind": "runtime", "source": "github", "repo": "ggml-org/llama.cpp",
         "release": "latest-build", "include": ["*bin-ubuntu-x64*"], "include_source": True},
        {"id": "wheels", "name": "Wheels", "kind": "runtime", "source": "pypi", "requirements": ["numpy"]},
    ]}  # fmt: skip
    cfg = parse_config(good)
    assert [m.tier for m in cfg.models] == ["runtimes", "runtimes"] and "runtimes" in cfg.tiers
    assert cfg.models[1].repo == "pypi" and cfg.models[1].platforms
    with pytest.raises(ConfigError, match="requirements"):
        parse_config(
            {**base, "models": [{"id": "w", "name": "W", "kind": "runtime", "source": "pypi"}]}
        )
    with pytest.raises(ConfigError, match="source must be"):
        parse_config(
            {
                **base,
                "models": [
                    {
                        "id": "w",
                        "name": "W",
                        "tier": "t0",
                        "repo": "o/r",
                        "include": ["*"],
                        "source": "ftp",
                    }
                ],
            }
        )
