"""Plays GarageBand's EXS sampler instruments."""

from __future__ import annotations

from collections import OrderedDict

import numpy as np

from ..errors import GBError
from . import library
from .exs import ExsInstrument, Zone, parse_exs
from .io import PCMSource, open_audio

# Group names that suggest an articulation other than a plain sustained note.
_SPECIAL = (
    "stac", "trim", "slide", "hammer", "pull", "mute", "release", "rel ", "noise", "fall",
    "trans", "fx", "harm", "trem", "trill", "gliss", "bend", "scrape", "squeak", "fret",
    "ghost", "dead", "pedal", "note off", "key off", "keyoff", "tap", "picks", "chords",
    "cresc", "_cre", "horse", "dummy", "no dampers", "splash", "foot", "stop",
)  # fmt: skip
_PLAIN = ("sus", "main", "open", "tutti", "legato", "norm")

_MAX_ZONES_PER_NOTE = 4
_ZONE_CACHE_BYTES = 256 * 1024 * 1024


class SamplerInstrument:
    """A playable sampler instrument.

    ``render(pitch, velocity, seconds)`` returns stereo float32 audio for one
    note, including its release tail.
    """

    def __init__(
        self,
        info: library.InstrumentInfo,
        sample_rate: int = 44100,
        articulation: str | None = None,
        attack: float | None = None,
        release: float | None = None,
    ):
        self.info = info
        self.name = info.name
        self.sample_rate = sample_rate
        self.articulation = articulation.lower() if articulation else None
        self.attack = 0.003 if attack is None else attack
        self.release = 0.3 if release is None else release
        self.exs: ExsInstrument = parse_exs(info.path)
        if not self.exs.zones:
            raise GBError(f"instrument '{info.name}' has no playable zones")
        self._sources: dict[int, PCMSource | None] = {}
        self._zone_audio: OrderedDict[int, np.ndarray] = OrderedDict()
        self._zone_bytes = 0
        self._choice: dict[tuple[int, int], list[int]] = {}
        self._notes: dict[tuple[int, int, int], np.ndarray] = {}
        self.missing: set[str] = set()
        if self.articulation and not any(
            self.articulation in g.name.lower() for g in self.exs.groups
        ):
            names = ", ".join(sorted({g.name for g in self.exs.groups})[:12])
            raise GBError(
                f"instrument '{info.name}' has no articulation matching '{articulation}'",
                hint=f"available: {names}",
            )

    # ------------------------------------------------------------- inspection

    @property
    def key_range(self) -> tuple[int, int]:
        return self.exs.key_range

    def articulations(self) -> list[str]:
        seen: list[str] = []
        for group in self.exs.groups:
            if group.name not in seen:
                seen.append(group.name)
        return seen

    def check_samples(self) -> tuple[int, int]:
        """Return (found, total) sample files referenced by the instrument."""
        found = 0
        for sample in self.exs.samples:
            if library.find_sample(sample.folder, sample.file_name, self.info.path):
                found += 1
        return found, len(self.exs.samples)

    # ---------------------------------------------------------- zone choosing

    def _group_score(self, index: int) -> float:
        if not 0 <= index < len(self.exs.groups):
            return 0.0
        group = self.exs.groups[index]
        name = group.name.lower() + " "
        score = 0.0
        if self.articulation and self.articulation in name:
            score += 100
        if any(word in name for word in _PLAIN):
            score += 2
        if any(word in name for word in _SPECIAL):
            score -= 2
        if name.startswith("gb") or " gb " in name or "_gb " in name:
            score += 1  # GarageBand's own simplified layer
        if group.round_robin_prev >= 0:
            score -= 1
        return score

    def _zones_for(self, pitch: int, velocity: int) -> list[int]:
        key = (pitch, velocity)
        if key in self._choice:
            return self._choice[key]
        groups = self.exs.groups
        by_group: dict[int, list[int]] = {}
        for i, zone in enumerate(self.exs.zones):
            if not (zone.key_low <= pitch <= zone.key_high):
                continue
            if not (zone.vel_low <= velocity <= zone.vel_high):
                continue
            if 0 <= zone.group < len(groups):
                g = groups[zone.group]
                if not (g.vel_low <= velocity <= g.vel_high):
                    continue
            by_group.setdefault(zone.group, []).append(i)
        chosen: list[int] = []
        if by_group:
            zones = self.exs.zones

            def rank(g: int) -> tuple[float, int]:
                # Prefer plain articulations, then samples recorded near this pitch.
                distance = min(abs(pitch - zones[i].root) for i in by_group[g])
                return (self._group_score(g) - 0.1 * min(distance, 24), -g)

            best = max(by_group, key=rank)
            chosen = by_group[best][:_MAX_ZONES_PER_NOTE]
        self._choice[key] = chosen
        return chosen

    # ------------------------------------------------------------ sample data

    def _source(self, index: int) -> PCMSource | None:
        if index not in self._sources:
            source = None
            if 0 <= index < len(self.exs.samples):
                ref = self.exs.samples[index]
                path = library.find_sample(ref.folder, ref.file_name, self.info.path)
                if path is None:
                    self.missing.add(ref.file_name)
                else:
                    try:
                        source = open_audio(path)
                    except GBError:
                        self.missing.add(ref.file_name)
            self._sources[index] = source
        return self._sources[index]

    def _audio(self, zone_index: int) -> tuple[np.ndarray, int, int, int] | None:
        """Return (audio, loop_start, loop_end, sample_rate) for a zone, with
        loop points relative to the returned audio (loop_end 0 = no loop)."""
        zone = self.exs.zones[zone_index]
        source = self._source(zone.sample)
        if source is None:
            return None
        start = max(0, zone.start)
        end = zone.end if zone.end > start else source.frames
        if zone.loop_on and zone.loop_end > zone.loop_start >= start:
            end = max(end, zone.loop_end)
        end = min(end, source.frames)
        if end - start < 2:
            return None
        if zone_index in self._zone_audio:
            self._zone_audio.move_to_end(zone_index)
            audio = self._zone_audio[zone_index]
        else:
            audio = source.read(start, end - start)
            if zone.reverse:
                audio = audio[::-1]
            self._zone_audio[zone_index] = audio
            self._zone_bytes += audio.nbytes
            while self._zone_bytes > _ZONE_CACHE_BYTES and len(self._zone_audio) > 1:
                _, old = self._zone_audio.popitem(last=False)
                self._zone_bytes -= old.nbytes
        loop_start = loop_end = 0
        if zone.loop_on and not zone.reverse:
            ls, le = zone.loop_start - start, min(zone.loop_end - start, len(audio) - 1)
            if 0 <= ls < le - 8:
                loop_start, loop_end = ls, le
        return audio, loop_start, loop_end, source.sample_rate

    # ---------------------------------------------------------------- playing

    def render(self, pitch: int, velocity: int, seconds: float) -> np.ndarray:
        key = (pitch, velocity, int(round(seconds * 1000)))
        cached = self._notes.get(key)
        if cached is not None:
            return cached
        out = np.zeros((0, 2), dtype=np.float32)
        for zone_index in self._zones_for(pitch, velocity):
            voice = self._voice(zone_index, pitch, velocity, seconds)
            if voice is None:
                continue
            if len(voice) > len(out):
                voice, out = out, voice.copy()
            out[: len(voice)] += voice
        if len(self._notes) > 2048:
            self._notes.clear()
        self._notes[key] = out
        return out

    def _voice(self, zone_index: int, pitch: int, velocity: int, seconds: float):
        loaded = self._audio(zone_index)
        if loaded is None:
            return None
        audio, loop_start, loop_end, source_rate = loaded
        zone: Zone = self.exs.zones[zone_index]
        sr = self.sample_rate

        ratio = source_rate / sr
        if zone.pitch_track:
            ratio *= 2.0 ** ((pitch - zone.root + zone.fine_tune / 100.0) / 12.0)
        else:
            ratio *= 2.0 ** (zone.fine_tune / 1200.0)

        available = int((len(audio) - 1) / ratio)
        if zone.one_shot:
            n = available
            hold = n
        else:
            hold = max(1, int(seconds * sr))
            n = hold + int(self.release * sr)
            if not loop_end:
                n = min(n, available)
        if n < 2:
            return None

        pos = np.arange(n, dtype=np.float64) * ratio
        if loop_end:
            span = loop_end - loop_start
            over = pos >= loop_end
            pos[over] = loop_start + np.mod(pos[over] - loop_start, span)
        i0 = pos.astype(np.int64)
        np.minimum(i0, len(audio) - 2, out=i0)
        frac = (pos - i0).astype(np.float32)[:, None]
        voice = audio[i0] * (1.0 - frac) + audio[i0 + 1] * frac

        # Envelope: short attack, release after the note is let go, and a short
        # fade if the sample simply runs out.
        env = np.ones(n, dtype=np.float32)
        attack = min(int(self.attack * sr), n)
        if attack > 1:
            env[:attack] = np.linspace(0.0, 1.0, attack, dtype=np.float32)
        if not zone.one_shot and hold < n:
            tail = n - hold
            t = np.arange(tail, dtype=np.float32) / max(1.0, self.release * sr)
            env[hold:] *= np.exp(-6.0 * t) * (1.0 - t).clip(0.0, 1.0)
        fade = min(int(0.005 * sr), n)
        if fade > 1:
            env[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)

        gain_db = float(zone.volume)
        pan = zone.pan / 100.0
        if 0 <= zone.group < len(self.exs.groups):
            group = self.exs.groups[zone.group]
            gain_db += group.volume
            pan += group.pan / 100.0
        gain = (velocity / 127.0) ** 1.3 * 10.0 ** (min(gain_db, 12.0) / 20.0) * 0.5

        if voice.shape[1] == 1:
            voice = np.repeat(voice, 2, axis=1)
        elif voice.shape[1] > 2:
            voice = voice[:, :2]
        voice = voice * (env * gain)[:, None]
        pan = max(-1.0, min(1.0, pan))
        if pan > 0:
            voice[:, 0] *= 1.0 - pan
        elif pan < 0:
            voice[:, 1] *= 1.0 + pan
        return voice.astype(np.float32, copy=False)
