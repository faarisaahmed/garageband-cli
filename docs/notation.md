# The `.gbs` song format

A song is a plain text file. It has three kinds of lines:

```
tempo: 96                                  # settings
@piano instrument="Classical Grand"        # tracks
piano: C4 E4 G4 C5                         # music
```

Run `gb check song.gbs` at any time to validate a file and see a summary.

- [Settings](#settings)
- [Tracks](#tracks)
- [Notes and rests](#notes-and-rests)
- [Durations](#durations)
- [Chords](#chords)
- [Dynamics](#dynamics)
- [Bar lines](#bar-lines)
- [Repeats and patterns](#repeats-and-patterns)
- [Drums](#drums)
- [Loops](#loops)
- [Lanes: playing several parts at once](#lanes-playing-several-parts-at-once)
- [Sections](#sections)
- [Comments](#comments)

## Settings

Settings go at the top. All are optional.

| Setting  | Example            | Default        | Meaning                                              |
| -------- | ------------------ | -------------- | ---------------------------------------------------- |
| `title`  | `title: Night Bus` | the file name  | Song title                                           |
| `artist` | `artist: Sam`      | none           | Shown by `gb check`                                  |
| `tempo`  | `tempo: 96`        | `120`          | Beats per minute (20 to 400)                         |
| `time`   | `time: 6/8`        | `4/4`          | Time signature. Set it before any music.             |
| `key`    | `key: F# minor`    | none           | Written into MIDI exports; it does not change notes  |
| `swing`  | `swing: 60%`       | `50%`          | Delays off-beat eighths. 50% is straight, 67% a shuffle |
| `reverb` | `reverb: 0.2`      | `0.12`         | Room reverb amount for the whole song (0 to 1)       |

## Tracks

A track line starts with `@`, then the track's name, then options.

```
@piano  instrument="Classical Grand"  volume=0.9  pan=-0.2
@lead   instrument=synth:saw
@drums  drums
@beat   loop="Sly Dog Lead Guitar 01"
```

Every track needs one sound source:

| Source                  | What it is                                                              |
| ----------------------- | ----------------------------------------------------------------------- |
| `instrument="Name"`     | A GarageBand sampler instrument. List them with `gb instruments`.       |
| `instrument=synth:NAME` | A built-in synth voice: `sine triangle square saw lead pad pluck bass epiano organ bell strings` |
| `drums`                 | The built-in drum kit                                                   |
| `kit="Name"`            | A GarageBand drum kit, such as `kit="SoCal Kit"`                        |
| `loop="Name"`           | An Apple Loop (find them with `gb loops`) or a path to any audio file   |

Instrument names are not case-sensitive, and a unique part of the name is
enough: `instrument=erhu` finds "Erhu". If you leave the source out, the track
uses `synth:epiano`.

Other options:

| Option         | Example             | Meaning                                                    |
| -------------- | ------------------- | ---------------------------------------------------------- |
| `volume`       | `volume=0.8`        | 0 to 2. Default 1                                          |
| `pan`          | `pan=-0.3`          | -1 (left) to 1 (right). Default 0                          |
| `octave`       | `octave=-1`         | Shift the whole track by octaves                           |
| `transpose`    | `transpose=2`       | Shift the whole track by semitones                         |
| `articulation` | `articulation=stac` | Prefer a playing style. See `gb instruments --info NAME`   |
| `attack`       | `attack=0.05`       | Fade-in time of each note, in seconds                      |
| `release`      | `release=0.6`       | Fade-out time after each note ends, in seconds             |
| `reverb`       | `reverb=0.3`        | Reverb amount for this track, overriding the song setting  |
| `steps`        | `steps=8`           | Steps per whole note in drum step patterns. Default 16     |
| `program`      | `program=73`        | General MIDI program (0 to 127) to use in MIDI exports     |
| `mute`         | `mute`              | Leave the track out                                        |

GarageBand's bass instruments sound an octave below the written note, as real
bass parts do. Add `octave=1` if you want `E1` to sound as a true low E.

## Notes and rests

Music lines start with a track name and a colon. Notes are a letter, an
optional `#` or `b`, and an octave. Middle C is `C4`.

```
piano: C4 D4 E4 F#4 Bb3 r C5
```

`r` is a rest. Several lines for the same track play one after another, and a
line that starts with `|` continues the line above it:

```
piano: C4 D4 E4 F4
     | G4 A4 B4 C5
```

## Durations

Add a duration after a colon. It stays in force until you change it, so you
only write it when it changes. The starting duration is a quarter note.

```
piano: C4:e D4 E4 F4 G4:h      # four eighths, then a half note
```

| Code      | Length                          |
| --------- | ------------------------------- |
| `w`       | whole note (4 beats)            |
| `h`       | half note (2 beats)             |
| `q`       | quarter note (1 beat)           |
| `e`       | eighth note                     |
| `s`       | sixteenth note                  |
| `t`       | thirty-second note              |
| `q.`      | dotted (1.5 times as long)      |
| `e3`      | triplet (three in the time of two) |
| `3q`      | three quarter notes long        |
| `h+e`     | tied: a half plus an eighth     |
| `1.5`     | a number of beats               |
| `2m`      | a number of whole bars          |

## Chords

Square brackets play notes together. Angle brackets take a chord symbol.

```
piano: [C4 E4 G4]:h  <Am7>:h  <F/C>:w  <G7@4>:w
```

Chord symbols are voiced from octave 3 upward; `@4` moves a chord to another
octave, and a slash adds a bass note underneath. Supported qualities: major,
`m`, `5`, `dim`, `aug`, `sus2`, `sus4`, `6`, `m6`, `7`, `maj7`, `m7`, `mMaj7`,
`dim7`, `m7b5`, `7sus4`, `add9`, `madd9`, `9`, `maj9`, `m9`, `11`, `m11`, `13`.

## Dynamics

`!` sets how hard the following notes are played, until the next marking.

```
piano: !p C4 D4 !f E4 F4 !100 G4
```

From soft to loud: `!ppp !pp !p !mp !mf !f !ff !fff`. A number from 1 to 127
sets the MIDI velocity directly. The default is `!mf`.

## Bar lines

`|` is optional. When you use it, `gb` checks that the bar before it is the
right length and warns you if it is not, which catches most typing mistakes.

```
piano: C4:q D4 E4 | F4:w |
```

```
warning: song.gbs:4: bar 1 of 'piano' is 3 beats long, expected 4
```

## Repeats and patterns

Repeat one item with `*N`, or a group with `( ... )*N`:

```
bass: C2:e*8  ( F2:q G2 )*2
```

Name a pattern with `let` and use it with `$`. A long pattern can continue on
lines that start with `|`:

```
let riff = C4:e E4 G4 E4
let tune = C4:q D4 E4 F4
         | G4:h E4:h
lead: $riff*4  D4:w | $tune
```

## Drums

On a drum track, write drum names instead of notes. Use brackets to hit
several at once.

```
@drums drums
drums: kick:q hat [snare hat] hat
```

| Drum     | Short names   | Drum      | Short names |
| -------- | ------------- | --------- | ----------- |
| `kick`   | `k` `bd`      | `tom1`    | `t1`        |
| `snare`  | `s` `sd`      | `tom2`    | `t2`        |
| `rim`    | `rs`          | `tom3`    | `t3`        |
| `clap`   | `c` `cp`      | `crash`   | `cr`        |
| `hat`    | `h` `hh`      | `ride`    | `rd`        |
| `ohat`   | `o` `oh`      | `cowbell` | `cow`       |
| `tamb`   |               | `shaker`  | `sh`        |

**Step patterns** are usually easier. Give each drum its own lane and draw the
rhythm, sixteen steps to the bar:

```
drums/kick:  x---x---x---x---
drums/snare: ----x-------x---
drums/hat:   x-x-x-x-X-x-x-xo
```

`x` is a hit, `X` an accented hit, `o` a quiet ghost note, and `-` or `.` a
rest. Spaces are ignored, so you can group steps however you like.

With `kit="SoCal Kit"` the same names play a sampled GarageBand kit. If the kit
has no sample for a drum, the built-in sound is used for that drum.

## Loops

A loop track plays an Apple Loop, stretched to the song's tempo.

```
@beat loop="Sly Dog Lead Guitar 01"
beat: loop:8m  r:4m  loop:4m       # 8 bars of loop, 4 bars of rest, 4 more bars
```

With no music line at all, the loop plays for the whole song. Keeping a loop's
pitch while changing its tempo needs `ffmpeg`; without it the loop is
resampled, which shifts its pitch. Loops are not included in MIDI exports.

## Lanes: playing several parts at once

A track's lines normally play one after another. To play parts at the same
time on one track, give each a lane name after a slash. Each lane keeps its own
place in the song.

```
piano/left:  C2:w        | F2:w
piano/right: E4:q G4 C5 G4 | F4 A4 C5 A4
```

Lane names are up to you, except on drum tracks, where a lane named after a
drum (`drums/kick`) is what makes step patterns work.

## Sections

A line starting with `==` begins a section. Every track and lane lines up at
the next bar line, so parts of different lengths cannot drift apart.

```
== Verse ==
piano: <C>:w <F>:w
bass:  C2:w               # one bar short; the chorus still starts together

== Chorus ==
piano: <G>:w <C>:w
```

Section names are written into MIDI exports as markers.

## Comments

`#` or `//` starts a comment, at the start of a line or after a space. A `#`
inside a note name such as `F#4` is not a comment.
