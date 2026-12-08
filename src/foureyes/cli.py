"""Command-line entry point for FourEyes."""

import argparse
import json
import os
import sys
from importlib.metadata import version
from pathlib import Path

from .delta import compare_files, compare_refs
from .gate import audit_pull
from .github import GitHub, open_pull, parse_pull_url
from .report import cell as _cell, delta_lines, owners as _owners, verdict_lines
from .scan import audit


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
    print("\n".join(delta_lines(transfers)))
    raise SystemExit(int(bool(transfers)))


def _run_audit(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    try:
        ref = parse_pull_url(args.url)
        token = os.environ.get("FOUREYES_GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        members_token = os.environ.get("FOUREYES_MEMBERS_TOKEN")
        api = GitHub(token)
        pull, trees = open_pull(api, ref)
        verdict = audit_pull(api, ref, pull, trees, GitHub(members_token) if members_token else None)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"foureyes audit: {_cell(str(error))}\n")
    print("\n".join(verdict_lines(verdict)))
    raise SystemExit(int(not verdict.passed))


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
    pull_audit = commands.add_parser("audit", help="Evaluate a GitHub PR without posting to it.")
    pull_audit.add_argument("url", help="URL of an open github.com pull request.")
    mcp = commands.add_parser("mcp", help="Serve local authority checks to an MCP client over stdio.")
    mcp.add_argument("repo", nargs="?", type=Path, default=Path.cwd(), help="Git repository to serve.")
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return
    if args.command == "diff":
        _run_diff(args, diff)
        return
    if args.command == "audit":
        _run_audit(args, pull_audit)
        return
    if args.command == "mcp":
        try:
            from .mcp_server import serve
        except ModuleNotFoundError as error:
            if error.name != "mcp":
                raise
            mcp.exit(2, 'foureyes mcp: install the MCP extra with python -m pip install ".[mcp]" from the checkout.\n')
        try:
            serve(args.repo)
        except (OSError, ValueError) as error:
            mcp.exit(2, f"foureyes mcp: {_cell(str(error))}\n")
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
