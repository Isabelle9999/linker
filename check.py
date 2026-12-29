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
    return p.stdout if p.returncode else ""


def lint() -> str:
    return run("ruff", "check") + run("ruff", "format", "--diff")


def types() -> str:
    return run("pyright", "--warnings", "--pythonpath", sys.executable)


def tests() -> str:
    return run("pytest", "-q", "--cov", "--cov-report=term-missing")


gates = {"lint": lint, "types": types, "tests": tests}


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
