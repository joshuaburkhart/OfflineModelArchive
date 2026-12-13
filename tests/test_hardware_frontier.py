"""Tests for the 3D Compute Hardware Efficiency Frontier, periodic scan, and dual-shell pairing."""

from __future__ import annotations

from pathlib import Path

from offline_model_archive.config import load_config
from offline_model_archive.demo import demo_frontier
from offline_model_archive.scan.frontier import Point3
from offline_model_archive.scan.hardware import (
    AUTHORITATIVE_CATALOG,
    compute_dual_shell,
    hardware_report_path,
    hw_dominates,
    hw_envelope,
    hw_pareto,
    load_hardware_systems,
    run_hardware_scan,
)


def test_hw_pareto_and_envelope() -> None:
    shell = hw_pareto(AUTHORITATIVE_CATALOG)
    assert len(shell) >= 5
    # No system on the frontier is dominated by another system in the catalog
    for s in shell:
        assert not any(hw_dominates(other, s) for other in AUTHORITATIVE_CATALOG if other is not s)
    env = hw_envelope(AUTHORITATIVE_CATALOG)
    assert env["xs"] == sorted(env["xs"])
    assert env["ys"] == sorted(env["ys"])
    assert len(env["z"]) == len(env["xs"])
    assert all(len(row) == len(env["ys"]) for row in env["z"])


def test_dual_shell_pairing_enforces_vram_fit_and_near_ties() -> None:
    llms = [
        Point3("small", "Small 4B", 12.0, 4.0, 6.0),
        Point3("mid", "Mid 35B", 25.0, 40.0, 45.0),
        Point3("large", "Large 200B", 34.0, 220.0, 240.0),
        Point3("huge", "Huge 700B", 40.0, 650.0, 680.0),  # exceeds all catalog VRAM (max 384 GB)
    ]
    res = compute_dual_shell(llms, list(AUTHORITATIVE_CATALOG))
    pairs = res["pairs"]
    assert pairs
    assert pairs[0]["rank"] == 1
    assert pairs[0]["near_tie"] is True
    # Every paired system must fit the model's VRAM
    for pair in pairs:
        assert pair["hw_vram_gb"] >= pair["llm_vram_gb"]
        assert pair["llm_id"] != "huge"
    # Sorted by ascending 3D shell distance
    dists = [p["distance"] for p in pairs]
    assert dists == sorted(dists)


def test_run_hardware_scan_persists_report(tmp_path: Path) -> None:
    cfg_path = tmp_path / "oma.toml"
    archive_dir = tmp_path / "archive"
    (archive_dir / "_manager").mkdir(parents=True)
    (archive_dir / "_manager" / "manifest.json").write_text("{}")
    cfg_path.write_text(
        f'[archive]\nroot = "{archive_dir}"\n\n'
        '[tiers]\nt0-edge = "Edge / CPU"\n\n'
        '[[models]]\nid = "m1"\nname = "M1"\ntier = "t0-edge"\nrepo = "org/m1"\ninclude = ["*.gguf"]\n'
    )
    cfg = load_config(cfg_path)

    report = run_hardware_scan(cfg, probe_urls=False)
    assert report["count"] == len(AUTHORITATIVE_CATALOG)
    assert report["frontier_count"] >= 5
    assert hardware_report_path(cfg).exists()

    loaded, scanned_at = load_hardware_systems(cfg)
    assert len(loaded) == len(AUTHORITATIVE_CATALOG)
    assert scanned_at == report["scanned_at"]


def test_demo_frontier_includes_hardware_shell() -> None:
    d = demo_frontier()
    assert "hardware" in d
    assert d["hardware"]["systems"]
    assert d["hardware"]["surface"]["xs"]
    assert d["hardware"]["pairs"]
