import re
from pathlib import Path

import pytest

from linker import cli, runs

ref = f"host/a@sha256:{'a' * 64}"
events = "low 0\nhigh 0\nmax 9\noom 0\noom_kill 0\noom_group_kill 0"


def docker(out: str, code: int = 0) -> None:
    Path("out").write_text(out)
    exe = Path("fake")
    exe.write_text(f'#!/bin/sh\necho "$*" > args\ncat out\nexit {code}\n')
    exe.chmod(0o755)


@pytest.fixture(autouse=True)
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runs, "docker", str(tmp_path / "fake"))
    docker(f"built\n{events}\n4096\n")
    Path("vendor/_build").mkdir(parents=True)
    Path("deps.toml").write_text(
        f'memory = "1g"\njobs = 3\n[images]\nother = "b"\nimg = "{ref}"\n'
        '[statements.a]\nimage = "img"\ndir = "x/y"\n'
        'files = ["A.v", "B.v", "C.v", "D.v"]\n'
    )


def test_args() -> None:
    runs.rocq("a")
    args = Path("args").read_text()
    for arg in (
        "--network none",
        "--memory 1g --memory-swap 1g --cpus 3",
        f"{ref} bash -c ulimit -s unlimited; DUNE_CACHE=disabled dune build",
        "--root /work -j 3 x/y/A.vo x/y/B.vo x/y/C.vo x/y/D.vo 2>&1; s=$?;",
    ):
        assert f" {arg} " in args
    last = "cat /sys/fs/cgroup/memory.events /sys/fs/cgroup/memory.peak; exit $s\n"
    assert args.endswith(f"; {last}")


def test_counts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ticks = iter([10.0, 72.4, 80.0, 81.0])
    monkeypatch.setattr(runs, "monotonic", lambda: next(ticks))
    assert runs.rocq("a", clean=True) == {"seconds": 62, "peak_bytes": 4096, "jobs": 3}
    Path("vendor/_build").mkdir()
    assert runs.rocq("a")["seconds"] == 1
    assert capsys.readouterr().out == "vendor/_build: empty\nvendor/_build: reused\n"
    # both kept
    assert Path("runs/rocq-a.log").read_text() == "".join(
        f"vendor/_build: {state}\nbuilt\n{events}\n4096\n"
        f"seconds {n}, peak_bytes 4096, jobs 3\n"
        for state, n in (("empty", 62), ("reused", 1))
    )


def test_fail(capsys: pytest.CaptureFixture[str]) -> None:
    lines = [f"line {i}" for i in range(100)]
    docker("\n".join([*lines, events, "4096", ""]), 1)
    assert cli.main(["rocq", "--statements", "a"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert "line 0" not in out
    end = ["line 99", *events.splitlines(), "4096"]
    assert out[-10:] == [*end, f"{runs.docker}: exit 1", "rocq a: fail"]
    assert (
        Path("runs/rocq-a.log")
        .read_text()
        .startswith("vendor/_build: reused\nline 0\n")
    )


def test_clean() -> None:
    runs.rocq("a")
    assert Path("vendor/_build").exists()
    for _ in range(2):
        runs.rocq("a", clean=True)
        assert not Path("vendor/_build").exists()


def test_main(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["rocq", "--statements", "a"]) == 0
    out = capsys.readouterr().out
    first, last = out.splitlines()
    assert first == "vendor/_build: reused"
    assert re.fullmatch(r"rocq a: pass, seconds \d+, peak_bytes 4096, jobs 3", last)
    assert Path("vendor/_build").exists()
    assert cli.main(["rocq", "--statements", "b"]) == 1
    assert capsys.readouterr().out == "deps.toml: no statements for b\nrocq b: fail\n"
