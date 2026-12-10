from __future__ import annotations

import hashlib
import http.server
import socketserver
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from offline_model_archive.config import ArchiveSettings, Config, ModelSpec
from offline_model_archive.manifest import FileEntry, ManifestModel, save_manifest


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git_blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


@dataclass
class Blob:
    data: bytes
    mode: str = "ok"  # ok | norange | 403 | 404 | 500 | hang | slow
    served: int = 0


@dataclass
class FakeHub:
    """A tiny Range-capable file server standing in for Hugging Face or a mirror."""

    blobs: dict[str, Blob] = field(default_factory=dict)
    port: int = 0
    requests: list[tuple[str, str | None]] = field(default_factory=list)

    def add(self, path: str, data: bytes, mode: str = "ok") -> FileEntry:
        self.blobs[path] = Blob(data, mode)
        if len(data) > 64:
            return FileEntry(path=path, size=len(data), sha256=sha256(data))
        return FileEntry(path=path, size=len(data), blob_id=git_blob_id(data))

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"


class FakeSource:
    def __init__(
        self, hub: FakeHub, name: str = "huggingface", missing: tuple[int, ...] = ()
    ) -> None:
        self.hub, self.name, self.missing_statuses = hub, name, missing

    def url(self, repo: str, revision: str, path: str) -> str:
        return f"{self.hub.base}/{path}"

    def headers(self) -> dict[str, str]:
        return {}


def _handler(hub: FakeHub) -> type[http.server.BaseHTTPRequestHandler]:
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a: object) -> None:
            pass

        def do_GET(self) -> None:
            path = self.path.lstrip("/")
            rng = self.headers.get("Range")
            hub.requests.append((path, rng))
            blob = hub.blobs.get(path)
            if blob is None or blob.mode == "404":
                self.send_error(404)
                return
            if blob.mode in ("403", "500"):
                self.send_error(int(blob.mode))
                return
            start = 0
            if rng and blob.mode != "norange":
                start = int(rng.split("=")[1].split("-")[0])
            body = blob.data[start:]
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                if blob.mode == "hang":
                    self.wfile.write(body[:16])
                    self.wfile.flush()
                    time.sleep(8)
                    return
                step = 1024 if blob.mode == "slow" else len(body) or 1
                for i in range(0, len(body), step):
                    blob.served += len(
                        body[i : i + step]
                    )  # count first: the client may finish before we return
                    self.wfile.write(body[i : i + step])
                    if blob.mode == "slow":
                        self.wfile.flush()
                        time.sleep(0.05)
            except (BrokenPipeError, ConnectionResetError):
                pass

    return H


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


@pytest.fixture
def hub() -> Iterator[FakeHub]:
    h = FakeHub()
    srv = _Server(("127.0.0.1", 0), _handler(h))
    h.port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield h
    srv.shutdown()
    srv.server_close()


def make_config(root: Path, models: list[ModelSpec] | None = None, **archive: object) -> Config:
    settings = ArchiveSettings(root=root, **{"min_free_gb": 0, **archive})  # type: ignore[arg-type]
    specs = models or [
        ModelSpec(id="m1", name="Model One", tier="t0", repo="org/m1", include=("*.gguf",))
    ]
    return Config(
        archive=settings, tiers={"t0": "Tier zero"}, models=tuple(specs), score_label="Score"
    )


def write_manifest(cfg: Config, entries: dict[str, list[FileEntry]]) -> list[ManifestModel]:
    models = [
        ManifestModel(
            id=mid,
            name=mid,
            tier="t0",
            tier_label="Tier zero",
            repo=f"org/{mid}",
            revision="abc",
            files=files,
        )
        for mid, files in entries.items()
    ]
    cfg.paths.state_dir.mkdir(parents=True, exist_ok=True)
    save_manifest(cfg.paths.manifest, models)
    return models
