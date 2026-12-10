"""Score-per-size data shared by the dashboard chart and `oma plot`."""

from __future__ import annotations

from typing import Any

from offline_model_archive.config import Config
from offline_model_archive.manifest import load_manifest


def perf_points(cfg: Config) -> list[dict[str, Any]]:
    """One point per scored model: archived models plus `[[reference]]` comparison models.

    Size is ``plot_gb`` when set (useful when a model folder holds several quantizations),
    otherwise the size of everything selected for that model.
    """
    sizes = {m.id: m.total_bytes / 1e9 for m in load_manifest(cfg.paths.manifest)}
    points: list[dict[str, Any]] = []
    for spec in cfg.models:
        if spec.score is None:
            continue
        gb = spec.plot_gb or sizes.get(spec.id)
        if not gb:
            continue
        points.append(
            {
                "name": spec.name.split(" (")[0],
                "score": spec.score,
                "gb": round(gb, 1),
                "archived": True,
            }
        )
    for ref in cfg.reference:
        points.append({"name": ref.name, "score": ref.score, "gb": ref.size_gb, "archived": False})
    for p in points:
        p["pts_per_100gb"] = round(100 * p["score"] / p["gb"], 2)
    return points
