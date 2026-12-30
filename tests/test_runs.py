import re
from pathlib import Path
from random import Random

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
        f'memory = "1g"\njobs = 3\n[images]\nrunner = "b"\nimg = "{ref}"\n'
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


def qemu(short: str, code: int = 0) -> None:
    # runs the command
    Path("fake").write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> args\nfor last; do :; done\n'
        'PATH="$PWD:$PATH" exec bash -c "$last"\n'
    )
    exe = Path("qemu-riscv64")
    exe.write_text(
        f"#!/bin/sh\ncase $2 in\n*/short) echo '{short}' >&2; exit 2 ;;\n"
        f"*/random) echo odd; exit {code} ;;\nesac\n"
    )
    exe.chmod(0o755)


def log() -> list[str]:
    return [
        n for n in Path("runs/run-zlib-api-driver.log").read_text().split("\n") if n
    ]


def test_samples(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    qemu("driver: input shorter than header")
    assert cli.main(["run", "zlib/api-driver", "--samples"]) == 0
    out = capsys.readouterr().out
    assert out == "run zlib/api-driver: pass, empty 0, text 0, random 0, short 2\n"
    zero = b"\0\0\0\0\0\0"
    assert {p.name: p.read_bytes() for p in Path("runs/samples").iterdir()} == {
        "empty": zero,
        "text": zero + b"hello hello hello",
        "random": zero + Random(0).randbytes(4000),
        "short": b"\0\0\0",
    }
    calls = Path("args").read_text().splitlines()
    mount = f"--mount type=bind,src={tmp_path}/runs/samples,dst=/samples,readonly"
    prog = "projects/zlib/bin/api-driver/api-driver.plain"
    for call, name in zip(calls, ("empty", "text", "random", "short"), strict=True):
        for arg in ("--network none", mount, "b bash -c ulimit -s unlimited;"):
            assert f" {arg} " in call
        assert f"; qemu-riscv64 {prog} /samples/{name} 2>&1;" in call
    lines = [
        "empty: exit 0, wanted 0",
        "text: exit 0, wanted 0",
        "odd",
        "random: exit 0, wanted 0",
        "driver: input shorter than header",
        "short: exit 2, wanted 2 input shorter than header",
    ]
    assert log() == lines
    # both kept
    runs.samples("zlib/api-driver")
    assert log() == lines * 2


@pytest.mark.parametrize(
    ("short", "code", "lines"),
    [
        ("input shorter than header", 3, ["odd", "random: exit 3, wanted 0"]),
        (
            "no such file",
            0,
            ["no such file", "short: exit 2, wanted 2 input shorter than header"],
        ),
        (
            "no such file",
            3,
            [
                "odd",
                "random: exit 3, wanted 0",
                "no such file",
                "short: exit 2, wanted 2 input shorter than header",
            ],
        ),
    ],
)
def test_samples_fail(
    short: str, code: int, lines: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    qemu(short, code)
    assert cli.main(["run", "zlib/api-driver", "--samples"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert [n for n in out if n] == [*lines, "run zlib/api-driver: fail"]
    # all four
    assert [n for n in log() if ": exit " in n] == [
        "empty: exit 0, wanted 0",
        "text: exit 0, wanted 0",
        f"random: exit {code}, wanted 0",
        "short: exit 2, wanted 2 input shorter than header",
    ]


def test_samples_docker(capsys: pytest.CaptureFixture[str]) -> None:
    docker("no daemon\n", 125)
    assert cli.main(["run", "zlib/api-driver", "--samples"]) == 1
    lines = ["no daemon", f"{runs.docker}: exit 125"]
    out = capsys.readouterr().out.splitlines()
    assert out == [*lines, "run zlib/api-driver: fail"]
    assert log() == lines


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["zlib/api-driver"], "required: --samples"),
        (["zlib/other", "--samples"], "invalid choice: 'zlib/other'"),
    ],
)
def test_samples_args(
    args: list[str], why: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        cli.main(["run", *args])
    assert why in capsys.readouterr().err
