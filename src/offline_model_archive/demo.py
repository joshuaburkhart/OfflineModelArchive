"""Synthetic, deterministic dashboard data for `oma dashboard --demo` and README screenshots."""

from __future__ import annotations

import math
import random
import time
from typing import Any

GB = 1_000_000_000

# id, name, tier, tier label, min hardware, score, GB, fraction done, status
DEMO_MODELS: list[tuple[str, str, str, str, str, float | None, float, float, str]] = [
    ("qwen3-4b", "Qwen3-4B (Q8_0)", "t0-edge", "T0 · Edge / CPU (8–16 GB RAM)", "8 GB RAM, CPU ok", None, 4.3, 1.0, "done"),
    ("qwen3.5-9b", "Qwen3.5-9B (Q8_0, vision)", "t0-edge", "T0 · Edge / CPU (8–16 GB RAM)", "16 GB RAM / 12 GB GPU", None, 10.4, 1.0, "done"),
    ("gemma-4-e4b", "Gemma 4 E4B (Q8_0, vision)", "t0-edge", "T0 · Edge / CPU (8–16 GB RAM)", "12 GB RAM, phone/laptop", None, 9.3, 1.0, "done"),
    ("minicpm5-15b-a2.5b", "MiniCPM5-15B-A2.5B (Q4_K_M)", "t0-edge", "T0 · Edge / CPU (8–16 GB RAM)", "16 GB RAM, CPU ok", 11, 9.1, 1.0, "done"),
    ("qwen3.8-27b", "Qwen3.8-27B (UD-Q4_K_XL + Q8_0)", "t1-24gb", "T1 · One 24 GB GPU / 32 GB Mac", "24 GB GPU (Q4) / 32 GB (Q8)", 20, 47.6, 0.71, "downloading"),
    ("muse-glimmer-30b", "Muse Glimmer 30B (UD-Q4_K_XL + Q8_0)", "t1-24gb", "T1 · One 24 GB GPU / 32 GB Mac", "24 GB GPU (Q4) / 32 GB (Q8)", None, 49.3, 0.38, "downloading"),
    ("gemma-4-31b", "Gemma 4 31B (Q8_0)", "t1-24gb", "T1 · One 24 GB GPU / 32 GB Mac", "40 GB GPU/Mac (Q8)", None, 34.3, 0.12, "downloading"),
    ("devstral-small-2-24b", "Devstral Small 2 24B (Q8_0)", "t1-24gb", "T1 · One 24 GB GPU / 32 GB Mac", "32 GB GPU/Mac (Q8)", None, 25.9, 0.0, "planned"),
    ("qwen4-35b-a3b", "Qwen4-35B-A3B (UD-Q4_K_XL + Q8_0)", "t2-48gb", "T2 · 48 GB GPU / 64 GB Mac", "24 GB GPU + RAM (Q4)", 25, 99.6, 0.0, "planned"),
    ("qwen3-coder-next", "Qwen3-Coder-Next 80B-A3B (UD-Q4_K_XL)", "t2-48gb", "T2 · 48 GB GPU / 64 GB Mac", "48 GB GPU / 64 GB Mac", None, 49.6, 0.0, "planned"),
    ("qwen3.8-flash-next", "Qwen3.8-Flash-Next (UD-Q3_K_XL)", "t3-128gb", "T3 · 128 GB workstation", "128 GB RAM/unified", 28, 90.4, 0.0, "planned"),
    ("ernie-5.5-flash-preview", "ERNIE 5.5 Flash Preview (MXFP4)", "t4-256gb", "T4 · 192–384 GB memory", "192 GB RAM/unified", 31, 162.2, 0.0, "planned"),
    ("deepseek-v4.1-flash-1017", "DeepSeek V4.1 Flash 1017 (UD-Q2_K_XL)", "t5-server", "T5 · 256 GB+ / server", "256 GB RAM", 32, 334.8, 0.0, "planned"),
]  # fmt: skip

DEMO_PERF = [
    ("Kimi K3.1 Pro", 47, 1509, False), ("Amazon Ergo", 38, 622, True), ("Tencent Hy4", 35, 786, False),
    ("Ling 3.2 Flash", 33, 575, False), ("DeepSeek V4.1 Flash", 32, 335, True), ("ERNIE 5.5 Flash", 31, 162, True),
    ("Inkling 2 Small", 31, 354, False), ("MiniMax-M3.1-Flash", 29, 251, True), ("Qwen3.8-Flash-Next", 28, 90, True),
    ("GLM-5.3-Flash", 28, 200, False), ("MiMo-V2.6-Flash", 27, 169, True), ("Mistral Large 4", 26, 610, False),
    ("Muse Spark Open", 25, 470, False), ("Qwen4-35B-A3B", 25, 36, True), ("Qwen3.8-27B", 20, 18, True),
    ("MiniCPM5-15B-A2.5B", 11, 9.1, True),
]  # fmt: skip

DEMO_EVENTS = [
    "2026-12-11T14:02:11 START    gemma-4-31b                  starting of 34.3 GB",
    "2026-12-11T13:58:40 INFO     qwen3.8-27b                  verified Qwen3.8-27B-UD-Q4_K_XL.gguf (17.7 GB)",
    "2026-12-11T13:41:05 DONE     minicpm5-15b-a2.5b           complete and verified (9.1 GB)",
    "2026-12-11T13:20:37 STALL    muse-glimmer-30b             Muse-Glimmer-30B-Q8_0.gguf: stalled: 1.2 MB in 300s; restarting connection",
    "2026-12-11T12:55:14 DONE     gemma-4-e4b                  complete and verified (9.3 GB)",
    "2026-12-11T12:31:48 START    muse-glimmer-30b             resuming at 6.2 GB of 49.3 GB",
    "2026-12-11T12:31:47 INFO     -                            manager started (pid 4242), 13 models, 926.8 GB",
]


def _wave(t: float, seed: int) -> float:
    """Smooth pseudo-random signal in [0, 1] from a few incommensurate sines."""
    r = random.Random(seed)
    phases = [r.uniform(0, 6.28) for _ in range(4)]
    v = (
        math.sin(t / 37 + phases[0]) * 0.45
        + math.sin(t / 11 + phases[1]) * 0.25
        + math.sin(t / 4.3 + phases[2]) * 0.18
        + math.sin(t / 1.7 + phases[3]) * 0.12
    )
    return 0.5 + v / 2


def demo_rates(t: float) -> dict[str, float]:
    archive = 2.4e6 + 1.1e6 * _wave(t, 1)
    other = 0.25e6 + 0.6e6 * max(0.0, _wave(t, 2) - 0.35)
    return {"archive": archive, "rx": archive * 1.04 + other, "tx": 0.06e6 + 0.12e6 * _wave(t, 3)}


def demo_state(now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    models: list[dict[str, Any]] = []
    for mid, name, tier, label, hw, score, gb, frac, status in DEMO_MODELS:
        total = int(gb * GB)
        speed = 0.0
        if status == "downloading":
            speed = {"qwen3.8-27b": 1.4e6, "muse-glimmer-30b": 1.0e6, "gemma-4-31b": 0.6e6}[mid]
            frac = min(0.99, frac + speed * ((now % 3600) / total))
        done = int(total * frac)
        nfiles = {"done": 3, "downloading": 1, "planned": 0}[status]
        models.append({
            "id": mid, "name": name, "tier": tier, "tier_label": label, "min_hw": hw, "score": score,
            "repo": "example/" + mid, "license": "apache-2.0", "status": status, "done_bytes": done,
            "total_bytes": total, "files_done": nfiles, "files_total": 3 if status != "downloading" else 4,
            "speed_bps": speed, "eta_s": (total - done) / speed if speed else None,
            "active_files": [{"path": "model.gguf", "phase": "downloading", "done": done, "size": total,
                              "source": "huggingface"}] if status == "downloading" else [],
            "error": None,
        })  # fmt: skip
    for m in models:
        m.update(
            origin="config",
            upstream=None,
            provenance={
                "score": {"value": m["score"], "source": "config file"}
                if m["score"] is not None
                else None,
                "size": {"source": "Hugging Face API", "bytes": m["total_bytes"]},
                "weights": ["huggingface", "modelscope"],
            },
        )
    for m in models:
        m.update(kind="model", requires=["llama.cpp-b13146"], arch="qwen35", needed_by=[])
    models.insert(0, {
        "id": "llama.cpp-b13146", "name": "llama.cpp b13146 (Linux, macOS, Windows builds + source)",
        "tier": "runtimes", "tier_label": "Runtimes · software needed to run the models", "min_hw": "any",
        "score": None, "repo": "ggml-org/llama.cpp", "license": "MIT", "status": "done",
        "done_bytes": int(1.56 * GB), "total_bytes": int(1.56 * GB), "files_done": 13, "files_total": 13,
        "speed_bps": 0.0, "eta_s": None, "active_files": [], "error": None, "origin": "config", "upstream": None,
        "kind": "runtime", "requires": [], "arch": None, "needed_by": [m["id"] for m in models],
        "provenance": {"size": {"source": "GitHub releases API", "bytes": int(1.56 * GB)}, "weights": ["github"]},
    })  # fmt: skip
    models.insert(1, {
        "id": "lfm3-1.7b", "name": "LFM3-1.7B (Q8_0)", "tier": "t0-edge", "tier_label": DEMO_MODELS[0][3],
        "min_hw": "≈2 GB RAM/VRAM", "score": 6, "repo": "unsloth/LFM3-1.7B-GGUF", "license": "other",
        "status": "downloading", "done_bytes": int(0.4 * GB), "total_bytes": int(1.1 * GB), "files_done": 1,
        "files_total": 2, "speed_bps": 3.0e5, "eta_s": 2300.0, "error": None, "origin": "scan",
        "upstream": "LiquidAI/LFM3-1.7B",
        "active_files": [{"path": "LFM3-1.7B-Q8_0.gguf", "phase": "downloading", "done": int(0.4 * GB),
                          "size": int(1.1 * GB), "source": "huggingface"}],
        "provenance": {"score": {"value": 6, "source": "OpenRouter (relays Artificial Analysis)",
                                 "metric_label": "Artificial Analysis Intelligence Index"},
                       "size": {"source": "Hugging Face API", "bytes": int(1.1 * GB)}, "weights": ["huggingface", "modelscope"]},
    })  # fmt: skip
    done = sum(m["done_bytes"] for m in models)
    total = sum(m["total_bytes"] for m in models)
    speed = demo_rates(now)["archive"]
    return {
        "updated": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)), "updated_epoch": now,
        "pid": 4242, "started": now - 9000, "paused_all": False, "guard": None, "free_bytes": int(2.21e12),
        "score_label": "AA Intelligence Index v5", "done_bytes": done, "total_bytes": total,
        "speed_bps": speed, "net_bytes": int(now * 3e6), "eta_s": (total - done) / speed, "models": models,
    }  # fmt: skip


def demo_storage() -> dict[str, Any]:
    disk = demo_telemetry()["disk"]
    kept, left = disk["archive_bytes"] / GB, disk["remaining_bytes"] / GB
    return {
        "settings": {"allocation_gb": 1200.0, "swap_gb": 350.0, "min_free_gb": 500.0},
        "total_gb": disk["total"] / GB, "free_gb": disk["free"] / GB,
        "other_gb": max(0, disk["used"] / GB - kept), "kept_gb": kept, "remaining_gb": left,
        "kept_planned_gb": kept + left, "swap_used_gb": 0.0, "swap_committed_gb": 0.0,
    }  # fmt: skip


def demo_perf() -> list[dict[str, Any]]:
    return [
        {"name": n, "score": s, "gb": g, "archived": a, "pts_per_100gb": round(100 * s / g, 2)}
        for n, s, g, a in DEMO_PERF
    ]


def demo_telemetry(now: float | None = None, window: int = 600) -> dict[str, Any]:
    now = time.time() if now is None else now
    end = math.floor(now)
    samples = [{"t": float(t), **demo_rates(t)} for t in range(end - window + 1, end + 1)]
    st = demo_state(now)
    return {
        "interval": 1.0,
        "net_available": True,
        "samples": samples,
        "disk": {
            "total": int(4.0e12), "used": int(1.79e12), "free": int(2.21e12),
            "archive_bytes": st["done_bytes"], "remaining_bytes": st["total_bytes"] - st["done_bytes"],
        },
    }  # fmt: skip


def demo_scan(now: float | None = None) -> dict[str, Any]:
    """A representative scan report (values mirror a real scan of the example library)."""
    now = time.time() if now is None else now
    or_src = "OpenRouter (relays Artificial Analysis)"

    def cand(
        name: str,
        score: float,
        gb: float | None,
        decision: str,
        reason: str,
        upstream: str,
        **kw: Any,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "key": name.lower(), "name": name, "upstream": upstream, "score": score, "score_source": or_src,
            "score_url": "https://openrouter.ai/models", "gb": gb, "decision": decision, "reason": reason,
            "pts_per_100gb": round(100 * score / gb, 2) if gb else None, "open_weights": {"OpenRouter": True},
        }  # fmt: skip
        row.update(kw)
        return row

    return {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - 3 * 3600)), "epoch": now - 3 * 3600,
        "duration_s": 412.0, "metric": "aa_intelligence_index", "metric_label": "Artificial Analysis Intelligence Index",
        "index_version": "v5", "auto_add": True, "interval_hours": 24, "enabled": True,
        "sources": [
            {"name": "OpenRouter catalog", "ok": True, "items": 363, "from_cache": False, "error": None, "note": ""},
            {"name": "Artificial Analysis API", "ok": True, "items": 412, "from_cache": False, "error": None, "note": "index v5"},
            {"name": "Epoch AI models", "ok": True, "items": 1919, "from_cache": True, "error": None, "note": ""},
            {"name": "Epoch Capabilities Index", "ok": True, "items": 264, "from_cache": True, "error": None, "note": ""},
            {"name": "LMArena leaderboard", "ok": True, "items": 427, "from_cache": False, "error": None, "note": ""},
        ],
        "frontier": [{"name": n, "score": s, "gb": g} for n, s, g, a in DEMO_PERF if a],
        "candidates": [
            cand("LFM3-1.7B", 6, 1.1, "added", "extends the score-per-GB frontier", "LiquidAI/LFM3-1.7B",
                 repo="unsloth/LFM3-1.7B-GGUF", quant="Q8_0", id="lfm3-1.7b",
                 checks=[{"source": "ModelScope", "available": True, "matches": True}]),
            cand("Kimi K3.1 Pro", 47, 1509, "skip", "1509 GB exceeds max_model_gb (700)", "moonshotai/Kimi-K3.1-Pro"),
            cand("Hy4", 35, None, "skip", "no downloadable build in the preferred formats", "tencent/Hy4"),
            cand("GLM 5.3", 32, 467.3, "skip", "dominated by archived DeepSeek V4.1 Flash 1017 (32 at 334.8 GB)", "zai-org/GLM-5.3",
                 repo="unsloth/GLM-5.3-GGUF", quant="UD-Q4_K_XL"),
            cand("Inkling 2 Mini", 20, 18.3, "skip", "dominated by archived Qwen3.8-27B (20 at 17.7 GB)", "thinkingmachines/Inkling-2-Mini",
                 repo="unsloth/Inkling-2-Mini-GGUF", quant="UD-Q4_K_XL"),
        ],
        "added": ["lfm3-1.7b"],
        "ollama_checks": [],
    }  # fmt: skip


def demo_frontier(
    *, context_k: int = 8, kwh_rate: float = 0.40, weight_mode: str = "anderson"
) -> dict[str, Any]:
    """3D frontier data (score, storage, estimated VRAM) with replacement proposals."""
    from offline_model_archive.scan.frontier import Point3, dominates, envelope, pareto
    from offline_model_archive.scan.replace import explanation
    from offline_model_archive.vram import LABEL, estimate_from_bytes

    def p(mid: str, name: str, score: float, storage: float, weights: float) -> Point3:
        return Point3(mid, name, score, storage, estimate_from_bytes(int(weights * 1e9)))

    archived = [
        p("lfm3-1.7b", "LFM3-1.7B", 6, 1.1, 1.1),
        p("minicpm5-15b-a2.5b", "MiniCPM5-15B-A2.5B", 11, 9.1, 9.1),
        p("qwen3.8-27b", "Qwen3.8-27B (Q4 + Q8)", 20, 47.6, 18.6),
        p("qwen3.8-27b-bf16", "Qwen3.8-27B BF16 master", 20, 55.6, 55.6),
        p("qwen4-35b-a3b", "Qwen4-35B-A3B (Q4 + Q8)", 25, 99.6, 37.1),
        p("qwen3.8-flash-next", "Qwen3.8-Flash-Next", 28, 90.4, 90.4),
        p("mimo-v2.6-flash", "MiMo-V2.6-Flash", 27, 168.9, 168.9),
        p("minimax-m3.1-flash", "MiniMax-M3.1-Flash", 29, 251.1, 251.1),
        p("deepseek-v4.1-flash-1017", "DeepSeek V4.1 Flash", 32, 334.8, 334.8),
        p("amazon-ergo", "Amazon Ergo", 38, 622.0, 622.0),
    ]
    candidates = [
        Point3(
            "candidate:thinkingmachines/Inkling-2-Mini",
            "Inkling 2 Mini",
            20,
            18.3,
            21.3,
            False,
            "candidate",
        )
    ]
    refs = [Point3("ref:" + n, n, s, g, estimate_from_bytes(int(g * 1e9)), False, "reference")
            for n, s, g, a in DEMO_PERF if not a]  # fmt: skip
    shell = {q.id for q in pareto(archived)}
    proposals = []
    for a in archived:
        doms = [b for b in archived + candidates if b.id != a.id and dominates(b, a)]
        if doms:
            b = max(doms, key=lambda d: (d.score, -d.storage_gb))
            proposals.append({
                "id": f"{a.id}->{b.id}", "status": "proposed",
                "remove": {"id": a.id, "name": a.name, "score": a.score, "storage_gb": a.storage_gb, "vram_gb": a.vram_gb},
                "keep": {"id": b.id, "name": b.name, "score": b.score, "storage_gb": b.storage_gb, "vram_gb": b.vram_gb,
                         "archived": b.archived},
                "frees_gb": round(a.storage_gb - (0 if b.archived else b.storage_gb), 1),
                "download_gb": 0 if b.archived else b.storage_gb,
                "explanation": explanation(a, b, b.archived, b.storage_gb),
            })  # fmt: skip
    llm_urls = {
        q.id: f"https://huggingface.co/models?search={q.name.replace(' ', '+')}"
        for q in [*archived, *candidates, *refs]
    }
    points = [{**q.__dict__, "source_url": llm_urls[q.id], "on_shell": q.id in shell, "inside_shell": q.archived and q.id not in shell}
              for q in [*archived, *candidates, *refs]]  # fmt: skip
    from offline_model_archive.scan.hardware import AUTHORITATIVE_CATALOG, compute_dual_shell

    hw = compute_dual_shell(
        archived,
        list(AUTHORITATIVE_CATALOG),
        llm_urls=llm_urls,
        context_k=context_k,
        kwh_rate=kwh_rate,
        weight_mode=weight_mode,
    )
    hw["scanned_at"] = "2026-12-13T00:00:00"
    return {
        "metric_label": "AA Intelligence Index v5", "vram_label": LABEL, "points": points,
        "surface": envelope(archived), "hardware": hw, "proposals": proposals, "storage_limit_gb": 1200,
        "archive_gb": 102.0, "unscored": ["Gemma 4 31B", "Muse Glimmer 30B", "Devstral Small 2 24B"],
    }  # fmt: skip
