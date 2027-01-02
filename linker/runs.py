import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Any

from linker.samples import inputs

tree = "vendor"
src = "vendor/src/zlib"
ignores = "/src/zlib/\n"
docker = "/usr/bin/docker"
certs = "/etc/ssl/certs/ca-certificates.crt"


class Fail(Exception):
    pass


def run(*args: str) -> str:
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode:
        raise Fail(f"{p.stdout}{p.stderr}{args[0]}: exit {p.returncode}")
    return p.stdout


def git(*args: str, at: str = tree) -> str:
    # no user ignores
    ignore = ("-c", "core.excludesFile=/dev/null")
    return run("git", "-C", at, "--git-dir=.git", "--work-tree=.", *ignore, *args)


def deps() -> dict[str, Any]:
    return tomllib.loads(Path("deps.toml").read_text())


def box(image: str, command: str, net: bool = False, mount: str = "") -> str:
    pins = deps()
    cap = pins["memory"]
    ca = f"type=bind,src={certs},dst={certs},readonly"
    return run(
        *(docker, "run", "--rm", "--pull", "never"),
        *(
            ("--mount", ca, "-e", f"SSL_CERT_FILE={certs}")
            if net
            else ("--network", "none")
        ),
        *("--ulimit", "stack=-1:-1"),
        *("-u", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"),
        *("--memory", cap, "--memory-swap", cap, "--cpus", str(pins["jobs"])),
        *("--mount", f"type=bind,src={Path(tree).absolute()},dst=/work"),
        *(("--mount", mount) if mount else ()),
        *("-w", "/work", pins["images"][image]),
        *("bash", "-c", f"ulimit -s unlimited; {command}"),
    )


def oft(*args: str, net: bool = False) -> str:
    path = deps()["proofs"]["pydeps"]
    return box("runner", f"PYTHONPATH={path} ./oft {' '.join(args)}", net)


def patches() -> None:
    have = {
        str(p.relative_to(tree)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in Path(tree).glob("projects/zlib/patches/*.patch")
    }
    if diff := have.items() ^ deps()["zlib"]["patches"].items():
        names = "".join(f"{n}\n" for n in sorted({n for n, _ in diff}))
        raise Fail(f"{names}{tree}: other patches")


def tag() -> str:
    digest = hashlib.sha256(Path("docker/Dockerfile").read_bytes()).hexdigest()
    return f"linker-build:{digest[:12]}"


def verify() -> dict[str, int]:
    pins = deps()
    pin = pins["proofs"]
    head = git("rev-parse", "HEAD").strip()
    if head != pin["commit"]:
        raise Fail(f"{tree}: at {head}, not {pin['commit']}")
    if git("sparse-checkout", "list").splitlines() != pin["patterns"]:
        raise Fail(f"{tree}: other patterns")
    if Path(tree, ".git/info/exclude").read_text() != ignores:
        raise Fail(f"{tree}: other ignores")
    # dune writes _build
    paths = (":(glob)**/.gitignore", ":(exclude)_build")
    if hidden := git("ls-files", "--others", "--", *paths):
        raise Fail(f"{hidden}{tree}: other ignores")
    if changed := git("status", "--porcelain", "--untracked-files=all"):
        raise Fail(f"{changed}{tree}: changed")
    patches()
    for name, path in (
        ("programs", "release.yaml"),
        ("zlib-api-driver", "projects/zlib/api-driver/harness.yaml"),
    ):
        want = pins["models"][name]
        text = Path(tree, path).read_text()
        # own block
        if not re.search(f"^semantics:\n(  .+\n)*  commit: {want}$", text, re.M):
            raise Fail(f"{tree}/{path}: model not {want}")
    z = pins["zlib"]
    head = git("rev-parse", "HEAD", at=src).strip()
    if head != z["commit"]:
        raise Fail(f"{src}: at {head}, not {z['commit']}")
    if changed := git("diff", "--name-only", at=src) + git(
        "ls-files", "--others", at=src
    ):
        raise Fail(f"{changed}{src}: changed")
    have = git("write-tree", at=src).strip()
    if have != z["tree"]:
        raise Fail(f"{src}: tree {have}, not {z['tree']}")
    for ref in (*pins["images"].values(), tag()):
        run(docker, "image", "inspect", ref)
    for lib, b in pins["binaries"].items():
        want = (
            "^assets:\n  bin:\n"
            f"    release: {re.escape(b['release'])}\n"
            f"    file: {re.escape(b['file'])}\n"
            "    bytes: .+\n"
            f"    sha256: {b['sha256']}$"
        )
        text = Path(tree, "projects", lib, "project.yaml").read_text()
        if not re.search(want, text, re.M):
            raise Fail(f"{tree}: other {lib} archive")
        out = oft("verify-sha", lib)
        if not out.endswith(", 0 problem(s)\n"):
            raise Fail(f"{out}{tree}: other {lib} binaries")
    version = box("runner", "qemu-riscv64 --version")
    if f"version {pins['qemu']} " not in version:
        raise Fail(f"{version}qemu: not {pins['qemu']}")
    # S: sparse
    names = git("ls-files", "-t").splitlines()
    return {"files": sum(not n.startswith("S ") for n in names)}


def fetch() -> dict[str, int]:
    pins = deps()
    pin = pins["proofs"]
    run("git", "init", "-q", tree)
    git("config", "remote.origin.url", pin["url"])
    git("fetch", "--depth", "1", "--filter=blob:none", "origin", pin["commit"])
    git("sparse-checkout", "set", "--no-cone", *pin["patterns"])
    git("checkout", "-q", "--detach", "FETCH_HEAD")
    Path(tree, ".git/info/exclude").write_text(ignores)
    patches()
    z = pins["zlib"]
    run("git", "init", "-q", src)
    git("config", "remote.origin.url", z["url"], at=src)
    git("fetch", "--depth", "1", "origin", z["commit"], at=src)
    git("checkout", "-q", "-f", "--detach", "FETCH_HEAD", at=src)
    git("apply", "--index", str(Path(tree, z["apply"]).absolute()), at=src)
    # no login
    with TemporaryDirectory() as empty:
        for ref in pins["images"].values():
            run(docker, "--config", empty, "pull", ref)
    run(docker, "build", "-t", tag(), "docker")
    for lib in pins["binaries"]:
        oft("fetch", lib, net=True)
    return verify()


def rocq(lib: str, clean: bool = False) -> dict[str, int]:
    pins = deps()
    if lib not in pins["statements"]:
        raise Fail(f"deps.toml: no statements for {lib}")
    pin = pins["statements"][lib]
    built = Path(tree, "_build")
    # for evidence
    if clean and built.exists():
        shutil.rmtree(built)
    state = f"{built}: {'reused' if built.exists() else 'empty'}\n"
    print(state, end="")
    targets = " ".join(f"{pin['dir']}/{f}o" for f in pin["files"])
    log = Path(f"runs/rocq-{lib}.log")
    log.parent.mkdir(exist_ok=True)
    start = monotonic()
    try:
        out = box(
            pin["image"],
            f"DUNE_CACHE=disabled dune build --root /work -j {pins['jobs']} {targets}"
            " 2>&1; s=$?; "
            "cat /sys/fs/cgroup/memory.events /sys/fs/cgroup/memory.peak; exit $s",
        )
    except Fail as e:
        with log.open("a") as f:
            f.write(f"{state}{e}\n")
        raise Fail("\n".join(str(e).splitlines()[-30:])) from None
    seconds = round(monotonic() - start)
    peak = int(out.splitlines()[-1])
    counts = {"seconds": seconds, "peak_bytes": peak, "jobs": pins["jobs"]}
    with log.open("a") as f:
        f.write(f"{state}{out}{', '.join(f'{k} {n}' for k, n in counts.items())}\n")
    return counts


def samples(name: str) -> dict[str, int]:
    lib, prog = name.split("/")
    path = Path("runs/samples")
    path.mkdir(parents=True, exist_ok=True)
    mount = f"type=bind,src={path.absolute()},dst=/samples,readonly"
    seen: dict[str, int] = {}
    bad: list[str] = []
    with Path(f"runs/run-{lib}-{prog}.log").open("a") as f:
        for key, (data, want, text) in inputs.items():
            Path(path, key).write_bytes(data)
            try:
                out = box(
                    "runner",
                    f"qemu-riscv64 projects/{lib}/bin/{prog}/{prog}.plain"
                    f" /samples/{key} 2>&1; printf '\\n%s' $?",
                    mount=mount,
                )
            except Fail as e:
                f.write(f"{e}\n")
                raise
            head, _, code = out.rpartition("\n")
            seen[key] = int(code)
            line = f"{head}\n{key}: exit {code}, wanted {want} {text}".strip()
            f.write(f"{line}\n")
            if seen[key] != want or text not in head:
                bad.append(line)
    if bad:
        raise Fail("\n".join(bad))
    return seen


# inputs, runs
heavy = {
    "m0": (
        ("deps.toml", "docker/Dockerfile", "linker/samples.py"),
        {
            "fetch --verify": lambda: verify(),
            "rocq zlib": lambda: rocq("zlib", clean=True),
            "run zlib/api-driver": lambda: samples("zlib/api-driver"),
        },
    ),
}


def digests(files: tuple[str, ...]) -> dict[str, str]:
    return {
        f: f"sha256:{hashlib.sha256(Path(f).read_bytes()).hexdigest()}" for f in files
    }


def evidence(name: str) -> dict[str, int]:
    files, calls = heavy[name]
    before = digests(files)
    summary = {key: call() for key, call in calls.items()}
    after = digests(files)
    if changed := [f for f in files if after[f] != before[f]]:
        raise Fail(f"{', '.join(changed)}: changed during the runs")
    record = {
        "milestone": name,
        "command": f"python -m linker evidence {name}",
        "inputs": before,
        "result": "pass",
        "summary": summary,
    }
    path = Path(f"evidence/{name}.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record, indent=2) + "\n")
    return {"runs": len(summary)}
