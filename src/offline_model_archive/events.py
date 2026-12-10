"""Small persistence helpers: atomic JSON files and the human-readable event log."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("offline_model_archive")


def read_json(path: Path, default: Any) -> Any:
    try:
        with path.open() as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json_atomic(path: Path, data: Any) -> None:
    """Write JSON via a temp file + rename, so readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def human(n: float | None) -> str:
    """Format a byte count with decimal units (GB = 10^9 bytes, as model hubs report)."""
    if n is None:
        return "-"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1000 or unit == "TB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    raise AssertionError("unreachable")


class EventLog:
    """Append-only, one-line-per-event log that the dashboard and `oma events` read."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def emit(self, level: str, model: str | None, message: str) -> None:
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {level:<8} {model or '-':<28} {message}\n"
        try:
            with self.path.open("a") as fh:
                fh.write(line)
        except OSError as e:
            log.warning("could not write event log %s: %s", self.path, e)
        log.info("%s %s %s", level, model or "-", message)

    def tail(self, n: int = 40) -> list[str]:
        try:
            return self.path.read_text().splitlines()[-n:]
        except FileNotFoundError:
            return []
