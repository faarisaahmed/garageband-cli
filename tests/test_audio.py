import struct

import numpy as np
import pytest

from garageband_cli.audio import library
from garageband_cli.audio.exs import parse_exs
from garageband_cli.audio.io import UnsupportedAudio, open_pcm, resample, write_wav
from garageband_cli.audio.sampler import SamplerInstrument
from garageband_cli.audio.synth import VOICES, DrumKit, SynthInstrument
from garageband_cli.errors import GBError
from garageband_cli.song import DRUMS
from helpers import SR, dominant_freq, group_body, sample_body, sine, write_exs, zone_body

# ------------------------------------------------------------------ file I/O


@pytest.mark.parametrize("bits,tolerance", [(16, 1e-3), (24, 1e-5), (32, 1e-6)])
def test_wav_round_trip(tmp_path, bits, tolerance):
    audio = np.stack([sine(440, 0.1), sine(660, 0.1)], axis=1)
    source = open_pcm(write_wav(tmp_path / "a.wav", audio, SR, bits))
    assert (source.sample_rate, source.channels, source.frames) == (SR, 2, len(audio))
    assert np.allclose(source.read(), audio, atol=tolerance)
    assert np.allclose(source.read(100, 50), audio[100:150], atol=tolerance)


def test_read_clamps_to_file(tmp_path):
    source = open_pcm(write_wav(tmp_path / "a.wav", sine(440, 0.01), SR))
    assert len(source.read(source.frames - 10, 500)) == 10
    assert len(source.read(10**9, 5)) == 0


def _aiff(path, samples, sowt=False):
    data = samples.astype("<i2" if sowt else ">i2").tobytes()
    rate = bytes([0x40, 0x0E, 0xAC, 0x44, 0, 0, 0, 0, 0, 0])  # 44100 as 80-bit extended
    comm = struct.pack(">hIh", 1, len(samples), 16) + rate
    if sowt:
        comm += b"sowt" + b"\x00\x00"
    ssnd = struct.pack(">II", 0, 0) + data
    body = (b"AIFC" if sowt else b"AIFF") + b"COMM" + struct.pack(">I", len(comm)) + comm
    body += b"SSND" + struct.pack(">I", len(ssnd)) + ssnd
    path.write_bytes(b"FORM" + struct.pack(">I", len(body)) + body)
    return path


@pytest.mark.parametrize("sowt", [False, True])
def test_aiff(tmp_path, sowt):
    samples = (sine(440, 0.05) * 32767).astype(np.int16)
    source = open_pcm(_aiff(tmp_path / "a.aif", samples, sowt))
    assert (source.sample_rate, source.channels, source.frames) == (SR, 1, len(samples))
    assert np.allclose(source.read()[:, 0], samples / 32768.0, atol=1e-4)


def _caf(path, samples, fmt=b"lpcm"):
    desc = struct.pack(">d4sIIIII", 22050.0, fmt, 0, 2, 1, 1, 16)
    data = struct.pack(">I", 0) + samples.astype(">i2").tobytes()
    path.write_bytes(b"caff\x00\x01\x00\x00" + b"desc" + struct.pack(">q", len(desc)) + desc
                     + b"data" + struct.pack(">q", len(data)) + data)
    return path


def test_caf(tmp_path):
    samples = (sine(440, 0.05, sr=22050) * 32767).astype(np.int16)
    source = open_pcm(_caf(tmp_path / "a.caf", samples))
    assert (source.sample_rate, source.frames) == (22050, len(samples))
    assert np.allclose(source.read()[:, 0], samples / 32768.0, atol=1e-4)


def test_compressed_and_unknown_files_are_rejected(tmp_path):
    with pytest.raises(UnsupportedAudio):
        open_pcm(_caf(tmp_path / "a.caf", np.zeros(10, np.int16), fmt=b"aac "))
    junk = tmp_path / "junk.wav"
    junk.write_bytes(b"not audio at all")
    with pytest.raises(UnsupportedAudio):
        open_pcm(junk)


def test_resample_changes_length_and_pitch():
    out = resample(sine(440, 0.5)[:, None], 2.0)
    assert abs(len(out) - SR // 4) <= 1
    assert dominant_freq(out) == pytest.approx(880, rel=0.01)


# ----------------------------------------------------------------- EXS files


@pytest.mark.parametrize("flagged", [False, True])
def test_parse_exs(tmp_path, flagged):
    path = write_exs(
        tmp_path / "x.exs",
        zones=[("Z1", zone_body(root=60, key_low=48, key_high=71, end=1000, loop=(100, 900))),
               ("Z2", zone_body(root=72, key_low=72, key_high=96, sample=1, group=1,
                                vel=(10, 90), volume=-3, one_shot=True))],
        groups=[("Sustain", group_body(volume=-2)), ("Alt", group_body(vel=(64, 127), rr_prev=0))],
        samples=[("a.wav", sample_body("/tmp/s", "a.wav", 1000)),
                 ("b.wav", sample_body("/tmp/s", "b.wav", 500, channels=2))],
        flagged=flagged,
    )
    inst = parse_exs(path)
    assert [len(inst.zones), len(inst.groups), len(inst.samples)] == [2, 2, 2]
    z1, z2 = inst.zones
    assert (z1.root, z1.key_low, z1.key_high, z1.end) == (60, 48, 71, 1000)
    assert (z1.loop_on, z1.loop_start, z1.loop_end, z1.one_shot) == (True, 100, 900, False)
    assert (z1.vel_low, z1.vel_high) == (0, 127)
    assert (z2.vel_low, z2.vel_high, z2.volume, z2.group, z2.sample) == (10, 90, -3, 1, 1)
    assert z2.one_shot and not z2.loop_on
    assert (inst.groups[0].name, inst.groups[0].volume) == ("Sustain", -2)
    assert (inst.groups[1].vel_low, inst.groups[1].round_robin_prev) == (64, 0)
    assert (inst.samples[1].file_name, inst.samples[1].channels) == ("b.wav", 2)
    assert inst.key_range == (48, 96)


def test_parse_exs_rejects_other_files(tmp_path):
    path = tmp_path / "bad.exs"
    path.write_bytes(b"\x00" * 200)
    with pytest.raises(GBError, match="not an EXS"):
        parse_exs(path)


# ------------------------------------------------------------------- library


def test_library_discovery_and_lookup(test_library):
    names = [i.name for i in library.list_instruments()]
    assert names == ["Test Tone"]
    assert library.find_instrument("test tone").name == "Test Tone"
    assert library.find_instrument("tone").name == "Test Tone"
    with pytest.raises(GBError) as info:
        library.find_instrument("Test Tune")
    assert "Test Tone" in info.value.hint


def test_empty_library():
    assert library.list_instruments() == ()
    with pytest.raises(GBError, match="no GarageBand sampler instruments"):
        library.find_instrument("Classical Grand")


def test_loop_metadata(tmp_path):
    tags = [(b"beat count", b"8"), (b"key signature", b"A"), (b"key type", b"minor"),
            (b"genre", b"Rock/Blues"), (b"category", b"Guitars")]
    uuid = bytes(16) + struct.pack(">I", len(tags))
    uuid += b"".join(k + b"\0" + v + b"\0" for k, v in tags)
    desc = struct.pack(">d4sIIIII", 44100.0, b"lpcm", 0, 2, 1, 1, 16)
    data = struct.pack(">I", 0) + bytes(2 * 44100 * 4)  # 4 seconds
    path = tmp_path / "Loop.caf"
    path.write_bytes(b"caff\x00\x01\x00\x00" + b"desc" + struct.pack(">q", len(desc)) + desc
                     + b"data" + struct.pack(">q", len(data)) + data
                     + b"uuid" + struct.pack(">q", len(uuid)) + uuid)
    info = library.read_loop_info(path)
    assert (info.beats, info.key, info.key_type, info.genre) == (8, "A", "minor", "Rock/Blues")
    assert info.duration == pytest.approx(4.0)
    assert info.tempo == pytest.approx(120.0)


# ------------------------------------------------------------------- sampler


def test_sampler_plays_in_tune(test_library):
    inst = SamplerInstrument(library.find_instrument("Test Tone"))
    assert inst.check_samples() == (1, 1)
    for pitch, freq in [(69, 440.0), (81, 880.0), (57, 220.0), (72, 523.25)]:
        note = inst.render(pitch, 100, 0.5)
        assert note.shape[1] == 2
        assert dominant_freq(note[: SR // 2]) == pytest.approx(freq, rel=0.01)


def test_sampler_loops_past_the_sample_end(test_library):
    inst = SamplerInstrument(library.find_instrument("Test Tone"), release=0.1)
    note = inst.render(69, 100, 3.0)  # the sample is only one second long
    assert len(note) == pytest.approx(3.1 * SR, abs=2)
    late = note[int(2.5 * SR) : int(2.9 * SR)]
    assert np.abs(late).max() > 0.1
    assert dominant_freq(late) == pytest.approx(440, rel=0.01)


def test_sampler_velocity_and_release(test_library):
    inst = SamplerInstrument(library.find_instrument("Test Tone"), release=0.2)
    loud, soft = inst.render(69, 120, 0.5), inst.render(69, 40, 0.5)
    assert np.abs(loud).max() > 2 * np.abs(soft).max()
    assert np.abs(loud[-10:]).max() < 1e-3  # the release fades to silence
    assert inst.render(69, 120, 0.5) is loud  # cached


def test_sampler_missing_samples(tmp_path, monkeypatch):
    write_exs(tmp_path / "i" / "Ghost.exs",
              zones=[("Z", zone_body(root=60, end=100))], groups=[("G", group_body())],
              samples=[("nope.wav", sample_body("/nonexistent", "nope.wav", 100))])
    monkeypatch.setenv("GB_INSTRUMENT_PATH", str(tmp_path / "i"))
    library.clear_caches()
    inst = SamplerInstrument(library.find_instrument("Ghost"))
    assert len(inst.render(60, 100, 0.5)) == 0
    assert inst.missing == {"nope.wav"}
    assert inst.check_samples() == (0, 1)


def test_sampler_prefers_plain_articulations(tmp_path, monkeypatch):
    folder = tmp_path / "s"
    folder.mkdir()
    write_wav(folder / "low.wav", sine(220, 0.5), SR)
    write_wav(folder / "high.wav", sine(880, 0.5), SR)
    write_exs(tmp_path / "i" / "Two.exs",
              zones=[("stac", zone_body(root=69, sample=0, group=0, end=SR // 2)),
                     ("sus", zone_body(root=69, sample=1, group=1, end=SR // 2))],
              groups=[("Staccato", group_body()), ("Sustain", group_body())],
              samples=[("low.wav", sample_body(str(folder), "low.wav", SR // 2)),
                       ("high.wav", sample_body(str(folder), "high.wav", SR // 2))])
    monkeypatch.setenv("GB_INSTRUMENT_PATH", str(tmp_path / "i"))
    library.clear_caches()
    info = library.find_instrument("Two")
    plain = SamplerInstrument(info).render(69, 100, 0.3)
    assert dominant_freq(plain) == pytest.approx(880, rel=0.02)
    stac = SamplerInstrument(info, articulation="stac")
    assert dominant_freq(stac.render(69, 100, 0.3)) == pytest.approx(220, rel=0.02)
    assert SamplerInstrument(info).articulations() == ["Staccato", "Sustain"]
    with pytest.raises(GBError, match="no articulation"):
        SamplerInstrument(info, articulation="pizz")


# --------------------------------------------------------------------- synth


@pytest.mark.parametrize("voice", list(VOICES))
def test_synth_voices(voice):
    note = SynthInstrument(voice).render(69, 100, 0.5)
    assert note.shape[1] == 2 and len(note) >= SR // 2
    assert np.isfinite(note).all() and 0.01 < np.abs(note).max() <= 1.0
    # The strongest partial is the fundamental or (for detuned voices) a low harmonic.
    if voice == "bell":
        return  # bells are inharmonic by design
    ratio = dominant_freq(note[: SR // 2]) / 440.0
    assert 1 <= round(ratio) <= 4 and abs(ratio - round(ratio)) < 0.03


def test_unknown_synth_voice():
    with pytest.raises(GBError, match="unknown synth voice"):
        SynthInstrument("kazoo")


@pytest.mark.parametrize("drum", list(DRUMS))
def test_drum_kit(drum):
    kit = DrumKit()
    hit = kit.hit(drum, 100)
    assert hit.shape[1] == 2 and len(hit) > 100
    assert np.isfinite(hit).all() and 0.01 < np.abs(hit).max() <= 1.5
    assert np.abs(kit.hit(drum, 40)).max() < np.abs(hit).max()
    assert np.array_equal(DrumKit().hit(drum, 100), hit)  # deterministic
