import json
import threading
import urllib.error
import urllib.request
from collections import namedtuple
from pathlib import Path

import pytest
from conftest import make_config

from offline_model_archive.cli import main
from offline_model_archive.config import load_config
from offline_model_archive.control import apply, status_text
from offline_model_archive.dashboard.server import (
    DashboardServer,
    DemoProvider,
    LiveProvider,
    make_handler,
)
from offline_model_archive.events import write_json_atomic
from offline_model_archive.paths import ArchivePaths
from offline_model_archive.telemetry import Rate, Telemetry, read_net_counters

Usage = namedtuple("Usage", "total used free")

PROC = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 999999      10    0    0    0     0          0         0   999999      10    0    0    0     0       0          0
  eth0: 1000      10    0    0    0     0          0         0   200      10    0    0    0     0       0          0
 wlan0: 500      10    0    0    0     0          0         0   50      10    0    0    0     0       0          0
docker0: 77777    10    0    0    0     0          0         0   77777      10    0    0    0     0       0          0
"""


def test_read_net_counters_skips_virtual(tmp_path: Path) -> None:
    p = tmp_path / "dev"
    p.write_text(PROC)
    assert read_net_counters(p) == (1500, 250)
    assert read_net_counters(tmp_path / "missing") is None


def test_rate_handles_resets() -> None:
    r = Rate(window=1.0)
    assert r.update(0, 100) is None
    assert r.update(2, 300) == 100
    assert r.update(3, 50) is None  # counter reset (manager restarted)
    assert r.update(4, 150) == 100
    assert r.update(5, None) is None


def test_rate_smooths_bursts_over_window() -> None:
    r = Rate(window=2.0)
    r.update(0, 0)
    r.update(1, 0)  # nothing arrived this second...
    assert r.update(2, 4_000) == 2_000  # ...then a burst: reported as the 2 s average
    assert r.update(3, 6_000) == 3_000  # window slides forward: (6000 - 0) / (3 - 1)


def test_telemetry_samples(tmp_path: Path) -> None:
    paths = ArchivePaths(tmp_path)
    counters = iter([(0, 0), (0, 0), (2_000, 400), (5_000, 900)])
    tele = Telemetry(
        paths, net_reader=lambda: next(counters), disk_usage=lambda _p: Usage(1000, 600, 400)
    )
    write_json_atomic(
        paths.state, {"net_bytes": 0, "updated_epoch": 9.5, "done_bytes": 100, "total_bytes": 300}
    )
    tele.sample(now=10.0)
    write_json_atomic(
        paths.state,
        {"net_bytes": 1_500, "updated_epoch": 10.5, "done_bytes": 200, "total_bytes": 300},
    )
    p = tele.sample(now=11.0)
    assert p == {"t": 11.0, "archive": 1500.0, "rx": 2000.0, "tx": 400.0}
    snap = tele.snapshot()
    assert len(snap["samples"]) == 2
    assert snap["disk"] == {
        "total": 1000,
        "used": 600,
        "free": 400,
        "archive_bytes": 200,
        "remaining_bytes": 100,
    }


def get(url: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def headers(url: str) -> dict[str, str]:
    with urllib.request.urlopen(url, timeout=5) as r:
        return dict(r.headers)


@pytest.fixture
def serve():  # type: ignore[no-untyped-def]
    servers = []

    def start(provider):  # type: ignore[no-untyped-def]
        srv = DashboardServer(("127.0.0.1", 0), make_handler(provider))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


def test_dashboard_demo_endpoints(serve) -> None:  # type: ignore[no-untyped-def]
    base = serve(DemoProvider())
    code, body = get(base + "/")
    assert code == 200 and b'id="initial"' in body and b"<\\/" not in body.split(b"<script")[0]
    for control in (b'id="theme-light"', b'id="units-bits"', b'id="hide-done"', b'id="smooth"'):
        assert control in body
    h = headers(base + "/")
    assert "script-src 'self'" in h["Content-Security-Policy"] and h["X-Frame-Options"] == "DENY"
    for path in (
        "/app.js",
        "/prefs.js",
        "/style.css",
        "/state.json",
        "/perf.json",
        "/telemetry.json",
        "/scan.json",
        "/events",
    ):
        assert get(base + path)[0] == 200, path
    tele = json.loads(get(base + "/telemetry.json")[1])
    assert len(tele["samples"]) == 600 and tele["disk"]["total"] > 0
    assert get(base + "/nope")[0] == 404


def test_dashboard_live_without_state(serve, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    cfg = make_config(tmp_path)
    base = serve(LiveProvider(cfg, Telemetry(cfg.paths, net_reader=lambda: None)))
    assert get(base + "/state.json")[0] == 503
    assert get(base + "/")[0] == 200


def test_control_and_status(tmp_path: Path) -> None:
    paths = ArchivePaths(tmp_path)
    apply(paths, "prioritize", ["b"])
    apply(paths, "prioritize", ["a"])
    assert json.loads(paths.control.read_text())["priority"] == ["a", "b"]
    with pytest.raises(ValueError):
        apply(paths, "explode", [])
    assert "no state yet" in status_text(paths)


def test_cli_init_and_version(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "oma.toml"
    assert main(["init", "--root", str(tmp_path / "arch"), "-o", str(out)]) == 0
    cfg = load_config(out)
    assert cfg.archive.root == (tmp_path / "arch").resolve()
    assert main(["init", "--root", str(tmp_path), "-o", str(out)]) == 1  # refuses to overwrite
    assert main(["-c", str(out), "pause", "not-a-model"]) == 2
    assert main(["-c", str(tmp_path / "missing.toml"), "status"]) == 2
    with pytest.raises(SystemExit):
        main(["--version"])
    assert "oma 0.4.0" in capsys.readouterr().out


def test_archive_rate_is_steady_when_state_updates_slower_than_sampling(tmp_path: Path) -> None:
    """Regression: state.json is written every 2 s but sampled every 1 s."""
    paths = ArchivePaths(tmp_path)
    tele = Telemetry(paths, net_reader=lambda: None, disk_usage=lambda _p: Usage(1, 0, 1))
    rates = []
    for second in range(12):
        written = (second // 2) * 2  # manager writes on even seconds, 4 MB/s
        write_json_atomic(
            paths.state, {"net_bytes": written * 4_000_000, "updated_epoch": float(written)}
        )
        rates.append(tele.sample(now=second + 0.5)["archive"])
    steady = [r for r in rates if r is not None]
    assert steady and all(r == 4_000_000 for r in steady)


def test_scan_timer_units(tmp_path: Path) -> None:
    from offline_model_archive.service import SCAN_SERVICE, SCAN_TIMER, render_scan_units

    units = render_scan_units(tmp_path / "my config.toml", 24)
    assert (
        "OnUnitActiveSec=24h" in units[SCAN_TIMER] and f"Unit={SCAN_SERVICE}" in units[SCAN_TIMER]
    )
    assert '--config "' in units[SCAN_SERVICE] and units[SCAN_SERVICE].rstrip().endswith(
        "PYTHONUNBUFFERED=1"
    )
    assert "Type=oneshot" in units[SCAN_SERVICE] and " scan" in units[SCAN_SERVICE]
