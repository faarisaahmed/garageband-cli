# garageband-cli

[![CI](https://github.com/faarisaahmed/garageband-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/faarisaahmed/garageband-cli/actions/workflows/ci.yml)

Describe a song in a sentence and hear it played with GarageBand's own
instruments, without opening GarageBand.

```console
$ gb generate "a warm, slow lo-fi hip hop beat with mellow piano, upright bass and a flute melody" --play
Writing the song with Claude (via the claude command). This can take a minute...
✓ wrote paper-lanterns.gbs: Paper Lanterns (36 bars, 74 BPM, 1:57)
Playing Paper Lanterns (1:59) - press Ctrl-C to stop
```

The song is a plain text file you can read, edit by hand, or change by asking:

```console
$ gb generate --edit paper-lanterns.gbs "make it a bit faster and swap the flute for a clarinet"
✓ wrote paper-lanterns.gbs: Paper Lanterns (36 bars, 82 BPM, 1:45)
```

When you want to keep going in GarageBand, `gb open paper-lanterns.gbs` sends
it there. That song is in [examples/paper-lanterns.gbs](examples/paper-lanterns.gbs).

You can also write songs yourself. This is a complete one:

```
title: First Light
tempo: 96
key: A minor

@piano  instrument="Classical Grand"
@bass   instrument="Upright Jazz Bass" octave=1
@drums  drums

piano:       <Am7>:w | <Fmaj7>:w | <C>:w | <G>:w
bass:        A1:q. A1:e r:q E2 | F1:q. F1:e r:q C2 | C2:q. C2:e r:q G1 | G1:q. G1:e r:q D2
drums/kick:  (x-------x-x-----)*4
drums/snare: (----x-------x---)*4
drums/hat:   (x-x-x-x-x-x-x-x-)*4
```

```console
$ gb render first-light.gbs -o first-light.mp3
Rendering First Light (4 bars at 96 BPM)
  ♪ piano        Classical Grand  14 notes
  ♪ bass         Upright Jazz Bass  12 notes
  ♪ drums        drums  52 notes
✓ wrote first-light.mp3 (0:12)
```

## Install

Requires Python 3.10 or newer.

```sh
# with uv
uv tool install git+https://github.com/faarisaahmed/garageband-cli

# or with pipx
pipx install git+https://github.com/faarisaahmed/garageband-cli
```

This installs the `gb` command (also available as `garageband`). Then check
what it found on your machine:

```console
$ gb doctor
  ✓ GarageBand             /Applications/GarageBand.app
  ✓ Sampler instruments    79 found
  ✓ Apple Loops            1757 found
  ✓ afconvert              /usr/bin/afconvert
  ✓ ffmpeg                 /opt/homebrew/bin/ffmpeg
  ✓ afplay                 /usr/bin/afplay
```

`ffmpeg` is optional. It is needed to write MP3 files and to fit Apple Loops to
a song's tempo without changing their pitch (`brew install ffmpeg`).

## Quick start

```sh
gb generate "an upbeat funk groove with brass stabs" --play   # have Claude write one
gb new my-song            # or start my-song.gbs from a template
gb watch my-song.gbs      # replay it every time you save the file
gb render my-song.gbs     # write my-song.wav
gb open my-song.gbs       # open it in GarageBand
```

`gb new --list` shows the templates. `basic` and `beat` use only built-in
sounds; `band` and `loops` use GarageBand's library.

## Commands

| Command          | What it does                                                        |
| ---------------- | ------------------------------------------------------------------- |
| `gb generate`    | Have Claude write a song from a description, or revise one with `--edit` |
| `gb watch`       | Replay a song every time the file is saved                          |
| `gb new`         | Create a song file from a template                                  |
| `gb check`       | Validate a song and show its tracks, length and any warnings        |
| `gb render`      | Render to `.wav`, `.mp3`, `.m4a`, `.flac`, `.aiff` or `.ogg`        |
| `gb play`        | Render and play straight away                                       |
| `gb midi`        | Export a Standard MIDI File                                         |
| `gb open`        | Export MIDI and open it in GarageBand                               |
| `gb instruments` | List the instruments you can use, or inspect one with `--info`      |
| `gb loops`       | Search the Apple Loops library by name, type, genre or key          |
| `gb guide`       | Print the song format guide                                         |
| `gb doctor`      | Show what is installed and what each optional tool is for           |

Useful options for `render` and `play`:

```sh
gb render song.gbs -o song.mp3        # the extension picks the format
gb render song.gbs --stems stems/     # also write one file per track
gb render song.gbs --bars 9-16        # only part of the song
gb render song.gbs --only piano,bass  # only some tracks
gb render song.gbs --fallback         # swap missing instruments for built-in sounds
gb render song.gbs --bit-depth 24 --sample-rate 48000
```

`gb check`, `gb instruments` and `gb loops` accept `--json` for scripting.
Progress and warnings go to stderr, so stdout stays clean for pipes.

## Generating songs

`gb generate` sends your description to Claude along with the song format
guide and the list of instruments installed on your machine. The reply is
checked: every bar must add up, every instrument must exist. Anything wrong is
sent back to be fixed, up to three times, so what lands on disk plays.

It reaches Claude in one of two ways, picked automatically:

- **The `claude` command**, if you have [Claude Code](https://claude.com/claude-code)
  installed. It uses the login you already have.
- **The Anthropic API**, if you install the extra and set a key:

  ```sh
  uv tool install "garageband-cli[ai] @ git+https://github.com/faarisaahmed/garageband-cli"
  export ANTHROPIC_API_KEY=...
  ```

  API calls are billed to your Anthropic account. The default model is Claude
  Opus 5.5; if it declines a request, the API retries on a fallback model.

Use `--backend api` or `--backend claude` to choose, and `--model` to pick a
different model. Your description and your instrument names are sent to
Anthropic; your audio files are not.

## Writing songs

The full guide is in [docs/notation.md](docs/notation.md). The short version:

```
# Settings
tempo: 110
swing: 58%

# Tracks: a GarageBand instrument, a built-in synth, drums, or an Apple Loop
@keys   instrument="Classical Grand" volume=0.9
@lead   instrument=synth:lead pan=0.2
@drums  drums
@groove loop="Sly Dog Lead Guitar 01"

# Notes are name + octave. A duration (:w :h :q :e :s) sticks until changed.
keys: C4:q E4 G4:h | [C4 E4 G4]:w | <Am7>:h <F/C>:h

# Repeats, reusable patterns, dynamics
let riff = A4:e C5 E5 C5
lead: !f $riff*2 | (D5:q r)*2

# Drum step patterns: 16 steps to the bar
drums/kick:  x---x---x---x---
drums/snare: ----x-------x---

# Sections keep every track lined up
== Chorus ==
```

Mistakes are reported with the exact place and a suggestion:

```console
$ gb check song.gbs
error: song.gbs:12:7: 'Am7' is not a note, rest or pattern
   12 | p: C4 Am7 D4
              ^
 hint: for a chord symbol write <Am7>
```

More songs to read and change are in [examples/](examples).

## How it works

GarageBand has no scripting interface for building songs, and its project
format is undocumented. So `gb` works alongside GarageBand instead of driving
it:

- **Sound.** `gb` has its own audio engine. It reads the sampler instruments
  (`.exs`) and Apple Loops already installed with GarageBand, straight from
  `/Library/Application Support/GarageBand`, `/Library/Application Support/Logic`
  and `/Library/Audio/Apple Loops`, and plays them itself. Rendering never
  launches GarageBand.
- **Hand-off.** `gb open` writes a MIDI file and opens it in GarageBand, which
  creates one software-instrument track per part with the tempo, key and
  section markers in place.

No Apple sounds are included in this project. Everything is read from your own
installation when you render. On a machine without GarageBand, the built-in
synth and drum kit still work, so songs can be written and rendered anywhere.

To use sounds stored somewhere else, set `GB_INSTRUMENT_PATH`,
`GB_SAMPLE_PATH` or `GB_LOOP_PATH` to one or more folders (separated by `:`).

## Limitations

- `gb` does not read or write `.band` project files. Work moves into
  GarageBand as MIDI, and there is no way back from a GarageBand project to a
  `.gbs` file.
- Audio from `gb render` will not sound identical to GarageBand playing the
  same notes. The engine plays each instrument's samples at the right pitch,
  velocity layer and loop points, but does not reproduce GarageBand's filters,
  envelopes, round-robin sample rotation or channel effects.
- When MIDI is opened in GarageBand, GarageBand chooses the instrument for each
  track from its General MIDI program, which may not be the instrument named in
  the song. Loop tracks are not part of the MIDI export.
- Only sampler-based instruments can be played. GarageBand's synthesiser
  patches (Alchemy and others) and Drummer tracks are not available.
- One tempo and one time signature per song.
- `gb generate` needs access to Claude, and how good a song is varies from one
  run to the next. It writes notes, not audio, so it can only use the
  instruments you have.

## Development

```sh
git clone https://github.com/faarisaahmed/garageband-cli
cd garageband-cli
uv venv && uv pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ruff check .
```

The tests build their own tiny instruments and audio files, so they pass
without GarageBand. A few extra checks run against the real sound library when
it is present.

## License

[MIT](LICENSE). GarageBand, Logic and Apple Loops are trademarks of Apple Inc.
This project is not affiliated with or endorsed by Apple. Sounds from
GarageBand's library are covered by Apple's software licence, which allows
using them in your own music but not redistributing them on their own.
