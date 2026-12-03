"""Reader for EXS24 sampler instruments (``.exs``), the format GarageBand and
Logic use for their sampled instruments.

The format is undocumented. This reader covers what is needed to play an
instrument back: zones (key and velocity ranges, tuning, sample region, loop
points), groups (volume, velocity range, round-robin order) and sample
references. Modulation, filters and envelopes are not read.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

from ..errors import GBError

_HEADER = 84
_MAGIC_LE = (b"TBOS", b"JBOS")
_MAGIC_BE = (b"SOBT", b"SOBJ")

_TYPE_ZONE, _TYPE_GROUP, _TYPE_SAMPLE = 1, 2, 3


@dataclass
class Zone:
    name: str
    root: int
    fine_tune: int  # cents
    pan: int
    volume: int  # dB
    key_low: int
    key_high: int
    vel_low: int
    vel_high: int
    start: int  # frames into the sample file
    end: int
    loop_start: int
    loop_end: int
    loop_on: bool
    one_shot: bool
    pitch_track: bool
    reverse: bool
    group: int
    sample: int


@dataclass
class Group:
    name: str
    volume: int = 0  # dB
    pan: int = 0
    vel_low: int = 0
    vel_high: int = 127
    round_robin_prev: int = -1  # index of the previous group in a round-robin chain


@dataclass
class SampleRef:
    name: str
    frames: int
    sample_rate: int
    channels: int
    folder: str
    file_name: str


@dataclass
class ExsInstrument:
    path: Path
    zones: list[Zone] = field(default_factory=list)
    groups: list[Group] = field(default_factory=list)
    samples: list[SampleRef] = field(default_factory=list)

    @property
    def key_range(self) -> tuple[int, int]:
        if not self.zones:
            return (0, 0)
        return (min(z.key_low for z in self.zones), max(z.key_high for z in self.zones))


def _cstr(data: bytes) -> str:
    return data.split(b"\0", 1)[0].decode("utf-8", "replace")


def parse_exs(path: str | Path) -> ExsInstrument:
    """Parse an ``.exs`` file. Raises GBError if it is not a readable EXS instrument."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise GBError(f"can't read {path}: {exc.strerror}") from None
    if len(data) < _HEADER or data[16:20] not in _MAGIC_LE + _MAGIC_BE:
        raise GBError(f"{path.name} is not an EXS sampler instrument")
    e = ">" if data[16:20] in _MAGIC_BE else "<"

    inst = ExsInstrument(path)
    pos = 0
    while pos + _HEADER <= len(data):
        if data[pos + 16 : pos + 20] not in _MAGIC_LE + _MAGIC_BE:
            break
        sig, size = struct.unpack(e + "II", data[pos : pos + 8])
        if sig & 0x80000000:
            size &= ~0x8000  # a flag bit, not part of the length, in this variant
        name = _cstr(data[pos + 20 : pos + 84])
        body = data[pos + _HEADER : pos + _HEADER + size]
        kind = (sig >> 24) & 0x0F
        try:
            if kind == _TYPE_ZONE and len(body) >= 96:
                inst.zones.append(_zone(name, body, e))
            elif kind == _TYPE_GROUP and len(body) >= 7:
                inst.groups.append(_group(name, body, e))
            elif kind == _TYPE_SAMPLE and len(body) >= 336:
                inst.samples.append(_sample(name, body, e))
        except struct.error:
            pass
        pos += _HEADER + size
    return inst


def _zone(name: str, b: bytes, e: str) -> Zone:
    opts, root, fine, pan, volume, _scale, key_low, key_high = struct.unpack("BbbbbBBB", b[0:8])
    vel_low, vel_high = b[9], b[10]
    start, end, loop_start, loop_end = struct.unpack(e + "iiii", b[12:28])
    loop_opts = b[33]
    group, sample = struct.unpack(e + "iI", b[88:96])
    if not (opts & 0x08) or vel_low > vel_high:
        vel_low, vel_high = 0, 127  # the range only applies when the zone enables it
    return Zone(
        name=name, root=root, fine_tune=fine, pan=pan, volume=volume,
        key_low=key_low, key_high=key_high, vel_low=vel_low, vel_high=vel_high,
        start=start, end=end, loop_start=loop_start, loop_end=loop_end,
        loop_on=bool(loop_opts & 1), one_shot=bool(opts & 1), pitch_track=not (opts & 2),
        reverse=bool(opts & 4), group=group, sample=sample,
    )  # fmt: skip


def _group(name: str, b: bytes, e: str) -> Group:
    volume, pan = struct.unpack("bb", b[0:2])
    vel_low, vel_high = b[5], b[6]
    if vel_low > vel_high or (vel_low == 0 and vel_high == 0):
        vel_low, vel_high = 0, 127
    rr_prev = -1
    if len(b) >= 84:
        rr_prev = struct.unpack(e + "i", b[80:84])[0]
    return Group(name=name, volume=volume, pan=pan, vel_low=vel_low, vel_high=vel_high,
                 round_robin_prev=rr_prev)


def _sample(name: str, b: bytes, e: str) -> SampleRef:
    _, frames, rate, _bits, channels = struct.unpack(e + "iiiii", b[0:20])
    return SampleRef(name=name, frames=frames, sample_rate=rate, channels=channels,
                     folder=_cstr(b[80:336]), file_name=_cstr(b[336:592]) or name)
