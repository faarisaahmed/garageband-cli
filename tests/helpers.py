"""Builders for synthetic audio and EXS instrument files used by the tests."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

from garageband_cli.audio.io import write_wav

SR = 44100


def sine(freq: float, seconds: float = 1.0, sr: int = SR, amp: float = 0.5) -> np.ndarray:
    t = np.arange(int(seconds * sr)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def dominant_freq(audio: np.ndarray, sr: int = SR) -> float:
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    spectrum = np.abs(np.fft.rfft(mono * np.hanning(len(mono))))
    return float(np.fft.rfftfreq(len(mono), 1 / sr)[spectrum.argmax()])


def _chunk(kind: int, name: str, body: bytes, flagged: bool = False) -> bytes:
    sig = 0x00000101 | (kind << 24)
    size = len(body)
    if flagged:
        sig |= 0x80000000
        size |= 0x8000
    header = struct.pack("<IIII", sig, size, 0, 0x40) + b"TBOS"
    return header + name.encode().ljust(64, b"\0") + body


def zone_body(root=60, key_low=0, key_high=127, sample=0, group=0, start=0, end=0,
              loop=None, vel=None, volume=0, one_shot=False) -> bytes:
    body = bytearray(108)
    opts = (1 if one_shot else 0) | (0x08 if vel else 0)
    struct.pack_into("BbbbbBBB", body, 0, opts, root, 0, 0, volume, 0, key_low, key_high)
    if vel:
        body[9], body[10] = vel
    loop_start, loop_end = loop or (0, 0)
    struct.pack_into("<iiii", body, 12, start, end, loop_start, loop_end)
    body[33] = 1 if loop else 0
    struct.pack_into("<iI", body, 88, group, sample)
    return bytes(body)


def group_body(volume=0, vel=(0, 127), rr_prev=-1) -> bytes:
    body = bytearray(120)
    struct.pack_into("bb", body, 0, volume, 0)
    body[5], body[6] = vel
    struct.pack_into("<i", body, 80, rr_prev)
    return bytes(body)


def sample_body(folder: str, file_name: str, frames: int, sr: int = SR, channels: int = 1) -> bytes:
    body = bytearray(592)
    struct.pack_into("<iiiii", body, 0, 44, frames, sr, 16, channels)
    body[80 : 80 + len(folder)] = folder.encode()
    body[336 : 336 + len(file_name)] = file_name.encode()
    return bytes(body)


def write_exs(path: Path, zones: list[tuple[str, bytes]], groups: list[tuple[str, bytes]],
              samples: list[tuple[str, bytes]], flagged: bool = False) -> Path:
    data = _chunk(0, path.stem, bytes(40), flagged)
    for name, body in zones:
        data += _chunk(1, name, body, flagged)
    for name, body in groups:
        data += _chunk(2, name, body, flagged)
    for name, body in samples:
        data += _chunk(3, name, body, flagged)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def make_instrument(root: Path, name: str = "Test Tone", flagged: bool = False) -> Path:
    """A one-zone looped instrument whose sample is a 440 Hz sine (root A4 = 69)."""
    folder = root / "samples"
    folder.mkdir(parents=True, exist_ok=True)
    tone = sine(440.0, 1.0)
    write_wav(folder / "tone.wav", tone, SR)
    return write_exs(
        root / "instruments" / f"{name}.exs",
        zones=[("Zone 1", zone_body(root=69, end=len(tone), loop=(4410, 4410 + 4410)))],
        groups=[("Main", group_body())],
        samples=[("tone.wav", sample_body(str(folder), "tone.wav", len(tone)))],
        flagged=flagged,
    )
