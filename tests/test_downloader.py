import os
import threading
import time
from pathlib import Path

import pytest
from conftest import FakeHub, FakeSource

from offline_model_archive.downloader import (
    DownloadError,
    GatedError,
    Job,
    MirrorMissingError,
    download,
    on_disk,
)
from offline_model_archive.manifest import FileEntry

DATA = os.urandom(300_000)


def job(hub: FakeHub, entry: FileEntry, dest: Path, source: FakeSource | None = None) -> Job:
    return Job(
        "m1", "org/m1", "abc", entry, dest / entry.path, source or FakeSource(hub), timeout=5
    )


def test_fresh_download_verifies_and_renames(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("w.gguf", DATA)
    j = job(hub, e, tmp_path)
    download(j)
    assert (tmp_path / "w.gguf").read_bytes() == DATA
    assert not (tmp_path / "w.gguf.part").exists()
    assert on_disk(tmp_path / "w.gguf", len(DATA)) == (len(DATA), True)


def test_small_file_uses_git_blob_id(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("README.md", b"# hi\n")
    assert e.blob_id and not e.sha256
    download(job(hub, e, tmp_path))
    assert (tmp_path / "README.md").read_bytes() == b"# hi\n"


def test_resume_requests_only_missing_bytes(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("w.gguf", DATA)
    (tmp_path / "w.gguf.part").write_bytes(DATA[:123_456])
    download(job(hub, e, tmp_path))
    assert hub.requests == [("w.gguf", "bytes=123456-")]
    assert hub.blobs["w.gguf"].served == len(DATA) - 123_456
    assert (tmp_path / "w.gguf").read_bytes() == DATA


def test_server_ignoring_range_restarts_cleanly(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("w.gguf", DATA, mode="norange")
    (tmp_path / "w.gguf.part").write_bytes(DATA[:1000])
    download(job(hub, e, tmp_path))
    assert (tmp_path / "w.gguf").read_bytes() == DATA


def test_corrupt_partial_is_detected_and_deleted(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("w.gguf", DATA)
    (tmp_path / "w.gguf.part").write_bytes(b"\0" * 1000)  # wrong prefix
    with pytest.raises(DownloadError, match="checksum mismatch"):
        download(job(hub, e, tmp_path))
    assert not (tmp_path / "w.gguf.part").exists()
    assert not (tmp_path / "w.gguf").exists()


def test_oversized_partial_is_discarded(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("w.gguf", DATA)
    (tmp_path / "w.gguf.part").write_bytes(DATA + b"extra")
    download(job(hub, e, tmp_path))
    assert (tmp_path / "w.gguf").read_bytes() == DATA


def test_gated_and_missing_mirror(hub: FakeHub, tmp_path: Path) -> None:
    gated = hub.add("g.gguf", DATA, mode="403")
    with pytest.raises(GatedError):
        download(job(hub, gated, tmp_path))
    missing = hub.add("x.gguf", DATA, mode="404")
    mirror = FakeSource(hub, name="modelscope", missing=(401, 403, 404))
    with pytest.raises(MirrorMissingError):
        download(job(hub, missing, tmp_path, mirror))


def test_http_error_is_retryable(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("w.gguf", DATA, mode="500")
    j = job(hub, e, tmp_path)
    j.run()
    assert j.phase == "failed" and "HTTP 500" in (j.error or "")


def test_cancel_keeps_partial_for_resume(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("w.gguf", DATA, mode="slow")
    j = job(hub, e, tmp_path)
    t = threading.Thread(target=j.run)
    t.start()
    deadline = time.time() + 5
    while j.done < 10_000 and time.time() < deadline:
        time.sleep(0.02)
    j.cancel.set()
    t.join(timeout=10)
    assert j.phase == "cancelled"
    part = tmp_path / "w.gguf.part"
    assert part.exists() and 0 < part.stat().st_size < len(DATA)
    assert DATA.startswith(part.read_bytes())


def test_existing_final_file_is_not_refetched(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("w.gguf", DATA)
    (tmp_path / "w.gguf").write_bytes(DATA)
    download(job(hub, e, tmp_path))
    assert hub.requests == []
