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
    rm -f "$2"
    firefox --headless --no-remote --profile "$profile" --window-size="$3,$4" --screenshot "$2" "$1" >/dev/null 2>&1
    rm -rf "$profile"
  elif command -v chromium >/dev/null || command -v google-chrome >/dev/null; then
    "$(command -v chromium || command -v google-chrome)" --headless=new --hide-scrollbars \
      --window-size="$3,$4" --screenshot="$2" "$1" >/dev/null 2>&1
  else
    echo "install firefox or chromium" >&2; exit 1
  fi
  # Some browser wrappers return before the file is fully written: wait for a stable size.
  local last=-1 size=0
  for _ in $(seq 1 50); do
    size=$(stat -c %s "$2" 2>/dev/null || echo 0)
    [ "$size" -gt 0 ] && [ "$size" = "$last" ] && return 0
    last=$size; sleep 0.2
  done
  echo "screenshot $2 was not written" >&2; exit 1
}
shot "http://127.0.0.1:$port/" "$out/dashboard.png" 1440 1180
shot "http://127.0.0.1:$port/?theme=dark" "$out/dashboard-dark.png" 1440 1180
shot "http://127.0.0.1:$port/?scan=all" "$out/full.png" 1440 2300
python3 - "$out" <<'PY'  # crop the scan panel from a tall capture (no extra dependencies)
import sys, matplotlib.image as mpimg
out = sys.argv[1]
img = mpimg.imread(f"{out}/full.png")
# The scan card is the last card: find the page background rows below it and crop just above
# the card's top edge (the queue card ends shortly before it).
bg = img[-5, 5, :3]
rows = [i for i in range(img.shape[0]) if not (abs(img[i, 20:-20, :3] - bg).max() < 0.02)]
bottom = rows[-1] + 12
top = max(0, bottom - 420)
mpimg.imsave(f"{out}/scan.png", img[top:bottom])
PY
rm -f "$out/full.png"
oma plot --demo -o "$out/frontier.png" --highlight "mimo-v2.6-flash->qwen3.8-flash-next" >/dev/null
rm -f "$out/perf_vs_size.png"
echo "wrote $out/dashboard.png $out/dashboard-dark.png $out/scan.png $out/frontier.png"
