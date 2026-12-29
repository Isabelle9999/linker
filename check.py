import re
import subprocess
import sys
from pathlib import Path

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


def audit() -> str:
    return run(
        "pip-audit", "--disable-pip", "--require-hashes", "-r", "requirements-dev.txt"
    )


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
    "audit": audit,
    "workflows": workflows,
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
