"""Checks against a real GarageBand sound library. Skipped where none is installed."""

from pathlib import Path

import numpy as np
import pytest

from garageband_cli.audio import library
from garageband_cli.audio.sampler import SamplerInstrument

GRAND = Path(library.INSTRUMENT_ROOTS[0]) / "Classical Grand.exs"

pytestmark = pytest.mark.skipif(not GRAND.exists(), reason="GarageBand sounds are not installed")


@pytest.fixture(autouse=True)
def real_library(isolated_library, monkeypatch):
    monkeypatch.delenv("GB_NO_SYSTEM_LIBRARY")
    library.clear_caches()


def _fundamental(audio: np.ndarray, sr: int = 44100) -> float:
    mono = audio.mean(axis=1)[int(0.1 * sr) : int(0.6 * sr)]
    spectrum = np.abs(np.fft.rfft(mono * np.hanning(len(mono)), 1 << 17))
    freqs = np.fft.rfftfreq(1 << 17, 1 / sr)
    product = spectrum.copy()
    for h in (2, 3):
        product[: len(spectrum) // h] *= spectrum[::h][: len(spectrum) // h]
    low, high = int(60 / freqs[1]), int(1500 / freqs[1])
    return float(freqs[low + product[low:high].argmax()])


def test_classical_grand_is_in_tune():
    inst = SamplerInstrument(library.find_instrument("Classical Grand"))
    assert inst.check_samples() == (1, 1)
    for pitch in (48, 60, 69):
        note = inst.render(pitch, 90, 1.0)
        expected = 440.0 * 2 ** ((pitch - 69) / 12)
        cents = 1200 * np.log2(_fundamental(note) / expected)
        assert abs(cents) < 30, f"MIDI {pitch} is {cents:+.0f} cents off"


def test_every_instrument_parses():
    instruments = library.list_instruments()
    assert instruments
    for info in instruments:
        inst = SamplerInstrument(info)
        assert inst.exs.zones, info.name


def test_loops_have_metadata():
    loops = library.list_loops()
    if not loops:
        pytest.skip("no Apple Loops installed")
    with_tempo = [l for l in loops if l.tempo]
    assert len(with_tempo) > len(loops) * 0.8
    assert all(40 < l.tempo < 250 for l in with_tempo)
