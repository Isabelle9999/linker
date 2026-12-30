import argparse

from linker import runs


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="linker")
    subs = parser.add_subparsers(dest="command", required=True)
    fetch = subs.add_parser("fetch", help="check out the pinned inputs")
    fetch.add_argument("--verify", action="store_true", help="only check, offline")
    args = parser.parse_args(argv)
    try:
        counts = runs.verify() if args.verify else runs.fetch()
    except runs.Fail as e:
        print(e)
        print(f"{args.command}: fail")
        return 1
    print(f"{args.command}: pass", *(f"{k} {n}" for k, n in counts.items()), sep=", ")
    return 0
