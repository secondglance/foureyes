"""GitHub API access and a no-checkout fetch of pull request trees."""

import base64
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .delta import Transfer, compare_snapshots
from .snapshot import Snapshot, git


GITHUB_API = "https://api.github.com"
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(?:\[bot\])?", re.ASCII)
SHA = re.compile(r"[a-f0-9]{40}")


class GitHubError(ValueError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, token: str | None = None):
        self.token = token
        self.opener = build_opener(_NoRedirect())

    def request(self, path: str, *, method: str = "GET", data: dict | None = None,
                accept: str = "application/vnd.github+json"):
        headers = {"Accept": accept, "User-Agent": "FourEyes", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        body = json.dumps(data).encode("utf-8") if data is not None else None
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(GITHUB_API + path, data=body, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=20) as response:
                raw = response.read(16_000_001)
        except HTTPError as error:
            raise GitHubError(f"GitHub returned HTTP {error.code} for {method} {path}.", error.code) from None
        except (URLError, TimeoutError) as error:
            raise GitHubError(f"Could not contact GitHub for {method} {path}.") from error
        if len(raw) > 16_000_000:
            raise GitHubError(f"GitHub response was too large for {method} {path}.")
        return json.loads(raw) if raw else None

    def optional(self, path: str, *, accept: str = "application/vnd.github+json"):
        try:
            return self.request(path, accept=accept)
        except GitHubError as error:
            if error.status not in {403, 404}:
                raise
            return None

    def pages(self, path: str, *, field: str | None = None) -> list:
        results = []
        separator = "&" if "?" in path else "?"
        for page in range(1, 101):
            data = self.request(f"{path}{separator}per_page=100&page={page}")
            items = data[field] if field else data
            if not isinstance(items, list):
                raise GitHubError(f"GitHub did not return a list for {path}.")
            results.extend(items)
            if len(items) < 100:
                return results
        raise GitHubError(f"GitHub returned too many pages for {path}.")


@dataclass(frozen=True)
class PullRef:
    repo: str
    number: int

    def __post_init__(self):
        if (not REPOSITORY.fullmatch(self.repo) or self.repo.split("/")[1] in {".", ".."}
                or type(self.number) is not int or self.number <= 0):
            raise ValueError("Expected a valid GitHub repository and pull request number.")

    @property
    def endpoint(self) -> str:
        return f"/repos/{self.repo}"

    @property
    def pull(self) -> str:
        return f"{self.endpoint}/pulls/{self.number}"

    @property
    def issue(self) -> str:
        return f"{self.endpoint}/issues/{self.number}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}/pull/{self.number}"


def parse_pull_url(value: str) -> PullRef:
    url = urlsplit(value)
    match = re.fullmatch(r"/([^/]+/[^/]+)/pull/([1-9]\d{0,9})/?", url.path, re.ASCII)
    if url.scheme != "https" or url.netloc.lower() != "github.com" or not match:
        raise ValueError("Expected a URL such as https://github.com/OWNER/REPO/pull/123.")
    return PullRef(match[1], int(match[2]))


@dataclass(frozen=True)
class PullTrees:
    base: str
    head: str
    merge: str

    @classmethod
    def from_pull(cls, pull: dict) -> "PullTrees":
        values = (pull["base"]["sha"], pull["head"]["sha"], pull.get("merge_commit_sha"))
        if not all(isinstance(item, str) and SHA.fullmatch(item) for item in values):
            raise GitHubError("GitHub has not provided a current test merge commit.")
        return cls(*values)


def open_pull(api: GitHub, ref: PullRef) -> tuple[dict, PullTrees]:
    for attempt in range(4):
        pull = api.request(ref.pull)
        if pull.get("state") != "open":
            raise GitHubError("Expected an open pull request.")
        if pull.get("mergeable") is False:
            raise GitHubError("Resolve the PR's merge conflicts before running the authority gate.")
        if pull.get("mergeable") is True:
            return pull, PullTrees.from_pull(pull)
        if attempt < 3:
            time.sleep(2)
    raise GitHubError("GitHub is still computing the test merge. Retry shortly.")


def collect_delta(ref: PullRef, trees: PullTrees, token: str | None) -> tuple[str | None, list[Transfer]]:
    with TemporaryDirectory(prefix="foureyes-") as tmp:
        repo = Path(tmp)
        git(repo, "init", "--quiet", "--bare")
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull}
        auth = []
        if token:
            encoded = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
            env["FOUREYES_GIT_HEADER"] = f"Authorization: Basic {encoded}"
            auth = ["--config-env=http.https://github.com/.extraheader=FOUREYES_GIT_HEADER"]
        try:
            result = subprocess.run(
                ["git", "-C", tmp, "-c", "http.followRedirects=false", *auth, "fetch", "--quiet", "--depth=2",
                 "--no-tags", "--no-recurse-submodules", f"https://github.com/{ref.repo}.git",
                 f"refs/pull/{ref.number}/merge:refs/foureyes/merge"],
                env=env, capture_output=True, check=False, timeout=120,
            )
        except subprocess.TimeoutExpired:
            raise GitHubError("Fetching GitHub's test merge timed out.") from None
        if result.returncode:
            raise GitHubError("Could not fetch GitHub's test merge. Confirm the PR is open and mergeable.")
        merge = Snapshot(repo, "refs/foureyes/merge")
        parents = [line.decode("ascii").split()[1] for line in
                   git(repo, "cat-file", "-p", merge.commit).split(b"\n\n", 1)[0].splitlines()
                   if line.startswith(b"parent ")]
        if merge.commit != trees.merge or parents != [trees.base, trees.head]:
            raise GitHubError("The PR changed during the fetch. Retry on its current base and head.")
        return compare_snapshots(Snapshot(repo, trees.base), merge, github=True)
