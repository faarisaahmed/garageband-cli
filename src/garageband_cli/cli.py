"""The ``gb`` command."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__, console
from .errors import GBError, SongError
from .midi import write_midi
from .parser import load_song
from .song import Song
from .theory import midi_to_note

EXTENSION = ".gbs"
TEMPLATES = {
    "basic": "A short song using only built-in sounds (works anywhere)",
    "band": "Piano, bass and drums using GarageBand's sampled instruments",
    "beat": "A drum-machine groove written with step patterns",
    "loops": "Apple Loops layered under a melody",
}


# --------------------------------------------------------------------- helpers


def _templates_dir() -> Path:
    return Path(__file__).parent / "templates"


def _print_song_error(exc: SongError) -> None:
    console.error(f"{exc.location()}: {exc.message}")
    if exc.source is not None and exc.line is not None:
        gutter = f"{exc.line:>5} | "
        console.info(console.style(gutter, "dim", stream=sys.stderr) + exc.source.rstrip())
        if exc.col is not None:
            pad = "".join("\t" if ch == "\t" else " " for ch in exc.source[: exc.col - 1])
            console.info(" " * len(gutter) + pad + console.style("^", "red", "bold",
                                                               stream=sys.stderr))
    if exc.hint:
        console.info(f"{console.style(' hint:', 'cyan', stream=sys.stderr)} {exc.hint}")


def _load(path: str, strict: bool = False) -> Song:
    song = load_song(path)
    for warning in song.warnings:
        where = f"{path}:{warning.line}: " if warning.line else ""
        console.warn(f"{where}{warning.message}")
    if strict and song.warnings:
        raise GBError(f"{len(song.warnings)} warning(s) with --strict")
    return song


def _parse_bars(text: str | None) -> tuple[int, int] | None:
    if not text:
        return None
    first, sep, last = text.partition("-")
    try:
        start = int(first)
        end = int(last) if sep and last else start
    except ValueError:
        raise GBError(f"bad --bars value '{text}'", hint="use a range like 5-8, or one bar "
                      "like 3") from None
    return start, end


def _render(song: Song, args, stems: bool = False):
    from .audio.render import render_song

    def progress(report):
        if args.quiet:
            return
        noun = "loop region" if report.kind == "loop" else "note"
        plural = "" if report.notes == 1 else "s"
        console.info(f"  {console.style('♪', 'magenta', stream=sys.stderr)} "
                     f"{report.name:<12} {report.instrument}  "
                     + console.style(f"{report.notes} {noun}{plural}", "dim", stream=sys.stderr))

    only = set(args.only.split(",")) if getattr(args, "only", None) else None
    result = render_song(
        song,
        sample_rate=args.sample_rate,
        fallback=args.fallback,
        normalize=not getattr(args, "no_normalize", False),
        stems=stems,
        bars=_parse_bars(args.bars),
        only=only,
        progress=progress,
    )
    for note in dict.fromkeys(result.notes):
        console.warn(note)
    return result


def _write_audio(audio, sample_rate: int, path: Path, bit_depth: int) -> None:
    from .audio.io import OUTPUT_FORMATS, encode, write_wav

    ext = path.suffix.lower()
    if ext not in OUTPUT_FORMATS:
        raise GBError(f"unsupported output format '{ext or path.name}'",
                      hint="supported: " + " ".join(OUTPUT_FORMATS))
    path.parent.mkdir(parents=True, exist_ok=True)
    if ext == ".wav":
        write_wav(path, audio, sample_rate, bit_depth)
        return
    with tempfile.TemporaryDirectory() as tmp:
        wav = write_wav(Path(tmp) / "render.wav", audio, sample_rate, 24)
        encode(wav, path)


def _add_render_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--bars", metavar="A-B", help="render only these bars, e.g. 5-8")
    p.add_argument("--only", metavar="TRACKS", help="render only these tracks (comma-separated)")
    p.add_argument("--fallback", action="store_true",
                   help="use built-in sounds for instruments that are not installed")
    p.add_argument("--sample-rate", type=int, default=44100, metavar="HZ",
                   help="output sample rate (default: 44100)")
    p.add_argument("--strict", action="store_true", help="treat warnings as errors")
    p.add_argument("-q", "--quiet", action="store_true", help="don't print progress")


# -------------------------------------------------------------------- commands


def cmd_new(args) -> int:
    if args.list:
        console.out(console.table(["TEMPLATE", "DESCRIPTION"],
                                  [[name, text] for name, text in TEMPLATES.items()]))
        return 0
    if not args.name:
        raise GBError("give the new song a name", hint="for example: gb new my-song")
    path = Path(args.name)
    if path.suffix != EXTENSION:
        path = path.with_name(path.name + EXTENSION)
    if path.exists() and not args.force:
        raise GBError(f"{path} already exists", hint="pass --force to overwrite it")
    text = (_templates_dir() / f"{args.template}{EXTENSION}").read_text(encoding="utf-8")
    title = path.stem.replace("-", " ").replace("_", " ").title()
    text = text.replace("{{title}}", title)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    console.ok(f"created {path}")
    console.info(f"  listen to it:        gb play {path}")
    console.info(f"  open in GarageBand:  gb open {path}")
    return 0


def cmd_check(args) -> int:
    song = _load(args.song, args.strict)
    if args.json:
        data = {
            "title": song.title, "artist": song.artist, "tempo": song.tempo,
            "time": "{}/{}".format(*song.time_signature), "key": song.key,
            "bars": song.bars, "seconds": round(song.duration_seconds, 3),
            "tracks": [{"name": t.name, "kind": t.kind, "instrument": t.instrument,
                        "events": len(t.events), "muted": t.mute} for t in song.tracks],
            "sections": [{"name": s.name, "bar": int(s.beat / song.bar_beats) + 1}
                         for s in song.sections],
            "warnings": [{"line": w.line, "message": w.message} for w in song.warnings],
        }  # fmt: skip
        console.out(json.dumps(data, indent=2))
        return 0
    num, den = song.time_signature
    console.out(console.style(song.title, "bold") + (f" by {song.artist}" if song.artist else ""))
    facts = [f"{song.tempo:g} BPM", f"{num}/{den}"]
    if song.key:
        facts.append(song.key)
    facts += [f"{song.bars} bars", console.duration(song.duration_seconds)]
    console.out("  " + " · ".join(facts))
    console.out()
    rows = []
    for t in song.tracks:
        pitches = [e.pitch for e in t.events if e.pitch is not None]
        span = f"{midi_to_note(min(pitches))}-{midi_to_note(max(pitches))}" if pitches else ""
        rows.append([t.name + (" (muted)" if t.mute else ""), t.kind, t.instrument,
                     str(len(t.events)), span])
    console.out(console.table(["TRACK", "KIND", "INSTRUMENT", "NOTES", "RANGE"], rows, right=(3,)))
    if song.sections:
        console.out()
        console.out("Sections: " + ", ".join(
            f"{s.name} (bar {int(s.beat / song.bar_beats) + 1})" for s in song.sections))
    console.ok("no problems found" if not song.warnings else
               f"parsed with {len(song.warnings)} warning(s)")
    return 0


def cmd_render(args) -> int:
    song = _load(args.song, args.strict)
    source = Path(args.song)
    output = Path(args.output) if args.output else Path(source.stem + ".wav")
    if output.is_dir():
        output = output / (source.stem + ".wav")
    if not args.quiet:
        console.info(f"Rendering {console.style(song.title, 'bold', stream=sys.stderr)} "
                     f"({song.bars} bars at {song.tempo:g} BPM)")
    result = _render(song, args, stems=bool(args.stems))
    _write_audio(result.audio, result.sample_rate, output, args.bit_depth)
    console.ok(f"wrote {output} ({console.duration(result.seconds)})")
    if args.stems:
        folder = Path(args.stems)
        for name, audio in result.stems.items():
            _write_audio(audio, result.sample_rate, folder / f"{name}{output.suffix}",
                         args.bit_depth)
        console.ok(f"wrote {len(result.stems)} stem(s) to {folder}/")
    return 0


def _find_player() -> tuple[str, str] | None:
    """Locate an audio player. Returns (name, full path)."""
    for name in ("afplay", "ffplay", "aplay", "paplay"):
        path = shutil.which(name)
        if path:
            return name, path
    return None


def _player_command(player: tuple[str, str], wav: Path) -> list[str]:
    name, path = player
    if name == "ffplay":
        return [path, "-nodisp", "-autoexit", "-loglevel", "error", str(wav)]
    return [path, str(wav)]


def cmd_play(args) -> int:
    song = _load(args.song, args.strict)
    player = _find_player()
    if player is None:
        raise GBError("no audio player found",
                      hint="render to a file instead with: gb render " + args.song)
    result = _render(song, args)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "play.wav"
        _write_audio(result.audio, result.sample_rate, wav, 16)
        if not args.quiet:
            console.info(f"Playing {song.title} ({console.duration(result.seconds)}) "
                         "- press Ctrl-C to stop")
        try:
            subprocess.run(_player_command(player, wav), check=False)
        except KeyboardInterrupt:
            console.info()
    return 0


def _slug(title: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "song"


def cmd_generate(args) -> int:
    from . import ai

    prompt = " ".join(args.prompt).strip()
    if not prompt:
        raise GBError("say what you want", hint='for example: gb generate "a slow lo-fi beat '
                      'in A minor with a mellow piano"')
    existing = None
    if args.edit:
        try:
            existing = Path(args.edit).read_text(encoding="utf-8")
        except OSError as exc:
            raise GBError(f"can't read {args.edit}: {exc.strerror}") from None
    name, backend = ai.pick_backend(args.backend, args.model)
    err = sys.stderr

    def on_attempt(number: int, problems: list[str]) -> None:
        if args.quiet:
            return
        if number == 1:
            via = "the Anthropic API" if name == "api" else "the claude command"
            verb = "Revising" if existing else "Writing"
            console.info(f"{verb} the song with Claude (via {via}). This can take a minute...")
        else:
            console.info(f"  {console.style('↻', 'yellow', stream=err)} fixing "
                         f"{len(problems)} problem(s), attempt {number} of {args.attempts}")
            for problem in problems[:3]:
                console.info(console.style(f"      {problem}", "dim", stream=err))

    result = ai.generate(prompt, backend, existing=existing, attempts=args.attempts,
                         fallback=args.fallback, on_attempt=on_attempt)

    if args.output:
        path = Path(args.output)
        if path.suffix != EXTENSION:
            path = path.with_name(path.name + EXTENSION)
    elif args.edit:
        path = Path(args.edit)
    else:
        base = _slug(result.song.title)
        path = Path(base + EXTENSION)
        counter = 2
        while path.exists():
            path = Path(f"{base}-{counter}{EXTENSION}")
            counter += 1
    if args.edit and path == Path(args.edit):
        backup = path.with_name(path.name + ".bak")
        backup.write_text(existing, encoding="utf-8")
        console.info(f"  previous version kept as {backup}")
    elif path.exists() and not args.force:
        raise GBError(f"{path} already exists", hint="pass --force to overwrite it")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.text, encoding="utf-8")

    song = result.song
    console.ok(f"wrote {path}: {console.style(song.title, 'bold', stream=err)} "
               f"({song.bars} bars, {song.tempo:g} BPM, {console.duration(song.duration_seconds)})")
    for problem in result.problems:
        console.warn(problem)
    if result.problems:
        console.info("  These were left after the last attempt; the song still plays.")
    if args.play:
        args.song, args.strict, args.bars, args.only = str(path), False, None, None
        args.sample_rate = 44100
        return cmd_play(args)
    console.info(f"  hear it:    gb play {path}")
    console.info(f'  change it:  gb generate --edit {path} "what to change"')
    return 0


def cmd_watch(args) -> int:
    path = Path(args.song)
    if not path.is_file():
        raise GBError(f"no such file: {path}")
    player = _find_player()
    if player is None:
        raise GBError("no audio player found")
    console.info(f"Watching {path}. Save the file to hear it again. Press Ctrl-C to stop.")
    process: subprocess.Popen | None = None
    last = None
    args.quiet = True
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "watch.wav"
        try:
            while True:
                try:
                    stamp = path.stat().st_mtime_ns
                except OSError:
                    stamp = last
                if stamp != last:
                    last = stamp
                    if process and process.poll() is None:
                        process.terminate()
                        process.wait()
                    process = _watch_render(args, path, wav, player)
                    if args.once:
                        if process:
                            process.wait()
                        return 0
                time.sleep(0.25)
        except KeyboardInterrupt:
            console.info()
        finally:
            if process and process.poll() is None:
                process.terminate()
    return 0


def _watch_render(args, path: Path, wav: Path, player: tuple[str, str]) -> subprocess.Popen | None:
    """Render the song and start playing it. Problems are printed, not raised."""
    stamp = time.strftime("%H:%M:%S")
    try:
        started = time.time()
        song = _load(str(path))
        result = _render(song, args)
        _write_audio(result.audio, result.sample_rate, wav, 16)
    except SongError as exc:
        _print_song_error(exc)
        return None
    except GBError as exc:
        console.error(exc.message, exc.hint)
        return None
    console.info(f"{console.style(stamp, 'dim', stream=sys.stderr)} "
                 f"{console.style('▶', 'green', stream=sys.stderr)} {song.title} "
                 f"({song.bars} bars, {console.duration(result.seconds)}, "
                 f"rendered in {time.time() - started:.1f}s)")
    return subprocess.Popen(_player_command(player, wav))


def cmd_guide(args) -> int:
    from .ai import notation_guide

    console.out(notation_guide())
    return 0


def _export_midi(song: Song, source: str, output: str | None) -> Path:
    path = Path(output) if output else Path(Path(source).stem + ".mid")
    if path.is_dir():
        path = path / (Path(source).stem + ".mid")
    path.parent.mkdir(parents=True, exist_ok=True)
    skipped = [t.name for t in song.tracks if t.kind == "loop" and not t.mute]
    write_midi(song, path)
    if skipped:
        console.warn("loop tracks can't be written to MIDI and were left out: "
                     + ", ".join(skipped))
    return path


def cmd_midi(args) -> int:
    song = _load(args.song, args.strict)
    path = _export_midi(song, args.song, args.output)
    console.ok(f"wrote {path}")
    return 0


def cmd_open(args) -> int:
    from .audio import library

    song = _load(args.song, args.strict)
    if sys.platform != "darwin" or not library.garageband_installed():
        raise GBError("GarageBand is not installed on this machine",
                      hint=f"export MIDI for another app with: gb midi {args.song}")
    path = _export_midi(song, args.song, args.output)
    console.ok(f"wrote {path}")
    result = subprocess.run(["open", "-a", "GarageBand", str(path)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise GBError(f"couldn't open GarageBand: {result.stderr.strip()}")
    console.ok("opened in GarageBand - each track arrives as its own software instrument")
    return 0


def cmd_instruments(args) -> int:
    from .audio import library
    from .audio.synth import VOICES

    if args.info:
        return _instrument_info(args.info)
    query = (args.query or "").lower()
    instruments = [i for i in library.list_instruments()
                   if query in i.name.lower() or query in i.category.lower()]
    builtin = [f"synth:{v}" for v in VOICES if query in f"synth:{v}"]
    if args.json:
        data = [{"name": i.name, "category": i.category, "path": str(i.path),
                 "source": "garageband"} for i in instruments]
        data += [{"name": name, "category": "Built-in", "path": None, "source": "builtin"}
                 for name in builtin]
        if not query or "drums".startswith(query):
            data.append({"name": "drums", "category": "Built-in", "path": None,
                         "source": "builtin"})
        console.out(json.dumps(data, indent=2))
        return 0
    if instruments:
        console.out(console.table(["INSTRUMENT", "CATEGORY"],
                                  [[i.name, i.category] for i in instruments]))
        console.out()
    elif not query:
        console.info("No GarageBand sampler instruments were found on this machine.")
        console.info("Built-in sounds still work. Run 'gb doctor' for details.\n")
    if builtin:
        console.out(console.style("Built-in: ", "bold") + "  ".join(builtin)
                    + ("  drums" if not query else ""))
    if not instruments and not builtin:
        raise GBError(f"no instruments match '{args.query}'")
    if instruments:
        console.info(f"\n{len(instruments)} GarageBand instrument(s). Use one with: "
                     f"@track instrument=\"{instruments[0].name}\"")
    return 0


def _instrument_info(name: str) -> int:
    from .audio import library
    from .audio.sampler import SamplerInstrument

    info = library.find_instrument(name)
    inst = SamplerInstrument(info)
    low, high = inst.key_range
    found, total = inst.check_samples()
    console.out(console.style(info.name, "bold") + f"  ({info.category})")
    console.out(f"  file:     {info.path}")
    console.out(f"  range:    {midi_to_note(max(0, low))} to {midi_to_note(min(127, high))}")
    console.out(f"  zones:    {len(inst.exs.zones)}")
    status = "all installed" if found == total else f"{found} of {total} installed"
    console.out(f"  samples:  {status}")
    names = inst.articulations()
    if len(names) > 1:
        console.out(f"  articulations ({len(names)}):")
        for group in names[:40]:
            console.out(f"    {group}")
        if len(names) > 40:
            console.out(f"    ... and {len(names) - 40} more")
    return 0


def cmd_loops(args) -> int:
    from .audio import library

    loops = list(library.list_loops())
    words = [w.lower() for w in args.query]

    def matches(loop) -> bool:
        haystack = " ".join(filter(None, [loop.name, loop.genre, loop.category,
                                          loop.descriptors])).lower()
        if any(w not in haystack for w in words):
            return False
        if args.genre and args.genre.lower() not in (loop.genre or "").lower():
            return False
        if args.key and (loop.key or "").lower() != args.key.lower():
            return False
        return True

    found = [l for l in loops if matches(l)]
    if args.json:
        console.out(json.dumps([
            {"name": l.name, "path": str(l.path), "beats": l.beats, "key": l.key,
             "key_type": l.key_type, "genre": l.genre, "category": l.category,
             "tempo": round(l.tempo, 2) if l.tempo else None} for l in found], indent=2))
        return 0
    if not loops:
        raise GBError("no Apple Loops were found on this machine",
                      hint="a loop track can also point at any audio file: "
                      "@beat loop=\"path/to/file.wav\"")
    if not found:
        raise GBError("no loops match that search")
    shown = found if args.all else found[: args.limit]
    rows = []
    for l in shown:
        key = (l.key or "") + ("m" if l.key and l.key_type == "minor" else "")
        rows.append([l.name, l.category or "", l.genre or "", key,
                     str(l.beats or ""), f"{l.tempo:.0f}" if l.tempo else ""])
    console.out(console.table(["LOOP", "TYPE", "GENRE", "KEY", "BEATS", "BPM"], rows,
                              right=(4, 5)))
    if len(found) > len(shown):
        console.info(f"\nShowing {len(shown)} of {len(found)}. Narrow the search or pass --all.")
    console.info(f'\nUse one with: @track loop="{shown[0].name}"')
    return 0


def cmd_doctor(args) -> int:
    from .audio import library
    from .audio.io import cache_dir

    stream = sys.stdout

    def line(good: bool | None, label: str, detail: str) -> None:
        mark = {True: console.style("✓", "green", stream=stream),
                False: console.style("✗", "red", stream=stream),
                None: console.style("-", "yellow", stream=stream)}[good]
        console.out(f"  {mark} {label:<22} {detail}")

    console.out(console.style(f"garageband-cli {__version__}", "bold"))
    console.out(f"  Python {sys.version.split()[0]} on {sys.platform}\n")

    gb = library.garageband_installed()
    line(gb if gb else None, "GarageBand", library.GARAGEBAND_APP if gb else
         "not installed ('gb open' is unavailable)")
    instruments = library.list_instruments()
    line(bool(instruments) or None, "Sampler instruments",
         f"{len(instruments)} found" if instruments else "none found (built-in sounds only)")
    loops = library.list_loops()
    line(bool(loops) or None, "Apple Loops", f"{len(loops)} found" if loops else "none found")
    console.out()
    for tool, purpose, required in (
        ("afconvert", "decodes Apple Loops; writes .m4a", False),
        ("ffmpeg", "writes .mp3; fits loops to tempo", False),
        ("afplay", "plays audio for 'gb play'", False),
    ):
        path = shutil.which(tool)
        line(bool(path) or (False if required else None), tool,
             path or f"not found - {purpose}")
    console.out()
    line(True, "Cache", str(cache_dir()))
    if not instruments:
        console.out("\nEverything still works with built-in sounds (synth:* and drums).")
    return 0


# ---------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gb",
        description="Write music as text, render it with GarageBand's instruments, and open "
                    "it in GarageBand.",
        epilog="quick start:\n"
               '  gb generate "a mellow lo-fi beat"   have Claude write a song\n'
               "  gb new my-song            or start my-song.gbs from a template\n"
               "  gb watch my-song.gbs      replay it every time you save\n"
               "  gb play my-song.gbs       hear it\n"
               "  gb render my-song.gbs     write my-song.wav (or -o my-song.mp3)\n"
               "  gb open my-song.gbs       keep working on it in GarageBand\n\n"
               "Run 'gb <command> --help' for the options of each command.\n"
               "Song format: https://github.com/faarisaahmed/garageband-cli/blob/main/docs/"
               "notation.md",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-V", "--version", action="version",
                        version=f"garageband-cli {__version__}")
    parser.add_argument("--no-color", action="store_true", help="disable coloured output")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p = sub.add_parser("new", help="create a new song file from a template")
    p.add_argument("name", nargs="?", help="file name for the song (.gbs is added if missing)")
    p.add_argument("-t", "--template", choices=list(TEMPLATES), default="basic",
                   help="starting point (default: basic)")
    p.add_argument("--list", action="store_true", help="list the templates")
    p.add_argument("-f", "--force", action="store_true", help="overwrite an existing file")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("generate", help="have Claude write (or revise) a song from a description",
                       description="Describe the music you want and Claude writes the song "
                                   "file. The result is checked and corrected automatically. "
                                   "Uses the Anthropic API if the SDK and a key are set up, "
                                   "otherwise the 'claude' command.")
    p.add_argument("prompt", nargs="+", help="what you want, in plain words")
    p.add_argument("-o", "--output", metavar="FILE",
                   help="where to write the song (default: named after its title)")
    p.add_argument("--edit", metavar="FILE",
                   help="revise this existing song instead of writing a new one")
    p.add_argument("--play", action="store_true", help="play the song when it is ready")
    p.add_argument("--backend", choices=("auto", "api", "claude"), default="auto",
                   help="how to reach Claude (default: auto)")
    p.add_argument("--model", help="model to use instead of the default")
    p.add_argument("--attempts", type=int, default=3,
                   help="how many tries to get a valid song (default: 3)")
    p.add_argument("--fallback", action="store_true",
                   help="allow instruments that are not installed (built-in sounds stand in)")
    p.add_argument("-f", "--force", action="store_true", help="overwrite an existing file")
    p.add_argument("-q", "--quiet", action="store_true", help="don't print progress")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("watch", help="replay a song every time you save it")
    p.add_argument("song", help="song file (.gbs)")
    p.add_argument("--once", action="store_true", help=argparse.SUPPRESS)
    _add_render_options(p)
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("guide", help="print the song format guide")
    p.set_defaults(func=cmd_guide)

    p = sub.add_parser("check", help="validate a song and show a summary")
    p.add_argument("song", help="song file (.gbs)")
    p.add_argument("--json", action="store_true", help="print the summary as JSON")
    p.add_argument("--strict", action="store_true", help="treat warnings as errors")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("render", help="render a song to an audio file")
    p.add_argument("song", help="song file (.gbs)")
    p.add_argument("-o", "--output", metavar="FILE",
                   help="output file; the extension picks the format: "
                        ".wav .mp3 .m4a .flac .aiff .ogg (default: <song>.wav)")
    p.add_argument("--stems", metavar="DIR", help="also write one file per track into DIR")
    p.add_argument("--bit-depth", type=int, choices=(16, 24, 32), default=16,
                   help="WAV bit depth (default: 16)")
    p.add_argument("--no-normalize", action="store_true",
                   help="keep the natural level instead of raising the peak to -1 dBFS")
    _add_render_options(p)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("play", help="render a song and play it")
    p.add_argument("song", help="song file (.gbs)")
    _add_render_options(p)
    p.set_defaults(func=cmd_play)

    p = sub.add_parser("midi", help="export a song as a MIDI file")
    p.add_argument("song", help="song file (.gbs)")
    p.add_argument("-o", "--output", metavar="FILE", help="output file (default: <song>.mid)")
    p.add_argument("--strict", action="store_true", help="treat warnings as errors")
    p.set_defaults(func=cmd_midi)

    p = sub.add_parser("open", help="open a song in GarageBand (via MIDI)")
    p.add_argument("song", help="song file (.gbs)")
    p.add_argument("-o", "--output", metavar="FILE",
                   help="where to write the MIDI file (default: <song>.mid)")
    p.add_argument("--strict", action="store_true", help="treat warnings as errors")
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("instruments", help="list the instruments you can use")
    p.add_argument("query", nargs="?", help="only show instruments matching this text")
    p.add_argument("--info", metavar="NAME", help="show details for one instrument")
    p.add_argument("--json", action="store_true", help="print as JSON")
    p.set_defaults(func=cmd_instruments)

    p = sub.add_parser("loops", help="search the Apple Loops library")
    p.add_argument("query", nargs="*", help="words to search for (name, type or genre)")
    p.add_argument("--genre", help="only this genre")
    p.add_argument("--key", help="only loops in this key, e.g. A")
    p.add_argument("--limit", type=int, default=40, help="rows to show (default: 40)")
    p.add_argument("--all", action="store_true", help="show every match")
    p.add_argument("--json", action="store_true", help="print as JSON")
    p.set_defaults(func=cmd_loops)

    p = sub.add_parser("doctor", help="check what is installed on this machine")
    p.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.no_color:
        console.set_color(False)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except SongError as exc:
        _print_song_error(exc)
        return 1
    except GBError as exc:
        console.error(exc.message, exc.hint)
        return 1
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        console.info()
        return 130


if __name__ == "__main__":
    sys.exit(main())
