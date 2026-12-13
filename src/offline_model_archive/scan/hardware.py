"""Authoritative compute-hardware catalog, periodic scan, 3D efficiency frontier, and LLM pairing.

Maintains a curated catalog of authoritative all-in-one computers and pre-built workstations
(Apple Mac Mini/Studio, Framework Desktop, NVIDIA DGX Spark, System76, Puget Systems,
Dell Pro Max, Lenovo ThinkStation, HP Z) with pricing, VRAM/unified memory, memory bandwidth
(GB/s, the physical decode tok/s driver), derived tokens/sec index, TDP, system RAM, form factor,
noise class, and availability.

The 3D Compute Hardware Efficiency Frontier is computed over (price_usd, vram_gb, tok_per_s_index)
and oriented in the shared 3D unit cube opposite the LLM frontier (rising from below) so that the
closest pairs of points across the two stepped shells represent the highest combined value.
"""

from __future__ import annotations

import math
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


@dataclass(frozen=True)
class HardwareSystem:
    """An authoritative pre-built or all-in-one compute system for local LLM inference."""

    id: str
    vendor: str
    name: str
    price_usd: float
    vram_gb: float
    mem_bw_gbs: float
    tok_per_s_index: float
    system_ram_gb: float
    tdp_w: int
    form_factor: str  # mini | compact | desktop | workstation | tower
    noise_class: str  # silent | quiet | moderate | loud
    gpu_or_soc: str
    unified_memory: bool
    availability: str  # in-stock | configure-to-order | preorder
    url: str


def _tok_index(mem_bw_gbs: float, unified_memory: bool) -> float:
    """Normalized decode tokens/sec index derived from memory bandwidth (GB/s).

    LLM token generation is memory-bandwidth bound: ~0.75-0.85x peak bandwidth efficiency on
    discrete GPUs and ~0.72x on unified memory, normalized to a 10 GB active-weight reference
    model (e.g. 14B Q4 or MoE active params).
    """
    eff = 0.72 if unified_memory else 0.80
    return round((mem_bw_gbs * eff) / 10.0, 1)


def _sys(
    id: str,
    vendor: str,
    name: str,
    price_usd: float,
    vram_gb: float,
    mem_bw_gbs: float,
    system_ram_gb: float,
    tdp_w: int,
    form_factor: str,
    noise_class: str,
    gpu_or_soc: str,
    unified_memory: bool,
    availability: str,
    url: str,
) -> HardwareSystem:
    return HardwareSystem(
        id=id,
        vendor=vendor,
        name=name,
        price_usd=price_usd,
        vram_gb=vram_gb,
        mem_bw_gbs=mem_bw_gbs,
        tok_per_s_index=_tok_index(mem_bw_gbs, unified_memory),
        system_ram_gb=system_ram_gb,
        tdp_w=tdp_w,
        form_factor=form_factor,
        noise_class=noise_class,
        gpu_or_soc=gpu_or_soc,
        unified_memory=unified_memory,
        availability=availability,
        url=url,
    )


# Authoritative pre-built & all-in-one systems spanning edge (16 GB) to server (512 GB).
AUTHORITATIVE_CATALOG: tuple[HardwareSystem, ...] = (
    # Apple Silicon (unified memory, quiet/silent, high bandwidth per dollar at >=64 GB)
    _sys(
        "apple-mac-mini-m4-24",
        "Apple",
        "Mac mini M4 (24 GB)",
        799,
        18,  # ~75% usable GPU allocation of 24 GB unified
        120,
        24,
        65,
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
        64,
        140,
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
        128,
        250,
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
        256,
        370,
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
        512,
        370,
        "compact",
        "quiet",
        "Apple M3 Ultra (80-core GPU)",
        True,
        "configure-to-order",
        "https://www.apple.com/mac-studio/",
    ),
    # Framework Desktop (AMD Strix Halo unified memory)
    _sys(
        "framework-desktop-128",
        "Framework",
        "Framework Desktop Ryzen AI Max+ 395 (128 GB)",
        1999,
        96,
        256,
        128,
        120,
        "compact",
        "quiet",
        "AMD Radeon 8060S (Strix Halo)",
        True,
        "in-stock",
        "https://frame.work/desktop",
    ),
    # NVIDIA DGX Spark (GB10 Grace Blackwell)
    _sys(
        "nvidia-dgx-spark-128",
        "NVIDIA",
        "NVIDIA DGX Spark (128 GB)",
        3999,
        112,
        273,
        128,
        170,
        "mini",
        "quiet",
        "NVIDIA GB10 Grace Blackwell",
        True,
        "in-stock",
        "https://www.nvidia.com/en-us/products/workstations/dgx-spark/",
    ),
    # HP Z2 Mini G1a (AMD Strix Halo workstation)
    _sys(
        "hp-z2-mini-g1a-128",
        "HP",
        "HP Z2 Mini G1a (128 GB)",
        2699,
        96,
        256,
        128,
        120,
        "mini",
        "quiet",
        "AMD Radeon 8060S (Strix Halo)",
        True,
        "in-stock",
        "https://www.hp.com/us-en/workstations/z2-mini-a.html",
    ),
    # System76 (Linux pre-built desktops & workstations)
    _sys(
        "system76-thelio-rtx5090",
        "System76",
        "System76 Thelio Mira (RTX 5090 32 GB)",
        4199,
        32,
        1792,
        64,
        575,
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
        128,
        1150,
        "workstation",
        "loud",
        "2× NVIDIA RTX 5090 (64 GB)",
        False,
        "configure-to-order",
        "https://system76.com/desktops/mega",
    ),
    # Puget Systems (custom pre-built AI workstations)
    _sys(
        "puget-rtx-pro-6000-96",
        "Puget Systems",
        "Puget Workstation (RTX PRO 6000 96 GB)",
        11900,
        96,
        1792,
        128,
        600,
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
        256,
        1200,
        "tower",
        "loud",
        "2× NVIDIA RTX PRO 6000 Blackwell (192 GB)",
        False,
        "configure-to-order",
        "https://www.pugetsystems.com/solutions/ai-and-hpc-workstations/",
    ),
    # Dell Pro Max / Precision workstations
    _sys(
        "dell-pro-max-gb10-128",
        "Dell",
        "Dell Pro Max with GB10 (128 GB)",
        4199,
        112,
        273,
        128,
        170,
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
        64,
        450,
        "workstation",
        "moderate",
        "NVIDIA RTX 4090 (24 GB)",
        False,
        "in-stock",
        "https://www.dell.com/en-us/shop/dell-desktop-computers/scr/desktops",
    ),
    # Lenovo ThinkStation
    _sys(
        "lenovo-thinkstation-pgx-128",
        "Lenovo",
        "Lenovo ThinkStation PGX (128 GB)",
        4099,
        112,
        273,
        128,
        170,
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
        64,
        360,
        "workstation",
        "moderate",
        "NVIDIA RTX 5080 (16 GB)",
        False,
        "in-stock",
        "https://www.lenovo.com/us/en/workstations/",
    ),
)


def hardware_report_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "hardware_scan.json"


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
    """Staircase frontier surface: max tok/s index reachable within price <= x and VRAM >= y.

    Returns grid axes ``xs`` (price_usd ascending), ``ys`` (vram_gb ascending), and
    ``z[i][j]`` = max tok_per_s_index among systems with price_usd <= xs[i] and vram_gb >= ys[j]
    (None if no system satisfies both).
    """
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


def usable_vram_gb(hw: HardwareSystem) -> float:
    """Realistic usable GPU/unified memory (GB) after OS, driver, and CUDA/Metal context reserve.

    - Unified memory: capped at 75% of system RAM (reserving >=25% for OS & host processes).
    - Discrete GPU: subtracts min(2.0 GB, 8% of VRAM) for driver/CUDA/display context overhead.
    """
    if hw.unified_memory:
        return round(min(hw.vram_gb, hw.system_ram_gb * 0.75), 1)
    reserve = min(2.0, hw.vram_gb * 0.08)
    return round(max(0.0, hw.vram_gb - reserve), 1)


def required_vram_gb(llm: Point3) -> float:
    """Realistic runtime memory required for an LLM (GB), adding KV-cache & fragmentation margin.

    ``llm.vram_gb`` already includes weight overhead + minimal 8k context; we add 10% for
    longer-context KV cache / allocator fragmentation plus 1.0 GB runtime buffer.
    """
    return round(llm.vram_gb * 1.10 + 1.0, 1)


def fits_on_hardware(llm: Point3, hw: HardwareSystem) -> bool:
    """Strict monotonic fit constraint: True iff the LLM genuinely fits in usable hardware memory."""
    return usable_vram_gb(hw) >= required_vram_gb(llm)


def compute_dual_shell(
    llm_points: list[Point3],
    systems: list[HardwareSystem],
    *,
    near_tie_ratio: float = 0.15,
    max_pairs: int = 8,
) -> dict[str, Any]:
    """Build hardware frontier payload + closest LLM<->hardware value pairs across the two shells.

    Orientation in the shared unit cube [-0.5, 0.5]^3:
      - X: LLM log10(storage_gb) aligned with Hardware log10(price_usd) (budget/scale axis).
      - Y: Shared log10(vram_gb) across both shells (exact physical memory-fit axis).
      - Z: LLM score rises upward from bottom [-0.5, +0.42]; Hardware tok/s index descends
           from top [+0.5, -0.42] (inverted: higher tok/s reaches closer to the LLM shell).

    Consequently, for any strictly fitting pair (``usable_vram_gb(hw) >= required_vram_gb(llm)``),
    smaller 3D Euclidean distance between the two shells directly corresponds to higher combined
    value (high LLM score + high hardware tok/s + tight VRAM fit + aligned cost/scale tier).
    """
    shell_hw = hw_pareto(systems)
    shell_hw_ids = {s.id for s in shell_hw}
    hw_dicts = [
        {
            **asdict(s),
            "usable_vram_gb": usable_vram_gb(s),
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
        }

    # Shared Y range (VRAM) and respective X, Z ranges matching frontier3d.js
    llm_x_range = _log_range([p.storage_gb for p in llm_points])
    hw_x_range = _log_range([s.price_usd for s in systems])
    shared_y_range = _log_range([p.vram_gb for p in llm_points] + [s.vram_gb for s in systems])

    llm_scores = [p.score for p in llm_points]
    llm_z_range = (max(0.0, min(llm_scores) - 3.0), max(llm_scores) + 3.0)

    hw_toks = [s.tok_per_s_index for s in systems]
    hw_z_range = (max(0.0, min(hw_toks) - 5.0), max(hw_toks) + 5.0)

    llm_shell_ids = {p.id for p in llm_points if p.archived}
    # Prefer frontier LLMs paired with frontier hardware
    cand_llms = [p for p in llm_points if p.id in llm_shell_ids] or llm_points
    cand_hws = shell_hw or systems

    raw_pairs: list[dict[str, Any]] = []
    for llm in cand_llms:
        req_vram = required_vram_gb(llm)
        lx = _norm(math.log10(max(llm.storage_gb, 0.1)), *llm_x_range)
        ly = _norm(math.log10(max(llm.vram_gb, 0.1)), *shared_y_range)
        lz = _norm(llm.score, *llm_z_range)
        for hw in cand_hws:
            avail_vram = usable_vram_gb(hw)
            if not fits_on_hardware(llm, hw):
                continue  # strict monotonic fit: never pair an LLM that cannot fit in usable VRAM
            hx = _norm(math.log10(max(hw.price_usd, 1.0)), *hw_x_range)
            hy = _norm(math.log10(max(hw.vram_gb, 0.1)), *shared_y_range)
            # Inverted Z: higher tok/s reaches downward toward the rising LLM shell
            hz = -_norm(hw.tok_per_s_index, *hw_z_range)
            dist = math.sqrt((lx - hx) ** 2 + (ly - hy) ** 2 + (lz - hz) ** 2)
            headroom_gb = round(avail_vram - req_vram, 1)
            # Combined value summary (higher is better): quality * speed / price
            est_tok_s = round(
                (hw.mem_bw_gbs * (0.72 if hw.unified_memory else 0.80)) / max(llm.storage_gb, 1.0),
                1,
            )
            value_score = round(
                (llm.score * math.sqrt(max(est_tok_s, 0.1))) / (hw.price_usd / 1000.0), 2
            )
            raw_pairs.append(
                {
                    "llm_id": llm.id,
                    "llm_name": llm.name,
                    "llm_score": llm.score,
                    "llm_vram_gb": round(llm.vram_gb, 1),
                    "llm_required_vram_gb": req_vram,
                    "hw_id": hw.id,
                    "hw_name": hw.name,
                    "hw_vendor": hw.vendor,
                    "hw_price_usd": hw.price_usd,
                    "hw_vram_gb": hw.vram_gb,
                    "hw_usable_vram_gb": avail_vram,
                    "hw_tok_per_s_index": hw.tok_per_s_index,
                    "est_tok_s": est_tok_s,
                    "vram_headroom_gb": headroom_gb,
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
                out.append(
                    HardwareSystem(
                        id=row["id"],
                        vendor=row["vendor"],
                        name=row["name"],
                        price_usd=float(row["price_usd"]),
                        vram_gb=float(row["vram_gb"]),
                        mem_bw_gbs=float(row["mem_bw_gbs"]),
                        tok_per_s_index=float(row["tok_per_s_index"]),
                        system_ram_gb=float(row["system_ram_gb"]),
                        tdp_w=int(row["tdp_w"]),
                        form_factor=str(row["form_factor"]),
                        noise_class=str(row["noise_class"]),
                        gpu_or_soc=str(row["gpu_or_soc"]),
                        unified_memory=bool(row["unified_memory"]),
                        availability=str(row["availability"]),
                        url=str(row["url"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        if out:
            return out, report.get("scanned_at")
    return list(AUTHORITATIVE_CATALOG), None


def run_hardware_scan(cfg: Config, *, probe_urls: bool = True) -> dict[str, Any]:
    """Run the periodic compute-hardware scan and persist ``_manager/hardware_scan.json``.

    Wired into ``oma scan`` so it runs automatically on the same cadence as the LLM scan
    (``oma-scan.timer``).
    """
    systems = list(AUTHORITATIVE_CATALOG)
    shell = hw_pareto(systems)
    shell_ids = {s.id for s in shell}

    vendor_status: dict[str, str] = {}
    if probe_urls:
        seen_urls: dict[str, str] = {}
        for s in systems:
            if s.url not in seen_urls:
                seen_urls[s.url] = _probe_url(s.url)
            vendor_status[s.vendor] = seen_urls[s.url]

    scanned_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    report: dict[str, Any] = {
        "scanned_at": scanned_at,
        "count": len(systems),
        "frontier_count": len(shell),
        "vendors": sorted({s.vendor for s in systems}),
        "vendor_status": vendor_status,
        "systems": [
            {**asdict(s), "on_shell": s.id in shell_ids, "inside_shell": s.id not in shell_ids}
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
