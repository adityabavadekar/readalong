#!/usr/bin/env bash
# Install readalong into ~/.local/share/readalong/venv and put `readalong` in ~/.local/bin.
#
#   curl -fsSL https://raw.githubusercontent.com/adityabavadekar/readalong/main/install.sh | bash
#   curl -fsSL .../install.sh | bash -s -- --kokoro
#   ./install.sh [--kokoro] [--dev]          (from a clone)
#
#   --kokoro  also install the Kokoro engine and its model (~120 MB)
#   --dev     editable install of the clone
set -euo pipefail

REPO="https://github.com/adityabavadekar/readalong"
HOME_DIR="${READALONG_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/readalong}"
VENV="$HOME_DIR/venv"
BIN_DIR="$HOME/.local/bin"
KOKORO=0
EDITABLE=""
for a in "$@"; do
  case "$a" in
    --kokoro) KOKORO=1 ;;
    --dev) EDITABLE="-e" ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

# From a clone, install the clone; piped from curl, install the latest main from GitHub.
here="$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" 2>/dev/null && pwd || true)"
if [ -n "${BASH_SOURCE[0]:-}" ] && grep -qs '^name = "readalong"' "$here/pyproject.toml"; then
  PKG="$here"
else
  [ -n "$EDITABLE" ] && { echo "--dev needs a clone" >&2; exit 2; }
  PKG="readalong @ $REPO/archive/refs/heads/main.zip"
fi

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "Python 3.12+ required" >&2; exit 1; }

# uv when available (much faster), else pip. pip's warning that "pyside6-essentials" is missing
# is hidden: the system package is named PySide6. Real failures still stop the install.
if command -v uv >/dev/null; then
  mkvenv() { uv venv -q --allow-existing "$@" --python "$PY" "$VENV"; }
  inst() { uv pip install -q --python "$VENV/bin/python" "$@"; }
else
  mkvenv() { "$PY" -m venv "$@" "$VENV"; }
  inst() {
    local out
    out=$("$VENV/bin/pip" install -q --disable-pip-version-check "$@" 2>&1) || { echo "$out" >&2; exit 1; }
    printf '%s\n' "$out" | grep -vE "dependency resolver|requires pyside6-essentials" | grep . || true
  }
fi

rm -rf "$VENV"
if "$PY" -c 'import PySide6.QtWidgets' 2>/dev/null; then
  echo "Using system Qt"  # saves ~250 MB of PySide6 wheels
  mkvenv --system-site-packages
  inst --no-deps $EDITABLE "$PKG"
  inst "piper-tts>=1.3" "sounddevice>=0.5" numpy
else
  mkvenv
  inst $EDITABLE "$PKG"
fi
if [ "$KOKORO" = 1 ]; then
  inst "kokoro-onnx>=0.4.9" 2>/dev/null || inst --ignore-requires-python "kokoro-onnx>=0.4.9"
fi

mkdir -p "$BIN_DIR"
ln -sf "$VENV/bin/readalong" "$BIN_DIR/readalong"
"$VENV/bin/readalong" quit >/dev/null 2>&1 || true  # an update takes effect on the next read

"$VENV/bin/readalong" download piper
[ "$KOKORO" = 1 ] && "$VENV/bin/readalong" download kokoro

case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "Add $BIN_DIR to your PATH." ;; esac
echo
echo "Installed readalong ($(du -sh "$VENV" | cut -f1)). Next:"
echo "  readalong setup hotkeys   # KDE global shortcuts"
echo "  readalong setup hooks     # read Claude Code / Codex / opencode / agy replies"
echo "  readalong status"
