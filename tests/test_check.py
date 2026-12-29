import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

import check

root = Path(__file__).parent.parent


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
    assert check.main(["lint", "types"]) == 0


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
    (repo / path).write_text(text)
    assert check.main([gate]) == 1
    assert msg in capsys.readouterr().out


def test_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check, "tools", tmp_path)
    assert check.main(["lint"]) == 1
    assert f"ruff: not installed in {tmp_path}" in capsys.readouterr().out


def test_unknown() -> None:
    assert check.main(["nope"]) == 2


def test_pins() -> None:
    dev = tomllib.loads((root / "pyproject.toml").read_text())["dependency-groups"]
    lock = (root / "requirements-dev.txt").read_text().splitlines()
    for d in dev["dev"]:
        name, ver = d.split("==")
        assert f"{name.split('[')[0]}=={ver} \\" in lock
