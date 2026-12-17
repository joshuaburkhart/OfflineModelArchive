"""The scan: find new open-weight models that beat the archive's score-per-GB frontier.

1. Load catalogs (scores, open-weight status, repo ids) from the configured sources.
2. Place every archived model on the frontier (score from the sources, size from the manifest).
3. For each open-weight model not already archived: find a downloadable build (official repo or a
   trusted GGUF publisher), measure it (Hugging Face API, cross-checked with ModelScope/Ollama),
   and keep it only if no archived model is both smaller and at least as good.
4. Within the size/space budgets, add it automatically (or record it as a suggestion), with full
   provenance for every number. The running downloader picks new models up within a minute.
"""

from __future__ import annotations

import logging
import re
import shutil
import time
from collections.abc import Callable
from typing import Any, cast

from offline_model_archive.config import Config
from offline_model_archive.events import EventLog, write_json_atomic
from offline_model_archive.manifest import (
    ManifestModel,
    build_manifest,
    load_manifest,
    save_manifest,
)
from offline_model_archive.scan import catalog as cat_mod
from offline_model_archive.scan.catalog import (
    METRIC_LABELS,
    Catalog,
    Entry,
    build_catalog,
    normalize,
)
from offline_model_archive.scan.frontier import Point, Point3, dominates, frontier
from offline_model_archive.scan.http import Fetcher
from offline_model_archive.scan.sizes import HubApi, check_modelscope, check_ollama, find_build
from offline_model_archive.scan.store import (
    largest_tier,
    load_discovered,
    report_path,
    save_discovered,
)
from offline_model_archive.storage import load_settings
from offline_model_archive.vram import estimate_from_bytes, estimate_vram_gb

log = logging.getLogger(__name__)

LOADERS: dict[str, tuple[str, Callable[..., Any]]] = {
    "openrouter": ("OpenRouter catalog", cat_mod.load_openrouter),
    "artificial_analysis": ("Artificial Analysis API", cat_mod.load_artificial_analysis),
    "epoch": ("Epoch AI models", cat_mod.load_epoch_models),
    "epoch_eci": ("Epoch Capabilities Index", cat_mod.load_epoch_eci),
    "lmarena": ("LMArena leaderboard", cat_mod.load_lmarena),
}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-._")[:60] or "model"


def _display(name: str) -> str:
    return name.split(": ", 1)[-1]


def load_sources(cfg: Config, fetcher: Fetcher) -> Catalog:
    key = cfg.scan.aa_api_key()
    plan = []
    for source in cfg.scan.sources:
        label, loader = LOADERS[source]
        if source == "artificial_analysis":
            plan.append((label, lambda c, f, loader=loader: loader(c, f, key or "")))
        else:
            plan.append((label, loader))
    return build_catalog(fetcher, key, plan)


def archive_points(
    cfg: Config, models: list[ManifestModel], cat: Catalog
) -> list[tuple[ManifestModel, Point, str]]:
    """Each archived model with the score used for the frontier, and where that score came from."""
    out = []
    for m in models:
        gb = m.plot_gb or m.total_bytes / 1e9
        if not gb:
            continue
        entry = cat.find(*(x for x in (m.upstream, m.repo, m.name) if x))
        observed = entry.best(cfg.scan.metric) if entry else None
        if observed:
            out.append((m, Point(m.name, observed.value, gb), observed.source))
        elif m.score is not None:
            out.append((m, Point(m.name, m.score, gb), "config file"))
    return out


def tier_for(cfg: Config, gb: float) -> str:
    for tier, max_gb in sorted(cfg.scan.tier_max_gb.items(), key=lambda kv: kv[1]):
        if gb <= max_gb:
            return tier
    return largest_tier(cfg)


def candidate_entries(
    cfg: Config, cat: Catalog, archived: list[ManifestModel], ignored: set[str]
) -> list[Entry]:
    known = set()
    for m in archived:
        for ident in (m.repo, m.upstream, m.name):
            if ident:
                known.add(normalize(ident))
                known.add(ident.lower())
    metric = cfg.scan.metric
    out = []
    for e in cat.entries.values():
        best = e.best(metric)
        if not (e.is_open and best and e.hf_repo):
            continue
        if e.key in ignored or e.hf_repo.lower() in ignored:
            continue
        if {e.key, normalize(e.hf_repo), e.hf_repo.lower()} & known:
            continue
        if cfg.scan.min_score is not None and best.value < cfg.scan.min_score:
            continue
        out.append(e)
    return sorted(out, key=lambda e: -cast(Any, e.best(metric)).value)


def run_scan(
    cfg: Config,
    *,
    hub: HubApi | None = None,
    fetcher: Fetcher | None = None,
    catalog: Catalog | None = None,
    add: bool | None = None,
    free_bytes: int | None = None,
) -> dict[str, Any]:
    """Run one scan and return (and save) its report. ``add=False`` never changes the queue."""
    started = time.time()
    s = cfg.scan
    events = EventLog(cfg.paths.events)
    fetcher = fetcher or Fetcher(
        cache_dir=cfg.paths.state_dir / "scan-cache",
        ttl_seconds=min(6 * 3600, s.interval_hours * 1800),
    )
    if hub is None:
        from huggingface_hub import HfApi

        hub = cast(HubApi, HfApi())
    cat = catalog or load_sources(cfg, fetcher)
    auto_add = s.auto_add if add is None else add

    models = load_manifest(cfg.paths.manifest)
    archived = archive_points(cfg, models, cat)
    points = [p for _, p, _ in archived]
    # The frontier is three-dimensional: score, storage (the whole folder) and estimated VRAM.
    points3 = [
        Point3(m.id, m.name, p.score, m.total_bytes / 1e9, v)
        for m, p, _ in archived
        if (v := estimate_vram_gb(m)) is not None
    ]

    def blocker3(c: Point3) -> Point3 | None:
        """An archived model no worse than ``c`` on all three axes (so ``c`` adds nothing)."""
        found = [
            q
            for q in points3
            if q.storage_gb <= c.storage_gb and q.vram_gb <= c.vram_gb and q.score >= c.score
        ]
        return min(found, key=lambda q: q.storage_gb) if found else None

    storage = load_settings(cfg)
    reserved_gb = storage.min_free_gb + storage.swap_gb  # swap is for approved replacements only

    discovered = load_discovered(cfg)
    ignored = {str(x).lower() for x in discovered.get("ignored", [])}
    taken_ids = {m.id for m in models} | {d["id"] for d in discovered["models"]}

    planned_total = sum(m.total_bytes for m in models)
    remaining = sum(m.total_bytes for m in models)  # upper bound; refined below if state exists
    try:
        from offline_model_archive.events import read_json

        st = read_json(cfg.paths.state, {})
        if st.get("total_bytes"):
            remaining = int(st["total_bytes"]) - int(st.get("done_bytes", 0))
    except (TypeError, ValueError):
        pass
    if free_bytes is None:
        try:
            free_bytes = shutil.disk_usage(cfg.paths.root).free
        except OSError:
            free_bytes = 0

    candidates: list[dict[str, Any]] = []
    added: list[str] = []
    lookups = 0
    for e in candidate_entries(cfg, cat, models, ignored):
        best = e.best(s.metric)
        assert best is not None and e.hf_repo is not None
        row: dict[str, Any] = {
            "key": e.key, "name": _display(e.name), "upstream": e.hf_repo, "released": e.released,
            "score": best.value, "score_source": best.source, "score_url": best.url,
            "scores": [x.to_dict() for x in e.scores], "open_weights": e.open_weights, "seen_in": e.seen_in,
        }  # fmt: skip
        candidates.append(row)
        # Cheap pre-filters before any repo lookups.
        if e.params:
            est_gb = e.params * 0.6 / 1e9  # ~4-bit
            row["estimated_gb"] = round(est_gb, 1)
            if est_gb > s.max_model_gb * 1.5:
                row.update(
                    decision="skip",
                    reason=f"too large (≈{est_gb:.0f} GB at 4-bit > {s.max_model_gb:.0f} GB limit)",
                )
                continue
            est = est_gb * 0.7
            b3 = blocker3(Point3("c", e.name, best.value, est, estimate_from_bytes(int(est * 1e9))))
            if b3:
                row.update(
                    decision="skip",
                    reason=f"dominated by archived {b3.name} ({b3.score:g}, {b3.storage_gb:.0f} GB, ~{b3.vram_gb:.0f} GB VRAM)",
                )
                continue
        if lookups >= s.max_lookups:
            row.update(decision="deferred", reason="lookup limit reached for this scan")
            continue
        lookups += 1
        build, trail = find_build(
            hub, e.hf_repo, s.publishers, s.quant_preference, s.allow_original
        )
        row["lookup"] = trail
        if build is None:
            row.update(decision="skip", reason="no downloadable build in the preferred formats")
            continue
        build.checks.append(check_modelscope(fetcher, build))
        gb = build.gb
        row.update(repo=build.repo, revision=build.revision, quant=build.quant, gb=round(gb, 2),
                   pts_per_100gb=round(100 * best.value / gb, 2) if gb else None, checks=build.checks,
                   license=build.license)  # fmt: skip
        cand3 = Point3(
            "candidate:" + e.hf_repo,
            _display(e.name),
            best.value,
            gb,
            estimate_from_bytes(build.size_bytes),
        )
        row.update(vram_gb=cand3.vram_gb,
                   build={"revision": build.revision, "include": build.include, "exclude": build.exclude,
                          "extra": build.extra, "size_bytes": build.size_bytes},
                   pushes_inside=[q.id for q in points3 if dominates(cand3, q)])  # fmt: skip
        b3 = blocker3(cand3)
        if b3:
            row.update(
                decision="skip",
                reason=f"dominated by archived {b3.name} ({b3.score:g}, {b3.storage_gb:.1f} GB, ~{b3.vram_gb:.1f} GB VRAM)",
            )
            continue
        if gb > s.max_model_gb:
            row.update(
                decision="skip", reason=f"{gb:.0f} GB exceeds max_model_gb ({s.max_model_gb:.0f})"
            )
            continue
        runtime = next((m for m in models if m.kind == "runtime" and m.provides), None)
        if build.arch and runtime and build.arch not in runtime.provides:
            row.update(decision="suggest", arch=build.arch,
                       reason=f"architecture '{build.arch}' needs a newer llama.cpp than {runtime.revision}")  # fmt: skip
            continue
        if s.licenses and (build.license or "").lower() not in s.licenses:
            row.update(decision="suggest", reason=f"license {build.license!r} not in scan.licenses")
            continue
        if build.gated:
            row.update(
                decision="suggest", reason="gated repo: accept its license on Hugging Face first"
            )
            continue
        limits = [x for x in (s.budget_gb, storage.allocation_gb) if x is not None]
        if limits and (planned_total + build.size_bytes) / 1e9 > min(limits):
            row.update(
                decision="suggest",
                reason=f"over the storage limit ({min(limits):.0f} GB); approve replacements to make room",
            )
            continue
        if free_bytes - remaining - build.size_bytes < reserved_gb * 1e9:
            row.update(
                decision="suggest",
                reason="not enough free space on the drive after queued downloads",
            )
            continue
        if not auto_add:
            row.update(decision="suggest", reason="extends the frontier (auto_add is off)")
            continue
        mid = _slug(build.repo.split("/")[-1].removesuffix("-GGUF").removesuffix("-gguf"))
        while mid in taken_ids:
            mid += "-x"
        taken_ids.add(mid)
        discovered["models"].append({
            "id": mid, "name": f"{_display(e.name)} ({build.quant})", "tier": tier_for(cfg, gb),
            "repo": build.repo, "revision": build.revision, "include": build.include,
            "exclude": build.exclude, "extra": build.extra, "score": best.value, "upstream": e.hf_repo,
            "min_hw": f"≈{gb * 1.15:.0f} GB RAM/VRAM", "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "provenance": {
                "origin": "scan", "discovered": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "score": {**best.to_dict(), "metric_label": METRIC_LABELS.get(s.metric, s.metric)},
                "scores": [x.to_dict() for x in e.scores], "open_weights": e.open_weights,
                "catalog_sources": e.seen_in, "upstream": f"https://huggingface.co/{e.hf_repo}",
                "size": {"source": "Hugging Face API", "url": f"https://huggingface.co/{build.repo}/tree/{build.revision}",
                         "bytes": build.size_bytes, "quant": build.quant},
                "size_checks": build.checks, "weights": list(cfg.archive.mirrors),
            },
        })  # fmt: skip
        points.append(Point(_display(e.name), best.value, gb))
        points3.append(cand3)
        planned_total += build.size_bytes
        remaining += build.size_bytes
        added.append(mid)
        row.update(decision="added", reason="extends the score-per-GB frontier", id=mid)
        events.emit(
            "SCAN",
            mid,
            f"added {build.repo} {build.quant} ({gb:.1f} GB, {METRIC_LABELS.get(s.metric)} {best.value:g})",
        )

    if added:
        save_discovered(cfg, discovered)
        new_models = build_manifest(cfg, hub, only=set(added))  # type: ignore[arg-type]
        save_manifest(cfg.paths.manifest, new_models)

    # Independent size cross-check for configured models that name an Ollama tag.
    by_id = {m.id: m for m in models}
    ollama_checks = []
    for spec in cfg.models:
        if spec.ollama:
            check = check_ollama(fetcher, spec.ollama)
            m = by_id.get(spec.id)
            check.update(id=spec.id, tag=spec.ollama, archive_bytes=m.total_bytes if m else None)
            ollama_checks.append(check)

    decided = [c for c in candidates if c.get("decision")]
    report = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "epoch": started, "duration_s": round(time.time() - started, 1),
        "metric": s.metric, "metric_label": METRIC_LABELS.get(s.metric, s.metric), "index_version": cat.index_version,
        "auto_add": auto_add, "interval_hours": s.interval_hours,
        "sources": [vars(x) for x in cat.statuses],
        "archive": [{"id": m.id, "name": m.name, "score": p.score, "gb": round(p.gb, 2), "score_source": src}
                    for m, p, src in archived],
        "frontier": [{"name": p.name, "score": p.score, "gb": round(p.gb, 2)} for p in frontier(points)],
        "candidates": sorted(decided, key=lambda c: ({"added": 0, "suggest": 1, "deferred": 2}.get(c["decision"], 3), -c["score"])),
        "added": added,
        "ollama_checks": ollama_checks,
    }  # fmt: skip
    write_json_atomic(report_path(cfg), report)
    ok = sum(1 for x in cat.statuses if x.ok)
    events.emit("SCAN", None, f"scan done: {ok}/{len(cat.statuses)} sources, {len(decided)} candidates, "
                              f"{len(added)} added, {sum(c['decision'] == 'suggest' for c in decided)} suggested")  # fmt: skip
    from offline_model_archive.scan.hardware import run_hardware_scan
    from offline_model_archive.scan.store import write_scan_status

    write_scan_status(cfg, active=True, phase="hardware", source="starting", done=0, total=1)
    report["hardware_scan"] = run_hardware_scan(cfg, probe_urls=fetcher is None)
    write_scan_status(cfg, active=False, phase="idle", source="", done=0, total=0)
    return report
