"""Resolve GitHub evidence and apply independent base-owner approval rules."""

import re
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

from .codeowners import owner_kind
from .delta import Transfer
from .github import LOGIN, GitHub, GitHubError, PullRef, PullTrees, collect_delta


BYPASS_LABEL = "foureyes:bypass"
_AGENTS = {
    "claude", "claude code", "claude-code", "claude[bot]", "codex", "codex[bot]",
    "copilot", "copilot[bot]", "copilot-swe-agent[bot]", "github-copilot[bot]",
    "cursor", "cursor[bot]", "devin", "devin-ai-integration[bot]",
    "gemini", "gemini-code-assist[bot]", "openai-codex[bot]",
}
_TRAILER = re.compile(r"([A-Za-z0-9-]+):[ \t]*(.*)")
_DELEGATOR = re.compile(r"/foureyes delegator @([A-Za-z0-9][A-Za-z0-9_-]*) ([a-f0-9]{40})")
_COAUTHOR = re.compile(r"(?P<name>.*?)\s*<(?P<email>[^<>]+)>")
_WRITE = {"admin", "write", "maintain"}
_REVIEW_STATES = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}


def _login(user: dict | None) -> str | None:
    login = (user or {}).get("login")
    return login.lower() if isinstance(login, str) and LOGIN.fullmatch(login) else None


def _agent(user: dict | None) -> bool:
    login = _login(user)
    return bool(login and (user.get("type") == "Bot" or login.endswith("[bot]") or login in _AGENTS))


def _human(user: dict | None) -> bool:
    return bool(user and user.get("type") == "User" and _login(user) and not _agent(user))


def _trailers(message: str) -> dict[str, list[str]]:
    """Only the trailing metadata paragraph can contain attribution claims."""
    last = re.split(r"\n[ \t]*\n", message.replace("\r\n", "\n").rstrip())[-1]
    if "\n" not in message.rstrip():
        return {}
    trailers: dict[str, list[str]] = {}
    key = None
    for line in last.splitlines():
        match = _TRAILER.fullmatch(line)
        if match:
            key = match[1].lower()
            trailers.setdefault(key, []).append(match[2].strip())
        elif key and line.startswith((" ", "\t")):
            trailers[key][-1] += " " + line.strip()
        else:
            return {}
    return trailers


def _agent_coauthor(value: str) -> str | None:
    match = _COAUTHOR.fullmatch(value)
    if not match:
        return None
    name, email = match["name"].strip().lower(), match["email"].lower()
    mailbox, _, domain = email.rpartition("@")
    if domain == "users.noreply.github.com":
        mailbox = re.sub(r"^\d+\+", "", mailbox)
        if mailbox in _AGENTS or mailbox.endswith("[bot]"):
            return mailbox
    if name in _AGENTS or name.endswith("[bot]"):
        return name
    return None


@dataclass(frozen=True)
class Attribution:
    author: str | None
    agents: tuple[str, ...]
    delegator: str | None
    needs_delegator: bool


@dataclass(frozen=True)
class Bypass:
    actor: str
    time: str
    event_id: int


@dataclass(frozen=True)
class Verdict:
    status: str
    source: str | None
    transfers: tuple[Transfer, ...]
    attribution: Attribution | None = None
    approvals: tuple[str, ...] = ()
    qualifying: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    bypass: Bypass | None = None

    @property
    def passed(self) -> bool:
        return self.status != "blocked"


def attribute(pull: dict, commits: list, delegators: set[str]) -> Attribution:
    user = pull.get("user")
    agents = {_login(user)} if _agent(user) else set()
    unknown_author = not _human(user)
    evidence_incomplete = len(commits) != pull.get("commits")
    for commit in commits:
        for actor in (commit.get("author"), commit.get("committer")):
            if _agent(actor):
                agents.add(_login(actor))
        metadata = commit["commit"]
        for key in ("author", "committer"):
            identity = metadata.get(key) or {}
            candidate = _agent_coauthor(f'{identity.get("name", "")} <{identity.get("email", "")}>')
            if candidate:
                agents.add(candidate)
        trailers = _trailers(metadata["message"])
        for coauthor in trailers.get("co-authored-by", ()):
            if candidate := _agent_coauthor(coauthor):
                agents.add(candidate)
        for key in ("generated-by", "agent", "ai-agent", "assisted-by", "delegated-by"):
            if any(trailers.get(key, ())):
                # A commit trailer is evidence of agent involvement, not an
                # authenticated identity or evidence of who delegated the task.
                agents.add(f"{key} trailer")
    needs_delegator = bool(agents or unknown_author or delegators or evidence_incomplete)
    delegator = next(iter(delegators)) if len(delegators) == 1 and not evidence_incomplete else None
    return Attribution(_login(user), tuple(sorted(agents)), delegator, needs_delegator)


def current_approvals(reviews: list, head: str) -> tuple[str, ...]:
    latest = {}
    # GitHub returns reviews oldest first. Comments and pending reviews do
    # not supersede a review decision.
    for review in reviews:
        user = review.get("user")
        if _human(user) and review.get("state") in _REVIEW_STATES:
            latest[_login(user)] = review
    return tuple(sorted(login for login, review in latest.items()
                        if review["state"] == "APPROVED" and review.get("commit_id") == head))


class Permissions:
    def __init__(self, api: GitHub, ref: PullRef, members: GitHub | None = None):
        self.api = api
        self.ref = ref
        self.members = members or api

    @lru_cache(maxsize=128)
    def permission(self, login: str) -> str | None:
        access = self.api.optional(f"{self.ref.endpoint}/collaborators/{login}/permission")
        return access.get("permission") if access and _login(access.get("user")) == login else None

    @lru_cache(maxsize=128)
    def team_access(self, org: str, slug: str) -> bool:
        if org != self.ref.repo.split("/", 1)[0].lower():
            return False
        endpoint = f"/orgs/{org}/teams/{slug}"
        team = self.members.optional(endpoint)
        if not team or team.get("privacy") != "closed":
            return False
        access = self.members.optional(
            f"{endpoint}/repos/{self.ref.repo}", accept="application/vnd.github.v3.repository+json",
        )
        permissions = (access or {}).get("permissions", {})
        return any(permissions.get(role) is True for role in ("admin", "maintain", "push"))

    @lru_cache(maxsize=128)
    def holds(self, reviewer: str, owner: str) -> bool:
        kind = owner_kind(owner)
        if kind == "user":
            return reviewer == owner[1:] and self.permission(reviewer) in _WRITE
        if kind == "team":
            org, slug = owner[1:].split("/", 1)
            if not self.team_access(org, slug) or self.permission(reviewer) not in _WRITE:
                return False
            membership = self.members.optional(f"/orgs/{org}/teams/{slug}/memberships/{reviewer}")
            return bool(membership and membership.get("state") == "active")
        if kind == "email":
            profile = self.api.optional(f"/users/{reviewer}")
            email = (profile or {}).get("email")
            return (isinstance(email, str) and email.lower() == owner
                    and _login(profile) == reviewer and self.permission(reviewer) in _WRITE)
        return False


def _delegators(comments: list, head: str, access: Permissions) -> set[str]:
    result = set()
    for comment in comments:
        user = comment.get("user")
        match = _DELEGATOR.fullmatch((comment.get("body") or "").strip())
        if (match and match[2] == head and comment.get("created_at")
                and comment["created_at"] == comment.get("updated_at")
                and _human(user) and access.permission(_login(user)) == "admin"):
            declared = access.api.optional(f"/users/{match[1]}")
            if _human(declared) and _login(declared) == match[1].lower():
                result.add(_login(declared))
    return result


def has_bypass_label(pull: dict) -> bool:
    return any(label.get("name", "").lower() == BYPASS_LABEL for label in pull.get("labels", ()))


def bypass_evidence(events: list, permissions: Permissions) -> Bypass | None:
    for event in reversed(events):
        if (event.get("event") not in {"labeled", "unlabeled"}
                or (event.get("label") or {}).get("name", "").lower() != BYPASS_LABEL):
            continue
        actor = event.get("actor")
        if event["event"] != "labeled" or not _human(actor) or permissions.permission(_login(actor)) != "admin":
            return None
        event_id, timestamp = event.get("id"), event.get("created_at", "")
        if type(event_id) is not int or event_id <= 0:
            return None
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", timestamp):
                return None
            datetime.fromisoformat(timestamp[:-1] + "+00:00")
        except (TypeError, ValueError):
            return None
        return Bypass(_login(actor), timestamp, event_id)
    return None


def evaluate(source: str | None, transfers: list[Transfer], attribution: Attribution, approvals: tuple[str, ...],
             access: Permissions, bypass: Bypass | None = None) -> Verdict:
    groups = tuple(transfers)
    if not groups:
        return Verdict("no authority change", source, ())
    if bypass:
        return Verdict("bypassed", source, groups, attribution, approvals, bypass=bypass)

    missing = []
    qualifying = set()
    if attribution.author is None:
        missing.append("The PR author could not be verified. Approvals cannot pass the gate.")
    if attribution.needs_delegator and attribution.delegator is None:
        missing.append("Delegator unknown. Approvals cannot pass until delegation is verified.")
    eligible = set(approvals) - {attribution.author, attribution.delegator, *attribution.agents}
    for group in groups:
        if not group.before:
            missing.append(f"{len(group.paths)} affected path(s) have no base owner. Approvals alone cannot pass.")
            continue
        holders = {reviewer for reviewer in eligible if any(access.holds(reviewer, owner) for owner in group.before)}
        if holders:
            qualifying.update(holders)
        else:
            missing.append(
                f"{len(group.paths)} affected path(s) need independent approval on the current head "
                f"from a verified base owner in {', '.join(group.before)}."
            )
    return Verdict("blocked" if missing else "passed", source, groups, attribution, approvals,
                   tuple(sorted(qualifying)), tuple(missing))


def audit_pull(api: GitHub, ref: PullRef, pull: dict, trees: PullTrees, members: GitHub | None = None) -> Verdict:
    if pull.get("state") != "open":
        raise GitHubError("Expected an open pull request.")
    source, transfers = collect_delta(ref, trees, api.token)
    if not transfers:
        return Verdict("no authority change", source, ())

    events = []
    if has_bypass_label(pull):
        events = api.pages(f"{ref.issue}/timeline")
    access = Permissions(api, ref, members)
    bypass = bypass_evidence(events, access)
    commits = api.pages(f"{ref.pull}/commits")
    comments = api.pages(f"{ref.issue}/comments")
    authorship = attribute(pull, commits, _delegators(comments, trees.head, access))
    approvals = current_approvals(api.pages(f"{ref.pull}/reviews"), trees.head)
    return evaluate(source, transfers, authorship, approvals, access, bypass)
