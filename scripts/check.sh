#!/usr/bin/env bash
# Run the same checks as CI, locally. Usage: scripts/check.sh
set -euo pipefail
cd "$(dirname "$0")/.."
ruff format --check .
ruff check .
mypy src
pytest
