"""The download scheduler: queue, workers, stall watchdog, guards, control file and state."""

from __future__ import annotations

import collections
import fcntl
import hashlib
import logging
import os
import shutil
import signal
import threading
import time
from collections.abc import Callable
from typing import Any

from offline_model_archive.config import Config
from offline_model_archive.downloader import CHUNK, Job, on_disk
from offline_model_archive.events import EventLog, human, read_json, write_json_atomic
from offline_model_archive.manifest import ManifestModel, load_manifest
from offline_model_archive.scan.replace import (
    apply_approved,
    clean_retired,
    removal_targets,
    replacement_targets,
    swap_targets,
)
from offline_model_archive.sources import DirectSource, Source, build_sources
from offline_model_archive.storage import load_settings

log = logging.getLogger(__name__)

DiskUsage = Callable[[str], Any]


def run_commands(m: ManifestModel) -> list[str]:
    """llama.cpp commands for the main GGUF file(s) of a model."""
    weights = [
        f.path
        for f in m.files
        if f.path.endswith(".gguf")
        and "mmproj" not in f.path
        and not f.path.startswith(("MTP/", "dspark/", "engram/"))
    ]
    mains = sorted({p for p in weights if "-of-" not in p or "-00001-of-" in p})
    mmproj = [f.path for f in m.files if "mmproj" in f.path]
    extra = f" --mmproj {mmproj[0]}" if mmproj else ""
    return [f"llama-server -m {p}{extra} -c 32768 -ngl 99 --jinja" for p in mains]


def provenance_markdown(m: ManifestModel) -> str:
    """Human-readable record of where this model's files, score and size information came from."""
    p = m.provenance or {}
    lines = [f"# Provenance: {m.name}", ""]
    lines.append(
        f"- Added by: {'automatic scan on ' + str(p.get('discovered')) if m.origin == 'scan' else 'configuration'}"
    )
    lines.append(
        f"- Files: https://huggingface.co/{m.repo} at revision `{m.revision}` ({len(m.files)} files, {m.total_bytes:,} bytes)"
    )
    if m.upstream:
        lines.append(f"- Original model: https://huggingface.co/{m.upstream}")
    if p.get("weights"):
        lines.append(
            f"- Download sources allowed: {', '.join(p['weights'])} (every file verified against the Hugging Face checksum)"
        )
    score = p.get("score")
    if score:
        lines.append(f"- Score used for selection: {score.get('value')} {score.get('metric_label') or score.get('metric', '')} "
                     f"from {score.get('source')} {score.get('url', '')}".rstrip())  # fmt: skip
    if p.get("scores"):
        lines += [
            "",
            "## All scores seen",
            "",
            "| Metric | Value | Source | Name at source |",
            "|---|---|---|---|",
        ]
        lines += [
            f"| {s['metric']} | {s['value']} | [{s['source']}]({s['url']}) | {s['name']} |"
            for s in p["scores"]
        ]
    if p.get("open_weights"):
        lines += ["", "## Open-weight status", ""]
        lines += [
            f"- {src}: {'open' if ok else 'not open'}" for src, ok in p["open_weights"].items()
        ]
    size = p.get("size")
    if size:
        lines += [
            "",
            "## Size",
            "",
            f"- {size.get('source')}: {size.get('bytes'):,} bytes ({size.get('url')})",
        ]
        for c in p.get("size_checks") or []:
            got = f"{c['size_bytes']:,} bytes" if c.get("size_bytes") else "not available"
            lines.append(
                f"- {c['source']}: {got}{' (matches)' if c.get('matches') else ''} ({c.get('url')})"
            )
    return "\n".join(lines) + "\n"


def finalize_model(cfg: Config, m: ManifestModel) -> None:
    """Write SHA256SUMS, RUN.md and manifest-entry.json into a completed model folder."""
    d = cfg.paths.model_dir(m.tier, m.id)
    lines = []
    for f in m.files:
        sha = f.sha256
        if not sha:
            h = hashlib.sha256()
            with cfg.paths.file_path(m.tier, m.id, f.path).open("rb") as fh:
                while block := fh.read(CHUNK):
                    h.update(block)
            sha = h.hexdigest()
        lines.append(f"{sha}  {f.path}")
    (d / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    if m.kind == "runtime":
        from offline_model_archive.runtimes import runtime_readme

        page = (m.provenance.get("size") or {}).get("url", "")
        reqs = list(m.provenance.get("requirements") or [])
        body = [f"# {m.name}", "", f"- Source: {page or m.source} ({m.revision})",
                f"- License: {m.license}", "", "Verify offline: `sha256sum -c SHA256SUMS`", "",
                *runtime_readme(m.name, m.source, [f.path for f in m.files], m.revision, reqs)]  # fmt: skip
        if reqs:
            (d / "requirements.txt").write_text("\n".join(reqs) + "\n")
        (d / "RUN.md").write_text("\n".join(body) + "\n")
        (d / "PROVENANCE.md").write_text(provenance_markdown(m))
        write_json_atomic(d / "manifest-entry.json", m.to_dict())
        return
    score = m.score if m.score is not None else "not scored"
    run = [
        f"# {m.name}",
        "",
        f"- Source: https://huggingface.co/{m.repo} @ `{m.revision}`",
        f"- License: {m.license} (see README.md / LICENSE in this folder)",
        f"- Minimum hardware: {m.min_hw or 'see model card'}",
        f"- {cfg.score_label}: {score}",
        "",
        "Verify offline: `sha256sum -c SHA256SUMS` (or `oma verify " + m.id + "`)",
        "",
        "## Run",
        "",
    ]
    cmds = run_commands(m)
    if cmds:
        run += [f"```\n{c}\n```" for c in cmds]
        if m.requires:
            run.append(
                f"\nRuntime: `../../../runtimes/{m.requires[0]}/` (see its RUN.md for the build per machine)."
            )
        if m.arch:
            run.append(f"GGUF architecture: `{m.arch}`.")
    else:
        run.append(
            "Safetensors checkpoint: serve with vLLM/SGLang (`vllm serve .`), or convert with "
            "llama.cpp's `convert_hf_to_gguf.py` and `llama-quantize`."
        )
    (d / "RUN.md").write_text("\n".join(run) + "\n")
    (d / "PROVENANCE.md").write_text(provenance_markdown(m))
    write_json_atomic(d / "manifest-entry.json", m.to_dict())


def _net_bytes(j: Job) -> int:
    """Bytes a job has fetched over the network so far.

    Counted in every phase (not just while downloading) so the session total cannot dip between
    a job finishing and being reaped into ``net_total``; a dip would look like a counter reset.
    """
    return max(0, j.done - j.mark0) if j.mark0 is not None else 0


def soft_guard(guard: str | None) -> bool:
    """Guards that hold back ordinary downloads but let approved replacements continue."""
    return bool(guard and guard.startswith(("storage limit", "swap space")))


class Manager:
    def __init__(
        self,
        cfg: Config,
        sources: dict[str, Source] | None = None,
        disk_usage: DiskUsage = shutil.disk_usage,
    ) -> None:
        self.cfg = cfg
        self.paths = cfg.paths
        self.a = cfg.archive
        self.sources = sources or build_sources(cfg.archive.mirrors)
        self.disk_usage = disk_usage
        self.events = EventLog(self.paths.events)
        self.models: list[ManifestModel] = self._load_models()
        self.jobs: dict[tuple[str, str], Job] = {}
        self.fails: collections.Counter[tuple[str, str]] = collections.Counter()
        self.next_try: dict[tuple[str, str], float] = {}
        self.no_mirror: set[tuple[str, str]] = set()  # (model id, source name)
        self.net_total: dict[str, int] = {}  # network bytes from finished jobs (for speed)
        self.status: dict[str, str] = {}  # sticky statuses: done | error | blocked
        self.errors: dict[str, str] = {}
        self.retry_seen: dict[str, float] = {}
        self.samples: collections.deque[tuple[float, int]] = collections.deque(maxlen=120)
        self.model_samples: dict[str, collections.deque[tuple[float, int]]] = (
            collections.defaultdict(lambda: collections.deque(maxlen=60))
        )
        self.guard: str | None = None
        self.archive_bytes = 0  # bytes on disk for all queued items (updated with the state)
        self.swap_bytes = 0  # bytes on disk of replacements whose old model is still there
        self.removing: dict[str, str] = {}  # approved for replacement: model id -> replacing id
        self.allowed: set[str] = (
            set()
        )  # replacement downloads (+ their runtimes) allowed at the limit
        self.stop = threading.Event()
        self.started = time.time()

    # ---------- helpers ----------
    def final(self, m: ManifestModel, path: str) -> Any:
        return self.paths.file_path(m.tier, m.id, path)

    def free_bytes(self) -> int:
        return int(self.disk_usage(str(self.paths.root)).free)

    def pick_source(self, m: ManifestModel, key: tuple[str, str]) -> Source:
        """Hugging Face first; after a failure alternate with mirrors that carry the model."""
        if m.source != "huggingface":
            return DirectSource(m.source)
        mirrors = [
            s
            for n, s in self.sources.items()
            if n != "huggingface" and (m.id, n) not in self.no_mirror
        ]
        n = self.fails[key]
        if n % 2 == 1 and mirrors:
            return mirrors[(n // 2) % len(mirrors)]
        return self.sources["huggingface"]

    # ---------- control ----------
    def control(self) -> dict[str, Any]:
        c: dict[str, Any] = read_json(self.paths.control, {})
        for mid, ts in (c.get("retry") or {}).items():
            if self.retry_seen.get(mid) != ts:
                self.retry_seen[mid] = ts
                if self.status.get(mid) in ("error", "blocked"):
                    self.status.pop(mid, None)
                    self.errors.pop(mid, None)
                    for k in [k for k in self.fails if k[0] == mid]:
                        del self.fails[k]
                    for k in [k for k in self.next_try if k[0] == mid]:
                        del self.next_try[k]
                    self.events.emit("INFO", mid, "retry requested")
        return c

    def ordered(self, c: dict[str, Any]) -> list[ManifestModel]:
        """Queue order: explicit priority, then config order, with each runtime placed just
        before the first model that needs it (so an all-GGUF queue starts with llama.cpp)."""
        pri: list[str] = c.get("priority") or []
        rank = {mid: i for i, mid in enumerate(pri)}
        index = {m.id: i for i, m in enumerate(self.models)}
        base = sorted(self.models, key=lambda m: (rank.get(m.id, len(pri)), index[m.id]))
        runtimes = {m.id: m for m in base if m.kind == "runtime" and m.id not in rank}
        floating = set(runtimes)  # placed by dependency rather than by position
        out: list[ManifestModel] = []
        for m in base:
            if m.id in floating:
                continue
            for rid in m.requires:
                if rid in runtimes:
                    out.append(runtimes.pop(rid))
            out.append(m)
        return out + list(runtimes.values())

    # ---------- main loop ----------
    def check_guard(self) -> str | None:
        if not self.paths.available():
            return "archive unavailable (drive unplugged?)"
        s = load_settings(self.cfg)  # re-read every tick: the dashboard can change it
        free = self.free_bytes()
        if free < s.min_free_gb * 1e9:
            return f"low disk: {human(free)} free"
        limit = s.allocation_gb
        if limit is not None and self.archive_bytes >= limit * 1e9:
            return (f"storage limit reached: {human(self.archive_bytes)} of {limit:g} GB; "
                    "approve replacements or raise the archive allocation")  # fmt: skip
        swap_left = max(0.0, s.swap_gb * 1e9 - self.swap_bytes)
        if swap_left and free < s.min_free_gb * 1e9 + swap_left:
            return "swap space reserved: the rest of the free space is kept for replacements"
        return None

    def reap(self) -> None:
        for key, j in list(self.jobs.items()):
            if j.alive():
                continue
            del self.jobs[key]
            mid = key[0]
            if j.mark0 is not None:
                self.net_total[mid] = self.net_total.get(mid, 0) + max(0, j.done - j.mark0)
            if j.phase == "done":
                self.fails.pop(key, None)
                if j.f.size > 1e9:
                    self.events.emit("INFO", mid, f"verified {j.f.path} ({human(j.f.size)})")
            elif j.phase == "nomirror":
                self.no_mirror.add((mid, j.source.name))
                self.next_try[key] = 0
                self.events.emit(
                    "INFO", mid, f"no {j.source.name} mirror ({j.error}); using Hugging Face"
                )
            elif j.phase == "gated":
                self.status[mid] = "blocked"
                self.errors[mid] = j.error or "gated"
                self.events.emit(
                    "BLOCKED",
                    mid,
                    f"{j.error} (run `hf auth login`, accept the license, then `oma retry {mid}`)",
                )
            elif j.phase == "failed":
                self.fails[key] += 1
                n = self.fails[key]
                wait = self.a.backoff_seconds[min(n - 1, len(self.a.backoff_seconds) - 1)]
                self.next_try[key] = time.time() + wait
                self.errors[mid] = j.error or "failed"
                if n >= self.a.max_failures:
                    self.status[mid] = "error"
                    self.events.emit(
                        "ERROR",
                        mid,
                        f"{j.f.path}: {j.error}; giving up after {n} tries (oma retry {mid})",
                    )
                else:
                    self.events.emit(
                        "RETRY",
                        mid,
                        f"{j.f.path}: {j.error}; retry {n}/{self.a.max_failures - 1} in {wait}s",
                    )

    def watchdog(
        self, c: dict[str, Any], paused_all: bool, paused: set[str], skipped: set[str]
    ) -> None:
        now = time.time()
        for key, j in self.jobs.items():
            mid = key[0]
            at_limit_ok = soft_guard(self.guard) and mid in self.allowed
            if (
                paused_all
                or (self.guard and not at_limit_ok)
                or mid in paused
                or mid in skipped
                or mid in self.removing  # approved for replacement: stop spending bandwidth on it
                or self.status.get(mid) in ("blocked", "error")
            ):
                j.cancel.set()
                continue
            if j.phase == "downloading" and not j.cancel.is_set():
                if j.done - j.mark_b > self.a.slow_bytes_per_second * self.a.stall_seconds:
                    j.mark_t, j.mark_b = now, j.done
                elif now - j.mark_t > self.a.stall_seconds:
                    j.error = f"stalled: {human(j.done - j.mark_b)} in {self.a.stall_seconds}s"
                    self.events.emit("STALL", mid, f"{j.f.path}: {j.error}; restarting connection")
                    j.cancel.set()
                    self.fails[key] += 1
                    self.next_try[key] = now + self.a.backoff_seconds[0]

    def _load_models(self) -> list[ManifestModel]:
        """The manifest minus retired (replaced) models, whose leftovers are cleaned up."""
        models = load_manifest(self.paths.manifest)
        if (self.paths.state_dir / "discovered.json").exists():
            models = clean_retired(self.cfg, models)
        return models

    def _has_replacements(self) -> bool:
        return (self.paths.state_dir / "replacements.json").exists()

    def apply_replacements(self) -> None:
        if not self._has_replacements():
            return
        removed = apply_approved(self.cfg, self.models)
        if removed:
            self.models = [m for m in self.models if m.id not in removed]
            for key in [k for k in self.jobs if k[0] in removed]:
                self.jobs[key].cancel.set()

    def schedule(
        self, c: dict[str, Any], paused: set[str], skipped: set[str], only: set[str] | None = None
    ) -> None:
        now = time.time()
        slots = self.a.file_workers - len(self.jobs)
        order = self.ordered(c)
        rank = {m.id: i for i, m in enumerate(order)}
        for m in order:
            mid = m.id
            if (
                (
                    only is not None
                    and mid not in only
                    and not any(mid in x.requires for x in self.models if x.id in only)
                )
                or mid in paused
                or mid in skipped
                or mid in self.removing
                or m.status in ("needs-review", "needs-runtime")
                or self.status.get(mid) in ("blocked", "error", "done")
            ):
                continue
            pending = []
            all_done = True
            for f in m.files:
                _, ok = on_disk(self.final(m, f.path), f.size)
                if not ok:
                    all_done = False
                    key = (mid, f.path)
                    if key not in self.jobs and self.next_try.get(key, 0) <= now:
                        pending.append(f)
            busy = any(k[0] == mid for k in self.jobs)
            if all_done:
                d = self.paths.model_dir(m.tier, m.id)
                if (d / "SHA256SUMS").exists() and (d / "RUN.md").exists():
                    self.status[mid] = "done"  # finalized in an earlier run
                elif not busy:
                    try:
                        finalize_model(self.cfg, m)
                        self.status[mid] = "done"
                        self.events.emit(
                            "DONE", mid, f"complete and verified ({human(m.total_bytes)})"
                        )
                    except OSError as e:
                        self.events.emit("ERROR", mid, f"finalize failed: {e}")
                continue
            if pending and slots <= 0 and self.preempt_for(mid, rank):
                break  # a slot frees once the paused job stops; schedule again next tick
            if not busy and pending and slots > 0:
                done_b = sum(on_disk(self.final(m, f.path), f.size)[0] for f in m.files)
                what = f"resuming at {human(done_b)}" if done_b else "starting"
                self.events.emit("START", mid, f"{what} of {human(m.total_bytes)}")
            for f in sorted(pending, key=lambda f: -f.size):
                if slots <= 0:
                    break
                key = (mid, f.path)
                src = self.pick_source(m, key)
                if src.name != "huggingface":
                    self.events.emit(
                        "INFO", mid, f"{f.path}: trying {src.name} mirror after failure"
                    )
                j = Job(mid, m.repo, m.revision or "main", f, self.final(m, f.path), src)
                self.jobs[key] = j
                j.start()
                slots -= 1
            if slots <= 0:
                break

    def _friendly_error(self, m: ManifestModel, status: str, now: float) -> str | None:
        if status == "replacing":
            by = self.removing.get(m.id, "")
            name = next((x.name for x in self.models if x.id == by), by)
            return f"approved for replacement by {name}; deleted after it is verified"
        err = self.errors.get(m.id) or m.error
        if status != "retrying" or not err:
            return err
        wait = min(
            (t for (mid, _), t in self.next_try.items() if mid == m.id and t > now), default=now
        )
        cause = (
            "the server closed the connection"
            if "peer closed" in err or "RemoteProtocol" in err
            else err
        )
        return f"{cause}; partial data kept, resuming in {max(0, int(wait - now))}s"

    def preempt_for(self, mid: str, rank: dict[str, int]) -> bool:
        """Pause the latest-queued running job so an earlier model can resume.

        Without this, files waiting out a retry backoff lose their slots to later models and
        nearly finished downloads can wait behind a day-long one. The paused job keeps its
        ``.part`` file and is not counted as a failure.
        """
        victims = [
            (rank.get(k[0], 10**9), k, j)
            for k, j in self.jobs.items()
            if rank.get(k[0], 10**9) > rank[mid] and not j.cancel.is_set()
        ]
        if not victims:
            return False
        _, (vid, vpath), job = max(victims, key=lambda v: v[0])
        job.preempted = True
        job.cancel.set()
        self.events.emit("INFO", vid, f"{vpath}: paused so {mid} (earlier in the queue) can resume")
        return True

    def tick(self) -> None:
        c = self.control()
        paused_all = bool(c.get("paused_all"))
        paused, skipped = set(c.get("paused") or []), set(c.get("skipped") or [])
        guard = self.check_guard()
        # Compare the kind only: the numbers in the text change while a replacement downloads.
        if (guard or "").split(":")[0] != (self.guard or "").split(":")[0]:
            self.events.emit(
                "WARN" if guard else "INFO",
                None,
                f"guard: {guard}" if guard else "guard cleared, resuming",
            )
        self.guard = guard
        self.reap()
        self.apply_replacements()
        self.removing = removal_targets(self.cfg) if self._has_replacements() else {}
        targets = replacement_targets(self.cfg) if self.removing else set()
        self.allowed = targets | {r for m in self.models if m.id in targets for r in m.requires}
        self.watchdog(c, paused_all, paused, skipped)
        if not paused_all and (not guard or soft_guard(guard)):
            # At the allocation, or with only swap space left, only approved replacement downloads may proceed.
            only = self.allowed if guard else None
            self.schedule(c, paused, skipped, only=only)
        self.write_state(paused_all, paused, skipped)

    # ---------- state ----------
    def model_state(
        self,
        m: ManifestModel,
        active: list[Job],
        now: float,
        paused_all: bool,
        paused: set[str],
        skipped: set[str],
    ) -> dict[str, Any]:
        live = {j.f.path: j for j in active}
        done_b = nfiles = 0
        for f in m.files:
            if f.path in live:
                b, ok = live[f.path].done, False
            else:
                b, ok = on_disk(self.final(m, f.path), f.size)
            done_b += b
            nfiles += ok
        net = sum(_net_bytes(j) for j in active)
        s = self.model_samples[m.id]
        s.append((now, self.net_total.get(m.id, 0) + net))
        speed = 0.0
        if len(s) > 1 and s[-1][0] > s[0][0]:
            speed = max(0.0, (s[-1][1] - s[0][1]) / (s[-1][0] - s[0][0]))
        if self.status.get(m.id) == "done" or (m.files and nfiles == len(m.files)):
            st = "done"
        elif m.id in self.removing:
            st = "replacing"
        elif m.id in skipped:
            st = "skipped"
        elif self.status.get(m.id) in ("blocked", "error"):
            st = self.status[m.id]
        elif m.status in ("needs-review", "needs-runtime"):
            st = m.status
        elif m.id in paused or (paused_all and done_b):
            st = "paused"
        elif active:
            st = (
                "verifying"
                if {j.phase for j in active} <= {"verifying", "rehashing"}
                else "downloading"
            )
        elif any(self.next_try.get((m.id, f.path), 0) > now for f in m.files):
            st = "retrying"
        elif done_b:
            st = "queued"
        else:
            st = "planned"
        held = self.guard and not (soft_guard(self.guard) and m.id in self.allowed)
        if held and st in ("downloading", "queued"):
            st = "paused"
        left = m.total_bytes - done_b
        show_error = st in (
            "error",
            "blocked",
            "retrying",
            "needs-review",
            "needs-runtime",
            "replacing",
        )
        return {
            "id": m.id, "name": m.name, "tier": m.tier, "tier_label": m.tier_label,
            "min_hw": m.min_hw, "score": m.score, "repo": m.repo, "license": m.license,
            "status": st, "done_bytes": done_b, "total_bytes": m.total_bytes,
            "files_done": nfiles, "files_total": len(m.files), "speed_bps": speed,
            "eta_s": (left / speed) if speed > 1 else None,
            "active_files": [
                {"path": j.f.path, "phase": j.phase, "done": j.done, "size": j.f.size, "source": j.source.name}
                for j in active
            ],
            "error": self._friendly_error(m, st, now) if show_error else None,
            "origin": m.origin,
            "upstream": m.upstream,
            "kind": m.kind,
            "arch": m.arch,
            "requires": m.requires,
            "needed_by": [x.id for x in self.models if m.id in x.requires],
            "provenance": {
                "score": (m.provenance or {}).get("score"),
                "size": (m.provenance or {}).get("size"),
                "weights": (m.provenance or {}).get("weights"),
            },
        }  # fmt: skip

    def write_state(self, paused_all: bool, paused: set[str], skipped: set[str]) -> dict[str, Any]:
        now = time.time()
        active: dict[str, list[Job]] = collections.defaultdict(list)
        for (mid, _), j in self.jobs.items():
            active[mid].append(j)
        models = [
            self.model_state(m, active.get(m.id, []), now, paused_all, paused, skipped)
            for m in self.models
        ]
        net = sum(self.net_total.values()) + sum(_net_bytes(j) for j in self.jobs.values())
        self.samples.append((now, net))
        speed = 0.0
        if len(self.samples) > 1 and self.samples[-1][0] > self.samples[0][0]:
            speed = max(
                0.0,
                (self.samples[-1][1] - self.samples[0][1])
                / (self.samples[-1][0] - self.samples[0][0]),
            )
        done = sum(m["done_bytes"] for m in models)
        # A model being replaced won't download any further, so its missing bytes aren't work left.
        total = sum(
            m["done_bytes"] if m["id"] in self.removing else m["total_bytes"] for m in models
        )
        swapping = swap_targets(self.cfg) if self._has_replacements() else set()
        self.swap_bytes = sum(m["done_bytes"] for m in models if m["id"] in swapping)
        self.archive_bytes = done - self.swap_bytes  # kept models; swap has its own allowance
        state = {
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "updated_epoch": now,
            "pid": os.getpid(),
            "started": self.started,
            "paused_all": paused_all,
            "guard": self.guard,
            "free_bytes": self.free_bytes() if self.paths.available() else None,
            "score_label": self.cfg.score_label,
            "done_bytes": done,
            "total_bytes": total,
            "speed_bps": speed,
            "net_bytes": net,  # cumulative network bytes this session (for speed history)
            "eta_s": ((total - done) / speed) if speed > 1 else None,
            "models": models,
        }
        if self.paths.available():
            write_json_atomic(self.paths.state, state)
        return state

    # ---------- lifecycle ----------
    def shutdown(self, *_: object) -> None:
        self.events.emit("INFO", None, "manager stopping; partial files are kept for resume")
        for j in self.jobs.values():
            j.cancel.set()
        self.stop.set()

    def run(self, tick_seconds: float = 2.0) -> None:
        signal.signal(signal.SIGTERM, self.shutdown)
        signal.signal(signal.SIGINT, self.shutdown)
        total = sum(m.total_bytes for m in self.models)
        self.events.emit(
            "INFO",
            None,
            f"manager started (pid {os.getpid()}), {len(self.models)} models, {human(total)}",
        )
        last_reload = time.time()
        while not self.stop.is_set():
            if time.time() - last_reload > 60 and self.paths.available():  # pick up manifest edits
                self.models = self._load_models() or self.models
                last_reload = time.time()
            try:
                self.tick()
            except Exception:  # keep the service alive; the traceback goes to the journal
                log.exception("tick failed")
                self.events.emit("ERROR", None, "tick failed (see `journalctl --user -u oma`)")
            self.stop.wait(tick_seconds)
        for j in list(self.jobs.values()):
            if j.thread:
                j.thread.join(timeout=20)
        if self.paths.available():
            self.write_state(True, set(), set())


def run_manager(cfg: Config, wait_seconds: float = 30.0) -> int:
    """Entry point for `oma run`: single-instance lock, wait for the drive, then run."""
    lock_path = cfg.paths.lock_file()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.error("another `oma run` is already managing %s", cfg.paths.root)
            return 0
        warned = False
        while not cfg.paths.available():
            if not warned:
                log.warning(
                    "waiting for %s (drive unplugged, or run `oma build-manifest` first)",
                    cfg.paths.manifest,
                )
                warned = True
            time.sleep(wait_seconds)
        Manager(cfg).run()
    return 0
