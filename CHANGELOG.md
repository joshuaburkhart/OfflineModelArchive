# Changelog

## 0.2.0 (2026-12-10)

- Dashboard settings toolbar: Auto/Light/Dark theme, MB/s or Mbit/s, hide completed models
- Network chart: smoothing slider, legend toggles per line, remembered time window
- Settings persist in localStorage; `?theme=` still works as a per-visit override
- No flash of the wrong theme on load; respects reduced motion; pauses while the tab is hidden
- Security headers (Content-Security-Policy, no framing, no referrer)
- Example library adds Qwen3.5-2B; network rates smoothed over 2 s; speed-history aliasing fixed

## 0.1.0 (2026-12-10)

First public release.

- Pinned manifests from Hugging Face (commit, sizes, sha256) with include/exclude/extra patterns
- Byte-exact resumable downloads with streaming verification and verify-then-rename
- Stall watchdog, retry backoff, ModelScope mirror fallback, gated-repo detection
- Free-space and drive-presence guards
- Control commands: pause, resume, skip, prioritize, retry; status and events
- Live dashboard: queue, network speed history, drive usage, score-vs-size chart, events; dark mode
- `oma verify`, `oma plot`, systemd user services
