"""Apple Loops playback: decode a loop, fit it to the song tempo and tile it."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import numpy as np

from . import library
from .io import cache_dir, open_audio, resample, write_wav


def _stereo(audio: np.ndarray) -> np.ndarray:
    if audio.shape[1] == 1:
        return np.repeat(audio, 2, axis=1)
    return audio[:, :2]


def _atempo_chain(ratio: float) -> str:
    """ffmpeg's atempo filter accepts 0.5-2.0 per stage; chain stages for more."""
    stages = []
    while ratio > 2.0:
        stages.append(2.0)
        ratio /= 2.0
    while ratio < 0.5:
        stages.append(0.5)
        ratio /= 0.5
    stages.append(ratio)
    return ",".join(f"atempo={s:.6f}" for s in stages)


def _time_stretch(audio: np.ndarray, sample_rate: int, ratio: float, tag: str) -> np.ndarray | None:
    """Change tempo by ``ratio`` without changing pitch, using ffmpeg. Returns
    None when ffmpeg is not available."""
    if not shutil.which("ffmpeg"):
        return None
    digest = hashlib.sha1(f"{tag}|{sample_rate}|{ratio:.6f}".encode()).hexdigest()[:20]
    folder = cache_dir() / "stretched"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{digest}.wav"
    if not out.exists():
        src = folder / f"{digest}.src.wav"
        tmp = folder / f"{digest}.part.wav"
        write_wav(src, audio, sample_rate, bit_depth=24)
        result = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
             "-filter:a", _atempo_chain(ratio), "-c:a", "pcm_s24le", str(tmp)],
            capture_output=True, text=True,
        )  # fmt: skip
        src.unlink(missing_ok=True)
        if result.returncode != 0:
            tmp.unlink(missing_ok=True)
            return None
        tmp.replace(out)
    return _stereo(open_audio(out).read())


class LoopPlayer:
    """Plays one Apple Loop (or any audio file) in time with the song."""

    def __init__(self, info: library.LoopInfo, tempo: float, sample_rate: int = 44100):
        self.info = info
        self.name = info.name
        self.sample_rate = sample_rate
        self.missing: set[str] = set()
        self.notes: list[str] = []

        source = open_audio(info.path)
        audio = _stereo(source.read())
        if source.sample_rate != sample_rate:
            audio = resample(audio, source.sample_rate / sample_rate)

        loop_tempo = info.tempo
        if loop_tempo is None and info.beats:
            loop_tempo = info.beats * 60.0 / (len(audio) / sample_rate)
        self.beats = info.beats
        if loop_tempo and info.beats:
            ratio = tempo / loop_tempo
            if abs(ratio - 1.0) > 0.002:
                stat = Path(info.path).stat()
                stretched = _time_stretch(audio, sample_rate, ratio,
                                          f"{info.path}|{stat.st_mtime_ns}")
                if stretched is not None:
                    audio = stretched
                else:
                    audio = resample(audio, ratio)
                    self.notes.append(
                        f"loop '{info.name}' was pitch-shifted to fit the tempo "
                        "(install ffmpeg to keep its pitch)"
                    )
            # Force the loop to exactly its beat count so repeats stay in time.
            exact = int(round(info.beats * 60.0 / tempo * sample_rate))
            if len(audio) >= exact:
                audio = audio[:exact]
            else:
                audio = np.concatenate([audio, np.zeros((exact - len(audio), 2), np.float32)])
        else:
            self.notes.append(
                f"'{info.name}' has no tempo information, so it plays at its original speed"
            )
        self.audio = audio.astype(np.float32, copy=False)

    def render(self, seconds: float) -> np.ndarray:
        """Return the loop repeated to fill ``seconds``."""
        n = max(1, int(round(seconds * self.sample_rate)))
        if len(self.audio) == 0:
            return np.zeros((n, 2), np.float32)
        repeats = -(-n // len(self.audio))
        out = np.tile(self.audio, (repeats, 1))[:n].copy()
        fade = min(int(0.005 * self.sample_rate), n)
        if fade > 1:
            out[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]
        return out
