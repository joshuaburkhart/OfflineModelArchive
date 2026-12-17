# Offline Model Archive

[![CI](https://github.com/joshuaburkhart/OfflineModelArchive/actions/workflows/ci.yml/badge.svg)](https://github.com/joshuaburkhart/OfflineModelArchive/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Build a verified, crash-safe offline library of open-weight LLMs**, and watch it fill up on a
live dashboard.

Pick models in a TOML file and point the tool at a drive. `oma` downloads every file with
byte-exact resume, checks every byte against the published checksums, and leaves you with a
self-describing archive you can carry to places without reliable internet. Each model folder
includes its license, model card, checksums and a ready-to-run `llama.cpp` command.

![Dashboard: download queue, live network chart, drive usage and score-vs-size chart](docs/images/dashboard.png)

<details><summary>Dark mode</summary>

![Dashboard in dark mode](docs/images/dashboard-dark.png)
</details>

## Why

Multi-hundred-gigabyte model downloads fail in boring ways: Wi-Fi drops, laptops sleep,
servers stall, someone unplugs the drive. Standard tools often start a file over from zero,
or quietly leave a truncated one behind. `oma` is built for unattended, multi-day downloads
onto removable drives:

| Problem | What `oma` does |
|---|---|
| Crash, reboot or power loss mid-file | Resumes from the exact byte reached (`.part` files plus HTTP Range) |
| Corrupted or truncated data | Hashes while downloading; only a verified file gets its final name |
| A server that stalls or crawls | A watchdog restarts the connection; failures back off and retry |
| One source is down or throttled | Falls back to a mirror (ModelScope); bytes accepted only if checksums match |
| Drive unplugged, or the disk fills up | Pauses automatically and resumes when it's safe |
| "Is it still running?" | Live dashboard plus a CLI to pause, skip, prioritize and retry |
| "Which models are worth the space?" | Plots score against download size (score per GB) |

## Features

- **Pinned manifest.** Each repository is resolved to an exact commit, with every file's size
  and sha256 recorded before anything downloads.
- **Crash-safe resume.** It is safe to `kill -9` at any point. The state is rebuilt from what's
  on disk.
- **Streaming verification.** Downloads are checked against the Hugging Face LFS sha256 or the
  git blob id.
- **Mirrors.** Hugging Face is the source of truth. ModelScope, which carries many vendors'
  official releases, is tried after failures.
- **Guards.** Downloads pause when free space drops below a threshold, or when the archive
  disappears (drive unplugged). Nothing is ever written to the empty mount point left behind.
- **Live dashboard** (local only):
  - a settings toolbar: theme (Auto / Light / Dark), speed units (MB/s or Mbit/s) and
    hide completed models; your choices are saved in the browser
  - progress per model, per tier and overall
  - a smooth scrolling chart of archive download speed against system network traffic, with a
    1/5/10-minute window, a smoothing slider, and legend entries that show or hide each line
  - drive usage: other data, archive, still to download, and free space after
  - storage allocation: set the archive's size, swap space for replacements, and minimum free space
  - compute hardware paired with the models it can run, with estimated speed and cost
  - an interactive score-vs-size chart
  - recent events
- **Ready to use offline.** Every model folder gets `SHA256SUMS`, `RUN.md` (llama.cpp command)
  and `manifest-entry.json`. `oma verify` re-checks everything without a network connection.
- **systemd user services.** Downloads restart automatically after crashes and reboots.
- **New model scan.** A daily job checks public leaderboards and model hubs for newly released
  open-weight models. It queues only the ones that beat your archive's score-per-GB frontier,
  never re-downloads what you have, and records where every score and size came from.

## Quick start

```bash
# 1. Install (Python 3.10+). pipx keeps it isolated:
pipx install "offline-model-archive[plot] @ git+https://github.com/joshuaburkhart/OfflineModelArchive"

# 2. Create a config pointing at your drive, then edit the [[models]] list
oma init --root /media/you/ArchiveDrive/models
$EDITOR ~/.config/offline-model-archive/oma.toml

# 3. Resolve and pin the exact files (prints sizes; --dry-run writes nothing)
oma build-manifest --dry-run
oma build-manifest

# 4a. Run as background services that survive crashes and reboots (Linux/systemd)...
oma service install            # add --linger to keep running while logged out
# 4b. ...or in two terminals
oma run
oma dashboard

# 5. Watch it
xdg-open http://127.0.0.1:8765
oma status
```

> **Debian/Ubuntu without `python3-venv`:** if `pipx` or `python -m venv` complains about
> `ensurepip`, either `sudo apt install python3-venv`, or create the venv with `--without-pip`
> and install into it with `pip --python /path/to/venv/bin/python install …`.

To try the dashboard with no config or downloads: `oma dashboard --demo`.

**Dashboard settings** live in the toolbar at the top right and are remembered per browser. You
can also force a theme for one visit with a link such as `http://127.0.0.1:8765/?theme=dark`
(or `light`, `system`). The page follows your system's reduced-motion setting (the chart then
updates once per second instead of scrolling) and pauses polling while the tab is hidden.

## Configuring models

`oma init` writes a fully commented config (the
[template](src/offline_model_archive/templates/oma.example.toml) holds a 19-model,
roughly 2 TB example library). The essentials:

```toml
score_label = "AA Intelligence Index v5 (Dec 2026)"   # what `score` means

[archive]
root = "/media/you/ArchiveDrive/models"
min_free_gb = 500                 # pause below this much free space
swap_gb = 400                     # optional: reserve room for replacements
mirrors = ["huggingface", "modelscope"]

[tiers]                           # grouped by minimum hardware; this is also the download order
t0-edge = "T0 · Edge / CPU (8–16 GB RAM)"
t1-24gb = "T1 · One 24 GB GPU / 32 GB Mac"

[[models]]
id = "qwen3.8-27b"
name = "Qwen3.8-27B (UD-Q4_K_XL + Q8_0)"
tier = "t1-24gb"
repo = "unsloth/Qwen3.8-27B-GGUF"
include = ["*UD-Q4_K_XL*.gguf", "*Q8_0*.gguf"]    # glob on the path or the file name
exclude = ["*mmproj*", "*UD-Q8*"]
extra = ["mmproj-F16.gguf"]                      # always added (here: the vision projector)
min_hw = "24 GB GPU (Q4) / 32 GB (Q8)"
score = 20                                       # optional, for the chart
plot_gb = 17.7                                   # optional: size to plot when several quants are kept

[[reference]]                     # chart-only comparison points (not downloaded)
name = "Kimi K3.1 Pro"
score = 47
size_gb = 1509
```

Tips:

- Run `oma build-manifest --dry-run -v` to see every file each model will pull, before
  committing disk space.
- Sharded GGUFs often live in folders (`UD-Q4_K_XL/…-00001-of-00003.gguf`). Patterns match
  either the full path or the file name.
- Large MoE releases sometimes ship optional extras (Engram tables, MTP or draft models).
  Read the model card and include them only if you need them.
- `README.md`, `LICENSE*`, `NOTICE*` and `USE_POLICY*` are always downloaded with each model.
- For a gated repository, run `hf auth login`, accept the license on the model page, then
  `oma retry <id>`.

### The frontier: score × storage × VRAM

Every scored model is a point in three dimensions:
- **Score:** the chosen leaderboard metric.
- **Storage:** everything in its folder, i.e. what deleting it frees.
- **Estimated VRAM:** the memory to run its smallest quantization fully on a GPU, plus its vision
  projector, ×1.08, plus 1.5 GB for an 8k context. Override it per model with `vram_gb`.

The **frontier** is the set of models that no other model beats on all three axes at once. The
dashboard and `oma plot` draw it as a translucent staircase **surface**: for every storage and
VRAM budget, it shows the best score reachable.
- **On the surface (solid):** models worth keeping.
- **Inside the shell (hollow):** some other model is at least as good with no more storage and
  no more VRAM.
- **Candidates from the scan (diamonds):** may change the surface.

Drag to rotate; presets show the 2D Storage × Score, VRAM × Score and top-down views.

![Frontier surface](docs/images/frontier.png)

### Compute hardware: what to run the models on

The dashboard also compares a built-in catalog of new, pre-built computers and pairs them with
your models. Hardware appears as a second shell in the 3D chart (turn it off with **Hardware
shell**).

- **Pairing:** a model is paired with a computer only if it fits in that computer's memory. The
  table below the chart lists the closest pairs; click a column heading to sort by it.
- **Context length:** 8k, 32k or 128k. Longer contexts need more memory and run slower.
- **Electricity rate:** a slider, with presets for US cities. It affects the three-year cost and
  the break-even time against a cloud API.
- **Index weighting:** *Anderson ICW* weights each measure by how much independent information it
  adds; *Manual* uses fixed weights. **How the Indices Are Built** shows the equations.
- **PCA biplots:** rotatable 3D views of how the measures vary together.

**These figures are estimates, not benchmarks.** Speeds and costs are calculated from published
specifications, catalog prices and stated assumptions (for example, 4 hours of use a day and a
cloud comparison at 50 million tokens a month). Check the price and specifications with the seller before
buying. The catalog ships with `oma`; the daily scan checks that the product links respond, but
doesn't update prices.

### Storage-driven replacements (always your decision)

Storage runs out long before interesting models do, so `oma` proposes **replacements** for every
model inside the shell. Each proposal says exactly why. For example:

> *MiMo-V2.6-Flash (score 27, 168.9 GB storage, ~183.9 GB VRAM) sits inside the frontier:
> Qwen3.8-Flash-Next (already in the archive) scores 28 with 90.4 GB storage and ~99.1 GB VRAM.
> Replacing it frees 168.9 GB of storage, needs 84.8 GB less VRAM, scores +1. MiMo-V2.6-Flash is
> deleted only after Qwen3.8-Flash-Next is downloaded and verified.*

- **Highlighting:** hover a proposal, or press **Show in 3D**, to highlight both models on the
  surface. The model to delete gets a red ring, its replacement a green one.
- **Approving:** done from the dashboard (a confirmation dialog names what will be deleted) or
  with `oma approve <id>`.
  - If the replacement isn't archived yet, it is downloaded first, ahead of the queue.
  - The old folder is deleted only after the replacement is **complete and verified**.
- **Record kept:** the removal and its explanation are recorded in `events.log` and
  `_manager/removed.json`.
- **Nothing is deleted without approval.** `oma reject <id>` keeps the model and remembers the
  decision.
- **Your config is never edited:** replaced models are retired in `_manager/discovered.json`.

**Storage allocation:** set these on the dashboard (under **Archive drive**), with `oma storage`, or
in `[archive]`. Dashboard and command-line changes are saved in `_manager/storage.json`, override
the config file, and take effect within seconds.

| Setting | Config key | What it does |
|---|---|---|
| Archive allocation | `storage_limit_gb` | The most space kept models may use. At the limit, ordinary downloads pause and the scan stops adding models. |
| Swap space | `swap_gb` | Set aside for a new model while the one it replaces is still on the drive. Ordinary downloads can't use it. |
| Minimum free space | `min_free_gb` | Never used. All downloads pause below it. |

Each proposal shows whether its download fits. If it doesn't, it can't be approved until you change
the allocation. Approved replacements still download at the archive limit, since they use swap.

The endpoints that approve replacements and save storage settings only accept requests from this
machine. Each request must carry a
random token embedded in the page at startup; anything else gets a 403.

## Runtimes: everything needed to run the models

Model files alone don't run. `oma` downloads the runtimes as queue items too, with the same resume,
checksum verification and dashboard rows:

| Runtime | What it's for | Source |
|---|---|---|
| **llama.cpp** builds for Linux, macOS and Windows (CPU, Vulkan, CUDA, Metal) plus source | Runs every GGUF model (`llama-server` = local web chat and API) | GitHub releases, verified against GitHub's sha256 digests |
| **Python wheelhouse** (torch CPU, transformers, gguf, …) for each platform | Converts or serves full-precision checkpoints offline | Resolved by pip; each wheel verified against its index sha256 |

- **Queue placement:** each runtime is queued just before the first model that needs it, so an
  all-GGUF queue starts with llama.cpp.
- **Architecture check:** every GGUF model's architecture (from Hugging Face) is checked against
  the architectures the archived llama.cpp build supports (read from that build's source). A model
  that needs a newer runtime is marked **needs-runtime** and isn't downloaded. The scan won't add
  such models.
- **Instructions:** each runtime folder gets a `RUN.md` explaining which file suits which machine.

## New model scan

New models appear every week, and most of them aren't worth carrying. `oma scan` (run daily by
`oma service install`) looks for the ones that are. It needs no interaction and never edits your
config or the source code.

1. **Collect:** read scores, open-weight status and repository ids from several independent
   sources.
2. **Place your archive:** put every archived model on a score-versus-size chart and find the
   *frontier*, the set of models that no other archived model beats on both score and size.
3. **Measure each new open-weight model:** find a downloadable build (the official repo, or a
   GGUF from a trusted publisher linked to it on Hugging Face) and measure its exact size.
4. **Keep only frontier improvements:** a candidate qualifies only if **no archived model is both
   smaller and at least as good**. That means a better score at some size, or the same score in
   fewer GB. Everything else is skipped, with the reason recorded.
5. **Add, within budgets:** qualifying models up to `max_model_gb` that fit your `budget_gb`,
   archive allocation and free space (not counting swap space) are queued automatically. They're stored in `_manager/discovered.json`, and the
   running downloader picks them up within a minute. Anything else becomes a suggestion.

| Need | Sources (all public; only Artificial Analysis needs a free key) |
|---|---|
| Score | [Artificial Analysis API](https://artificialanalysis.ai/data-api) · the AA Intelligence Index relayed by the [OpenRouter catalog](https://openrouter.ai/api/v1/models) · [Epoch Capabilities Index](https://epoch.ai/eci) · [LMArena leaderboard dataset](https://huggingface.co/datasets/lmarena-ai/leaderboard-dataset) |
| Open weights and repository | OpenRouter `is_open_weight` and `hugging_face_id` · [Epoch AI models](https://epoch.ai/data/ai-models) "Open model weights?" · LMArena `license` · Hugging Face `base_model` links |
| Download size | Hugging Face API (authoritative, pinned revision) · ModelScope API (cross-check and mirror) · Ollama registry (cross-check for models with an `ollama = "name:tag"` hint) |

The frontier uses one metric (`scan.metric`, the AA Intelligence Index by default), because
scores on different scales can't be compared. Other scores are recorded alongside it as
corroboration. For a model to count as open-weight, at least one source must say so and none
may disagree. A source that fails is reported and skipped; the scan carries on.

**Provenance everywhere:**
- Each download row on the dashboard shows where its score and size came from (hover the name),
  and marks models the scan added.
- The **New model scan** panel shows each source's status, then every candidate with its
  decision, linked score and size sources, and the reason.
- Each finished model folder gets a `PROVENANCE.md`: the files and revision, all scores seen and
  their sources, open-weight verdicts, and the size cross-checks.

![New model scan panel](docs/images/scan.png)

```bash
oma scan --dry-run        # report only; queue nothing
oma discoveries           # the latest report
oma ignore zai-org/GLM-5.3   # never suggest or add this candidate
```

Configure it in `[scan]` (see the commented template): `metric`, `auto_add`, `max_model_gb`,
`budget_gb`, `quant_preference`, `publishers`, `licenses`, `sources`, `tier_max_gb`, and an optional
`ARTIFICIAL_ANALYSIS_API_KEY`. The scan uses an identifying User-Agent, caches responses, honors
`Retry-After`, and paces requests.

## How it works

```
oma.toml ──► build-manifest ──► manifest.json (pinned commit, file sizes, sha256)
                                     │
                       oma run (scheduler, every 2 s)
         ┌──────────────┬────────────┴───────────┬──────────────────┐
     guards:        control.json:          workers (4):        state.json +
  drive present?    pause / skip /      Range GET → .part      events.log
  disk space?       prioritize / retry  hash while streaming        │
                                        verify → rename        oma dashboard
                                                               (+ network/disk sampler)
```

- **A final file name means a verified file.** On restart the manager re-hashes any `.part`
  prefix, continues with `Range: bytes=N-`, and renames only after the checksum matches.
- **The truth is on disk.** `state.json` is a cache. Deleting it, or the whole `_manager`
  folder apart from `manifest.json`, loses nothing.
- **Mirrors can't alter files.** A mirror only supplies bytes; the pinned Hugging Face
  checksum decides what is accepted. Hugging Face tokens are never sent to other hosts.
- **Paths from repositories are untrusted.** Absolute paths, `..` segments and symlink
  escapes are rejected before anything is written.

Archive layout:

```
<root>/models/<tier>/<model-id>/   weights, README.md, LICENSE, SHA256SUMS, RUN.md, manifest-entry.json
<root>/_manager/                   manifest.json, state.json, control.json, events.log, perf_vs_size.png
```

## CLI reference

| Command | What it does |
|---|---|
| `oma init [--root PATH] [-o FILE]` | Write a commented starter config |
| `oma build-manifest [--dry-run] [--only id,id] [-v]` | Resolve repos and pin exact files; print sizes |
| `oma run` | Run the download manager in the foreground |
| `oma dashboard [--port N] [--demo]` | Serve the dashboard (127.0.0.1:8765 by default) |
| `oma status` / `oma events [-n N]` | Progress table and recent events |
| `oma pause [id…]` / `oma resume [id…]` | Pause or resume everything, or specific models |
| `oma skip id…` / `oma unskip id…` | Drop models from the queue, or restore them (files are kept) |
| `oma prioritize id…` | Move models to the front of the queue |
| `oma retry id…` | Clear an error or blocked state |
| `oma verify [id…]` | Re-hash completed models against `SHA256SUMS` (offline) |
| `oma plot [-o FILE] [--demo] [--highlight ID]` | 3D frontier PNG (needs the `[plot]` extra) |
| `oma replacements` | Models inside the shell, with what would replace them and why |
| `oma storage [--allocation-gb GB\|none] [--swap-gb GB] [--min-free-gb GB]` | Show or change the storage allocation |
| `oma approve ID [-y]` / `oma reject ID` | Decide on a replacement (deletion waits for verification) |
| `oma scan [--dry-run]` | Look for new models beyond the score-per-GB frontier (run daily by the timer) |
| `oma discoveries [-n N]` | Show the latest scan report |
| `oma ignore key…` / `oma unignore key…` | Exclude scan candidates by name key or upstream repo |
| `oma service install\|uninstall\|status [--linger]` | systemd user services `oma` and `oma-dashboard`, plus the `oma-scan.timer` |

The config is found via `--config`, then `$OMA_CONFIG`, then `./oma.toml`, then
`~/.config/offline-model-archive/oma.toml`.

## Using the archive offline

1. Copy or carry the drive. Check it with `oma verify` (or `sha256sum -c SHA256SUMS` inside a
   model folder; no install needed).
2. Open the model's `RUN.md` for the exact command, for example:
   ```
   llama-server -m UD-Q4_K_XL/Model-UD-Q4_K_XL-00001-of-00002.gguf --mmproj mmproj-F16.gguf -c 32768 -ngl 99 --jinja
   ```
3. Bring the runtime too. Put matching `llama.cpp` release binaries, or the source, on the
   same drive. Brand-new architectures sometimes need a specific build, which the model's
   README names.

## FAQ

**Why is it slow?** Usually because of your internet connection, not the source. Compare with a
single `curl` from Hugging Face and from another CDN. On a ~25 Mbit/s link, 2 TB takes about a
week no matter how many connections or mirrors are used. The dashboard's network chart shows
whether the archive is using all your bandwidth or competing with other traffic.

**Why not just `hf download`?** Recent `huggingface_hub` versions write to a process-unique
temporary file and delete it on failure, so an interrupted 50 GB shard starts over from zero.
`oma` keeps partial data and resumes it.

**Does it work on exFAT / external drives?** Yes. That's the main use case. `oma` needs no
symlinks or file permissions on the drive, keeps its lock file on local disk, and checks that
the drive is mounted before each write.

**macOS / Windows?** The downloader and dashboard are plain Python and run on macOS. Services
and system network stats are Linux-only (on macOS, use `oma run` in a terminal or a `launchd`
job; the chart then shows archive speed only). Windows is untested.

**Is the dashboard safe to expose?** No. It has no authentication. It binds to 127.0.0.1;
use an SSH tunnel for remote viewing.

**Will this cost me GitHub Actions minutes?** No. CI only runs on pushes and pull requests
that change code, on two Python versions, with a 10-minute cap. Standard GitHub-hosted runners
are free for public repositories, and forks run CI on their own account. `scripts/check.sh`
runs the same checks locally.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
scripts/check.sh          # ruff format --check, ruff check, mypy, pytest
scripts/screenshot.sh     # regenerate the README images from demo data (needs Firefox or Chromium)
```

The tests need no network access: a local Range-capable HTTP server simulates resumes,
ignored Range headers, 403/404/500 errors, stalls and mirror fallback. See
[CONTRIBUTING.md](CONTRIBUTING.md).

## Disclaimer

Scan data comes from [Artificial Analysis](https://artificialanalysis.ai/),
[OpenRouter](https://openrouter.ai/), [Epoch AI](https://epoch.ai/) (CC BY 4.0) and
[LMArena](https://lmarena.ai/), and is credited on the dashboard. Follow each provider's terms.
This tool downloads files that their publishers make available. **Each model has its own
license, which you are responsible for following**; `oma` saves it next to the weights. Scores
shown in examples come from third-party leaderboards and are not endorsements. This project is
not affiliated with Hugging Face, ModelScope, Artificial Analysis, or any model vendor.

## License

[MIT](LICENSE)
