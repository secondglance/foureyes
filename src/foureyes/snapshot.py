"""Read tracked files from Git trees without checking out either revision."""

import os
import subprocess
from pathlib import Path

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
        self.files: dict[str, tuple[bytes, str]] = {}
        for entry in git(repo, "ls-tree", "-r", "-z", "--full-tree", self.commit).split(b"\0"):
            if not entry:
                continue
            metadata, path = entry.split(b"\t", 1)
            mode, _, oid = metadata.split()
            self.files[os.fsdecode(path)] = (mode, oid.decode("ascii"))

    def read_regular_file(self, path: str, max_bytes: int) -> bytes:
        mode, oid = self.files[path]
        if mode not in {b"100644", b"100755"}:
            raise ValueError(f"{path!r} is not a regular file.")
        if int(git(self.repo, "cat-file", "-s", oid)) > max_bytes:
            raise ValueError(f"{path!r} exceeds the {max_bytes}-byte limit.")
        return git(self.repo, "cat-file", "blob", oid)
