"""Offline integrity check of completed models against their SHA256SUMS."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from offline_model_archive.config import Config
from offline_model_archive.downloader import CHUNK
from offline_model_archive.manifest import load_manifest
from offline_model_archive.paths import UnsafePathError, safe_join


@dataclass
class VerifyResult:
    model_id: str
    ok: list[str] = field(default_factory=list)
    bad: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.bad and not self.missing


def sha256_file(path: Path, progress: Callable[[int], None] | None = None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(CHUNK):
            h.update(block)
            if progress:
                progress(len(block))
    return h.hexdigest()


def verify_models(cfg: Config, ids: list[str] | None = None) -> list[VerifyResult]:
    results = []
    for m in load_manifest(cfg.paths.manifest):
        if ids and m.id not in ids:
            continue
        d = cfg.paths.model_dir(m.tier, m.id)
        sums = d / "SHA256SUMS"
        if not sums.is_file():
            continue  # not complete yet
        r = VerifyResult(m.id)
        for line in sums.read_text().splitlines():
            if not line.strip():
                continue
            digest, rel = line.split(None, 1)
            rel = rel.strip().lstrip("*")
            try:
                p = safe_join(d, rel)
            except UnsafePathError:
                r.bad.append(rel)
                continue
            if not p.is_file():
                r.missing.append(rel)
            elif sha256_file(p) == digest:
                r.ok.append(rel)
            else:
                r.bad.append(rel)
        results.append(r)
    return results
