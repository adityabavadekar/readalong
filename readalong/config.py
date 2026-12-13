"""Paths and settings (~/.config/readalong/config.json). Import-light for the CLI."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

WINDOWS = sys.platform == "win32"


def _base(xdg: str, fallback: Path) -> Path:
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "readalong"
    return Path(os.environ.get(xdg, fallback)) / "readalong"


CONFIG_DIR = (
    Path(os.environ["APPDATA"]) / "readalong"
    if WINDOWS and "APPDATA" in os.environ
    else _base("XDG_CONFIG_HOME", Path.home() / ".config")
)
CONFIG = CONFIG_DIR / "config.json"
DATA = _base("XDG_DATA_HOME", Path.home() / ".local/share")  # voices, logos
CACHE = _base("XDG_CACHE_HOME", Path.home() / ".cache")  # agent hook payloads
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
# Daemon endpoint: Unix socket, or a named pipe on Windows
SOCK = r"\\.\pipe\readalong" if WINDOWS else str(RUNTIME / "readalong.sock")
LOCK = str(RUNTIME / "readalong.lock")
LOG = str(RUNTIME / "readalong.log")


def model_dirs(kind: str) -> list[Path]:
    """Voice lookup order: $READALONG_MODELS, the data dir, ./models in a checkout."""
    dirs = [Path(os.environ["READALONG_MODELS"]) / kind] if os.environ.get("READALONG_MODELS") else []
    return dirs + [DATA / "models" / kind, Path(__file__).resolve().parent.parent / "models" / kind]


def find_model_dir(kind: str, must_have: str = "*.onnx") -> Path | None:
    for d in model_dirs(kind):
        if d.is_dir() and any(d.glob(must_have)):
            return d
    return None


# fmt: off
DEFAULTS = {
    "engine": "piper",          # piper | kokoro | command | http | module:Class | file.py:Class
    "speed": 1.1,
    "piper_voice": "",          # .onnx path; empty = first downloaded
    "kokoro_model": "kokoro-v1.0.int8.onnx",
    "kokoro_voice": "af_heart",
    "kokoro_threads": 4,
    "command": "",              # text on stdin, WAV on stdout; {speed} and {wpm} expand
    "http_url": "",             # OpenAI-compatible /v1/audio/speech URL
    "http_model": "tts-1",
    "http_voice": "alloy",
    "http_key_env": "OPENAI_API_KEY",
    "quiet": False,             # no auto-open or speech; hotkey reads still work
    "auto_speak": True,         # read agents' final replies
    "auto_speak_off": [],       # muted agents, e.g. ["codex"]
    "fetch_icons": True,        # download agents' logos on first use
    "mode": "full",             # full | compact | pill
    "pill_autohide": 8,         # seconds after finishing before the pill hides; 0 = never
    "positions": {},            # {mode: [x, y]}
    "audio_preroll": 0.5,       # seconds of silence while the audio device wakes
    "audio_keepalive": 60,      # seconds to keep the audio device open after a read
    "paths": "short",           # skip rules, see text.DEFAULT_RULES
    "skip_code": True,
    "skip_tables": False,
    "skip_hashes": True,
    "skip_emoji": True,
    "skip_patterns": [],
}
# fmt: on


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG.read_text()))
    except (OSError, ValueError):
        pass
    if os.environ.get("READALONG_ENGINE"):
        cfg["engine"] = os.environ["READALONG_ENGINE"]
    return cfg


def save_config(**changes) -> dict:
    cfg = load_config()
    cfg.update(changes)
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({k: cfg[k] for k in cfg if k in DEFAULTS}, indent=2))
    return cfg
