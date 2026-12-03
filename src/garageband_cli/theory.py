"""Music theory helpers: note names, chord symbols, durations, dynamics."""

from __future__ import annotations

import re
from fractions import Fraction

_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

NOTE_RE = re.compile(r"^([A-Ga-g])(##|bb|#|b)?(-?\d)$")
_ROOT_RE = re.compile(r"^([A-G])(#|b)?")

#: Chord quality -> intervals in semitones above the root.
CHORD_QUALITIES: dict[str, tuple[int, ...]] = {
    "": (0, 4, 7),
    "maj": (0, 4, 7),
    "M": (0, 4, 7),
    "m": (0, 3, 7),
    "min": (0, 3, 7),
    "5": (0, 7),
    "dim": (0, 3, 6),
    "aug": (0, 4, 8),
    "+": (0, 4, 8),
    "sus2": (0, 2, 7),
    "sus4": (0, 5, 7),
    "sus": (0, 5, 7),
    "6": (0, 4, 7, 9),
    "m6": (0, 3, 7, 9),
    "7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "M7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10),
    "min7": (0, 3, 7, 10),
    "mMaj7": (0, 3, 7, 11),
    "dim7": (0, 3, 6, 9),
    "m7b5": (0, 3, 6, 10),
    "7sus4": (0, 5, 7, 10),
    "add9": (0, 4, 7, 14),
    "madd9": (0, 3, 7, 14),
    "9": (0, 4, 7, 10, 14),
    "maj9": (0, 4, 7, 11, 14),
    "m9": (0, 3, 7, 10, 14),
    "11": (0, 4, 7, 10, 14, 17),
    "m11": (0, 3, 7, 10, 14, 17),
    "13": (0, 4, 7, 10, 14, 21),
}

#: Note-value letters -> length in quarter-note beats.
DURATION_LETTERS: dict[str, Fraction] = {
    "w": Fraction(4),
    "h": Fraction(2),
    "q": Fraction(1),
    "e": Fraction(1, 2),
    "s": Fraction(1, 4),
    "t": Fraction(1, 8),
}

DYNAMICS: dict[str, int] = {
    "ppp": 20,
    "pp": 35,
    "p": 50,
    "mp": 65,
    "mf": 80,
    "f": 96,
    "ff": 112,
    "fff": 127,
}

_TERM_RE = re.compile(r"^(\d+)?([whqest])(\.{0,3})(3)?$")
_BARS_RE = re.compile(r"^(\d+)?m$")
_NUM_RE = re.compile(r"^(\d+(?:\.\d+)?)(?:/(\d+))?$")


def note_to_midi(name: str) -> int:
    """Convert a note name such as ``C4``, ``F#3`` or ``Bb-1`` to a MIDI number (C4 = 60)."""
    m = NOTE_RE.match(name)
    if not m:
        raise ValueError(f"'{name}' is not a note name (expected something like C4, F#3 or Bb2)")
    letter, accidental, octave = m.group(1).upper(), m.group(2) or "", int(m.group(3))
    value = _SEMITONES[letter] + accidental.count("#") - accidental.count("b")
    midi = (octave + 1) * 12 + value
    if not 0 <= midi <= 127:
        raise ValueError(f"note '{name}' is outside the MIDI range (C-1 to G9)")
    return midi


def midi_to_note(midi: int) -> str:
    """Convert a MIDI number to a note name using sharps."""
    return f"{_NAMES[midi % 12]}{midi // 12 - 1}"


def is_note(name: str) -> bool:
    return NOTE_RE.match(name) is not None


def parse_chord(symbol: str, default_octave: int = 3) -> list[int]:
    """Convert a chord symbol such as ``Am7``, ``F#dim``, ``C/E`` or ``G7@4`` to MIDI notes.

    The root is voiced in ``default_octave`` unless the symbol ends in ``@N``.
    A slash bass note is added below the chord.
    """
    text = symbol.strip()
    octave = default_octave
    if "@" in text:
        text, _, octave_text = text.partition("@")
        try:
            octave = int(octave_text)
        except ValueError:
            raise ValueError(f"bad octave '{octave_text}' in chord '{symbol}'") from None
    bass = None
    if "/" in text:
        text, _, bass = text.partition("/")
    m = _ROOT_RE.match(text)
    if not m:
        raise ValueError(f"'{symbol}' is not a chord symbol (expected something like Am7 or C/E)")
    quality = text[m.end():]
    if quality not in CHORD_QUALITIES:
        known = ", ".join(q for q in CHORD_QUALITIES if q)
        raise ValueError(f"unknown chord quality '{quality}' in '{symbol}' (known: {known})")
    root = note_to_midi(f"{m.group(0)}{octave}")
    notes = [root + interval for interval in CHORD_QUALITIES[quality]]
    if bass:
        bm = _ROOT_RE.fullmatch(bass)
        if not bm:
            raise ValueError(f"bad bass note '{bass}' in chord '{symbol}'")
        bass_midi = note_to_midi(f"{bass}{octave}")
        while bass_midi >= root:
            bass_midi -= 12
        notes.insert(0, bass_midi)
    for n in notes:
        if not 0 <= n <= 127:
            raise ValueError(f"chord '{symbol}' goes outside the MIDI range")
    return notes


def parse_duration(text: str, bar_beats: Fraction) -> Fraction:
    """Parse a duration into quarter-note beats.

    Accepted forms, which can be joined with ``+`` to tie them together:

    * note values ``w h q e s t`` (whole, half, quarter, eighth, 16th, 32nd),
      optionally dotted (``q.``), tripleted (``e3``) or multiplied (``3q``)
    * a number of beats: ``1.5``, ``3``, ``1/3``
    * a number of bars: ``m``, ``4m``
    """
    if not text:
        raise ValueError("empty duration")
    total = Fraction(0)
    for term in text.split("+"):
        m = _TERM_RE.match(term)
        if m:
            value = DURATION_LETTERS[m.group(2)]
            dots = len(m.group(3))
            value = value * (2 - Fraction(1, 2**dots))
            if m.group(4):
                value = value * Fraction(2, 3)
            total += value * int(m.group(1) or 1)
            continue
        m = _BARS_RE.match(term)
        if m:
            total += bar_beats * int(m.group(1) or 1)
            continue
        m = _NUM_RE.match(term)
        if m:
            value = Fraction(m.group(1))
            if m.group(2):
                value = value / int(m.group(2))
            total += value
            continue
        raise ValueError(
            f"'{term}' is not a duration (use w h q e s t, dots like q., triplets like e3, "
            "beats like 1.5, or bars like 2m)"
        )
    if total <= 0:
        raise ValueError(f"duration '{text}' must be longer than zero")
    return total


def parse_dynamic(text: str) -> int:
    """Parse a dynamic marking (``mf``, ``ff``) or a raw velocity (``1``-``127``)."""
    if text in DYNAMICS:
        return DYNAMICS[text]
    if text.isdigit() and 1 <= int(text) <= 127:
        return int(text)
    raise ValueError(
        f"'!{text}' is not a dynamic (use !ppp !pp !p !mp !mf !f !ff !fff or a velocity like !90)"
    )


_KEY_RE = re.compile(r"^([A-G])(#|b)?\s*(major|minor|maj|min|m)?$", re.IGNORECASE)
_MAJOR_SHARPS = {
    "C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7,
    "F": -1, "Bb": -2, "Eb": -3, "Ab": -4, "Db": -5, "Gb": -6, "Cb": -7,
}  # fmt: skip
_MINOR_SHARPS = {
    "A": 0, "E": 1, "B": 2, "F#": 3, "C#": 4, "G#": 5, "D#": 6, "A#": 7,
    "D": -1, "G": -2, "C": -3, "F": -4, "Bb": -5, "Eb": -6, "Ab": -7,
}  # fmt: skip


def parse_key(text: str) -> tuple[int, bool]:
    """Parse a key such as ``C major`` or ``F# minor`` into (sharps, is_minor).

    ``sharps`` is negative for flats, as in a MIDI key-signature event.
    """
    m = _KEY_RE.match(text.strip())
    if not m:
        raise ValueError(f"'{text}' is not a key (expected something like 'C major' or 'F# minor')")
    tonic = m.group(1).upper() + (m.group(2) or "")
    mode = (m.group(3) or "major").lower()
    minor = mode in ("minor", "min", "m") and m.group(3) != "M"
    table = _MINOR_SHARPS if minor else _MAJOR_SHARPS
    if tonic not in table:
        raise ValueError(f"'{text}' is not a standard key signature")
    return table[tonic], minor
