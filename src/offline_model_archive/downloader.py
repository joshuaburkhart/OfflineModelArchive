"""Download one file with byte-exact resume and streaming verification.

Data streams into ``<file>.part`` using HTTP Range requests, and its hash is computed as the bytes
arrive (after a restart the existing ``.part`` is re-hashed first). Only a file whose hash matches
the manifest is renamed to its final name, so *a final file on disk is a verified file*.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from offline_model_archive.manifest import FileEntry
from offline_model_archive.sources import Source

CHUNK = 8 * 1024 * 1024


class DownloadError(OSError):
    """Transient failure: retry later (network error, short read, checksum mismatch)."""


class GatedError(Exception):
    """The repository needs a login and an accepted license (HTTP 401/403)."""


class MirrorMissingError(Exception):
    """A mirror does not carry this file."""


class DownloadCancelled(Exception):
    """The job was cancelled (pause, stall watchdog, shutdown)."""


def new_hasher(f: FileEntry) -> Any:
    if f.sha256:
        return hashlib.sha256()
    h = hashlib.sha1()  # git blob id for small non-LFS files
    h.update(b"blob %d\0" % f.size)
    return h


def expected_digest(f: FileEntry) -> str | None:
    return f.sha256 or f.blob_id


def part_path(final: Path) -> Path:
    return final.with_name(final.name + ".part")


def on_disk(final: Path, size: int) -> tuple[int, bool]:
    """Bytes present for a file and whether it is complete (final name means verified)."""
    try:
        if final.stat().st_size == size:
            return size, True
    except FileNotFoundError:
        pass
    try:
        return part_path(final).stat().st_size, False
    except FileNotFoundError:
        return 0, False


class Job:
    """One file transfer, run on a worker thread and observed by the manager."""

    def __init__(
        self,
        model_id: str,
        repo: str,
        revision: str,
        entry: FileEntry,
        final: Path,
        source: Source,
        timeout: float = 60.0,
    ) -> None:
        self.model_id, self.repo, self.revision = model_id, repo, revision
        self.f, self.final, self.source = entry, final, source
        self.part = part_path(final)
        self.timeout = timeout
        self.done = 0
        self.phase = "starting"  # rehashing | downloading | verifying | done | failed | ...
        self.cancel = threading.Event()
        self.mark_t, self.mark_b = time.time(), 0  # stall watchdog checkpoint
        self.mark0: int | None = None  # bytes on disk when the network transfer began
        self.error: str | None = None
        self.preempted = False  # paused to give the slot to an earlier model (not a failure)
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, name=f"dl-{self.f.path}", daemon=True)
        self.thread.start()

    def alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def run(self) -> None:
        try:
            download(self)
            self.phase = "done"
        except DownloadCancelled:
            self.phase = "cancelled"
        except GatedError as e:
            self.phase, self.error = "gated", str(e)
        except MirrorMissingError as e:
            self.phase, self.error = "nomirror", str(e)
        except (DownloadError, httpx.HTTPError, OSError) as e:
            self.phase, self.error = "failed", f"{type(e).__name__}: {str(e)[:200]}"


def download(job: Job) -> None:
    f = job.f
    job.final.parent.mkdir(parents=True, exist_ok=True)
    if job.final.exists() and job.final.stat().st_size == f.size:
        job.done = f.size
        return
    h = new_hasher(f)
    have = job.part.stat().st_size if job.part.exists() else 0
    if have > f.size:
        job.part.unlink()
        have = 0
    if have:  # re-hash the existing prefix so the final digest covers the whole file
        job.done, job.phase = have, "rehashing"
        with job.part.open("rb") as fh:
            left = have
            while left:
                if job.cancel.is_set():
                    raise DownloadCancelled()
                b = fh.read(min(CHUNK, left))
                if not b:
                    break
                h.update(b)
                left -= len(b)
    job.mark_t, job.mark_b = time.time(), job.done
    job.mark0 = job.done
    if have < f.size:
        job.phase = "downloading"
        # Runtime components carry their own URL; never send hub credentials to other hosts.
        headers = {} if f.url else job.source.headers()
        if have:
            headers["Range"] = f"bytes={have}-"
        url = f.url or job.source.url(job.repo, job.revision, f.path)
        timeout = httpx.Timeout(job.timeout, connect=30.0)
        with (
            httpx.Client(follow_redirects=True, timeout=timeout) as client,
            client.stream("GET", url, headers=headers) as r,
        ):
            if r.status_code in job.source.missing_statuses:
                raise MirrorMissingError(f"{job.source.name}: HTTP {r.status_code}")
            if r.status_code in (401, 403):
                raise GatedError(f"HTTP {r.status_code}: repo is gated or the token lacks access")
            if r.status_code == 200 and have:  # server ignored Range: start over
                have, h, job.done, job.mark0 = 0, new_hasher(f), 0, 0
            if r.status_code not in (200, 206):
                raise DownloadError(f"HTTP {r.status_code}")
            # Write data as it arrives (buffered by the file object) so progress, cancellation and
            # crash-resume all work at fine granularity instead of per multi-megabyte chunk.
            with job.part.open("ab" if have else "wb", buffering=1024 * 1024) as out:
                for chunk in r.iter_bytes():
                    if job.cancel.is_set():
                        raise DownloadCancelled()
                    out.write(chunk)
                    h.update(chunk)
                    job.done += len(chunk)
        if job.done != f.size:
            raise DownloadError(f"short read: {job.done} of {f.size} bytes")
    job.phase = "verifying"
    digest, want = h.hexdigest(), expected_digest(f)
    if want and digest != want:
        job.part.unlink(missing_ok=True)
        job.done = 0
        raise DownloadError(
            f"checksum mismatch ({digest[:12]} != {want[:12]}); deleted, will refetch"
        )
    os.replace(job.part, job.final)
