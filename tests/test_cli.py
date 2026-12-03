import json

import pytest

from garageband_cli import __version__
from garageband_cli.audio.io import open_pcm
from garageband_cli.cli import TEMPLATES, main
from garageband_cli.parser import load_song


def run(capsys, *args):
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--version"])
    assert info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_no_command_prints_help(capsys):
    code, out, _ = run(capsys)
    assert code == 0 and "render" in out and "instruments" in out


@pytest.mark.parametrize("template", list(TEMPLATES))
def test_every_template_is_valid(tmp_path, capsys, template):
    path = tmp_path / "song"
    assert run(capsys, "new", str(path), "-t", template)[0] == 0
    song = load_song(tmp_path / "song.gbs")
    assert song.title == "Song"
    assert song.warnings == []
    assert song.bars >= 4


def test_new_refuses_to_overwrite(tmp_path, capsys):
    path = str(tmp_path / "a.gbs")
    assert run(capsys, "new", path)[0] == 0
    code, _, err = run(capsys, "new", path)
    assert code == 1 and "already exists" in err
    assert run(capsys, "new", path, "--force")[0] == 0


def test_new_list(capsys):
    code, out, _ = run(capsys, "new", "--list")
    assert code == 0 and all(name in out for name in TEMPLATES)


def test_check(tmp_path, capsys):
    path = str(tmp_path / "a.gbs")
    run(capsys, "new", path)
    code, out, err = run(capsys, "check", path)
    assert code == 0 and "96 BPM" in out and "keys" in out and "no problems" in err
    code, out, _ = run(capsys, "check", path, "--json")
    data = json.loads(out)
    assert data["tempo"] == 96 and data["bars"] == 13 and len(data["tracks"]) == 4


def test_check_reports_errors_with_location(tmp_path, capsys):
    path = tmp_path / "bad.gbs"
    path.write_text("@p instrument=synth:sine\np: C4 Q9\n")
    code, _, err = run(capsys, "check", str(path))
    assert code == 1
    assert "bad.gbs:2:7" in err and "p: C4 Q9" in err and "^" in err


def test_strict_turns_warnings_into_errors(tmp_path, capsys):
    path = tmp_path / "w.gbs"
    path.write_text("@p instrument=synth:sine\np: C4:q | D4:w |\n")
    assert run(capsys, "check", str(path))[0] == 0
    code, _, err = run(capsys, "check", str(path), "--strict")
    assert code == 1 and "warning" in err


def test_missing_file(capsys):
    code, _, err = run(capsys, "check", "nope.gbs")
    assert code == 1 and "no such file" in err


def test_render_wav_and_stems(tmp_path, capsys):
    path = str(tmp_path / "a.gbs")
    run(capsys, "new", path)
    out_file = tmp_path / "out" / "a.wav"
    code, _, err = run(capsys, "render", path, "-o", str(out_file), "--stems",
                       str(tmp_path / "stems"), "--bars", "5-6", "--bit-depth", "24")
    assert code == 0 and "wrote" in err
    source = open_pcm(out_file)
    assert source.channels == 2 and source.sample_width == 3
    assert source.frames / source.sample_rate == pytest.approx(5.5, abs=0.05)
    assert sorted(p.name for p in (tmp_path / "stems").iterdir()) == [
        "bass.wav", "drums.wav", "keys.wav", "lead.wav"]


def test_render_default_output_name(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run(capsys, "new", "tune")
    assert run(capsys, "render", "tune.gbs", "-q", "--bars", "1")[0] == 0
    assert (tmp_path / "tune.wav").exists()


def test_render_rejects_unknown_format(tmp_path, capsys):
    path = str(tmp_path / "a.gbs")
    run(capsys, "new", path)
    code, _, err = run(capsys, "render", path, "-o", str(tmp_path / "a.xyz"), "--bars", "1")
    assert code == 1 and "unsupported output format" in err


def test_render_missing_instrument_suggests_fallback(tmp_path, capsys):
    path = str(tmp_path / "a.gbs")
    run(capsys, "new", path, "-t", "band")
    code, _, err = run(capsys, "render", path, "-o", str(tmp_path / "a.wav"))
    assert code == 1 and "Classical Grand" in err
    code, _, err = run(capsys, "render", path, "-o", str(tmp_path / "a.wav"), "--fallback")
    assert code == 0 and "synth:epiano" in err


def test_midi(tmp_path, capsys):
    path = str(tmp_path / "a.gbs")
    run(capsys, "new", path)
    out_file = tmp_path / "a.mid"
    assert run(capsys, "midi", path, "-o", str(out_file))[0] == 0
    assert out_file.read_bytes()[:4] == b"MThd"


def test_instruments(capsys, test_library):
    code, out, _ = run(capsys, "instruments")
    assert code == 0 and "Test Tone" in out and "synth:saw" in out
    code, out, _ = run(capsys, "instruments", "--json")
    names = [i["name"] for i in json.loads(out)]
    assert "Test Tone" in names and "synth:pad" in names and "drums" in names
    code, out, _ = run(capsys, "instruments", "--info", "test tone")
    assert code == 0 and "all installed" in out and "C-1 to G9" in out
    code, _, err = run(capsys, "instruments", "zzzz")
    assert code == 1 and "no instruments match" in err


def test_instruments_without_a_library(capsys):
    code, out, err = run(capsys, "instruments")
    assert code == 0 and "synth:sine" in out and "No GarageBand sampler instruments" in err


def test_loops_without_a_library(capsys):
    code, _, err = run(capsys, "loops")
    assert code == 1 and "no Apple Loops" in err
    code, out, _ = run(capsys, "loops", "--json")
    assert code == 0 and json.loads(out) == []


def test_doctor(capsys):
    code, out, _ = run(capsys, "doctor")
    assert code == 0 and "Sampler instruments" in out and "Cache" in out


def test_examples_are_valid():
    from pathlib import Path

    examples = sorted((Path(__file__).parent.parent / "examples").glob("*.gbs"))
    assert len(examples) >= 4
    for path in examples:
        assert load_song(path).warnings == [], path.name


def test_watch_renders_and_plays_once(tmp_path, capsys, monkeypatch):
    import shutil

    from garageband_cli import cli

    path = str(tmp_path / "a.gbs")
    run(capsys, "new", path)
    true = shutil.which("true")
    monkeypatch.setattr(cli.shutil, "which", lambda name: true if name == "afplay" else None)
    code, _, err = run(capsys, "watch", path, "--once", "--bars", "1")
    assert code == 0 and "▶" in err and "rendered in" in err


def test_watch_reports_song_errors_without_stopping(tmp_path, capsys, monkeypatch):
    import shutil

    from garageband_cli import cli

    path = tmp_path / "bad.gbs"
    path.write_text("@p instrument=synth:sine\np: nope\n")
    true = shutil.which("true")
    monkeypatch.setattr(cli.shutil, "which", lambda name: true if name == "afplay" else None)
    code, _, err = run(capsys, "watch", str(path), "--once")
    assert code == 0 and "not a note" in err
