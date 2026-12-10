#!/usr/bin/env bash
# Regenerate the README images from built-in demo data (no real paths or downloads involved).
# Needs Firefox or Chromium. Usage: scripts/screenshot.sh
set -euo pipefail
cd "$(dirname "$0")/.."
out="$PWD/docs/images"
mkdir -p "$out"
port=${PORT:-8799}
oma dashboard --demo --port "$port" >/dev/null 2>&1 &
server=$!
trap 'kill $server 2>/dev/null' EXIT
for _ in $(seq 1 50); do curl -fs "http://127.0.0.1:$port/" >/dev/null && break; sleep 0.2; done

shot() {  # url, file, width, height
  if command -v firefox >/dev/null; then
    profile=$(mktemp -d)
    firefox --headless --no-remote --profile "$profile" --window-size="$3,$4" --screenshot "$2" "$1" >/dev/null 2>&1
    rm -rf "$profile"
  elif command -v chromium >/dev/null || command -v google-chrome >/dev/null; then
    "$(command -v chromium || command -v google-chrome)" --headless=new --hide-scrollbars \
      --window-size="$3,$4" --screenshot="$2" "$1" >/dev/null 2>&1
  else
    echo "install firefox or chromium" >&2; exit 1
  fi
}
shot "http://127.0.0.1:$port/" "$out/dashboard.png" 1440 1180
shot "http://127.0.0.1:$port/?theme=dark" "$out/dashboard-dark.png" 1440 1180
oma plot --demo -o "$out/perf_vs_size.png" >/dev/null
echo "wrote $out/dashboard.png $out/dashboard-dark.png $out/perf_vs_size.png"
