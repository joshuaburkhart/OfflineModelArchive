from pathlib import Path

import pytest

from offline_model_archive.paths import ArchivePaths, UnsafePathError, safe_join


@pytest.mark.parametrize(
    "bad", ["../x", "/etc/passwd", "a/../../b", "C:/x", "a\\b", "", "x\x00y", "a/.."]
)
def test_safe_join_rejects(tmp_path: Path, bad: str) -> None:
    with pytest.raises(UnsafePathError):
        safe_join(tmp_path, bad)


def test_safe_join_accepts_nested(tmp_path: Path) -> None:
    assert (
        safe_join(tmp_path, "UD-Q4/model-00001-of-00002.gguf")
        == tmp_path / "UD-Q4" / "model-00001-of-00002.gguf"
    )


def test_safe_join_blocks_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    base = tmp_path / "base"
    base.mkdir()
    (base / "link").symlink_to(outside)
    with pytest.raises(UnsafePathError):
        safe_join(base, "link/file.gguf")


def test_archive_paths_layout(tmp_path: Path) -> None:
    p = ArchivePaths(tmp_path)
    assert p.manifest == tmp_path / "_manager" / "manifest.json"
    assert p.file_path("t0", "m1", "a/b.gguf") == tmp_path / "models" / "t0" / "m1" / "a" / "b.gguf"
    assert not p.available()
    p.state_dir.mkdir()
    p.manifest.write_text("{}")
    assert p.available()
