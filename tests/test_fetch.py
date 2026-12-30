import json
import runpy
import shutil
import sys
from pathlib import Path

import pytest

from linker import cli, runs

wanted = {".gitignore", "dune-project", "lib/dune", "lib/keep/a.v", "lib/drop/b/dune"}
unwanted = {"lib/drop/a.v", "lib/drop/b/a.v", "other/a.v"}
patterns = ["/*", "!/*/", "/lib/", "!/lib/*/", "/lib/keep/", "/lib/**/dune"]


def git(*args: str) -> str:
    return runs.run("git", "-C", "up", *args).strip()


def commit() -> str:
    git("add", ".")
    git("commit", "-q", "-m", "a")
    return git("rev-parse", "HEAD")


def pin(commit: str) -> None:
    url = Path("up").absolute().as_uri()
    Path("deps.toml").write_text(
        f'[proofs]\nurl = "{url}"\ncommit = "{commit}"\n'
        f"patterns = {json.dumps(patterns)}\n"
    )


@pytest.fixture(autouse=True)
def up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for f in wanted | unwanted:
        (tmp_path / "up" / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "up" / f).write_text(f"# {f}\n")
    git("init", "-q")
    git("config", "user.name", "test")
    git("config", "user.email", "test@example.com")
    git("config", "uploadpack.allowFilter", "true")
    git("config", "uploadpack.allowAnySHA1InWant", "true")
    pin(commit())


def files() -> set[str]:
    paths = (p.relative_to("vendor") for p in Path("vendor").rglob("*") if p.is_file())
    return {str(p) for p in paths if p.parts[0] != ".git"}


def test_fetch() -> None:
    assert runs.fetch() == {"files": len(wanted)}
    assert files() == wanted
    assert runs.fetch() == {"files": len(wanted)}


def test_repin() -> None:
    runs.fetch()
    Path("up/lib/keep/a.v").write_text("new\n")
    pin(commit())
    with pytest.raises(runs.Fail, match="vendor: at "):
        runs.verify()
    runs.fetch()
    assert Path("vendor/lib/keep/a.v").read_text() == "new\n"


def test_patterns() -> None:
    runs.fetch()
    runs.git("sparse-checkout", "set", "--no-cone", "/*", "!/*/")
    with pytest.raises(runs.Fail, match="vendor: other patterns"):
        runs.verify()
    runs.git("sparse-checkout", "disable")
    with pytest.raises(runs.Fail, match="not sparse"):
        runs.verify()
    assert runs.fetch() == {"files": len(wanted)}
    assert files() == wanted
    deps = Path("deps.toml").read_text()
    Path("deps.toml").write_text(deps.replace('"/lib/keep/", ', ""))
    with pytest.raises(runs.Fail, match="vendor: other patterns"):
        runs.verify()


def test_offline() -> None:
    runs.fetch()
    shutil.rmtree("up")
    assert runs.verify() == {"files": len(wanted)}
    Path("vendor/lib/keep/a.v").write_text("new\n")
    with pytest.raises(runs.Fail, match=r"M lib/keep/a\.v"):
        runs.verify()


def test_no_git() -> None:
    # outer repository
    runs.run("git", "init", "-q")
    Path("vendor").mkdir()
    with pytest.raises(runs.Fail, match="git: exit 128"):
        runs.verify()


def test_main(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["fetch", "--verify"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[-2:] == ["git: exit 128", "fetch: fail"]
    assert cli.main(["fetch"]) == 0
    assert capsys.readouterr().out == f"fetch: pass, files {len(wanted)}\n"


def test_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["linker", "fetch"])
    with pytest.raises(SystemExit) as e:
        runpy.run_module("linker", run_name="__main__")
    assert e.value.code == 0
    assert capsys.readouterr().out.startswith("fetch: pass")
