import subprocess
import tomllib
from pathlib import Path
from typing import Any

tree = "vendor"


class Fail(Exception):
    pass


def run(*args: str) -> str:
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode:
        raise Fail(f"{p.stdout}{p.stderr}{args[0]}: exit {p.returncode}")
    return p.stdout


def git(*args: str) -> str:
    return run("git", "-C", tree, "--git-dir=.git", "--work-tree=.", *args)


def proofs() -> dict[str, Any]:
    return tomllib.loads(Path("deps.toml").read_text())["proofs"]


def verify() -> dict[str, int]:
    pin = proofs()
    head = git("rev-parse", "HEAD").strip()
    if head != pin["commit"]:
        raise Fail(f"{tree}: at {head}, not {pin['commit']}")
    if git("sparse-checkout", "list").splitlines() != pin["patterns"]:
        raise Fail(f"{tree}: other patterns")
    if changed := git("status", "--porcelain"):
        raise Fail(f"{changed}{tree}: changed")
    # S: sparse
    names = git("ls-files", "-t").splitlines()
    return {"files": sum(not n.startswith("S ") for n in names)}


def fetch() -> dict[str, int]:
    pin = proofs()
    run("git", "init", "-q", tree)
    git("config", "remote.origin.url", pin["url"])
    git("fetch", "--depth", "1", "--filter=blob:none", "origin", pin["commit"])
    git("sparse-checkout", "set", "--no-cone", *pin["patterns"])
    git("checkout", "-q", "--detach", "FETCH_HEAD")
    return verify()
