"""CLI: gets text and sends it to the daemon. No Qt or TTS imports, so hotkeys respond instantly."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time

from .config import LOG, RUNTIME, SOCK, WINDOWS

STATE = str(RUNTIME / "readalong.state")

USAGE = """readalong: read any text on screen aloud, with live word highlighting

Read
  read                    new selection, else new clipboard copy, else OCR a region
  clip | ocr | -          clipboard / drag a screen region / stdin

Control
  pause | stop | next | prev | faster | slower | collapse | quit
  quiet [on|off]          toggle quiet mode: nothing opens or speaks by itself
  mode [full|compact|pill]  panel size; collapse cycles through them
  skip                    finish this message now and go to the next queued one

Agents and scripts
  say [--wait] [--now] [--source NAME] [--file F] [TEXT]
                          queue TEXT (or stdin); --wait blocks until spoken, --now interrupts
  status [--json]         daemon, voice, quiet mode, hooks… (JSON when piped)
  wait                    block until the current read finishes
  auto on|off [AGENT]     auto-speak agent replies (claude, codex, opencode, agy)
  hook AGENT              entry point the agents' hooks call

Voices and settings
  engine [NAME]           piper | kokoro | command | http | module:Class | file.py:Class
  voice [ID]              Kokoro voice, e.g. af_heart, am_michael, bf_emma
  config [KEY [VALUE]]    show or change a setting
  download piper [VOICE]  fetch a Piper voice (default en_US-lessac-medium)
  download kokoro         fetch Kokoro int8 + voices

Setup
  setup hooks [AGENT...] [--remove]   speak Claude Code / Codex / opencode / agy replies
  setup hotkeys [--remove]            global shortcuts on KDE and Windows; elsewhere, the commands to bind
  setup icons [--remove]              download the agents' official logos (also automatic on first use)

Debug
  snap FILE.png           save an image of the panel
  record DIR [SEC] [FPS]  save frames of the panel (for docs)

Examples
  readalong say "Done."
  readalong say --file NOTES.md
  readalong say --wait --source CI "Deploy finished. All checks passed."
  git log -1 --format=%s | readalong say      # pipe short output, not whole logs
"""


def _run(cmd: list[str], data: bytes | None = None) -> str:
    try:
        r = subprocess.run(cmd, input=data, capture_output=True, timeout=30)
        return r.stdout.decode(errors="replace")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""


def _win_clipboard() -> str:
    import ctypes

    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.GetClipboardData.restype = k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not u32.OpenClipboard(None):
        return ""
    try:
        h = u32.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return ""
        p = k32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def get_clipboard() -> str:
    if WINDOWS:
        return _win_clipboard()
    if os.environ.get("WAYLAND_DISPLAY"):
        return _run(["wl-paste", "--no-newline"])
    return _run(["xclip", "-o", "-selection", "clipboard"])


def get_fresh() -> str:
    """Whichever of selection and clipboard is new, else OCR. (Mouse-grabbing TUIs copy but don't select.)"""
    if WINDOWS:  # no selection or OCR there
        return get_clipboard()
    import hashlib

    h = lambda t: hashlib.sha1(t.encode()).hexdigest()
    sel, clip = get_selection(), get_clipboard()
    try:
        with open(STATE) as f:
            last = json.load(f)
    except (OSError, ValueError):
        last = {}
    with open(STATE, "w") as f:
        json.dump({"sel": h(sel), "clip": h(clip)}, f)
    if sel.strip() and h(sel) != last.get("sel"):
        return sel
    if clip.strip() and h(clip) != last.get("clip"):
        return clip
    notify("Nothing new selected. Drag a box to OCR.")
    return get_ocr()


def get_selection() -> str:
    if WINDOWS:
        return ""  # no primary selection on Windows
    if os.environ.get("WAYLAND_DISPLAY"):
        return _run(["wl-paste", "--primary", "--no-newline"])
    return _run(["xclip", "-o", "-selection", "primary"])


def _capture_region() -> bytes:
    """Let the user drag a region; return it as PNG bytes (b"" if cancelled)."""
    if "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        # KWin lacks the capture protocol grim needs
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "region.png")
            subprocess.run(["spectacle", "-b", "-n", "-r", "-o", out], capture_output=True, timeout=120)
            return open(out, "rb").read() if os.path.exists(out) else b""
    if os.environ.get("WAYLAND_DISPLAY"):
        geom = _run(["slurp"]).strip()
        return subprocess.run(["grim", "-g", geom, "-"], capture_output=True).stdout if geom else b""
    return subprocess.run(["maim", "-s"], capture_output=True).stdout  # X11


def get_ocr() -> str:
    if WINDOWS:
        print("readalong: OCR is Linux-only", file=sys.stderr)
        return ""
    try:
        png = _capture_region()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    # psm 6: one block of text
    return _run(["tesseract", "-", "-", "--psm", "6", "-l", "eng"], png) if png else ""


def _exchange(data: bytes) -> bytes:
    """One request/response over the daemon's local endpoint."""
    if WINDOWS:
        with open(SOCK, "r+b", buffering=0) as pipe:  # named pipe served by QLocalServer
            pipe.write(data)
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = pipe.read(4096)
                if not chunk:
                    break
                buf += chunk
            return buf
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(SOCK)
        s.sendall(data)
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
        return buf


def _spawn_daemon():
    flags = {"creationflags": 0x00000008 | 0x00000200} if WINDOWS else {"start_new_session": True}
    exe = sys.executable
    if WINDOWS and exe.endswith("python.exe"):
        exe = exe[:-10] + "pythonw.exe"  # no console window
    with open(LOG, "ab") as log:
        subprocess.Popen([exe, "-m", "readalong", "daemon"], stdout=log, stderr=log, stdin=subprocess.DEVNULL, **flags)


def send(msg: dict, autostart: bool = True) -> dict | None:
    """Send one JSON line; return the reply, or None if the daemon is unreachable."""
    data = json.dumps(msg).encode() + b"\n"
    for attempt in range(300):  # first start in a new home can take a while (font cache)
        try:
            return json.loads(_exchange(data) or b"{}")
        except TimeoutError:
            return {}
        except OSError:
            if not autostart:
                return None
            if attempt == 0:
                _spawn_daemon()
            time.sleep(0.1)
        except ValueError:
            return {}
    print("readalong: daemon did not start, see " + LOG, file=sys.stderr)
    return None


def wait_done(rid: int | None = None) -> int:
    """Block until read `rid` (default: the current one) is finished or dropped."""
    while True:
        st = send({"cmd": "status"}, autostart=False)
        if not st:
            return 1
        if rid is None:
            rid = st.get("id")
        busy = st.get("state") in ("reading", "paused", "loading") and st.get("id") == rid
        if not busy and rid not in st.get("queued", []):
            return 0
        time.sleep(0.3)


def _stdin_text(timeout: float = 1.0) -> str:
    """Piped stdin, without hanging on an open but empty one (common for agents)."""
    import select

    if sys.stdin.isatty():
        return ""
    ready, _, _ = select.select([sys.stdin], [], [], timeout)
    return sys.stdin.read() if ready else ""


def say(args: list[str]) -> int:
    """readalong say [--wait] [--now] [--source NAME] [--file F] [TEXT]. Queues unless --now."""
    flags = {a for a in args if a in ("--wait", "--now")}
    args = [a for a in args if a not in flags]
    source = None
    if "--source" in args:
        i = args.index("--source")
        source = args[i + 1] if i + 1 < len(args) else None
        del args[i : i + 2]
    if "--file" in args:
        i = args.index("--file")
        with open(args[i + 1], encoding="utf-8") as f:
            text = f.read()
    else:
        text = " ".join(args) if args else _stdin_text()
    if not text.strip():
        print("readalong say: no text (pass it as arguments, --file, or stdin)", file=sys.stderr)
        return 2
    src = {"agent": "cli", "label": source or "CLI", "project": os.path.basename(os.getcwd())}
    r = send({"cmd": "read", "text": text, "queue": "--now" not in flags, "source": src})
    if r is None:
        return 1
    if r.get("quiet"):
        print("readalong: quiet mode is on, not speaking", file=sys.stderr)
        return 0
    return wait_done(r.get("read_id")) if "--wait" in flags else 0


def print_status(st: dict | None) -> None:
    """Overview, styled like `gh auth status`."""
    from pathlib import Path

    from . import __version__
    from .config import DATA, find_model_dir, load_config

    cfg = load_config()
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    paint = lambda code, t: f"\033[{code}m{t}\033[0m" if color else t  # noqa: E731
    mark = {"ok": paint("32", "✓"), "bad": paint("31", "X"), "warn": paint("33", "!"), "info": paint("2", "-")}
    names = {"claude": "Claude Code", "codex": "Codex", "opencode": "opencode", "agy": "Antigravity"}

    def row(kind: str, key: str, value: str, fix: str = "") -> None:
        print(f"  {mark[kind]} {key:8} {value}" + (paint("2", f"  → {fix}") if fix else ""))

    print(paint("1", f"Readalong {__version__}"))
    if st:
        if st.get("version") == __version__:
            row("ok", "Daemon", "Running")
        else:  # not restarted since an update
            row("warn", "Daemon", "Running an old version", "readalong quit")
        speech = {
            "reading": "Reading",
            "paused": "Paused",
            "done": "Done",
            "idle": "Idle",
            "loading": "Loading voice",
            "error": "Error",
        }.get(st["state"], st["state"].capitalize())
        if st["state"] in ("reading", "paused"):
            speech += f" · Sentence {st['sentence']}/{st['total']}"
        if st["queued"]:
            speech += f" · {len(st['queued'])} queued"
        row("warn" if st["state"] == "paused" else "info", "Speech", speech)
        if st["error"]:
            row("bad", "Voice", st["error"][:60])
        else:
            row("ok" if st["engine"] else "info", "Voice", f"{st['engine'] or 'Loading'} · {cfg['speed']:.1f}x")
    else:
        row("info", "Daemon", "Stopped", "Starts on first read")
        row("info", "Voice", f"{cfg['engine'].capitalize()} · {cfg['speed']:.1f}x")
    models = [k.capitalize() for k, pat in (("piper", "*.onnx"), ("kokoro", "voices-*.bin")) if find_model_dir(k, pat)]
    row("ok", "Models", ", ".join(models)) if models else row("bad", "Models", "None", "readalong download piper")
    row("warn", "Quiet", "On", "readalong quiet off") if cfg["quiet"] else row("info", "Quiet", "Off")

    print()
    print(paint("1", "Agents"))
    home = Path.home()
    hooks = {
        "claude": home / ".claude/settings.json",
        "codex": home / ".codex/config.toml",
        "opencode": home / ".config/opencode/plugins/readalong.js",
        "agy": home / ".gemini/config/hooks.json",
    }
    on, muted, missing = [], [], []
    for agent, f in hooks.items():
        if not f.parent.exists():
            continue
        if not (f.exists() and "readalong" in f.read_text(errors="replace")):
            missing.append(agent)
        elif agent in cfg["auto_speak_off"] or not cfg["auto_speak"]:
            muted.append(agent)
        else:
            on.append(agent)
    label = lambda agents: ", ".join(names[a] for a in agents)  # noqa: E731
    if on:
        row("ok", "On", label(on))
    if muted:
        row("warn", "Muted", label(muted), "readalong auto on " + " ".join(muted))
    if missing:
        row("bad", "Missing", label(missing), "readalong setup hooks " + " ".join(missing))
    if not (on or muted or missing):
        row("info", "None", "No supported agents installed")

    print()
    print(paint("1", "Desktop"))
    apps = home / ".local/share/applications"
    keys = len(list(apps.glob("readalong-*.desktop"))) if apps.exists() else 0
    row("ok", "Hotkeys", str(keys)) if keys else row("info", "Hotkeys", "None", "readalong setup hotkeys")
    logos = [names.get(f.stem, f.stem) for f in sorted((DATA / "icons").glob("*.png"))]
    row("ok" if logos else "info", "Logos", ", ".join(logos) or "On first use")


def notify(msg: str):
    if WINDOWS:
        print("readalong:", msg, file=sys.stderr)
        return
    _run(["notify-send", "-a", "readalong", "-t", "2000", msg])


def main():
    args = sys.argv[1:]
    cmd = args[0] if args else "read"
    if cmd in ("-V", "--version"):
        from . import __version__

        print(f"readalong {__version__}")
        return
    if cmd in ("-h", "--help", "help"):
        print(USAGE)
        return
    if cmd == "daemon":
        from .daemon import main as run

        run()
        return
    if cmd in ("engine", "voice"):
        from .config import load_config, save_config

        key = "engine" if cmd == "engine" else "kokoro_voice"
        if len(args) < 2:
            print(load_config()[key])
            return
        if cmd == "engine" and args[1] not in ("piper", "kokoro", "command", "http") and ":" not in args[1]:
            print("Engine: piper | kokoro | command | http | module:Class | /path/file.py:Class", file=sys.stderr)
            sys.exit(2)
        save_config(**{key: args[1]})
        send({"cmd": "reload"}, autostart=False)
        print(f"{key} = {args[1]}")
        return
    if cmd == "config":
        from .config import CONFIG, DEFAULTS, load_config, save_config

        cfg = load_config()
        if len(args) == 1:
            print(f"# {CONFIG}")
            print(json.dumps(cfg, indent=2))
        elif len(args) == 2:
            print(json.dumps(cfg.get(args[1])))
        else:
            key, raw = args[1], " ".join(args[2:])
            if key not in DEFAULTS:
                sys.exit(f"unknown key {key!r}; known: {', '.join(DEFAULTS)}")
            try:
                value = json.loads(raw)  # numbers, true/false, lists
            except ValueError:
                value = raw
            save_config(**{key: value})
            send({"cmd": "reload"}, autostart=False)
            print(f"{key} = {json.dumps(value)}")
        return
    if cmd == "setup":
        from . import setup

        what, rest = (args[1] if len(args) > 1 else ""), [a for a in args[2:] if a != "--remove"]
        remove = "--remove" in args
        if what == "hooks":
            setup.hooks(rest, remove)
        elif what == "hotkeys":
            setup.hotkeys(remove)
        elif what == "icons":
            setup.icons(remove)
        else:
            print(
                "usage: readalong setup hooks [claude codex opencode agy] [--remove]\n"
                "       readalong setup hotkeys [--remove]\n"
                "       readalong setup icons [--remove]"
            )
        return
    if cmd == "download":
        from .setup import download

        download(args[1] if len(args) > 1 else "piper", args[2] if len(args) > 2 else None)
        return
    if cmd == "hook":
        from .hooks import run

        sys.exit(run(args[1] if len(args) > 1 else "generic", args[2:]))
    if cmd == "auto":
        from .config import load_config, save_config

        cfg = load_config()
        if len(args) < 2:
            off = cfg["auto_speak_off"]
            print(("on" if cfg["auto_speak"] else "off") + (f" (muted: {', '.join(off)})" if off else ""))
            return
        on = args[1] == "on"
        if len(args) > 2:  # one agent, e.g. `auto off codex`
            off = set(cfg["auto_speak_off"])
            off.discard(args[2]) if on else off.add(args[2])
            save_config(auto_speak_off=sorted(off))
        else:
            save_config(auto_speak=on)
        print("auto-speak", args[1], *args[2:])
        return
    if cmd == "say":
        sys.exit(say(args[1:]))
    if cmd == "quiet":
        from .config import load_config, save_config

        on = {"on": True, "off": False}.get(args[1] if len(args) > 1 else "", not load_config().get("quiet"))
        save_config(quiet=on)
        if on:
            send({"cmd": "stop"}, autostart=False)
        notify("Quiet: nothing will open or speak by itself" if on else "Speaking again")
        print("quiet", "on" if on else "off")
        return
    if cmd == "status":
        st = send({"cmd": "status"}, autostart=False)
        if "--json" in args or not sys.stdout.isatty():
            print(json.dumps(st or {"state": "off"}))
        else:
            print_status(st)
        return
    if cmd == "wait":
        sys.exit(wait_done())
    if cmd == "mode":
        if len(args) < 2 or args[1] not in ("full", "compact", "pill"):
            from .config import load_config

            print(load_config()["mode"])
            return
        from .config import save_config

        save_config(mode=args[1])
        send({"cmd": "mode", "mode": args[1]}, autostart=False)
        return
    if cmd == "record":
        d = os.path.abspath(args[1] if len(args) > 1 else "frames")
        send(
            {
                "cmd": "record",
                "dir": d,
                "seconds": float(args[2]) if len(args) > 2 else 5,
                "fps": float(args[3]) if len(args) > 3 else 12,
            },
            autostart=False,
        )
        return
    if cmd == "snap":
        send({"cmd": "snap", "path": os.path.abspath(args[1] if len(args) > 1 else "readalong.png")}, autostart=False)
        return
    if cmd in ("stop", "pause", "quit", "collapse", "next", "prev", "faster", "slower", "skip"):
        send({"cmd": cmd}, autostart=False)
        return

    text = {"read": get_fresh, "clip": get_clipboard, "ocr": get_ocr, "-": _stdin_text}.get(
        cmd, lambda: " ".join(args)
    )()
    if not text.strip():
        notify("Nothing copied" if WINDOWS else "Nothing selected")
        return
    agent = {"read": "clipboard" if WINDOWS else "selection", "clip": "clipboard", "ocr": "ocr"}.get(cmd, "cli")
    send({"cmd": "read", "text": text, "source": {"agent": agent}, "explicit": True})


if __name__ == "__main__":
    main()
