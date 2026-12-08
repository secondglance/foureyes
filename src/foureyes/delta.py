"""Compare declared review ownership for the same set of repository paths."""

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .codeowners import MAX_FILE_BYTES, Codeowners, parse
from .policy import load_policy, select_source
from .snapshot import Snapshot


@dataclass(frozen=True)
class Transfer:
    before: tuple[str, ...]
    after: tuple[str, ...]
    paths: tuple[str, ...]

    @property
    def gained(self) -> tuple[str, ...]:
        return tuple(owner for owner in self.after if owner not in self.before)

    @property
    def lost(self) -> tuple[str, ...]:
        return tuple(owner for owner in self.before if owner not in self.after)

    @property
    def became_unowned(self) -> bool:
        return not self.after

    @property
    def became_single_owner(self) -> bool:
        return len(self.after) == 1 and len(self.before) != 1


def compare_authority(before: Codeowners, after: Codeowners, paths: Iterable[str]) -> list[Transfer]:
    grouped: dict[tuple[tuple[str, ...], tuple[str, ...]], list[str]] = {}
    for path in sorted(paths):
        old_owners = before.resolve(path).owners
        new_owners = after.resolve(path).owners
        if old_owners != new_owners:
            grouped.setdefault((old_owners, new_owners), []).append(path)
    return [Transfer(old, new, tuple(paths)) for (old, new), paths in grouped.items()]


def snapshot_codeowners(snapshot: Snapshot, *, github: bool = False) -> tuple[str | None, Codeowners]:
    if github:
        # Repository-local FourEyes rules cannot change GitHub's authority.
        paths = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
        path = next((path for path in paths if path in snapshot.files), None)
    else:
        sources, _ = load_policy(snapshot)
        source = select_source(snapshot, sources)
        path = source.path if source else None
    if path is None:
        return None, Codeowners()
    return path, parse(snapshot.read_regular_file(path, MAX_FILE_BYTES))


def compare_snapshots(before: Snapshot, after: Snapshot, *, github: bool = False) -> tuple[str | None, list[Transfer]]:
    # Evaluate both rule sets against the same paths. A file addition or
    # deletion alone does not modify the ownership rules for that path.
    paths = before.files.keys() | after.files.keys()
    source, base_rules = snapshot_codeowners(before, github=github)
    _, head_rules = snapshot_codeowners(after, github=github)
    return source, compare_authority(base_rules, head_rules, paths)


def compare_refs(repo: Path, base: str, head: str) -> list[Transfer]:
    before, after = Snapshot(repo, base), Snapshot(repo, head)
    _, transfers = compare_snapshots(before, after)
    return transfers


def _read_file(path: Path) -> Codeowners:
    if not path.is_file():
        raise ValueError(f"Expected a regular CODEOWNERS file: {str(path)!r}.")
    with path.open("rb") as file:
        data = file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"{str(path)!r} exceeds the {MAX_FILE_BYTES}-byte limit.")
    return parse(data)


def compare_files(repo: Path, base: Path, head: Path) -> list[Transfer]:
    before, after = _read_file(base), _read_file(head)
    return compare_authority(before, after, Snapshot(repo, "HEAD").files)
