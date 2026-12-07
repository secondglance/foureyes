"""Command-line entry point for FourEyes."""

import argparse
import json
import sys
from importlib.metadata import version
from pathlib import Path

from .delta import Transfer, compare_files, compare_refs
from .scan import audit


def _cell(value: str) -> str:
    return value if value.isprintable() and "|" not in value else json.dumps(value, ensure_ascii=True)


def _owners(owners: tuple[str, ...]) -> str:
    return ", ".join(_cell(owner) for owner in owners) or "(unowned)"


def _print_report(report: dict, *, list_paths: bool) -> None:
    counts = report["counts"]
    print(f"FourEyes authority audit (CODEOWNERS only). Paths: {counts['total']}.")
    print(f"Owned: {counts['owned']}. Unowned: {counts['unowned']}.")
    print(f"Single individual owner: {counts['single_individual']}. Team-owned: {counts['team_owned']}.")
    source = report["source"]
    if source is None:
        print("Authority source: none. No CODEOWNERS file governs the audited paths.")
    else:
        print(f"Authority source: {_cell(source['path'])} | {_owners(source['owners'])}")
    for item in report["diagnostics"]:
        location = item.get("path", "")
        if "line" in item:
            location += f":{item['line']}"
        location = f" ({_cell(location)})" if location else ""
        print(f"{item['severity'].capitalize()}{location}: {_cell(item['message'])}", file=sys.stderr)
    if list_paths:
        for entry in report["paths"]:
            line = f" | line {entry['line']}" if entry["line"] is not None else ""
            print(f"{_cell(entry['path'])} | {_owners(entry['owners'])}{line}")


def _print_delta(transfers: list[Transfer]) -> None:
    if not transfers:
        print("FourEyes authority diff (CODEOWNERS only). Authority transfers: 0.")
        return

    affected = sum(len(group.paths) for group in transfers)
    gaining = {owner for group in transfers for owner in group.gained}
    losing = {owner for group in transfers for owner in group.lost}
    unowned = sum(len(group.paths) for group in transfers if group.became_unowned)
    single = sum(len(group.paths) for group in transfers if group.became_single_owner)
    print(f"FourEyes authority diff (CODEOWNERS only). Paths affected: {affected}.")
    print(f"Owners gaining: {len(gaining)}. Owners losing: {len(losing)}.")
    print(f"Paths becoming unowned: {unowned}. Paths becoming single-owner: {single}.")
    for group in transfers:
        count = len(group.paths)
        noun = "path" if count == 1 else "paths"
        summary = [f"On {count} {noun}, declared owners change from {_owners(group.before)} to {_owners(group.after)}."]
        if group.gained:
            summary.append(f"Owners gained: {_owners(group.gained)}.")
        if group.lost:
            summary.append(f"Owners lost: {_owners(group.lost)}.")
        if group.became_single_owner:
            summary.append(f"{_owners(group.after)} becomes the sole owner.")
        print(" ".join(summary))
        for path in group.paths:
            print(f"  {_cell(path)}")


def _run_diff(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    try:
        if args.head is None:
            base, separator, head = args.base.partition("..")
            if not separator or not base or not head or args.base.count("..") != 1 or "..." in args.base:
                parser.error("expected <base>..<head> or two CODEOWNERS file paths")
            transfers = compare_refs(args.repo, base, head)
        else:
            transfers = compare_files(args.repo, Path(args.base), Path(args.head))
    except (OSError, ValueError) as error:
        parser.exit(2, f"foureyes diff: {_cell(str(error))}\n")
    _print_delta(transfers)
    raise SystemExit(int(bool(transfers)))


def main() -> None:
    parser = argparse.ArgumentParser(prog="foureyes", description="Audit which paths CODEOWNERS assigns to reviewers.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('foureyes')}")
    commands = parser.add_subparsers(dest="command")
    scan = commands.add_parser("scan", help="Audit CODEOWNERS coverage of a committed Git tree.")
    scan.add_argument("repo", nargs="?", type=Path, default=Path.cwd(), help="Repository or directory inside it.")
    scan.add_argument("--ref", default="HEAD", help="Commit to audit. Defaults to HEAD.")
    scan.add_argument("--path", action="append", help="Only audit this repository-relative path. May be repeated.")
    scan.add_argument("--list", action="store_true", help="Print each path and its declared owners.")
    scan.add_argument("--json", action="store_true", help="Print the full map as JSON.")
    diff = commands.add_parser("diff", help="Report changes in CODEOWNERS review authority.")
    diff.add_argument("base", help="A Git range (<base>..<head>) or the first CODEOWNERS file.")
    diff.add_argument("head", nargs="?", help="The second CODEOWNERS file.")
    diff.add_argument("--repo", type=Path, default=Path.cwd(), help="Repository whose tracked paths are compared.")
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return
    if args.command == "diff":
        _run_diff(args, diff)
        return
    try:
        report = audit(args.repo, args.ref, args.path)
    except (OSError, ValueError) as error:
        if args.json:
            print(json.dumps({"schema_version": 1, "status": "error", "error": str(error)}))
            raise SystemExit(2) from error
        scan.exit(2, f"foureyes scan: {_cell(str(error))}\n")
    if args.json:
        print(json.dumps(report))
    else:
        _print_report(report, list_paths=args.list or args.path is not None)
