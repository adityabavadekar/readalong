"""`setup` and `download`. Safe to re-run; --remove undoes."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from .config import DATA, WINDOWS

HOME = Path.home()


def _ours(cmd: str) -> bool:
    """A readalong hook command, quoted or not."""
    return bool(re.search(r"readalong\W*\s+hook\b", cmd or ""))


def bin_path() -> str:
    exe = shutil.which("readalong")
    return exe or str(Path(sys.argv[0]).resolve())


def _claude(remove: bool) -> str:
    f = HOME / ".claude/settings.json"
    if not f.parent.exists():
        return "not installed"
    cfg = json.loads(f.read_text()) if f.exists() else {}
    stop = cfg.setdefault("hooks", {}).setdefault("Stop", [])
    for group in stop:
        group["hooks"] = [h for h in group.get("hooks", []) if not _ours(h.get("command", ""))]
    stop[:] = [g for g in stop if g.get("hooks")]
    if not remove:
        stop.append(
            {"hooks": [{"type": "command", "command": f"{shlex.quote(bin_path())} hook claude", "timeout": 10}]}
        )
    if not stop:
        cfg["hooks"].pop("Stop")
    f.write_text(json.dumps(cfg, indent=2) + "\n")
    return "removed" if remove else "Stop hook in ~/.claude/settings.json"


def _codex(remove: bool) -> str:
    f = HOME / ".codex/config.toml"
    if not f.parent.exists():
        return "not installed"
    text = f.read_text() if f.exists() else ""
    lines = [ln for ln in text.splitlines() if not (ln.startswith("notify") and "readalong" in ln)]
    if not remove:
        if any(ln.startswith("notify") for ln in lines):
            return "skipped: ~/.codex/config.toml already has a notify program"
        # top-level keys go before the first [table]
        idx = next((i for i, ln in enumerate(lines) if ln.startswith("[")), len(lines))
        lines.insert(idx, f'notify = ["{bin_path()}", "hook", "codex"]')
    f.write_text("\n".join(lines) + "\n")
    return "removed" if remove else "notify in ~/.codex/config.toml"


def _opencode(remove: bool) -> str:
    d = HOME / ".config/opencode"
    if not d.exists():
        return "not installed"
    f = d / "plugins/readalong.js"
    if remove:
        f.unlink(missing_ok=True)
        return "removed"
    f.parent.mkdir(exist_ok=True)
    src = (Path(__file__).parent / "integrations/opencode.js").read_text()
    f.write_text(src.replace("__READALONG_BIN__", bin_path().replace("\\", "\\\\")))
    return "plugin ~/.config/opencode/plugins/readalong.js"


def _agy(remove: bool) -> str:
    d = HOME / ".gemini/config"
    if not (HOME / ".gemini").exists():
        return "not installed"
    d.mkdir(exist_ok=True)
    f = d / "hooks.json"
    cfg = json.loads(f.read_text()) if f.exists() else {}
    cfg.pop("readalong", None)
    if not remove:  # agy: named hook -> event -> handlers
        cfg["readalong"] = {
            "Stop": [{"type": "command", "command": f"{shlex.quote(bin_path())} hook agy", "timeout": 10}]
        }
    f.write_text(json.dumps(cfg, indent=2) + "\n")
    return "removed" if remove else "Stop hook in ~/.gemini/config/hooks.json"


AGENTS = {"claude": _claude, "codex": _codex, "opencode": _opencode, "agy": _agy}


def hooks(names: list[str], remove: bool) -> None:
    for name in names or AGENTS:
        try:
            print(f"{name:9} {AGENTS[name](remove)}")
        except Exception as e:  # noqa: BLE001
            print(f"{name:9} failed: {e}")


META, ALT = 0x10000000, 0x08000000
# fmt: off
HOTKEYS = {  # action: (Qt key, label, description)
    "read":     (0x41, "A",     "Read selection / new copy / OCR"),
    "pause":    (0x20, "Space", "Pause / resume"),
    "collapse": (0x43, "C",     "Switch size"),
    "quiet":    (0x4D, "M",     "Quiet mode on / off"),
    "stop":     (0x58, "X",     "Stop and hide"),
}
# fmt: on


def _accel(method: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "dbus-send",
            "--session",
            "--print-reply",
            "--dest=org.kde.kglobalaccel",
            "/kglobalaccel",
            f"org.kde.KGlobalAccel.{method}",
            *args,
        ],
        capture_output=True,
        text=True,
    )


def _owner(key: int) -> str:
    out = _accel("action", f"int32:{key}").stdout
    names = re.findall(r'string "([^"]*)"', out)
    return names[0] if names else ""


# Windows: Start Menu shortcuts carry the hotkeys, so nothing has to keep running.
# fmt: off
WINDOWS_HOTKEYS = {  # action: (key, description)
    "read":     ("A", "Read the clipboard"),
    "pause":    ("P", "Pause / resume"),
    "collapse": ("C", "Switch size"),
    "quiet":    ("M", "Quiet mode on / off"),
    "stop":     ("X", "Stop and hide"),
}
# fmt: on


def _windows_shortcuts_script(remove: bool) -> tuple[Path, str]:
    """PowerShell that creates or removes the Start Menu shortcuts."""
    folder = (
        Path(os.environ.get("APPDATA", HOME / "AppData/Roaming")) / "Microsoft/Windows/Start Menu/Programs/readalong"
    )
    if remove:
        return folder, f"Remove-Item -LiteralPath '{folder}' -Recurse -Force -ErrorAction SilentlyContinue"
    pyw = Path(sys.executable).with_name("pythonw.exe")  # no console window
    exe = pyw if pyw.exists() else Path(sys.executable)
    q = lambda v: str(v).replace("'", "''")  # noqa: E731
    lines = [
        f"Remove-Item -LiteralPath '{q(folder)}' -Recurse -Force -ErrorAction SilentlyContinue",
        f"New-Item -ItemType Directory -Force -Path '{q(folder)}' | Out-Null",
        "$w = New-Object -ComObject WScript.Shell",
    ]
    for action, (key, desc) in WINDOWS_HOTKEYS.items():
        lines += [
            f"$s = $w.CreateShortcut('{q(folder / f'readalong {action}.lnk')}')",
            f"$s.TargetPath = '{q(exe)}'",
            f"$s.Arguments = '-m readalong {action}'",
            f"$s.Hotkey = 'CTRL+ALT+{key}'",
            f"$s.Description = 'readalong: {q(desc)}'",
            "$s.WindowStyle = 7",
            "$s.Save()",
        ]
    return folder, "\n".join(lines)


def _windows_hotkeys(remove: bool) -> None:
    folder, script = _windows_shortcuts_script(remove)
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True
    )
    if r.returncode:
        print("Could not create the shortcuts:", r.stderr.strip()[:300])
        return
    if remove:
        print("Removed the readalong hotkeys.")
        return
    for key, desc in WINDOWS_HOTKEYS.values():
        print(f"  Ctrl+Alt+{key}   {desc}")
    print(f"Shortcuts in {folder}.")
    print("Windows activates new hotkeys after you sign out and back in (or restart Explorer).")


def hotkeys(remove: bool) -> None:
    if WINDOWS:
        _windows_hotkeys(remove)
        return
    if "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        print(
            "Global hotkeys are set up automatically on KDE Plasma and Windows.\n"
            "Elsewhere, bind these commands in your desktop's shortcut settings:"
        )
        for action, (_, _label, desc) in HOTKEYS.items():
            print(f"  {bin_path()} {action:9} # {desc}")
        return
    from .kwin import ensure_rule

    ensure_rule(remove=remove)
    apps = HOME / ".local/share/applications"
    apps.mkdir(parents=True, exist_ok=True)
    for old in apps.glob("readalong-*.desktop"):  # drop hotkeys no longer installed
        if remove or old.stem.removeprefix("readalong-") not in HOTKEYS:
            _accel("unregister", f"string:{old.name}", "string:_launch")
            old.unlink(missing_ok=True)
    for action, (key, label, desc) in HOTKEYS.items():
        comp = f"readalong-{action}.desktop"
        ident = f"array:string:{comp},_launch,readalong: {desc},{desc}"
        if remove:
            _accel("unregister", f"string:{comp}", "string:_launch")
            (apps / comp).unlink(missing_ok=True)
            continue
        owner = _owner(META | ALT | key)
        if owner and owner != comp:
            print(f"  Meta+Alt+{label:<6} skipped: already used by {owner}")
            continue
        (apps / comp).write_text(
            f"[Desktop Entry]\nType=Application\nName=readalong: {desc}\nExec={bin_path()} {action}\n"
            "Icon=audio-speakers\nNoDisplay=true\nStartupNotify=false\nX-KDE-GlobalAccel-CommandShortcut=true\n"
        )
        _accel("doRegister", ident)
        _accel("setShortcut", ident, f"array:int32:{META | ALT | key}", "uint32:6")  # SetPresent | NoAutoloading
        print(f"  Meta+Alt+{label:<6} {desc}")
    subprocess.run(["kbuildsycoca6"], capture_output=True)


PIPER_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{loc}/{name}/{q}/{voice}"
KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/{f}"


def _fetch(url: str, dest: Path, force: bool = False, quiet: bool = False) -> None:
    if dest.exists() and not force:
        print(f"  have {dest}")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    if not quiet:
        print(f"  get  {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "readalong"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    tmp.rename(dest)


def download(kind: str, name: str | None) -> None:
    if kind == "piper":
        voice = name or "en_US-lessac-medium"
        m = re.fullmatch(r"(([a-z]{2,3})_[A-Z]{2})-(.+)-(x_low|low|medium|high)", voice)
        if not m:
            sys.exit("Piper voice names look like en_US-lessac-medium (see https://rhasspy.github.io/piper-samples)")
        loc, lang, vname, q = m.groups()
        for ext in (".onnx", ".onnx.json"):
            _fetch(
                PIPER_URL.format(lang=lang, loc=loc, name=vname, q=q, voice=voice + ext),
                DATA / "models/piper" / (voice + ext),
            )
    elif kind == "kokoro":
        for f in (name or "kokoro-v1.0.int8.onnx", "voices-v1.0.bin"):
            _fetch(KOKORO_URL.format(f=f), DATA / "models/kokoro" / f)
    else:
        sys.exit("usage: readalong download piper [voice] | kokoro [model-file]")


# Logos aren't bundled (trademarks): vendor site first, then the app's installed icon.
ICON_SOURCES = {
    "claude": [
        "https://claude.ai/apple-touch-icon.png",
        "/usr/share/icons/hicolor/256x256/apps/claude-desktop.png",
        "/usr/lib/claude-desktop/resources/ion-dist/images/claude_app_icon.png",
    ],
    "agy": [
        "https://antigravity.google/apple-touch-icon.png",
        "/opt/Antigravity/resources/app/out/vs/workbench/contrib/antigravityCustomAppIcon/browser/media/antigravity/antigravity.png",
        "/usr/share/pixmaps/antigravity.png",
    ],
    "codex": [
        "https://learn.chatgpt.com/assets/OpenAI-black-monoblossom.svg",
        "https://openai.com/apple-touch-icon.png",
    ],
    "opencode": ["https://opencode.ai/apple-touch-icon.png"],
}


def _svg_to_png(svg: Path, dest: Path, size: int = 256) -> None:
    """Dark SVG logo on a white square."""
    from PySide6.QtCore import QByteArray, QRectF
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(QColor("#FFFFFF"))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(svg.read_bytes())).render(p, QRectF(0, 0, size, size))
    p.end()
    img.save(str(dest))


def _autocrop(path: Path) -> None:
    """Trim transparent margins so logos fill their badge evenly."""
    from PySide6.QtGui import QImage

    img = QImage(str(path)).convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    xs, ys = [], []
    step = max(1, min(w, h) // 256)
    for y in range(0, h, step):
        for x in range(0, w, step):
            if img.pixelColor(x, y).alpha() > 8:
                xs.append(x)
                ys.append(y)
    if not xs:
        return
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    side = max(x1 - x0, y1 - y0) + 1  # keep it square, centred
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    img.copy(cx - side // 2, cy - side // 2, side, side).save(str(path))


def _qt() -> None:
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication(["readalong", "-platform", "offscreen"])


def install_icon(agent: str) -> str:
    """Fetch or copy the first available logo; returns its source."""
    import glob

    from PySide6.QtGui import QImage

    out = DATA / "icons"
    out.mkdir(parents=True, exist_ok=True)
    dest = out / f"{agent}.png"
    for src in ICON_SOURCES.get(agent, []):
        try:
            if src.startswith("https://") and src.endswith(".svg"):
                tmp = out / f".{agent}.svg"
                _fetch(src, tmp, force=True, quiet=True)
                _svg_to_png(tmp, dest)
                tmp.unlink(missing_ok=True)
                if QImage(str(dest)).isNull():
                    continue
                return src
            if src.startswith("https://"):
                tmp = out / f".{agent}.download"
                _fetch(src, tmp, force=True, quiet=True)
                if QImage(str(tmp)).isNull():  # an error page, not an image
                    tmp.unlink(missing_ok=True)
                    continue
                tmp.replace(dest)
            else:
                hits = sorted(glob.glob(os.path.expanduser(src)))
                if not hits:
                    continue
                shutil.copyfile(hits[-1], dest)
            _autocrop(dest)
            return src
        except Exception:  # noqa: BLE001
            continue
    return ""


def icons(remove: bool) -> None:
    out = DATA / "icons"
    if not remove:
        _qt()
    for agent in ICON_SOURCES:
        for ext in ("png", "svg"):
            (out / f"{agent}.{ext}").unlink(missing_ok=True)
        (out / f".{agent}.miss").unlink(missing_ok=True)
        if not remove:
            print(f"  {agent:9} {install_icon(agent) or 'not found: keeps the generated badge'}")
    if remove:
        print("Official logos removed; the generated badges are used.")
    else:
        print(f"Icons in {out}. Drop your own <agent>.png/.svg there to override.")
