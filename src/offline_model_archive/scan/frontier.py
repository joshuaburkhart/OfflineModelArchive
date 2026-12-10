"""Pareto frontier of score versus download size."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Point:
    name: str
    score: float
    gb: float

    @property
    def per_100gb(self) -> float:
        return 100 * self.score / self.gb if self.gb else 0.0


def frontier(points: Iterable[Point]) -> list[Point]:
    """Points not dominated by any other (no other is both no larger and at least as good)."""
    best: list[Point] = []
    top = float("-inf")
    for p in sorted(points, key=lambda p: (p.gb, -p.score)):
        if p.score > top:
            best.append(p)
            top = p.score
    return best


def dominated_by(candidate: Point, archived: Iterable[Point]) -> Point | None:
    """The archived model that makes ``candidate`` pointless, if any.

    A candidate is dominated when an archived model is no larger *and* scores at least as high.
    Everything else extends the frontier: a better score at some size, or the same score smaller.
    """
    blockers = [p for p in archived if p.gb <= candidate.gb and p.score >= candidate.score]
    return min(blockers, key=lambda p: p.gb) if blockers else None


# ---------------- three axes: score, storage and VRAM ----------------
@dataclass(frozen=True)
class Point3:
    """A model in score / storage / VRAM space. ``archived`` is False for candidates."""

    id: str
    name: str
    score: float
    storage_gb: float
    vram_gb: float
    archived: bool = True
    kind: str = "archived"  # archived | candidate | reference


def dominates(b: Point3, a: Point3) -> bool:
    """``b`` is at least as good as ``a`` on every axis and strictly better on one."""
    no_worse = b.storage_gb <= a.storage_gb and b.vram_gb <= a.vram_gb and b.score >= a.score
    better = b.storage_gb < a.storage_gb or b.vram_gb < a.vram_gb or b.score > a.score
    return no_worse and better


def pareto(points: Iterable[Point3]) -> list[Point3]:
    """The non-dominated points: the models that sit on the frontier surface."""
    pts = list(points)
    return [p for p in pts if not any(dominates(q, p) for q in pts if q is not p)]


def envelope(points: Iterable[Point3]) -> dict[str, list[Any]]:
    """Staircase frontier surface: best score reachable within each (storage, VRAM) budget.

    Returns grid axes ``xs`` (storage) and ``ys`` (VRAM) built from the points' own values and
    ``z[i][j]`` = max score of points with storage <= xs[i] and VRAM <= ys[j] (None if none fit).
    """
    pts = list(points)
    xs = sorted({p.storage_gb for p in pts})
    ys = sorted({p.vram_gb for p in pts})
    z = [
        [
            max((p.score for p in pts if p.storage_gb <= x and p.vram_gb <= y), default=None)
            for y in ys
        ]
        for x in xs
    ]
    return {"xs": xs, "ys": ys, "z": z}
