import struct

from garageband_cli.midi import PPQ, gm_program, midi_bytes
from garageband_cli.parser import parse_song
from garageband_cli.song import Track

SONG = """title: Test
tempo: 100
time: 3/4
key: G major
@piano instrument="Classical Grand" volume=0.5 pan=1
@bass instrument=synth:bass
@drums drums
@beat loop="Some Loop"
== Intro ==
piano: C4:q E4 G4
bass: C2:h.
drums: kick hat snare
"""


def read_midi(data: bytes):
    """A minimal SMF reader: returns (format, ppq, tracks of (tick, bytes))."""
    assert data[:4] == b"MThd"
    fmt, count, ppq = struct.unpack(">HHH", data[8:14])
    pos, tracks = 14, []
    for _ in range(count):
        assert data[pos : pos + 4] == b"MTrk"
        length = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        body, pos = data[pos + 8 : pos + 8 + length], pos + 8 + length
        events, i, tick = [], 0, 0
        while i < len(body):
            delta = 0
            while True:
                byte = body[i]
                i += 1
                delta = (delta << 7) | (byte & 0x7F)
                if not byte & 0x80:
                    break
            tick += delta
            status = body[i]
            if status == 0xFF:
                size = body[i + 2]
                events.append((tick, body[i : i + 3 + size]))
                i += 3 + size
            else:
                size = 2 if status & 0xF0 in (0xC0, 0xD0) else 3
                events.append((tick, body[i : i + size]))
                i += size
        tracks.append(events)
    assert pos == len(data)
    return fmt, ppq, tracks


def test_structure():
    fmt, ppq, tracks = read_midi(midi_bytes(parse_song(SONG)))
    assert (fmt, ppq) == (1, PPQ)
    assert len(tracks) == 4  # conductor + piano + bass + drums; the loop track is left out
    assert all(t[-1][1] == b"\xff\x2f\x00" for t in tracks)


def test_conductor_track():
    _, _, tracks = read_midi(midi_bytes(parse_song(SONG)))
    metas = {e[1][1]: e[1][3:] for e in tracks[0] if e[1][0] == 0xFF}
    assert metas[0x03] == b"Test"
    assert int.from_bytes(metas[0x51], "big") == 600_000  # 100 BPM
    assert metas[0x58][:2] == bytes([3, 2])  # 3/4
    assert metas[0x59] == bytes([1, 0])  # G major: one sharp
    assert metas[0x06] == b"Intro"


def test_notes_channels_and_controllers():
    _, _, tracks = read_midi(midi_bytes(parse_song(SONG)))
    piano, bass, drums = tracks[1:]
    ons = [(tick, e[1], e[2]) for tick, e in piano if e[0] == 0x90]
    assert ons == [(0, 60, 80), (PPQ, 64, 80), (2 * PPQ, 67, 80)]
    offs = [tick for tick, e in piano if e[0] == 0x80]
    assert offs == [PPQ, 2 * PPQ, 3 * PPQ]
    assert (0, bytes([0xB0, 7, 50])) in piano and (0, bytes([0xB0, 10, 127])) in piano
    assert (0, bytes([0xC1, 33])) in bass
    assert [e[1] for _, e in drums if e[0] == 0x99] == [36, 42, 38]
    assert not any(e[0] & 0xF0 == 0xC0 for _, e in drums)


def test_swing_shifts_ticks():
    song = parse_song("swing: 0.75\n@p instrument=synth:sine\np: C4:e D4:e\n")
    _, _, tracks = read_midi(midi_bytes(song))
    ons = [tick for tick, e in tracks[1] if e[0] & 0xF0 == 0x90]
    assert ons == [0, int(PPQ * 0.75)]


def test_gm_program_guess():
    def program(name, **kw):
        return gm_program(Track("t", "instrument", name, **kw))

    assert program("Classical Grand") == 0
    assert program("Upright Jazz Bass") == 32
    assert program("Flute Solo+") == 73
    assert program("Full Organ") == 19
    assert program("synth:saw") == 81
    assert program("Something Odd") == 0
    assert program("Classical Grand", program=11) == 11
