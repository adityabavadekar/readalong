# readalong

Select text anywhere and hear it read aloud, with each word highlighted as it's spoken.
It also reads your coding agents' replies when they finish: Claude Code, Codex, opencode and Antigravity.

![readalong reading agent replies in its three sizes: full panel, compact card and pill](https://raw.githubusercontent.com/adityabavadekar/readalong/main/docs/demo.webp)

## Supported

<img src="https://raw.githubusercontent.com/adityabavadekar/readalong/main/docs/supported-sources.png" width="560">

## Install

```sh
uv tool install readalong            # or: pipx install readalong
readalong setup hotkeys              # global shortcuts (KDE, Windows)
readalong setup hooks                # read agent replies aloud
```

`readalong` lands in `~/.local/bin`, and the first read downloads the default voice. For the more natural Kokoro voice, install `"readalong[kokoro]"` and run `readalong engine kokoro`.
`readalong status` shows whether everything is set up.

<details>
<summary><b>From source, update, uninstall</b></summary>

From a clone, `install.sh` reuses your system's Qt if it has one, which makes the install much smaller:

```sh
git clone https://github.com/adityabavadekar/readalong && cd readalong
./install.sh                          # --kokoro for Kokoro, --dev for an editable install
```

Update with `uv tool upgrade readalong` (or `git pull && ./install.sh`), then `readalong quit` to restart the daemon.

Uninstall:

```sh
readalong setup hooks --remove && readalong setup hotkeys --remove
uv tool uninstall readalong           # install.sh users: rm ~/.local/bin/readalong
rm -rf ~/.local/share/readalong ~/.config/readalong ~/.cache/readalong
```
</details>

## Use

Select text (on Windows: copy it), then press the read hotkey. `readalong setup hotkeys` sets these up:

| KDE | Windows | |
|---|---|---|
| Meta+Alt+A | Ctrl+Alt+A | Read the selection, else a new copy, else OCR a region (Windows: the clipboard) |
| Meta+Alt+Space | Ctrl+Alt+P | Pause / resume |
| Meta+Alt+C | Ctrl+Alt+C | Switch size: full, compact, pill |
| Meta+Alt+M | Ctrl+Alt+M | Quiet mode: nothing opens or speaks by itself (hotkey reads still work) |
| Meta+Alt+X | Ctrl+Alt+X | Stop |

On Windows, new hotkeys start working after you sign out and back in. On other Linux desktops, `setup hotkeys` lists the commands to bind yourself.
Sentence, speed and skip controls are on the panel: click it, then use ←/→, +/- and End.

Three sizes: the full panel, a compact card and a one-line pill. Drag any of them anywhere; each reopens where you left it.

From scripts: `readalong say "Build finished."` (add `--wait` to block until it's spoken).
`readalong status` shows what's running, the voice, quiet mode and which agents are connected.

## How it works

```mermaid
flowchart LR
    A[Hotkey / agent / script] --> B[readalong CLI] --> C[Daemon]
    C --> D[Clean text] --> E[TTS] --> F[Audio + highlight]
```

The daemon stays running, so reads start instantly. It renders sentences ahead of playback and highlights words by following the audio.

## Voices

| Engine | Speed on a laptop CPU | Voice |
|---|---|---|
| Piper (default) | ~30× real time, loads in under a second | clear, slightly robotic |
| Kokoro int8 | ~4× real time, about 1 s before the first word | more natural |

```sh
readalong engine piper                      # default, fast
readalong engine kokoro                     # more natural; needs ./install.sh --kokoro
readalong download piper en_GB-alan-medium  # more voices: rhasspy.github.io/piper-samples
```

<details>
<summary><b>Other TTS backends</b></summary>

```sh
# any program that reads text on stdin and writes WAV
readalong config command "espeak-ng --stdout -s {wpm}" && readalong engine command

# any OpenAI-compatible speech server
readalong config http_url http://localhost:8880/v1/audio/speech && readalong engine http

# your own Python class: rate, name, synth(text, speed) -> float32 numpy array
readalong engine ~/my_tts.py:MyVoice        # example: examples/tone_backend.py
```
</details>

<details>
<summary><b>What gets skipped when reading</b></summary>

Markdown, code blocks, URLs, commit hashes, emoji and terminal glyphs are removed, and file paths are shortened to their file names.

```sh
readalong config paths keep          # read full paths (or: skip)
readalong config skip_code false     # read code blocks
readalong config skip_tables true    # "Table with 3 rows skipped."
readalong config skip_patterns '[{"pattern": "pytest -q", "replace": "the tests"}]'
```
</details>

<details>
<summary><b>Agents</b></summary>

`readalong setup hooks` adds a hook to each agent it finds: Claude Code (`~/.claude/settings.json`), Codex (`~/.codex/config.toml`), opencode (`~/.config/opencode/plugins/`) and agy (`~/.gemini/config/hooks.json`).
Only the final message of a turn is read. Replies queue up, and pressing a hotkey interrupts them.

```sh
readalong auto off [codex]       # mute all agents, or one
readalong setup hooks --remove
```

Logos are downloaded from each vendor's site on first use (`readalong config fetch_icons false` to turn this off). To use your own, put `~/.local/share/readalong/icons/<agent>.png` in place.
</details>

<details>
<summary><b>All settings</b></summary>

`readalong config` lists every setting; `readalong config KEY VALUE` changes one. They're stored in `~/.config/readalong/config.json`.
`readalong --help` lists all commands. Logs are in `$XDG_RUNTIME_DIR/readalong.log`.
</details>

<details>
<summary><b>Platforms</b></summary>

Linux and Windows. On KDE Plasma the panel is placed and kept on every desktop automatically; on other Linux desktops, bind the commands to your own shortcuts.
Optional tools: `wl-clipboard` or `xclip` for reading the selection, and `tesseract` plus Spectacle, `slurp`+`grim` or `maim` for OCR.

Windows: install the same way, then `readalong setup hotkeys`. `read` uses the clipboard and there is no OCR; agent hooks and all voices work.
</details>

## License

[Apache 2.0](LICENSE)
