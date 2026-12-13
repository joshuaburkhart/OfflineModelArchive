"""Tests for the 3D Compute Hardware Efficiency Frontier, periodic scan, and dual-shell pairing."""

from __future__ import annotations

from pathlib import Path

from offline_model_archive.config import load_config
from offline_model_archive.demo import demo_frontier
from offline_model_archive.scan.frontier import Point3
from offline_model_archive.scan.hardware import (
    AUTHORITATIVE_CATALOG,
    _anderson_weights,
    _cronbach_alpha,
    _z_to_index,
    _zscores,
    compute_dual_shell,
    fits_on_hardware,
    hardware_report_path,
    hw_dominates,
    hw_envelope,
    hw_pareto,
    load_hardware_systems,
    required_vram_gb,
    run_hardware_scan,
    usable_vram_gb,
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
    assert any(p["near_tie"] for p in pairs)
    # Every paired system must fit the model's VRAM
    for pair in pairs:
        assert pair["hw_usable_vram_gb"] >= pair["llm_required_vram_gb"]
        assert pair["llm_id"] != "huge"
    # Sorted by descending Host Efficiency Index
    effs = [p["hw_host_eff_index"] for p in pairs]
    assert effs == sorted(effs, reverse=True)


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


def test_strict_monotonic_fit_excludes_oversized_and_borderline_llms() -> None:
    # 24 GB discrete GPU has ~22.1 GB usable VRAM after driver/CUDA reserve.
    rtx4090 = next(s for s in AUTHORITATIVE_CATALOG if s.id == "dell-precision-rtx4090-24")
    assert usable_vram_gb(rtx4090) < 24.0
    # 21.2 GB raw LLM estimate requires ~24.3 GB with KV-cache/runtime overhead -> must NOT fit.
    borderline = Point3("borderline", "Borderline 21GB", 22.0, 18.3, 21.2)
    assert required_vram_gb(borderline) > usable_vram_gb(rtx4090)
    assert not fits_on_hardware(borderline, rtx4090)

    # Oversized LLM (700 GB) must be excluded from ALL pairs even with DGX Station (588 GB usable).
    oversized = Point3("oversized", "Oversized 700GB", 45.0, 680.0, 700.0)
    res = compute_dual_shell([borderline, oversized], [rtx4090])
    assert res["pairs"] == []

    # Across the full catalog, every emitted pair must satisfy usable >= required and fits=True.
    full = compute_dual_shell([borderline, oversized], list(AUTHORITATIVE_CATALOG))
    for pair in full["pairs"]:
        assert pair["fits"] is True
        assert pair["hw_usable_vram_gb"] >= pair["llm_required_vram_gb"]
        assert pair["vram_headroom_gb"] >= 0.0
        assert pair["llm_id"] != "oversized"
        assert not (pair["llm_id"] == "borderline" and pair["hw_id"] == rtx4090.id)


def test_context_scaling_moe_ttft_tco_and_retailer_sources() -> None:
    vendors = {s.vendor for s in AUTHORITATIVE_CATALOG}
    for required_retailer in (
        "Costco",
        "Target",
        "Walmart",
        "Amazon",
        "Newegg",
        "B&H Photo",
        "Best Buy",
    ):
        assert required_retailer in vendors
    for s in AUTHORITATIVE_CATALOG:
        assert s.source_url.startswith("https://")
        assert s.fp16_tflops > 0

    moe = Point3("qwen4-35b-a3b", "Qwen4-35B-A3B", 25.0, 22.0, 25.0)
    dense = Point3("dense-35b", "Dense-35B", 25.0, 22.0, 25.0)
    # Longer context increases required VRAM
    assert required_vram_gb(dense, context_k=128) > required_vram_gb(dense, context_k=8)

    mac = next(s for s in AUTHORITATIVE_CATALOG if s.id == "apple-mac-studio-m4max-128")
    res_moe = compute_dual_shell([moe], [mac], context_k=32, kwh_rate=0.40)
    res_dense = compute_dual_shell([dense], [mac], context_k=32, kwh_rate=0.40)
    p_moe = res_moe["pairs"][0]
    p_dense = res_dense["pairs"][0]
    # MoE divides decode by active params -> faster tok/s than dense of same total size
    assert p_moe["est_tok_s"] > p_dense["est_tok_s"]
    assert p_moe["est_ttft_s"] > 0
    assert p_moe["tco_monthly_usd"] > 0
    assert p_moe["usd_per_1m_tokens"] > 0
    assert p_moe["breakeven_months"] is not None
    assert p_moe["hw_source_url"].startswith("https://")

    # Higher electricity rate raises monthly TCO
    res_cheap = compute_dual_shell([moe], [mac], context_k=32, kwh_rate=0.10)
    assert p_moe["tco_monthly_usd"] > res_cheap["pairs"][0]["tco_monthly_usd"]

    # Best-Fit Hosted Model m*(h) + Hosted Performance Index + Tier-Matched Break-Even
    sys_row = res_moe["systems"][0]
    assert sys_row["best_model_id"] == moe.id
    assert sys_row["hosted_intel"] == moe.score
    assert sys_row["hosted_tok_s"] > 0
    assert sys_row["hosted_perf_index"] is not None
    assert sys_row["hosted_api_tier"] == "mid"


def test_zscore_stability_anderson_icw_and_cronbach_alpha() -> None:
    # Z-score standardization has mean 0, SD 1, and zero-variance guard
    zs = _zscores([10.0, 20.0, 30.0, 40.0])
    assert abs(sum(zs)) < 1e-9
    assert _zscores([5.0, 5.0, 5.0]) == [0.0, 0.0, 0.0]
    assert _z_to_index(0.0) == 50.0

    # Anderson (2008) ICW: two nearly identical (redundant) columns get downweighted vs independent 3rd
    c1 = _zscores([1.0, 2.0, 3.0, 4.0, 5.0])
    c2 = _zscores([1.01, 2.02, 2.98, 4.01, 4.99])  # redundant with c1
    c3 = _zscores([3.0, 1.0, 5.0, 2.0, 4.0])  # independent
    w = _anderson_weights([c1, c2, c3])
    assert abs(sum(w) - 1.0) < 1e-3
    assert w[2] > w[0] and w[2] > w[1]

    # Cronbach's alpha is high for positively correlated components
    alpha = _cronbach_alpha([c1, c2])
    assert alpha is not None and alpha > 0.95

    # weight_mode="anderson" vs "manual" both populate diagnostics
    llms = [
        Point3("m1", "Model 1", 12.0, 5.0, 7.0),
        Point3("m2", "Model 2", 24.0, 30.0, 35.0),
        Point3("m3", "Model 3", 32.0, 90.0, 100.0),
    ]
    res_icw = compute_dual_shell(llms, list(AUTHORITATIVE_CATALOG), weight_mode="anderson")
    res_man = compute_dual_shell(llms, list(AUTHORITATIVE_CATALOG), weight_mode="manual")
    assert res_icw["index_breakdown"]["weight_mode"] == "anderson"
    assert res_man["index_breakdown"]["weight_mode"] == "manual"
    assert res_man["index_breakdown"]["hw_weights"] == [0.5, 0.25, 0.25]
    assert res_icw["index_breakdown"]["hw_cronbach_alpha"] is not None
    assert len(res_icw["index_breakdown"]["hw_corr"]) == 3
