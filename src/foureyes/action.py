"""Run the trusted GitHub workflow and publish its verdict."""

import json
import os
from pathlib import Path

from .gate import Verdict, audit_pull, has_bypass_label
from .github import GitHub, GitHubError, PullRef, PullTrees, REPOSITORY, open_pull
from .report import COMMENT_MARKER, cell, comment_body, decision_lines


CONTEXT = "FourEyes / authority"
REVIEW_SIGNAL = ".github/workflows/foureyes-reviews.yml"
_BOT = "github-actions[bot]"
_DESCRIPTIONS = {
    "passed": "Independent base-owner approval verified",
    "blocked": "Independent base-owner approval is missing",
    "no authority change": "No CODEOWNERS authority changed",
    "bypassed": "Administrator bypass recorded on the pull request",
}


def _bot_record(item: dict, field: str) -> bool:
    user = item.get(field) or {}
    return user.get("login") == _BOT and user.get("type") == "Bot"


def _comment(api: GitHub, ref: PullRef, verdict: Verdict) -> None:
    endpoint = f"{ref.issue}/comments"
    existing = next((item for item in api.pages(endpoint)
                     if _bot_record(item, "user") and (item.get("body") or "").startswith(COMMENT_MARKER)), None)
    if not verdict.transfers and existing is None:
        return
    previous = existing["body"] if existing else ""
    body = comment_body(verdict, previous)
    if body == previous:
        return
    if existing:
        comment_id = existing["id"]
        if type(comment_id) is not int or comment_id <= 0:
            raise GitHubError("GitHub did not return a valid comment ID.")
        result = api.request(f"{ref.endpoint}/issues/comments/{comment_id}", method="PATCH", data={"body": body})
    else:
        result = api.request(endpoint, method="POST", data={"body": body})
    if not result or not _bot_record(result, "user") or result.get("body") != body:
        raise GitHubError("GitHub did not confirm the FourEyes PR comment.")


def _status(api: GitHub, ref: PullRef, trees: PullTrees, state: str, description: str) -> None:
    combined = api.request(f"{ref.endpoint}/commits/{trees.merge}/status?per_page=100")
    latest = next((entry for entry in combined["statuses"] if entry.get("context") == CONTEXT), {})
    if (_bot_record(latest, "creator") and latest.get("state") == state
            and latest.get("description") == description and latest.get("target_url") == ref.url):
        return
    api.request(f"{ref.endpoint}/statuses/{trees.merge}", method="POST", data={
        "context": CONTEXT, "state": state, "description": description, "target_url": ref.url,
    })


def _check_current(api: GitHub, ref: PullRef, trees: PullTrees, *, labeled: bool) -> None:
    current = api.request(ref.pull)
    if (current.get("state") != "open" or PullTrees.from_pull(current) != trees
            or has_bypass_label(current) != labeled):
        raise GitHubError("The pull request changed during evaluation. Recheck the current revision.")


def _check_unique_merge(api: GitHub, ref: PullRef, trees: PullTrees) -> None:
    # A commit status is shared by every PR with the same test merge SHA.
    # Refuse ambiguous results if GitHub reuses the same base/head pair.
    peers = api.pages(f"{ref.endpoint}/pulls?state=open")
    if any(item.get("number") != ref.number and
           (item.get("merge_commit_sha") == trees.merge or
            (item["base"]["sha"], item["head"]["sha"]) == (trees.base, trees.head))
           for item in peers):
        raise GitHubError("Another open PR shares this test merge. Close the duplicate before approving.")


def publish(api: GitHub, ref: PullRef, members: GitHub | None = None) -> Verdict:
    pull, trees = open_pull(api, ref)
    try:
        labeled = has_bypass_label(pull)
        _check_unique_merge(api, ref, trees)
        verdict = audit_pull(api, ref, pull, trees, members)
        _check_current(api, ref, trees, labeled=labeled)
        # The admin receipt must be on the PR before a bypass can be green.
        _comment(api, ref, verdict)
        _check_current(api, ref, trees, labeled=labeled)
        _status(api, ref, trees, "success" if verdict.passed else "failure", _DESCRIPTIONS[verdict.status])
    except (OSError, ValueError, KeyError, TypeError):
        current = api.request(ref.pull)
        if current.get("state") == "open" and PullTrees.from_pull(current) == trees:
            _status(api, ref, trees, "error", "FourEyes could not verify or publish the verdict")
        raise
    return verdict


def targets(api: GitHub, repo: str, event: str, data: dict) -> list[PullRef]:
    if event == "pull_request_target":
        return [PullRef(repo, data["number"])]
    if event == "issue_comment":
        issue = data["issue"]
        command = (data["comment"].get("body") or "").strip()
        if (issue.get("pull_request") and issue.get("state") == "open"
                and (command == "/foureyes recheck" or command.startswith("/foureyes delegator "))):
            return [PullRef(repo, issue["number"])]
        return []
    if event == "workflow_run":
        run = data["workflow_run"]
        if run.get("path") != REVIEW_SIGNAL or run.get("event") != "pull_request_review":
            return []
    elif event not in {"push", "schedule", "workflow_dispatch"}:
        raise GitHubError("FourEyes must run in a trusted base-repository workflow.")
    return [PullRef(repo, item["number"]) for item in api.pages(f"/repos/{repo}/pulls?state=open")]


def main() -> int:
    try:
        repo = os.environ["GITHUB_REPOSITORY"]
        if not REPOSITORY.fullmatch(repo):
            raise GitHubError("Invalid GitHub Actions repository.")
        event = os.environ["GITHUB_EVENT_NAME"]
        data = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        token = os.environ.get("FOUREYES_GITHUB_TOKEN")
        if not token:
            raise GitHubError("A GitHub Actions token is required to publish a verdict.")
        api = GitHub(token)
        members_token = os.environ.get("FOUREYES_MEMBERS_TOKEN")
        members = GitHub(members_token) if members_token else None
        prs = targets(api, repo, event, data)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"FourEyes: {cell(str(error))}")
        return 2

    exit_code = 0
    for ref in prs:
        try:
            verdict = publish(api, ref, members)
            print(f"PR #{ref.number}")
            for line in decision_lines(verdict, compact=True):
                print(line)
            exit_code = max(exit_code, int(not verdict.passed))
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"FourEyes PR #{ref.number}: {cell(str(error))}")
            exit_code = 2
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
