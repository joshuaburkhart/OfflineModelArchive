import json
import os
import time
from collections import namedtuple
from pathlib import Path

from conftest import FakeHub, FakeSource, make_config, write_manifest

from offline_model_archive.control import apply
from offline_model_archive.manager import Manager, run_commands
from offline_model_archive.verify import verify_models

Usage = namedtuple("Usage", "total used free")
PLENTY = lambda _p: Usage(10**13, 0, 10**13)  # noqa: E731


def run_until(mgr: Manager, cond, timeout: float = 15.0) -> None:  # type: ignore[no-untyped-def]
    deadline = time.time() + timeout
    while time.time() < deadline:
        mgr.tick()
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError("condition not reached; events:\n" + mgr.paths.events.read_text())


def make(tmp_path: Path, hub: FakeHub, entries, **archive) -> Manager:  # type: ignore[no-untyped-def]
    cfg = make_config(tmp_path / "archive", **archive)
    write_manifest(cfg, entries)
    return Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)


def test_downloads_finalizes_and_verifies(hub: FakeHub, tmp_path: Path) -> None:
    a = hub.add("model-00001-of-00002.gguf", os.urandom(50_000))
    b = hub.add("model-00002-of-00002.gguf", os.urandom(70_000))
    r = hub.add("README.md", b"card")
    mgr = make(tmp_path, hub, {"m1": [a, b, r]})
    run_until(mgr, lambda: mgr.status.get("m1") == "done")
    d = mgr.paths.model_dir("t0", "m1")
    assert (d / "SHA256SUMS").read_text().count("\n") == 3
    assert "llama-server -m model-00001-of-00002.gguf" in (d / "RUN.md").read_text()
    state = json.loads(mgr.paths.state.read_text())
    assert state["models"][0]["status"] == "done"
    assert state["done_bytes"] == state["total_bytes"] == a.size + b.size + r.size
    assert "DONE" in mgr.paths.events.read_text()
    results = verify_models(mgr.cfg)
    assert results[0].passed
    (d / "model-00002-of-00002.gguf").write_bytes(os.urandom(70_000))  # tamper
    assert not verify_models(mgr.cfg)[0].passed


def test_rebuilds_state_from_disk_without_refetching(hub: FakeHub, tmp_path: Path) -> None:
    data = os.urandom(40_000)
    e = hub.add("w.gguf", data)
    mgr = make(tmp_path, hub, {"m1": [e]})
    final = mgr.paths.file_path("t0", "m1", "w.gguf")
    final.parent.mkdir(parents=True)
    final.write_bytes(data)
    run_until(mgr, lambda: mgr.status.get("m1") == "done")
    assert hub.requests == []


def test_pause_all_and_skip(hub: FakeHub, tmp_path: Path) -> None:
    e1, e2 = hub.add("a.gguf", os.urandom(10_000)), hub.add("b.gguf", os.urandom(10_000))
    mgr = make(tmp_path, hub, {"m1": [e1], "m2": [e2]})
    apply(mgr.paths, "pause", [])
    mgr.tick()
    assert not mgr.jobs and hub.requests == []
    apply(mgr.paths, "resume", [])
    apply(mgr.paths, "skip", ["m2"])
    run_until(mgr, lambda: mgr.status.get("m1") == "done")
    mgr.tick()
    assert [p for p, _ in hub.requests] == ["a.gguf"]
    assert json.loads(mgr.paths.state.read_text())["models"][1]["status"] == "skipped"


def test_low_disk_guard_blocks_scheduling(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("a.gguf", os.urandom(10_000))
    mgr = make(tmp_path, hub, {"m1": [e]}, min_free_gb=1)
    mgr.disk_usage = lambda _p: Usage(10**12, 10**12, 10**8)
    mgr.tick()
    assert mgr.guard and "low disk" in mgr.guard and not mgr.jobs
    assert "guard: low disk" in mgr.paths.events.read_text()


def test_gated_model_is_blocked_then_retryable(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("g.gguf", os.urandom(10_000), mode="403")
    mgr = make(tmp_path, hub, {"m1": [e]})
    run_until(mgr, lambda: mgr.status.get("m1") == "blocked")
    hub.blobs["g.gguf"].mode = "ok"
    apply(mgr.paths, "retry", ["m1"])
    run_until(mgr, lambda: mgr.status.get("m1") == "done")


def test_failures_back_off_then_switch_to_mirror(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("a.gguf", os.urandom(10_000), mode="500")
    cfg = make_config(tmp_path / "archive", backoff_seconds=(0,))
    write_manifest(cfg, {"m1": [e]})
    mirror_hub = FakeHub(
        blobs={"a.gguf": hub.blobs["a.gguf"].__class__(hub.blobs["a.gguf"].data)}, port=hub.port
    )
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub), "modelscope": FakeSource(mirror_hub, "modelscope")},
                  disk_usage=PLENTY)  # fmt: skip
    run_until(mgr, lambda: mgr.fails[("m1", "a.gguf")] >= 1)
    hub.blobs["a.gguf"].mode = "ok"  # the shared fake server now serves it to the "mirror"
    run_until(mgr, lambda: mgr.status.get("m1") == "done")
    assert "trying modelscope mirror" in mgr.paths.events.read_text()


def test_stall_watchdog_restarts_connection(hub: FakeHub, tmp_path: Path) -> None:
    e = hub.add("h.gguf", os.urandom(100_000), mode="hang")
    mgr = make(tmp_path, hub, {"m1": [e]}, stall_seconds=1)
    run_until(mgr, lambda: "STALL" in mgr.paths.events.read_text(), timeout=10)
    assert mgr.fails[("m1", "h.gguf")] >= 1


def test_run_commands_pick_first_shard_and_projector() -> None:
    from offline_model_archive.manifest import FileEntry, ManifestModel

    m = ManifestModel(id="x", name="x", tier="t0", tier_label="t", repo="o/x", files=[
        FileEntry("Q4/x-00001-of-00002.gguf", 1), FileEntry("Q4/x-00002-of-00002.gguf", 1),
        FileEntry("mmproj-F16.gguf", 1), FileEntry("MTP/draft.gguf", 1),
    ])  # fmt: skip
    assert run_commands(m) == [
        "llama-server -m Q4/x-00001-of-00002.gguf --mmproj mmproj-F16.gguf -c 32768 -ngl 99 --jinja"
    ]


def test_session_net_bytes_never_decrease(hub: FakeHub, tmp_path: Path) -> None:
    """Regression: finished-but-unreaped jobs must stay counted, or speed history spikes."""
    files = [hub.add(f"f{i}.gguf", os.urandom(40_000 + i)) for i in range(6)]
    mgr = make(tmp_path, hub, {"m1": files})
    seen: list[int] = []

    def sample() -> bool:
        seen.append(json.loads(mgr.paths.state.read_text())["net_bytes"])
        return mgr.status.get("m1") == "done"

    run_until(mgr, sample)
    assert seen == sorted(seen)
    assert seen[-1] == sum(f.size for f in files)


def test_retrying_earlier_model_preempts_later_one(hub: FakeHub, tmp_path: Path) -> None:
    """Regression: a file waiting out a retry must not lose its slot to later models for good."""
    early = hub.add("early.gguf", os.urandom(50_000), mode="500")
    late = [hub.add(f"late{i}.gguf", os.urandom(300_000), mode="slow") for i in range(2)]
    cfg = make_config(tmp_path / "archive", file_workers=2, backoff_seconds=(1,))
    write_manifest(cfg, {"a-early": [early], "b-late": late})
    mgr = Manager(cfg, sources={"huggingface": FakeSource(hub)}, disk_usage=PLENTY)
    run_until(mgr, lambda: mgr.fails[("a-early", "early.gguf")] >= 1)
    state = json.loads(mgr.paths.state.read_text())["models"][0]
    assert state["status"] == "retrying" and "resuming in" in state["error"]
    hub.blobs["early.gguf"].mode = "ok"
    run_until(
        mgr, lambda: len([k for k in mgr.jobs if k[0] == "b-late"]) == 2
    )  # late took both slots
    run_until(mgr, lambda: mgr.status.get("a-early") == "done")
    assert "paused so a-early" in mgr.paths.events.read_text()
    assert mgr.fails[("b-late", "late0.gguf")] == 0 and mgr.fails[("b-late", "late1.gguf")] == 0
