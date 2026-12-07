"""Read tracked files from Git trees without checking out either revision."""

import os
import subprocess
from pathlib import Path

from .changes import Change, parse_name_status


def git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if result.returncode:
        message = os.fsdecode(result.stderr).strip()
        raise ValueError(message or "Git could not read the repository.")
    return result.stdout


class Snapshot:
    def __init__(self, repo: Path, ref: str):
        self.repo = repo
        self.commit = git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()
        self.files: dict[str, tuple[str, int]] = {}
        self._cache: dict[str, bytes] = {}
        for entry in git(repo, "ls-tree", "-r", "-z", "-l", self.commit).split(b"\0"):
            if not entry:
                continue
            metadata, path = entry.split(b"\t", 1)
            mode, _, oid, size = metadata.split()
            if mode in {b"100644", b"100755"}:
                self.files[os.fsdecode(path)] = (oid.decode("ascii"), int(size))

    def read(self, path: str, limit: int = 3_000_000) -> bytes:
        oid, size = self.files[path]
        if size > limit:
            raise ValueError(f"{path!r} is larger than the {limit}-byte scan limit.")
        if oid not in self._cache:
            self._cache[oid] = git(self.repo, "cat-file", "blob", oid)
        return self._cache[oid]

    def changes_to(self, head: "Snapshot") -> list[Change]:
        return parse_name_status(
            git(self.repo, "diff", "--no-ext-diff", "--name-status", "-z", "--find-renames", self.commit, head.commit, "--")
        )
