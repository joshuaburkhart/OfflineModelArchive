import json
import os
import threading
import urllib.error
import urllib.request
from collections import namedtuple
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeHub, FakeSource, make_config
from test_manager import run_until

from offline_model_archive.config import ArchiveSettings
from offline_model_archive.dashboard.server import DashboardServer, DemoProvider, make_handler
from offline_model_archive.events import read_json, write_json_atomic
from offline_model_archive.manager import Manager
from offline_model_archive.manifest import FileEntry, ManifestModel, load_manifest, save_manifest
from offline_model_archive.scan import replace as R
from offline_model_archive.scan.frontier import Point3, dominates, envelope, pareto
from offline_model_archive.scan.store import effective_models, load_discovered
from offline_model_archive.vram import estimate_from_bytes, estimate_vram_gb

GB = 1_000_000_000
Usage = namedtuple("Usage", "total used free")
PLENTY = lambda _p: Usage(10**13, 0, 10**13)  # noqa: E731


def P(mid: str, score: float, storage: float, vram: float) -> Point3:
    return Point3(mid, mid, score, storage, vram)


def test_dominance_and_pareto_in_three_axes() -> None:
    a, b = P("a", 20, 50, 20), P("b", 20, 40, 20)
    assert dominates(b, a) and not dominates(a, b)
    assert not dominates(P("c", 25, 40, 30), a)  # better score/storage but needs more VRAM
    pts = [a, b, P("c", 25, 40, 30), P("d", 10, 5, 6)]
    assert {p.id for p in pareto(pts)} == {"b", "c", "d"}


def test_envelope_is_best_score_within_budgets() -> None:
    env = envelope([P("small", 10, 5, 6), P("mid", 20, 40, 20), P("vramy", 25, 40, 30)])
    assert env["xs"] == [5, 40] and env["ys"] == [6, 20, 30]
    assert env["z"] == [[10, 10, 10], [10, 20, 25]]


def _gguf_model(mid: str, files: list[tuple[str, int]], score: float | None = 20) -> ManifestModel:
    return ManifestModel(id=mid, name=mid, tier="t0", tier_label="T0", repo="o/" + mid, score=score,
                         files=[FileEntry(p, s) for p, s in files])  # fmt: skip


def test_vram_estimate_uses_smallest_quant_plus_projector() -> None:
    m = _gguf_model(
        "m",
        [
            ("m-UD-Q4_K_XL.gguf", 17 * GB),
            ("m-Q8_0.gguf", 29 * GB),
            ("mmproj-F16.gguf", GB),
            ("MTP/d.gguf", GB),
        ],
    )
    assert estimate_vram_gb(m) == estimate_from_bytes(18 * GB) == round(18 * 1.08 + 1.5, 1)
    m.vram_gb = 12.0
    assert estimate_vram_gb(m) == 12.0
    st = _gguf_model("st", [("model-1.safetensors", 10 * GB), ("model-2.safetensors", 10 * GB)])
    assert estimate_vram_gb(st) == estimate_from_bytes(20 * GB)


def _archive(tmp_path: Path, hub: FakeHub | None = None, **archive: Any) -> Any:
    """Archive with a master copy dominated by a smaller, equally good GGUF build."""
    cfg = make_config(tmp_path / "archive", **archive)
    small = os.urandom(20_000)
    big = os.urandom(60_000)
    good = _gguf_model("gguf", [("g-Q4_K_M.gguf", len(small))], score=20)
    good.files = [
        FileEntry("g-Q4_K_M.gguf", len(small), __import__("hashlib").sha256(small).hexdigest())
    ]
    master = _gguf_model("master", [("model.safetensors", len(big))], score=20)
    master.files = [
        FileEntry("model.safetensors", len(big), __import__("hashlib").sha256(big).hexdigest())
    ]
    cfg.paths.state_dir.mkdir(parents=True)
    save_manifest(cfg.paths.manifest, [good, master])
    if hub:
        hub.add("g-Q4_K_M.gguf", small)
        hub.add("model.safetensors", big)
    return cfg


def test_proposal_explains_and_remembers_rejection(tmp_path: Path) -> None:
    cfg = _archive(tmp_path)
    picture = R.compute(cfg)
    (p,) = picture["proposals"]
    assert p["id"] == "master->gguf" and p["keep"]["archived"] and p["download_gb"] == 0
    assert (
        "sits inside the frontier" in p["explanation"] and "deleted only after" in p["explanation"]
    )
    assert {q["id"]: q["on_shell"] for q in picture["points"]} == {"gguf": True, "master": False}
    R.reject(cfg, p["id"])
    assert R.compute(cfg)["proposals"][0]["status"] == "rejected"
    with pytest.raises(ValueError):
        R.approve(cfg, p["id"])


def test_approved_replacement_deletes_only_after_replacement_verifies(
    hub: FakeHub, tmp_path: Path
) -> None:
    cfg = _archive(tmp_path, hub)
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)
    hub.blobs["g-Q4_K_M.gguf"].mode = "500"  # the replacement can't download yet
    run_until(mgr, lambda: mgr.status.get("master") == "done")
    R.approve(cfg, "master->gguf")
    assert json.loads(cfg.paths.control.read_text())["priority"] == ["gguf"]
    for _ in range(20):
        mgr.tick()
    master_dir = cfg.paths.model_dir("t0", "master")
    assert master_dir.exists(), "never delete before the replacement is verified"
    hub.blobs["g-Q4_K_M.gguf"].mode = "ok"
    mgr.next_try.clear()  # skip the 60 s retry wait
    run_until(mgr, lambda: not master_dir.exists())
    assert [m.id for m in mgr.models] == ["gguf"]
    assert "master" in load_discovered(cfg)["retired"]
    assert [m.id for m in effective_models(replace(cfg, models=(
        __import__("offline_model_archive.config", fromlist=["ModelSpec"]).ModelSpec(
            id="master", name="m", tier="t0", repo="o/m", include=("*",)),)))] == []  # fmt: skip
    removed = read_json(R.removed_path(cfg), [])
    assert removed[0]["id"] == "master" and removed[0]["replaced_by"] == "gguf"
    assert "REMOVED" in cfg.paths.events.read_text()
    assert not list((cfg.paths.state_dir / "trash").iterdir())


def test_storage_limit_pauses_queue_but_allows_approved_replacements(
    hub: FakeHub, tmp_path: Path
) -> None:
    cfg = _archive(tmp_path, hub)
    cfg = replace(cfg, archive=replace(cfg.archive, storage_limit_gb=0.00005))  # 50 kB
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)
    hub.blobs["g-Q4_K_M.gguf"].mode = "500"  # only the big master copy completes at first
    run_until(mgr, lambda: mgr.status.get("master") == "done")  # 60 kB passes the 50 kB limit
    hub.blobs["g-Q4_K_M.gguf"].mode = "ok"
    mgr.next_try.clear()
    mgr.tick()
    mgr.tick()
    assert mgr.guard and mgr.guard.startswith("storage limit reached")
    assert not mgr.jobs and "gguf" not in mgr.status
    R.approve(cfg, "master->gguf")
    run_until(mgr, lambda: mgr.status.get("gguf") == "done")  # the replacement is allowed through


def _post(url: str, headers: dict[str, str]) -> int:
    req = urllib.request.Request(url, method="POST", headers=headers, data=b"")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_approval_endpoint_requires_token_and_local_origin() -> None:
    provider = DemoProvider()
    srv = DashboardServer(("127.0.0.1", 0), make_handler(provider, token="s3cret"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    pid = urllib.request.quote(provider.frontier()["proposals"][0]["id"], safe="")  # type: ignore[index]
    url = f"{base}/api/replacements/{pid}/reject"
    try:
        assert _post(url, {}) == 403
        assert _post(url, {"X-OMA-Token": "wrong"}) == 403
        assert _post(url, {"X-OMA-Token": "s3cret", "Origin": "https://evil.example"}) == 403
        assert _post(url, {"X-OMA-Token": "s3cret", "Origin": base}) == 200
        assert _post(url, {"X-OMA-Token": "s3cret"}) == 409  # already rejected
        assert _post(f"{base}/api/replacements/nope/approve", {"X-OMA-Token": "s3cret"}) == 404
        with urllib.request.urlopen(base + "/", timeout=5) as r:
            assert b'"token": "s3cret"' in r.read()
    finally:
        srv.shutdown()
        srv.server_close()


def test_archive_settings_storage_limit_parse() -> None:
    from offline_model_archive.config import parse_config

    cfg = parse_config({"archive": {"root": "/tmp/x", "storage_limit_gb": 2200}, "tiers": {"t0": "T"},
                        "models": [{"id": "m", "name": "M", "tier": "t0", "repo": "o/m", "include": ["*"]}]})  # fmt: skip
    assert cfg.archive.storage_limit_gb == 2200.0
    assert ArchiveSettings(root=Path("/x")).storage_limit_gb is None


def test_demo_frontier_has_shell_and_proposals() -> None:
    from offline_model_archive.demo import demo_frontier

    d = demo_frontier()
    assert any(p["inside_shell"] for p in d["points"]) and d["proposals"] and d["surface"]["xs"]
    write_json_atomic(
        Path(os.devnull + "x") if False else Path("/tmp/oma-demo-frontier.json"), d
    )  # serializable
    assert load_manifest(Path("/nonexistent")) == []


def test_approved_removal_stops_downloading_the_replaced_model(
    hub: FakeHub, tmp_path: Path
) -> None:
    cfg = _archive(tmp_path, hub)
    hub.blobs["model.safetensors"].mode = "slow"  # the master copy is mid-download...
    hub.blobs["g-Q4_K_M.gguf"].mode = "500"  # ...and its replacement isn't ready yet
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)
    run_until(mgr, lambda: ("master", "model.safetensors") in mgr.jobs)
    R.approve(cfg, "master->gguf")
    run_until(mgr, lambda: ("master", "model.safetensors") not in mgr.jobs)
    for _ in range(10):
        mgr.tick()
    assert ("master", "model.safetensors") not in mgr.jobs  # never restarted
    state = {m["id"]: m for m in json.loads(cfg.paths.state.read_text())["models"]}
    assert (
        state["master"]["status"] == "replacing"
        and "deleted after it is verified" in state["master"]["error"]
    )
    assert mgr.fails[("master", "model.safetensors")] == 0  # a deliberate stop, not a failure


def test_replacement_download_is_not_cancelled_at_the_storage_limit(
    hub: FakeHub, tmp_path: Path
) -> None:
    cfg = _archive(tmp_path, hub)
    cfg = replace(cfg, archive=replace(cfg.archive, storage_limit_gb=0.00005))
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)
    hub.blobs["g-Q4_K_M.gguf"].mode = "500"
    run_until(mgr, lambda: mgr.status.get("master") == "done")
    hub.blobs["g-Q4_K_M.gguf"].mode = "slow"  # spans many ticks
    mgr.next_try.clear()
    R.approve(cfg, "master->gguf")
    run_until(mgr, lambda: mgr.status.get("gguf") == "done", timeout=30)
    starts = [
        line
        for line in cfg.paths.events.read_text().splitlines()
        if "START" in line and " gguf " in line
    ]
    assert mgr.guard is None or mgr.guard.startswith("storage limit")
    assert len(starts) <= 2, starts  # started once after approval, not churned every tick


def test_removed_models_stay_out_of_the_queue_after_manifest_reloads(
    hub: FakeHub, tmp_path: Path
) -> None:
    """Regression: the manager re-reads the manifest every minute; a retired model must not return."""
    cfg = _archive(tmp_path, hub)
    hub.blobs["model.safetensors"].mode = "500"
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)
    run_until(mgr, lambda: mgr.status.get("gguf") == "done")
    R.approve(cfg, "master->gguf")
    run_until(mgr, lambda: "master" not in [m.id for m in mgr.models])
    assert "master" not in [m.id for m in load_manifest(cfg.paths.manifest)]
    # Simulate an old manifest copy that still lists it, with a leftover partial folder.
    old = _archive(tmp_path / "old")
    save_manifest(cfg.paths.manifest, load_manifest(old.paths.manifest))
    leftover = cfg.paths.model_dir("t0", "master")
    leftover.mkdir(parents=True, exist_ok=True)
    (leftover / "model.safetensors.part").write_bytes(b"x" * 100)
    fresh = Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)
    assert [m.id for m in fresh.models] == ["gguf"] and not leftover.exists()
    hub.blobs["model.safetensors"].mode = "ok"
    for _ in range(5):
        fresh.tick()
    assert not any(k[0] == "master" for k in fresh.jobs)
