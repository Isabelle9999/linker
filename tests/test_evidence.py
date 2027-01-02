import hashlib
import json
import shutil
from pathlib import Path

import pytest

import check
from linker import cli, runs, samples

root = Path(__file__).parent.parent
files = ["deps.toml", "docker/Dockerfile", "linker/samples.py"]
record = Path("evidence/m0.json")
counts = {
    "fetch --verify": {"files": 7},
    "rocq zlib": {"seconds": 5, "peak_bytes": 4096, "jobs": 3},
    "run zlib/api-driver": {"empty": 0, "text": 0, "random": 0, "short": 2},
}


@pytest.fixture(autouse=True)
def calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[object]:
    monkeypatch.chdir(tmp_path)
    runs.run("git", "init", "-q")
    for f in files:
        Path(f).parent.mkdir(exist_ok=True)
        shutil.copy(root / f, f)
    seen: list[object] = []

    def verify() -> dict[str, int]:
        seen.append("verify")
        return counts["fetch --verify"]

    def rocq(lib: str, clean: bool = False) -> dict[str, int]:
        seen.append(("rocq", lib, clean))
        return counts["rocq zlib"]

    def samples(name: str) -> dict[str, int]:
        seen.append(("samples", name))
        return counts["run zlib/api-driver"]

    for stub in (verify, rocq, samples):
        monkeypatch.setattr(runs, stub.__name__, stub)
    return seen


def test_record(calls: list[object], capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["evidence", "m0"]) == 0
    assert capsys.readouterr().out == "evidence m0: pass, runs 3\n"
    assert calls == ["verify", ("rocq", "zlib", True), ("samples", "zlib/api-driver")]
    assert check.evidence() == ""
    text = record.read_text()
    assert text.endswith("}\n")
    assert json.loads(text) == {
        "milestone": "m0",
        "command": "python -m linker evidence m0",
        "inputs": {
            f: f"sha256:{hashlib.sha256((root / f).read_bytes()).hexdigest()}"
            for f in files
        },
        "result": "pass",
        "summary": counts,
    }


@pytest.mark.parametrize("old", [None, b"old\n"])
@pytest.mark.parametrize("edit", [None, *files])
def test_fail(
    old: bytes | None,
    edit: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if old:
        record.parent.mkdir()
        record.write_bytes(old)

    def samples(name: str) -> dict[str, int]:
        if not edit:
            raise runs.Fail("broken")
        with Path(edit).open("a") as f:
            f.write("# edited\n")
        return counts[f"run {name}"]

    monkeypatch.setattr(runs, "samples", samples)
    assert cli.main(["evidence", "m0"]) == 1
    why = f"{edit}: changed during the runs" if edit else "broken"
    assert capsys.readouterr().out == f"{why}\nevidence m0: fail\n"
    assert (record.read_bytes() if record.exists() else None) == old


@pytest.mark.parametrize("path", files)
def test_tamper(path: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["evidence", "m0"]) == 0
    assert check.main(["evidence"]) == 0
    with Path(path).open("a") as f:
        f.write("# edited\n")
    assert check.main(["evidence"]) == 1
    assert f"stale, {path} changed" in capsys.readouterr().out


def test_unknown(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["evidence", "other"])
    assert "invalid choice: 'other'" in capsys.readouterr().err


def test_committed() -> None:
    paths = list((root / "evidence").glob("*.json"))
    assert paths
    for path in paths:
        name = path.stem
        inputs, calls = runs.heavy[name]
        old = json.loads(path.read_text())
        assert old["command"] == f"python -m linker evidence {name}"
        assert list(old["inputs"]) == list(inputs)
        assert list(old["summary"]) == list(calls)


def test_results() -> None:
    summary = json.loads((root / record).read_text())["summary"]
    assert {k: list(v) for k, v in summary.items()} == {
        k: list(v) for k, v in counts.items()
    }
    assert all(summary["rocq zlib"].values())
    wanted = {k: code for k, (_, code, _) in samples.inputs.items()}
    assert summary["run zlib/api-driver"] == wanted
