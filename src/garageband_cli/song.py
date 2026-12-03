"""The song data model produced by the parser and consumed by the MIDI writer and renderer."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

#: Built-in drum names, their aliases and General MIDI percussion notes.
DRUMS: dict[str, tuple[int, tuple[str, ...]]] = {
    "kick": (36, ("k", "bd")),
    "snare": (38, ("s", "sd", "sn")),
    "rim": (37, ("rimshot", "rs")),
    "clap": (39, ("c", "cp")),
    "hat": (42, ("h", "hh", "chh")),
    "ohat": (46, ("o", "oh", "ohh")),
    "tom1": (50, ("t1", "hitom")),
    "tom2": (47, ("t2", "midtom")),
    "tom3": (43, ("t3", "lowtom", "floor")),
    "crash": (49, ("cr",)),
    "ride": (51, ("rd",)),
    "cowbell": (56, ("cow", "cb")),
    "tamb": (54, ("tambourine",)),
    "shaker": (70, ("sh",)),
}

DRUM_ALIASES: dict[str, str] = {}
for _name, (_note, _aliases) in DRUMS.items():
    DRUM_ALIASES[_name] = _name
    for _alias in _aliases:
        DRUM_ALIASES[_alias] = _name


@dataclass
class Event:
    """One note, drum hit or loop region. Times are in quarter-note beats."""

    start: float
    duration: float
    velocity: int = 80
    pitch: int | None = None  # MIDI note for instrument tracks
    drum: str | None = None  # canonical drum name for drum tracks

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass
class Track:
    name: str
    kind: str  # "instrument" | "drums" | "loop"
    instrument: str  # instrument name, "synth:<voice>", "drums", or the loop name
    volume: float = 1.0
    pan: float = 0.0
    transpose: int = 0
    articulation: str | None = None
    attack: float | None = None
    release: float | None = None
    reverb: float | None = None
    program: int | None = None  # General MIDI program override for MIDI export
    mute: bool = False
    events: list[Event] = field(default_factory=list)
    line: int | None = None

    @property
    def length(self) -> float:
        return max((e.end for e in self.events), default=0.0)


@dataclass
class Section:
    name: str
    beat: float


@dataclass
class Warning:
    message: str
    line: int | None = None


@dataclass
class Song:
    title: str = "Untitled"
    artist: str | None = None
    tempo: float = 120.0
    time_signature: tuple[int, int] = (4, 4)
    key: str | None = None
    swing: float = 0.5
    reverb: float = 0.12
    tracks: list[Track] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    warnings: list[Warning] = field(default_factory=list)
    path: str | None = None

    @property
    def bar_beats(self) -> float:
        num, den = self.time_signature
        return num * 4.0 / den

    @property
    def length_beats(self) -> float:
        """Song length in beats, rounded up to a whole bar."""
        longest = max((t.length for t in self.tracks if not t.mute), default=0.0)
        bar = self.bar_beats
        return math.ceil(longest / bar - 1e-9) * bar

    @property
    def bars(self) -> int:
        return int(round(self.length_beats / self.bar_beats))

    @property
    def duration_seconds(self) -> float:
        return self.length_beats * 60.0 / self.tempo

    def swung(self, beat: float) -> float:
        """Map a straight beat position to its swung position.

        With ``swing: 0.5`` this is the identity. Larger values push the
        off-beat eighth note later (0.67 is a triplet shuffle).
        """
        s = self.swing
        if abs(s - 0.5) < 1e-9:
            return beat
        whole = math.floor(beat)
        x = beat - whole
        if x < 0.5:
            return whole + x * 2 * s
        return whole + s + (x - 0.5) * 2 * (1 - s)

    def seconds(self, beat: float, swing: bool = True) -> float:
        """Convert a beat position to seconds."""
        if swing:
            beat = self.swung(beat)
        return beat * 60.0 / self.tempo
