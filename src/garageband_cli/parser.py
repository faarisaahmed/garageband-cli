"""Parser for ``.gbs`` song files. See docs/notation.md for the format."""

from __future__ import annotations

import difflib
import re
import shlex
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from . import theory
from .errors import SongError
from .song import DRUM_ALIASES, Event, Section, Song, Track, Warning

HEADER_KEYS = ("title", "artist", "tempo", "time", "key", "swing", "reverb")
TRACK_OPTIONS = (
    "instrument", "loop", "drums", "kit", "volume", "pan", "octave", "transpose",
    "articulation", "attack", "release", "reverb", "program", "steps", "mute",
)  # fmt: skip
DEFAULT_INSTRUMENT = "synth:epiano"
MAX_REPEAT = 1000
MAX_EVENTS = 200_000
MAX_DEPTH = 16

_NAME = r"[A-Za-z_][A-Za-z0-9_\-]*"
_LINE_RE = re.compile(rf"^({_NAME})(?:/({_NAME}))?\s*:(.*)$")
_SECTION_RE = re.compile(r"^==+\s*(.*?)\s*=*$")
_LET_RE = re.compile(rf"^let\s+({_NAME})\s*=(.*)$")
_TRACK_RE = re.compile(rf"^@({_NAME})(.*)$")
_STEP_RE = re.compile(r"^[xXo.\-]+$")
_SUFFIX_RE = re.compile(r"^(?::(?P<dur>[^*\s]+))?(?:\*(?P<rep>\d+))?$")
_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<bar>\|)
    | (?P<lpar>\()
    | (?P<rpar>\)(?:\*(?P<count>\d+))?)
    | (?P<chord>\[(?P<chord_body>[^\]]*)\](?P<chord_suffix>[^\s|()\[\]<>]*))
    | (?P<sym><(?P<sym_body>[^>]*)>(?P<sym_suffix>[^\s|()\[\]<>]*))
    | (?P<word>[^\s|()\[\]<>]+)
    """,
    re.VERBOSE,
)


@dataclass
class _Token:
    kind: str  # bar | lpar | rpar | chord | sym | word
    text: str
    col: int
    body: str = ""
    suffix: str = ""
    count: int = 1


@dataclass
class _Lane:
    pos: Fraction
    dur: Fraction = Fraction(1)
    vel: int = 80
    bar_start: Fraction = Fraction(0)  # where the bar being written began


@dataclass
class _TrackState:
    track: Track
    steps: int = 16
    octave: int = 0


def strip_comment(line: str) -> str:
    """Remove a trailing comment. ``#`` only starts a comment at the start of
    the line or after whitespace, so note names such as ``F#4`` are safe."""
    in_quote = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif in_quote:
            continue
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
        elif ch == "/" and line[i : i + 2] == "//" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def _suggest(word: str, options) -> str | None:
    close = difflib.get_close_matches(word, list(options), n=1, cutoff=0.6)
    return f"did you mean '{close[0]}'?" if close else None


class Parser:
    def __init__(self, text: str, path: str | None = None):
        self.lines = text.splitlines()
        self.path = path
        self.song = Song(path=path)
        if path:
            self.song.title = Path(path).stem.replace("_", " ").replace("-", " ").title()
        self.tracks: dict[str, _TrackState] = {}
        self.lanes: dict[tuple[str, str | None], _Lane] = {}
        self.patterns: dict[str, tuple[str, int, int]] = {}
        self.section_start = Fraction(0)
        self.last_lane: tuple[str, str | None] | None = None
        self.last_let: str | None = None  # set while the previous line was a `let`
        self.line_no = 0
        self.event_count = 0
        self.header_seen: set[str] = set()

    # ------------------------------------------------------------------ errors

    def error(self, message: str, col: int | None = None, hint: str | None = None) -> SongError:
        source = self.lines[self.line_no - 1] if 0 < self.line_no <= len(self.lines) else None
        return SongError(
            message, path=self.path, line=self.line_no, col=col, source=source, hint=hint
        )

    def warn(self, message: str) -> None:
        self.song.warnings.append(Warning(message, self.line_no))

    @property
    def bar_beats(self) -> Fraction:
        num, den = self.song.time_signature
        return Fraction(num * 4, den)

    # ------------------------------------------------------------------- lines

    def parse(self) -> Song:
        for index, raw in enumerate(self.lines, start=1):
            self.line_no = index
            line = strip_comment(raw).rstrip()
            stripped = line.strip()
            if not stripped:
                continue
            indent = len(line) - len(line.lstrip())
            if not stripped.startswith("|"):
                self.last_let = None
            if stripped.startswith("=="):
                self._section(stripped)
            elif stripped.startswith("@"):
                self._track_def(stripped, indent)
            elif stripped.startswith("|"):
                self._continuation(stripped, indent)
            elif _LET_RE.match(stripped):
                self._let(stripped, indent)
            else:
                self._keyed_line(stripped, indent)
        self.line_no = len(self.lines)
        return self._finish()

    def _section(self, stripped: str) -> None:
        m = _SECTION_RE.match(stripped)
        name = m.group(1) if m else ""
        bar = self.bar_beats
        furthest = max((lane.pos for lane in self.lanes.values()), default=Fraction(0))
        bars = -(-furthest // bar)  # ceiling
        start = bars * bar
        for lane in self.lanes.values():
            lane.pos = start
            lane.bar_start = start
        self.section_start = start
        self.song.sections.append(Section(name or f"Section {len(self.song.sections) + 1}",
                                          float(start)))
        self.last_lane = None

    def _let(self, stripped: str, indent: int) -> None:
        m = _LET_RE.match(stripped)
        name, body = m.group(1), m.group(2)
        if not body.strip():
            raise self.error(f"pattern '{name}' is empty", col=indent + 1)
        col = indent + m.start(2) + 1
        self.patterns[name] = (body, self.line_no, col)
        self.last_let = name

    def _keyed_line(self, stripped: str, indent: int) -> None:
        m = _LINE_RE.match(stripped)
        if not m:
            raise self.error(
                "can't understand this line",
                col=indent + 1,
                hint="lines look like 'tempo: 120', '@piano instrument=\"Classical Grand\"', "
                "or 'piano: C4 E4 G4'",
            )
        name, lane_name, rest = m.group(1), m.group(2), m.group(3)
        rest_col = indent + m.start(3) + 1
        if lane_name is None and name.lower() in HEADER_KEYS and name not in self.tracks:
            self._header(name.lower(), rest.strip(), rest_col)
            return
        if name not in self.tracks:
            hint = _suggest(name, list(self.tracks) + list(HEADER_KEYS))
            if hint is None:
                hint = f"define the track first with a line like: @{name} instrument=\"...\""
            raise self.error(f"unknown track '{name}'", col=indent + 1, hint=hint)
        key = (name, lane_name)
        self.last_lane = key
        self._run_pattern(key, rest, rest_col)

    def _continuation(self, stripped: str, indent: int) -> None:
        if self.last_let is not None:
            body, line, col = self.patterns[self.last_let]
            self.patterns[self.last_let] = (f"{body} {stripped}", line, col)
            return
        if self.last_lane is None:
            raise self.error(
                "this line continues a pattern, but there is no pattern line above it",
                col=indent + 1,
            )
        self._run_pattern(self.last_lane, stripped, indent + 1)

    # ------------------------------------------------------------------ header

    def _header(self, key: str, value: str, col: int) -> None:
        if not value:
            raise self.error(f"'{key}:' needs a value", col=col)
        if key in self.header_seen:
            self.warn(f"'{key}' is set more than once; the last value wins")
        self.header_seen.add(key)
        song = self.song
        if (len(value) >= 2 and value[0] == value[-1] == '"'):
            value = value[1:-1]
        try:
            if key == "title":
                song.title = value
            elif key == "artist":
                song.artist = value
            elif key == "tempo":
                tempo = float(value.lower().replace("bpm", "").strip())
                if not 20 <= tempo <= 400:
                    raise ValueError("tempo must be between 20 and 400 BPM")
                song.tempo = tempo
            elif key == "time":
                m = re.match(r"^(\d+)\s*/\s*(\d+)$", value)
                if not m:
                    raise ValueError("time signature must look like 4/4 or 6/8")
                num, den = int(m.group(1)), int(m.group(2))
                if den not in (1, 2, 4, 8, 16) or not 1 <= num <= 32:
                    raise ValueError(f"unsupported time signature {num}/{den}")
                if self.event_count:
                    raise ValueError("the time signature must be set before any notes")
                song.time_signature = (num, den)
            elif key == "key":
                theory.parse_key(value)
                song.key = value
            elif key == "swing":
                swing = float(value.rstrip("%")) / (100 if value.endswith("%") else 1)
                if not 0.5 <= swing <= 0.75:
                    raise ValueError("swing must be between 0.5 (straight) and 0.75 (or 50%-75%)")
                song.swing = swing
            elif key == "reverb":
                reverb = float(value)
                if not 0 <= reverb <= 1:
                    raise ValueError("reverb must be between 0 and 1")
                song.reverb = reverb
        except ValueError as exc:
            message = str(exc)
            if message.startswith("could not convert"):
                message = f"'{value}' is not a number"
            raise self.error(f"bad {key}: {message}", col=col) from None

    # --------------------------------------------------------------- track def

    def _track_def(self, stripped: str, indent: int) -> None:
        m = _TRACK_RE.match(stripped)
        if not m:
            raise self.error("track definitions look like: @name instrument=\"...\"",
                             col=indent + 1)
        name = m.group(1)
        if name.lower() in HEADER_KEYS or name == "let":
            raise self.error(f"'{name}' is a reserved word and can't be a track name",
                             col=indent + 2)
        if name in self.tracks:
            raise self.error(f"track '{name}' is already defined on line "
                             f"{self.tracks[name].track.line}", col=indent + 2)
        try:
            parts = shlex.split(m.group(2))
        except ValueError as exc:
            raise self.error(f"bad track options: {exc}", col=indent + 1) from None

        options: dict[str, str] = {}
        for part in parts:
            key, sep, value = part.partition("=")
            key = key.lower()
            if key not in TRACK_OPTIONS:
                raise self.error(f"unknown track option '{key}'",
                                 col=indent + 1, hint=_suggest(key, TRACK_OPTIONS))
            if not sep:
                if key not in ("drums", "mute"):
                    raise self.error(f"track option '{key}' needs a value, like {key}=...",
                                     col=indent + 1)
                value = "true"
            options[key] = value

        chosen = [k for k in ("instrument", "loop", "kit") if k in options]
        if "drums" in options and "kit" not in options:
            chosen.append("drums")
        if len(chosen) > 1:
            raise self.error(f"track '{name}' sets more than one of: " + ", ".join(chosen),
                             col=indent + 1)

        if "loop" in options:
            kind, instrument = "loop", options["loop"]
        elif "kit" in options:
            kind, instrument = "drums", options["kit"]
        elif "drums" in options or options.get("instrument", "").lower() == "drums":
            kind, instrument = "drums", "drums"
        else:
            kind, instrument = "instrument", options.get("instrument", DEFAULT_INSTRUMENT)
        if not instrument:
            raise self.error(f"track '{name}' has an empty instrument name", col=indent + 1)

        track = Track(name=name, kind=kind, instrument=instrument, line=self.line_no)
        state = _TrackState(track)

        def number(key: str, lo: float, hi: float, integer: bool = False):
            raw = options[key]
            try:
                value = int(raw) if integer else float(raw)
            except ValueError:
                raise self.error(f"track option {key}='{raw}' is not a number",
                                 col=indent + 1) from None
            if not lo <= value <= hi:
                raise self.error(f"track option {key} must be between {lo:g} and {hi:g}",
                                 col=indent + 1)
            return value

        if "volume" in options:
            track.volume = number("volume", 0, 2)
        if "pan" in options:
            track.pan = number("pan", -1, 1)
        if "octave" in options:
            state.octave = number("octave", -5, 5, integer=True)
        if "transpose" in options:
            track.transpose = number("transpose", -48, 48, integer=True)
        track.transpose += 12 * state.octave
        if "attack" in options:
            track.attack = number("attack", 0, 10)
        if "release" in options:
            track.release = number("release", 0, 20)
        if "reverb" in options:
            track.reverb = number("reverb", 0, 1)
        if "program" in options:
            track.program = number("program", 0, 127, integer=True)
        if "steps" in options:
            state.steps = number("steps", 1, 64, integer=True)
        if "articulation" in options:
            track.articulation = options["articulation"]
        track.mute = options.get("mute", "false").lower() in ("true", "yes", "1", "on")

        self.tracks[name] = state
        self.song.tracks.append(track)
        self.last_lane = None

    # ---------------------------------------------------------------- patterns

    def _tokenize(self, text: str, base_col: int) -> list[_Token]:
        tokens: list[_Token] = []
        pos = 0
        while pos < len(text):
            m = _TOKEN_RE.match(text, pos)
            if not m:
                ch = text[pos]
                hint = None
                if ch in "]>":
                    hint = f"there is no matching opening bracket for '{ch}'"
                elif ch in "[<":
                    hint = f"'{ch}' is never closed"
                raise self.error(f"unexpected '{ch}'", col=base_col + pos, hint=hint)
            col = base_col + pos
            pos = m.end()
            if m.group("ws"):
                continue
            if m.group("bar"):
                tokens.append(_Token("bar", "|", col))
            elif m.group("lpar"):
                tokens.append(_Token("lpar", "(", col))
            elif m.group("rpar"):
                count = int(m.group("count") or 1)
                tokens.append(_Token("rpar", m.group("rpar"), col, count=count))
            elif m.group("chord"):
                tokens.append(_Token("chord", m.group("chord"), col,
                                     body=m.group("chord_body"), suffix=m.group("chord_suffix")))
            elif m.group("sym"):
                tokens.append(_Token("sym", m.group("sym"), col,
                                     body=m.group("sym_body"), suffix=m.group("sym_suffix")))
            else:
                tokens.append(_Token("word", m.group("word"), col))
        return tokens

    def _run_pattern(self, key: tuple[str, str | None], text: str, base_col: int) -> None:
        if key not in self.lanes:
            self.lanes[key] = _Lane(pos=self.section_start, bar_start=self.section_start)
        tokens = self._tokenize(text, base_col)
        end = self._run_tokens(key, tokens, 0, depth=0, in_group=False)
        if end != len(tokens):
            raise self.error("unexpected ')'", col=tokens[end].col,
                             hint="there is no matching '('")

    def _run_tokens(self, key, tokens: list[_Token], index: int, depth: int,
                    in_group: bool) -> int:
        """Run tokens from ``index``. Returns the index of the closing ``)`` when
        ``in_group`` is set, else the index where processing stopped."""
        while index < len(tokens):
            token = tokens[index]
            if token.kind == "rpar":
                return index
            if token.kind == "lpar":
                close = self._find_close(tokens, index)
                count = tokens[close].count
                self._check_repeat(count, tokens[close].col)
                for _ in range(count):
                    self._run_tokens(key, tokens, index + 1, depth, in_group=True)
                index = close + 1
                continue
            self._run_token(key, token, depth)
            index += 1
        if in_group:
            raise self.error("'(' is never closed", col=tokens[-1].col if tokens else None)
        return index

    def _find_close(self, tokens: list[_Token], open_index: int) -> int:
        level = 0
        for i in range(open_index, len(tokens)):
            if tokens[i].kind == "lpar":
                level += 1
            elif tokens[i].kind == "rpar":
                level -= 1
                if level == 0:
                    return i
        raise self.error("'(' is never closed", col=tokens[open_index].col,
                         hint="repeats look like: ( C4 E4 G4 )*4")

    def _check_repeat(self, count: int, col: int) -> None:
        if not 1 <= count <= MAX_REPEAT:
            raise self.error(f"repeat count must be between 1 and {MAX_REPEAT}", col=col)

    def _suffix(self, suffix: str, lane: _Lane, col: int) -> int:
        """Apply a ``:dur`` suffix to the lane and return the ``*N`` repeat count."""
        if not suffix:
            return 1
        m = _SUFFIX_RE.match(suffix)
        if not m:
            raise self.error(f"can't understand '{suffix}'", col=col,
                             hint="durations look like :q or :1.5, repeats like *4")
        if m.group("dur"):
            try:
                lane.dur = theory.parse_duration(m.group("dur"), self.bar_beats)
            except ValueError as exc:
                raise self.error(str(exc), col=col) from None
        count = int(m.group("rep") or 1)
        self._check_repeat(count, col)
        return count

    def _emit(self, key, lane: _Lane, velocity: int, pitches=(), drums=(),
              col: int | None = None) -> None:
        state = self.tracks[key[0]]
        start, duration = float(lane.pos), float(lane.dur)
        for pitch in pitches:
            pitch += state.track.transpose
            if not 0 <= pitch <= 127:
                raise self.error("note is outside the MIDI range after transposing", col=col)
            state.track.events.append(Event(start, duration, velocity, pitch=pitch))
        for drum in drums:
            state.track.events.append(Event(start, duration, velocity, drum=drum))
        if not pitches and not drums:  # loop region
            state.track.events.append(Event(start, duration, velocity))
        self.event_count += max(1, len(pitches) + len(drums))
        if self.event_count > MAX_EVENTS:
            raise self.error(f"song has more than {MAX_EVENTS} notes", col=col)
        lane.pos += lane.dur

    def _run_token(self, key, token: _Token, depth: int) -> None:
        lane = self.lanes[key]
        state = self.tracks[key[0]]
        kind = state.track.kind
        col = token.col

        if token.kind == "bar":
            bar = self.bar_beats
            length = lane.pos - lane.bar_start
            if length % bar:
                number = int(lane.bar_start // bar) + 1
                where = f"bar {number} of '{key[0]}'" + (f"/{key[1]}" if key[1] else "")
                self.warn(f"{where} is {float(length):g} beats long, expected {float(bar):g}")
            lane.bar_start = lane.pos
            return

        if token.kind == "chord":
            words = token.body.split()
            if not words:
                raise self.error("empty chord '[]'", col=col)
            pitches, drums = [], []
            for word in words:
                if kind == "drums" and word.lower() in DRUM_ALIASES:
                    drums.append(DRUM_ALIASES[word.lower()])
                elif kind != "loop" and theory.is_note(word):
                    pitches.append(self._note(word, col))
                else:
                    hint = "chords list notes with octaves, like [C4 E4 G4]"
                    if kind == "drums":
                        hint = "list drums to hit together, like [kick hat]"
                    elif theory._ROOT_RE.match(word):
                        hint = f"for a chord symbol write <{word}>"
                    raise self.error(f"'{word}' can't go inside [ ] here", col=col, hint=hint)
            for _ in range(self._suffix(token.suffix, lane, col)):
                self._emit(key, lane, lane.vel, pitches, drums, col)
            return

        if token.kind == "sym":
            if kind != "instrument":
                raise self.error("chord symbols only work on instrument tracks", col=col)
            try:
                pitches = theory.parse_chord(token.body)
            except ValueError as exc:
                raise self.error(str(exc), col=col) from None
            for _ in range(self._suffix(token.suffix, lane, col)):
                self._emit(key, lane, lane.vel, pitches, col=col)
            return

        # ---- plain words
        text = token.text
        if text.startswith("!"):
            try:
                lane.vel = theory.parse_dynamic(text[1:])
            except ValueError as exc:
                raise self.error(str(exc), col=col) from None
            return

        body, sep, rest = text.partition(":")
        if not sep:
            body, star, rep = text.partition("*")
            suffix = star + rep
        else:
            suffix = ":" + rest

        if body.startswith("$"):
            name = body[1:]
            if name not in self.patterns:
                raise self.error(f"unknown pattern '${name}'", col=col,
                                 hint=_suggest(name, self.patterns)
                                 or f"define it first with: let {name} = ...")
            if ":" in suffix:
                raise self.error("a pattern can be repeated ($name*2) but can't take a duration",
                                 col=col)
            if depth >= MAX_DEPTH:
                raise self.error(f"pattern '${name}' is nested too deeply (does it use itself?)",
                                 col=col)
            count = self._suffix(suffix, lane, col)
            pattern_text = self.patterns[name][0]
            sub = self._tokenize(pattern_text, col)
            for t in sub:
                t.col = col
            for _ in range(count):
                end = self._run_tokens(key, sub, 0, depth + 1, in_group=False)
                if end != len(sub):
                    raise self.error(f"unexpected ')' in pattern '${name}'", col=col)
            return

        if body in ("r", "_"):
            for _ in range(self._suffix(suffix, lane, col)):
                lane.pos += lane.dur
            return

        if kind == "loop":
            if body.lower() not in ("loop", "play"):
                raise self.error(f"'{body}' doesn't work on a loop track", col=col,
                                 hint="use 'loop:4m' to play the loop for 4 bars, or r:2m to rest")
            for _ in range(self._suffix(suffix, lane, col)):
                self._emit(key, lane, lane.vel, col=col)
            return

        if kind == "drums":
            lane_drum = DRUM_ALIASES.get((key[1] or "").lower())
            if lane_drum and _STEP_RE.match(body) and not suffix:
                self._steps(key, lane, state, lane_drum, body)
                return
            if body.lower() in DRUM_ALIASES:
                drum = DRUM_ALIASES[body.lower()]
                for _ in range(self._suffix(suffix, lane, col)):
                    self._emit(key, lane, lane.vel, drums=[drum], col=col)
                return
            if theory.is_note(body):
                pitch = self._note(body, col)
                for _ in range(self._suffix(suffix, lane, col)):
                    self._emit(key, lane, lane.vel, [pitch], col=col)
                return
            if _STEP_RE.match(body):
                raise self.error(
                    "step patterns need a lane named after a drum", col=col,
                    hint=f"write it as:  {key[0]}/kick: {body}",
                )
            raise self.error(f"unknown drum '{body}'", col=col,
                             hint=_suggest(body.lower(), DRUM_ALIASES)
                             or "drums: kick snare hat ohat clap rim tom1 tom2 tom3 crash ride "
                             "cowbell tamb shaker")

        # instrument track
        if theory.is_note(body):
            pitch = self._note(body, col)
            for _ in range(self._suffix(suffix, lane, col)):
                self._emit(key, lane, lane.vel, [pitch], col=col)
            return

        hint = None
        if re.fullmatch(r"[A-Ga-g](#|b)?", body):
            hint = f"notes need an octave, like {body.upper()[0] + body[1:]}4"
        elif theory._ROOT_RE.match(body):
            hint = f"for a chord symbol write <{body}>"
        elif body.lower() in DRUM_ALIASES:
            hint = "drum names only work on drum tracks (define one with: @drums drums)"
        raise self.error(f"'{body}' is not a note, rest or pattern", col=col, hint=hint)

    def _note(self, word: str, col: int) -> int:
        try:
            return theory.note_to_midi(word)
        except ValueError as exc:
            raise self.error(str(exc), col=col) from None

    def _steps(self, key, lane: _Lane, state: _TrackState, drum: str, pattern: str) -> None:
        saved = lane.dur
        lane.dur = Fraction(4, state.steps)
        for ch in pattern:
            if ch == "x":
                self._emit(key, lane, lane.vel, drums=[drum])
            elif ch == "X":
                self._emit(key, lane, min(127, lane.vel + 25), drums=[drum])
            elif ch == "o":
                self._emit(key, lane, max(1, int(lane.vel * 0.5)), drums=[drum])
            else:
                lane.pos += lane.dur
        lane.dur = saved

    # ------------------------------------------------------------------ finish

    def _finish(self) -> Song:
        song = self.song
        if not song.tracks:
            raise SongError("the song has no tracks", path=self.path,
                            hint="add one with a line like: @piano instrument=\"Classical Grand\"")
        for track in song.tracks:
            track.events.sort(key=lambda e: (e.start, e.pitch or 0))
        others = max((t.length for t in song.tracks if t.kind != "loop"), default=0.0)
        bar = song.bar_beats
        for track in song.tracks:
            if track.kind == "loop" and not track.events:
                longest = max(others, max((t.length for t in song.tracks), default=0.0))
                length = max(longest, 4 * bar)
                length = -(-length // bar) * bar
                track.events.append(Event(0.0, float(length), 80))
            elif not track.events and not track.mute:
                song.warnings.append(Warning(f"track '{track.name}' has no notes", track.line))
        if song.length_beats <= 0:
            raise SongError("the song has no notes", path=self.path,
                            hint="add a pattern line like: piano: C4 E4 G4 C5")
        return song


def parse_song(text: str, path: str | None = None) -> Song:
    """Parse song text into a :class:`Song`. Raises :class:`SongError` on problems."""
    return Parser(text, path).parse()


def load_song(path: str | Path) -> Song:
    """Read and parse a song file."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SongError(f"no such file: {p}", hint="create one with: gb new my-song") from None
    except IsADirectoryError:
        raise SongError(f"{p} is a directory, not a song file") from None
    except UnicodeDecodeError:
        raise SongError(f"{p} is not a text file") from None
    return parse_song(text, str(p))
