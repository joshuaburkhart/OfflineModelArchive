# Contributing

Thanks for helping! Small, focused pull requests are easiest to review.

1. `python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"`
2. Make your change with tests. The suite runs offline; see `tests/conftest.py` for the fake
   Range-capable file server used to simulate failures.
3. Run `scripts/check.sh` (formatting, lint, types, tests) before pushing. CI runs the same
   checks, but only when code changes, to keep Actions usage small.
4. If you change the dashboard, run `scripts/screenshot.sh` and include the updated images.

Ground rules:

- Never weaken integrity checks: a file only gets its final name after its hash matches.
- Treat every path and byte from the network as untrusted (`paths.safe_join`).
- Keep the dashboard dependency-free (no build step, no CDN assets) and local-only by default.
- Don't commit personal paths, tokens or downloaded model files.
