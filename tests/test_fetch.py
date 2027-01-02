import hashlib
import json
import os
import re
import runpy
import shutil
import sys
import tomllib
from pathlib import Path

import pytest

from linker import cli, runs

root = Path(__file__).parent.parent
libs = ["a", "b"]
specs = {f"projects/{lib}/project.yaml" for lib in libs}
wanted = {".gitignore", "dune-project", "lib/dune", "lib/keep/a.v", "lib/drop/b/dune"}
wanted |= specs
patches = {
    f"projects/zlib/patches/{new}.patch": (
        f"--- a/a.c\n+++ b/a.c\n@@ -1 +1 @@\n-old\n+{new}\n"
    )
    for new in ("new", "other")
}
wanted |= patches.keys()
models = {
    path: f"library:\n  commit: {old}\nsemantics:\n  name: a\n  commit: {new}\n"
    for path, old, new in (
        ("release.yaml", "a1", "a2"),
        ("projects/zlib/api-driver/harness.yaml", "b1", "b2"),
    )
}
wanted |= models.keys()
unwanted = {"lib/drop/a.v", "lib/drop/b/a.v", "other/a.v"}
patterns = ["/*", "!/*/", "/lib/", "!/lib/*/", "/lib/keep/", "/lib/**/dune"]
patterns += ["/projects/"]
images = {n: f"host/{n}@sha256:{n[0] * 64}" for n in ("runner", "base")}
spec = """assets:
  bin:
    release: v1
    file: bin.zst
    bytes: 1
    sha256: aa
    recipe:
      release: v2
      file: recipe.zst
      bytes: 2
      sha256: bb
  src:
    release: v3
    file: src.zst
    bytes: 3
    sha256: cc
"""


def git(*args: str, at: str = "up") -> str:
    return runs.run("git", "-C", at, *args).strip()


def commit(at: str = "up") -> str:
    git("add", ".", at=at)
    git("commit", "-q", "-m", "a", at=at)
    return git("rev-parse", "HEAD", at=at)


def pin(commit: str) -> None:
    url = Path("up").absolute().as_uri()
    Path("deps.toml").write_text(
        'memory = "1g"\njobs = 3\nqemu = "10.0.1"\n'
        f'[proofs]\nurl = "{url}"\ncommit = "{commit}"\npydeps = "/deps"\n'
        f"patterns = {json.dumps(patterns)}\n[images]\n"
        + "".join(f'{n} = "{ref}"\n' for n, ref in images.items())
        + '[models]\nprograms = "a2"\nzlib-api-driver = "b2"\n'
        f'[zlib]\nurl = "{Path("lib").absolute().as_uri()}"\n'
        f'commit = "{git("rev-parse", "HEAD~1", at="lib")}"\n'
        f'tree = "{git("rev-parse", "HEAD^{tree}", at="lib")}"\n'
        'apply = "projects/zlib/patches/new.patch"\n[zlib.patches]\n'
        + "".join(
            f'"{f}" = "{hashlib.sha256(text.encode()).hexdigest()}"\n'
            for f, text in patches.items()
        )
        + "".join(
            f'[binaries.{lib}]\nrelease = "v1"\nfile = "bin.zst"\nsha256 = "aa"\n'
            for lib in libs
        )
    )


def docker(case: str = "") -> None:
    exe = Path("fake")
    exe.write_text(
        f"""#!/bin/sh
echo "$*" >> log
case "$*" in
{case}
*verify-sha*) echo "oft verify-sha: 4 binaries, 0 problem(s)" ;;
*qemu-riscv64*) echo "qemu-riscv64 version 10.0.1 (test)" ;;
esac
"""
    )
    exe.chmod(0o755)


def calls() -> list[str]:
    lines = Path("log").read_text().splitlines()
    return [c for c in lines if c.startswith("run ")]


@pytest.fixture(autouse=True)
def up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for f in wanted | unwanted:
        (tmp_path / "up" / f).parent.mkdir(parents=True, exist_ok=True)
        text = spec if f in specs else (patches | models).get(f, f"# {f}\n")
        (tmp_path / "up" / f).write_text(text)
    docker()
    monkeypatch.setattr(runs, "docker", str(tmp_path / "fake"))
    Path("docker").mkdir()
    Path("docker/Dockerfile").write_text("FROM scratch\n")
    Path("lib").mkdir()
    for at in ("lib", "up"):
        git("init", "-q", at=at)
        git("config", "user.name", "test", at=at)
        git("config", "user.email", "test@example.com", at=at)
        git("config", "uploadpack.allowFilter", "true", at=at)
        git("config", "uploadpack.allowAnySHA1InWant", "true", at=at)
    Path("lib/.gitignore").write_text("*.o\n")
    for text in ("old\n", "new\n"):
        Path("lib/a.c").write_text(text)
        commit("lib")
    pin(commit())


def files() -> set[str]:
    paths = (p.relative_to("vendor") for p in Path("vendor").rglob("*") if p.is_file())
    return {str(p) for p in paths if p.parts[0] not in (".git", "src")}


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


def test_stray(monkeypatch: pytest.MonkeyPatch) -> None:
    runs.fetch()
    # a user's own settings
    Path("ignore").write_text("*.v\n")
    ignore = Path("ignore").absolute()
    Path("config").write_text(
        f'[status]\nshowUntrackedFiles = no\n[core]\nexcludesFile = "{ignore}"\n'
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(Path("config").absolute()))
    Path("vendor/lib/keep/stray.v").write_text("a\n")
    with pytest.raises(runs.Fail, match=r"\?\? lib/keep/stray\.v\nvendor: changed$"):
        runs.verify()


def test_stray_src() -> None:
    runs.fetch()
    Path("vendor/src/dune").write_text("(rule)\n")
    with pytest.raises(runs.Fail, match=r"^\?\? src/dune\nvendor: changed$"):
        runs.verify()


@pytest.mark.parametrize("text", ["/src/\n", "/src/zlib/\n/src/dune\n"])
def test_ignores(text: str) -> None:
    runs.fetch()
    Path("vendor/.git/info/exclude").write_text(text)
    Path("vendor/src/dune").write_text("(rule)\n")
    with pytest.raises(runs.Fail, match=r"^vendor: other ignores$"):
        runs.verify()
    with pytest.raises(runs.Fail, match=r"^\?\? src/dune\nvendor: changed$"):
        runs.fetch()


@pytest.mark.parametrize("path", ["lib/keep", "lib/new"])
def test_hidden(path: str) -> None:
    runs.fetch()
    # build output
    for at in ("_build", path):
        Path("vendor", at).mkdir(exist_ok=True)
        assert runs.verify() == {"files": len(wanted)}
        Path("vendor", at, ".gitignore").write_text("*\n")
        Path("vendor", at, "dune").write_text("(rule)\n")
    for call in (runs.verify, runs.fetch):
        with pytest.raises(
            runs.Fail, match=rf"^{path}/\.gitignore\nvendor: other ignores$"
        ):
            call()


def test_no_git() -> None:
    # outer repository
    runs.run("git", "init", "-q")
    Path("vendor").mkdir()
    with pytest.raises(runs.Fail, match="not a git repository"):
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


def test_pull() -> None:
    docker('"--config "*) ls -A "$2" >> log ;;')
    runs.fetch()
    lines = [c.split() for c in Path("log").read_text().splitlines()[: len(images)]]
    assert [c[2:] for c in lines] == [["pull", ref] for ref in images.values()]
    assert all(c[0] == "--config" for c in lines)


def test_network() -> None:
    runs.fetch()
    ran = calls()
    online = [c for c in ran if "--network none" not in c]
    assert [c.split("PYTHONPATH=")[1] for c in online] == [
        f"/deps ./oft fetch {lib}" for lib in libs
    ]
    ca = f"src={runs.certs},dst={runs.certs},readonly -e SSL_CERT_FILE={runs.certs} "
    assert [c for c in ran if ca in c] == online
    Path("log").unlink()
    runs.verify()
    assert " pull " not in Path("log").read_text()
    assert calls() == [c for c in ran if c not in online]


def test_limits() -> None:
    runs.fetch()
    for c in calls():
        for arg in (
            "--rm --pull never",
            "--ulimit stack=-1:-1",
            f"-u {os.getuid()}:{os.getgid()} -e HOME=/tmp",
            "--memory 1g --memory-swap 1g --cpus 3",
            f"--mount type=bind,src={Path('vendor').absolute()},dst=/work -w /work",
            f"{images['runner']} bash -c ulimit -s unlimited; ",
        ):
            assert f" {arg}" in c


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ('"image inspect host/base@"*) echo "none"; exit 1 ;;', "none"),
        ('*"verify-sha b") echo "4 binaries, 0 problem(s)"; exit 1 ;;', "exit 1"),
        ('*"verify-sha b") echo "20 binaries, 10 problem(s)" ;;', "10 problem"),
        (
            '*"qemu-riscv64 --version") echo "qemu-riscv64 version 10.0.11 (test)" ;;',
            "qemu: not 10.0.1$",
        ),
    ],
)
def test_container(case: str, error: str) -> None:
    runs.fetch()
    docker(case)
    with pytest.raises(runs.Fail, match=error):
        runs.verify()


@pytest.mark.parametrize(
    ("old", "new"), [("v1", "v2"), ("bin.zst", "recipe.zst"), ("aa", "bb")]
)
def test_archive(old: str, new: str) -> None:
    runs.fetch()
    head, last = Path("deps.toml").read_text().split("[binaries.b]")
    Path("deps.toml").write_text(f"{head}[binaries.b]{last.replace(old, new)}")
    with pytest.raises(runs.Fail, match="vendor: other b archive"):
        runs.verify()


@pytest.mark.parametrize(
    ("path", "old", "new"),
    [
        ("release.yaml", "a2", "a1"),
        ("projects/zlib/api-driver/harness.yaml", "b2", "b1"),
    ],
)
def test_models(path: str, old: str, new: str) -> None:
    runs.fetch()
    deps = Path("deps.toml").read_text()
    Path("deps.toml").write_text(deps.replace(f'"{old}"', f'"{new}"'))
    with pytest.raises(runs.Fail, match=f"^vendor/{path}: model not {new}$"):
        runs.verify()


def test_source() -> None:
    for _ in range(2):
        runs.fetch()
        assert Path("vendor/src/zlib/a.c").read_text() == "new\n"
        tree = runs.git("write-tree", at="vendor/src/zlib").strip()
        assert tree == git("rev-parse", "HEAD^{tree}", at="lib")
        assert runs.git("status", "--porcelain") == ""
    shutil.rmtree("lib")
    runs.verify()


@pytest.mark.parametrize("name", ["new", "other", "extra"])
def test_patches(name: str) -> None:
    f = f"projects/zlib/patches/{name}.patch"
    Path("up", f).write_text("changed\n")
    pin(commit())
    for call in (runs.fetch, runs.verify):
        with pytest.raises(runs.Fail, match=f"^{f}\nvendor: other patches$"):
            call()


@pytest.mark.parametrize("name", ["a.c", "b.c", "b.o"])
def test_edited(name: str) -> None:
    runs.fetch()
    Path("vendor/src/zlib", name).write_text("edited\n")
    with pytest.raises(runs.Fail, match=f"^{name}\nvendor/src/zlib: changed$"):
        runs.verify()


@pytest.mark.parametrize(("key", "error"), [("commit", "at"), ("tree", "tree")])
def test_other_source(key: str, error: str) -> None:
    runs.fetch()
    deps = Path("deps.toml").read_text()
    Path("deps.toml").write_text(deps.replace(runs.deps()["zlib"][key], "0" * 40))
    with pytest.raises(runs.Fail, match=f"vendor/src/zlib: {error} .*, not 0"):
        runs.verify()


def test_build() -> None:
    runs.fetch()
    digest = hashlib.sha256(Path("docker/Dockerfile").read_bytes()).hexdigest()
    built = [c for c in Path("log").read_text().splitlines() if c.startswith("build ")]
    assert built == [f"build -t linker-build:{digest[:12]} docker"]


def test_rebuild() -> None:
    docker('"image inspect linker-build:"*) grep -qx "build -t $3 docker" log ;;')
    runs.fetch()
    runs.verify()
    Path("docker/Dockerfile").write_text("FROM scratch\nRUN true\n")
    with pytest.raises(runs.Fail, match="exit 1"):
        runs.verify()
    runs.fetch()
    runs.verify()


def test_dockerfile() -> None:
    text = (root / "docker/Dockerfile").read_text()
    pins = tomllib.loads((root / "deps.toml").read_text())
    refs = [pins["images"][n] for n in ("python", "base")]
    qemu = pins["packages"]["qemu-user"]
    assert re.findall(r"(?im)^from\s+(\S+)", text) == refs
    version = (root / ".python-version").read_text().strip()
    assert refs[0].startswith(f"python:{version}-")
    assert re.findall(r"(?m)^ARG snapshot=(.*)$", text) == [pins["snapshot"]]
    assert set(re.findall(r"https?://[^\s'\"]+", text)) == {
        "http://snapshot.debian.org/archive/debian/${snapshot}",
        "http://snapshot.debian.org/archive/debian-security/${snapshot}",
        qemu["url"],
    }
    deb = "/tmp/qemu-user.deb"
    check = f"RUN echo '{qemu['sha256']}  {deb}' | sha256sum -c && \\\n"
    assert f"\nADD {qemu['url']} {deb}\n{check}    dpkg -i {deb} && " in text
    assert " > /etc/apt/sources.list.d/debian.sources " in text
    updates = re.findall(r"apt-get update(.*)", text)
    assert updates
    assert all(u.startswith(" --error-on=any ") for u in updates)
    assert re.findall(r"'version (\S+) '", text) == [pins["qemu"]]
