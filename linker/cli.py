import argparse

from linker import runs


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="linker")
    subs = parser.add_subparsers(dest="command", required=True)
    fetch = subs.add_parser("fetch", help="fetch the pinned inputs")
    fetch.add_argument("--verify", action="store_true", help="only check, offline")
    rocq = subs.add_parser("rocq", help="build proofs in the checker image")
    rocq.add_argument(
        "--statements", metavar="lib", required=True, help="only its statement files"
    )
    run = subs.add_parser("run", help="run a published program under qemu-riscv64")
    run.add_argument("program", choices=["zlib/api-driver"])
    run.add_argument(
        "--samples", action="store_true", required=True, help="on small known inputs"
    )
    args = parser.parse_args(argv)
    name = args.command
    try:
        if name == "rocq":
            name = f"rocq {args.statements}"
            counts = runs.rocq(args.statements)
        elif name == "run":
            name = f"run {args.program}"
            counts = runs.samples(args.program)
        else:
            counts = runs.verify() if args.verify else runs.fetch()
    except runs.Fail as e:
        print(e)
        print(f"{name}: fail")
        return 1
    print(f"{name}: pass", *(f"{k} {n}" for k, n in counts.items()), sep=", ")
    return 0
