import pytest

from garageband_cli.errors import SongError
from garageband_cli.parser import parse_song, strip_comment

HEAD = "tempo: 120\n@p instrument=synth:sine\n@d drums\n"


def song(body: str, head: str = HEAD):
    return parse_song(head + body)


def events(s, name="p"):
    track = next(t for t in s.tracks if t.name == name)
    return [(e.start, e.duration, e.pitch if e.pitch is not None else e.drum) for e in track.events]


def test_header():
    s = parse_song('title: "My Song"\nartist: Me\ntempo: 90 bpm\ntime: 6/8\nkey: D minor\n'
                   "swing: 60%\nreverb: 0.3\n@p instrument=synth:saw\np: C4:e*6\n")
    assert (s.title, s.artist, s.tempo, s.time_signature) == ("My Song", "Me", 90, (6, 8))
    assert s.key == "D minor" and s.swing == pytest.approx(0.6) and s.reverb == 0.3
    assert s.bar_beats == 3 and s.bars == 1


def test_notes_and_sticky_duration():
    s = song("p: C4 D4:e E4 r F4:h\n")
    assert events(s) == [(0, 1, 60), (1, 0.5, 62), (1.5, 0.5, 64), (2.5, 2, 65)]


def test_chords_and_symbols():
    s = song("p: [C4 E4 G4]:h <Am>:h\n")
    assert events(s) == [(0, 2, 60), (0, 2, 64), (0, 2, 67), (2, 2, 57), (2, 2, 60), (2, 2, 64)]


def test_repeats_and_patterns():
    s = song("let riff = C4:e D4\np: $riff*2 (E4:q)*2 G4*2\n")
    assert [e[2] for e in events(s)] == [60, 62, 60, 62, 64, 64, 67, 67]
    assert s.length_beats == 8


def test_nested_repeats():
    s = song("p: ((C4:q)*2 D4)*2\n")
    assert [e[2] for e in events(s)] == [60, 60, 62, 60, 60, 62]


def test_lines_append_and_continue():
    s = song("p: C4:w\np: D4:w\n   | E4:w\n")
    assert [e[0] for e in events(s)] == [0, 4, 8]


def test_lanes_run_in_parallel():
    s = song("p/left: C3:w\np/right: E4:h G4:h\n")
    assert events(s) == [(0, 4, 48), (0, 2, 64), (2, 2, 67)]


def test_sections_align_tracks():
    s = song("== A ==\np: C4:q\nd: kick:q*6\n== B ==\np: D4:q\n")
    assert events(s)[1][0] == 8  # the 6-beat drum part rounds up to two bars
    assert [(x.name, x.beat) for x in s.sections] == [("A", 0), ("B", 8)]


def test_drums_and_steps():
    s = song("d: kick snare [kick hat]\nd/hat: x-Xo\n")
    ev = events(s, "d")
    assert (0, 1, "kick") in ev and (2, 1, "hat") in ev
    hats = [e for e in next(t for t in s.tracks if t.name == "d").events
            if e.drum == "hat" and e.duration == 0.25]
    assert [(h.start, h.velocity) for h in hats] == [(0, 80), (0.5, 105), (0.75, 40)]


def test_steps_option():
    s = parse_song("@d drums steps=8\nd/kick: x-x-\n")
    assert [e.start for e in s.tracks[0].events] == [0, 1]


def test_dynamics_are_sticky():
    s = song("p: C4 !ff D4 E4 !30 F4\n")
    track = s.tracks[0]
    assert [e.velocity for e in track.events] == [80, 112, 112, 30]


def test_octave_and_transpose():
    s = parse_song("@p instrument=synth:sine octave=1 transpose=2\np: C4\n")
    assert s.tracks[0].events[0].pitch == 74


def test_track_options():
    s = parse_song('@p instrument="Classical Grand" volume=0.5 pan=-0.3 articulation=sus '
                   "release=0.5 program=4 mute\np: C4\n@q instrument=synth:saw\nq: C4\n")
    t = s.tracks[0]
    assert (t.instrument, t.volume, t.pan, t.articulation, t.release, t.program, t.mute) == (
        "Classical Grand", 0.5, -0.3, "sus", 0.5, 4, True)


def test_loop_track():
    s = parse_song('@p instrument=synth:sine\n@l loop="Some Loop"\n'
                   "p: C4:8m\nl: loop:2m r:2m loop:4m\n")
    loop = s.tracks[1]
    assert loop.kind == "loop" and loop.instrument == "Some Loop"
    assert [(e.start, e.duration) for e in loop.events] == [(0, 8), (16, 16)]


def test_loop_without_pattern_fills_the_song():
    s = parse_song('@p instrument=synth:sine\n@l loop="x"\np: C4:6m\n')
    assert [(e.start, e.duration) for e in s.tracks[1].events] == [(0, 24)]


def test_comments():
    assert strip_comment("p: F#4 C4  # a comment") == "p: F#4 C4  "
    assert strip_comment("# whole line") == ""
    assert strip_comment('@p instrument="A #1" // note') == '@p instrument="A #1" '
    s = song("p: F#4 Bb3 # trailing\n// another\n")
    assert [e[2] for e in events(s)] == [66, 58]


def test_bar_check_warns_once_per_bad_bar():
    s = song("p: C4:q D4 E4 | F4:w | G4:w |\n")
    bar_warnings = [w.message for w in s.warnings if "bar" in w.message]
    assert len(bar_warnings) == 1
    assert "bar 1" in bar_warnings[0] and "3 beats" in bar_warnings[0]


def test_bar_check_accepts_multiple_bars():
    s = song("p: C4:2m | D4:w |\n")
    assert not [w for w in s.warnings if "bar" in w.message]


def test_swing_moves_offbeats():
    s = parse_song("swing: 0.66\n@p instrument=synth:sine\np: C4:e D4\n")
    assert s.swung(0.5) == pytest.approx(0.66)
    assert s.swung(1.0) == 1.0 and s.swung(0.25) == pytest.approx(0.33)


@pytest.mark.parametrize("body,fragment", [
    ("p: H4\n", "not a note"),
    ("p: C\n", "not a note"),
    ("p: C4:z\n", "not a duration"),
    ("p: (C4\n", "never closed"),
    ("p: C4)\n", "unexpected ')'"),
    ("p: [C4\n", "unexpected '['"),
    ("p: $nope\n", "unknown pattern"),
    ("x: C4\n", "unknown track"),
    ("p: <Xyz>\n", "not a chord"),
    ("p: !loud\n", "not a dynamic"),
    ("d: boom\n", "unknown drum"),
    ("d: x-x-\n", "step patterns need a lane"),
    ("p: kick\n", "not a note"),
    ("@p instrument=synth:saw\n", "already defined"),
    ("@z nonsense=1\n", "unknown track option"),
    ("@z volume=loud\n", "not a number"),
    ("@z volume=9\n", "must be between"),
    ("@tempo instrument=synth:saw\n", "reserved"),
    ("tempo: fast\n", "bad tempo"),
    ("time: 4/3\n", "unsupported time signature"),
    ("what is this\n", "can't understand"),
    ("let a = $a\np: $a\n", "nested too deeply"),
    ("p: (C4)*0\n", "repeat count"),
])
def test_errors(body, fragment):
    with pytest.raises(SongError) as info:
        song(body)
    assert fragment in info.value.message


def test_error_location_and_hint():
    with pytest.raises(SongError) as info:
        parse_song("tempo: 120\n@p instrument=synth:sine\np: C4 D4 Xq E4\n", "tune.gbs")
    err = info.value
    assert (err.line, err.col) == (3, 10)
    assert err.location() == "tune.gbs:3:10"
    assert err.source == "p: C4 D4 Xq E4"


def test_hints():
    with pytest.raises(SongError) as info:
        song("p: Am7\n")
    assert "<Am7>" in info.value.hint
    with pytest.raises(SongError) as info:
        song("pp: C4\n")
    assert "did you mean 'p'" in info.value.hint


def test_empty_songs():
    with pytest.raises(SongError, match="no tracks"):
        parse_song("tempo: 100\n")
    with pytest.raises(SongError, match="no notes"):
        parse_song("@p instrument=synth:sine\n")


def test_time_signature_must_come_first():
    with pytest.raises(SongError, match="before any notes"):
        song("p: C4\ntime: 3/4\n")


def test_let_can_continue_on_bar_lines():
    s = song("let tune = C4:q D4 E4 F4\n         | G4:h E4:h\np: $tune | A4:w\n")
    assert [e[2] for e in events(s)] == [60, 62, 64, 65, 67, 64, 69]
    assert not [w for w in s.warnings if "bar" in w.message]
