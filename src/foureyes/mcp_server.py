"""Expose local CODEOWNERS checks over MCP stdio."""

import json
import os
from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from .codeowners import MAX_FILE_BYTES, Assignment, Codeowners, parse
from .delta import Transfer, compare_authority, snapshot_codeowners
from .policy import repository_path
from .report import delta_counts
from .scan import audit
from .snapshot import Snapshot, git


_PAGE = 5
_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
Offset = Annotated[int, Field(ge=0)]
Ref = Annotated[str, Field(min_length=1, max_length=512)]
RepoPath = Annotated[str, Field(min_length=1, max_length=4096)]
Proposal = Annotated[str, Field(max_length=MAX_FILE_BYTES)]


def _reply(data: dict, *, error: bool = False) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=True, separators=(",", ":")))],
        structuredContent=data,
        isError=error,
    )


def _short(value: str) -> str:
    return value if len(value) <= 160 else value[:157] + "..."


def _error(error: Exception) -> CallToolResult:
    return _reply({"status": "error", "message": _short(str(error))}, error=True)


def _proposal(value: str) -> Codeowners:
    data = value.encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"Proposed CODEOWNERS must fit in {MAX_FILE_BYTES} bytes.")
    return parse(data)


def _preview(values: tuple[str, ...], offset: int = 0) -> list[str]:
    return [_short(value) for value in values[offset:offset + _PAGE]]


def _group(transfer: Transfer) -> dict:
    return {
        "affected_paths": len(transfer.paths),
        "sample_paths": _preview(transfer.paths),
        "gained_count": len(transfer.gained),
        "gained": _preview(transfer.gained),
        "lost_count": len(transfer.lost),
        "lost": _preview(transfer.lost),
        "became_unowned": transfer.became_unowned,
        "became_single_owner": transfer.became_single_owner,
    }


def _assignment(assignment: Assignment, offset: int) -> dict:
    return {
        "line": assignment.line,
        "owner_count": len(assignment.owners),
        "owners": _preview(assignment.owners, offset),
    }


def build_server(root: Path) -> FastMCP:
    server = FastMCP(
        "foureyes",
        instructions="Use scan for coverage, check for a proposed CODEOWNERS replacement, and explain for one path.",
    )

    @server.tool(name="scan", annotations=_READ_ONLY, structured_output=False)
    def scan_tool(ref: Ref = "HEAD") -> CallToolResult:
        """Summarize CODEOWNERS coverage at a commit in the configured repository."""
        try:
            report = audit(root, ref)
        except (OSError, ValueError) as error:
            return _error(error)
        source = report["source"]
        diagnostics = report["diagnostics"]
        return _reply({
            "status": report["status"],
            "scope": report["scope"],
            "commit": report["commit"],
            "counts": report["counts"],
            "source": _short(source["path"]) if source else None,
            "source_owner_count": len(source["owners"]) if source else 0,
            "diagnostic_count": len(diagnostics),
            "diagnostics": [
                {"id": _short(item["id"]), "line": item.get("line"), "message": _short(item["message"])}
                for item in diagnostics[:_PAGE]
            ],
        })

    @server.tool(name="check", annotations=_READ_ONLY, structured_output=False)
    def check_tool(codeowners: Proposal, ref: Ref = "HEAD", offset: Offset = 0) -> CallToolResult:
        """Compare complete proposed CODEOWNERS text with a commit. Use next_offset for more transfer groups."""
        try:
            snapshot = Snapshot(root, ref)
            source, before = snapshot_codeowners(snapshot)
            after = _proposal(codeowners)
            changes = compare_authority(before, after, snapshot.files)
        except (OSError, ValueError) as error:
            return _error(error)
        return _reply({
            "status": "authority_changed" if changes else "no_authority_change",
            "commit": snapshot.commit,
            "base_source": _short(source) if source else None,
            "counts": delta_counts(changes),
            "group_count": len(changes),
            "groups": [_group(transfer) for transfer in changes[offset:offset + _PAGE]],
            "next_offset": offset + _PAGE if offset + _PAGE < len(changes) else None,
            "proposed_diagnostic_count": len(after.diagnostics),
            "proposed_diagnostics": [
                {"line": item.line, "message": _short(item.message)} for item in after.diagnostics[:_PAGE]
            ],
        })

    @server.tool(name="explain", annotations=_READ_ONLY, structured_output=False)
    def explain_tool(path: RepoPath, ref: Ref = "HEAD", codeowners: Proposal | None = None,
                     owner_offset: Offset = 0) -> CallToolResult:
        """Look up one repo-relative path and optionally explain how a proposed replacement affects it."""
        try:
            name = repository_path(path)
            if "\\" in name or ":" in name or ".git" in name.lower().split("/"):
                raise ValueError("Use a repository-relative path with forward slashes.")
            snapshot = Snapshot(root, ref)
            source, current = snapshot_codeowners(snapshot)
            before = current.resolve(name)
            after = _proposal(codeowners).resolve(name) if codeowners is not None else None
        except (OSError, ValueError) as error:
            return _error(error)
        largest = max(len(before.owners), len(after.owners) if after is not None else 0)
        return _reply({
            "status": "ok",
            "commit": snapshot.commit,
            "path": _short(name),
            "tracked": name in snapshot.files,
            "source": _short(source) if source else None,
            "current": _assignment(before, owner_offset),
            "proposed": _assignment(after, owner_offset) if after is not None else None,
            "authority_changed": before.owners != after.owners if after is not None else None,
            "next_owner_offset": owner_offset + _PAGE if owner_offset + _PAGE < largest else None,
        })

    return server


def serve(directory: Path) -> None:
    # Partial clones may lack objects. Keep Git local even in that case.
    os.environ["GIT_NO_LAZY_FETCH"] = "1"
    os.environ["GIT_ALLOW_PROTOCOL"] = ""
    root = directory.resolve(strict=True)
    git(root, "rev-parse", "--git-dir")
    build_server(root).run(transport="stdio")
