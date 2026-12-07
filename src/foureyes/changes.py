"""Parse Git diff --name-status -z --find-renames output."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Change:
    kind: str
    before: str | None
    after: str | None


def parse_name_status(data: bytes) -> list[Change]:
    """Keep both paths for renames and copies, without splitting on whitespace."""
    if not data:
        return []
    if not data.endswith(b"\0"):
        raise ValueError("Git diff output must be NUL-terminated.")

    fields = iter(data[:-1].split(b"\0"))
    changes = []
    for status in fields:
        kind = status[:1].decode("ascii", errors="replace")
        if not kind or kind not in {"A", "M", "D", "T", "R", "C"}:
            raise ValueError(f"Unsupported Git diff status {status!r}. Resolve any unmerged files first.")
        path = next(fields, None)
        destination = next(fields, None) if kind in {"R", "C"} else path
        if not path or not destination:
            raise ValueError(f"Git diff status {status!r} is missing a path.")
        changes.append(
            Change(
                kind,
                None if kind == "A" else os.fsdecode(path),
                None if kind == "D" else os.fsdecode(destination),
            )
        )
    return changes
