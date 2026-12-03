"""Standard MIDI File export. GarageBand opens these and creates one track per part."""

from __future__ import annotations

import struct
from pathlib import Path

from . import theory
from .song import DRUMS, Song, Track

PPQ = 480
DRUM_CHANNEL = 9

#: Keywords in an instrument name -> General MIDI program number (0-based).
#: Checked in order, so more specific names come first.
_GM_KEYWORDS: list[tuple[str, int]] = [
    ("electric piano", 4), ("epiano", 4), ("rhodes", 4), ("wurli", 4), ("electric kb", 4),
    ("harpsichord", 6), ("clav", 7), ("celesta", 8), ("glock", 9), ("music box", 10),
    ("vibra", 11), ("marimba", 12), ("xylo", 13), ("bell", 14),
    ("organ", 19), ("principal", 19), ("flutes", 19), ("accordion", 21), ("harmonica", 22),
    ("upright", 32), ("acoustic bass", 32), ("fingerstyle", 33), ("picked bass", 34),
    ("fretless", 35), ("slap", 36), ("synth bass", 38), ("bass", 33),
    ("nylon", 24), ("acoustic guitar", 25), ("strat", 27), ("clean", 27), ("muted", 28),
    ("overdrive", 29), ("distort", 30), ("guitar", 25), ("warm electric", 26),
    ("violin", 40), ("viola", 41), ("cello", 42), ("contrabass", 43), ("pizz", 45),
    ("harp", 46), ("timpani", 47), ("string", 48), ("choir", 52), ("voice", 53),
    ("trumpet", 56), ("trombone", 57), ("tuba", 58), ("french horn", 60), ("horn", 60),
    ("brass", 61), ("soprano sax", 64), ("alto sax", 65), ("tenor sax", 66), ("sax", 65),
    ("oboe", 68), ("english horn", 69), ("bassoon", 70), ("clarinet", 71),
    ("piccolo", 72), ("flute", 73), ("recorder", 74), ("pan", 75),
    ("sitar", 104), ("banjo", 105), ("shamisen", 106), ("pipa", 106), ("koto", 107),
    ("guzheng", 107), ("kalimba", 108), ("erhu", 110), ("fiddle", 110),
    ("steel drum", 114), ("grand", 0), ("steinway", 0), ("piano", 0),
    ("synth:square", 80), ("synth:saw", 81), ("synth:lead", 81), ("synth:pad", 89),
    ("synth:pluck", 46), ("synth:organ", 16), ("synth:sine", 79), ("synth:triangle", 79),
    ("pad", 89), ("lead", 81),
]  # fmt: skip


def gm_program(track: Track) -> int:
    """Pick a General MIDI program for a track so MIDI imports sound sensible."""
    if track.program is not None:
        return track.program
    name = track.instrument.lower()
    for keyword, program in _GM_KEYWORDS:
        if keyword in name:
            return program
    return 0


def _varlen(value: int) -> bytes:
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def _meta(kind: int, data: bytes) -> bytes:
    return bytes([0xFF, kind]) + _varlen(len(data)) + data


def _track_chunk(events: list[tuple[int, int, bytes]]) -> bytes:
    """Build an MTrk chunk from (tick, order, bytes) events."""
    events.sort(key=lambda e: (e[0], e[1]))
    body = bytearray()
    last = 0
    for tick, _order, data in events:
        body += _varlen(tick - last) + data
        last = tick
    body += _varlen(0) + _meta(0x2F, b"")
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def _text(value: str) -> bytes:
    return value.encode("utf-8", "replace")


def midi_bytes(song: Song) -> bytes:
    """Serialise a song as a format-1 Standard MIDI File."""

    def tick(beat: float) -> int:
        return int(round(song.swung(beat) * PPQ))

    num, den = song.time_signature
    conductor: list[tuple[int, int, bytes]] = [
        (0, 0, _meta(0x03, _text(song.title))),
        (0, 1, _meta(0x51, struct.pack(">I", int(round(60_000_000 / song.tempo)))[1:])),
        (0, 2, _meta(0x58, bytes([num, den.bit_length() - 1, 24, 8]))),
    ]
    if song.key:
        sharps, minor = theory.parse_key(song.key)
        conductor.append((0, 3, _meta(0x59, struct.pack(">bB", sharps, int(minor)))))
    for section in song.sections:
        conductor.append((int(round(section.beat * PPQ)), 4, _meta(0x06, _text(section.name))))

    chunks = [_track_chunk(conductor)]
    melodic_channels = [c for c in range(16) if c != DRUM_CHANNEL]
    next_channel = 0
    for track in song.tracks:
        if track.kind == "loop" or track.mute or not track.events:
            continue
        if track.kind == "drums":
            channel = DRUM_CHANNEL
        else:
            channel = melodic_channels[next_channel % len(melodic_channels)]
            next_channel += 1
        events: list[tuple[int, int, bytes]] = [(0, 0, _meta(0x03, _text(track.name)))]
        if track.kind != "drums":
            events.append((0, 1, bytes([0xC0 | channel, gm_program(track)])))
        volume = max(0, min(127, int(round(100 * track.volume))))
        pan = max(0, min(127, int(round(64 + 63 * track.pan))))
        events.append((0, 2, bytes([0xB0 | channel, 7, volume])))
        events.append((0, 3, bytes([0xB0 | channel, 10, pan])))
        for event in track.events:
            if event.drum is not None:
                note = DRUMS[event.drum][0]
            elif event.pitch is not None:
                note = event.pitch
            else:
                continue
            start = tick(event.start)
            end = max(start + 1, tick(event.end))
            events.append((start, 10, bytes([0x90 | channel, note, event.velocity])))
            events.append((end, 5, bytes([0x80 | channel, note, 0])))
        chunks.append(_track_chunk(events))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), PPQ)
    return header + b"".join(chunks)


def write_midi(song: Song, path: str | Path) -> Path:
    path = Path(path)
    path.write_bytes(midi_bytes(song))
    return path
