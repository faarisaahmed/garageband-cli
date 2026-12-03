import pytest

from garageband_cli import ai
from garageband_cli.cli import main
from garageband_cli.errors import GBError

GOOD = """title: Night Bus
tempo: 90
@keys instrument=synth:epiano
@drums drums
keys: <Am7>:w | <F>:w |
drums/kick: (x---x---x---x---)*2
"""
SHORT_BAR = GOOD.replace("<Am7>:w |", "<Am7>:h. |")
BROKEN = GOOD.replace("<Am7>:w", "Am7:w")


class FakeBackend:
    """Returns canned replies and records what it was asked."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, system, user):
        self.calls.append((system, user))
        return self.replies.pop(0)


def fenced(text):
    return f"Here you go!\n\n```gbs\n{text}```\n\nEnjoy."


def test_extract_song():
    assert ai.extract_song(fenced(GOOD)) == GOOD
    assert ai.extract_song(GOOD) == GOOD
    assert ai.extract_song("```\nshort\n```\n```gbs\n" + GOOD + "```") == GOOD


def test_system_prompt_contains_the_guide():
    prompt = ai.system_prompt()
    assert "Step patterns" in prompt and "```gbs" in prompt


def test_request_lists_instruments(test_library):
    request = ai.build_request("a waltz")
    assert 'instrument="Test Tone"' in request and "synth:pad" in request
    assert request.rstrip().endswith("a waltz")
    edit = ai.build_request("faster", existing=GOOD)
    assert "Night Bus" in edit and "faster" in edit and "current song" in edit


def test_check_song_reports_each_kind_of_problem(test_library):
    assert ai.check_song(GOOD) == (ai.check_song(GOOD)[0], [])
    song, problems = ai.check_song(BROKEN)
    assert song is None and "not a note" in problems[0] and "line 5" in problems[0]
    assert "<Am7>" in problems[0]
    _, problems = ai.check_song(SHORT_BAR)
    assert len(problems) == 1 and "3 beats long" in problems[0]
    _, problems = ai.check_song(GOOD.replace("synth:epiano", '"Grand Kazoo"'))
    assert "Grand Kazoo" in problems[0]
    _, problems = ai.check_song(GOOD.replace("synth:epiano", '"Grand Kazoo"'), fallback=True)
    assert problems == []
    _, problems = ai.check_song(GOOD.replace("synth:epiano", "synth:kazoo"))
    assert "no built-in voice" in problems[0]
    _, problems = ai.check_song(GOOD.replace("@drums drums", '@drums loop="x"')
                                .replace("drums/kick: (x---x---x---x---)*2", ""))
    assert "loop" in problems[0]
    assert ai.check_song(GOOD.replace("synth:epiano", '"Test Tone"'))[1] == []


def test_generate_first_try():
    backend = FakeBackend(fenced(GOOD))
    result = ai.generate("something calm", backend)
    assert (result.attempts, result.problems, result.song.title) == (1, [], "Night Bus")
    assert result.text == GOOD
    assert "something calm" in backend.calls[0][1]


def test_generate_sends_problems_back_for_fixing():
    backend = FakeBackend(fenced(BROKEN), fenced(SHORT_BAR), fenced(GOOD))
    seen = []
    result = ai.generate("x", backend, on_attempt=lambda n, p: seen.append((n, len(p))))
    assert result.attempts == 3 and result.problems == []
    assert seen == [(1, 0), (2, 1), (3, 1)]
    second = backend.calls[1][1]
    assert "not a note" in second and "Am7:w" in second
    assert "3 beats long" in backend.calls[2][1]


def test_generate_returns_best_effort_when_attempts_run_out():
    backend = FakeBackend(fenced(SHORT_BAR), fenced(BROKEN))
    result = ai.generate("x", backend, attempts=2)
    assert result.attempts == 1 and len(result.problems) == 1


def test_generate_fails_when_nothing_parses():
    with pytest.raises(GBError, match="couldn't get a valid song"):
        ai.generate("x", FakeBackend(fenced(BROKEN), fenced(BROKEN)), attempts=2)


def test_pick_backend_reports_when_nothing_is_available(monkeypatch):
    monkeypatch.setattr(ai.shutil, "which", lambda name: None)
    monkeypatch.setattr(ai, "_has_api_credentials", lambda: False)
    with pytest.raises(GBError, match="no way to reach Claude"):
        ai.pick_backend("auto")
    with pytest.raises(GBError, match="'claude' command was not found"):
        ai.pick_backend("claude")


def test_claude_backend_runs_the_command(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"], seen["input"] = cmd, kwargs["input"]

        class Result:
            returncode, stdout, stderr = 0, "reply", ""

        return Result()

    monkeypatch.setattr(ai.shutil, "which", lambda name: "/bin/claude")
    monkeypatch.setattr(ai.subprocess, "run", fake_run)
    name, backend = ai.pick_backend("claude", model="some-model")
    assert name == "claude" and backend("SYS", "USER") == "reply"
    cmd = seen["cmd"]
    assert cmd[:2] == ["/bin/claude", "-p"] and seen["input"] == "USER"
    assert cmd[cmd.index("--system-prompt") + 1] == "SYS"
    assert cmd[cmd.index("--tools") + 1] == "" and cmd[cmd.index("--model") + 1] == "some-model"


# ------------------------------------------------------------------------ CLI


@pytest.fixture
def fake_claude(monkeypatch):
    backend = FakeBackend()
    monkeypatch.setattr(ai, "pick_backend", lambda name="auto", model=None: ("claude", backend))
    return backend


def test_cli_generate_writes_a_file_named_after_the_title(tmp_path, monkeypatch, capsys,
                                                          fake_claude):
    monkeypatch.chdir(tmp_path)
    fake_claude.replies += [fenced(GOOD), fenced(GOOD)]
    assert main(["generate", "a", "calm", "tune"]) == 0
    assert (tmp_path / "night-bus.gbs").read_text() == GOOD
    assert "a calm tune" in fake_claude.calls[0][1]
    err = capsys.readouterr().err
    assert "Night Bus" in err and "gb play night-bus.gbs" in err
    assert main(["generate", "again"]) == 0  # never overwrites
    assert (tmp_path / "night-bus-2.gbs").exists()


def test_cli_generate_edit_keeps_a_backup(tmp_path, capsys, fake_claude):
    path = tmp_path / "song.gbs"
    path.write_text(GOOD)
    revised = GOOD.replace("tempo: 90", "tempo: 120")
    fake_claude.replies.append(fenced(revised))
    assert main(["generate", "--edit", str(path), "make it faster"]) == 0
    assert path.read_text() == revised
    assert (tmp_path / "song.gbs.bak").read_text() == GOOD
    assert "tempo: 90" in fake_claude.calls[0][1] and "make it faster" in fake_claude.calls[0][1]


def test_cli_generate_output_and_overwrite(tmp_path, capsys, fake_claude):
    fake_claude.replies += [fenced(GOOD), fenced(GOOD)]
    target = tmp_path / "mine"
    assert main(["generate", "x", "-o", str(target)]) == 0
    assert (tmp_path / "mine.gbs").exists()
    assert main(["generate", "x", "-o", str(target)]) == 1
    assert "already exists" in capsys.readouterr().err


def test_cli_generate_reports_leftover_problems(tmp_path, capsys, fake_claude):
    fake_claude.replies.append(fenced(SHORT_BAR))
    assert main(["generate", "x", "-o", str(tmp_path / "a.gbs"), "--attempts", "1"]) == 0
    assert "3 beats long" in capsys.readouterr().err


def test_cli_guide(capsys):
    assert main(["guide"]) == 0
    assert "Step patterns" in capsys.readouterr().out
