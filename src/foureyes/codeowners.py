"""Resolve declared CODEOWNERS entries locally, without looking up accounts."""

import re
from dataclasses import dataclass

from .patterns import glob_expression
from .snapshot import Snapshot


_LOCATIONS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
_OWNER = re.compile(r"@[\w-]+(?:/[\w-]+)?|[^\s@<>]+@[^\s@<>]+")


@dataclass(frozen=True)
class Ownership:
    path: str | None
    rules: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...]
    warnings: tuple[str, ...] = ()

    def owners(self, path: str) -> tuple[str, ...]:
        return next((owners for pattern, owners in reversed(self.rules) if pattern.match(path)), ())


def read_codeowners(snapshot: Snapshot) -> Ownership:
    path = next((candidate for candidate in _LOCATIONS if candidate in snapshot.files), None)
    if path is None:
        return Ownership(None, ())
    if snapshot.files[path][1] >= 3_000_000:
        return Ownership(path, (), (f"{path} is too large for GitHub to load.",))
    rules = []
    warnings = []
    for number, line in enumerate(snapshot.read(path).decode("utf-8", errors="replace").splitlines(), 1):
        parts = re.split(r"(?<!\\)\s+", line.strip())
        pattern, *owners = parts
        if not pattern or pattern.startswith("#"):
            continue
        comment = next((i for i, token in enumerate(owners) if token.startswith("#")), len(owners))
        owners = owners[:comment]
        pattern = pattern.replace(r"\ ", " ")
        relative = pattern.strip("/")
        if (
            not relative
            or pattern.startswith("!")
            or any(char in pattern for char in "[]\\\ufffd")
            or any(not _OWNER.fullmatch(owner) for owner in owners)
        ):
            warnings.append(f"Skipped unsupported or invalid CODEOWNERS rule at {path}:{number}.")
            continue
        prefix = "" if pattern.startswith("/") or "/" in relative else "(?:.*/)?"
        suffix = "(?:/.*)?$"
        if pattern.endswith("/"):
            suffix = "/.+$"
        elif relative.endswith("/*") and not relative.endswith("/**"):
            suffix = "$"
        expression = re.compile("^" + prefix + glob_expression(relative, question_wildcard=True) + suffix, re.DOTALL)
        rules.append((expression, tuple(sorted({owner.lower() for owner in owners}))))
    return Ownership(path, tuple(rules), tuple(warnings))
