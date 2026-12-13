"""KDE: Wayland apps can't place or locate their own windows, so a resident KWin script places
the panel, keeps it from taking focus and reports where it's dragged. A window rule keeps it above."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile

KDE = "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
BUS_NAME, BUS_PATH, BUS_IFACE = "io.github.readalong", "/Panel", "io.github.readalong.Panel"

_PANEL_JS = """
const SAVED = %(saved)s;  // {mode: [x, y]}
const SIZE = %(sizes)s;   // {mode: [w, h]}
const isPanel = (w) => w && w.resourceClass === "readalong";
const mode = (w) => { const m = w.caption.split(" · ")[1]; return SIZE[m] ? m : "full"; };  // set by the daemon

function fits(x, y, wd, ht) {
  const v = workspace.virtualScreenGeometry;
  return x >= v.x && y >= v.y && x + wd <= v.x + v.width && y + ht <= v.y + v.height;
}
function place(w, m) {
  const [wd, ht] = SIZE[m], p = SAVED[m];
  let x, y;
  if (p && fits(p[0], p[1], wd, ht)) {
    [x, y] = p;
  } else {
    const a = workspace.clientArea(KWin.MaximizeArea, workspace.activeScreen, workspace.currentDesktop);
    x = a.x + a.width - wd - 16;
    y = a.y + a.height - ht - 16;
  }
  w.frameGeometry = {x: Math.round(x), y: Math.round(y), width: wd, height: ht};
}
function adopt(w) {
  w.onAllDesktops = true; w.keepAbove = true;
  w.skipTaskbar = true; w.skipSwitcher = true; w.skipPager = true;
  // Placed only when it appears or the mode changes, never on geometry changes, so a drag
  // (even across monitors with different scaling) never snaps or resizes it.
  place(w, mode(w));
  w.captionChanged.connect(function () { place(w, mode(w)); });
  w.frameGeometryChanged.connect(function () {  // restore the mode's size; never move it
    const g = w.frameGeometry, [wd, ht] = SIZE[mode(w)];
    if (g.width !== wd || g.height !== ht) w.frameGeometry = {x: g.x, y: g.y, width: wd, height: ht};
  });
  w.interactiveMoveResizeFinished.connect(function () {
    const g = w.frameGeometry, m = mode(w);
    SAVED[m] = [Math.round(g.x), Math.round(g.y)];
    callDBus("%(bus)s", "%(path)s", "%(iface)s", "remember", m + ":" + SAVED[m][0] + ":" + SAVED[m][1]);
  });
}

// When the panel appears, focus goes back; a later click still focuses it.
let lastOther = workspace.activeWindow && !isPanel(workspace.activeWindow) ? workspace.activeWindow : null;
let shownAt = 0;
function giveBack() {
  if (lastOther && !lastOther.deleted && !lastOther.minimized) workspace.activeWindow = lastOther;
}
workspace.windowActivated.connect(function (w) {
  if (!w) return;
  if (!isPanel(w)) { lastOther = w; return; }
  if (Date.now() - shownAt < 1000) giveBack();
});
workspace.windowAdded.connect(function (w) {
  if (!isPanel(w)) return;
  shownAt = Date.now();
  adopt(w);
  if (workspace.activeWindow === w) giveBack();  // KWin may activate before announcing the window
});
for (const w of workspace.windowList()) if (isPanel(w)) adopt(w);
"""


def load_panel_script(saved: dict, sizes: dict) -> None:
    """(Re)load the resident panel script."""
    if not KDE:
        return
    js = _PANEL_JS % {
        "saved": json.dumps(saved or {}),
        "sizes": json.dumps(sizes),
        "bus": BUS_NAME,
        "path": BUS_PATH,
        "iface": BUS_IFACE,
    }
    fd, path = tempfile.mkstemp(suffix=".js", prefix="readalong-")
    with os.fdopen(fd, "w") as f:
        f.write(js)
    q = ["qdbus6", "org.kde.KWin", "/Scripting"]
    try:
        for old in ("readalong-panel", "readalong-focus"):
            subprocess.run(q + ["org.kde.kwin.Scripting.unloadScript", old], capture_output=True, timeout=2)
        sid = subprocess.run(
            q + ["org.kde.kwin.Scripting.loadScript", path, "readalong-panel"],
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout.strip()
        if sid.lstrip("-").isdigit() and int(sid) >= 0:
            subprocess.run(
                ["qdbus6", "org.kde.KWin", f"/Scripting/Script{sid}", "org.kde.kwin.Script.run"],
                capture_output=True,
                timeout=2,
            )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    finally:
        os.unlink(path)


RULE = "readalong-panel"
RULE_KEYS = {  # KWin window rule; "2" = Force
    "Description": "readalong panel",
    "wmclass": "readalong",
    "wmclassmatch": "1",
    "types": "1",
    "above": "true",
    "aboverule": "2",
    "skiptaskbar": "true",
    "skiptaskbarrule": "2",
    "skipswitcher": "true",
    "skipswitcherrule": "2",
    "skippager": "true",
    "skippagerrule": "2",
}


def _kcfg(*args: str) -> str:
    return subprocess.run(list(args), capture_output=True, text=True, timeout=3).stdout.strip()


def ensure_rule(remove: bool = False) -> None:
    """Add or remove the panel's rule in ~/.config/kwinrulesrc (keep above, skip taskbar)."""
    if not KDE:
        return
    try:
        rules = [
            r
            for r in _kcfg("kreadconfig6", "--file", "kwinrulesrc", "--group", "General", "--key", "rules").split(",")
            if r
        ]
        have = _kcfg("kreadconfig6", "--file", "kwinrulesrc", "--group", RULE, "--key", "wmclass")
        if not remove and have == RULE_KEYS["wmclass"]:
            return
        rules = [r for r in rules if r != RULE] + ([] if remove else [RULE])
        for k, v in RULE_KEYS.items():
            _kcfg(
                "kwriteconfig6",
                "--file",
                "kwinrulesrc",
                "--group",
                RULE,
                "--key",
                k,
                *(["--delete"] if remove else [v]),
            )
        _kcfg("kwriteconfig6", "--file", "kwinrulesrc", "--group", "General", "--key", "rules", ",".join(rules))
        _kcfg("kwriteconfig6", "--file", "kwinrulesrc", "--group", "General", "--key", "count", str(len(rules)))
        # Plasma 5 reads "rules"/"count", Plasma 6 "Order"
        order = [
            r
            for r in _kcfg("kreadconfig6", "--file", "kwinrulesrc", "--group", "General", "--key", "Order").split(",")
            if r
        ]
        order = [r for r in order if r != RULE] + ([] if remove else [RULE])
        _kcfg("kwriteconfig6", "--file", "kwinrulesrc", "--group", "General", "--key", "Order", ",".join(order))
        _kcfg("qdbus6", "org.kde.KWin", "/KWin", "reconfigure")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
