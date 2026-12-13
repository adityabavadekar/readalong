"""Minimal custom backend: plays a short beep per word. Use with
readalong engine examples/tone_backend.py:ToneBackend
"""

import numpy as np


class ToneBackend:
    def __init__(self, cfg: dict):
        self.rate = 16000
        self.name = "Tone demo"

    def synth(self, text: str, speed: float) -> np.ndarray:
        t = np.arange(int(self.rate * 0.12 / speed)) / self.rate
        beep = 0.2 * np.sin(2 * np.pi * 660 * t).astype(np.float32)
        gap = np.zeros(int(self.rate * 0.08 / speed), np.float32)
        return np.concatenate([np.concatenate([beep, gap]) for _ in text.split()] or [gap])
