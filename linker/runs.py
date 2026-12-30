import os
import re
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

tree = "vendor"
docker = "/usr/bin/docker"
certs = "/etc/ssl/certs/ca-certificates.crt"


class Fail(Exception):
    pass


def run(*args: str) -> str:
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode:
        raise Fail(f"{p.stdout}{p.stderr}{args[0]}: exit {p.returncode}")
    return p.stdout


def git(*args: str) -> str:
    return run("git", "-C", tree, "--git-dir=.git", "--work-tree=.", *args)


def deps() -> dict[str, Any]:
    return tomllib.loads(Path("deps.toml").read_text())


def box(image: str, command: str, net: bool = False) -> str:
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
        *("-w", "/work", pins["images"][image]),
        *("bash", "-c", f"ulimit -s unlimited; {command}"),
    )


def oft(*args: str, net: bool = False) -> str:
    path = deps()["proofs"]["pydeps"]
    return box("runner", f"PYTHONPATH={path} ./oft {' '.join(args)}", net)


def verify() -> dict[str, int]:
    pins = deps()
    pin = pins["proofs"]
    head = git("rev-parse", "HEAD").strip()
    if head != pin["commit"]:
        raise Fail(f"{tree}: at {head}, not {pin['commit']}")
    if git("sparse-checkout", "list").splitlines() != pin["patterns"]:
        raise Fail(f"{tree}: other patterns")
    if changed := git("status", "--porcelain"):
        raise Fail(f"{changed}{tree}: changed")
    for ref in pins["images"].values():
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
    # no login
    with TemporaryDirectory() as empty:
        for ref in pins["images"].values():
            run(docker, "--config", empty, "pull", ref)
    for lib in pins["binaries"]:
        oft("fetch", lib, net=True)
    return verify()
