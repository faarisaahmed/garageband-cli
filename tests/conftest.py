import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def isolated_library(tmp_path, monkeypatch):
    """Keep tests independent of whatever sounds are installed on this machine."""
    from garageband_cli.audio import library

    monkeypatch.setenv("GB_NO_SYSTEM_LIBRARY", "1")
    monkeypatch.setenv("GB_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NO_COLOR", "1")
    for name in ("GB_INSTRUMENT_PATH", "GB_SAMPLE_PATH", "GB_LOOP_PATH"):
        monkeypatch.delenv(name, raising=False)
    library.clear_caches()
    yield
    library.clear_caches()


@pytest.fixture
def test_library(tmp_path, monkeypatch):
    """A library containing one synthetic sampler instrument, 'Test Tone'."""
    from garageband_cli.audio import library
    from helpers import make_instrument

    root = tmp_path / "lib"
    make_instrument(root)
    monkeypatch.setenv("GB_INSTRUMENT_PATH", str(root / "instruments"))
    monkeypatch.setenv("GB_SAMPLE_PATH", str(root / "samples"))
    library.clear_caches()
    return root
