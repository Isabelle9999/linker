import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

import check

root = Path(__file__).parent.parent
ci = (root / ".github/workflows/ci.yml").read_text()


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    files = git("ls-files", "--cached", "--others", "--exclude-standard", cwd=root)
    for f in files.splitlines():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / f, tmp_path / f)
    monkeypatch.chdir(tmp_path)
    git("init", "-q", cwd=tmp_path)
    git("config", "user.name", "test", cwd=tmp_path)
    git("config", "user.email", "test@example.com", cwd=tmp_path)
    git("commit", "-q", "--allow-empty", "-m", "test: start", cwd=tmp_path)
    git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=tmp_path)
    return tmp_path


@pytest.mark.usefixtures("repo")
def test_clean() -> None:
    assert check.main(["lint", "types", "workflows", "policy"]) == 0


@pytest.mark.parametrize(
    ("gate", "path", "text", "msg"),
    [
        ("lint", "tests/a.py", "import os\n", "F401"),
        ("lint", "tests/a.py", "x=1\n", "would be reformatted"),
        ("types", "tests/a.py", 'x: int = ""\n', "reportAssignmentType"),
        (
            "tests",
            "tests/test_check.py",
            "def test_a():\n    assert False\n",
            "1 failed",
        ),
        (
            "tests",
            "tests/test_check.py",
            "def test_a():\n    pass\n",
            "Required test coverage of 90.0% not reached",
        ),
        (
            "audit",
            "requirements-dev.txt",
            "ruff==0.17.8\n",
            "requirement ruff==0.17.8 does not contain a hash",
        ),
        (
            "workflows",
            ".github/workflows/a.yml",
            "on: push\n",
            "a.yml::$: 'jobs' is a required property",
        ),
        (
            "workflows",
            ".github/dependabot.yml",
            "version: 2\n",
            "dependabot.yml::$: 'updates' is a required property",
        ),
        (
            "workflows",
            ".github/workflows/ci.yml",
            re.sub(r"checkout@\w+", "checkout@v7.0.1", ci),
            "error[unpinned-uses]",
        ),
        ("policy", "private/a.txt", "a\n", "private/a.txt:1: must not be committed"),
        ("policy", "private/é.txt", "a\n", "private/é.txt:1: must not be committed"),
        ("policy", "CLAUDE.md", "a\n", "CLAUDE.md:1: must not be committed"),
        ("policy", "a.txt", "a", "a.txt:1: no newline at the end"),
        ("policy", "a.txt", "a\nb \n", "a.txt:2: trailing whitespace"),
        ("policy", "a.txt", "a\n" + "TO" + "DO\n", "a.txt:2: unfinished marker"),
        ("policy", "a.txt", "FIX" + "ME\n", "a.txt:1: unfinished marker"),
        ("policy", "a.txt", "see M" + "1\n", "a.txt:1: planning identifier"),
        ("policy", "a.txt", "see D" + "17b\n", "a.txt:1: planning identifier"),
        ("policy", "a.txt", "\u25c6\n", "a.txt:1: planning identifier"),
        ("policy", "a.txt", "t" + "eh\n", "a.txt:1: t" + "eh ==> the"),
    ],
)
def test_break(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    gate: str,
    path: str,
    text: str,
    msg: str,
) -> None:
    (repo / path).parent.mkdir(exist_ok=True)
    (repo / path).write_text(text)
    git("add", "-f", path, cwd=repo)
    assert check.main([gate]) == 1
    assert msg in capsys.readouterr().out


@pytest.mark.parametrize(
    ("subject", "code"),
    [
        ("check: add a gate", 0),
        ("Add a gate", 1),
        ("Check: add a gate", 1),
        ("check:add a gate", 1),
    ],
)
def test_subject(
    repo: Path, capsys: pytest.CaptureFixture[str], subject: str, code: int
) -> None:
    git("commit", "-q", "--allow-empty", "-m", subject, cwd=repo)
    assert check.main(["policy"]) == code
    lines = capsys.readouterr().out.splitlines()
    assert (f"commit subject: {subject}" in lines) == bool(code)


@pytest.mark.usefixtures("repo")
def test_ids() -> None:
    Path("a.txt").write_text("-O2\nD17b/DP\nx10\nevidence/m1.json\n")
    assert check.main(["policy"]) == 0


def test_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check, "tools", tmp_path)
    assert check.main(["lint"]) == 1
    assert f"ruff: not installed in {tmp_path}" in capsys.readouterr().out


def test_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "ruff").write_text("#!/bin/sh\nkill -9 $$\n")
    (tmp_path / "ruff").chmod(0o755)
    monkeypatch.setattr(check, "tools", tmp_path)
    assert check.main(["lint"]) == 1
    assert "ruff: exit -9" in capsys.readouterr().out


def test_unknown() -> None:
    assert check.main(["nope"]) == 2


def test_matrix() -> None:
    m = re.search(r"gate: \[(.*)\]", ci)
    assert m
    assert m[1].split(", ") == list(check.gates)


def test_pins() -> None:
    dev = tomllib.loads((root / "pyproject.toml").read_text())["dependency-groups"]
    lock = (root / "requirements-dev.txt").read_text().splitlines()
    for d in dev["dev"]:
        name, ver = d.split("==")
        assert f"{name.split('[')[0]}=={ver} \\" in lock
