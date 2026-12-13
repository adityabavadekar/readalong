from readalong.text import clean, segment

AGENT_REPLY = """⏺ Fixed the crash in /home/me/app/readalong/engine.py:212 ✅

- Root cause: commit 3f9a2c1e reset `SR` while src/readalong/daemon.py was playing.
- Session 5b7bdd1a-02f6-4fdd-9a29-f912eee1d97b is unaffected 🎉
- Docs: see https://example.com/docs

| File | Change |
|------|--------|
| engine.py | guard reload |

```python
self._load_gen += 1
```
Words like "decade" and version 1.2.3 stay."""


def test_default_rules():
    out = clean(AGENT_REPLY)
    assert "Fixed the crash in engine.py." in out
    assert "commit reset SR while daemon.py was playing." in out
    assert "3f9a2c1e" not in out and "5b7bdd1a" not in out
    assert "⏺" not in out and "✅" not in out and "🎉" not in out
    assert "see link" in out
    assert "engine.py, guard reload." in out
    assert "Code block skipped." in out and "_load_gen" not in out
    assert '"decade"' in out and "1.2.3" in out


def test_configurable_rules():
    out = clean(AGENT_REPLY, {"paths": "keep", "skip_tables": True, "skip_code": False})
    assert "/home/me/app/readalong/engine.py:212" in out
    assert "Table with 1 row skipped." in out
    assert "self._load_gen += 1" in out


def test_relative_path_keeps_leading_dot():
    assert clean("See ./docs/panel.png now.", {"paths": "keep"}) == "See ./docs/panel.png now."


def test_custom_pattern():
    rules = {"skip_patterns": [{"pattern": "pytest -q", "replace": "the tests"}]}
    assert clean("Ran pytest -q in 2s", rules) == "Ran the tests in 2s."


def test_hard_wrapped_terminal_text_is_unwrapped():
    assert clean("This sentence was\nwrapped by the terminal.") == "This sentence was wrapped by the terminal."


def test_segment_offsets_and_weights():
    text = clean("First sentence. Second one, with a comma! Third?")
    sents = segment(text)
    assert [s.text for s in sents] == ["First sentence.", "Second one, with a comma!", "Third?"]
    for s in sents:
        assert text[s.start : s.end] == s.text
        assert s.cum[-1] == 1.0 and s.cum == sorted(s.cum)
        assert all(text[w.start : w.end].strip() for w in s.words)


def test_long_sentences_are_split():
    long = "word " * 120 + "end."
    assert all(len(s.text) <= 280 for s in segment(clean(long)))
