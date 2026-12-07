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


def _compare(before: Codeowners, after: Codeowners, paths: Iterable[str]) -> list[Transfer]:
    grouped: dict[tuple[tuple[str, ...], tuple[str, ...]], list[str]] = {}
    for path in sorted(paths):
        old_owners = before.resolve(path).owners
        new_owners = after.resolve(path).owners
        if old_owners != new_owners:
            grouped.setdefault((old_owners, new_owners), []).append(path)
    return [Transfer(old, new, tuple(paths)) for (old, new), paths in grouped.items()]


def _from_snapshot(snapshot: Snapshot) -> Codeowners:
    sources, _ = load_policy(snapshot)
    source = select_source(snapshot, sources)
    if source is None:
        return Codeowners()
    return parse(snapshot.read_regular_file(source.path, MAX_FILE_BYTES))


def compare_refs(repo: Path, base: str, head: str) -> list[Transfer]:
    before, after = Snapshot(repo, base), Snapshot(repo, head)
    # Evaluate both rule sets against the same paths. A file addition or
    # deletion alone does not modify the ownership rules for that path.
    paths = before.files.keys() | after.files.keys()
    return _compare(_from_snapshot(before), _from_snapshot(after), paths)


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
    return _compare(before, after, Snapshot(repo, "HEAD").files)
