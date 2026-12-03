import numpy as np
import pytest

from garageband_cli.audio.io import write_wav
from garageband_cli.audio.render import PEAK, render_song
from garageband_cli.errors import GBError
from garageband_cli.parser import parse_song
from helpers import SR, dominant_freq, sine


def test_render_basic_song():
    song = parse_song("tempo: 120\n@p instrument=synth:sine\n@d drums\n"
                      "p: A4:h r:h\nd/kick: x---x---x---x---\n")
    result = render_song(song)
    assert result.sample_rate == SR and result.audio.shape[1] == 2
    assert 2.0 <= result.seconds <= 2.0 + 2.6  # one bar plus at most the tail
    assert np.abs(result.audio).max() == pytest.approx(PEAK, rel=1e-3)
    assert [(t.name, t.notes) for t in result.tracks] == [("p", 1), ("d", 4)]


def test_notes_land_at_the_right_time_and_pitch():
    song = parse_song("tempo: 60\nreverb: 0\n@p instrument=synth:sine\np: r:q A4:q r:q E5:q\n")
    audio = render_song(song).audio
    assert np.abs(audio[: int(0.95 * SR)]).max() < 1e-3
    assert dominant_freq(audio[int(1.1 * SR) : int(1.9 * SR)]) == pytest.approx(440, rel=0.01)
    assert dominant_freq(audio[int(3.1 * SR) : int(3.9 * SR)]) == pytest.approx(659.3, rel=0.01)


def test_pan_and_volume():
    song = parse_song("reverb: 0\n@l instrument=synth:sine pan=-1\nl: A4:w\n")
    audio = render_song(song, normalize=False).audio
    assert np.abs(audio[:, 1]).max() < 1e-4 < np.abs(audio[:, 0]).max()

    def peak(volume):
        s = parse_song(f"reverb: 0\n@p instrument=synth:sine volume={volume}\np: A4:w\n")
        return np.abs(render_song(s, normalize=False).audio).max()

    assert peak(0.5) == pytest.approx(peak(1.0) / 2, rel=0.01)


def test_mute_only_and_stems():
    text = ("@a instrument=synth:sine\n@b instrument=synth:saw\n@c instrument=synth:sine mute\n"
            "a: A4:w\nb: A3:w\nc: A5:w\n")
    result = render_song(parse_song(text), stems=True)
    assert set(result.stems) == {"a", "b"}
    assert all(len(stem) == len(result.audio) for stem in result.stems.values())
    assert np.allclose(sum(result.stems.values()), result.audio, atol=1e-3)
    only = render_song(parse_song(text), only={"b"})
    assert [t.name for t in only.tracks] == ["b"]
    with pytest.raises(GBError, match="no track named"):
        render_song(parse_song(text), only={"zzz"})


def test_bars_range():
    song = parse_song("tempo: 120\nreverb: 0\n@p instrument=synth:sine\np: A4:w | A5:w | A6:w\n")
    result = render_song(song, bars=(2, 2))
    assert result.seconds == pytest.approx(2.5, abs=0.01)
    assert dominant_freq(result.audio[: SR]) == pytest.approx(880, rel=0.01)
    with pytest.raises(GBError, match="outside the song"):
        render_song(song, bars=(3, 9))


def test_sampler_track(test_library):
    song = parse_song('reverb: 0\n@p instrument="Test Tone"\np: A3:w\n')
    result = render_song(song)
    assert result.tracks[0].instrument == "Test Tone"
    assert dominant_freq(result.audio[: SR]) == pytest.approx(220, rel=0.01)


def test_missing_instrument_and_fallback():
    song = parse_song('@p instrument="Classical Grand"\n@d kit="SoCal Kit"\np: C4:w\nd: kick\n')
    with pytest.raises(GBError, match="Classical Grand"):
        render_song(song)
    result = render_song(song, fallback=True)
    assert [t.instrument for t in result.tracks] == ["synth:epiano", "drums"]
    assert len(result.notes) == 2 and "Classical Grand" in result.notes[0]


def test_loop_track_tiles_an_audio_file(tmp_path):
    loop = tmp_path / "tone.wav"
    write_wav(loop, sine(330, 0.5), SR)
    song = parse_song(f'tempo: 120\n@l loop="{loop}"\n@p instrument=synth:sine volume=0\n'
                      "l: loop:2m\np: C4:2m\n")
    result = render_song(song)
    assert result.tracks[0].kind == "loop"
    # The half-second file repeats across both bars (four seconds).
    late = result.audio[int(3.0 * SR) : int(3.4 * SR)]
    assert dominant_freq(late) == pytest.approx(330, rel=0.01)
    assert any("no tempo information" in note for note in result.notes)


def test_nothing_to_render():
    song = parse_song("@p instrument=synth:sine mute\n@q instrument=synth:sine\np: C4\nq: r:w C4\n")
    song.tracks[1].events.clear()
    with pytest.raises(GBError, match="nothing to render"):
        render_song(song)
