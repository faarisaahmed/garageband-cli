"""Song generation: ask Claude to write or revise a ``.gbs`` song.

Two ways of reaching Claude are supported:

* ``api``    - the Anthropic SDK (``pip install "garageband-cli[ai]"``), using
               whatever credentials the SDK finds (``ANTHROPIC_API_KEY``, ...).
* ``claude`` - the Claude Code command-line tool, if it is installed. It uses
               the login it already has, so no API key is needed.

Whatever comes back is parsed and checked. If the song has mistakes, they are
sent back for correction, up to a set number of attempts.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .errors import GBError, SongError
from .parser import parse_song
from .song import Song

API_MODEL = "claude-opus-5-5"
MAX_OUTPUT_TOKENS = 64000
CLI_TIMEOUT = 900

Backend = Callable[[str, str], str]  # (system prompt, user message) -> reply text

SYSTEM_PROMPT = """\
You write music for garageband-cli, a tool that turns a plain-text song file \
(.gbs) into audio. The person asking will hear your song played back straight \
away, so what matters is that it sounds like finished, intentional music and \
that the file is valid.

Reply with the complete song file inside one ```gbs code block and nothing \
else. Do not explain the song before or after it.

What makes a song work here:

- Give it a shape. Use sections (== Intro ==, == Verse ==, and so on) that \
differ from each other: bring instruments in and out, change the drum pattern, \
vary the melody. Unless asked otherwise, aim for 24 to 48 bars.
- Write a real melody with rhythm and contour, not just chord tones in even \
notes. Leave rests. Use dynamics (!p, !mf, !f) so parts breathe.
- Keep the arrangement clear: usually drums, a bass line, a chordal part and \
one lead. Each part in its own register. Set volume and pan so the lead sits \
on top and nothing fights it.
- Only use instruments from the list in the request, spelled exactly as \
listed, or the built-in sounds (synth:NAME and drums). Pick instruments that \
suit the style.
- GarageBand's sampled bass instruments sound one octave below the written \
note, so add octave=1 to those tracks and write the line in octaves 1 and 2. \
Built-in synth:bass plays at written pitch.
- Every bar must add up to the time signature. Write bar lines (|) in melodic \
parts so the checker can catch slips, and count each bar before you move on. \
Drum step patterns are 16 steps to a 4/4 bar.
- Use the lanes feature (track/lane:) for drums and for two-handed parts. Use \
`let` patterns and repeats to keep the file readable.
- Do not use loop tracks.

The complete notation guide follows. Use only what it describes.

"""


@dataclass
class Generation:
    text: str
    song: Song
    attempts: int
    problems: list[str] = field(default_factory=list)  # left over after the last attempt


# ------------------------------------------------------------------- prompts


def notation_guide() -> str:
    """The notation guide, which ships inside the package."""
    here = Path(__file__).parent
    for path in (here / "notation.md", here.parent.parent / "docs" / "notation.md"):
        if path.is_file():
            return path.read_text(encoding="utf-8")
    raise GBError("the notation guide is missing from this installation")


def system_prompt() -> str:
    return SYSTEM_PROMPT + notation_guide()


def _instrument_lines() -> str:
    from .audio import library
    from .audio.synth import VOICES

    lines = []
    kits = []
    for inst in library.list_instruments():
        if "Drum Kit Designer " in inst.category:  # single-drum building blocks
            continue
        if inst.is_drum_kit:
            kits.append(f'- kit="{inst.name}"')
        else:
            lines.append(f'- instrument="{inst.name}"  ({inst.category})')
    out = ["GarageBand instruments installed on this machine:"]
    out += lines or ["- (none installed: use only the built-in sounds)"]
    if kits:
        out += ["", "Sampled drum kits:"] + kits
    out += ["", "Built-in sounds (always available):",
            "- " + "  ".join(f"instrument=synth:{v}" for v in VOICES),
            "- drums  (the built-in drum kit)"]
    return "\n".join(out)


def _example() -> str:
    path = Path(__file__).parent / "templates" / "basic.gbs"
    text = path.read_text(encoding="utf-8").replace("{{title}}", "Example")
    return text


def build_request(prompt: str, existing: str | None = None) -> str:
    """The first message: what to write (or change) and what is available."""
    parts = [_instrument_lines(), ""]
    if existing is None:
        parts += ["Here is a short valid song, to show the format (not the style to copy):",
                  "```gbs", _example().strip(), "```", "",
                  f"Write a song for this request: {prompt}"]
    else:
        parts += ["Here is the current song:", "```gbs", existing.strip(), "```", "",
                  f"Change it as follows, keeping everything else as it is: {prompt}",
                  "Reply with the complete revised song file."]
    return "\n".join(parts)


def build_fix_request(request: str, text: str, problems: list[str]) -> str:
    """A follow-up message asking for corrections to a song that failed checks."""
    listed = "\n".join(f"- {p}" for p in problems)
    return (f"{request}\n\nYou wrote this song for that request:\n```gbs\n{text.strip()}\n```\n\n"
            f"It has these problems:\n{listed}\n\n"
            "Reply with the complete corrected song file. Keep the music the same apart "
            "from what is needed to fix the problems.")


def extract_song(reply: str) -> str:
    """Pull the song file out of a reply."""
    blocks = re.findall(r"```[A-Za-z]*[ \t]*\n(.*?)```", reply, flags=re.DOTALL)
    if blocks:
        return max(blocks, key=len).strip() + "\n"
    return reply.strip() + "\n"


# ------------------------------------------------------------------ checking


def check_song(text: str, fallback: bool = False) -> tuple[Song | None, list[str]]:
    """Parse a generated song and list everything wrong with it."""
    from .audio import library
    from .audio.synth import VOICES

    try:
        song = parse_song(text)
    except SongError as exc:
        where = f"line {exc.line}: " if exc.line else ""
        source = f" (the line is: {exc.source.strip()})" if exc.source else ""
        hint = f" Hint: {exc.hint}" if exc.hint else ""
        return None, [f"{where}{exc.message}{source}{hint}"]

    problems = [f"line {w.line}: {w.message}" if w.line else w.message for w in song.warnings]
    for track in song.tracks:
        name = track.instrument
        if track.kind == "loop":
            problems.append(f"track '{track.name}' is a loop track; loops are not allowed here")
        elif name == "drums":
            continue
        elif name.lower().startswith("synth:"):
            if name.split(":", 1)[1].lower() not in VOICES:
                problems.append(f"track '{track.name}': there is no built-in voice '{name}'")
        elif not fallback:
            try:
                library.find_instrument(name)
            except GBError as exc:
                problems.append(f"track '{track.name}': {exc.message}. Use an instrument "
                                "from the list, spelled exactly.")
    return song, problems


# ------------------------------------------------------------------ backends


def _api_backend(model: str | None) -> Backend:
    try:
        import anthropic
    except ImportError:
        raise GBError("the Anthropic SDK is not installed",
                      hint='install it with: pip install "garageband-cli[ai]"') from None
    client = anthropic.Anthropic()

    def call(system: str, user: str) -> str:
        try:
            # If the model declines a request, the API retries it on a fallback model.
            with client.beta.messages.stream(
                model=model or API_MODEL,
                max_tokens=MAX_OUTPUT_TOKENS,
                thinking={"type": "adaptive"},
                output_config={"effort": "high"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
            ) as stream:
                message = stream.get_final_message()
        except anthropic.AuthenticationError:
            raise GBError("the Anthropic API rejected your credentials",
                          hint="check ANTHROPIC_API_KEY, or use --backend claude") from None
        except anthropic.NotFoundError:
            raise GBError(f"the model '{model or API_MODEL}' was not found") from None
        except anthropic.RateLimitError:
            raise GBError("the Anthropic API rate limit was reached; try again shortly") from None
        except anthropic.APIStatusError as exc:
            raise GBError(f"the Anthropic API returned an error ({exc.status_code}): "
                          f"{exc.message}") from None
        except anthropic.APIConnectionError:
            raise GBError("couldn't reach the Anthropic API; check your connection") from None
        except anthropic.AnthropicError as exc:
            raise GBError(f"couldn't call the Anthropic API: {exc}",
                          hint="set ANTHROPIC_API_KEY, or use --backend claude") from None
        if message.stop_reason == "refusal":
            raise GBError("the model declined this request; try wording it differently")
        if message.stop_reason == "max_tokens":
            raise GBError("the song was too long to finish; ask for something shorter")
        return "".join(block.text for block in message.content if block.type == "text")

    return call


def _claude_backend(model: str | None) -> Backend:
    exe = shutil.which("claude")
    if not exe:
        raise GBError("the 'claude' command was not found",
                      hint='install Claude Code, or use the API: pip install '
                      '"garageband-cli[ai]" and set ANTHROPIC_API_KEY')

    def call(system: str, user: str) -> str:
        cmd = [exe, "-p", "--system-prompt", system, "--tools", "",
               "--no-session-persistence", "--output-format", "text"]
        if model:
            cmd += ["--model", model]
        try:
            result = subprocess.run(cmd, input=user, capture_output=True, text=True,
                                    timeout=CLI_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise GBError("the 'claude' command took too long and was stopped") from None
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip().splitlines()
            raise GBError("the 'claude' command failed" + (f": {detail[-1]}" if detail else ""))
        return result.stdout

    return call


def _has_api_credentials() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return (Path.home() / ".config" / "anthropic").is_dir()


def pick_backend(name: str = "auto", model: str | None = None) -> tuple[str, Backend]:
    """Choose how to reach Claude. Returns (backend name, callable)."""
    if name == "api":
        return "api", _api_backend(model)
    if name == "claude":
        return "claude", _claude_backend(model)
    try:
        import anthropic  # noqa: F401
        have_sdk = True
    except ImportError:
        have_sdk = False
    if have_sdk and _has_api_credentials():
        return "api", _api_backend(model)
    if shutil.which("claude"):
        return "claude", _claude_backend(model)
    raise GBError(
        "no way to reach Claude was found",
        hint='either install Claude Code (the "claude" command), or run: pip install '
        '"garageband-cli[ai]" and set ANTHROPIC_API_KEY',
    )


# ---------------------------------------------------------------- generation


def generate(
    prompt: str,
    backend: Backend,
    *,
    existing: str | None = None,
    attempts: int = 3,
    fallback: bool = False,
    on_attempt: Callable[[int, list[str]], None] | None = None,
) -> Generation:
    """Write a new song for ``prompt``, or revise ``existing`` according to it.

    Each reply is checked; problems are sent back for correction until the
    song is clean or ``attempts`` runs out. The best song seen is returned.
    ``on_attempt(number, problems_from_previous_attempt)`` reports progress.
    """
    system = system_prompt()
    request = build_request(prompt, existing)
    message = request
    best: Generation | None = None
    problems: list[str] = []
    for attempt in range(1, max(1, attempts) + 1):
        if on_attempt:
            on_attempt(attempt, problems)
        text = extract_song(backend(system, message))
        song, problems = check_song(text, fallback)
        if song is not None:
            candidate = Generation(text, song, attempt, problems)
            if best is None or len(problems) <= len(best.problems):
                best = candidate
            if not problems:
                return candidate
        message = build_fix_request(request, text, problems)
    if best is None:
        raise GBError(f"couldn't get a valid song after {attempts} attempt(s)",
                      hint="the last problem was: " + (problems[0] if problems else "unknown"))
    return best
