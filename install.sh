#!/usr/bin/env bash
# Install readalong into ~/.local/share/readalong/venv and link it onto PATH.
#   ./install.sh [--kokoro] [--dev]
#   --kokoro  also install the Kokoro engine and download its model (~120 MB)
#   --dev     editable install (code changes apply without reinstalling)
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOME_DIR="${READALONG_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/readalong}"
VENV="$HOME_DIR/venv"
BIN_DIR="$HOME/.local/bin"
KOKORO=0; EDITABLE=""
for a in "$@"; do
  case "$a" in
    --kokoro) KOKORO=1 ;;
    --dev) EDITABLE="-e" ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "Python 3.12+ required" >&2; exit 1; }

rm -rf "$VENV"
if "$PY" -c 'import PySide6.QtWidgets' 2>/dev/null; then
  # Reuse the distro's Qt (and numpy) instead of downloading ~250 MB of PySide6 wheels.
  echo "Using system PySide6"
  "$PY" -m venv --system-site-packages "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip >/dev/null 2>&1 || true
  "$VENV/bin/pip" install -q --no-deps $EDITABLE "$SRC"
  # (pip warns that pyside6-essentials is missing: the system package is named PySide6; harmless)
  "$VENV/bin/pip" install -q "piper-tts>=1.3" "sounddevice>=0.5" numpy 2>&1 \
    | grep -vE "dependency resolver|requires pyside6-essentials|^\[notice\]" || true
else
  "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip >/dev/null 2>&1 || true
  "$VENV/bin/pip" install -q $EDITABLE "$SRC"
fi
# kokoro-onnx declares Python <3.14 but runs fine on 3.14
[ "$KOKORO" = 1 ] && "$VENV/bin/pip" install -q --ignore-requires-python "kokoro-onnx>=0.4.9" 2>&1 \
    | grep -vE "dependency resolver|requires pyside6-essentials|^\[notice\]" || true

mkdir -p "$BIN_DIR"
ln -sf "$VENV/bin/readalong" "$BIN_DIR/readalong"

"$VENV/bin/readalong" download piper
[ "$KOKORO" = 1 ] && "$VENV/bin/readalong" download kokoro

case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "Add $BIN_DIR to your PATH." ;; esac
echo
echo "Installed: $(du -sh "$VENV" | cut -f1) in $VENV"
echo "Next:  readalong setup hotkeys   # KDE global shortcuts"
echo "       readalong setup hooks     # speak Claude Code / Codex / opencode / agy replies"
