"""Clean captured text into speakable sentences. The panel shows exactly what is spoken."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Terminal UI glyphs: box drawing, blocks, braille spinners, Claude Code's ⏺ ⎿ ✻
_TUI_GLYPHS = re.compile(r"[⌀-⏿─-◿✀-➿⠀-⣿·✢✳✶✻]")
_FENCE = re.compile(r"^\s*(```|~~~)")
_BULLET = re.compile(r"^\s*(?:[-*+•▪◦]|\d+[.)]|[a-zA-Z][.)])\s+")
_HEADING = re.compile(r"^\s*#{1,6}\s+")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_URL = re.compile(r"https?://\S+")

# Skip rules; the config keys of the same name override them.
# fmt: off
DEFAULT_RULES = {
    "paths": "short",        # short: /a/b/engine.py:12 -> "engine.py" | keep | skip
    "skip_code": True,       # fenced code blocks -> "Code block skipped."
    "skip_tables": False,    # markdown tables -> "Table with N rows skipped."
    "skip_hashes": True,     # git hashes, UUIDs
    "skip_emoji": True,
    "skip_patterns": [],     # [{"pattern": "regex", "replace": "text"}, ...]
}
# fmt: on

_ABS_PATH = re.compile(r"(?<![\w./~-])(?:~|\.{1,2})?(?:/[\w.@+-]+){2,}/?(?::\d+(?::\d+)?)?")
_REL_PATH = re.compile(r"(?<![\w./-])(?:[\w.@+-]+/)+[\w@+-]+\.[A-Za-z]\w{0,5}(?::\d+(?::\d+)?)?(?![\w/])")
_HASH = re.compile(
    r"\b(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40})\b"
)
_EMOJI = re.compile(r"[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")


def _path(m: re.Match, mode: str) -> str:
    if mode == "skip":
        return ""
    name = re.sub(r":\d+(?::\d+)?$", "", m.group()).rstrip("/").rsplit("/", 1)[-1]
    return name or m.group()


def _inline(s: str, rules: dict) -> str:
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", s)  # images
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)  # links -> label
    s = _URL.sub("link", s)
    s = re.sub(r"(\*\*|__)(.+?)\1", r"\2", s)  # bold
    s = re.sub(r"(?<![\w*])[*_](?!\s)(.+?)(?<!\s)[*_](?![\w*])", r"\1", s)  # italics
    s = re.sub(r"`([^`]+)`", r"\1", s)  # inline code
    s = re.sub(r"<[^>\n]{1,40}>", "", s)  # stray html tags
    for r in rules.get("skip_patterns") or []:
        try:
            s = re.sub(r["pattern"], r.get("replace", ""), s)
        except (re.error, KeyError, TypeError):
            pass
    if rules.get("paths", "short") != "keep":
        s = _ABS_PATH.sub(lambda m: _path(m, rules["paths"]), s)
        s = _REL_PATH.sub(lambda m: _path(m, rules["paths"]), s)
    if rules.get("skip_hashes"):
        s = _HASH.sub("", s)
    if rules.get("skip_emoji"):
        s = _EMOJI.sub("", s)
    s = s.replace("->", " to ").replace("=>", " to ").replace("→", " to ")
    s = re.sub(r"\(\s*\)", "", s)  # "()" left by removals
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" ([,.;:!?])(?=\s|$)", r"\1", s)  # "word ." -> "word." (not "./path")
    return s.strip(" ,;")


def clean(raw: str, rules: dict | None = None) -> str:
    """Return speakable text with paragraphs separated by blank lines."""
    rules = {**DEFAULT_RULES, **(rules or {})}
    raw = raw.replace("\r", "")
    raw = re.sub(r"(\w)-\n(\w)", r"\1\2", raw)  # OCR / hard-wrap hyphenation
    out: list[str] = []  # paragraphs
    cur: list[str] = []  # lines of the current paragraph
    in_code = False
    table_rows = 0

    def flush():
        if cur:
            out.append(" ".join(cur))
            cur.clear()

    def end_table():
        nonlocal table_rows
        if table_rows and rules["skip_tables"]:
            n = table_rows - 1 if table_rows > 1 else 1  # minus the header row
            out.append(f"Table with {n} row{'s' if n != 1 else ''} skipped.")
        table_rows = 0

    for line in raw.split("\n"):
        if _FENCE.match(line):
            if not in_code:
                end_table()
                flush()
                if rules["skip_code"]:
                    out.append("Code block skipped.")
            in_code = not in_code
            continue
        if in_code:
            if not rules["skip_code"]:
                cur.append(line.strip())
            continue

        line = _TUI_GLYPHS.sub(" ", line)
        if _TABLE_SEP.match(line):
            continue
        if line.strip().startswith("|"):
            flush()
            table_rows += 1
            if not rules["skip_tables"]:
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                row = _inline(", ".join(c for c in cells if c), rules)
                if row:
                    out.append(row + ".")
            continue
        end_table()
        if not line.strip():
            flush()
            continue

        is_heading = bool(_HEADING.match(line))
        is_bullet = bool(_BULLET.match(line))
        body = _inline(_BULLET.sub("", _HEADING.sub("", line)), rules)
        if not body:
            continue
        if is_heading or is_bullet:
            flush()
        cur.append(body)
        if is_heading:
            flush()

    end_table()
    flush()
    # end paragraphs with punctuation so the voice pauses
    paras = [p if re.search(r"[.!?:;…]['\")\]]?$", p) else p + "." for p in out if p.strip()]
    return "\n\n".join(paras)


@dataclass
class Word:
    start: int  # char offsets in the display text
    end: int
    weight: float


@dataclass
class Sentence:
    start: int
    end: int
    text: str
    words: list[Word] = field(default_factory=list)
    cum: list[float] = field(default_factory=list)  # cumulative word weights, 0..1


_SENT_END = re.compile(r"(?<=[.!?…])['\")\]]?\s+|\n\s*\n")


def segment(text: str, max_chars: int = 280) -> list[Sentence]:
    sents: list[Sentence] = []
    pos = 0
    for m in list(_SENT_END.finditer(text)) + [None]:
        end = m.start() if m else len(text)
        nxt = m.end() if m else len(text)
        _add_span(text, pos, end, max_chars, sents)
        pos = nxt
    for s in sents:
        for wm in re.finditer(r"\S+", s.text):
            w = wm.group()
            weight = len(re.sub(r"\W", "", w)) + 2.0  # length as a proxy for duration
            if re.search(r"[,;:]$", w):
                weight += 3.0  # comma pause
            s.words.append(Word(s.start + wm.start(), s.start + wm.end(), weight))
        total = sum(w.weight for w in s.words) or 1.0
        acc = 0.0
        for w in s.words:
            acc += w.weight
            s.cum.append(acc / total)
    return sents


def _add_span(text: str, a: int, b: int, max_chars: int, sents: list[Sentence]):
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    if a >= b:
        return
    if b - a <= max_chars:
        sents.append(Sentence(a, b, text[a:b]))
        return
    # split run-ons at the last comma/semicolon (else space) before max_chars
    chunk = text[a : a + max_chars]
    cut = max(chunk.rfind(", "), chunk.rfind("; "), chunk.rfind(" — "))
    if cut < max_chars // 3:
        cut = chunk.rfind(" ")
    if cut <= 0:
        cut = max_chars
    else:
        cut += 1
    _add_span(text, a, a + cut, max_chars, sents)
    _add_span(text, a + cut, b, max_chars, sents)
