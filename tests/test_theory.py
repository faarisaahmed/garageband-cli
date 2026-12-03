from fractions import Fraction as F

import pytest

from garageband_cli import theory


@pytest.mark.parametrize("name,midi", [("C4", 60), ("A4", 69), ("F#3", 54), ("Bb2", 46),
                                       ("C-1", 0), ("G9", 127), ("c4", 60), ("Cb4", 59)])
def test_note_to_midi(name, midi):
    assert theory.note_to_midi(name) == midi


@pytest.mark.parametrize("bad", ["H4", "C", "C10", "4C", "A9", ""])
def test_bad_notes(bad):
    with pytest.raises(ValueError):
        theory.note_to_midi(bad)


def test_midi_to_note_round_trip():
    for midi in range(0, 128):
        assert theory.note_to_midi(theory.midi_to_note(midi)) == midi


@pytest.mark.parametrize("text,beats", [
    ("w", 4), ("h", 2), ("q", 1), ("e", F(1, 2)), ("s", F(1, 4)), ("t", F(1, 8)),
    ("q.", F(3, 2)), ("h..", F(7, 2)), ("e3", F(1, 3)), ("3q", 3), ("w+h", 6),
    ("1.5", F(3, 2)), ("1/3", F(1, 3)), ("m", 4), ("2m", 8), ("q+e", F(3, 2)),
])
def test_durations(text, beats):
    assert theory.parse_duration(text, F(4)) == beats


def test_bar_duration_follows_time_signature():
    assert theory.parse_duration("2m", F(3)) == 6


@pytest.mark.parametrize("bad", ["", "x", "q..q", "0", "q+", "-1"])
def test_bad_durations(bad):
    with pytest.raises(ValueError):
        theory.parse_duration(bad, F(4))


@pytest.mark.parametrize("symbol,notes", [
    ("C", [48, 52, 55]),
    ("Am", [57, 60, 64]),
    ("G7", [55, 59, 62, 65]),
    ("F#m7b5", [54, 57, 60, 64]),
    ("Bbmaj7", [58, 62, 65, 69]),
    ("C@4", [60, 64, 67]),
    ("C/E", [40, 48, 52, 55]),
    ("Dsus4", [50, 55, 57]),
])
def test_chords(symbol, notes):
    assert theory.parse_chord(symbol) == notes


@pytest.mark.parametrize("bad", ["H", "Cfoo", "C/x", "C@x", ""])
def test_bad_chords(bad):
    with pytest.raises(ValueError):
        theory.parse_chord(bad)


def test_dynamics():
    assert theory.parse_dynamic("mf") == 80
    assert theory.parse_dynamic("100") == 100
    assert theory.parse_dynamic("pp") < theory.parse_dynamic("ff")
    with pytest.raises(ValueError):
        theory.parse_dynamic("loud")
    with pytest.raises(ValueError):
        theory.parse_dynamic("200")


@pytest.mark.parametrize("text,expected", [("C major", (0, False)), ("A minor", (0, True)),
                                           ("F# minor", (3, True)), ("Bb major", (-2, False)),
                                           ("G", (1, False)), ("Eb", (-3, False))])
def test_keys(text, expected):
    assert theory.parse_key(text) == expected


def test_bad_key():
    with pytest.raises(ValueError):
        theory.parse_key("H major")
