"""Command-line entry point for FourEyes."""

import argparse
import json
import sys
from importlib.metadata import version
from pathlib import Path

from .scan import compare, inventory


def _cell(value: str) -> str:
    return value if value.isprintable() and "|" not in value else json.dumps(value, ensure_ascii=True)


def _owners(owners: tuple[str, ...]) -> str:
    return ", ".join(_cell(owner) for owner in owners) or "(none)"


def _print_references(references: list[dict], label: str = "Referenced by") -> None:
    for item in references:
        details = []
        if item["gap"] == "target-unowned":
            details.append("script has no declared owner")
        elif item["gap"] == "additional-target-owners":
            details.append(f"script has additional owners: {_owners(item['additional_target_owners'])}")
        detail = "; " + "; ".join(details) if details else ""
        print(f"  {label} {_cell(item['source'])} (owners: {_owners(item['source_owners'])}{detail})")


def _print_report(report: dict) -> None:
    findings = report["findings"]
    print(f"FourEyes scan. Control plane findings: {len(findings)}.")
    for warning in report["warnings"]:
        print(f"Warning ({warning['side']}): {_cell(warning['message'])}", file=sys.stderr)
    if "commit" in report:
        for item in findings:
            print(f"{_cell(item['path'])} | {_owners(item['owners'])}")
            for rule in item["rules"]:
                print(f"  {_cell(rule['impact'])}")
            _print_references(item["references"])
        return
    for item in findings:
        old, new = item["before_path"], item["after_path"]
        path = _cell(old or new)
        if old is not None and new is not None and old != new:
            path = f"{_cell(old)} -> {_cell(new)}"
        print(f"{path} | Owners: {_owners(item['before_owners'])} -> {_owners(item['after_owners'])}")
        impacts = dict.fromkeys(rule["impact"] for rule in item["before_rules"] + item["after_rules"])
        for impact in impacts:
            print(f"  {_cell(impact)}")
        if item["before_references"] == item["after_references"]:
            _print_references(item["after_references"])
        else:
            _print_references(item["before_references"], "Base reference from")
            _print_references(item["after_references"], "Head reference from")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="foureyes",
        description="Inspect review ownership of control plane files.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('foureyes')}")
    commands = parser.add_subparsers(dest="command")
    scan = commands.add_parser("scan", help="List control plane files or compare their declared owners.")
    scan.add_argument("path", nargs="?", type=Path, default=Path.cwd(), help="Path inside a Git worktree.")
    revision = scan.add_mutually_exclusive_group()
    revision.add_argument("--ref", help="Inventory this commit. Defaults to HEAD.")
    revision.add_argument("--base", help="Compare this commit to --head.")
    scan.add_argument("--head", help="Head commit to compare. Requires --base and defaults to HEAD.")
    scan.add_argument("--json", action="store_true", help="Print the result as JSON.")
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return
    if args.head is not None and args.base is None:
        scan.error("--head requires --base")
    try:
        report = (
            compare(args.path, args.base, args.head or "HEAD") if args.base is not None
            else inventory(args.path, args.ref or "HEAD")
        )
    except (OSError, ValueError) as error:
        if args.json:
            print(json.dumps({"schema_version": 1, "status": "error", "error": str(error)}))
            raise SystemExit(2) from error
        scan.exit(2, f"foureyes scan: {_cell(str(error))}\n")
    if args.json:
        print(json.dumps(report))
    else:
        _print_report(report)
