"""Storage allocation, swap space, and the replacement loop that motivated them."""

import json
import threading
import urllib.error
import urllib.request
from collections import namedtuple
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeHub, FakeSource, make_config
from test_frontier3d import PLENTY, _archive, _gguf_model
from test_manager import run_until

from offline_model_archive import storage
from offline_model_archive.cli import main
from offline_model_archive.config import RUNTIME_TIER, parse_config
from offline_model_archive.dashboard.server import DashboardServer, DemoProvider, make_handler
from offline_model_archive.events import write_json_atomic
from offline_model_archive.manager import Manager, soft_guard
from offline_model_archive.manifest import save_manifest
from offline_model_archive.scan import replace as R
from offline_model_archive.scan.scanner import tier_for
from offline_model_archive.scan.store import load_discovered, report_path, spec_from_discovered

GB = 1_000_000_000
Usage = namedtuple("Usage", "total used free")


def disk(total: float, used: float) -> Any:
    return lambda _p: Usage(int(total * GB), int(used * GB), int((total - used) * GB))


@pytest.fixture
def ergo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """One 622 GB model, and a better 507.824 GB candidate reported as 507.82 GB."""
    cfg = make_config(tmp_path / "archive")
    old = _gguf_model("ergo", [("e.gguf", 622 * GB)], score=38)
    save_manifest(cfg.paths.manifest, [old])
    write_json_atomic(
        cfg.paths.state,
        {"models": [{"id": "ergo", "done_bytes": 622 * GB}]},
    )
    size = 507_823_985_481
    row = {
        "name": "DeepSeek", "upstream": "deepseek-ai/DeepSeek", "repo": "unsloth/DeepSeek-GGUF",
        "score": 41, "gb": 507.82, "vram_gb": 549.9, "quant": "Q4", "decision": "skip",
        "build": {"revision": "r", "include": ["*"], "exclude": [], "extra": [], "size_bytes": size},
    }  # fmt: skip
    write_json_atomic(report_path(cfg), {"candidates": [row]})

    def build(cfg_: Any, hub: Any, only: set[str]) -> Any:
        (mid,) = only
        new = _gguf_model(mid, [("d.gguf", size)], score=41)
        new.repo, new.upstream = row["repo"], row["upstream"]
        return [old, new]

    monkeypatch.setattr("offline_model_archive.manifest.build_manifest", build)
    monkeypatch.setattr("shutil.disk_usage", disk(4000, 2600))
    monkeypatch.setattr(storage.usage, "__defaults__", (None, disk(4000, 2600)))
    return cfg


PID = "ergo->candidate:deepseek-ai/DeepSeek"


def test_an_approved_replacement_is_never_offered_as_a_replacement_for_itself(ergo: Any) -> None:
    assert [p["id"] for p in R.compute(ergo)["proposals"]] == [PID]
    R.approve(ergo, PID)
    proposals = R.compute(ergo)["proposals"]
    assert [(p["id"], p["status"]) for p in proposals] == [(PID, "downloading-replacement")]
    with pytest.raises(ValueError, match="already"):
        R.approve(ergo, PID)
    assert [d["id"] for d in load_discovered(ergo)["models"]] == ["deepseek"]


def test_space_for_a_running_replacement_is_counted_once(ergo: Any) -> None:
    storage.save_settings(ergo, {"swap_gb": 650}, disk(4000, 2600))
    R.approve(ergo, PID)
    u = storage.usage(ergo, disk_usage=disk(4000, 2600))
    assert u["swap_committed_gb"] == pytest.approx(507.824, abs=0.001)
    assert u["remaining_gb"] == pytest.approx(507.824, abs=0.001)
    assert u["kept_gb"] == u["kept_planned_gb"] == 622
    with pytest.raises(ValueError, match="running replacement"):
        storage.save_settings(ergo, {"swap_gb": 400}, disk(4000, 2600))


def test_approval_is_refused_when_the_replacement_does_not_fit_in_swap(ergo: Any) -> None:
    storage.save_settings(ergo, {"swap_gb": 400}, disk(4000, 2600))
    (p,) = R.compute(ergo)["proposals"]
    assert not p["fit"]["ok"] and "swap space" in p["fit"]["reason"]
    with pytest.raises(ValueError, match="not enough space"):
        R.approve(ergo, PID)
    assert load_discovered(ergo)["models"] == []  # nothing was queued
    storage.save_settings(ergo, {"swap_gb": 650}, disk(4000, 2600))
    assert R.approve(ergo, PID)["status"] == "downloading-replacement"


def _u(**kw: Any) -> dict[str, Any]:
    s = {"allocation_gb": None, "swap_gb": 0.0, "min_free_gb": 100.0}
    base = {"settings": {**s, **kw.pop("settings", {})}, "total_gb": 1000, "free_gb": 500,
            "other_gb": 100, "kept_gb": 400, "kept_planned_gb": 400, "remaining_gb": 0,
            "swap_used_gb": 0, "swap_committed_gb": 0}  # fmt: skip
    return {**base, **kw}


def test_fit_checks_free_space_and_allocation() -> None:
    assert storage.replacement_fit(_u(), 50, 400)["ok"]
    assert not storage.replacement_fit(_u(), 50, 401)["ok"]
    assert not storage.replacement_fit(_u(remaining_gb=100), 50, 301)["ok"]
    tight = _u(settings={"allocation_gb": 400.0})
    assert not storage.replacement_fit(tight, 50, 60)["ok"]  # grows past the allocation
    over = _u(settings={"allocation_gb": 300.0})
    assert storage.replacement_fit(over, 60, 50)["ok"]  # shrinking is always allowed
    busy = _u(settings={"swap_gb": 200.0}, swap_committed_gb=150)
    assert "in use by another" in storage.replacement_fit(busy, 90, 80)["reason"]


@pytest.mark.parametrize(
    "bad",
    [{"swap_gb": -1}, {"swap_gb": "5"}, {"swap_gb": True}, {"swap_gb": None}, {"x": 1},
     {"swap_gb": float("nan")}, {"allocation_gb": 0}, {"swap_gb": 99999}],
)  # fmt: skip
def test_invalid_settings_are_refused_and_not_saved(ergo: Any, bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        storage.save_settings(ergo, bad, disk(4000, 2600))
    assert not storage.settings_path(ergo).exists()


def test_saved_settings_override_the_config_until_cleared(ergo: Any) -> None:
    cfg = replace(ergo, archive=replace(ergo.archive, storage_limit_gb=900.0, swap_gb=10.0))
    assert storage.load_settings(cfg) == storage.StorageSettings(900.0, 10.0, 0.0)
    storage.save_settings(cfg, {"allocation_gb": None}, disk(4000, 2600))
    assert storage.load_settings(cfg) == storage.StorageSettings(None, 10.0, 0.0)
    storage.settings_path(cfg).write_text('{"swap_gb": "junk"}')
    assert storage.load_settings(cfg).allocation_gb == 900.0


def test_swap_is_kept_free_for_replacements(hub: FakeHub, tmp_path: Path) -> None:
    """Ordinary downloads stop before they eat into swap; a replacement may use it."""
    cfg = _archive(tmp_path, hub)
    write_json_atomic(storage.settings_path(cfg), {"swap_gb": 650, "min_free_gb": 500})
    usage = {"free": 1100}
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub)},
                  disk_usage=lambda _p: Usage(4000 * GB, 0, usage["free"] * GB))  # fmt: skip
    for _ in range(3):
        mgr.tick()
    assert mgr.guard and mgr.guard.startswith("swap space reserved") and soft_guard(mgr.guard)
    assert not mgr.jobs
    R.approve(cfg, "master->gguf")
    run_until(mgr, lambda: "master" not in [m.id for m in mgr.models])  # ran to completion
    usage["free"] = 400
    mgr.tick()
    assert mgr.guard and mgr.guard.startswith("low disk") and not soft_guard(mgr.guard)


def test_progress_totals_leave_out_what_a_replaced_model_will_never_download(
    hub: FakeHub, tmp_path: Path
) -> None:
    cfg = _archive(tmp_path, hub)
    hub.blobs["g-Q4_K_M.gguf"].mode = hub.blobs["model.safetensors"].mode = "500"
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)
    R.approve(cfg, "master->gguf")
    mgr.tick()
    assert json.loads(cfg.paths.state.read_text())["total_bytes"] == 20_000


def test_large_models_never_land_in_the_runtimes_tier() -> None:
    cfg = parse_config({
        "archive": {"root": "/tmp/x", "swap_gb": 5}, "tiers": {"t0": "S", "t5": "L"},
        "scan": {"tier_max_gb": {"t0": 12}},
        "models": [{"id": "m", "name": "M", "tier": "t0", "repo": "o/m", "include": ["*"]}],
    })  # fmt: skip
    assert RUNTIME_TIER in cfg.tiers and cfg.archive.swap_gb == 5
    assert tier_for(cfg, 5) == "t0" and tier_for(cfg, 500) == "t5"
    lost = {"id": "a", "name": "A", "tier": "gone", "repo": "o/a"}
    assert spec_from_discovered(lost, cfg).tier == "t5"


def test_storage_endpoint_checks_token_and_values() -> None:
    srv = DashboardServer(("127.0.0.1", 0), make_handler(DemoProvider(), token="s3cret"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(body: bytes, token: str = "s3cret") -> int:
        req = urllib.request.Request(
            base + "/api/storage", method="POST", data=body, headers={"X-OMA-Token": token}
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return int(r.status)
        except urllib.error.HTTPError as e:
            return e.code

    try:
        assert post(b'{"swap_gb": 100}', token="wrong") == 403
        assert post(b"nope") == post(b"[1]") == post(b"") == 400
        assert post(b'{"swap_gb": 1e9}') == post(b'{"swap_gb": -1}') == 409
        assert post(b'{"swap_gb": 100}') == 200
        with urllib.request.urlopen(base + "/storage.json", timeout=5) as r:
            assert json.loads(r.read())["settings"]["swap_gb"] == 100
    finally:
        srv.shutdown()
        srv.server_close()


def test_cli_storage(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "oma.toml"
    assert main(["init", "--root", str(tmp_path / "arch"), "-o", str(out)]) == 0
    assert main(["-c", str(out), "storage"]) == 2  # no manifest yet
    (tmp_path / "arch" / "_manager").mkdir(parents=True)
    save_manifest(tmp_path / "arch" / "_manager" / "manifest.json", [])
    args = ["-c", str(out), "storage", "--min-free-gb", "0", "--swap-gb", "0.001"]
    assert main([*args, "--allocation-gb", "none"]) == 0
    assert "no limit" in capsys.readouterr().out
    assert main(["-c", str(out), "storage", "--allocation-gb", "lots"]) == 2
