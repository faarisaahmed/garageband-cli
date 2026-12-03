"""Built-in sounds that need no samples: a small synthesiser and a drum kit.

These make the CLI usable on machines without GarageBand's sound library and
give every song a rhythm section out of the box.
"""

from __future__ import annotations

import numpy as np

from ..errors import GBError
from ..song import DRUMS

TWO_PI = 2.0 * np.pi

#: voice -> (attack, decay, sustain level, release) in seconds.
VOICES: dict[str, tuple[float, float, float, float]] = {
    "sine": (0.005, 0.05, 0.9, 0.12),
    "triangle": (0.005, 0.08, 0.85, 0.12),
    "square": (0.004, 0.08, 0.75, 0.10),
    "saw": (0.004, 0.10, 0.75, 0.12),
    "lead": (0.010, 0.12, 0.80, 0.15),
    "pad": (0.280, 0.40, 0.85, 0.70),
    "pluck": (0.002, 0.00, 1.00, 0.25),
    "bass": (0.004, 0.15, 0.70, 0.10),
    "epiano": (0.003, 0.00, 1.00, 0.25),
    "organ": (0.008, 0.00, 1.00, 0.06),
    "bell": (0.002, 0.00, 1.00, 0.80),
    "strings": (0.120, 0.20, 0.90, 0.35),
}


def _harmonics(freq: float, t: np.ndarray, weights: dict[int, float], sr: int) -> np.ndarray:
    out = np.zeros_like(t)
    phase = TWO_PI * freq * t
    for k, weight in weights.items():
        if k * freq >= sr * 0.45:
            break
        out += weight * np.sin(k * phase)
    return out


def _saw(freq, t, sr, limit=32):
    return _harmonics(freq, t, {k: (2 / np.pi) * (-1) ** (k + 1) / k for k in range(1, limit)}, sr)


def _square(freq, t, sr, limit=32):
    return _harmonics(freq, t, {k: (4 / np.pi) / k for k in range(1, limit, 2)}, sr)


def _triangle(freq, t, sr):
    weights = {k: (8 / np.pi**2) * (-1) ** ((k - 1) // 2) / k**2 for k in range(1, 24, 2)}
    return _harmonics(freq, t, weights, sr)


class SynthInstrument:
    """A simple polyphonic synthesiser. ``render`` returns one stereo note."""

    def __init__(self, voice: str, sample_rate: int = 44100,
                 attack: float | None = None, release: float | None = None):
        voice = voice.lower()
        if voice not in VOICES:
            raise GBError(f"unknown synth voice '{voice}'",
                          hint="built-in voices: " + ", ".join(f"synth:{v}" for v in VOICES))
        self.voice = voice
        self.name = f"synth:{voice}"
        self.sample_rate = sample_rate
        a, d, s, r = VOICES[voice]
        self.adsr = (a if attack is None else attack, d, s, r if release is None else release)
        self.missing: set[str] = set()
        self._notes: dict[tuple[int, int, int], np.ndarray] = {}

    key_range = (0, 127)

    def render(self, pitch: int, velocity: int, seconds: float) -> np.ndarray:
        key = (pitch, velocity, int(round(seconds * 1000)))
        if key in self._notes:
            return self._notes[key]
        sr = self.sample_rate
        attack, decay, sustain, release = self.adsr
        hold = max(1, int(seconds * sr))
        n = hold + int(release * sr)
        t = np.arange(n, dtype=np.float64) / sr
        freq = 440.0 * 2.0 ** ((pitch - 69) / 12.0)
        wave = self._wave(freq, t)

        env = np.full(n, sustain)
        a = min(max(1, int(attack * sr)), n)
        env[:a] = np.linspace(0.0, 1.0, a)
        d = int(decay * sr)
        if d > 0 and a < n:
            stop = min(a + d, n)
            env[a:stop] = np.linspace(1.0, sustain, d)[: stop - a]
        elif d == 0:
            env[a:] = 1.0
        if hold < n:
            level = env[hold - 1]
            env[hold:] = level * np.linspace(1.0, 0.0, n - hold) ** 2
        gain = (velocity / 127.0) ** 1.4 * 0.30
        mono = (wave * env * gain).astype(np.float32)
        out = np.stack([mono, mono], axis=1)
        if len(self._notes) > 2048:
            self._notes.clear()
        self._notes[key] = out
        return out

    def _wave(self, freq: float, t: np.ndarray) -> np.ndarray:
        sr = self.sample_rate
        v = self.voice
        if v == "sine":
            return np.sin(TWO_PI * freq * t)
        if v == "triangle":
            return _triangle(freq, t, sr)
        if v == "square":
            return _square(freq, t, sr) * 0.6
        if v == "saw":
            return _saw(freq, t, sr) * 0.7
        if v == "lead":
            vibrato = 1.0 + 0.004 * np.sin(TWO_PI * 5.5 * t) * np.clip(t * 4.0, 0.0, 1.0)
            phase_t = np.cumsum(vibrato) / sr
            return (_saw(freq, phase_t, sr) * 0.5 + _square(freq, phase_t, sr, 16) * 0.3)
        if v in ("pad", "strings"):
            detune = (0.996, 1.0, 1.004) if v == "pad" else (0.998, 1.0, 1.002)
            limit = 14 if v == "pad" else 24
            wave = sum(_saw(freq * x, t, sr, limit) for x in detune) / 3.0
            if v == "strings":
                wave *= 1.0 + 0.05 * np.sin(TWO_PI * 5.0 * t)
            return wave * 0.8
        if v == "pluck":
            out = np.zeros_like(t)
            phase = TWO_PI * freq * t
            for k in range(1, 20):
                if k * freq >= sr * 0.45:
                    break
                out += np.sin(k * phase) / k * np.exp(-t * (1.5 + 1.2 * k))
            return out * 1.2
        if v == "bass":
            sub = np.sin(TWO_PI * freq * t)
            return (_saw(freq, t, sr, 10) * 0.6 + sub * 0.6) * np.exp(-t * 0.8)
        if v == "epiano":
            phase = TWO_PI * freq * t
            index = 1.6 * np.exp(-t * 4.0) + 0.25
            tine = 0.25 * np.sin(14.0 * phase) * np.exp(-t * 18.0)
            return (np.sin(phase + index * np.sin(phase)) + tine) * np.exp(-t * 1.1)
        if v == "organ":
            weights = {1: 1.0, 2: 0.8, 3: 0.55, 4: 0.4, 6: 0.25, 8: 0.2}
            return _harmonics(freq, t, weights, sr) * 0.4
        if v == "bell":
            phase = TWO_PI * freq * t
            index = 3.5 * np.exp(-t * 2.0)
            return np.sin(phase + index * np.sin(3.5 * phase)) * np.exp(-t * 2.2)
        raise AssertionError(v)


# ---------------------------------------------------------------------- drums


def _noise_band(n: int, sr: int, rng, low: float = 0.0, high: float | None = None) -> np.ndarray:
    """White noise restricted to a frequency band."""
    noise = rng.standard_normal(n)
    spectrum = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    mask = np.ones_like(freqs)
    if low:
        mask *= 1.0 / (1.0 + (low / np.maximum(freqs, 1.0)) ** 6)
    if high:
        mask *= 1.0 / (1.0 + (freqs / high) ** 6)
    out = np.fft.irfft(spectrum * mask, n)
    return out / (np.max(np.abs(out)) + 1e-9)


def _sweep(n: int, sr: int, f_start: float, f_end: float, rate: float) -> np.ndarray:
    t = np.arange(n) / sr
    freq = f_end + (f_start - f_end) * np.exp(-t * rate)
    return np.sin(TWO_PI * np.cumsum(freq) / sr)


def _drum(name: str, sr: int, rng) -> np.ndarray:
    def t(seconds):
        n = int(seconds * sr)
        return n, np.arange(n) / sr

    if name == "kick":
        n, x = t(0.45)
        click = _noise_band(n, sr, rng, high=3000) * np.exp(-x * 400) * 0.25
        return _sweep(n, sr, 160, 48, 28) * np.exp(-x * 9) + click
    if name == "snare":
        n, x = t(0.30)
        tone = (_sweep(n, sr, 240, 180, 30) + 0.5 * _sweep(n, sr, 420, 330, 30)) * np.exp(-x * 22)
        return tone * 0.5 + _noise_band(n, sr, rng, low=1200, high=9000) * np.exp(-x * 17) * 0.8
    if name == "rim":
        n, x = t(0.08)
        return (np.sin(TWO_PI * 1700 * x) + np.sin(TWO_PI * 420 * x)) * np.exp(-x * 90) * 0.6
    if name == "clap":
        n, x = t(0.30)
        env = np.zeros(n)
        for delay in (0.0, 0.011, 0.023):
            start = int(delay * sr)
            env[start:] += np.exp(-(x[: n - start]) * 160)
        env += np.exp(-np.maximum(x - 0.03, 0) * 22) * (x > 0.03) * 0.6
        return _noise_band(n, sr, rng, low=900, high=4500) * env * 0.6
    if name in ("hat", "ohat"):
        n, x = t(0.07 if name == "hat" else 0.40)
        metal = sum(np.sign(np.sin(TWO_PI * f * x)) for f in (3271, 4135, 5433, 6790, 8217, 9911))
        noise = _noise_band(n, sr, rng, low=7000) + 0.12 * metal / 6
        return noise * np.exp(-x * (70 if name == "hat" else 9)) * 0.45
    if name in ("tom1", "tom2", "tom3"):
        base = {"tom1": 190, "tom2": 140, "tom3": 95}[name]
        n, x = t(0.45)
        return (_sweep(n, sr, base * 1.5, base, 18) * np.exp(-x * 9)
                + _noise_band(n, sr, rng, high=2500) * np.exp(-x * 60) * 0.2) * 0.9
    if name in ("crash", "ride"):
        n, x = t(1.8 if name == "crash" else 1.0)
        partials = (2970, 3811, 4603, 5477, 6791, 8101) if name == "crash" else (3301, 4973, 6599)
        metal = sum(np.sin(TWO_PI * f * x) for f in partials) / len(partials)
        noise = _noise_band(n, sr, rng, low=3500 if name == "crash" else 5000)
        mix = noise * 0.8 + metal * 0.3 if name == "crash" else noise * 0.35 + metal * 0.45
        return mix * np.exp(-x * (2.6 if name == "crash" else 4.5)) * 0.5
    if name == "cowbell":
        n, x = t(0.30)
        tone = np.sign(np.sin(TWO_PI * 540 * x)) + np.sign(np.sin(TWO_PI * 800 * x))
        return tone * np.exp(-x * 14) * 0.2
    if name == "tamb":
        n, x = t(0.20)
        return _noise_band(n, sr, rng, low=6000) * np.exp(-x * 28) * 0.4
    if name == "shaker":
        n, x = t(0.12)
        env = np.minimum(x / 0.02, 1.0) * np.exp(-np.maximum(x - 0.02, 0) * 45)
        return _noise_band(n, sr, rng, low=5000, high=12000) * env * 0.35
    raise GBError(f"unknown drum '{name}'")


_DRUM_PAN = {"hat": 0.25, "ohat": 0.25, "tom1": -0.3, "tom2": 0.0, "tom3": 0.35, "crash": -0.3,
             "ride": 0.35, "cowbell": 0.2, "tamb": -0.25, "shaker": 0.3, "clap": 0.05}


class DrumKit:
    """A synthesised drum kit covering the built-in drum names."""

    name = "drums"

    def __init__(self, sample_rate: int = 44100):
        self.sample_rate = sample_rate
        self.missing: set[str] = set()
        self._base: dict[str, np.ndarray] = {}

    def hit(self, drum: str, velocity: int) -> np.ndarray:
        if drum not in self._base:
            index = list(DRUMS).index(drum) if drum in DRUMS else 99
            rng = np.random.default_rng(1000 + index)
            mono = _drum(drum, self.sample_rate, rng).astype(np.float32)
            fade = min(64, len(mono))
            mono[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
            pan = _DRUM_PAN.get(drum, 0.0)
            left = np.cos((pan + 1) * np.pi / 4) * np.sqrt(2)
            right = np.sin((pan + 1) * np.pi / 4) * np.sqrt(2)
            self._base[drum] = np.stack([mono * left, mono * right], axis=1).astype(np.float32)
        gain = (velocity / 127.0) ** 1.5 * 0.9
        return self._base[drum] * gain
