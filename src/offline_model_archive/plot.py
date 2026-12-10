"""Static score-vs-download-size chart (PNG), for review and for the README."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from offline_model_archive.config import Config
from offline_model_archive.perf import perf_points

BLUE, GRAY, TEXT, TEXT2, GRID = "#257de0", "#9c9c9c", "#191919", "#666666", "#e6e6e6"


def make_plot(
    cfg: Config | None,
    out: Path | None = None,
    points: list[dict[str, Any]] | None = None,
    score_label: str | None = None,
) -> Path:
    try:
        import matplotlib
        import matplotlib.ticker

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError as e:  # pragma: no cover - depends on optional extra
        raise SystemExit(
            "plotting needs the [plot] extra: pip install 'offline-model-archive[plot]'"
        ) from e

    if points is None:
        assert cfg is not None
        points = perf_points(cfg)
    y_label = score_label or (cfg.score_label if cfg else "Score")
    if not points:
        raise SystemExit("no scored models: add `score = ...` to models or [[reference]] entries")
    if out is None:
        assert cfg is not None
        out = cfg.paths.plot
    xs_all = [p["gb"] for p in points]
    lo, hi = min(xs_all) / 1.6, max(xs_all) * 1.7
    ys_all = [p["score"] for p in points]
    ymin, ymax = max(0.0, min(ys_all) - 6), max(ys_all) + 5

    fig, ax = plt.subplots(figsize=(9, 6.2), dpi=150)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#bbbbbb")
    ax.set_xscale("log")
    ax.set_xlim(lo, hi)
    ax.set_ylim(ymin, ymax)
    ax.grid(True, which="major", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    xs = np.logspace(np.log10(lo), np.log10(hi), 200)
    for k in (100, 30, 10, 3):  # dashed guides: equal score per 100 GB
        ax.plot(xs, k * xs / 100, ls=(0, (3, 3)), color="#c8c8c8", lw=1, zorder=1)
        y_guide = ymin + 2
        x_guide = 100 * y_guide / k
        if lo < x_guide < hi:
            ax.text(x_guide * 1.05, y_guide, f"{k}/100 GB", fontsize=7.5, color=TEXT2)
    texts = []
    for archived, color, label in ((False, GRAY, "Reference only"), (True, BLUE, "In archive")):
        pts = [p for p in points if p["archived"] == archived]
        if not pts:
            continue
        ax.scatter([p["gb"] for p in pts], [p["score"] for p in pts], s=56, color=color,
                   edgecolor="white", linewidth=1.5, zorder=3, label=label)  # fmt: skip
        for p in pts:
            texts.append(ax.text(p["gb"] * 1.06, p["score"] + 0.5, p["name"], fontsize=8,
                                 color=TEXT if archived else TEXT2, zorder=4))  # fmt: skip
    try:
        from adjustText import adjust_text

        adjust_text(texts, x=xs_all, y=ys_all, ax=ax, expand=(1.15, 1.4),
                    arrowprops={"arrowstyle": "-", "color": "#bbbbbb", "lw": 0.6})  # fmt: skip
    except ImportError:  # labels may overlap without adjustText
        pass
    ax.set_xlabel("Download size, GB (log scale)", color=TEXT2, fontsize=9)
    ax.set_ylabel(y_label, color=TEXT2, fontsize=9)
    ax.tick_params(colors=TEXT2, labelsize=8.5)
    ticks = [t for t in (1, 3, 10, 30, 100, 300, 1000, 3000) if lo < t < hi]
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{t:,}" for t in ticks])
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_title("Model score vs. download size", loc="left", fontsize=12.5, color=TEXT, pad=14)
    ax.legend(loc="upper left", frameon=False, fontsize=8.5)
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor="white", metadata={"Software": None})
    plt.close(fig)
    return out
