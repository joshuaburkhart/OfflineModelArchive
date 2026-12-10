from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from offline_model_archive.config import ModelSpec, parse_config
from offline_model_archive.manifest import ManifestModel, resolve_model, select_files
from offline_model_archive.paths import UnsafePathError


def f(path: str, size: int | None = 10, sha: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        path=path, size=size, lfs=SimpleNamespace(sha256=sha) if sha else None, blob_id="b" * 40
    )


TREE = [
    f("UD-Q4_K_XL", None),  # a folder
    f("UD-Q4_K_XL/m-UD-Q4_K_XL-00001-of-00002.gguf", 100, "a" * 64),
    f("UD-Q4_K_XL/m-UD-Q4_K_XL-00002-of-00002.gguf", 200, "b" * 64),
    f("m-Q8_0.gguf", 300, "c" * 64),
    f("m-UD-Q8_K_XL.gguf", 310, "d" * 64),
    f("mmproj-F16.gguf", 30, "e" * 64),
    f("mmproj-BF16.gguf", 31, "f" * 64),
    f("README.md", 5),
    f("LICENSE", 6),
    f("config.json", 7),
]

SPEC = ModelSpec(
    id="m", name="M", tier="t0", repo="org/m",
    include=("*UD-Q4_K_XL*.gguf", "*Q8_0*.gguf"), exclude=("*mmproj*", "*UD-Q8*"), extra=("mmproj-F16.gguf",),
)  # fmt: skip


def test_select_files_patterns() -> None:
    paths = [e.path for e in select_files(TREE, SPEC, ("README.md", "LICENSE*"))]
    assert "m-Q8_0.gguf" in paths
    assert "UD-Q4_K_XL/m-UD-Q4_K_XL-00001-of-00002.gguf" in paths
    assert "mmproj-F16.gguf" in paths
    assert "mmproj-BF16.gguf" not in paths
    assert "m-UD-Q8_K_XL.gguf" not in paths
    assert "README.md" in paths and "LICENSE" in paths
    assert "config.json" not in paths
    assert "UD-Q4_K_XL" not in paths


def test_select_files_keeps_hashes() -> None:
    entries = {e.path: e for e in select_files(TREE, SPEC, ("README.md",))}
    assert entries["m-Q8_0.gguf"].sha256 == "c" * 64
    assert entries["README.md"].sha256 is None and entries["README.md"].blob_id


def test_select_files_rejects_unsafe_paths() -> None:
    spec = ModelSpec(id="m", name="M", tier="t0", repo="org/m", include=("*",))
    with pytest.raises(UnsafePathError):
        select_files([f("../../evil.gguf", 1)], spec, ())


class FakeApi:
    def __init__(self, tree: list[Any], fail: bool = False) -> None:
        self.tree, self.fail = tree, fail

    def model_info(self, repo_id: str, revision: str | None = None) -> Any:
        if self.fail:
            raise RuntimeError("hub down")
        return SimpleNamespace(sha="0123456789abcdef", gated=False, card_data={"license": "mit"})

    def list_repo_tree(self, repo_id: str, **kwargs: Any) -> list[Any]:
        assert kwargs["revision"] == "0123456789abcdef"
        return self.tree


CFG = parse_config({
    "archive": {"root": "/tmp/x"}, "tiers": {"t0": "Edge"},
    "models": [{"id": "m", "name": "M", "tier": "t0", "repo": "org/m", "include": ["*.gguf"]}],
})  # fmt: skip


def test_resolve_model_pins_revision() -> None:
    m = resolve_model(FakeApi(TREE), SPEC, CFG)
    assert m.status == "planned" and m.revision == "0123456789abcdef" and m.license == "mit"
    assert m.total_bytes == sum(e.size for e in m.files)
    assert ManifestModel.from_dict(m.to_dict()) == m


def test_resolve_model_without_weights_needs_review() -> None:
    m = resolve_model(FakeApi([f("README.md", 5)]), SPEC, CFG)
    assert m.status == "needs-review" and "no weight files" in (m.error or "")


def test_resolve_model_hub_error_needs_review() -> None:
    m = resolve_model(FakeApi([], fail=True), SPEC, CFG)
    assert m.status == "needs-review" and "hub down" in (m.error or "")


def test_manifest_roundtrip(tmp_path: Path) -> None:
    from offline_model_archive.manifest import load_manifest, save_manifest

    m = resolve_model(FakeApi(TREE), SPEC, CFG)
    save_manifest(tmp_path / "manifest.json", [m])
    assert load_manifest(tmp_path / "manifest.json") == [m]
