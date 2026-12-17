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
        "https://system76.com/desktops",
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
        "https://www.amazon.com/s?k=iBUYPOWER+Y60+RTX+5070+Ti+gaming+pc",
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
        "https://www.target.com/s?searchTerm=ibuypower+slate+gaming+desktop",
    ),
    # --- Additional Authoritative PC / AI Workstation Builders (NEW hardware only) ---
    _sys(
        "microcenter-powerspec-g723-rtx5080-16",
        "Micro Center",
        "PowerSpec G723 Gaming PC (RTX 5080 16 GB)",
        2299,
        16,
        960,
        56.3,
        64,
        420,
        55,
        "tower",
        "moderate",
        "NVIDIA RTX 5080 (16 GB)",
        False,
        "in-stock",
        "https://www.microcenter.com/site/brands/powerspec.aspx",
    ),
    _sys(
        "lambda-vector-one-rtxpro6000-96",
        "Lambda Labs",
        "Lambda Vector One (RTX PRO 6000 96 GB)",
        12499,
        96,
        1792,
        125.0,
        128,
        650,
        90,
        "workstation",
        "moderate",
        "NVIDIA RTX PRO 6000 Blackwell (96 GB)",
        False,
        "configure-to-order",
        "https://lambda.ai/",
    ),
    _sys(
        "tinygrad-tinybox-green-v2-128",
        "tinygrad",
        "TinyBox Green v2 (4× RTX 5090 128 GB)",
        25000,
        128,
        1792,
        419.2,
        192,
        2200,
        180,
        "workstation",
        "loud",
        "4× NVIDIA RTX 5090 (128 GB)",
        False,
        "preorder",
        "https://tinygrad.org/#tinybox",
    ),
    _sys(
        "maingear-mg1-rtx5090-32",
        "Maingear",
        "MAINGEAR MG-1 Ultimate (RTX 5090 32 GB)",
        4499,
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
        "configure-to-order",
        "https://maingear.com/collections/gaming-desktops",
    ),
    _sys(
        "corsair-vengeance-i8200-rtx5090-32",
        "Corsair",
        "CORSAIR VENGEANCE i8200 (RTX 5090 32 GB)",
        4699,
        32,
        1792,
        104.8,
        64,
        620,
        65,
        "tower",
        "moderate",
        "NVIDIA RTX 5090 (32 GB)",
        False,
        "in-stock",
        "https://www.corsair.com/us/en/c/gaming-computers",
    ),
    _sys(
        "cyberpowerpc-creator-rtx5090-32",
        "CyberPowerPC",
        "CyberPowerPC Creator Ultimate (RTX 5090 32 GB)",
        3999,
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
        "configure-to-order",
        "https://www.cyberpowerpc.com/category/gaming-pcs/",
    ),
    _sys(
        "msi-vision-elite-rs-rtx5090-32",
        "MSI",
        "MSI Vision Elite RS AI (RTX 5090 32 GB)",
        4299,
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
        "https://us.msi.com/Desktops",
    ),
    # --- NVIDIA DGX / OEM GB10 & AMD Strix Halo (Ryzen AI Max+ 395 128 GB) ---
    _sys(
        "asus-ascent-gx10-128",
        "ASUS",
        "ASUS Ascent GX10 (GB10 128 GB)",
        3799,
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
        "https://www.asus.com/us/displays-desktops/nucs/all-series/",
    ),
    _sys(
        "msi-edgexpert-gb10-128",
        "MSI",
        "MSI EdgeXpert (GB10 128 GB)",
        3899,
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
        "https://www.msi.com/Desktops",
    ),
    _sys(
        "nvidia-dgx-station-gb300",
        "NVIDIA",
        "NVIDIA DGX Station (GB300 784 GB)",
        100000,
        588,
        8000,
        2000.0,
        784,
        1500,
        180,
        "workstation",
        "moderate",
        "NVIDIA GB300 Grace Blackwell Ultra",
        True,
        "configure-to-order",
        "https://www.nvidia.com/en-us/products/workstations/dgx-station/",
    ),
    _sys(
        "gmktec-evo-x2-strix-halo-128",
        "GMKtec",
        "GMKtec EVO-X2 Ryzen AI Max+ 395 (128 GB)",
        1899,
        96,
        256,
        25.0,
        128,
        120,
        16,
        "mini",
        "quiet",
        "AMD Radeon 8060S (Strix Halo)",
        True,
        "in-stock",
        "https://www.gmktec.com/",
    ),
    _sys(
        "minisforum-ms-s1-max-128",
        "Minisforum",
        "Minisforum MS-S1 Max Ryzen AI Max+ 395 (128 GB)",
        2199,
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
        "https://www.minisforum.com/",
    ),
    _sys(
        "beelink-gtr9-pro-128",
        "Beelink",
        "Beelink GTR9 Pro Ryzen AI Max+ 395 (128 GB)",
        1999,
        96,
        256,
        25.0,
        128,
        120,
        16,
        "mini",
        "quiet",
        "AMD Radeon 8060S (Strix Halo)",
        True,
        "in-stock",
        "https://www.bee-link.com/",
    ),
)

# Authoritative Top 10 LLM Repositories & Top 10 LLM Benchmarking Sites.
TOP_10_LLM_REPOS: tuple[dict[str, str], ...] = (
    {"name": "Hugging Face Hub", "url": "https://huggingface.co/models"},
    {"name": "GitHub", "url": "https://github.com/"},
    {"name": "ModelScope", "url": "https://modelscope.cn/models"},
    {"name": "Ollama Library", "url": "https://ollama.com/library"},
    {"name": "Kaggle Models", "url": "https://www.kaggle.com/models"},
    {"name": "Together AI", "url": "https://www.together.ai/models"},
    {"name": "DeepInfra", "url": "https://deepinfra.com/models"},
    {"name": "Fireworks AI", "url": "https://fireworks.ai/models"},
    {"name": "Replicate", "url": "https://replicate.com/explore"},
    {"name": "RunPod", "url": "https://www.runpod.io/"},
)

TOP_10_LLM_BENCHMARKS: tuple[dict[str, str], ...] = (
    {"name": "LMArena", "url": "https://lmarena.ai/"},
    {"name": "Artificial Analysis", "url": "https://artificialanalysis.ai/"},
    {"name": "LiveBench", "url": "https://livebench.ai/"},
    {"name": "LiveCodeBench", "url": "https://livecodebench.github.io/"},
    {"name": "SWE-bench", "url": "https://www.swebench.com/"},
    {"name": "BenchLM", "url": "https://benchlm.com/"},
    {"name": "LLM Stats", "url": "https://llm-stats.com/"},
    {"name": "Onyx AI Leaderboard", "url": "https://www.onyx.app/"},
    {
        "name": "BenchLeader",
        "url": "https://huggingface.co/spaces/open-llm-leaderboard/open_llm_leaderboard",
    },
    {"name": "Epoch AI", "url": "https://epoch.ai/data/ai-models"},
)

AUTHORITATIVE_LLM_SOURCES: tuple[dict[str, str], ...] = (
    *({"name": r["name"], "kind": "repo", "url": r["url"]} for r in TOP_10_LLM_REPOS),
    *({"name": b["name"], "kind": "benchmark", "url": b["url"]} for b in TOP_10_LLM_BENCHMARKS),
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


def api_tier_for_score(score: float) -> tuple[str, float]:
    """Map an LLM's intelligence score to its matching cloud API pricing tier ($/1M blended tokens)."""
    if score >= 30.0:
        return ("frontier", 10.00)
    if score >= 20.0:
        return ("mid", 3.00)
    return ("budget", 0.60)


def compute_tco_and_breakeven(
    hw: HardwareSystem,
    est_tok_s: float,
    kwh_rate: float = DEFAULT_KWH_RATE,
    *,
    api_per_1m_usd: float = MID_TIER_API_PER_1M_USD,
) -> dict[str, float | None]:
    """3-year TCO (36-mo amortization + idle/active electricity) & tier-matched cloud API break-even."""
    amort_monthly = hw.price_usd / 36.0
    # 4 h/day active inference + 20 h/day idle over 30 days/month
    monthly_kwh = ((hw.tdp_w * 4.0 + hw.idle_w * 20.0) * 30.0) / 1000.0
    elec_monthly = monthly_kwh * kwh_rate
    tco_monthly = amort_monthly + elec_monthly

    # Effective monthly token throughput at 4 h/day active (capped at realistic 50% duty factor)
    monthly_tokens_m = max(0.1, (est_tok_s * 3600.0 * 4.0 * 30.0 * 0.5) / 1e6)
    usd_per_1m_local = tco_monthly / min(monthly_tokens_m, REF_MONTHLY_TOKENS_M)

    # Break-even vs. tier-matched cloud API at 50M tok/mo reference usage
    api_monthly = REF_MONTHLY_TOKENS_M * api_per_1m_usd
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


VALID_WEIGHT_MODES = ("anderson", "manual")


def _zscores(vals: list[float]) -> list[float]:
    """Kling-Liebman-Katz z-score standardization (mean 0, SD 1, safe zero-variance guard)."""
    n = len(vals)
    if n == 0:
        return []
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / n
    sd = math.sqrt(var)
    if sd <= 1e-12:
        return [0.0 for _ in vals]
    return [(v - mean) / sd for v in vals]


def _z_to_index(z: float) -> float:
    """Map composite z-score to outlier-resistant 0-100 scale (median/mean=50, 1 SD=15 pts)."""
    return round(max(0.0, min(100.0, 50.0 + 15.0 * z)), 1)


def _corr_matrix(cols: list[list[float]]) -> list[list[float]]:
    """Pairwise correlation matrix for standardized z-score columns."""
    k = len(cols)
    if k == 0 or not cols[0]:
        return []
    n = len(cols[0])
    out: list[list[float]] = []
    for i in range(k):
        row: list[float] = []
        for j in range(k):
            if i == j:
                row.append(1.0)
            else:
                r = sum(cols[i][m] * cols[j][m] for m in range(n)) / n
                row.append(round(max(-1.0, min(1.0, r)), 3))
        out.append(row)
    return out


def _invert_matrix(mat: list[list[float]]) -> list[list[float]]:
    """Gauss-Jordan inversion for small square matrices."""
    k = len(mat)
    aug = [mat[i][:] + [1.0 if i == j else 0.0 for j in range(k)] for i in range(k)]
    for col in range(k):
        piv = max(range(col, k), key=lambda r: abs(aug[r][col]))
        aug[col], aug[piv] = aug[piv], aug[col]
        diag = aug[col][col]
        if abs(diag) < 1e-12:
            diag = 1e-12
        aug[col] = [x / diag for x in aug[col]]
        for r in range(k):
            if r != col:
                fac = aug[r][col]
                aug[r] = [aug[r][c] - fac * aug[col][c] for c in range(2 * k)]
    return [row[k:] for row in aug]


def _anderson_weights(cols: list[list[float]], ridge: float = 0.05) -> list[float]:
    """Anderson (2008) inverse-covariance weighting: proportional to row sums of (Sigma + ridge*I)^-1."""
    k = len(cols)
    if k == 0:
        return []
    if k == 1 or not cols[0] or len(cols[0]) < 2:
        return [round(1.0 / k, 4)] * k
    sigma = _corr_matrix(cols)
    reg = [[sigma[i][j] + (ridge if i == j else 0.0) for j in range(k)] for i in range(k)]
    inv = _invert_matrix(reg)
    raw_w = [max(0.01, sum(inv[i])) for i in range(k)]
    total = sum(raw_w) or 1.0
    return [round(w / total, 4) for w in raw_w]


def _cronbach_alpha(cols: list[list[float]]) -> float | None:
    """Cronbach's alpha internal consistency diagnostic across k standardized components."""
    k = len(cols)
    if k < 2 or not cols[0] or len(cols[0]) < 2:
        return None
    n = len(cols[0])
    comp_vars = [sum((x - (sum(c) / n)) ** 2 for x in c) / n for c in cols]
    totals = [sum(cols[j][i] for j in range(k)) for i in range(n)]
    t_mean = sum(totals) / n
    t_var = sum((t - t_mean) ** 2 for t in totals) / n
    if t_var <= 1e-12:
        return None
    alpha = (k / (k - 1.0)) * (1.0 - sum(comp_vars) / t_var)
    return round(alpha, 3)


def _minmax_0_100(vals: list[float]) -> list[float]:
    if not vals:
        return []
    lo, hi = min(vals), max(vals)
    if hi <= lo:
        return [50.0 for _ in vals]
    return [round(100.0 * (v - lo) / (hi - lo), 1) for v in vals]


def _median(vals: list[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _pca_2d(
    rows: list[tuple[str, str, bool, str, float, list[float]]],
    feature_names: list[str],
    value_label: str,
) -> dict[str, Any]:
    """Lightweight stdlib 2D PCA via power iteration on the standardized covariance matrix."""
    n = len(rows)
    d = len(feature_names)
    if n < 2 or d < 2:
        return {
            "points": [],
            "var_explained": [0.0, 0.0],
            "loadings": [],
            "value_label": value_label,
        }

    # Standardize columns (mean 0, std 1)
    means = [sum(r[5][j] for r in rows) / n for j in range(d)]
    stds = [math.sqrt(sum((r[5][j] - means[j]) ** 2 for r in rows) / n) or 1.0 for j in range(d)]
    X = [[(r[5][j] - means[j]) / stds[j] for j in range(d)] for r in rows]

    # Covariance matrix C (d x d)
    C = [[sum(X[i][a] * X[i][b] for i in range(n)) / n for b in range(d)] for a in range(d)]
    total_var = sum(C[j][j] for j in range(d)) or 1.0

    def _power_iter(mat: list[list[float]]) -> tuple[float, list[float]]:
        v = [1.0 / math.sqrt(d)] * d
        for _ in range(60):
            w = [sum(mat[i][j] * v[j] for j in range(d)) for i in range(d)]
            norm = math.sqrt(sum(x * x for x in w)) or 1.0
            v = [x / norm for x in w]
        lam = sum(v[i] * sum(mat[i][j] * v[j] for j in range(d)) for i in range(d))
        return max(0.0, lam), v

    lam1, v1 = _power_iter(C)
    # Deflate C for PC2
    C2 = [[C[i][j] - lam1 * v1[i] * v1[j] for j in range(d)] for i in range(d)]
    lam2, v2 = _power_iter(C2)
    # Deflate C2 for PC3
    C3 = [[C2[i][j] - lam2 * v2[i] * v2[j] for j in range(d)] for i in range(d)]
    lam3, v3 = _power_iter(C3) if d >= 3 else (0.0, [0.0] * d)

    vals = [r[4] for r in rows]
    v_lo, v_hi = min(vals), max(vals)
    pts = []
    for i, (iid, name, on_shell, url, val, _) in enumerate(rows):
        pc1 = sum(X[i][j] * v1[j] for j in range(d))
        pc2 = sum(X[i][j] * v2[j] for j in range(d))
        pc3 = sum(X[i][j] * v3[j] for j in range(d))
        pts.append(
            {
                "id": iid,
                "name": name,
                "on_shell": on_shell,
                "source_url": url,
                "value": round(val, 1),
                "pc1": round(pc1, 3),
                "pc2": round(pc2, 3),
                "pc3": round(pc3, 3),
            }
        )
    loadings = [
        {
            "feature": feature_names[j],
            "pc1": round(v1[j], 2),
            "pc2": round(v2[j], 2),
            "pc3": round(v3[j], 2),
        }
        for j in range(d)
    ]
    return {
        "points": pts,
        "var_explained": [
            round(100.0 * lam1 / total_var, 1),
            round(100.0 * lam2 / total_var, 1),
            round(100.0 * lam3 / total_var, 1),
        ],
        "loadings": loadings,
        "value_label": value_label,
        "value_range": [round(v_lo, 1), round(v_hi, 1)],
    }


def _strip(
    key: str,
    label: str,
    unit: str,
    items: list[tuple[str, str, float, float]],
) -> dict[str, Any]:
    raws = [r for _, _, r, _ in items]
    return {
        "key": key,
        "label": label,
        "unit": unit,
        "min": round(min(raws), 2) if raws else 0.0,
        "median": round(_median(raws), 2) if raws else 0.0,
        "max": round(max(raws), 2) if raws else 0.0,
        "ticks": [
            {"id": iid, "name": name, "raw": round(raw, 2), "norm": round(norm, 1)}
            for iid, name, raw, norm in items
        ],
    }


def hw_envelope_aligned(items: list[dict[str, Any]]) -> dict[str, list[Any]]:
    """Staircase frontier surface in aligned space: max compute_perf_index for tco_3yr <= x, usable_vram >= y."""
    xs = sorted({float(s["tco_3yr_usd"]) for s in items})
    ys = sorted({float(s["usable_vram_gb"]) for s in items})
    z = [
        [
            max(
                (
                    float(s["compute_perf_index"])
                    for s in items
                    if float(s["tco_3yr_usd"]) <= x and float(s["usable_vram_gb"]) >= y
                ),
                default=None,
            )
            for y in ys
        ]
        for x in xs
    ]
    return {"xs": xs, "ys": ys, "z": z}


def llm_envelope_aligned(items: list[dict[str, Any]]) -> dict[str, list[Any]]:
    """Staircase frontier surface in aligned space: max ai_perf_index for req_vram <= x and req_vram <= y."""
    xs = sorted({float(p["required_vram_gb"]) for p in items})
    ys = sorted({float(p["required_vram_gb"]) for p in items})
    z = [
        [
            max(
                (
                    float(p["ai_perf_index"])
                    for p in items
                    if float(p["required_vram_gb"]) <= x and float(p["required_vram_gb"]) <= y
                ),
                default=None,
            )
            for y in ys
        ]
        for x in xs
    ]
    return {"xs": xs, "ys": ys, "z": z}


def compute_dual_shell(
    llm_points: list[Point3],
    systems: list[HardwareSystem],
    *,
    llm_urls: dict[str, str] | None = None,
    context_k: int = DEFAULT_CONTEXT_K,
    kwh_rate: float = DEFAULT_KWH_RATE,
    weight_mode: str = "anderson",
    near_tie_ratio: float = 0.15,
    max_pairs: int = 8,
) -> dict[str, Any]:
    """Build aligned z-score dual-shell frontier payload + closest fitting LLM<->hardware pairs.

    Uses Kling-Liebman-Katz z-score standardization (mapped to 50 + 15*z) with either
    Anderson (2008) inverse-covariance weighting (``weight_mode="anderson"``) or transparent
    manual weights (``weight_mode="manual"``). Categorical attributes are strictly excluded.
    """
    ctx_k = context_k if context_k in VALID_CONTEXTS_K else DEFAULT_CONTEXT_K
    rate = max(0.0, float(kwh_rate))
    w_mode = weight_mode if weight_mode in VALID_WEIGHT_MODES else "anderson"
    urls = llm_urls or {}

    # --- Hardware AI Compute Performance Index (z-score + Anderson ICW / Manual) ---
    shell_hw = hw_pareto(systems)
    shell_hw_ids = {s.id for s in shell_hw}
    hw_decode_log = [math.log10(max(s.mem_bw_gbs, 1.0)) for s in systems]
    hw_prefill_log = [math.log10(max(s.fp16_tflops, 0.1)) for s in systems]
    hw_energy_raw = [s.mem_bw_gbs / max(s.tdp_w, 1) for s in systems]
    hw_energy_log = [math.log10(max(v, 0.01)) for v in hw_energy_raw]

    hw_decode_z = _zscores(hw_decode_log)
    hw_prefill_z = _zscores(hw_prefill_log)
    hw_energy_z = _zscores(hw_energy_log)
    hw_cols = [hw_decode_z, hw_prefill_z, hw_energy_z]
    hw_manual_w = [0.50, 0.25, 0.25]
    hw_weights = _anderson_weights(hw_cols) if w_mode == "anderson" else hw_manual_w
    hw_corr = _corr_matrix(hw_cols)
    hw_alpha = _cronbach_alpha(hw_cols)

    hw_decode_n = [_z_to_index(z) for z in hw_decode_z]
    hw_prefill_n = [_z_to_index(z) for z in hw_prefill_z]
    hw_energy_n = [_z_to_index(z) for z in hw_energy_z]

    hw_dicts: list[dict[str, Any]] = []
    hw_index_by_id: dict[str, float] = {}
    hw_pure_perf_by_id: dict[str, float] = {}
    hw_tco3_by_id: dict[str, float] = {}
    for i, s in enumerate(systems):
        z_comp = (
            hw_weights[0] * hw_decode_z[i]
            + hw_weights[1] * hw_prefill_z[i]
            + hw_weights[2] * hw_energy_z[i]
        )
        c_idx = _z_to_index(z_comp)
        pure_c_idx = _z_to_index(0.65 * hw_decode_z[i] + 0.35 * hw_prefill_z[i])
        tco = compute_tco_and_breakeven(s, s.tok_per_s_index, rate)
        tco_mo = float(tco["tco_monthly_usd"] or 0.0)
        tco_3yr = round(tco_mo * 36.0, 0)
        hw_index_by_id[s.id] = c_idx
        hw_pure_perf_by_id[s.id] = pure_c_idx
        hw_tco3_by_id[s.id] = tco_3yr
        hw_dicts.append(
            {
                **asdict(s),
                "usable_vram_gb": usable_vram_gb(s),
                "tco_monthly_usd": tco_mo,
                "tco_3yr_usd": tco_3yr,
                "gb_per_watt": round(hw_energy_raw[i], 2),
                "compute_perf_index": c_idx,
                "pure_compute_perf": pure_c_idx,
                "on_shell": s.id in shell_hw_ids,
                "inside_shell": s.id not in shell_hw_ids,
            }
        )

    surface = hw_envelope_aligned(hw_dicts) if hw_dicts else {"xs": [], "ys": [], "z": []}

    # --- LLM AI Performance Index (z-score + Anderson ICW / Manual) ---
    llm_metrics: list[dict[str, Any]] = []
    llm_manual_w = [0.60, 0.20, 0.20]
    llm_weights = llm_manual_w
    llm_corr: list[list[float]] = []
    llm_alpha: float | None = None
    if llm_points:
        llm_intel_raw = [p.score for p in llm_points]
        llm_kv_raw: list[float] = []
        llm_act_raw: list[float] = []
        llm_act_log: list[float] = []
        for p in llm_points:
            arch = infer_model_arch(p)
            active_ratio = min(1.0, arch["active_params_b"] / max(arch["total_params_b"], 0.1))
            active_weight_gb = max(0.5, p.storage_gb * active_ratio)
            kv_eff = math.log2(max(ctx_k * 1024, 1024)) / max(arch["kv_gb_per_8k"], 0.1)
            act_eff = p.score / active_weight_gb
            llm_kv_raw.append(kv_eff)
            llm_act_raw.append(act_eff)
            llm_act_log.append(math.log10(max(act_eff, 0.01)))

        llm_intel_z = _zscores(llm_intel_raw)
        llm_kv_z = _zscores(llm_kv_raw)
        llm_act_z = _zscores(llm_act_log)
        llm_cols = [llm_intel_z, llm_kv_z, llm_act_z]
        llm_weights = _anderson_weights(llm_cols) if w_mode == "anderson" else llm_manual_w
        llm_corr = _corr_matrix(llm_cols)
        llm_alpha = _cronbach_alpha(llm_cols)

        llm_intel_n = [_z_to_index(z) for z in llm_intel_z]
        llm_kv_n = [_z_to_index(z) for z in llm_kv_z]
        llm_act_n = [_z_to_index(z) for z in llm_act_z]
        for i, p in enumerate(llm_points):
            z_comp = (
                llm_weights[0] * llm_intel_z[i]
                + llm_weights[1] * llm_kv_z[i]
                + llm_weights[2] * llm_act_z[i]
            )
            ai_idx = _z_to_index(z_comp)
            llm_metrics.append(
                {
                    "id": p.id,
                    "name": p.name,
                    "required_vram_gb": required_vram_gb(p, context_k=ctx_k),
                    "ai_perf_index": ai_idx,
                    "intel_raw": llm_intel_raw[i],
                    "intel_norm": llm_intel_n[i],
                    "kv_eff_raw": llm_kv_raw[i],
                    "kv_eff_norm": llm_kv_n[i],
                    "active_eff_raw": llm_act_raw[i],
                    "active_eff_norm": llm_act_n[i],
                }
            )

    llm_metric_by_id = {m["id"]: m for m in llm_metrics}
    llm_surface = (
        llm_envelope_aligned(llm_metrics) if llm_metrics else {"xs": [], "ys": [], "z": []}
    )

    mode_lbl = "Anderson (2008) ICW" if w_mode == "anderson" else "Manual weights"
    index_breakdown = {
        "weight_mode": w_mode,
        "llm_formula": (
            f"AI Performance Index ({mode_lbl}, z-score 50+15z) = "
            f"{round(llm_weights[0] * 100)}% Intelligence + "
            f"{round(llm_weights[1] * 100)}% Context/KV eff + "
            f"{round(llm_weights[2] * 100)}% Active-param eff"
        ),
        "hw_formula": (
            f"AI Compute Index ({mode_lbl}, z-score 50+15z) = "
            f"{round(hw_weights[0] * 100)}% Decode BW + "
            f"{round(hw_weights[1] * 100)}% Prefill FP16 + "
            f"{round(hw_weights[2] * 100)}% Energy eff"
        ),
        "llm_weights": [round(w, 3) for w in llm_weights],
        "hw_weights": [round(w, 3) for w in hw_weights],
        "llm_cronbach_alpha": llm_alpha,
        "hw_cronbach_alpha": hw_alpha,
        "llm_corr_labels": ["Intel", "KV eff", "Act eff"],
        "llm_corr": llm_corr,
        "hw_corr_labels": ["Decode BW", "FP16", "GB/s/W"],
        "hw_corr": hw_corr,
        "llm_strips": [
            _strip(
                "llm_intel",
                f"Intelligence ({round(llm_weights[0] * 100)}%)",
                "pts",
                [(m["id"], m["name"], m["intel_raw"], m["intel_norm"]) for m in llm_metrics],
            ),
            _strip(
                "llm_kv",
                f"Context/KV eff ({round(llm_weights[1] * 100)}%)",
                "log2/GB",
                [(m["id"], m["name"], m["kv_eff_raw"], m["kv_eff_norm"]) for m in llm_metrics],
            ),
            _strip(
                "llm_act",
                f"Active-param eff ({round(llm_weights[2] * 100)}%)",
                "pts/GB",
                [
                    (m["id"], m["name"], m["active_eff_raw"], m["active_eff_norm"])
                    for m in llm_metrics
                ],
            ),
            _strip(
                "llm_idx",
                "AI Performance Index",
                "50+15z",
                [(m["id"], m["name"], m["ai_perf_index"], m["ai_perf_index"]) for m in llm_metrics],
            ),
        ],
        "hw_strips": [
            _strip(
                "hw_bw",
                f"Decode BW ({round(hw_weights[0] * 100)}%)",
                "GB/s",
                [
                    (systems[i].id, systems[i].name, systems[i].mem_bw_gbs, hw_decode_n[i])
                    for i in range(len(systems))
                ],
            ),
            _strip(
                "hw_fp16",
                f"Prefill ({round(hw_weights[1] * 100)}%)",
                "TFLOPS",
                [
                    (systems[i].id, systems[i].name, systems[i].fp16_tflops, hw_prefill_n[i])
                    for i in range(len(systems))
                ],
            ),
            _strip(
                "hw_eff",
                f"Energy eff ({round(hw_weights[2] * 100)}%)",
                "GB/s/W",
                [
                    (systems[i].id, systems[i].name, hw_energy_raw[i], hw_energy_n[i])
                    for i in range(len(systems))
                ],
            ),
            _strip(
                "hw_idx",
                "AI Compute Index",
                "50+15z",
                [
                    (
                        systems[i].id,
                        systems[i].name,
                        hw_index_by_id[systems[i].id],
                        hw_index_by_id[systems[i].id],
                    )
                    for i in range(len(systems))
                ],
            ),
        ],
    }

    if not llm_points or not systems:
        return {
            "systems": hw_dicts,
            "surface": surface,
            "llm_surface": llm_surface,
            "llm_indices": llm_metric_by_id,
            "index_breakdown": index_breakdown,
            "pairs": [],
            "near_tie_threshold": None,
            "context_k": ctx_k,
            "kwh_rate": rate,
        }

    # Aligned coordinates: X = log10(req_vram) vs log10(3-yr TCO), Y = shared log2(VRAM), Z = shared 0-100 upward
    llm_x_range = _log_range([m["required_vram_gb"] for m in llm_metrics])
    hw_x_range = _log_range([hw_tco3_by_id[s.id] for s in systems])
    all_vrams = [m["required_vram_gb"] for m in llm_metrics] + [usable_vram_gb(s) for s in systems]
    y_logs2 = [math.log2(max(v, 0.5)) for v in all_vrams]
    y_lo, y_hi = min(y_logs2), max(y_logs2)
    y_span = y_hi - y_lo
    shared_y_range = (y_lo - y_span * 0.06 - 0.15, y_hi + y_span * 0.06 + 0.15)

    # --- Best-Fit Hosted Model per Compute Unit (h -> m*(h)) + Hosted Performance Index ---
    prompt_tokens = {8: 2048, 32: 4096, 128: 8192}[ctx_k]
    archived_llms = [p for p in llm_points if p.archived] or llm_points
    hosted_raw: list[dict[str, Any] | None] = []
    for s in systems:
        eff_bw = s.mem_bw_gbs * (0.72 if s.unified_memory else 0.80)
        fitting: list[dict[str, Any]] = []
        for llm in archived_llms:
            if not fits_on_hardware(llm, s, context_k=ctx_k):
                continue
            arch = infer_model_arch(llm)
            active_ratio = min(1.0, arch["active_params_b"] / max(arch["total_params_b"], 0.1))
            active_weight_gb = max(0.5, llm.storage_gb * active_ratio)
            kv_read_gb = (ctx_k / 8.0) * arch["kv_gb_per_8k"] * 0.5
            tok_s = round(eff_bw / max(active_weight_gb + kv_read_gb, 0.5), 1)
            ttft_s = round(
                (2.0 * arch["active_params_b"] * prompt_tokens)
                / max(s.fp16_tflops * 1000.0 * 0.45, 1.0),
                2,
            )
            fitting.append({"llm": llm, "tok_s": tok_s, "ttft_s": ttft_s})
        if not fitting:
            hosted_raw.append(None)
            continue
        usable_floor = [f for f in fitting if f["tok_s"] >= 10.0]
        below_floor = not bool(usable_floor)
        pool = usable_floor if usable_floor else fitting
        best = max(pool, key=lambda f: (f["llm"].score, f["tok_s"]))
        tier_name, tier_price = api_tier_for_score(best["llm"].score)
        tco_h = compute_tco_and_breakeven(s, best["tok_s"], rate, api_per_1m_usd=tier_price)
        hosted_raw.append(
            {
                "best_model_id": best["llm"].id,
                "best_model_name": best["llm"].name,
                "best_model_url": urls.get(best["llm"].id, ""),
                "hosted_intel": best["llm"].score,
                "hosted_tok_s": best["tok_s"],
                "hosted_ttft_s": best["ttft_s"],
                "hosted_below_floor": below_floor,
                "hosted_api_tier": tier_name,
                "hosted_api_per_1m_usd": tier_price,
                "hosted_usd_per_1m_tokens": tco_h["usd_per_1m_tokens"],
                "hosted_breakeven_months": tco_h["breakeven_months"],
            }
        )

    valid_hosted = [h for h in hosted_raw if h is not None]
    h_intel_n = _minmax_0_100([float(h["hosted_intel"]) for h in valid_hosted])
    h_tok_n = _minmax_0_100([math.log10(max(float(h["hosted_tok_s"]), 0.1)) for h in valid_hosted])
    vh_idx = 0
    for i, h_info in enumerate(hosted_raw):
        if h_info is not None:
            hp_idx = round(0.65 * h_intel_n[vh_idx] + 0.35 * h_tok_n[vh_idx], 1)
            vh_idx += 1
            hw_dicts[i].update({**h_info, "hosted_perf_index": hp_idx})
        else:
            hw_dicts[i].update(
                {
                    "best_model_id": None,
                    "best_model_name": None,
                    "best_model_url": "",
                    "hosted_intel": None,
                    "hosted_tok_s": None,
                    "hosted_ttft_s": None,
                    "hosted_below_floor": False,
                    "hosted_perf_index": None,
                    "hosted_api_tier": None,
                    "hosted_api_per_1m_usd": None,
                    "hosted_usd_per_1m_tokens": None,
                    "hosted_breakeven_months": None,
                }
            )

    llm_shell_ids = {p.id for p in llm_points if p.archived}
    cand_llms = [p for p in llm_points if p.id in llm_shell_ids] or llm_points
    # Evaluate ALL systems (not just shell_hw) so every viable (LLM, compute) pair is scored
    cand_hws = systems

    raw_pairs: list[dict[str, Any]] = []
    for llm in cand_llms:
        arch = infer_model_arch(llm)
        active_ratio = min(1.0, arch["active_params_b"] / max(arch["total_params_b"], 0.1))
        active_weight_gb = max(0.5, llm.storage_gb * active_ratio)
        kv_read_gb = (ctx_k / 8.0) * arch["kv_gb_per_8k"] * 0.5
        req_vram = required_vram_gb(llm, context_k=ctx_k)
        ai_idx = llm_metric_by_id[llm.id]["ai_perf_index"]

        lx = _norm(math.log10(max(req_vram, 0.1)), *llm_x_range)
        ly = _norm(math.log2(max(req_vram, 0.5)), *shared_y_range)
        lz = _norm(ai_idx, 0.0, 100.0)

        for hw in cand_hws:
            avail_vram = usable_vram_gb(hw)
            if not fits_on_hardware(llm, hw, context_k=ctx_k):
                continue  # strict monotonic fit at selected context length
            c_idx = hw_index_by_id[hw.id]
            tco_3yr = hw_tco3_by_id[hw.id]
            hx = _norm(math.log10(max(tco_3yr, 1.0)), *hw_x_range)
            hy = _norm(math.log2(max(avail_vram, 0.5)), *shared_y_range)
            hz = _norm(c_idx, 0.0, 100.0)  # SAME upward direction (0-100)
            dist = math.sqrt((lx - hx) ** 2 + (ly - hy) ** 2 + (lz - hz) ** 2)
            headroom_gb = round(avail_vram - req_vram, 1)

            eff_bw = hw.mem_bw_gbs * (0.72 if hw.unified_memory else 0.80)
            est_tok_s = round(eff_bw / max(active_weight_gb + kv_read_gb, 0.5), 1)
            est_ttft_s = round(
                (2.0 * arch["active_params_b"] * prompt_tokens)
                / max(hw.fp16_tflops * 1000.0 * 0.45, 1.0),
                2,
            )

            tco = compute_tco_and_breakeven(hw, est_tok_s, kwh_rate=rate)
            hw_hosted_idx = next(
                (d["hosted_perf_index"] for d in hw_dicts if d["id"] == hw.id), None
            )
            tco_mo = float(tco["tco_monthly_usd"] or 0.0)
            host_eff_idx = (
                round(float(hw_hosted_idx) / (tco_mo / 100.0), 1)
                if hw_hosted_idx is not None and tco_mo > 0
                else None
            )
            value_score = round((ai_idx + c_idx) / max(tco_3yr / 1000.0, 0.5), 2)
            raw_pairs.append(
                {
                    "llm_id": llm.id,
                    "llm_name": llm.name,
                    "llm_source_url": urls.get(llm.id, ""),
                    "llm_score": llm.score,
                    "llm_ai_perf_index": ai_idx,
                    "llm_vram_gb": round(llm.vram_gb, 1),
                    "llm_required_vram_gb": req_vram,
                    "llm_active_params_b": arch["active_params_b"],
                    "llm_total_params_b": arch["total_params_b"],
                    "hw_id": hw.id,
                    "hw_name": hw.name,
                    "hw_vendor": hw.vendor,
                    "hw_source_url": hw.source_url,
                    "hw_price_usd": hw.price_usd,
                    "hw_tco_3yr_usd": tco_3yr,
                    "hw_vram_gb": hw.vram_gb,
                    "hw_usable_vram_gb": avail_vram,
                    "hw_fp16_tflops": hw.fp16_tflops,
                    "hw_tok_per_s_index": hw.tok_per_s_index,
                    "hw_compute_perf_index": c_idx,
                    "hw_pure_compute_perf": hw_pure_perf_by_id[hw.id],
                    "hw_hosted_perf_index": hw_hosted_idx,
                    "hw_host_eff_index": host_eff_idx,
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

    # Score ALL viable fitting (LLM, compute) pairs for Hosted Performance Index & Host Efficiency Index
    if raw_pairs:
        p_intel_n = _minmax_0_100([float(r["llm_score"]) for r in raw_pairs])
        p_tok_n = _minmax_0_100([math.log10(max(float(r["est_tok_s"]), 0.1)) for r in raw_pairs])
        for idx_p, r in enumerate(raw_pairs):
            pair_h_idx = round(0.65 * p_intel_n[idx_p] + 0.35 * p_tok_n[idx_p], 1)
            tco_mo_p = float(r["tco_monthly_usd"] or 0.0)
            r["hw_hosted_perf_index"] = pair_h_idx
            r["hw_host_eff_index"] = (
                round(pair_h_idx / (tco_mo_p / 100.0), 1) if tco_mo_p > 0 else None
            )

    raw_pairs.sort(
        key=lambda r: (
            -(r["hw_host_eff_index"] if r["hw_host_eff_index"] is not None else -1.0),
            -(r["hw_hosted_perf_index"] if r["hw_hosted_perf_index"] is not None else -1.0),
            r["distance"],
        )
    )
    if not raw_pairs:
        return {
            "systems": hw_dicts,
            "surface": surface,
            "llm_surface": llm_surface,
            "llm_indices": llm_metric_by_id,
            "index_breakdown": index_breakdown,
            "pairs": [],
            "total_viable_pairs": 0,
            "near_tie_threshold": None,
            "context_k": ctx_k,
            "kwh_rate": rate,
        }

    best_dist = min(r["distance"] for r in raw_pairs)
    threshold = round(best_dist * (1.0 + near_tie_ratio), 4)
    for rank, pair in enumerate(raw_pairs, start=1):
        pair["rank"] = rank
        pair["near_tie"] = pair["distance"] <= threshold
    top_pairs = raw_pairs

    pca = {
        "llm": _pca_2d(
            [
                (
                    m["id"],
                    m["name"],
                    m["id"] in llm_shell_ids,
                    urls.get(m["id"], ""),
                    float(m["ai_perf_index"]),
                    [
                        float(m["intel_norm"]),
                        float(m["kv_eff_norm"]),
                        float(m["active_eff_norm"]),
                        math.log10(max(float(m["required_vram_gb"]), 0.1)),
                    ],
                )
                for m in llm_metrics
            ],
            ["Intelligence", "KV eff", "Active-param eff", "log VRAM"],
            "AI Performance Index",
        ),
        "hw": _pca_2d(
            [
                (
                    d["id"],
                    d["name"],
                    bool(d["on_shell"]),
                    str(d.get("source_url") or ""),
                    float(
                        d["hosted_perf_index"]
                        if d.get("hosted_perf_index") is not None
                        else d["compute_perf_index"]
                    ),
                    [
                        math.log10(max(float(d["mem_bw_gbs"]), 1.0)),
                        math.log10(max(float(d["fp16_tflops"]), 0.1)),
                        math.log10(max(float(d["gb_per_watt"]), 0.01)),
                        math.log10(max(float(d["usable_vram_gb"]), 0.5)),
                        math.log10(max(float(d["tco_3yr_usd"]), 1.0)),
                    ],
                )
                for d in hw_dicts
            ],
            ["Decode BW", "FP16 TFLOPS", "GB/s/W", "Usable VRAM", "3-yr TCO"],
            "Hosted Performance Index",
        ),
    }
    # Enrich PCA points with rich metadata for interactive tooltips
    hw_by_id = {d["id"]: d for d in hw_dicts}
    for pt in pca["llm"]["points"]:
        m = llm_metric_by_id.get(pt["id"], {})
        pt["vram_gb"] = m.get("required_vram_gb")
        pt["score"] = m.get("intel_raw")
    for pt in pca["hw"]["points"]:
        h = hw_by_id.get(pt["id"], {})
        pt["vendor"] = h.get("vendor")
        pt["vram_gb"] = h.get("usable_vram_gb")
        pt["tok_s"] = h.get("hosted_tok_s")
        pt["tco_monthly_usd"] = h.get("tco_monthly_usd")
        pt["best_model_name"] = h.get("best_model_name")

    return {
        "systems": hw_dicts,
        "surface": surface,
        "llm_surface": llm_surface,
        "llm_indices": llm_metric_by_id,
        "index_breakdown": index_breakdown,
        "pca": pca,
        "pairs": top_pairs,
        "near_tie_threshold": threshold,
        "context_k": ctx_k,
        "kwh_rate": rate,
        "ranges": {
            "llm_x": list(llm_x_range),
            "hw_x": list(hw_x_range),
            "shared_y_log2": list(shared_y_range),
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
