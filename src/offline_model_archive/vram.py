"""Estimate the memory needed to run a model fully on a GPU (or in unified memory).

For a folder holding several quantizations, the *smallest* runnable one counts, plus its vision
projector: ``weights x 1.08 + 1.5 GB`` (runtime buffers and an 8k-token context). Full-precision
safetensors count all weights. It is an estimate; set ``vram_gb`` in the config to override it.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from offline_model_archive.scan.sizes import SKIP_DIRS, quant_tag

OVERHEAD = 1.08
CONTEXT_GB = 1.5
LABEL = "estimated VRAM (full GPU offload, 8k context)"


def estimate_from_bytes(weight_bytes: int) -> float:
    return round(weight_bytes / 1e9 * OVERHEAD + CONTEXT_GB, 1)


def estimate_vram_gb(model: Any) -> float | None:
    """VRAM estimate for a ManifestModel (None for runtimes or models without weights)."""
    if getattr(model, "vram_gb", None):
        return float(model.vram_gb)
    if getattr(model, "kind", "model") == "runtime":
        return None
    groups: dict[str, int] = defaultdict(int)
    projector = 0
    safetensors = 0
    for f in model.files:
        path = f.path
        if path.endswith(".safetensors"):
            safetensors += f.size
        elif path.endswith(".gguf") and not path.startswith(SKIP_DIRS):
            if "mmproj" in path.lower():
                projector = projector or f.size
            else:
                groups[quant_tag(path) or "default"] += f.size
    if groups:
        return estimate_from_bytes(min(groups.values()) + projector)
    if safetensors:
        return estimate_from_bytes(safetensors)
    return None
