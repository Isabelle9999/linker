import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

tools = Path(sys.executable).parent


def run(tool: str, *args: str) -> str:
    exe = tools / tool
    if not exe.exists():
        return f"{tool}: not installed in {tools}\n"
    p = subprocess.run(
        [exe, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    return f"{p.stdout}{tool}: exit {p.returncode}\n" if p.returncode else ""


def lint() -> str:
    return run("ruff", "check") + run("ruff", "format", "--diff")


def types() -> str:
    return run("pyright", "--warnings", "--pythonpath", sys.executable)


def tests() -> str:
    return run("pytest", "-q", "--cov", "--cov-report=term-missing")


def build() -> str:
    walk = (
        "import importlib, linker, pkgutil\n"
        "for m in pkgutil.walk_packages(linker.__path__, 'linker.'):\n"
        "    if not m.name.endswith('__main__'):\n"
        "        importlib.import_module(m.name)\n"
    )
    return run(
        "python", "-W", "error", "-m", "compileall", "-qf", "linker", "check.py"
    ) + run("python", "-W", "error", "-c", walk)


def images() -> str:
    pinned = re.compile(r"\S+@sha256:[0-9a-f]{64}")
    found: list[str] = []
    if Path("deps.toml").exists():
        deps: dict[str, Any] = tomllib.loads(Path("deps.toml").read_text())
        refs: dict[str, str] = deps.get("images", {})
        found += [
            f"deps.toml: image {name} has no digest\n"
            for name, ref in refs.items()
            if not pinned.fullmatch(ref)
        ]
    for path in sorted(Path("docker").glob("*")):
        stages = {"scratch"}
        for line in path.read_text().splitlines():
            m = re.match(r"(?i)\s*from\s+(?:--\S+\s+)*(\S+)(?:\s+as\s+(\S+))?", line)
            # copy, mount, syntax
            named = re.findall(r"(?i)(?:--from=|[=,]from=|^#\s*syntax=)([^\s,]+)", line)
            found += [
                f"{path}: image {ref} has no digest\n"
                for ref in [*named, *([m[1]] if m else [])]
                if ref not in stages and not pinned.fullmatch(ref)
            ]
            if m and m[2]:
                stages.add(m[2])
    return "".join(found)


def audit() -> str:
    return images() + run(
        "pip-audit", "--disable-pip", "--require-hashes", "-r", "requirements-dev.txt"
    )


def evidence() -> str:
    found: list[str] = []
    tracked = set(
        git("ls-files", "--cached", "--others", "--exclude-standard").split("\n")
    )
    for path in sorted(Path("evidence").glob("*")):
        try:
            record: dict[str, Any] = json.loads(path.read_text())
            inputs: dict[str, str] = record["inputs"]
            command, result, summary = (
                record[k] for k in ("command", "result", "summary")
            )
            name = record["milestone"]
        except (ValueError, KeyError, TypeError) as e:
            found.append(f"{path}: not a record: {e!r}\n")
            continue
        if path.name != f"{name}.json":
            found.append(f"{path}: milestone is {name}\n")
        if result != "pass" or not command or not summary:
            found.append(f"{path}: no passing run recorded\n")
        if "deps.toml" not in inputs:
            found.append(f"{path}: deps.toml is not an input\n")
        for f, want in inputs.items():
            if f not in tracked or not Path(f).is_file():
                found.append(f"{path}: input {f} is not in the repository\n")
            elif want != f"sha256:{hashlib.sha256(Path(f).read_bytes()).hexdigest()}":
                found.append(f"{path}: stale, {f} changed\n")
    return "".join(found)


def workflows() -> str:
    flows = sorted(str(p) for p in Path(".github/workflows").glob("*.y*ml"))
    return (
        run("check-jsonschema", "--builtin-schema", "vendor.github-workflows", *flows)
        + run(
            "check-jsonschema",
            "--builtin-schema",
            "vendor.dependabot",
            ".github/dependabot.yml",
        )
        + run("zizmor", "--offline", "--persona", "auditor", ".github")
    )


def git(*args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    ).stdout


rules = {
    "unfinished marker": re.compile(r"\b(?:TOD[O]|FIXM[E])\b"),
    "planning identifier": re.compile(
        r"(?<![\w-])[MLROD]\d{1,2}[a-e]?(?![\w/])|\u25c6"
    ),
}
subject = re.compile(r"[a-z][a-z0-9_-]*: \S")


def policy() -> str:
    files = git("ls-files", "--cached", "--others", "--exclude-standard")
    files = [f for f in files.splitlines() if Path(f).is_file()]
    found: list[str] = []
    for f in files:
        if f.startswith("private/") or Path(f).name == "CLAUDE.md":
            found.append(f"{f}:1: must not be committed")
        text = Path(f).read_bytes().decode(errors="replace")
        lines = text.split("\n")
        if text and lines[-1]:
            found.append(f"{f}:{len(lines)}: no newline at the end")
        for i, line in enumerate(lines, 1):
            if re.search(r"[ \t\r]$", line):
                found.append(f"{f}:{i}: trailing whitespace")
            for name, pat in rules.items():
                skip = name == "planning identifier" and f == "requirements-dev.txt"
                if pat.search(line) and not skip:
                    found.append(f"{f}:{i}: {name}")
    for s in git("log", "--no-merges", "--format=%s", "origin/main..HEAD").splitlines():
        if not subject.match(s):
            found.append(f"commit subject: {s}")
    return "".join(f"{p}\n" for p in found) + (
        run("codespell", *files) if files else ""
    )


gates = {
    "lint": lint,
    "types": types,
    "tests": tests,
    "build": build,
    "audit": audit,
    "workflows": workflows,
    "evidence": evidence,
    "policy": policy,
}


def main(names: list[str]) -> int:
    names = names or list(gates)
    for n in names:
        if n not in gates:
            print(f"check: unknown gate {n}")
            return 2
    passed = 0
    for n in names:
        out = gates[n]()
        print(f"{n}: {'fail' if out else 'pass'}")
        print(out, end="")
        passed += not out
    ok = passed == len(names)
    print(f"check: {'pass' if ok else 'fail'}, {passed}/{len(names)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
