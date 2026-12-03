"""Audio file I/O.

Uncompressed WAV, AIFF/AIFC and CAF files are read directly (and partially, so
GarageBand's very large consolidated sample files are never loaded whole).
Anything compressed, such as AAC Apple Loops, is decoded once with ``afconvert``
(built into macOS) or ``ffmpeg`` and cached.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..errors import GBError


class UnsupportedAudio(Exception):
    """The file is not uncompressed PCM that we can read directly."""


def cache_dir() -> Path:
    override = os.environ.get("GB_CACHE_DIR")
    if override:
        base = Path(override)
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches" / "garageband-cli"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "garageband-cli"
    base.mkdir(parents=True, exist_ok=True)
    return base


@dataclass
class PCMSource:
    """An uncompressed audio file whose frames can be read on demand."""

    path: Path
    sample_rate: int
    channels: int
    frames: int
    data_offset: int
    sample_width: int  # bytes per sample
    big_endian: bool
    is_float: bool
    unsigned: bool = False

    def read(self, start: int = 0, count: int | None = None) -> np.ndarray:
        """Read frames as float32 in [-1, 1] with shape (frames, channels)."""
        start = max(0, min(start, self.frames))
        if count is None:
            count = self.frames - start
        count = max(0, min(count, self.frames - start))
        width, ch = self.sample_width, self.channels
        with open(self.path, "rb") as f:
            f.seek(self.data_offset + start * width * ch)
            raw = f.read(count * width * ch)
        n = len(raw) // (width * ch)
        raw = raw[: n * width * ch]
        order = ">" if self.big_endian else "<"
        if self.is_float:
            data = np.frombuffer(raw, dtype=f"{order}f{width}").astype(np.float32)
        elif width == 1:
            if self.unsigned:
                data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
            else:
                data = np.frombuffer(raw, dtype=np.int8).astype(np.float32) / 128.0
        elif width == 2:
            data = np.frombuffer(raw, dtype=f"{order}i2").astype(np.float32) / 32768.0
        elif width == 3:
            b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
            if self.big_endian:
                value = (b[:, 0] << 16) | (b[:, 1] << 8) | b[:, 2]
            else:
                value = (b[:, 2] << 16) | (b[:, 1] << 8) | b[:, 0]
            value = np.where(value >= 1 << 23, value - (1 << 24), value)
            data = value.astype(np.float32) / float(1 << 23)
        elif width == 4:
            data = np.frombuffer(raw, dtype=f"{order}i4").astype(np.float32) / float(1 << 31)
        else:
            raise GBError(f"unsupported sample width ({width * 8}-bit) in {self.path}")
        return data.reshape(n, ch)


def _open_wav(path: Path, f) -> PCMSource:
    f.seek(12)
    fmt = None
    while True:
        header = f.read(8)
        if len(header) < 8:
            break
        chunk_id, size = header[:4], struct.unpack("<I", header[4:])[0]
        if chunk_id == b"fmt ":
            fmt = f.read(size)
            if size % 2:
                f.seek(1, 1)
        elif chunk_id == b"data":
            if fmt is None:
                break
            tag, channels, rate, _, block_align, bits = struct.unpack("<HHIIHH", fmt[:16])
            if tag == 0xFFFE and len(fmt) >= 26:
                tag = struct.unpack("<H", fmt[24:26])[0]
            if tag not in (1, 3) or channels < 1:
                raise UnsupportedAudio(path)
            width = (bits + 7) // 8
            offset = f.tell()
            remaining = os.path.getsize(path) - offset
            size = min(size, remaining) if size else remaining
            return PCMSource(path, rate, channels, size // (width * channels), offset, width,
                             big_endian=False, is_float=(tag == 3), unsigned=(width == 1))
        else:
            f.seek(size + (size % 2), 1)
    raise UnsupportedAudio(path)


def _extended_to_float(data: bytes) -> float:
    exponent, mantissa = struct.unpack(">HQ", data)
    sign = -1.0 if exponent & 0x8000 else 1.0
    exponent &= 0x7FFF
    if exponent == 0 and mantissa == 0:
        return 0.0
    return sign * mantissa * 2.0 ** (exponent - 16383 - 63)


def _open_aiff(path: Path, f, form_type: bytes) -> PCMSource:
    f.seek(12)
    comm = None
    while True:
        header = f.read(8)
        if len(header) < 8:
            break
        chunk_id, size = header[:4], struct.unpack(">I", header[4:])[0]
        if chunk_id == b"COMM":
            comm = f.read(size)
            if size % 2:
                f.seek(1, 1)
        elif chunk_id == b"SSND":
            if comm is None:
                # COMM may follow SSND; remember where we are and keep scanning.
                ssnd_at = f.tell()
                f.seek(size + (size % 2), 1)
                rest = f.read(8)
                while len(rest) == 8 and rest[:4] != b"COMM":
                    f.seek(struct.unpack(">I", rest[4:])[0], 1)
                    rest = f.read(8)
                if len(rest) < 8:
                    break
                comm = f.read(struct.unpack(">I", rest[4:])[0])
                f.seek(ssnd_at)
            channels, frames, bits = struct.unpack(">hIh", comm[:8])
            rate = int(round(_extended_to_float(comm[8:18])))
            big, is_float = True, False
            if form_type == b"AIFC":
                compression = comm[18:22]
                if compression in (b"NONE", b"twos"):
                    pass
                elif compression == b"sowt":
                    big = False
                elif compression in (b"fl32", b"FL32"):
                    is_float = True
                else:
                    raise UnsupportedAudio(path)
            offset = struct.unpack(">I", f.read(4))[0]
            f.read(4)
            return PCMSource(path, rate, channels, frames, f.tell() + offset, (bits + 7) // 8,
                             big_endian=big, is_float=is_float)
        else:
            f.seek(size + (size % 2), 1)
    raise UnsupportedAudio(path)


def _open_caf(path: Path, f) -> PCMSource:
    f.seek(8)
    desc = None
    while True:
        header = f.read(12)
        if len(header) < 12:
            break
        chunk_id, size = header[:4], struct.unpack(">q", header[4:])[0]
        if chunk_id == b"desc":
            desc = f.read(size)
        elif chunk_id == b"data":
            if desc is None:
                break
            rate, fmt, flags, bytes_per_packet, _, channels, bits = struct.unpack(
                ">d4sIIIII", desc[:32]
            )
            if fmt != b"lpcm" or channels < 1:
                raise UnsupportedAudio(path)
            offset = f.tell() + 4  # skip the edit count
            if size < 0:
                size = os.path.getsize(path) - f.tell()
            width = (bits + 7) // 8
            frames = (size - 4) // (width * channels)
            return PCMSource(path, int(round(rate)), channels, frames, offset, width,
                             big_endian=not (flags & 2), is_float=bool(flags & 1))
        else:
            if size < 0:
                break
            f.seek(size, 1)
    raise UnsupportedAudio(path)


def open_pcm(path: str | Path) -> PCMSource:
    """Open an uncompressed WAV, AIFF or CAF file. Raises UnsupportedAudio otherwise."""
    path = Path(path)
    with open(path, "rb") as f:
        magic = f.read(12)
        try:
            if magic[:4] == b"RIFF" and magic[8:12] == b"WAVE":
                return _open_wav(path, f)
            if magic[:4] == b"FORM" and magic[8:12] in (b"AIFF", b"AIFC"):
                return _open_aiff(path, f, magic[8:12])
            if magic[:4] == b"caff":
                return _open_caf(path, f)
        except struct.error:
            pass
    raise UnsupportedAudio(path)


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def decode_to_wav(path: str | Path) -> Path:
    """Decode any audio file to a cached 16-bit WAV and return its path."""
    path = Path(path)
    stat = path.stat()
    digest = hashlib.sha1(f"{path}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()[:20]
    out = cache_dir() / "decoded" / f"{digest}.wav"
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part.wav")
    errors = []
    if shutil.which("afconvert"):
        result = _run(["afconvert", "-f", "WAVE", "-d", "LEI16", str(path), str(tmp)])
        if result.returncode == 0:
            tmp.replace(out)
            return out
        errors.append(result.stderr.strip())
    if shutil.which("ffmpeg"):
        result = _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path),
                       "-c:a", "pcm_s16le", str(tmp)])
        if result.returncode == 0:
            tmp.replace(out)
            return out
        errors.append(result.stderr.strip())
    tmp.unlink(missing_ok=True)
    detail = "; ".join(e for e in errors if e) or "no decoder found"
    raise GBError(f"can't decode {path.name}: {detail}",
                  hint="compressed audio needs afconvert (built into macOS) or ffmpeg")


def open_audio(path: str | Path) -> PCMSource:
    """Open any audio file, decoding it to a cached WAV first if it is compressed."""
    try:
        return open_pcm(path)
    except UnsupportedAudio:
        return open_pcm(decode_to_wav(path))
    except FileNotFoundError:
        raise GBError(f"audio file not found: {path}") from None


def write_wav(path: str | Path, audio: np.ndarray, sample_rate: int, bit_depth: int = 16) -> Path:
    """Write float audio with shape (frames, channels) as a PCM WAV file."""
    path = Path(path)
    if audio.ndim == 1:
        audio = audio[:, None]
    frames, channels = audio.shape
    clipped = np.clip(audio, -1.0, 1.0)
    if bit_depth == 16:
        rng = np.random.default_rng(0)
        dither = (rng.random(clipped.shape) - rng.random(clipped.shape)) / 32768.0
        data = np.round((clipped + dither) * 32767.0).clip(-32768, 32767).astype("<i2").tobytes()
    elif bit_depth == 24:
        ints = np.round(clipped * 8388607.0).astype("<i4")
        data = ints.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    elif bit_depth == 32:
        data = clipped.astype("<f4").tobytes()
    else:
        raise GBError(f"unsupported bit depth {bit_depth} (use 16, 24 or 32)")
    width = bit_depth // 8
    tag = 3 if bit_depth == 32 else 1
    fmt = struct.pack("<HHIIHH", tag, channels, sample_rate, sample_rate * channels * width,
                      channels * width, bit_depth)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE")
        f.write(b"fmt " + struct.pack("<I", len(fmt)) + fmt)
        f.write(b"data" + struct.pack("<I", len(data)))
        f.write(data)
    return path


#: Output formats other than WAV -> (extension, afconvert args, ffmpeg args).
ENCODERS: dict[str, tuple[list[str] | None, list[str] | None]] = {
    ".mp3": (None, ["-c:a", "libmp3lame", "-q:a", "2"]),
    ".m4a": (["-f", "m4af", "-d", "aac", "-b", "256000"], ["-c:a", "aac", "-b:a", "256k"]),
    ".flac": (["-f", "flac", "-d", "flac"], ["-c:a", "flac"]),
    ".aiff": (["-f", "AIFF", "-d", "BEI16"], ["-c:a", "pcm_s16be"]),
    ".aif": (["-f", "AIFF", "-d", "BEI16"], ["-c:a", "pcm_s16be"]),
    ".ogg": (None, ["-c:a", "libvorbis", "-q:a", "6"]),
}
OUTPUT_FORMATS = (".wav", *ENCODERS)


def encode(wav_path: Path, out_path: Path) -> Path:
    """Convert a WAV file to the format implied by ``out_path``'s extension."""
    ext = out_path.suffix.lower()
    if ext not in ENCODERS:
        raise GBError(f"unsupported output format '{ext}'",
                      hint="supported: " + " ".join(OUTPUT_FORMATS))
    afconvert_args, ffmpeg_args = ENCODERS[ext]
    errors = []
    if ffmpeg_args and shutil.which("ffmpeg"):
        result = _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                       *ffmpeg_args, str(out_path)])
        if result.returncode == 0:
            return out_path
        errors.append(result.stderr.strip())
    if afconvert_args and shutil.which("afconvert"):
        result = _run(["afconvert", *afconvert_args, str(wav_path), str(out_path)])
        if result.returncode == 0:
            return out_path
        errors.append(result.stderr.strip())
    if errors:
        raise GBError(f"encoding {out_path.name} failed: " + "; ".join(e for e in errors if e))
    needs = "ffmpeg" if afconvert_args is None else "ffmpeg or afconvert"
    raise GBError(f"writing {ext} files needs {needs}",
                  hint="install it with: brew install ffmpeg   (or render to .wav instead)")


def resample(audio: np.ndarray, ratio: float) -> np.ndarray:
    """Resample by linear interpolation. ``ratio`` > 1 plays faster (fewer frames)."""
    if abs(ratio - 1.0) < 1e-9 or len(audio) < 2:
        return audio
    n = max(1, int(len(audio) / ratio))
    pos = np.arange(n, dtype=np.float64) * ratio
    i0 = np.minimum(pos.astype(np.int64), len(audio) - 2)
    frac = (pos - i0).astype(np.float32)[:, None]
    return audio[i0] * (1.0 - frac) + audio[i0 + 1] * frac
