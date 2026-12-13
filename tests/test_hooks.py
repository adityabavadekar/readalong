import json

from readalong.hooks import extract, parse_payload


def test_claude_transcript(tmp_path):
    t = tmp_path / "t.jsonl"
    lines = [
        {"type": "user", "message": {"role": "user", "content": "hi"}},
        {"type": "assistant", "message": {"id": "a", "content": [{"type": "text", "text": "Let me check."}]}},
        {"type": "assistant", "message": {"id": "b", "content": [{"type": "tool_use"}]}},
        {
            "type": "assistant",
            "isSidechain": True,
            "message": {"id": "s", "content": [{"type": "text", "text": "sub"}]},
        },
        {"type": "assistant", "message": {"id": "c", "content": [{"type": "text", "text": "All done."}]}},
        {"type": "assistant", "message": {"id": "c", "content": [{"type": "text", "text": "Two files changed."}]}},
    ]
    t.write_text("\n".join(json.dumps(x) for x in lines))
    assert extract("claude", {"transcript_path": str(t)}) == "All done.\n\nTwo files changed."
    assert extract("claude", {"transcript_path": str(t), "stop_hook_active": True}) == ""


def test_agy_transcript(tmp_path):
    t = tmp_path / "transcript_full.jsonl"
    t.write_text(
        "\n".join(
            json.dumps(x)
            for x in [
                {"type": "USER_INPUT", "content": "hi"},
                {"type": "PLANNER_RESPONSE", "content": "Working on it."},
                {"type": "PLANNER_RESPONSE", "content": ""},
                {"type": "PLANNER_RESPONSE", "content": "Done."},
            ]
        )
    )
    assert extract("agy", {"transcriptPath": str(t)}) == "Done."


def test_codex_and_opencode():
    assert extract("codex", {"type": "agent-turn-complete", "last-assistant-message": "Ok."}) == "Ok."
    assert extract("codex", {"type": "approval-requested", "last-assistant-message": "x"}) == ""
    assert extract("opencode", {"text": "Fixed.", "cwd": "/tmp"}) == "Fixed."


def test_parse_payload():
    assert parse_payload('{"a": "line one\nline two"}') == {"a": "line one\nline two"}  # raw newline
    assert parse_payload('{"broken": ') is None  # never read raw JSON aloud
    assert parse_payload("plain reply") == {"text": "plain reply"}
    assert parse_payload("") == {}
