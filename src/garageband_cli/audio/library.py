"""Discovery of the sounds installed with GarageBand (and Logic, which shares
the same library): sampler instruments and Apple Loops.

Nothing is bundled with this package. Sounds are read from the user's own
installation at run time.
"""

from __future__ import annotations

import difflib
import os
import re
import struct
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..errors import GBError

INSTRUMENT_ROOTS = [
    "/Library/Application Support/GarageBand/Instrument Library/Sampler/Sampler Instruments",
    "/Library/Application Support/Logic/Sampler Instruments",
    "~/Music/Audio Music Apps/Sampler Instruments",
    "~/Library/Application Support/Logic/Sampler Instruments",
]
SAMPLE_ROOTS = [
    "/Library/Application Support/GarageBand/Instrument Library/Sampler/Sampler Files",
    "/Library/Application Support/Logic/EXS Factory Samples",
    "~/Music/Audio Music Apps/Samples",
]
LOOP_ROOTS = [
    "/Library/Audio/Apple Loops",
    "~/Library/Audio/Apple Loops",
]
GARAGEBAND_APP = "/Applications/GarageBand.app"

_SUFFIXES = (" ios kb", " kb")


def _roots(defaults: list[str], env: str) -> list[Path]:
    paths = [p for p in os.environ.get(env, "").split(os.pathsep) if p]
    if os.environ.get("GB_NO_SYSTEM_LIBRARY"):
        defaults = []
    out = []
    for p in paths + defaults:
        path = Path(p).expanduser()
        if path.is_dir() and path not in out:
            out.append(path)
    return out


def _clean(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip()


def _fold(name: str) -> str:
    return _clean(name).lower()


def _strip_prefix(folder: str) -> str:
    """'01 Acoustic Pianos' -> 'Acoustic Pianos'."""
    return re.sub(r"^\d+\s+", "", folder)


@dataclass
class InstrumentInfo:
    name: str
    path: Path
    category: str
    aliases: list[str] = field(default_factory=list)

    @property
    def is_drum_kit(self) -> bool:
        text = f"{self.category} {self.name}".lower()
        return "drum" in text or "kit" in text or "percussion" in text


@dataclass
class LoopInfo:
    name: str
    path: Path
    beats: int | None = None
    key: str | None = None
    key_type: str | None = None
    genre: str | None = None
    category: str | None = None
    descriptors: str | None = None
    duration: float | None = None  # seconds

    @property
    def tempo(self) -> float | None:
        if self.beats and self.duration:
            return self.beats * 60.0 / self.duration
        return None


# ---------------------------------------------------------------- instruments


@lru_cache(maxsize=1)
def list_instruments() -> tuple[InstrumentInfo, ...]:
    """All sampler instruments found, sorted by name. Earlier roots win on name clashes."""
    found: dict[str, InstrumentInfo] = {}
    for root in _roots(INSTRUMENT_ROOTS, "GB_INSTRUMENT_PATH"):
        for path in sorted(root.rglob("*.exs")):
            name = _clean(path.stem)
            rel = path.relative_to(root).parts[:-1]
            category = " / ".join(_strip_prefix(p) for p in rel) or "General"
            key = _fold(name)
            if key in found:
                if found[key].path.stat().st_size == path.stat().st_size:
                    continue  # the same instrument installed in two places
                name = f"{name} ({_strip_prefix(rel[-1]) if rel else root.name})"
                key = _fold(name)
                if key in found:
                    continue
            aliases = []
            for suffix in _SUFFIXES:
                if key.endswith(suffix):
                    aliases.append(key[: -len(suffix)])
                    break
            found[key] = InstrumentInfo(name, path, category, aliases)
    return tuple(sorted(found.values(), key=lambda i: i.name.lower()))


def find_instrument(query: str) -> InstrumentInfo:
    """Resolve an instrument name. Matching is case-insensitive and falls back to
    aliases, prefixes and substrings as long as the result is unambiguous."""
    instruments = list_instruments()
    q = _fold(query)
    direct = Path(query).expanduser()
    if direct.suffix.lower() == ".exs" and direct.is_file():
        return InstrumentInfo(_clean(direct.stem), direct, "File")
    if not instruments:
        raise GBError(
            f"can't find instrument '{query}': no GarageBand sampler instruments are installed",
            hint="run 'gb doctor' to check your setup, or use a built-in sound like synth:saw",
        )
    for inst in instruments:
        if _fold(inst.name) == q:
            return inst
    matches = [i for i in instruments if q in i.aliases]
    if len(matches) == 1:
        return matches[0]
    for test in (lambda n: n.startswith(q), lambda n: q in n):
        matches = [i for i in instruments if test(_fold(i.name))]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(f'"{m.name}"' for m in matches[:6])
            more = f" and {len(matches) - 6} more" if len(matches) > 6 else ""
            raise GBError(f"instrument '{query}' is ambiguous", hint=f"matches: {names}{more}")
    names = [i.name for i in instruments]
    close = difflib.get_close_matches(query, names, n=3, cutoff=0.5)
    hint = "did you mean " + " or ".join(f'"{c}"' for c in close) + "?" if close else None
    raise GBError(f"can't find instrument '{query}'",
                  hint=hint or "run 'gb instruments' to see what is installed")


@lru_cache(maxsize=1)
def _sample_index() -> dict[str, Path]:
    """File name -> path for every sample under the sample roots."""
    index: dict[str, Path] = {}
    for root in _roots(SAMPLE_ROOTS, "GB_SAMPLE_PATH"):
        for dirpath, _dirs, files in os.walk(root):
            for file_name in files:
                index.setdefault(file_name, Path(dirpath) / file_name)
    return index


def find_sample(folder: str, file_name: str, near: Path | None = None) -> Path | None:
    """Locate a sample referenced by an instrument, searching the library if the
    stored folder is stale."""
    if folder:
        candidate = Path(folder) / file_name
        if candidate.is_file():
            return candidate
    if near is not None:
        for base in (near.parent, near.parent / near.stem):
            candidate = base / file_name
            if candidate.is_file():
                return candidate
    return _sample_index().get(file_name)


# ---------------------------------------------------------------------- loops


def read_loop_info(path: Path) -> LoopInfo:
    """Read Apple Loop metadata from a CAF file without decoding the audio."""
    info = LoopInfo(name=path.stem, path=path)
    sample_rate = None
    frames = None
    pcm_frame_bytes = 0
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"caff":
                return info
            f.seek(8)
            while True:
                header = f.read(12)
                if len(header) < 12:
                    break
                chunk_id, size = header[:4], struct.unpack(">q", header[4:])[0]
                if size < 0:
                    break
                if chunk_id == b"desc":
                    body = f.read(size)
                    sample_rate = struct.unpack(">d", body[:8])[0]
                    if body[8:12] == b"lpcm":
                        pcm_frame_bytes = struct.unpack(">I", body[16:20])[0]
                elif chunk_id == b"pakt":
                    body = f.read(min(size, 24))
                    f.seek(size - len(body), 1)
                    frames = struct.unpack(">q", body[8:16])[0]
                elif chunk_id == b"data" and pcm_frame_bytes:
                    frames = (size - 4) // pcm_frame_bytes
                    f.seek(size, 1)
                elif chunk_id == b"uuid" and size <= 65536:
                    body = f.read(size)
                    _read_loop_tags(body[16:], info)
                else:
                    f.seek(size, 1)
    except (OSError, struct.error):
        return info
    if sample_rate and frames and frames > 0:
        info.duration = frames / sample_rate
    return info


def _read_loop_tags(body: bytes, info: LoopInfo) -> None:
    if len(body) < 4:
        return
    count = struct.unpack(">I", body[:4])[0]
    parts = body[4:].split(b"\0")
    if count > 64 or len(parts) < count * 2:
        return
    tags = {}
    for i in range(count):
        tags[parts[2 * i].decode("utf-8", "replace")] = parts[2 * i + 1].decode("utf-8", "replace")
    if "beat count" in tags and tags["beat count"].isdigit():
        info.beats = int(tags["beat count"]) or None
    info.key = tags.get("key signature") or info.key
    info.key_type = tags.get("key type") or info.key_type
    info.genre = tags.get("genre") or info.genre
    info.category = tags.get("subcategory") or tags.get("category") or info.category
    info.descriptors = tags.get("descriptors") or info.descriptors


@lru_cache(maxsize=1)
def list_loops() -> tuple[LoopInfo, ...]:
    """All Apple Loops found, sorted by name."""
    found: dict[str, LoopInfo] = {}
    for root in _roots(LOOP_ROOTS, "GB_LOOP_PATH"):
        for dirpath, _dirs, files in os.walk(root):
            for file_name in files:
                if file_name.lower().endswith((".caf", ".aif", ".aiff", ".wav")):
                    path = Path(dirpath) / file_name
                    found.setdefault(_fold(path.stem), read_loop_info(path))
    return tuple(sorted(found.values(), key=lambda l: l.name.lower()))


def find_loop(query: str) -> LoopInfo:
    """Resolve a loop by name, or by path to any audio file."""
    direct = Path(query).expanduser()
    if direct.is_file():
        return read_loop_info(direct)
    loops = list_loops()
    q = _fold(query)
    for loop in loops:
        if _fold(loop.name) == q:
            return loop
    matches = [l for l in loops if q in _fold(l.name)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(f'"{m.name}"' for m in matches[:5])
        more = f" and {len(matches) - 5} more" if len(matches) > 5 else ""
        raise GBError(f"loop '{query}' is ambiguous", hint=f"matches: {names}{more}")
    if not loops:
        raise GBError(f"can't find loop '{query}': no Apple Loops are installed",
                      hint="a loop can also be a path to any audio file")
    close = difflib.get_close_matches(query, [l.name for l in loops], n=3, cutoff=0.5)
    hint = "did you mean " + " or ".join(f'"{c}"' for c in close) + "?" if close else None
    raise GBError(f"can't find loop '{query}'",
                  hint=hint or "run 'gb loops' to search what is installed")


def garageband_installed() -> bool:
    return Path(GARAGEBAND_APP).exists()


def clear_caches() -> None:
    list_instruments.cache_clear()
    list_loops.cache_clear()
    _sample_index.cache_clear()
