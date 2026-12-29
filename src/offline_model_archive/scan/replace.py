"""Storage-driven replacements: models *inside* the frontier surface, and what replaces them.

An archived model A is inside the surface when another model B (archived, or a downloadable
candidate from the latest scan) is at least as good on every axis — score, storage and VRAM — and
strictly better on one. Keeping A then costs storage for nothing, so a replacement is proposed.

Nothing happens without approval. Approved proposals run in this order:

1. if B is not archived yet, it is added to the queue (ahead of everything else);
2. once B is complete *and verified*, A's folder is moved to ``_manager/trash`` and deleted;
3. A is retired (``discovered.json``; the user's config file is never edited) and the removal,
   with its explanation, is logged in ``events.log`` and ``_manager/removed.json``.

If B never verifies, A is kept.
"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Any

from offline_model_archive.config import Config
from offline_model_archive.events import EventLog, read_json, write_json_atomic
from offline_model_archive.manifest import ManifestModel, load_manifest
from offline_model_archive.scan.frontier import Point3, dominates, envelope, pareto
from offline_model_archive.scan.store import load_discovered, report_path, save_discovered
from offline_model_archive.storage import replacement_fit, usage
from offline_model_archive.vram import LABEL as VRAM_LABEL
from offline_model_archive.vram import estimate_from_bytes, estimate_vram_gb

ACTIVE = ("approved", "downloading-replacement")
_approve_lock = threading.Lock()  # the dashboard serves requests on several threads


def state_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "replacements.json"


def removed_path(cfg: Config) -> Path:
    return cfg.paths.state_dir / "removed.json"


def load_state(cfg: Config) -> dict[str, Any]:
    data: dict[str, Any] = read_json(state_path(cfg), {})
    data.setdefault("proposals", {})
    return data


def _gb(x: float) -> str:
    return f"{x:,.1f} GB" if x < 1000 else f"{x / 1000:,.2f} TB"


def archived_points(
    cfg: Config, models: list[ManifestModel], report: dict[str, Any]
) -> list[Point3]:
    observed = {a["id"]: a["score"] for a in report.get("archive", [])}
    out = []
    for m in models:
        if m.kind != "model" or not m.files:
            continue
        score = observed.get(m.id, m.score)
        vram = estimate_vram_gb(m)
        if score is None or vram is None:
            continue
        out.append(
            Point3(m.id, m.name, float(score), m.total_bytes / 1e9, vram)
        )  # round only for display
    return out


def candidate_points(
    report: dict[str, Any], archived_ids: set[str], archived_repos: set[str]
) -> list[tuple[Point3, dict[str, Any]]]:
    """Downloadable candidates from the latest scan, minus anything already in the queue.

    The report is up to a day old, so a candidate queued since then (by an approval) is matched by
    repository. Otherwise it would be offered as a replacement for itself.
    """
    out = []
    for c in report.get("candidates", []):
        if (
            not c.get("gb")
            or not c.get("build")
            or c.get("id") in archived_ids
            or c.get("decision") == "added"
            or {str(c.get(k) or "").lower() for k in ("repo", "upstream")} & archived_repos
        ):
            continue
        vram = c.get("vram_gb") or estimate_from_bytes(int(c["gb"] * 1e9))
        pid = "candidate:" + (c.get("upstream") or c["name"])
        out.append(
            (
                Point3(
                    pid,
                    c["name"],
                    float(c["score"]),
                    float(c["gb"]),
                    float(vram),
                    False,
                    "candidate",
                ),
                c,
            )
        )
    return out


def explanation(a: Point3, b: Point3, b_archived: bool, b_gb_to_download: float) -> str:
    parts = []
    if b_archived:
        parts.append(f"frees {_gb(a.storage_gb)} of storage")
    elif b.storage_gb < a.storage_gb:
        parts.append(f"frees {_gb(a.storage_gb - b.storage_gb)} of storage (net of the download)")
    if b.vram_gb < a.vram_gb:
        parts.append(f"needs {a.vram_gb - b.vram_gb:.1f} GB less VRAM")
    if b.score > a.score:
        parts.append(f"scores {b.score - a.score:+g}")
    have = "already in the archive" if b_archived else f"a {_gb(b_gb_to_download)} download"
    return (
        f"{a.name} (score {a.score:g}, {_gb(a.storage_gb)} storage, ~{a.vram_gb:g} GB VRAM) sits inside the "
        f"frontier: {b.name} ({have}) scores {b.score:g} with {_gb(b.storage_gb)} storage and ~{b.vram_gb:g} GB VRAM. "
        f"Replacing it {', '.join(parts) or 'loses nothing'}. "
        f"{a.name} is deleted only after {b.name} is downloaded and verified."
    )


def compute(
    cfg: Config,
    models: list[ManifestModel] | None = None,
    *,
    context_k: int = 8,
    kwh_rate: float = 0.40,
    weight_mode: str = "anderson",
) -> dict[str, Any]:
    """The 3D picture (points, surface, frontier) and replacement proposals with their status."""
    models = models if models is not None else load_manifest(cfg.paths.manifest)
    report: dict[str, Any] = read_json(report_path(cfg), {})
    state = load_state(cfg)
    archived = archived_points(cfg, models, report)
    ids = {p.id for p in archived}
    repos = {str(r).lower() for m in models for r in (m.repo, m.upstream) if r}
    cands = candidate_points(report, ids, repos)
    removing = removal_targets(cfg)
    space = usage(cfg, models)
    shell = {p.id for p in pareto(archived)}
    options: list[tuple[Point3, dict[str, Any] | None]] = [
        (p, None) for p in archived if p.id not in removing
    ] + [(p, r) for p, r in cands]

    proposals = []
    for a in archived:
        if a.id in removing:
            continue  # already decided; its record is added below
        doms = [(b, row) for b, row in options if b.id != a.id and dominates(b, a)]
        if not doms:
            continue
        b, row = max(
            doms, key=lambda d: (d[0].score, -d[0].storage_gb, -d[0].vram_gb, d[0].archived)
        )
        pid = f"{a.id}->{b.id}"
        saved = state["proposals"].get(pid, {})
        proposals.append({
            "id": pid, "status": saved.get("status", "proposed"),
            "remove": {"id": a.id, "name": a.name, "score": a.score, "storage_gb": a.storage_gb, "vram_gb": a.vram_gb},
            "keep": {"id": b.id, "name": b.name, "score": b.score, "storage_gb": b.storage_gb, "vram_gb": b.vram_gb,
                     "archived": b.archived, "repo": (row or {}).get("repo"), "upstream": (row or {}).get("upstream")},
            "frees_gb": round(a.storage_gb - (0 if b.archived else b.storage_gb), 2),  # net of the download
            "download_gb": 0 if b.archived else b.storage_gb,
            "explanation": explanation(a, b, b.archived, b.storage_gb),
            "fit": replacement_fit(space, a.storage_gb, 0 if b.archived else b.storage_gb),
            "score_source": (row or {}).get("score_source"),
            "updated": saved.get("updated"),
        })  # fmt: skip
    # Keep the record of proposals that were acted on even if the picture has changed since.
    current = {p["id"] for p in proposals}
    for pid, saved in state["proposals"].items():
        if (
            pid not in current
            and saved.get("status") in (*ACTIVE, "done", "rejected")
            and saved.get("proposal")
        ):
            proposals.append(
                {**saved["proposal"], "status": saved["status"], "updated": saved.get("updated")}
            )

    refs = [Point3("ref:" + r.name, r.name, r.score, r.size_gb, estimate_from_bytes(int(r.size_gb * 1e9)), False, "reference")
            for r in cfg.reference]  # fmt: skip
    repo_by_id = {m.id: m.repo for m in models if m.repo}
    cand_repo_by_id = {c.id: (row.get("repo") or row.get("upstream") or "") for c, row in cands}

    def _llm_url(p: Point3) -> str:
        repo = repo_by_id.get(p.id) or cand_repo_by_id.get(p.id) or ""
        if repo and "/" in repo:
            return f"https://huggingface.co/{repo}"
        return f"https://huggingface.co/models?search={p.name.replace(' ', '+')}"

    llm_urls = {p.id: _llm_url(p) for p in [*archived, *(c for c, _ in cands), *refs]}
    points = [
        {
            **p.__dict__,
            "source_url": llm_urls[p.id],
            "on_shell": p.id in shell,
            "inside_shell": p.archived and p.id not in shell,
        }
        for p in [*archived, *(c for c, _ in cands), *refs]
    ]
    from offline_model_archive.scan.hardware import compute_dual_shell, load_hardware_systems

    hw_systems, hw_scanned_at = load_hardware_systems(cfg)
    hw_payload = compute_dual_shell(
        archived,
        hw_systems,
        llm_urls=llm_urls,
        context_k=context_k,
        kwh_rate=kwh_rate,
        weight_mode=weight_mode,
    )
    hw_payload["scanned_at"] = hw_scanned_at
    return {
        "metric_label": report.get("metric_label") or cfg.score_label,
        "vram_label": VRAM_LABEL,
        "points": points,
        "surface": envelope(archived),
        "hardware": hw_payload,
        "proposals": proposals,
        "storage_limit_gb": space["settings"]["allocation_gb"],
        "archive_gb": round(space["kept_gb"], 1),
        "unscored": [m.name for m in models if m.kind == "model" and m.id not in ids],
    }


def _save_status(cfg: Config, proposal: dict[str, Any], status: str, **extra: Any) -> None:
    state = load_state(cfg)
    state["proposals"][proposal["id"]] = {
        "status": status, "updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "proposal": proposal, **extra,
    }  # fmt: skip
    write_json_atomic(state_path(cfg), state)


def find(cfg: Config, pid: str) -> dict[str, Any]:
    for p in compute(cfg)["proposals"]:
        if p["id"] == pid:
            return p
    raise KeyError(pid)


def approve(cfg: Config, pid: str, hub: Any = None) -> dict[str, Any]:
    """Approve a proposal: queue the replacement if needed; deletion waits for its verification."""
    with _approve_lock:
        return _approve(cfg, pid, hub)


def _approve(cfg: Config, pid: str, hub: Any) -> dict[str, Any]:
    from offline_model_archive.control import apply as control_apply

    p = find(cfg, pid)
    if p["status"] not in ("proposed",):
        raise ValueError(f"proposal is already {p['status']}")
    if not p["fit"]["ok"]:
        raise ValueError(f"not enough space: {p['fit']['reason']}")
    events = EventLog(cfg.paths.events)
    keep = p["keep"]
    if keep["archived"]:
        _save_status(cfg, p, "approved")
        control_apply(cfg.paths, "prioritize", [keep["id"]])
    else:
        new_id = _queue_candidate(cfg, p, hub)
        p["keep"]["queued_id"] = new_id
        _save_status(cfg, p, "downloading-replacement", queued_id=new_id)
        control_apply(cfg.paths, "prioritize", [new_id])
    events.emit("APPROVED", p["remove"]["id"], f"replacement approved: {p['explanation']}")
    return find(cfg, pid)


def reject(cfg: Config, pid: str) -> dict[str, Any]:
    p = find(cfg, pid)
    _save_status(cfg, p, "rejected")
    EventLog(cfg.paths.events).emit(
        "INFO", p["remove"]["id"], f"replacement by {p['keep']['name']} rejected; keeping it"
    )
    return find(cfg, pid)


def _queue_candidate(cfg: Config, p: dict[str, Any], hub: Any) -> str:
    from offline_model_archive.manifest import build_manifest, save_manifest
    from offline_model_archive.scan.scanner import _display, _slug, tier_for

    report: dict[str, Any] = read_json(report_path(cfg), {})
    row = next(
        c
        for c in report.get("candidates", [])
        if "candidate:" + (c.get("upstream") or c["name"]) == p["keep"]["id"]
    )
    build = row["build"]
    disc = load_discovered(cfg)
    taken = {d["id"] for d in disc["models"]} | {m.id for m in cfg.models}
    mid = _slug(row["repo"].split("/")[-1].removesuffix("-GGUF").removesuffix("-gguf"))
    while mid in taken:
        mid += "-x"
    disc["models"].append({
        "id": mid, "name": f"{_display(row['name'])} ({row.get('quant', '')})".replace(" ()", ""),
        "tier": tier_for(cfg, row["gb"]), "repo": row["repo"], "revision": build["revision"],
        "include": build["include"], "exclude": build["exclude"], "extra": build["extra"], "score": row["score"],
        "upstream": row.get("upstream"), "min_hw": f"≈{p['keep']['vram_gb']:.0f} GB RAM/VRAM",
        "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "provenance": {"origin": "replacement", "replaces": p["remove"]["id"], "explanation": p["explanation"],
                       "score": {"value": row["score"], "source": row.get("score_source"), "url": row.get("score_url")},
                       "size": {"source": "Hugging Face API", "bytes": build.get("size_bytes")}},
    })  # fmt: skip
    save_discovered(cfg, disc)
    save_manifest(cfg.paths.manifest, build_manifest(cfg, hub, only={mid}))
    return mid


def replacement_targets(cfg: Config) -> set[str]:
    """Model ids being downloaded to replace something (allowed past the storage limit)."""
    out = set()
    for saved in load_state(cfg)["proposals"].values():
        if saved.get("status") in ACTIVE:
            out.add(saved.get("queued_id") or saved["proposal"]["keep"]["id"])
    return out


def swap_targets(cfg: Config) -> set[str]:
    """Replacements downloaded into swap space: new models whose old one is still on the drive."""
    return {
        saved["queued_id"]
        for saved in load_state(cfg)["proposals"].values()
        if saved.get("status") in ACTIVE and saved.get("queued_id")
    }


def removal_targets(cfg: Config) -> dict[str, str]:
    """Models approved for removal -> the model replacing them. These stop downloading."""
    out = {}
    for saved in load_state(cfg)["proposals"].values():
        if saved.get("status") in ACTIVE:
            prop = saved["proposal"]
            out[prop["remove"]["id"]] = saved.get("queued_id") or prop["keep"]["id"]
    return out


def _complete(cfg: Config, m: ManifestModel) -> bool:
    from offline_model_archive.downloader import on_disk

    d = cfg.paths.model_dir(m.tier, m.id)
    return (d / "SHA256SUMS").exists() and all(
        on_disk(cfg.paths.file_path(m.tier, m.id, f.path), f.size)[1] for f in m.files
    )


def apply_approved(cfg: Config, models: list[ManifestModel]) -> list[str]:
    """Delete approved replacements whose replacement is now complete and verified."""
    state = load_state(cfg)
    by_id = {m.id: m for m in models}
    removed: list[str] = []
    events = EventLog(cfg.paths.events)
    for pid, saved in state["proposals"].items():
        if saved.get("status") not in ACTIVE:
            continue
        prop = saved["proposal"]
        keep_id = saved.get("queued_id") or prop["keep"]["id"]
        old = by_id.get(prop["remove"]["id"])
        new = by_id.get(keep_id)
        if new is None or not _complete(cfg, new):
            continue
        if old is not None:
            folder = cfg.paths.model_dir(old.tier, old.id)
            if folder.exists():
                trash = cfg.paths.state_dir / "trash" / f"{old.id}-{int(time.time())}"
                trash.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(
                    str(folder), str(trash)
                )  # same drive: a rename, so nothing is half-deleted
                shutil.rmtree(trash)
        disc = load_discovered(cfg)
        disc.setdefault("retired", [])
        if prop["remove"]["id"] not in disc["retired"]:
            disc["retired"].append(prop["remove"]["id"])
        disc["models"] = [d for d in disc["models"] if d["id"] != prop["remove"]["id"]]
        save_discovered(cfg, disc)
        log = read_json(removed_path(cfg), [])
        log.append({"id": prop["remove"]["id"], "replaced_by": keep_id, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "freed_gb": prop["remove"]["storage_gb"], "explanation": prop["explanation"]})  # fmt: skip
        write_json_atomic(removed_path(cfg), log)
        state["proposals"][pid] = {
            **saved,
            "status": "done",
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        events.emit(
            "REMOVED",
            prop["remove"]["id"],
            f"deleted after {keep_id} verified; {prop['explanation']}",
        )
        removed.append(prop["remove"]["id"])
    if removed:
        write_json_atomic(state_path(cfg), state)
        # Drop retired models from the manifest too, so nothing re-reads them back into the queue.
        from offline_model_archive.manifest import save_manifest

        kept = [m for m in load_manifest(cfg.paths.manifest) if m.id not in removed]
        save_manifest(cfg.paths.manifest, kept)
    return removed


def retired_ids(cfg: Config) -> set[str]:
    return set(load_discovered(cfg).get("retired", []))


def clean_retired(cfg: Config, models: list[ManifestModel]) -> list[ManifestModel]:
    """Filter retired models out of a loaded manifest and delete any leftover folders of theirs.

    Retired models were approved for deletion; a folder can reappear if an older manifest copy
    brought one back into the queue before this check existed.
    """
    retired = retired_ids(cfg)
    if not retired:
        return models
    for m in models:
        if m.id in retired:
            folder = cfg.paths.model_dir(m.tier, m.id)
            if folder.exists():
                shutil.rmtree(folder)
                EventLog(cfg.paths.events).emit(
                    "REMOVED", m.id, "deleted leftover files of a retired model"
                )
    return [m for m in models if m.id not in retired]
