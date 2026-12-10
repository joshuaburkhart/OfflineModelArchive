"""Inspect and steer a running manager through control.json (read every tick)."""

from __future__ import annotations

import time
from typing import Any

from offline_model_archive.events import EventLog, human, read_json, write_json_atomic
from offline_model_archive.paths import ArchivePaths

COMMANDS = ("pause", "resume", "skip", "unskip", "prioritize", "retry")


def fmt_eta(seconds: float | None) -> str:
    if not seconds:
        return "-"
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, _ = divmod(s, 60)
    return f"{d}d{h:02d}h" if d else (f"{h}h{m:02d}m" if h else f"{m}m")


def apply(paths: ArchivePaths, command: str, ids: list[str]) -> dict[str, Any]:
    """Update control.json for one command and return the new control document."""
    c: dict[str, Any] = read_json(paths.control, {})
    if command == "pause":
        if ids:
            c["paused"] = sorted(set(c.get("paused", [])) | set(ids))
        else:
            c["paused_all"] = True
    elif command == "resume":
        if ids:
            c["paused"] = sorted(set(c.get("paused", [])) - set(ids))
        else:
            c["paused_all"] = False
            c["paused"] = []
    elif command == "skip":
        c["skipped"] = sorted(set(c.get("skipped", [])) | set(ids))
    elif command == "unskip":
        c["skipped"] = sorted(set(c.get("skipped", [])) - set(ids))
    elif command == "prioritize":
        c["priority"] = ids + [i for i in c.get("priority", []) if i not in ids]
    elif command == "retry":
        retry = c.get("retry", {})
        for i in ids:
            retry[i] = time.time()
        c["retry"] = retry
    else:
        raise ValueError(f"unknown command {command!r}; expected one of {COMMANDS}")
    write_json_atomic(paths.control, c)
    return c


def status_text(paths: ArchivePaths) -> str:
    st = read_json(paths.state, None)
    if not st:
        return "no state yet: is `oma run` (or the service) running?"
    age = time.time() - st.get("updated_epoch", time.time())
    pct = 100 * st["done_bytes"] / max(st["total_bytes"], 1)
    head = (
        f"updated {st['updated']} ({age:.0f}s ago)  overall {human(st['done_bytes'])} / "
        f"{human(st['total_bytes'])} ({pct:.1f}%)  {human(st['speed_bps'])}/s  "
        f"ETA {fmt_eta(st['eta_s'])}  free {human(st.get('free_bytes'))}"
    )
    if st.get("guard"):
        head += f"  GUARD: {st['guard']}"
    if st.get("paused_all"):
        head += "  PAUSED"
    lines = [head]
    for m in st["models"]:
        p = 100 * m["done_bytes"] / max(m["total_bytes"], 1)
        speed = f"{human(m['speed_bps'])}/s" if m["speed_bps"] > 1 else ""
        line = (
            f"  {m['status']:<12} {m['id']:<26} {p:5.1f}%  {human(m['done_bytes']):>9} / "
            f"{human(m['total_bytes']):<9} {speed:>11}  {fmt_eta(m['eta_s']):>7}"
        )
        if m.get("error"):
            line += f"  ! {m['error']}"
        lines.append(line)
    return "\n".join(lines)


def events_text(paths: ArchivePaths, n: int = 20) -> str:
    lines = EventLog(paths.events).tail(n)
    return "\n".join(lines) if lines else "no events yet"
