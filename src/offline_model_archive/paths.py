"""Archive layout and safe path handling.

Everything the tool writes lives under the archive root::

    <root>/models/<tier>/<model-id>/...   downloaded files, SHA256SUMS, RUN.md
    <root>/_manager/                       manifest.json, state.json, control.json, events.log
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


class UnsafePathError(ValueError):
    """A repository path would escape the archive directory."""


def safe_join(base: Path, *parts: str) -> Path:
    """Join untrusted, '/'-separated relative paths onto ``base``.

    Rejects empty parts, absolute paths, Windows drive or backslash tricks, NUL bytes and any
    ``..`` component, then double-checks that the resolved result stays inside ``base``
    (which also catches escapes through pre-existing symlinks).
    """
    rel_parts: list[str] = []
    for part in parts:
        if not part or "\x00" in part or "\\" in part:
            raise UnsafePathError(f"invalid path component: {part!r}")
        pure = PurePosixPath(part)
        if pure.is_absolute() or (len(part) > 1 and part[1] == ":"):
            raise UnsafePathError(f"absolute path not allowed: {part!r}")
        for comp in pure.parts:
            if comp in ("..", ".") or comp == "":
                raise UnsafePathError(f"relative traversal not allowed: {part!r}")
            rel_parts.append(comp)
    candidate = base.joinpath(*rel_parts)
    base_resolved = base.resolve()
    resolved = candidate.resolve()
    if resolved != base_resolved and base_resolved not in resolved.parents:
        raise UnsafePathError(f"path escapes the archive: {'/'.join(parts)!r}")
    return candidate


@dataclass(frozen=True)
class ArchivePaths:
    root: Path

    @property
    def models(self) -> Path:
        return self.root / "models"

    @property
    def state_dir(self) -> Path:
        return self.root / "_manager"

    @property
    def manifest(self) -> Path:
        return self.state_dir / "manifest.json"

    @property
    def state(self) -> Path:
        return self.state_dir / "state.json"

    @property
    def control(self) -> Path:
        return self.state_dir / "control.json"

    @property
    def events(self) -> Path:
        return self.state_dir / "events.log"

    @property
    def plot(self) -> Path:
        return self.state_dir / "perf_vs_size.png"

    @property
    def runtimes(self) -> Path:
        return self.root / "runtimes"

    def model_dir(self, tier: str, model_id: str) -> Path:
        if tier == "runtimes":  # runtime components live beside the models, not inside a tier
            return safe_join(self.runtimes, model_id)
        return safe_join(self.models, tier, model_id)

    def file_path(self, tier: str, model_id: str, repo_path: str) -> Path:
        return safe_join(self.model_dir(tier, model_id), repo_path)

    def lock_file(self) -> Path:
        """A per-archive lock kept on local disk (lock support on removable filesystems varies)."""
        state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
        digest = hashlib.sha1(str(self.root.resolve()).encode()).hexdigest()[:12]
        return state_home / "offline-model-archive" / f"manager-{digest}.lock"

    def available(self) -> bool:
        """True when the archive is reachable (e.g. the external drive is plugged in).

        Uses the manifest as the marker: an empty mount point left behind by an unplugged drive
        will not contain it, so nothing is ever written to the wrong disk.
        """
        return self.manifest.is_file()
