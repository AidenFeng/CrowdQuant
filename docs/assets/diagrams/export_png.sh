#!/usr/bin/env bash
# Export light and dark PNGs (2x) from the generated SVGs using headless Chrome or Chromium.
# Usage: docs/assets/diagrams/export_png.sh [DIR]   (default: this directory; set CHROME=/path/to/chrome to override)
# Uses a throwaway browser profile; nothing in the user's browser profile is touched.
set -euo pipefail
cd "${1:-$(dirname "$0")}"
CHROME="${CHROME:-}"
if [[ -z "$CHROME" ]]; then
  for c in "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
           "$(command -v chromium || true)" "$(command -v google-chrome || true)"; do
    [[ -n "$c" && -x "$c" ]] && CHROME="$c" && break
  done
fi
[[ -n "$CHROME" ]] || { echo "Chrome or Chromium not found; set CHROME=..." >&2; exit 1; }
PROFILE="$(mktemp -d)"
trap 'rm -rf "$PROFILE"' EXIT
for svg in *.light.svg *.dark.svg; do
  size=$(sed -n 's/.*<svg [^>]*width="\([0-9]*\)" height="\([0-9]*\)".*/\1,\2/p' "$svg" | head -1)
  png="${svg%.svg}.png"
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --no-first-run --user-data-dir="$PROFILE" \
    --force-device-scale-factor=2 --window-size="$size" --screenshot="$PWD/$png" "file://$PWD/$svg" >/dev/null 2>&1
  echo "wrote $png ($size @2x)"
done
