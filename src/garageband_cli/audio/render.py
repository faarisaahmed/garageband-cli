"""The mixer: turns a Song into audio."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from ..errors import GBError
from ..song import DRUMS, Song, Track
from . import library
from .loops import LoopPlayer
from .sampler import SamplerInstrument
from .synth import DrumKit, SynthInstrument

TAIL_SECONDS = 2.5
PEAK = 10 ** (-1.0 / 20)  # -1 dBFS

#: Built-in voices used when a GarageBand instrument is missing and fallback is on.
_FALLBACKS = [
    ("bass", "bass"), ("organ", "organ"), ("string", "strings"), ("pad", "pad"),
    ("guitar", "pluck"), ("strat", "pluck"), ("pipa", "pluck"), ("koto", "pluck"),
    ("harp", "pluck"), ("bell", "bell"), ("flute", "sine"), ("clarinet", "triangle"),
    ("horn", "triangle"), ("brass", "saw"), ("trumpet", "saw"), ("sax", "saw"),
    ("erhu", "lead"), ("violin", "strings"), ("piano", "epiano"), ("grand", "epiano"),
]  # fmt: skip


@dataclass
class TrackReport:
    name: str
    kind: str
    instrument: str
    notes: int
    peak: float = 0.0


@dataclass
class RenderResult:
    audio: np.ndarray  # (frames, 2) float32
    sample_rate: int
    stems: dict[str, np.ndarray] = field(default_factory=dict)
    tracks: list[TrackReport] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def seconds(self) -> float:
        return len(self.audio) / self.sample_rate


def _fallback_voice(name: str) -> str:
    lowered = name.lower()
    for keyword, voice in _FALLBACKS:
        if keyword in lowered:
            return voice
    return "epiano"


def build_instrument(track: Track, sample_rate: int, fallback: bool, notes: list[str]):
    """Create the sound source for an instrument or drum track."""
    name = track.instrument
    if track.kind == "drums" and name == "drums":
        return DrumKit(sample_rate)
    if name.lower().startswith("synth:"):
        return SynthInstrument(name.split(":", 1)[1], sample_rate, track.attack, track.release)
    try:
        info = library.find_instrument(name)
        return SamplerInstrument(info, sample_rate, track.articulation, track.attack,
                                 track.release)
    except GBError as exc:
        if not fallback:
            if exc.hint and "gb instruments" not in exc.hint:
                exc.hint += "  (or pass --fallback to use a built-in sound instead)"
            raise
        if track.kind == "drums":
            notes.append(f"drum kit '{name}' not found; track '{track.name}' uses the built-in kit")
            return DrumKit(sample_rate)
        voice = _fallback_voice(name)
        notes.append(f"instrument '{name}' not found; track '{track.name}' uses synth:{voice}")
        return SynthInstrument(voice, sample_rate, track.attack, track.release)


def _pan_gains(pan: float) -> tuple[float, float]:
    """Constant-power pan, unity at centre."""
    angle = (max(-1.0, min(1.0, pan)) + 1.0) * np.pi / 4
    return float(np.cos(angle) * np.sqrt(2)), float(np.sin(angle) * np.sqrt(2))


def _add(buffer: np.ndarray, start: int, audio: np.ndarray) -> None:
    if start >= len(buffer) or len(audio) == 0:
        return
    end = min(len(buffer), start + len(audio))
    buffer[start:end] += audio[: end - start]


def _render_track(song: Song, track: Track, frames: int, sr: int, fallback: bool,
                  notes: list[str]) -> tuple[np.ndarray, str, int]:
    buffer = np.zeros((frames, 2), dtype=np.float32)
    count = 0
    if track.kind == "loop":
        player = LoopPlayer(library.find_loop(track.instrument), song.tempo, sr)
        notes.extend(player.notes)
        for event in track.events:
            start = song.seconds(event.start, swing=False)
            seconds = song.seconds(event.end, swing=False) - start
            _add(buffer, int(round(start * sr)), player.render(seconds))
            count += 1
        return buffer, player.name, count

    instrument = build_instrument(track, sr, fallback, notes)
    is_kit = isinstance(instrument, DrumKit)
    low, high = getattr(instrument, "key_range", (0, 127))
    out_of_range = 0
    silent = 0
    spare_kit: DrumKit | None = None
    substituted: set[str] = set()
    for event in track.events:
        start = song.seconds(event.start)
        seconds = max(0.02, song.seconds(event.end) - start)
        if event.drum is not None:
            if is_kit:
                audio = instrument.hit(event.drum, event.velocity)
            else:
                # Let sampled drums ring out instead of cutting them at the step length.
                audio = instrument.render(DRUMS[event.drum][0], event.velocity, 4.0)
                if len(audio) == 0:
                    # The kit has no sample on this key; borrow the built-in drum.
                    spare_kit = spare_kit or DrumKit(sr)
                    audio = spare_kit.hit(event.drum, event.velocity)
                    substituted.add(event.drum)
        elif event.pitch is not None:
            if is_kit:
                continue
            if not low <= event.pitch <= high:
                out_of_range += 1
            audio = instrument.render(event.pitch, event.velocity, seconds)
        else:
            continue
        if len(audio) == 0:
            silent += 1
            continue
        _add(buffer, int(round(start * sr)), audio)
        count += 1
    if instrument.missing:
        some = ", ".join(sorted(instrument.missing)[:3])
        notes.append(f"'{instrument.name}' is missing {len(instrument.missing)} sample file(s) "
                     f"({some}{'...' if len(instrument.missing) > 3 else ''}); open the "
                     "instrument once in GarageBand to download its sounds")
    if substituted:
        notes.append(f"'{instrument.name}' has no {', '.join(sorted(substituted))}; "
                     "the built-in drum sound was used instead")
    if silent:
        detail = ""
        if out_of_range:
            from ..theory import midi_to_note
            detail = f" (its range is {midi_to_note(low)} to {midi_to_note(high)})"
        notes.append(f"{silent} note(s) on track '{track.name}' made no sound with "
                     f"'{instrument.name}'{detail}")
    return buffer, instrument.name, count


def _reverb_ir(sr: int, seconds: float = 1.8) -> np.ndarray:
    """A synthetic stereo room impulse response."""
    rng = np.random.default_rng(42)
    n = int(seconds * sr)
    t = np.arange(n) / sr
    ir = rng.standard_normal((n, 2)) * np.exp(-t / 0.32)[:, None]
    # Darken the tail: high frequencies die away first.
    spectrum = np.fft.rfft(ir, axis=0)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    spectrum *= (1.0 / (1.0 + (freqs / 4500.0) ** 2))[:, None]
    spectrum *= (1.0 / (1.0 + (120.0 / np.maximum(freqs, 1.0)) ** 2))[:, None]
    ir = np.fft.irfft(spectrum, n, axis=0)
    predelay = int(0.012 * sr)
    ir = np.concatenate([np.zeros((predelay, 2)), ir])
    ir /= np.sqrt(np.sum(ir**2, axis=0, keepdims=True)) + 1e-12
    return ir.astype(np.float32)


def _convolve(audio: np.ndarray, ir: np.ndarray) -> np.ndarray:
    n = len(audio) + len(ir) - 1
    size = 1 << (n - 1).bit_length()
    out = np.empty((len(audio), audio.shape[1]), dtype=np.float32)
    for ch in range(audio.shape[1]):
        wet = np.fft.irfft(np.fft.rfft(audio[:, ch], size) * np.fft.rfft(ir[:, ch], size), size)
        out[:, ch] = wet[: len(audio)]
    return out


def render_song(
    song: Song,
    sample_rate: int = 44100,
    *,
    fallback: bool = False,
    normalize: bool = True,
    stems: bool = False,
    bars: tuple[int, int] | None = None,
    only: set[str] | None = None,
    progress: Callable[[TrackReport], None] | None = None,
) -> RenderResult:
    """Render a song to stereo audio.

    ``bars`` is an inclusive 1-based bar range to keep, e.g. ``(5, 8)``.
    ``only`` limits the render to the named tracks.
    ``fallback`` substitutes built-in sounds for instruments that are not installed.
    """
    if bars:
        first, last = bars
        if not 1 <= first <= last <= song.bars:
            raise GBError(f"--bars {first}-{last} is outside the song (it has {song.bars} bars)")
    if only:
        unknown = sorted(only - {t.name for t in song.tracks})
        if unknown:
            raise GBError(f"no track named '{unknown[0]}'",
                          hint="tracks: " + ", ".join(t.name for t in song.tracks))
    sr = sample_rate
    music_frames = int(round(song.duration_seconds * sr))
    frames = music_frames + int(TAIL_SECONDS * sr)
    result = RenderResult(np.zeros((frames, 2), np.float32), sr)

    buffers: list[tuple[Track, np.ndarray]] = []
    for track in song.tracks:
        if track.mute or not track.events or (only and track.name not in only):
            continue
        try:
            buffer, instrument_name, count = _render_track(song, track, frames, sr, fallback,
                                                           result.notes)
        except GBError as exc:
            where = f"track '{track.name}'" + (f" (line {track.line})" if track.line else "")
            raise GBError(f"{where}: {exc.message}", exc.hint) from None
        left, right = _pan_gains(track.pan)
        buffer[:, 0] *= track.volume * left
        buffer[:, 1] *= track.volume * right
        report = TrackReport(track.name, track.kind, instrument_name, count,
                             float(np.max(np.abs(buffer))) if count else 0.0)
        result.tracks.append(report)
        if progress:
            progress(report)
        buffers.append((track, buffer))

    if not buffers:
        raise GBError("nothing to render: every track is empty or muted")

    dry = np.zeros((frames, 2), np.float32)
    send = np.zeros((frames, 2), np.float32)
    any_send = False
    for track, buffer in buffers:
        dry += buffer
        amount = song.reverb if track.reverb is None else track.reverb
        if track.kind == "loop" and track.reverb is None:
            amount = 0.0  # loops are already produced
        if amount > 0:
            send += buffer * amount
            any_send = True

    ir = _reverb_ir(sr) if any_send else None
    mix = dry + _convolve(send, ir) * 0.9 if ir is not None else dry

    gain = 1.0
    peak = float(np.max(np.abs(mix)))
    if peak > 0 and (normalize or peak > PEAK):
        gain = PEAK / peak
    mix *= gain

    def trim(audio: np.ndarray) -> np.ndarray:
        if bars:
            first, last = bars
            start = int(round(song.seconds((first - 1) * song.bar_beats, swing=False) * sr))
            stop = int(round(song.seconds(last * song.bar_beats, swing=False) * sr))
            audio = audio[start : stop + int(0.5 * sr)].copy()
        fade = min(int(0.4 * sr), len(audio))
        if fade > 1:
            audio[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None] ** 2
        return audio

    # Drop the tail if it is silent.
    if not bars:
        loud = np.nonzero(np.max(np.abs(mix), axis=1) > 1e-4)[0]
        end = max(music_frames, int(loud[-1]) + int(0.2 * sr)) if len(loud) else music_frames
        end = min(frames, end)
        mix = mix[:end]
    else:
        end = frames

    result.audio = trim(mix)
    if stems:
        for track, buffer in buffers:
            stem = buffer
            amount = song.reverb if track.reverb is None else track.reverb
            if track.kind == "loop" and track.reverb is None:
                amount = 0.0
            if amount > 0 and ir is not None:
                stem = stem + _convolve(stem * amount, ir) * 0.9
            result.stems[track.name] = trim((stem * gain)[:end])
    return result
