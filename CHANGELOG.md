# Changelog

## 0.1.0 (2026-12-10)

First public release.

- Pinned manifests from Hugging Face (commit, sizes, sha256) with include/exclude/extra patterns
- Byte-exact resumable downloads with streaming verification and verify-then-rename
- Stall watchdog, retry backoff, ModelScope mirror fallback, gated-repo detection
- Free-space and drive-presence guards
- Control commands: pause, resume, skip, prioritize, retry; status and events
- Live dashboard: queue, network speed history, drive usage, score-vs-size chart, events; dark mode
- `oma verify`, `oma plot`, systemd user services
