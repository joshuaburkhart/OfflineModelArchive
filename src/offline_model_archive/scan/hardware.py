"""Authoritative compute-hardware catalog, periodic scan, 3D efficiency frontier, and LLM pairing.

Maintains a curated catalog of authoritative NEW all-in-one computers, pre-built workstations,
and retailer gaming/AI PCs (Apple, Framework, NVIDIA, HP, System76, Puget Systems, Dell, Lenovo,
Costco, Target, Walmart, Amazon, Newegg, B&H Photo, Best Buy) with pricing, VRAM/unified memory,
memory bandwidth (GB/s), FP16/BF16 TFLOPS, TDP & idle watts, system RAM, form factor, noise class,
availability, and canonical source_url.

Supports 4 local-compute value variables:
  1. Context length (8k / 32k / 128k): dynamically scales KV-cache VRAM (accounting for GQA/MLA)
     and decode bandwidth penalty, updating fits_on_hardware() and 3D pairs live.
  2. Prefill TTFT estimate from hardware FP16/BF16 TFLOPS.
  3. Active vs. total parameters for MoE models (decode tok/s divides by active weight bytes).
  4. 3-year TCO (36-month amortization + idle/active electricity at configurable $/kWh, default
     $0.40/kWh for Hawaii) and months-to-break-even vs. mid-tier cloud API.
"""

from __future__ import annotations

import math
import re
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from offline_model_archive.config import Config
from offline_model_archive.events import EventLog, read_json, write_json_atomic
from offline_model_archive.scan.frontier import Point3

DEFAULT_CONTEXT_K = 8
VALID_CONTEXTS_K = (8, 32, 128)
DEFAULT_KWH_RATE = 0.40  # Hawaii residential/commercial reference ($/kWh)
MID_TIER_API_PER_1M_USD = 3.00  # Blended mid-tier cloud API cost ($/1M tokens)
REF_MONTHLY_TOKENS_M = 50.0  # Reference monthly usage (50M tokens/month) for break-even


@dataclass(frozen=True)
class HardwareSystem:
    """An authoritative NEW pre-built or all-in-one compute system for local LLM inference."""

    id: str
    vendor: str
    name: str
    price_usd: float
    vram_gb: float
    mem_bw_gbs: float
    fp16_tflops: float
    tok_per_s_index: float
    system_ram_gb: float
    tdp_w: int
    idle_w: int
    form_factor: str  # mini | compact | desktop | workstation | tower
    noise_class: str  # silent | quiet | moderate | loud
    gpu_or_soc: str
    unified_memory: bool
    availability: str  # in-stock | configure-to-order | preorder
    source_url: str
    url: str = ""  # alias kept for backward compatibility


def _tok_index(mem_bw_gbs: float, unified_memory: bool) -> float:
    """Normalized decode tokens/sec index derived from memory bandwidth (GB/s)."""
    eff = 0.72 if unified_memory else 0.80
    return round((mem_bw_gbs * eff) / 10.0, 1)


def _sys(
    id: str,
    vendor: str,
    name: str,
    price_usd: float,
    vram_gb: float,
    mem_bw_gbs: float,
    fp16_tflops: float,
    system_ram_gb: float,
    tdp_w: int,
    idle_w: int,
    form_factor: str,
    noise_class: str,
    gpu_or_soc: str,
    unified_memory: bool,
    availability: str,
    source_url: str,
) -> HardwareSystem:
    return HardwareSystem(
        id=id,
        vendor=vendor,
        name=name,
        price_usd=price_usd,
        vram_gb=vram_gb,
        mem_bw_gbs=mem_bw_gbs,
        fp16_tflops=fp16_tflops,
        tok_per_s_index=_tok_index(mem_bw_gbs, unified_memory),
        system_ram_gb=system_ram_gb,
        tdp_w=tdp_w,
        idle_w=idle_w,
        form_factor=form_factor,
        noise_class=noise_class,
        gpu_or_soc=gpu_or_soc,
        unified_memory=unified_memory,
        availability=availability,
        source_url=source_url,
        url=source_url,
    )


# Authoritative NEW pre-built, all-in-one, and major-retailer systems (16 GB -> 512 GB).
AUTHORITATIVE_CATALOG: tuple[HardwareSystem, ...] = (
    # --- Apple Silicon (OEM) ---
    _sys(
        "apple-mac-mini-m4-24",
        "Apple",
        "Mac mini M4 (24 GB)",
        799,
        18,
        120,
        4.6,
        24,
        65,
        7,
        "mini",
        "silent",
        "Apple M4 (10-core GPU)",
        True,
        "in-stock",
        "https://www.apple.com/mac-mini/",
    ),
    _sys(
        "apple-mac-mini-m4pro-64",
        "Apple",
        "Mac mini M4 Pro (64 GB)",
        1999,
        48,
        273,
        9.2,
        64,
        140,
        10,
        "mini",
        "quiet",
        "Apple M4 Pro (20-core GPU)",
        True,
        "in-stock",
        "https://www.apple.com/mac-mini/",
    ),
    _sys(
        "apple-mac-studio-m4max-128",
        "Apple",
        "Mac Studio M4 Max (128 GB)",
        3499,
        96,
        546,
        18.4,
        128,
        250,
        14,
        "compact",
        "quiet",
        "Apple M4 Max (40-core GPU)",
        True,
        "in-stock",
        "https://www.apple.com/mac-studio/",
    ),
    _sys(
        "apple-mac-studio-m3ultra-256",
        "Apple",
        "Mac Studio M3 Ultra (256 GB)",
        5599,
        192,
        819,
        27.2,
        256,
        370,
        18,
        "compact",
        "quiet",
        "Apple M3 Ultra (80-core GPU)",
        True,
        "in-stock",
        "https://www.apple.com/mac-studio/",
    ),
    _sys(
        "apple-mac-studio-m3ultra-512",
        "Apple",
        "Mac Studio M3 Ultra (512 GB)",
        9499,
        384,
        819,
        27.2,
        512,
        370,
        20,
        "compact",
        "quiet",
        "Apple M3 Ultra (80-core GPU)",
        True,
        "configure-to-order",
        "https://www.apple.com/mac-studio/",
    ),
    # --- Framework / NVIDIA / HP / Dell / Lenovo / System76 / Puget (OEMs) ---
    _sys(
        "framework-desktop-128",
        "Framework",
        "Framework Desktop Ryzen AI Max+ 395 (128 GB)",
        1999,
        96,
        256,
        25.0,
        128,
        120,
        18,
        "compact",
        "quiet",
        "AMD Radeon 8060S (Strix Halo)",
        True,
        "in-stock",
        "https://frame.work/desktop",
    ),
    _sys(
        "nvidia-dgx-spark-128",
        "NVIDIA",
        "NVIDIA DGX Spark (128 GB)",
        3999,
        96,
        273,
        125.0,
        128,
        170,
        20,
        "mini",
        "quiet",
        "NVIDIA GB10 Grace Blackwell",
        True,
        "in-stock",
        "https://www.nvidia.com/en-us/products/workstations/dgx-spark/",
    ),
    _sys(
        "hp-z2-mini-g1a-128",
        "HP",
        "HP Z2 Mini G1a (128 GB)",
        2699,
        96,
        256,
        25.0,
        128,
        120,
        18,
        "mini",
        "quiet",
        "AMD Radeon 8060S (Strix Halo)",
        True,
        "in-stock",
        "https://www.hp.com/us-en/workstations/z2-mini-a.html",
    ),
    _sys(
        "system76-thelio-rtx5090",
        "System76",
        "System76 Thelio Mira (RTX 5090 32 GB)",
        4199,
        32,
        1792,
        104.8,
        64,
        575,
        65,
        "desktop",
        "moderate",
        "NVIDIA RTX 5090 (32 GB)",
        False,
        "configure-to-order",
        "https://system76.com/desktops",
    ),
    _sys(
        "system76-thelio-mega-2x5090",
        "System76",
        "System76 Thelio Mega (2× RTX 5090 64 GB)",
        7899,
        64,
        1792,
        209.6,
        128,
        1150,
        110,
        "workstation",
        "loud",
        "2× NVIDIA RTX 5090 (64 GB)",
        False,
        "configure-to-order",
        "https://system76.com/desktops/mega",
    ),
    _sys(
        "puget-rtx-pro-6000-96",
        "Puget Systems",
        "Puget Workstation (RTX PRO 6000 96 GB)",
        11900,
        96,
        1792,
        125.0,
        128,
        600,
        85,
        "workstation",
        "moderate",
        "NVIDIA RTX PRO 6000 Blackwell (96 GB)",
        False,
        "configure-to-order",
        "https://www.pugetsystems.com/solutions/ai-and-hpc-workstations/",
    ),
    _sys(
        "puget-2x-rtx-pro-6000-192",
        "Puget Systems",
        "Puget Workstation (2× RTX PRO 6000 192 GB)",
        21500,
        192,
        1792,
        250.0,
        256,
        1200,
        140,
        "tower",
        "loud",
        "2× NVIDIA RTX PRO 6000 Blackwell (192 GB)",
        False,
        "configure-to-order",
        "https://www.pugetsystems.com/solutions/ai-and-hpc-workstations/",
    ),
    _sys(
        "dell-pro-max-gb10-128",
        "Dell",
        "Dell Pro Max with GB10 (128 GB)",
        4199,
        96,
        273,
        125.0,
        128,
        170,
        20,
        "mini",
        "quiet",
        "NVIDIA GB10 Grace Blackwell",
        True,
        "in-stock",
        "https://www.dell.com/en-us/shop/dell-desktop-computers/scr/desktops",
    ),
    _sys(
        "dell-precision-rtx4090-24",
        "Dell",
        "Dell Precision 5860 (RTX 4090 24 GB)",
        3499,
        24,
        1008,
        82.6,
        64,
        450,
        60,
        "workstation",
        "moderate",
        "NVIDIA RTX 4090 (24 GB)",
        False,
        "in-stock",
        "https://www.dell.com/en-us/shop/dell-desktop-computers/scr/desktops",
    ),
    _sys(
        "lenovo-thinkstation-pgx-128",
        "Lenovo",
        "Lenovo ThinkStation PGX (128 GB)",
        4099,
        96,
        273,
        125.0,
        128,
        170,
        20,
        "mini",
        "quiet",
        "NVIDIA GB10 Grace Blackwell",
        True,
        "in-stock",
        "https://www.lenovo.com/us/en/workstations/",
    ),
    _sys(
        "lenovo-thinkstation-p5-rtx5080-16",
        "Lenovo",
        "Lenovo ThinkStation P5 (RTX 5080 16 GB)",
        2499,
        16,
        960,
        56.3,
        64,
        360,
        55,
        "workstation",
        "moderate",
        "NVIDIA RTX 5080 (16 GB)",
        False,
        "in-stock",
        "https://www.lenovo.com/us/en/workstations/",
    ),
    # --- Major Retailer Pre-Built Gaming & AI PCs (NEW hardware only) ---
    _sys(
        "costco-msi-aegis-rtx5080-16",
        "Costco",
        "MSI Aegis ZS2 Gaming Desktop (RTX 5080 16 GB)",
        2199,
        16,
        960,
        56.3,
        32,
        420,
        55,
        "tower",
        "moderate",
        "NVIDIA RTX 5080 (16 GB)",
        False,
        "in-stock",
        "https://www.costco.com/gaming-computers.html",
    ),
    _sys(
        "bestbuy-cyberpowerpc-rtx5090-32",
        "Best Buy",
        "CyberPowerPC Gamer Supreme (RTX 5090 32 GB)",
        3699,
        32,
        1792,
        104.8,
        64,
        600,
        65,
        "tower",
        "moderate",
        "NVIDIA RTX 5090 (32 GB)",
        False,
        "in-stock",
        "https://www.bestbuy.com/site/pc-gaming/gaming-desktops/pcmcat287600050002.c",
    ),
    _sys(
        "newegg-abs-eurus-rtx5080-16",
        "Newegg",
        "ABS Eurus Aqua Gaming PC (RTX 5080 16 GB)",
        2299,
        16,
        960,
        56.3,
        32,
        400,
        55,
        "tower",
        "moderate",
        "NVIDIA RTX 5080 (16 GB)",
        False,
        "in-stock",
        "https://www.newegg.com/Gaming-Desktops/SubCategory/ID-3742",
    ),
    _sys(
        "bhphoto-asus-rog-rtx5090-32",
        "B&H Photo",
        "ASUS ROG G700 Gaming Desktop (RTX 5090 32 GB)",
        3899,
        32,
        1792,
        104.8,
        64,
        600,
        65,
        "tower",
        "moderate",
        "NVIDIA RTX 5090 (32 GB)",
        False,
        "in-stock",
        "https://www.bhphotovideo.com/c/buy/gaming-desktop-computers/ci/34973",
    ),
    _sys(
        "amazon-ibuypower-y60-rtx5070ti-16",
        "Amazon",
        "iBUYPOWER Y60 Gaming PC (RTX 5070 Ti 16 GB)",
        1799,
        16,
        896,
        43.9,
        32,
        350,
        50,
        "tower",
        "moderate",
        "NVIDIA RTX 5070 Ti (16 GB)",
        False,
        "in-stock",
        "https://www.amazon.com/s?k=rtx+5070+ti+gaming+pc",
    ),
    _sys(
        "walmart-skytech-prism-rtx5070ti-16",
        "Walmart",
        "Skytech Prism Gaming PC (RTX 5070 Ti 16 GB)",
        1749,
        16,
        896,
        43.9,
        32,
        350,
        50,
        "tower",
        "moderate",
        "NVIDIA RTX 5070 Ti (16 GB)",
        False,
        "in-stock",
        "https://www.walmart.com/browse/electronics/gaming-desktops/3944_3951_7052607_1849032",
    ),
    _sys(
        "target-ibuypower-slate-rtx5060ti-16",
        "Target",
        "iBUYPOWER Slate Gaming PC (RTX 5060 Ti 16 GB)",
        1299,
        16,
        448,
        23.7,
        32,
        250,
        45,
        "tower",
        "quiet",
        "NVIDIA RTX 5060 Ti (16 GB)",
        False,
        "in-stock",
        "https://www.target.com/c/gaming-desktops-computers-office-electronics/-/N-5xt78",
    ),
)


def hardware_report_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "hardware_scan.json"


# ---------------- Model architecture & KV-cache / MoE helpers ----------------
def infer_model_arch(llm: Point3) -> dict[str, float]:
    """Infer (total_params_b, active_params_b, kv_gb_per_8k) for an LLM from its id/name/size.

    - Recognizes explicit MoE tags like ``15B-A2.5B`` or ``35B-A3B`` and known MoE/MLA families
      (DeepSeek MLA, Qwen/MiniMax/Ling/Ergo MoE).
    - ``kv_gb_per_8k`` reflects GQA/MLA compression (DeepSeek MLA ~0.05x, GQA ~0.25x).
    """
    text = f"{llm.id} {llm.name}".lower()
    # Explicit MoE pattern: e.g. "35b-a3b", "15b-a2.5b"
    m_moe = re.search(r"(\d+(?:\.\d+)?)b[-_ ]+a(\d+(?:\.\d+)?)b", text)
    if m_moe:
        total_b = float(m_moe.group(1))
        active_b = float(m_moe.group(2))
        kv_per_8k = round(max(0.25, active_b * 0.045), 2)
        return {"total_params_b": total_b, "active_params_b": active_b, "kv_gb_per_8k": kv_per_8k}

    # Known MLA / MoE families without explicit -AxB suffix in name
    if "deepseek" in text:
        total_b = max(llm.storage_gb * 1.9, 100.0)
        active_b = round(total_b * 0.06, 1)  # DeepSeek MoE ~6% active, MLA tiny KV cache
        return {
            "total_params_b": round(total_b, 1),
            "active_params_b": active_b,
            "kv_gb_per_8k": 0.35,
        }
    if any(k in text for k in ("minimax", "ling", "flash-next", "ergo", "mimo")):
        total_b = max(llm.storage_gb * 1.6, 40.0)
        active_b = round(total_b * 0.12, 1)  # Sparse MoE ~12% active
        return {
            "total_params_b": round(total_b, 1),
            "active_params_b": active_b,
            "kv_gb_per_8k": round(max(0.5, active_b * 0.04), 2),
        }

    # Dense model: extract parameter count if present, else estimate from storage_gb (~0.65 GB/B at Q4-Q5)
    m_dense = re.search(r"(\d+(?:\.\d+)?)b\b", text)
    total_b = float(m_dense.group(1)) if m_dense else round(max(1.0, llm.storage_gb / 0.65), 1)
    kv_per_8k = round(max(0.2, total_b * 0.045), 2)  # GQA ~0.045 GB per B params per 8k context
    return {"total_params_b": total_b, "active_params_b": total_b, "kv_gb_per_8k": kv_per_8k}


def usable_vram_gb(hw: HardwareSystem) -> float:
    """Realistic usable GPU/unified memory (GB) after OS, driver, and CUDA/Metal context reserve."""
    if hw.unified_memory:
        return round(min(hw.vram_gb, hw.system_ram_gb * 0.75), 1)
    reserve = min(2.0, hw.vram_gb * 0.08)
    return round(max(0.0, hw.vram_gb - reserve), 1)


def required_vram_gb(llm: Point3, context_k: int = DEFAULT_CONTEXT_K) -> float:
    """Realistic runtime memory required for an LLM (GB) at ``context_k`` (8 / 32 / 128k).

    Base ``llm.vram_gb`` covers weights + minimal 8k context. We add 10% allocator/fragmentation
    margin + 1.0 GB runtime buffer + extra KV cache for contexts beyond 8k (accounting for GQA/MLA).
    """
    arch = infer_model_arch(llm)
    extra_ctx_chunks = max(0.0, (context_k - 8) / 8.0)
    extra_kv_gb = extra_ctx_chunks * arch["kv_gb_per_8k"]
    return round(llm.vram_gb * 1.10 + 1.0 + extra_kv_gb, 1)


def fits_on_hardware(llm: Point3, hw: HardwareSystem, context_k: int = DEFAULT_CONTEXT_K) -> bool:
    """Strict monotonic fit constraint: True iff the LLM genuinely fits in usable hardware memory."""
    return usable_vram_gb(hw) >= required_vram_gb(llm, context_k=context_k)


def compute_tco_and_breakeven(
    hw: HardwareSystem,
    est_tok_s: float,
    kwh_rate: float = DEFAULT_KWH_RATE,
) -> dict[str, float | None]:
    """3-year TCO (36-mo amortization + idle/active electricity) & cloud API break-even."""
    amort_monthly = hw.price_usd / 36.0
    # 4 h/day active inference + 20 h/day idle over 30 days/month
    monthly_kwh = ((hw.tdp_w * 4.0 + hw.idle_w * 20.0) * 30.0) / 1000.0
    elec_monthly = monthly_kwh * kwh_rate
    tco_monthly = amort_monthly + elec_monthly

    # Effective monthly token throughput at 4 h/day active (capped at realistic 50% duty factor)
    monthly_tokens_m = max(0.1, (est_tok_s * 3600.0 * 4.0 * 30.0 * 0.5) / 1e6)
    usd_per_1m_local = tco_monthly / min(monthly_tokens_m, REF_MONTHLY_TOKENS_M)

    # Break-even vs. mid-tier cloud API ($3.00/1M tokens at 50M tok/mo = $150/mo)
    api_monthly = REF_MONTHLY_TOKENS_M * MID_TIER_API_PER_1M_USD
    net_monthly_savings = api_monthly - elec_monthly
    breakeven_months = (
        round(hw.price_usd / net_monthly_savings, 1) if net_monthly_savings > 0 else None
    )

    return {
        "tco_monthly_usd": round(tco_monthly, 2),
        "elec_monthly_usd": round(elec_monthly, 2),
        "usd_per_1m_tokens": round(usd_per_1m_local, 2),
        "breakeven_months": breakeven_months,
    }


# ---------------- 3D Compute Hardware Efficiency Frontier ----------------
def hw_dominates(b: HardwareSystem, a: HardwareSystem) -> bool:
    """``b`` is at least as good as ``a`` on price (lower), VRAM (higher), and tok/s (higher)."""
    no_worse = (
        b.price_usd <= a.price_usd
        and b.vram_gb >= a.vram_gb
        and b.tok_per_s_index >= a.tok_per_s_index
    )
    better = (
        b.price_usd < a.price_usd or b.vram_gb > a.vram_gb or b.tok_per_s_index > a.tok_per_s_index
    )
    return no_worse and better


def hw_pareto(systems: Iterable[HardwareSystem]) -> list[HardwareSystem]:
    """Non-dominated hardware systems forming the 3D Compute Hardware Efficiency Frontier."""
    items = list(systems)
    return [s for s in items if not any(hw_dominates(q, s) for q in items if q is not s)]


def hw_envelope(systems: Iterable[HardwareSystem]) -> dict[str, list[Any]]:
    """Staircase frontier surface: max tok/s index reachable within price <= x and VRAM >= y."""
    items = list(systems)
    xs = sorted({s.price_usd for s in items})
    ys = sorted({s.vram_gb for s in items})
    z = [
        [
            max(
                (s.tok_per_s_index for s in items if s.price_usd <= x and s.vram_gb >= y),
                default=None,
            )
            for y in ys
        ]
        for x in xs
    ]
    return {"xs": xs, "ys": ys, "z": z}


# ---------------- Dual-shell orientation & value pairing ----------------
def _log_range(vals: list[float], pad_frac: float = 0.06) -> tuple[float, float]:
    logs = [math.log10(max(v, 0.1)) for v in vals]
    lo, hi = min(logs), max(logs)
    span = hi - lo
    return (lo - span * pad_frac - 0.05, hi + span * pad_frac + 0.05)


def _norm(val: float, lo: float, hi: float) -> float:
    if hi <= lo:
        return 0.0
    return (val - lo) / (hi - lo) - 0.5


def compute_dual_shell(
    llm_points: list[Point3],
    systems: list[HardwareSystem],
    *,
    llm_urls: dict[str, str] | None = None,
    context_k: int = DEFAULT_CONTEXT_K,
    kwh_rate: float = DEFAULT_KWH_RATE,
    near_tie_ratio: float = 0.15,
    max_pairs: int = 8,
) -> dict[str, Any]:
    """Build hardware frontier payload + closest LLM<->hardware value pairs across the two shells."""
    ctx_k = context_k if context_k in VALID_CONTEXTS_K else DEFAULT_CONTEXT_K
    rate = max(0.0, float(kwh_rate))
    urls = llm_urls or {}

    shell_hw = hw_pareto(systems)
    shell_hw_ids = {s.id for s in shell_hw}
    hw_dicts = [
        {
            **asdict(s),
            "usable_vram_gb": usable_vram_gb(s),
            "tco_monthly_usd": compute_tco_and_breakeven(s, s.tok_per_s_index, rate)[
                "tco_monthly_usd"
            ],
            "on_shell": s.id in shell_hw_ids,
            "inside_shell": s.id not in shell_hw_ids,
        }
        for s in systems
    ]
    surface = hw_envelope(systems)

    if not llm_points or not systems:
        return {
            "systems": hw_dicts,
            "surface": surface,
            "pairs": [],
            "near_tie_threshold": None,
            "context_k": ctx_k,
            "kwh_rate": rate,
        }

    llm_x_range = _log_range([p.storage_gb for p in llm_points])
    hw_x_range = _log_range([s.price_usd for s in systems])
    shared_y_range = _log_range([p.vram_gb for p in llm_points] + [s.vram_gb for s in systems])

    llm_scores = [p.score for p in llm_points]
    llm_z_range = (max(0.0, min(llm_scores) - 3.0), max(llm_scores) + 3.0)

    hw_toks = [s.tok_per_s_index for s in systems]
    hw_z_range = (max(0.0, min(hw_toks) - 5.0), max(hw_toks) + 5.0)

    llm_shell_ids = {p.id for p in llm_points if p.archived}
    cand_llms = [p for p in llm_points if p.id in llm_shell_ids] or llm_points
    cand_hws = shell_hw or systems

    # Representative prefill prompt length for TTFT at selected context
    prompt_tokens = {8: 2048, 32: 4096, 128: 8192}[ctx_k]

    raw_pairs: list[dict[str, Any]] = []
    for llm in cand_llms:
        arch = infer_model_arch(llm)
        active_ratio = min(1.0, arch["active_params_b"] / max(arch["total_params_b"], 0.1))
        active_weight_gb = max(0.5, llm.storage_gb * active_ratio)
        kv_read_gb = (ctx_k / 8.0) * arch["kv_gb_per_8k"] * 0.5  # average half-full context
        req_vram = required_vram_gb(llm, context_k=ctx_k)

        lx = _norm(math.log10(max(llm.storage_gb, 0.1)), *llm_x_range)
        ly = _norm(math.log10(max(llm.vram_gb, 0.1)), *shared_y_range)
        lz = _norm(llm.score, *llm_z_range)

        for hw in cand_hws:
            avail_vram = usable_vram_gb(hw)
            if not fits_on_hardware(llm, hw, context_k=ctx_k):
                continue  # strict monotonic fit at selected context length
            hx = _norm(math.log10(max(hw.price_usd, 1.0)), *hw_x_range)
            hy = _norm(math.log10(max(hw.vram_gb, 0.1)), *shared_y_range)
            hz = -_norm(hw.tok_per_s_index, *hw_z_range)
            dist = math.sqrt((lx - hx) ** 2 + (ly - hy) ** 2 + (lz - hz) ** 2)
            headroom_gb = round(avail_vram - req_vram, 1)

            # Decode tok/s divides by active parameter bytes + KV cache read per token
            eff_bw = hw.mem_bw_gbs * (0.72 if hw.unified_memory else 0.80)
            est_tok_s = round(eff_bw / max(active_weight_gb + kv_read_gb, 0.5), 1)

            # Prefill TTFT (s) from FP16/BF16 TFLOPS (45% MFU)
            est_ttft_s = round(
                (2.0 * arch["active_params_b"] * prompt_tokens)
                / max(hw.fp16_tflops * 1000.0 * 0.45, 1.0),
                2,
            )

            tco = compute_tco_and_breakeven(hw, est_tok_s, kwh_rate=rate)
            value_score = round(
                (llm.score * math.sqrt(max(est_tok_s, 0.1))) / (hw.price_usd / 1000.0), 2
            )
            raw_pairs.append(
                {
                    "llm_id": llm.id,
                    "llm_name": llm.name,
                    "llm_source_url": urls.get(llm.id, ""),
                    "llm_score": llm.score,
                    "llm_vram_gb": round(llm.vram_gb, 1),
                    "llm_required_vram_gb": req_vram,
                    "llm_active_params_b": arch["active_params_b"],
                    "llm_total_params_b": arch["total_params_b"],
                    "hw_id": hw.id,
                    "hw_name": hw.name,
                    "hw_vendor": hw.vendor,
                    "hw_source_url": hw.source_url,
                    "hw_price_usd": hw.price_usd,
                    "hw_vram_gb": hw.vram_gb,
                    "hw_usable_vram_gb": avail_vram,
                    "hw_fp16_tflops": hw.fp16_tflops,
                    "hw_tok_per_s_index": hw.tok_per_s_index,
                    "est_tok_s": est_tok_s,
                    "est_ttft_s": est_ttft_s,
                    "vram_headroom_gb": headroom_gb,
                    "tco_monthly_usd": tco["tco_monthly_usd"],
                    "usd_per_1m_tokens": tco["usd_per_1m_tokens"],
                    "breakeven_months": tco["breakeven_months"],
                    "fits": True,
                    "distance": round(dist, 4),
                    "value_score": value_score,
                }
            )

    raw_pairs.sort(key=lambda r: (r["distance"], -r["value_score"]))
    if not raw_pairs:
        return {
            "systems": hw_dicts,
            "surface": surface,
            "pairs": [],
            "near_tie_threshold": None,
            "context_k": ctx_k,
            "kwh_rate": rate,
        }

    best_dist = raw_pairs[0]["distance"]
    threshold = round(best_dist * (1.0 + near_tie_ratio), 4)
    top_pairs = raw_pairs[:max_pairs]
    for rank, pair in enumerate(top_pairs, start=1):
        pair["rank"] = rank
        pair["near_tie"] = pair["distance"] <= threshold

    return {
        "systems": hw_dicts,
        "surface": surface,
        "pairs": top_pairs,
        "near_tie_threshold": threshold,
        "context_k": ctx_k,
        "kwh_rate": rate,
        "ranges": {
            "hw_x": list(hw_x_range),
            "hw_z": list(hw_z_range),
        },
    }


# ---------------- Periodic Hardware Scan ----------------
def _probe_url(url: str, timeout: float = 4.0) -> str:
    """Lightweight HEAD/GET availability check; never raises."""
    req = urllib.request.Request(
        url,
        method="HEAD",
        headers={"User-Agent": "offline-model-archive/hardware-scan"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return "reachable" if 200 <= resp.status < 400 else f"http-{resp.status}"
    except (urllib.error.URLError, TimeoutError, OSError):
        return "unverified"


def load_hardware_systems(cfg: Config) -> tuple[list[HardwareSystem], str | None]:
    """Load systems from the latest hardware scan report, falling back to AUTHORITATIVE_CATALOG."""
    report: dict[str, Any] | None = read_json(hardware_report_path(cfg), None)
    if report and report.get("systems"):
        out: list[HardwareSystem] = []
        for row in report["systems"]:
            try:
                src = str(row.get("source_url") or row.get("url") or "")
                out.append(
                    HardwareSystem(
                        id=row["id"],
                        vendor=row["vendor"],
                        name=row["name"],
                        price_usd=float(row["price_usd"]),
                        vram_gb=float(row["vram_gb"]),
                        mem_bw_gbs=float(row["mem_bw_gbs"]),
                        fp16_tflops=float(row["fp16_tflops"]),
                        tok_per_s_index=float(row["tok_per_s_index"]),
                        system_ram_gb=float(row["system_ram_gb"]),
                        tdp_w=int(row["tdp_w"]),
                        idle_w=int(row["idle_w"]),
                        form_factor=str(row["form_factor"]),
                        noise_class=str(row["noise_class"]),
                        gpu_or_soc=str(row["gpu_or_soc"]),
                        unified_memory=bool(row["unified_memory"]),
                        availability=str(row["availability"]),
                        source_url=src,
                        url=src,
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        if out:
            return out, report.get("scanned_at")
    return list(AUTHORITATIVE_CATALOG), None


def run_hardware_scan(cfg: Config, *, probe_urls: bool = True) -> dict[str, Any]:
    """Run the periodic compute-hardware scan and persist ``_manager/hardware_scan.json``."""
    systems = list(AUTHORITATIVE_CATALOG)
    shell = hw_pareto(systems)
    shell_ids = {s.id for s in shell}

    from offline_model_archive.scan.store import write_scan_status

    vendor_status: dict[str, str] = {}
    if probe_urls:
        seen_urls: dict[str, str] = {}
        unique_vendors = list(dict.fromkeys(s.vendor for s in systems))
        for idx, s in enumerate(systems, start=1):
            if s.source_url not in seen_urls:
                write_scan_status(
                    cfg,
                    active=True,
                    phase="hardware",
                    source=f"{s.vendor} ({s.name})",
                    done=min(idx, len(unique_vendors)),
                    total=len(unique_vendors),
                )
                seen_urls[s.source_url] = _probe_url(s.source_url)
            vendor_status[s.vendor] = seen_urls[s.source_url]

    scanned_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    report: dict[str, Any] = {
        "scanned_at": scanned_at,
        "count": len(systems),
        "frontier_count": len(shell),
        "vendors": sorted({s.vendor for s in systems}),
        "vendor_status": vendor_status,
        "systems": [
            {
                **asdict(s),
                "usable_vram_gb": usable_vram_gb(s),
                "on_shell": s.id in shell_ids,
                "inside_shell": s.id not in shell_ids,
            }
            for s in systems
        ],
        "surface": hw_envelope(systems),
    }

    if cfg.paths.available():
        write_json_atomic(hardware_report_path(cfg), report)
        EventLog(cfg.paths.events).emit(
            "HWSCAN",
            "-",
            f"hardware scan done: {len(systems)} systems across {len(report['vendors'])} vendors, "
            f"{len(shell)} on efficiency frontier",
        )
    return report
