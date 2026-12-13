"""TTS backends and playback. A synth thread renders sentences ahead; a player thread writes
40 ms blocks and publishes the playhead (sentence, fraction) for the word highlight."""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

from .config import find_model_dir, load_config
from .text import Sentence

SR = 22050  # replaced by the backend's real rate once loaded
BLOCK = 882  # 40 ms
PREROLL = 0.5  # default audio_preroll
KEEPALIVE = 60.0  # default audio_keepalive

# Backend: a class built from the config, with .rate, .name and .synth(text, speed) -> float32 mono.
# Config "engine": a BACKENDS key, "pkg.module:Class" or "/path/file.py:Class".


class PiperBackend:
    def __init__(self, cfg: dict):
        try:
            from piper_tts import PiperVoice
        except ImportError:  # older piper-tts
            from piper import PiperVoice
        if cfg["piper_voice"]:
            path = Path(cfg["piper_voice"]).expanduser()
        else:
            d = find_model_dir("piper")
            if not d:  # first run after a package install: fetch the default voice (~60 MB)
                from .setup import download

                print("[readalong] downloading the default Piper voice…", flush=True)
                download("piper", None)
                d = find_model_dir("piper")
            path = next(iter(sorted(d.glob("*.onnx"))), None) if d else None
        if not path or not path.exists():
            raise FileNotFoundError("No Piper voice. Run: readalong download piper")
        self.voice = PiperVoice.load(str(path))
        self.rate = self.voice.config.sample_rate
        self.name = f"Piper · {path.stem}"

    def synth(self, text: str, speed: float) -> np.ndarray:
        try:
            from piper_tts import SynthesisConfig
        except ImportError:
            from piper import SynthesisConfig
        cfg = SynthesisConfig(length_scale=1.0 / speed)
        chunks = [c.audio_float_array for c in self.voice.synthesize(text, syn_config=cfg)]
        return np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(1, np.float32)


class KokoroBackend:
    """Kokoro-82M ONNX (int8 by default): tuned ORT session, cached optimised graph, warm-up."""

    def __init__(self, cfg: dict):
        import onnxruntime as ort
        from kokoro_onnx import Kokoro

        d = find_model_dir("kokoro", "voices-*.bin")
        model_file = cfg["kokoro_model"]
        if not d or not (d / model_file).exists():
            raise FileNotFoundError("No Kokoro model. Run: readalong download kokoro")
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = int(cfg["kokoro_threads"])
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opts.add_session_config_entry("session.set_denormal_as_zero", "1")
        cached = d / model_file.replace(".onnx", ".opt.onnx")  # written once; halves later cold loads
        if cached.is_file():
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
            session = ort.InferenceSession(str(cached), sess_options=opts, providers=["CPUExecutionProvider"])
        else:
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            opts.optimized_model_filepath = str(cached)
            session = ort.InferenceSession(str(d / model_file), sess_options=opts, providers=["CPUExecutionProvider"])
        self.kokoro = Kokoro.from_session(session, str(d / "voices-v1.0.bin"))
        self.voice = cfg["kokoro_voice"] if cfg["kokoro_voice"] in self.kokoro.get_voices() else "af_heart"
        self.lang = "en-gb" if self.voice.startswith(("bf_", "bm_")) else "en-us"
        self.rate = 24000
        self.name = f"Kokoro · {self.voice}"
        try:  # warm-up, so the first real sentence isn't slow
            self.kokoro.create("hi", voice=self.voice, speed=1.0, lang=self.lang)
        except Exception:  # noqa: BLE001
            pass

    def synth(self, text: str, speed: float) -> np.ndarray:
        samples, _ = self.kokoro.create(text, voice=self.voice, speed=speed, lang=self.lang)
        return np.asarray(samples, dtype=np.float32)


class CommandBackend:
    """Any program: text on stdin, WAV on stdout. `{speed}` and `{wpm}` expand, e.g. `espeak-ng --stdout -s {wpm}`."""

    def __init__(self, cfg: dict):
        import shlex

        if not cfg["command"]:
            raise ValueError('engine "command" needs config key "command"')
        self.cmd = cfg["command"]
        self.rate = decode_wav(self._run("Ready.", 1.0))[1]  # play at the program's own rate
        self.name = f"Command · {Path(shlex.split(self.cmd)[0]).name}"

    def _run(self, text: str, speed: float) -> bytes:
        import shlex
        import subprocess

        cmd = self.cmd.format(speed=speed, wpm=int(175 * speed))
        return subprocess.run(
            shlex.split(cmd), input=text.encode(), capture_output=True, timeout=120, check=True
        ).stdout

    def synth(self, text: str, speed: float) -> np.ndarray:
        return self._wav(self._run(text, speed))

    def _wav(self, data: bytes) -> np.ndarray:
        audio, rate = decode_wav(data)
        if rate != self.rate:
            audio = resample(audio, rate, self.rate)
        return audio


class HttpBackend(CommandBackend):
    """OpenAI-compatible speech endpoint (OpenAI, Kokoro-FastAPI, LocalAI, Speaches, …)."""

    def __init__(self, cfg: dict):
        if not cfg["http_url"]:
            raise ValueError('engine "http" needs config key "http_url"')
        self.cfg = cfg
        self.rate = 24000
        self.name = f"HTTP · {cfg['http_model']} · {cfg['http_voice']}"

    def synth(self, text: str, speed: float) -> np.ndarray:
        import urllib.request

        body = json.dumps(
            {
                "model": self.cfg["http_model"],
                "voice": self.cfg["http_voice"],
                "input": text,
                "speed": speed,
                "response_format": "wav",
            }
        ).encode()
        req = urllib.request.Request(self.cfg["http_url"], data=body, headers={"Content-Type": "application/json"})
        key = os.environ.get(self.cfg["http_key_env"] or "", "")
        if key:
            req.add_header("Authorization", f"Bearer {key}")
        with urllib.request.urlopen(req, timeout=120) as r:
            return self._wav(r.read())


def decode_wav(data: bytes) -> tuple[np.ndarray, int]:
    import io
    import wave

    with wave.open(io.BytesIO(data)) as w:
        rate, ch, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.readframes(w.getnframes())
    dtype = {1: np.uint8, 2: np.int16, 4: np.int32}[width]
    a = np.frombuffer(frames, dtype=dtype).astype(np.float32)
    a = (a - 128) / 128 if width == 1 else a / float(2 ** (8 * width - 1))
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, rate


def resample(a: np.ndarray, src: int, dst: int) -> np.ndarray:
    n = int(len(a) * dst / src)
    return np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)


def load_custom(spec: str):
    """'pkg.module:Class' or '/path/file.py:Class'."""
    import importlib
    import importlib.util

    target, _, cls = spec.rpartition(":")
    if target.endswith(".py"):
        sp = importlib.util.spec_from_file_location("readalong_custom_backend", Path(target).expanduser())
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
    else:
        mod = importlib.import_module(target)
    return getattr(mod, cls)


BACKENDS = {"piper": PiperBackend, "kokoro": KokoroBackend, "command": CommandBackend, "http": HttpBackend}


class Engine:
    def __init__(self):
        cfg = load_config()
        self.speed = float(cfg["speed"])  # >1 = faster
        self.backend = None
        self.name = ""
        self.ready = threading.Event()
        self.load_error: str | None = None
        self._load_gen = 0

        self._gen = 0  # bump to cancel everything in flight
        self._lock = threading.Lock()
        self._paused = threading.Event()
        self._paused.set()  # set == playing
        self._q: queue.Queue = queue.Queue(maxsize=3)

        # audio output, shared across reads
        self._stream = None
        self._out_lock = threading.Lock()
        self._last_audio = 0.0
        threading.Thread(target=self._idle_closer, daemon=True).start()

        # playhead, read by the UI
        self.cur_sentence = -1
        self.cur_frac = 0.0
        self.playing = False

        self.reload()

    def reload(self):
        """(Re)load the backend named in the config, in the background."""
        self.stop()
        self.ready.clear()
        self.load_error = None
        self._load_gen += 1
        threading.Thread(target=self._load, args=(self._load_gen,), daemon=True).start()

    def _load(self, gen: int):
        global SR, BLOCK
        cfg = load_config()
        try:
            t0 = time.time()
            name = cfg["engine"]
            cls = BACKENDS.get(name) or (load_custom(name) if ":" in name else None)
            if cls is None:
                raise ValueError(f"unknown engine {name!r}")
            backend = cls(cfg)
            if gen != self._load_gen:
                return  # a newer reload superseded this one
            self.backend, self.name = backend, backend.name
            SR, BLOCK = backend.rate, backend.rate // 25
            print(f"[readalong] {backend.name} loaded in {time.time() - t0:.1f}s", flush=True)
        except Exception as e:  # noqa: BLE001
            if gen != self._load_gen:
                return
            self.load_error = str(e)
            print(f"[readalong] load failed: {e}", flush=True)
        self.ready.set()

    def play(self, sentences: list[Sentence], start: int = 0):
        with self._lock:
            self._gen += 1
            gen = self._gen
        self._drain()
        self._paused.set()
        self.cur_sentence, self.cur_frac, self.playing = start, 0.0, True
        threading.Thread(target=self._synth_loop, args=(gen, sentences, start), daemon=True).start()
        threading.Thread(target=self._play_loop, args=(gen,), daemon=True).start()

    def stop(self):
        with self._lock:
            self._gen += 1
        self._paused.set()
        self._drain()
        self.playing = False

    def toggle_pause(self) -> bool:
        if self._paused.is_set():
            self._paused.clear()
            return True
        self._paused.set()
        return False

    @property
    def paused(self) -> bool:
        return not self._paused.is_set()

    def _drain(self):
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    def _alive(self, gen: int) -> bool:
        return gen == self._gen

    def _synth_loop(self, gen: int, sentences: list[Sentence], start: int):
        self.ready.wait()
        backend = self.backend
        if backend is None:
            self.playing = False
            return
        for i in range(start, len(sentences)):
            if not self._alive(gen):
                return
            try:
                audio = backend.synth(sentences[i].text, self.speed)
            except Exception as e:  # noqa: BLE001
                print(f"[readalong] synth error on sentence {i}: {e}", flush=True)
                audio = np.zeros(int(SR * 0.2), dtype=np.float32)
            audio, onset = _trim(audio)
            pause = 0.35 if sentences[i].text.endswith((".", "!", "?", ":")) else 0.15
            while self._alive(gen):
                try:
                    self._q.put((gen, i, audio, onset, pause), timeout=0.1)
                    break
                except queue.Full:
                    continue
        if self._alive(gen):
            self._q.put((gen, None, None, 0, 0))

    def _stream_for_play(self):
        """Shared output stream, reopened with a silent pre-roll when needed.
        Staying open between reads keeps the audio device from sleeping."""
        st = self._stream
        if st is not None and st.samplerate == SR and st.active:
            return st
        self._close_stream()
        st = sd.OutputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCK)
        st.start()
        # A waking device (and many HDMI monitors) drops the start of the audio
        preroll = float(load_config().get("audio_preroll", PREROLL))
        st.write(np.zeros((int(SR * preroll), 1), dtype=np.float32))
        print(f"[readalong] audio output opened ({SR} Hz, {preroll:.2f}s pre-roll)", flush=True)
        self._stream = st
        return st

    def _close_stream(self):
        st, self._stream = self._stream, None
        if st is not None:
            try:
                st.close()
            except Exception:  # noqa: BLE001
                pass

    def _idle_closer(self):
        while True:
            time.sleep(2)
            keep = float(load_config().get("audio_keepalive", KEEPALIVE))
            with self._out_lock:
                if self._stream is not None and not self.playing and time.time() - self._last_audio > keep:
                    self._close_stream()

    def _play_loop(self, gen: int):
        with self._out_lock:  # one writer at a time
            if not self._alive(gen):
                return
            stream = self._stream_for_play()
            lat = int(stream.latency * SR)
            while self._alive(gen):
                try:
                    g, idx, audio, onset, pause = self._q.get(timeout=0.1)
                except queue.Empty:
                    continue
                if g != gen:
                    continue
                if idx is None:
                    break
                self.cur_sentence = idx
                n = len(audio)
                tail = np.zeros(int(SR * pause), dtype=np.float32)
                buf = np.concatenate([audio, tail])
                written = 0
                while written < len(buf) and self._alive(gen):
                    if not self._paused.is_set():
                        stream.stop()
                        self._paused.wait()
                        if not self._alive(gen):
                            break
                        stream.start()
                    blk = buf[written : written + BLOCK]
                    stream.write(blk.reshape(-1, 1))
                    written += len(blk)
                    heard = max(0, written - lat)  # audible so far; highlight counts from speech onset
                    self.cur_frac = min(1.0, max(0.0, (heard - onset) / max(n - onset, 1)))
                self._last_audio = time.time()
            if self._alive(gen):
                time.sleep(stream.latency)
                self.playing = False
                self.cur_sentence = -1


def _trim(a: np.ndarray, thresh: float = 0.008) -> tuple[np.ndarray, int]:
    """Trim trailing silence only: quiet onsets ("f", "h") fall below any threshold.
    Returns the audio and the sample where speech starts."""
    idx = np.flatnonzero(np.abs(a) > thresh)
    if idx.size == 0:
        return a, 0
    onset = max(0, int(idx[0]) - int(SR * 0.02))
    out = a[: min(len(a), int(idx[-1]) + int(SR * 0.055))].copy()
    fo = min(int(SR * 0.012), out.size // 4)
    if fo > 1:
        out[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)
    return out, onset
