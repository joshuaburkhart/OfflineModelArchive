"""Static 3D frontier chart (score x storage x estimated VRAM), for review and for the README."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from offline_model_archive.config import Config

BLUE, ORANGE, GRAY, TEXT, TEXT2 = "#257de0", "#f47230", "#9c9c9c", "#191919", "#666666"
GOOD, CRIT = "#0aac23", "#dc3c3d"


def _ticks(lo: float, hi: float) -> list[float]:
    return [t for t in (0.3, 1, 3, 10, 30, 100, 300, 1000, 3000) if lo <= math.log10(t) <= hi]


def _label(v: float) -> str:
    return f"{v / 1000:g} TB" if v >= 1000 else f"{v:g} GB"


def make_plot(
    cfg: Config | None,
    out: Path | None = None,
    picture: dict[str, Any] | None = None,
    highlight: str | None = None,
) -> Path:
    """Render the frontier picture (from ``scan.replace.compute`` or demo data) to a PNG."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as e:  # pragma: no cover - depends on optional extra
        raise SystemExit(
            "plotting needs the [plot] extra: pip install 'offline-model-archive[plot]'"
        ) from e
    if picture is None:
        from offline_model_archive.scan import replace

        assert cfg is not None
        picture = replace.compute(cfg)
    if out is None:
        assert cfg is not None
        out = cfg.paths.plot
    points = picture["points"]
    if not points:
        raise SystemExit("no scored models yet: run `oma scan` or add `score = ...` to models")

    log = math.log10
    xs = [log(p["storage_gb"]) for p in points]
    ys = [log(p["vram_gb"]) for p in points]
    zs = [p["score"] for p in points]
    x0, x1, y0, y1 = min(xs) - 0.1, max(xs) + 0.1, min(ys) - 0.1, max(ys) + 0.1
    z0 = max(0.0, min(zs) - 3)

    fig = plt.figure(figsize=(10, 7.2), dpi=150)
    ax = fig.add_subplot(projection="3d")
    ax.view_init(elev=22, azim=-58)

    # Staircase frontier surface: the top face of each (storage, VRAM) cell, translucent.
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    s = picture["surface"]
    gx = [log(v) for v in s["xs"]] + [x1]
    gy = [log(v) for v in s["ys"]] + [y1]
    faces = []
    for i in range(len(s["xs"])):
        for j in range(len(s["ys"])):
            z = s["z"][i][j]
            if z is not None:
                faces.append(
                    [
                        (gx[i], gy[j], z),
                        (gx[i + 1], gy[j], z),
                        (gx[i + 1], gy[j + 1], z),
                        (gx[i], gy[j + 1], z),
                    ]
                )
    ax.add_collection3d(
        Poly3DCollection(faces, facecolor=BLUE, edgecolor=BLUE, linewidths=0.3, alpha=0.18)
    )

    prop = next((p for p in picture.get("proposals", []) if p["id"] == highlight), None)
    focus = {prop["remove"]["id"], prop["keep"]["id"]} if prop else set()
    for p, x, y, z in zip(points, xs, ys, zs, strict=True):
        dim = 0.25 if focus and p["id"] not in focus else 1.0
        ax.plot([x, x], [y, y], [z0, z], color=GRAY, linewidth=0.6, linestyle=":", alpha=dim)
        if p["kind"] == "candidate":
            ax.scatter(x, y, z, marker="D", s=40, color=ORANGE, alpha=dim, depthshade=False)
        elif p["kind"] == "reference":
            ax.scatter(x, y, z, s=14, color=GRAY, alpha=dim, depthshade=False)
        elif p["inside_shell"]:
            ax.scatter(
                x,
                y,
                z,
                s=46,
                facecolors="white",
                edgecolors=GRAY,
                linewidths=1.5,
                alpha=dim,
                depthshade=False,
            )
        else:
            ax.scatter(
                x,
                y,
                z,
                s=46,
                color=BLUE,
                edgecolors="white",
                linewidths=1,
                alpha=dim,
                depthshade=False,
            )
        if (p["on_shell"] and not focus) or p["id"] in focus:
            below = prop is not None and p["id"] == prop["remove"]["id"]
            ax.text(
                x, y, z - 2.8 if below else z + 1.2, p["name"], fontsize=7.5, color=TEXT, alpha=dim
            )
    if prop:
        by = {p["id"]: (log(p["storage_gb"]), log(p["vram_gb"]), p["score"]) for p in points}
        a, b = by.get(prop["remove"]["id"]), by.get(prop["keep"]["id"])
        if a and b:
            ax.plot(*zip(a, b, strict=True), color=TEXT2, linestyle="--", linewidth=1)
            ax.scatter(
                *a, s=260, facecolors="none", edgecolors=CRIT, linewidths=2, depthshade=False
            )
            ax.scatter(
                *b, s=260, facecolors="none", edgecolors=GOOD, linewidths=2, depthshade=False
            )
        fig.text(0.02, 0.02, prop["explanation"], fontsize=7.5, color=TEXT2, wrap=True)

    tx, ty = _ticks(x0, x1), _ticks(y0, y1)
    ax.set_xticks([log(t) for t in tx], [_label(t) for t in tx], fontsize=7)
    ax.set_yticks([log(t) for t in ty], [_label(t) for t in ty], fontsize=7)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_zlim(z0, max(zs) + 4)
    ax.tick_params(axis="z", labelsize=7)
    ax.set_xlabel("Storage (log)", fontsize=8.5, color=TEXT2)
    ax.set_ylabel("VRAM, estimated (log)", fontsize=8.5, color=TEXT2)
    ax.set_zlabel(picture.get("metric_label", "Score"), fontsize=8.5, color=TEXT2)
    ax.set_title("Frontier surface: score × storage × VRAM", loc="left", fontsize=12, color=TEXT)
    for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
        axis.pane.set_alpha(0.0)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor="white", metadata={"Software": None}, bbox_inches="tight")
    plt.close(fig)
    return out
