"""Rolling network and disk telemetry for the dashboard's live charts.

A background thread samples once per second and keeps the last ``window`` samples:

* archive download speed - from the manager's cumulative ``net_bytes`` in state.json
* system network receive/send - from the kernel's interface counters (Linux /proc/net/dev)
* disk usage of the partition that holds the archive
"""

from __future__ import annotations

import collections
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from offline_model_archive.events import read_json
from offline_model_archive.paths import ArchivePaths

PROC_NET_DEV = Path("/proc/net/dev")
SKIP_IFACES = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap", "wg")


def read_net_counters(path: Path = PROC_NET_DEV) -> tuple[int, int] | None:
    """Total (rx_bytes, tx_bytes) over physical-looking interfaces, or None if unavailable."""
    try:
        lines = path.read_text().splitlines()[2:]
    except OSError:
        return None
    rx = tx = 0
    for line in lines:
        name, _, rest = line.partition(":")
        name = name.strip()
        if not rest or name.startswith(SKIP_IFACES):
            continue
        cols = rest.split()
        rx += int(cols[0])
        tx += int(cols[8])
    return rx, tx


class Rate:
    """Turn a cumulative counter into a per-second rate over a short window.

    Averaging over ``window`` seconds smooths bursty arrivals (TCP delivers in bursts) so lines
    sampled from different counters are comparable. Counter resets restart the window.
    """

    def __init__(self, window: float = 2.0) -> None:
        self.window = window
        self.points: collections.deque[tuple[float, int]] = collections.deque()

    def update(self, t: float, value: int | None) -> float | None:
        if value is None or (
            self.points and (t <= self.points[-1][0] or value < self.points[-1][1])
        ):
            self.points.clear()
        if value is None:
            return None
        self.points.append((t, value))
        while len(self.points) > 2 and t - self.points[1][0] >= self.window:
            self.points.popleft()
        if len(self.points) < 2:
            return None
        t0, v0 = self.points[0]
        return (value - v0) / (t - t0)


class Telemetry:
    def __init__(
        self,
        paths: ArchivePaths,
        window: int = 600,
        interval: float = 1.0,
        net_reader: Callable[[], tuple[int, int] | None] = read_net_counters,
        disk_usage: Callable[[str], Any] = shutil.disk_usage,
    ) -> None:
        self.paths, self.interval = paths, interval
        self.net_reader, self.disk_usage = net_reader, disk_usage
        self.samples: collections.deque[dict[str, Any]] = collections.deque(maxlen=window)
        self.rates = {"archive": Rate(), "rx": Rate(), "tx": Rate()}
        self._archive_rate: float | None = None
        self._state_epoch: float | None = None
        self.disk: dict[str, Any] | None = None
        self.net_available = net_reader() is not None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def sample(self, now: float | None = None) -> dict[str, Any]:
        t = time.time() if now is None else now
        st = read_json(self.paths.state, {})
        net = self.net_reader()
        archive_bytes = st.get("net_bytes") if isinstance(st.get("net_bytes"), int) else None
        # The manager rewrites state.json every ~2 s. Time-stamp its counter by when it was
        # written (not when we sampled it) and hold the rate between writes; otherwise the line
        # alternates between 0 and double speed.
        epoch = st.get("updated_epoch")
        if archive_bytes is None or not isinstance(epoch, (int, float)):
            self._archive_rate = self.rates["archive"].update(t, None)
            self._state_epoch = None
        elif epoch != self._state_epoch:
            self._state_epoch = epoch
            self._archive_rate = self.rates["archive"].update(float(epoch), archive_bytes)
        point = {
            "t": round(t, 3),
            "archive": self._archive_rate,
            "rx": self.rates["rx"].update(t, net[0] if net else None),
            "tx": self.rates["tx"].update(t, net[1] if net else None),
        }
        try:
            du = self.disk_usage(str(self.paths.root))
            disk: dict[str, Any] | None = {
                "total": du.total,
                "used": du.used,
                "free": du.free,
                "archive_bytes": st.get("done_bytes", 0),
                "remaining_bytes": max(0, st.get("total_bytes", 0) - st.get("done_bytes", 0)),
            }
        except OSError:
            disk = None
        with self._lock:
            self.samples.append(point)
            self.disk = disk
        return point

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "interval": self.interval,
                "net_available": self.net_available,
                "samples": list(self.samples),
                "disk": self.disk,
            }

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.interval)

    def start(self) -> None:
        threading.Thread(target=self._loop, name="telemetry", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
