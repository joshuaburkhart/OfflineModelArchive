# Changelog

## Unreleased

- Storage allocation on the dashboard and in `oma storage`: archive allocation, swap space reserved
  for replacements, and minimum free space; saved in `_manager/storage.json`
- Compute hardware on the dashboard: a catalog of pre-built computers, a hardware shell in the 3D
  chart, model-to-hardware pairs with estimated speed and three-year cost, and PCA biplots
- Scan countdown and live progress on the dashboard
- Replacements show whether they fit, and can't be approved when they don't
- Fixed: an approved replacement was offered again as a replacement for itself, queuing copies
- Fixed: models over the largest `tier_max_gb` were filed under `runtimes/`
- Fixed: models being replaced counted as work left, so free space after downloads was understated

## 0.5.0 (2026-12-10)

- 3D frontier (score × storage × estimated VRAM): a translucent staircase surface on the dashboard
  (orbit, zoom, 2D presets, table view) and in `oma plot`
- VRAM estimate per model (smallest quant + projector, ×1.08 + 1.5 GB), overridable with `vram_gb`
- Scan judges candidates in 3D and reports which archived models they would push inside the shell
- Replacement proposals with plain-language explanations, highlighted in 3D; approval required
  (dashboard with a token-protected local endpoint, or `oma approve`/`reject`); the old model is
  deleted only after its replacement is verified; removals logged in `removed.json`
- `storage_limit_gb`: the queue pauses at the limit (approved replacements still proceed)

## 0.4.0 (2026-12-10)

- Runtime components in the queue: GitHub-release runtimes (llama.cpp builds + source, verified
  against GitHub digests) and a pip-resolved Python wheelhouse, queued before their first dependent
- GGUF architecture check against the archived llama.cpp build; unsupported models are marked
  `needs-runtime` instead of downloading
- Existing runtime files are adopted without re-downloading; no hub credentials sent to other hosts
- Example library: llama.cpp and wheelhouse runtimes; ERNIE 5.5 moved to a reference entry

## 0.3.0 (2026-12-10)

- New model scan (`oma scan`, daily `oma-scan.timer`): finds open-weight models beyond the
  archive's score-per-GB frontier and queues them automatically within size and space budgets
- Sources: Artificial Analysis API, OpenRouter catalog, Epoch AI models and Capabilities Index,
  LMArena leaderboard; sizes from Hugging Face, cross-checked with ModelScope and Ollama
- Provenance for every model (score, size and download sources) on the dashboard and in a
  `PROVENANCE.md` per archived model; `upstream` recorded from Hugging Face model cards
- Dashboard: New model scan panel with source status, decisions and reasons, source credits
- `oma discoveries`, `oma ignore`/`unignore`; `[scan]` config section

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
