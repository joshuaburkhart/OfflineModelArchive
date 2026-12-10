"""Pareto frontier of score versus download size."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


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
