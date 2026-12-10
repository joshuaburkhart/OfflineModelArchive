"""Install the downloader and dashboard as systemd *user* services (Linux)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

UNITS = {
    "oma.service": (
        "Offline model archive downloader",
        "run",
        "Restart=always\nRestartSec=30\nTimeoutStopSec=60\nNice=10",
    ),
    "oma-dashboard.service": (
        "Offline model archive dashboard",
        "dashboard",
        "Restart=always\nRestartSec=10",
    ),
}


def unit_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "systemd" / "user"


def render_unit(description: str, subcommand: str, extra: str, config: Path) -> str:
    # systemd accepts double-quoted arguments, so paths with spaces work.
    exec_start = f'"{sys.executable}" -m offline_model_archive --config "{config}" {subcommand}'
    return (
        f"[Unit]\nDescription={description}\nAfter=network-online.target\n\n"
        f"[Service]\nType=simple\nExecStart={exec_start}\nEnvironment=PYTHONUNBUFFERED=1\n{extra}\n\n"
        "[Install]\nWantedBy=default.target\n"
    )


def _systemctl(*args: str) -> subprocess.CompletedProcess[str]:
    if not shutil.which("systemctl"):
        raise SystemExit(
            "systemctl not found: services are Linux/systemd only. Use `oma run` instead."
        )
    return subprocess.run(
        ["systemctl", "--user", *args], text=True, capture_output=True, check=False
    )


def install(config: Path, linger: bool = False) -> list[Path]:
    d = unit_dir()
    d.mkdir(parents=True, exist_ok=True)
    written = []
    for name, (desc, sub, extra) in UNITS.items():
        p = d / name
        p.write_text(render_unit(desc, sub, extra, config.resolve()))
        written.append(p)
    _systemctl("daemon-reload")
    r = _systemctl("enable", "--now", *UNITS)
    if r.returncode:
        raise SystemExit(r.stderr.strip())
    if linger:
        subprocess.run(["loginctl", "enable-linger", os.environ.get("USER", "")], check=False)
    return written


def uninstall() -> None:
    _systemctl("disable", "--now", *UNITS)
    for name in UNITS:
        (unit_dir() / name).unlink(missing_ok=True)
    _systemctl("daemon-reload")


def status() -> str:
    return _systemctl("status", "--no-pager", "--lines=5", *UNITS).stdout
