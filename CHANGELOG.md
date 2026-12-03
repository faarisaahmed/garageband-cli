# Changelog

## 0.2.0 - 2026-12-02

- `gb generate`: describe a song and Claude writes it, through the Anthropic
  API or the `claude` command. Replies are validated and mistakes are sent back
  for correction. `--edit` revises an existing song from a description.
- `gb watch`: replays a song each time the file is saved.
- `gb guide`: prints the song format guide.
- `let` patterns can continue on lines that start with `|`.

## 0.1.0 - 2026-12-02

First release.

- `.gbs` text song format: notes, chords, chord symbols, drum step patterns,
  repeats, reusable patterns, sections, parallel lanes, dynamics and swing.
- `gb render` and `gb play`: an audio engine that plays GarageBand's EXS
  sampler instruments and Apple Loops straight from the installed sound
  library, plus a built-in synth and drum kit that need no samples.
- `gb midi` and `gb open`: Standard MIDI File export and hand-off to GarageBand.
- `gb new`, `gb check`, `gb instruments`, `gb loops`, `gb doctor`.
