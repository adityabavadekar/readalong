"""`readalong hook <agent>`: speak an agent's final reply when its turn ends.

  claude    Stop hook: JSON on stdin, transcript_path or last_assistant_message
  codex     notify: JSON as the last argv, "last-assistant-message"
  opencode  plugin: JSON {"text", "cwd"} as the last argv
  agy       Stop hook: JSON on stdin, transcriptPath

Errors are swallowed so an agent never fails. Last payloads: ~/.cache/readalong/.
"""

from __future__ import annotations

import hashlib
import json
import os
import time

from .config import CACHE

TEXT_KEYS = (
    "last_assistant_message",
    "last-assistant-message",
    "lastAssistantMessage",
    "assistant_message",
    "response",
    "result",
    "text",
    "output",
    "message",
    "content",
)


def _from_claude_transcript(path: str) -> str:
    """Text blocks of the last main-thread assistant message in a Claude Code JSONL transcript."""
    last_id, texts = None, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") != "assistant" or d.get("isSidechain"):
                continue
            m = d.get("message") or {}
            blocks = [
                b.get("text", "") for b in m.get("content") or [] if isinstance(b, dict) and b.get("type") == "text"
            ]
            if not blocks:
                continue
            if m.get("id") != last_id:
                last_id, texts = m.get("id"), []
            texts += blocks
    return "\n\n".join(t for t in texts if t.strip())


def _from_agy_transcript(path: str) -> str:
    """Last model reply (PLANNER_RESPONSE with text) in an Antigravity transcript JSONL."""
    last = ""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "PLANNER_RESPONSE" and isinstance(d.get("content"), str) and d["content"].strip():
                last = d["content"]
    return last


def _find_text(obj, depth: int = 0) -> str:
    """Generic probe: first non-trivial string under a known reply key."""
    if depth > 4:
        return ""
    if isinstance(obj, dict):
        for k in TEXT_KEYS:
            v = obj.get(k)
            if isinstance(v, str) and len(v.strip()) > 1:
                return v
        for v in obj.values():
            t = _find_text(v, depth + 1)
            if t:
                return t
    if isinstance(obj, list):
        for v in reversed(obj):
            t = _find_text(v, depth + 1)
            if t:
                return t
    return ""


def extract(agent: str, payload: dict) -> str:
    if agent == "codex" and payload.get("type") not in (None, "agent-turn-complete"):
        return ""
    if agent == "agy" and (payload.get("continuationActive") or payload.get("error")):
        return ""
    if agent == "claude" and payload.get("stop_hook_active"):
        return ""  # a Stop hook forced a continuation
    for k in ("last_assistant_message", "last-assistant-message", "lastAssistantMessage"):
        if isinstance(payload.get(k), str) and payload[k].strip():
            return payload[k]
    tp = payload.get("transcript_path") or payload.get("transcriptPath")
    if tp and os.path.exists(tp):
        try:
            text = (_from_agy_transcript if agent == "agy" else _from_claude_transcript)(tp)
            if text:
                return text
        except OSError:
            pass
    return _find_text(payload)


def parse_payload(raw: str) -> dict | None:
    """JSON (raw newlines allowed) -> dict; plain text -> {"text": ...}; broken JSON -> None."""
    raw = raw.strip()
    if not raw:
        return {}
    if raw[0] not in "{[":
        return {"text": raw}
    try:
        data = json.loads(raw, strict=False)
    except ValueError:
        return None
    return data if isinstance(data, dict) else {"items": data}


def _seen_recently(text: str, window: float = 30.0) -> bool:
    """A hook may fire twice for one turn."""
    h = hashlib.sha1(text.encode()).hexdigest()
    f = CACHE / "last-spoken"
    try:
        prev_h, prev_t = f.read_text().split()
        if prev_h == h and time.time() - float(prev_t) < window:
            return True
    except (OSError, ValueError):
        pass
    f.write_text(f"{h} {time.time()}")
    return False


def run(agent: str, argv: list[str]) -> int:
    from .cli import _stdin_text, send
    from .config import load_config

    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        raw = argv[-1] if argv else _stdin_text(timeout=2.0)  # codex/opencode pass JSON as argv
        payload = parse_payload(raw)
        if payload is None:  # never read raw JSON aloud
            raise ValueError(f"unparseable payload: {raw[:120]!r}")
        (CACHE / f"last-{agent}.json").write_text(json.dumps(payload, indent=1)[:200_000])
        cfg = load_config()
        if cfg.get("quiet") or not cfg.get("auto_speak", True) or agent in cfg.get("auto_speak_off", []):
            return 0
        text = extract(agent, payload) if isinstance(payload, dict) else ""
        if text.strip() and not _seen_recently(text):
            cwd = payload.get("cwd") or (payload.get("workspacePaths") or [""])[0] or ""
            session = str(
                payload.get("session_id")
                or payload.get("conversationId")
                or payload.get("thread-id")
                or payload.get("sessionID")
                or ""
            )
            src = {"agent": agent, "project": os.path.basename(cwd.rstrip("/\\")), "cwd": cwd, "session": session}
            send({"cmd": "read", "text": text, "queue": True, "source": src})
    except Exception as e:  # noqa: BLE001
        try:
            (CACHE / "hook-errors.log").open("a").write(f"{time.ctime()} {agent}: {e!r}\n")
        except OSError:
            pass
    return 0
