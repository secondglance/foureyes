"""Audit declared review coverage from a committed repository tree."""

from pathlib import Path

from .codeowners import Assignment, Codeowners, owner_kind, parse
from .policy import load_policy, repository_path
from .snapshot import Snapshot


def _single_individual(assignment: Assignment) -> bool:
    return len(assignment.owners) == 1 and owner_kind(assignment.owners[0]) in {"user", "email"}


def audit(repo: Path, ref: str, paths: list[str] | None = None) -> dict:
    snapshot = Snapshot(repo, ref)
    sources, templates = load_policy(snapshot)
    source = next((item for item in sources if item.path in snapshot.files), None)
    codeowners = Codeowners()
    diagnostics = []
    if source is not None:
        try:
            codeowners = parse(snapshot.read_regular_file(source.path, 3 * 1024 * 1024 - 1))
        except ValueError as error:
            diagnostics.append({
                "id": "unreadable-source", "severity": "warning", "path": source.path, "message": str(error),
            })
        diagnostics.extend(
            {"id": "invalid-rule", "severity": "warning", "path": source.path, "line": item.line, "message": item.message}
            for item in codeowners.diagnostics
        )
    selected = snapshot.files if paths is None else [repository_path(path) for path in paths]
    authority = codeowners.authority_map(selected)
    source_assignment = codeowners.resolve(source.path) if source is not None else Assignment()
    checks = {
        "missing-source": source is None,
        "unowned-source": source is not None and not source_assignment.owners,
        "single-individual-source": source is not None and _single_individual(source_assignment),
    }
    diagnostics.extend(
        {"id": template.id, "severity": template.severity, "message": template.impact}
        for template in templates
        if checks[template.check]
    )
    owned = sum(bool(assignment.owners) for assignment in authority.values())
    return {
        "schema_version": 1,
        "status": "ok",
        "scope": "codeowners",
        "commit": snapshot.commit,
        "counts": {
            "total": len(authority),
            "owned": owned,
            "unowned": len(authority) - owned,
            "single_individual": sum(_single_individual(assignment) for assignment in authority.values()),
            "team_owned": sum(
                any(owner_kind(owner) == "team" for owner in assignment.owners)
                for assignment in authority.values()
            ),
        },
        "source": (
            {
                "path": source.path, "rule_id": source.id, "description": source.impact,
                "owners": source_assignment.owners, "line": source_assignment.line,
            } if source is not None else None
        ),
        "diagnostics": diagnostics,
        "paths": [
            {"path": path, "owners": assignment.owners, "line": assignment.line}
            for path, assignment in authority.items()
        ],
    }
