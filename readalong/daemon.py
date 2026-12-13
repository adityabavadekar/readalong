"""Daemon: keeps the voice loaded, serves the CLI, shows the reader panel."""

from __future__ import annotations

import html
import json
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import ClassInfo, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Slot
from PySide6.QtDBus import QDBusConnection
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPixmap,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .config import DATA, LOCK, SOCK, WINDOWS, load_config, save_config
from .engine import Engine
from .text import clean, segment

KWIN = not WINDOWS and "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()

# Material 3 dark scheme (baseline tokens)
M3 = {
    "surface": "#141218",
    "surface_c": "#211F26",
    "surface_c_high": "#2B2930",
    "surface_c_highest": "#36343B",
    "on_surface": "#E6E0E9",
    "on_surface_var": "#CAC4D0",
    "outline_var": "#49454F",
    "outline": "#938F99",
    "primary": "#D0BCFF",
    "on_primary": "#381E72",
    "primary_c": "#4F378B",
    "on_primary_c": "#EADDFF",
    "secondary_c": "#4A4458",
    "on_secondary_c": "#E8DEF8",
    "error": "#F2B8B5",
}
ICON_FONT = "Readalong Symbols"  # see fonts/NOTICE
_fonts_loaded = False


def load_fonts() -> None:
    """Register the bundled icon font."""
    global _fonts_loaded
    if not _fonts_loaded:
        QFontDatabase.addApplicationFont(str(Path(__file__).parent / "fonts" / "icons.ttf"))
        if "Inter" not in QFontDatabase.families():
            QFont.insertSubstitutions("Inter", ["Segoe UI", "Noto Sans", "DejaVu Sans", "Sans Serif"])
        _fonts_loaded = True


# Material Symbols codepoints
I = {
    "play": "\ue037",
    "pause": "\ue034",
    "prev": "\ue045",
    "next": "\ue044",
    "close": "\ue5cd",
    "minus": "\ue15b",
    "plus": "\ue145",
    "collapse": "\uf1cf",
    "expand": "\uf1ce",
    "drag": "\ue945",
    "voice": "\ue91f",
    "restart": "\ue5dc",
    "skip": "\ue5dd",
    "pill": "\ue931",
    "folder": "\ue2c7",
    "replay": "\ue042",
}

# Read sources: label, badge colour, glyph. <DATA>/icons/<agent>.png|svg overrides the badge.
# fmt: off
SOURCES = {
    "claude":    ("Claude Code", "#D97757", "\uf525"),   # asterisk
    "codex":     ("Codex",       "#10A37F", "\ueb8e"),   # terminal
    "opencode":  ("opencode",    "#3B3F46", "\ue86f"),   # code
    "agy":       ("Antigravity", "#4285F4", "\ueb9b"),   # rocket_launch
    "selection": ("Selection",   "#4A4458", "\ue244"),   # format_quote
    "clipboard": ("Clipboard",   "#4A4458", "\ue14f"),   # content_paste
    "ocr":       ("OCR",         "#4A4458", "\ue5fa"),   # document_scanner
    "cli":       ("CLI",         "#4A4458", "\ue91f"),   # record_voice_over
}
# fmt: on


_ICON_JOBS: set = set()


def fetch_icon_async(agent: str, done) -> None:
    """Download an agent's logo in the background on first use; retry a failure after a day."""
    import time

    from .setup import ICON_SOURCES, install_icon

    icons = DATA / "icons"
    miss = icons / f".{agent}.miss"
    if (
        agent not in ICON_SOURCES
        or agent in _ICON_JOBS
        or not load_config().get("fetch_icons", True)
        or any((icons / f"{agent}.{e}").exists() for e in ("png", "svg"))
        or (miss.exists() and time.time() - miss.stat().st_mtime < 86400)
    ):
        return
    _ICON_JOBS.add(agent)

    def job():
        try:
            src = install_icon(agent)
            if src:
                print(f"[readalong] logo for {agent} from {src}", flush=True)
                done(agent)
            else:
                icons.mkdir(parents=True, exist_ok=True)
                miss.touch()
        finally:
            _ICON_JOBS.discard(agent)

    threading.Thread(target=job, daemon=True).start()


def badge(agent: str, size: int = 26, radius: float = 7) -> QPixmap:
    for ext in ("svg", "png"):
        f = DATA / "icons" / f"{agent}.{ext}"
        if f.exists():  # rounded like the generated badges
            scr = QGuiApplication.primaryScreen()
            dpr = scr.devicePixelRatio() if scr else 2.0
            logo = QIcon(str(f)).pixmap(QSize(size, size), dpr)
            pm = QPixmap(int(size * dpr), int(size * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            tile = QPainterPath()
            tile.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
            p.setClipPath(tile)
            p.fillPath(tile, QColor(M3["surface_c_highest"]))  # behind transparent logos
            p.drawPixmap(QRectF(0, 0, size, size), logo, QRectF(logo.rect()))
            p.end()
            return pm
    _, color, glyph = SOURCES.get(agent, SOURCES["cli"])
    pm = QPixmap(size * 2, size * 2)  # 2x for HiDPI
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)
    f = QFont(ICON_FONT)
    f.setPixelSize(int(size * 0.68))
    p.setFont(f)
    p.setPen(QColor("#FFFFFF"))
    p.drawText(pm.rect().adjusted(0, 0, -size, -size), Qt.AlignCenter, glyph)
    p.end()
    return pm


class PillText(QWidget):
    """One line: the current word on a rounded highlight, with as much context as fits."""

    def __init__(self):
        super().__init__()
        f = QFont("Inter")
        f.setPixelSize(15)
        self.setFont(f)
        self.setMinimumWidth(1)
        self.words: list[str] = []
        self.cur = -1
        self.note = ""

    def set_words(self, words: list[str], cur: int, note: str = "") -> None:
        self.words, self.cur, self.note = words, cur, note
        self.update()

    def paintEvent(self, e):
        if not (0 <= self.cur < len(self.words)):
            if self.note:  # e.g. "Done"
                p = QPainter(self)
                p.setPen(QColor(M3["outline"]))
                p.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, self.note)
                p.end()
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bold = QFont(self.font())
        bold.setWeight(QFont.DemiBold)
        fm, bfm = QFontMetricsF(self.font()), QFontMetricsF(bold)
        pad, sp, ell = 6.0, fm.horizontalAdvance(" "), fm.horizontalAdvance("…")
        widths = [
            bfm.horizontalAdvance(w) + 2 * pad if k == self.cur else fm.horizontalAdvance(w)
            for k, w in enumerate(self.words)
        ]
        budget = self.width() - 2 * (ell + sp)
        a = b = self.cur
        used = widths[self.cur]
        grew = True
        while grew:  # two words after for each word before
            grew = False
            for k in (b + 1, b + 2, a - 1):
                if (k == a - 1 or k == b + 1) and 0 <= k < len(self.words) and used + sp + widths[k] <= budget:
                    used += sp + widths[k]
                    a, b = min(a, k), max(b, k)
                    grew = True
        h = self.height()
        base = (h + fm.ascent() - fm.descent()) / 2
        x = 0.0
        if a > 0:
            p.setPen(QColor(M3["outline"]))
            p.drawText(QPointF(x, base), "…")
            x += ell + sp
        for k in range(a, b + 1):
            if k == self.cur:
                box = QRectF(x, (h - bfm.height()) / 2 - 2, widths[k], bfm.height() + 4)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(M3["primary"]))
                p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
                p.setFont(bold)
                p.setPen(QColor(M3["on_primary"]))
                p.drawText(QPointF(x + pad, base), self.words[k])
                p.setFont(self.font())
            else:
                p.setPen(QColor(M3["on_surface"] if k < self.cur else M3["on_surface_var"]))
                p.drawText(QPointF(x, base), self.words[k])
            x += widths[k] + sp
        if b < len(self.words) - 1:
            p.setPen(QColor(M3["outline"]))
            p.drawText(QPointF(x, base), "…")
        p.end()


CSS = f"""
QWidget#panel {{ background: {M3["surface_c"]}; border: 1px solid {M3["outline_var"]}; border-radius: 20px; }}
QWidget#panel[pill="true"] {{ border-radius: 28px; }}
QWidget#card, QWidget#pill {{ background: transparent; }}
QPushButton#pillplay {{ font-size: 22px; color: {M3["on_primary_c"]}; background: {M3["primary_c"]};
                        border-radius: 16px; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; }}
QPushButton#pillplay:hover {{ background: #5D449A; }}
QPushButton#pillbtn {{ font-size: 20px; border-radius: 16px;
                       min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; }}
QProgressBar#thin {{ background: {M3["secondary_c"]}; min-height: 3px; max-height: 3px; border-radius: 1px; }}
QProgressBar#thin::chunk {{ background: {M3["primary"]}; border-radius: 1px; }}
QWidget#topbar, QWidget#bottombar {{ background: transparent; }}
QLabel {{ color: {M3["on_surface_var"]}; font-family: Inter; font-size: 12px; font-weight: 500; }}
QLabel#title {{ color: {M3["on_surface"]}; font-size: 14px; font-weight: 600; }}
QLabel#sub {{ color: {M3["outline"]}; font-size: 12px; font-weight: 500; }}
QLabel#subicon {{ font-family: "{ICON_FONT}"; font-size: 15px; color: {M3["outline"]}; }}
QLabel#icon {{ font-family: "{ICON_FONT}"; font-size: 20px; color: {M3["outline"]}; }}
QLabel#speed {{ color: {M3["on_surface"]}; font-size: 13px; font-weight: 600; min-width: 38px; }}
QLabel#line {{ color: {M3["on_surface_var"]}; font-size: 16px; font-weight: 400; }}
QTextEdit {{ background: {M3["surface"]}; border: none; border-radius: 12px; padding: 10px 12px;
             color: {M3["on_surface_var"]}; selection-background-color: {M3["primary_c"]}; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 6px 2px; }}
QScrollBar::handle:vertical {{ background: {M3["outline_var"]}; border-radius: 2px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QPushButton {{ font-family: "{ICON_FONT}"; font-size: 22px; color: {M3["on_surface_var"]};
               background: transparent; border: none; border-radius: 20px;
               min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px; }}
QPushButton:hover {{ background: rgba(230,224,233,0.08); color: {M3["on_surface"]}; }}
QPushButton:pressed {{ background: rgba(230,224,233,0.12); }}
QPushButton#fab {{ font-size: 30px; color: {M3["on_primary_c"]}; background: {M3["primary_c"]};
                   border-radius: 16px; min-width: 56px; max-width: 56px; min-height: 56px; max-height: 56px; }}
QPushButton#fab:hover {{ background: #5D449A; }}
QPushButton#fab:pressed {{ background: #6750A4; }}
QProgressBar {{ background: {M3["secondary_c"]}; border: none; border-radius: 2px;
                min-height: 4px; max-height: 4px; }}
QProgressBar::chunk {{ background: {M3["primary"]}; border-radius: 2px; }}
"""


class Reader(QWidget):
    MODES = ("full", "compact", "pill")
    SIZES = {"full": (780, 420), "compact": (300, 340), "pill": (440, 58)}

    def __init__(self, engine: Engine):
        load_fonts()
        flags = Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        super().__init__(None, flags | Qt.Tool if WINDOWS else flags)  # Tool: no taskbar button
        self.engine = engine
        self.sentences = []
        self._last = (-2, -2)
        self.mode = "full"
        self.queue: deque = deque()  # (id, raw text, source)
        self.source: dict = {}
        self._logo_dirty: str | None = None
        self._finished_at: float | None = None
        self._hide_after = 0.0
        self.cur_id = 0
        self._next_id = 0
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("readalong · full")
        self.setFixedSize(*self.SIZES["full"])  # fixed: neither content nor the compositor may resize it

        self.panel = panel = QWidget(self, objectName="panel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)
        panel_lay = QVBoxLayout(panel)
        panel_lay.setContentsMargins(0, 0, 0, 0)
        self.card = QWidget(objectName="card")  # full and compact
        panel_lay.addWidget(self.card)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(12, 8, 12, 12)
        lay.setSpacing(8)

        # top bar (drag to move)
        self.topbar = QWidget(objectName="topbar")
        tb = QHBoxLayout(self.topbar)
        tb.setContentsMargins(4, 0, 0, 0)
        tb.setSpacing(8)
        self.drag_icon = QLabel(I["drag"], objectName="icon")
        tb.addWidget(self.drag_icon)
        self.badge = QLabel()
        self.badge.setPixmap(badge("cli"))
        tb.addWidget(self.badge)
        self.title = QLabel("Readalong", objectName="title")
        tb.addWidget(self.title)
        # project and engine: matching icon + small label groups (hidden whole outside full mode)
        self.project_box, self.sub_icon, self.sub = self._meta(I["folder"])
        tb.addWidget(self.project_box)
        self.engine_box, _, self.chip = self._meta(I["voice"])
        tb.addWidget(self.engine_box)
        # full: status next to the buttons; compact: status next to the logo
        self.gap_before_status = QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.gap_after_status = QSpacerItem(0, 0, QSizePolicy.Fixed, QSizePolicy.Minimum)
        tb.addItem(self.gap_before_status)
        self.status = QLabel("Loading voice…")
        tb.addWidget(self.status)
        tb.addItem(self.gap_after_status)
        self.topbar_layout = tb
        self.to_pill_btn = self._btn(I["pill"], lambda: self.set_mode("pill"), "Pill")
        tb.addWidget(self.to_pill_btn)
        self.collapse_btn = self._btn(I["collapse"], self.toggle_collapse, "Compact (C)")
        tb.addWidget(self.collapse_btn)
        tb.addWidget(self._btn(I["close"], self.close_reader, "Close (Esc)"))
        lay.addWidget(self.topbar)

        self.progress = QProgressBar(textVisible=False, maximum=1000)
        lay.addWidget(self.progress)

        self.view = QTextEdit(readOnly=True)
        f = QFont("Inter")
        f.setPixelSize(17)
        self.view.setFont(f)
        self.view.viewport().setCursor(Qt.PointingHandCursor)
        self.view.mouseDoubleClickEvent = self._click  # double-click jumps to a sentence
        lay.addWidget(self.view, 1)

        self.line = QLabel(objectName="line", wordWrap=True, textFormat=Qt.RichText)
        self.line.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.line.setContentsMargins(6, 4, 6, 4)
        self.line.hide()
        lay.addWidget(self.line, 1)

        # bottom bar: speed and transport share one grid cell, so play stays exactly centred
        bottom = QWidget(objectName="bottombar")
        bb = QGridLayout(bottom)
        bb.setContentsMargins(0, 0, 0, 0)
        self.speed_box = QWidget()
        sp = QHBoxLayout(self.speed_box)
        sp.setContentsMargins(0, 0, 0, 0)
        sp.setSpacing(0)
        sp.addWidget(self._btn(I["minus"], lambda: self.rate(-0.1), "Slower (−)"))
        self.speed_lbl = QLabel("1.0×", objectName="speed", alignment=Qt.AlignCenter)
        sp.addWidget(self.speed_lbl)
        sp.addWidget(self._btn(I["plus"], lambda: self.rate(0.1), "Faster (+)"))
        bb.addWidget(self.speed_box, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)

        transport = QHBoxLayout()
        self.transport = transport
        transport.setSpacing(12)
        transport.addWidget(self._btn(I["restart"], lambda: self.jump(0), "Restart this message (Home)"))
        transport.addWidget(self._btn(I["prev"], self.prev, "Previous sentence (← / ↑)"))
        self.fab = self._btn(I["pause"], self.pause, "Play / Pause (Space)")
        self.fab.setObjectName("fab")
        transport.addWidget(self.fab)
        transport.addWidget(self._btn(I["next"], self.next, "Next sentence (→ / ↓)"))
        transport.addWidget(self._btn(I["skip"], self.skip, "Skip this message (End)"))
        bb.addLayout(transport, 0, 0, Qt.AlignCenter)
        lay.addWidget(bottom)

        # pill: [logo] words … [skip] [expand] [play]. Height 58 → end radius 29, so the 32 px
        # logo and play circles 13 px from each end are concentric with the rounded ends.
        self.pill = QWidget(objectName="pill")
        pv = QVBoxLayout(self.pill)
        pv.setContentsMargins(13, 0, 13, 0)
        pv.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.pill_badge = QLabel()
        self.pill_badge.setFixedSize(32, 32)
        row.addWidget(self.pill_badge)
        row.addSpacing(4)
        self.pill_text = PillText()
        row.addWidget(self.pill_text, 1)
        row.addSpacing(4)
        # skip becomes close once everything has been read
        self.pill_skip = self._btn(I["skip"], self._skip_or_close, "Skip this message (End)")
        self.pill_expand = self._btn(I["expand"], lambda: self.set_mode("compact"), "Expand (C)")
        for b in (self.pill_skip, self.pill_expand):
            b.setObjectName("pillbtn")
            row.addWidget(b)
        self.pill_play = self._btn(I["pause"], self.pause, "Play / Pause (Space)")
        self.pill_play.setObjectName("pillplay")
        row.addWidget(self.pill_play)
        pv.addSpacing(8)  # matches the progress bar below, so the row is centred
        pv.addStretch()
        pv.addLayout(row)
        pv.addStretch()
        self.pill_progress = QProgressBar(objectName="thin", textVisible=False, maximum=1000)
        bar = QHBoxLayout()
        bar.setContentsMargins(40, 0, 40, 5)  # between the two end circles
        bar.addWidget(self.pill_progress)
        pv.addLayout(bar)
        self.pill.hide()
        panel_lay.addWidget(self.pill)

        self.setStyleSheet(CSS)
        for key, fn in (
            ("Space", self.pause),
            ("Escape", self.close_reader),
            ("Left", self.prev),
            ("Right", self.next),
            ("Up", self.prev),
            ("Down", self.next),
            ("End", self.skip),
            ("Home", lambda: self.jump(0)),
            ("+", lambda: self.rate(0.1)),
            ("=", lambda: self.rate(0.1)),
            ("-", lambda: self.rate(-0.1)),
            ("C", self.toggle_collapse),
        ):
            QShortcut(QKeySequence(key), self, activated=fn)

        # Wayland ignores move(); startSystemMove() hands the drag to KWin.
        for w in (
            panel,
            self.topbar,
            self.title,
            self.status,
            self.chip,
            self.line,
            self.pill,
            self.pill_text,
            self.pill_badge,
        ):
            w.mousePressEvent = self._start_move
        for w in (self.topbar, self.line, self.pill_text):
            w.setCursor(Qt.SizeAllCursor)

        self._save_pos = QTimer(
            self, singleShot=True, interval=500, timeout=lambda: remember_position(self.mode, self.x(), self.y())
        )
        self.timer = QTimer(self, interval=30, timeout=self._tick)
        self.timer.start()
        cfg = load_config()
        mode = cfg.get("mode") or ("compact" if cfg.get("collapsed") else "full")  # "collapsed": older configs
        self.set_mode(mode if mode in self.MODES else "full", persist=False)

    @staticmethod
    def _meta(icon: str) -> tuple[QWidget, QLabel, QLabel]:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(4, 0, 0, 0)
        lay.setSpacing(3)
        ico, text = QLabel(icon, objectName="subicon"), QLabel("", objectName="sub")
        lay.addWidget(ico)
        lay.addWidget(text)
        return box, ico, text

    @staticmethod
    def _btn(icon: str, fn, tip: str = "") -> QPushButton:
        b = QPushButton(icon)
        b.setFocusPolicy(Qt.NoFocus)
        b.setCursor(Qt.PointingHandCursor)
        b.setToolTip(tip)
        b.clicked.connect(fn)
        return b

    def read(self, raw: str, queue: bool = False, source: dict | None = None) -> int:
        """Read now, interrupting, or after the queue if `queue`."""
        self._next_id += 1
        rid = self._next_id
        if queue and (self.engine.playing or self.queue):
            self.queue.append((rid, raw, source))
            return rid
        self.queue.clear()
        self._start(rid, raw, source)
        return rid

    def _set_source(self, src: dict | None):
        src = src or {}
        agent = src.get("agent") or "cli"
        label = src.get("label") or SOURCES.get(agent, (agent.title(),))[0]
        self.source = {"agent": agent, "label": label, **{k: v for k, v in src.items() if k not in ("agent", "label")}}
        self.badge.setPixmap(badge(agent))
        self.pill_badge.setPixmap(badge(agent, 32, radius=16))
        fetch_icon_async(agent, self._logo_ready)
        self.title.setText(label)
        project = src.get("project") or ""
        self.sub.setText(project)
        self.project_box.setVisible(bool(project) and self.mode == "full")
        tip = " · ".join(x for x in (label, project, src.get("session", "")[:12]) if x)
        for w in (self.badge, self.title, self.sub, self.sub_icon):
            w.setToolTip(tip)

    def _logo_ready(self, agent: str):
        self._logo_dirty = agent  # from the download thread; applied in _tick

    def _start(self, rid: int, raw: str, source: dict | None = None):
        self.cur_id = rid
        self._set_source(source)
        text = clean(raw, load_config())  # per message, so skip-rule changes apply at once
        if not text.strip():
            self.status.setText("Nothing to read")
            self._show()
            return
        self.sentences = segment(text)
        self.view.setPlainText(text)
        self._last = (-2, -2)
        self._show()
        self.engine.play(self.sentences, 0)

    def _start_move(self, e):
        if e.button() == Qt.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()

    def _show(self, reposition: bool = False):
        """Show at the saved spot for this mode, else bottom-right. On KDE, KWin places it."""
        if self.isVisible() and not reposition:
            return
        w, h = self.SIZES[self.mode]
        self.setFixedSize(w, h)
        if KWIN:
            self.show()  # no raise_(): on Wayland it takes focus
            return
        saved = (load_config().get("positions") or {}).get(self.mode)
        if saved and QGuiApplication.screenAt(QPoint(*saved)):
            self.move(*saved)
        else:
            g = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).availableGeometry()
            self.move(g.right() - w - 16, g.bottom() - h - 16)
        self.show()
        self.raise_()

    def moveEvent(self, e):
        """X11 / Windows: save the dragged position (KDE reports it via KWin)."""
        super().moveEvent(e)
        if not KWIN and self.isVisible():
            self._save_pos.start()

    def toggle_collapse(self):
        """Cycle full → compact → pill → full."""
        self.set_mode(self.MODES[(self.MODES.index(self.mode) + 1) % len(self.MODES)])

    def set_mode(self, mode: str, persist: bool = True):
        self.mode = mode
        if persist:
            save_config(mode=mode)
        self.setWindowTitle(f"readalong · {mode}")  # KWin places the panel by this
        pill, compact = mode == "pill", mode == "compact"
        self.card.setVisible(not pill)
        self.pill.setVisible(pill)
        self.panel.setProperty("pill", pill)
        self.panel.style().polish(self.panel)
        self.view.setVisible(mode == "full")
        self.line.setVisible(compact)
        for wdg in (self.engine_box, self.title, self.speed_box, self.drag_icon):
            wdg.setVisible(mode == "full")
        self.project_box.setVisible(mode == "full" and bool(self.sub.text()))
        self.to_pill_btn.setVisible(compact)
        grow, fixed = (QSizePolicy.Expanding, QSizePolicy.Minimum), (QSizePolicy.Fixed, QSizePolicy.Minimum)
        self.gap_before_status.changeSize(0, 0, *(fixed if compact else grow))
        self.gap_after_status.changeSize(0, 0, *(grow if compact else fixed))
        self.topbar_layout.invalidate()
        self.transport.setSpacing(6 if compact else 12)
        self.collapse_btn.setText(I["expand"] if compact else I["collapse"])
        self.collapse_btn.setToolTip("Full (C)" if compact else "Compact (C)")
        try:
            self.collapse_btn.clicked.disconnect()
        except RuntimeError:
            pass
        self.collapse_btn.clicked.connect(lambda: self.set_mode("full" if self.mode == "compact" else "compact"))
        self._last = (-2, -2)
        self.setFixedSize(*self.SIZES[mode])
        if self.isVisible():
            self._show(reposition=True)

    def pause(self):
        if not self.engine.playing and self.sentences:
            self.jump(0)  # finished: play starts over
            return
        self.engine.toggle_pause()

    def _skip_or_close(self):
        self.hide() if self._finished() else self.skip()

    def _finished(self) -> bool:
        return bool(self.sentences) and not self.engine.playing and not self.queue

    def skip(self):
        """Finish this message; the next queued one starts."""
        self.engine.stop()
        self.engine.cur_sentence = -1
        self._last = (-2, -2)

    def jump(self, i: int):
        if self.sentences:
            self._show()  # playback may restart after the panel was closed
            self.engine.play(self.sentences, max(0, min(i, len(self.sentences) - 1)))

    def prev(self):
        self.jump(self.engine.cur_sentence - 1 if self.engine.cur_frac < 0.15 else self.engine.cur_sentence)

    def next(self):
        self.jump(self.engine.cur_sentence + 1)

    def rate(self, d: float):
        self.engine.speed = round(max(0.6, min(2.5, self.engine.speed + d)), 2)
        save_config(speed=self.engine.speed)
        if self.engine.playing:  # re-render at the new speed
            self.jump(max(0, self.engine.cur_sentence))

    def close_reader(self):
        self.queue.clear()
        self.engine.stop()
        self.hide()

    def _click(self, e):
        pos = self.view.cursorForPosition(e.position().toPoint()).position()
        for i, s in enumerate(self.sentences):
            if pos <= s.end:
                self.jump(i)
                return

    def _tick(self):
        if self._logo_dirty:
            if self._logo_dirty == self.source.get("agent"):
                self.badge.setPixmap(badge(self._logo_dirty))
                self.pill_badge.setPixmap(badge(self._logo_dirty, 32, radius=16))
            self._logo_dirty = None
        eng = self.engine
        if not eng.ready.is_set():
            self.status.setText("Loading voice…")
            return
        if eng.load_error:
            self.status.setText(f"Voice failed: {eng.load_error[:50]}")
            return
        if not eng.playing and self.queue:
            self._start(*self.queue.popleft())
        i, n = eng.cur_sentence, len(self.sentences)
        shown = n if (not eng.playing and n) else max(i, 0) + 1
        state = "Paused" if eng.paused else ("Reading" if eng.playing else "Done")
        finished = self._finished()
        icon = I["replay"] if finished else I["play"] if eng.paused else I["pause"]
        for b in (self.fab, self.pill_play):
            if b.text() != icon:
                b.setText(icon)
                b.setToolTip("Replay" if finished else "Play / Pause (Space)")
        close = I["close"] if finished else I["skip"]
        if self.pill_skip.text() != close:
            self.pill_skip.setText(close)
            self.pill_skip.setToolTip("Close" if finished else "Skip this message (End)")
        self._autohide(finished)
        engine = eng.name.split(" · ")[0]  # engine only; the voice is in the tooltip
        if self.chip.text() != engine:
            self.chip.setText(engine)
            self.chip.setToolTip(eng.name)
        self.speed_lbl.setText(f"{eng.speed:.1f}×")
        if self.mode == "full":
            more = f" · +{len(self.queue)} queued" if self.queue else ""
            self.status.setText((f"{state} · {shown} of {n}" if n else state) + more)
        else:  # the play button already shows reading / paused
            more = f" · +{len(self.queue)}" if self.queue else ""
            self.status.setText((f"{shown}/{n}" if n else state) + more)
        done = n if (not eng.playing and n) else (max(i, 0) + (eng.cur_frac if i >= 0 else 0))
        self.progress.setValue(int(1000 * done / n) if n else 0)
        self.pill_progress.setValue(self.progress.value())

        if not (0 <= i < n):
            if self._last != (-1, -1):
                self.view.setExtraSelections([])
                self.line.setText("")
                self.pill_text.set_words([], -1, "Done" if self._finished() else "")
                self._last = (-1, -1)
            return
        s = self.sentences[i]
        w = next((k for k, c in enumerate(s.cum) if eng.cur_frac <= c), len(s.words) - 1)
        if (i, w) == self._last:
            return
        self._last = (i, w)
        if self.mode == "compact":
            self._render_line(s, w)
            return
        if self.mode == "pill":
            self._render_pill(s, w)
            return

        sel_s = QTextEdit.ExtraSelection()
        sel_s.cursor = self._range(s.start, s.end)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(M3["on_surface"]))
        fmt.setBackground(QColor(208, 188, 255, 30))  # primary at 12%
        sel_s.format = fmt
        sels = [sel_s]
        if s.words:
            wd = s.words[w]
            sel_w = QTextEdit.ExtraSelection()
            sel_w.cursor = self._range(wd.start, wd.end)
            wf = QTextCharFormat()
            wf.setForeground(QColor(M3["on_primary"]))
            wf.setBackground(QColor(M3["primary"]))
            sel_w.format = wf
            sels.append(sel_w)
        self.view.setExtraSelections(sels)
        self._center(s.start)

    def _render_line(self, s, w: int):
        txt = self.view.toPlainText()
        parts, pos = [], s.start
        for k, wd in enumerate(s.words):
            parts.append(html.escape(txt[pos : wd.start]))
            word = html.escape(txt[wd.start : wd.end])
            if k == w:
                word = (
                    f'<span style="background:{M3["primary"]};color:{M3["on_primary"]};'
                    f'font-weight:600">&nbsp;{word}&nbsp;</span>'
                )
            elif k < w:
                word = f'<span style="color:{M3["on_surface"]}">{word}</span>'
            parts.append(word)
            pos = wd.end
        self.line.setText("".join(parts))

    def _autohide(self, finished: bool):
        """A finished pill hides after `pill_autohide` seconds, unless the mouse is over it."""
        if not (finished and self.mode == "pill" and self.isVisible()) or self.underMouse():
            self._finished_at = None
            return
        if self._finished_at is None:
            self._finished_at = time.monotonic()
            self._hide_after = float(load_config().get("pill_autohide") or 0)
        if self._hide_after > 0 and time.monotonic() - self._finished_at >= self._hide_after:
            self._finished_at = None
            self.hide()

    def _render_pill(self, s, w: int):
        txt = self.view.toPlainText()
        self.pill_text.set_words([txt[wd.start : wd.end] for wd in s.words], w)

    def _range(self, a: int, b: int) -> QTextCursor:
        c = QTextCursor(self.view.document())
        c.setPosition(a)
        c.setPosition(b, QTextCursor.KeepAnchor)
        return c

    def _center(self, pos: int):
        rect = self.view.cursorRect(self._range(pos, pos))
        sb = self.view.verticalScrollBar()
        target = sb.value() + rect.top() - self.view.viewport().height() // 3
        if abs(target - sb.value()) > 4:
            sb.setValue(target)


def remember_position(mode: str, x: int, y: int) -> None:
    positions = dict(load_config().get("positions") or {})
    positions[mode] = [int(x), int(y)]
    save_config(positions=positions)


@ClassInfo({"D-Bus Interface": "io.github.readalong.Panel"})
class PanelBus(QObject):
    """The KWin script reports dragged panel positions here."""

    @Slot(str)
    def remember(self, spec: str) -> None:
        mode, x, y = spec.split(":")
        if mode in Reader.MODES:
            remember_position(mode, round(float(x)), round(float(y)))


_LOCK = None


def _single_instance() -> bool:
    """Exclusive lock for the daemon's lifetime; a second daemon exits."""
    global _LOCK
    _LOCK = open(LOCK, "a+")
    try:
        if WINDOWS:
            import msvcrt

            msvcrt.locking(_LOCK.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(_LOCK, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def main():
    if not _single_instance():
        print("[readalong] already running", flush=True)
        return
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("readalong")
    app.setDesktopFileName("readalong")  # Wayland app_id; KWin rules match it
    if KWIN:
        from .kwin import BUS_NAME, BUS_PATH, ensure_rule, load_panel_script

        bus, panel_bus = QDBusConnection.sessionBus(), PanelBus()
        bus.registerService(BUS_NAME)
        bus.registerObject(BUS_PATH, panel_bus, QDBusConnection.ExportAllSlots)
        ensure_rule()
        load_panel_script(load_config().get("positions") or {}, Reader.SIZES)
    engine = Engine()
    reader = Reader(engine)

    name = "readalong" if WINDOWS else SOCK  # on Windows Qt serves \\.\pipe\readalong
    QLocalServer.removeServer(name)
    server = QLocalServer()
    if not server.listen(name):
        print(f"[readalong] cannot listen on {SOCK}: {server.errorString()}", file=sys.stderr)
        sys.exit(1)

    def status() -> dict:
        n = len(reader.sentences)
        if engine.load_error:
            state = "error"
        elif not engine.ready.is_set():
            state = "loading"
        elif engine.playing:
            state = "paused" if engine.paused else "reading"
        else:
            state = "done" if n else "idle"
        return {
            "version": __version__,
            "state": state,
            "id": reader.cur_id,
            "source": reader.source,
            "queued": [q[0] for q in reader.queue],
            "sentence": max(engine.cur_sentence, 0) + 1 if engine.playing else n,
            "total": n,
            "engine": engine.name,
            "speed": engine.speed,
            "error": engine.load_error,
            "quiet": bool(load_config().get("quiet")),
        }

    def handle(msg: dict) -> dict:
        cmd = msg.get("cmd")
        if cmd != "status":
            print(f"[readalong] cmd: {cmd}", flush=True)
        actions = {
            "stop": reader.close_reader,
            "next": reader.next,
            "prev": reader.prev,
            "faster": lambda: reader.rate(0.1),
            "slower": lambda: reader.rate(-0.1),
            "collapse": reader.toggle_collapse,
            "pause": reader.pause,
            "skip": reader.skip,
            "mode": lambda: reader.set_mode(msg.get("mode")) if msg.get("mode") in Reader.MODES else None,
        }
        if cmd == "read":
            if load_config().get("quiet") and not msg.get("explicit"):
                return {"ok": False, "quiet": True, **status()}
            rid = reader.read(msg.get("text", ""), queue=bool(msg.get("queue")), source=msg.get("source"))
            return {"ok": True, "read_id": rid, **status()}
        elif cmd == "reload":
            engine.reload()
            reader.status.setText("Loading voice…")
        elif cmd == "snap":
            reader.grab().save(msg.get("path", "/tmp/readalong.png"))
        elif cmd == "record":
            out, secs, fps = msg["dir"], float(msg.get("seconds", 5)), float(msg.get("fps", 12))
            os.makedirs(out, exist_ok=True)
            frames = {"n": 0, "total": int(secs * fps)}
            timer = QTimer(reader, interval=int(1000 / fps))

            def grab():
                reader.grab().save(os.path.join(out, f"frame_{frames['n']:04d}.png"))
                frames["n"] += 1
                if frames["n"] >= frames["total"]:
                    timer.stop()
                    timer.deleteLater()

            timer.timeout.connect(grab)
            timer.start()
        elif cmd == "quit":
            engine.stop()
            QTimer.singleShot(50, app.quit)
        elif cmd in actions:
            actions[cmd]()
        elif cmd != "status":
            return {"ok": False, "error": f"unknown command {cmd!r}"}
        return {"ok": True, **status()}

    def on_conn():
        conn = server.nextPendingConnection()
        buf = bytearray()

        def on_ready():
            buf.extend(bytes(conn.readAll()))
            if b"\n" not in buf:
                return
            line = bytes(buf).split(b"\n", 1)[0]
            buf.clear()
            try:
                reply = handle(json.loads(line.decode() or "{}"))
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                reply = {"ok": False, "error": str(e)}
            conn.write(json.dumps(reply).encode() + b"\n")
            conn.flush()
            conn.disconnectFromServer()

        conn.readyRead.connect(on_ready)

    server.newConnection.connect(on_conn)
    print(f"[readalong] listening on {SOCK}", flush=True)
    sys.exit(app.exec())
