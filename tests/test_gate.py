from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from foureyes import action, cli, gate, github
from foureyes.delta import Transfer
from foureyes.report import COMMENT_MARKER, verdict_lines


REF = github.PullRef("secondglance/example", 42)
TREES = github.PullTrees("a" * 40, "b" * 40, "c" * 40)
TIME = "2026-12-07T15:00:00Z"
CHANGE = Transfer(("@owner",), ("@new-owner",), (".github/workflows/ci.yml",))
BOT = {"login": "github-actions[bot]", "type": "Bot"}


def user(login):
    return {"login": login, "type": "User"}


def review(login, state="APPROVED", head=TREES.head):
    return {"user": user(login), "state": state, "commit_id": head}


class FakeGitHub:
    token = "fake"

    def __init__(self):
        self.pull = {
            "state": "open", "mergeable": True, "user": user("author"), "commits": 1, "labels": [],
            "base": {"sha": TREES.base, "ref": "main"}, "head": {"sha": TREES.head},
            "merge_commit_sha": TREES.merge,
        }
        self.commits = [{"commit": {"message": "Update CODEOWNERS"}}]
        self.reviews = []
        self.comments = []
        self.timeline = []
        self.writes = []
        self.statuses = []
        self.roles = {"admin": "admin", "owner": "write", "author": "write", "maintainer": "maintain"}
        self.team = None
        self.peers = []
        self.deny_comment = False

    def pages(self, endpoint):
        if endpoint.startswith(f"{REF.endpoint}/pulls?state=open"):
            return deepcopy(self.peers)
        return deepcopy({
            f"{REF.pull}/commits": self.commits,
            f"{REF.pull}/reviews": self.reviews,
            f"{REF.issue}/comments": self.comments,
            f"{REF.issue}/timeline": self.timeline,
        }[endpoint])

    def optional(self, endpoint, **kwargs):
        if endpoint.startswith(f"{REF.endpoint}/collaborators/"):
            login = endpoint.split("/")[-2]
            if login in self.roles:
                return {"permission": self.roles[login], "user": user(login)}
        if endpoint.startswith("/users/"):
            return user(endpoint.rsplit("/", 1)[-1])
        return (self.team or {}).get(endpoint)

    def request(self, endpoint, *, method="GET", data=None):
        if method == "GET":
            if endpoint == REF.pull:
                return deepcopy(self.pull)
            assert endpoint == f"{REF.endpoint}/commits/{TREES.merge}/status?per_page=100"
            return {"statuses": deepcopy(self.statuses)}
        self.writes.append((method, endpoint, data))
        if endpoint == f"{REF.endpoint}/statuses/{TREES.merge}":
            assert method == "POST"
            self.statuses.insert(0, {**data, "creator": BOT})
            return self.statuses[0]
        if self.deny_comment:
            raise github.GitHubError("GitHub refused the comment.")
        if method == "POST":
            assert endpoint == f"{REF.issue}/comments"
            item = {**data, "user": BOT, "id": 77}
            self.comments.append(item)
            return item
        assert method == "PATCH" and endpoint == f"{REF.endpoint}/issues/comments/77"
        item = next(comment for comment in self.comments if comment["id"] == 77)
        item.update(data)
        return item

    def attest(self, delegator="owner"):
        self.comments.append({"id": 12, "user": user("admin"), "created_at": TIME, "updated_at": TIME,
                              "body": f"/foureyes delegator @{delegator} {TREES.head}"})

    def label(self, actor="admin"):
        label = {"name": gate.BYPASS_LABEL}
        self.pull["labels"] = [label]
        self.timeline.append({"id": 101, "event": "labeled", "label": label, "actor": user(actor), "created_at": TIME})


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(gate, "collect_delta", lambda *_: (".github/CODEOWNERS", [CHANGE]))
    return FakeGitHub()


def test_author_and_unrelated_approvals_fail_then_base_owner_passes(api):
    api.reviews = [review("author")]
    assert action.publish(api, REF).status == "blocked"
    api.reviews.append(review("maintainer"))
    assert action.publish(api, REF).status == "blocked"
    api.reviews.append(review("owner"))
    verdict = action.publish(api, REF)
    assert verdict.status == "passed"
    assert verdict.qualifying == ("owner",)
    assert api.statuses[0]["state"] == "success"
    assert len(api.comments) == 1
    assert api.comments[0]["id"] == 77
    assert "Owners gained: &#64;new-owner." in api.comments[0]["body"]
    assert "Qualifying base owners: owner." in api.comments[0]["body"]


def test_author_cannot_approve_even_when_the_author_is_the_base_owner(api):
    api.pull["user"] = user("owner")
    api.reviews = [review("owner")]
    assert action.publish(api, REF).status == "blocked"


def test_admin_identifies_delegator_and_the_delegator_cannot_approve(api):
    api.commits[0]["commit"]["message"] += "\n\nCo-authored-by: Claude <bot@example.com>"
    api.attest()
    api.reviews = [review("owner")]
    verdict = action.publish(api, REF)
    assert verdict.status == "blocked"
    assert verdict.attribution == gate.Attribution("author", ("claude",), "owner", True)
    assert verdict.approvals == ("owner",)
    assert verdict.qualifying == ()


def test_unverified_delegator_is_unknown_and_cannot_be_inferred_from_a_trailer(api):
    api.commits[0]["commit"]["message"] += "\n\nGenerated-by: Example Agent\nDelegated-by: maintainer"
    api.reviews = [review("owner")]
    api.attest("maintainer")
    api.comments[0]["updated_at"] = "2026-12-07T15:01:00Z"
    verdict = action.publish(api, REF)
    assert verdict.status == "blocked"
    assert verdict.attribution.delegator is None
    assert "Delegator: unknown." in verdict_lines(verdict)
    assert any("Delegator unknown" in item for item in verdict.missing)


def test_bot_author_and_missing_commit_data_never_infer_a_delegator(api):
    api.pull["user"] = {"login": "copilot-swe-agent[bot]", "type": "Bot"}
    api.pull["commits"] = 2
    api.attest()
    verdict = action.publish(api, REF)
    assert verdict.status == "blocked"
    assert verdict.attribution == gate.Attribution("copilot-swe-agent[bot]", ("copilot-swe-agent[bot]",), None, True)


def test_old_head_dismissed_and_bot_reviews_do_not_count():
    reviews = [
        review("stale", head=TREES.base), review("dismissed"), review("dismissed", "DISMISSED"),
        review("changed"), review("changed", "CHANGES_REQUESTED"),
        review("owner"), review("owner", "COMMENTED"),
        {**review("bot"), "user": {"login": "other[bot]", "type": "Bot"}},
    ]
    assert gate.current_approvals(reviews, TREES.head) == ("owner",)


def test_gate_uses_pr_head_when_the_first_review_is_on_an_old_commit(api):
    api.reviews = [review("owner", head=TREES.base)]
    stale = action.publish(api, REF)
    assert stale.status == "blocked"
    assert stale.approvals == ()
    assert api.statuses[0]["state"] == "failure"

    api.reviews.append(review("owner"))
    current = action.publish(api, REF)
    assert current.status == "passed"
    assert current.qualifying == ("owner",)
    assert api.statuses[0]["state"] == "success"


def test_payload_only_with_no_codeowners_skips_attribution_and_comment(api, monkeypatch):
    monkeypatch.setattr(gate, "collect_delta", lambda *_: (None, []))
    api.commits = None
    verdict = action.publish(api, REF)
    assert verdict.status == "no authority change"
    assert verdict.attribution is None
    assert "Base CODEOWNERS: none. The base branch declares no code owners." in verdict_lines(verdict)
    assert api.comments == []
    assert api.statuses[0]["state"] == "success"


@pytest.mark.parametrize("source,groups", [
    (None, [Transfer((), ("@owner",), ("README.md",))]),
    ("CODEOWNERS", [CHANGE, Transfer((), ("@owner",), ("README.md",))]),
    ("CODEOWNERS", [CHANGE, Transfer(("@other",), ("@owner",), ("README.md",))]),
])
def test_authority_requires_independent_coverage_for_every_group(api, monkeypatch, source, groups):
    monkeypatch.setattr(gate, "collect_delta", lambda *_: (source, groups))
    api.reviews = [review("owner")]
    verdict = action.publish(api, REF)
    assert verdict.status == "blocked"
    assert len(verdict.missing) == 1
    if not groups[-1].before:
        assert "Approvals alone cannot pass." in verdict.missing[0]


def test_admin_bypass_posts_receipt_before_success_and_keeps_it_after_removal(api):
    api.label()
    api.comments.append({"id": 8, "user": user("author"), "body": COMMENT_MARKER + "\nForged result"})
    verdict = action.publish(api, REF)
    assert verdict.status == "bypassed"
    assert api.writes[0][1] == f"{REF.issue}/comments"
    assert api.writes[1][1] == f"{REF.endpoint}/statuses/{TREES.merge}"
    assert api.statuses[0]["state"] == "success"
    receipt = f"Bypass label applied by admin at {TIME} (label event 101)."
    assert receipt in api.comments[-1]["body"]
    action.publish(api, REF)
    assert len(api.writes) == 2
    api.pull["labels"] = []
    assert action.publish(api, REF).status == "blocked"
    assert len(api.comments) == 2
    assert api.comments[-1]["body"].count(receipt) == 1
    assert api.statuses[0]["state"] == "failure"


def test_nonadmin_label_and_failed_receipt_never_publish_bypass_success(api):
    api.label("maintainer")
    assert action.publish(api, REF).status == "blocked"
    assert "Bypass history" not in api.comments[-1]["body"]
    api.label()
    api.deny_comment = True
    with pytest.raises(github.GitHubError, match="refused the comment"):
        action.publish(api, REF)
    assert api.statuses[0]["state"] == "error"
    assert all(item["state"] != "success" for item in api.statuses)


def test_team_approval_requires_visible_team_explicit_write_and_active_membership(api, monkeypatch):
    change = Transfer(("@secondglance/platform",), ("@new-owner",), ("src/main.py",))
    monkeypatch.setattr(gate, "collect_delta", lambda *_: ("CODEOWNERS", [change]))
    api.reviews = [review("owner")]
    team = "/orgs/secondglance/teams/platform"
    api.team = {team: {"privacy": "closed"},
                f"{team}/repos/{REF.repo}": {"permissions": {"push": True}}}
    assert action.publish(api, REF).status == "blocked"
    api.team[f"{team}/memberships/owner"] = {"state": "active"}
    assert action.publish(api, REF).qualifying == ("owner",)


def test_cli_reports_same_verdict_without_writes(api, monkeypatch, capsys):
    monkeypatch.setattr(cli, "GitHub", lambda token: api)
    monkeypatch.setattr(cli.sys, "argv", ["foureyes", "audit", REF.url])
    for reviews, code, status in [([], 1, "blocked"), ([review("owner")], 0, "passed")]:
        api.reviews = reviews
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == code
        assert f"FourEyes gate: {status}." in capsys.readouterr().out
    assert api.writes == []


def test_gate_ignores_forged_relay_data_and_does_not_allow_review_event_to_write(api):
    relay = {"workflow_run": {"path": action.REVIEW_SIGNAL, "event": "pull_request_review",
                              "pull_requests": [{"number": 123}]}}
    api.peers = [{"number": REF.number}]
    assert action.targets(api, REF.repo, "workflow_run", relay) == [REF]
    relay["workflow_run"]["path"] = ".github/workflows/other.yml"
    assert action.targets(api, REF.repo, "workflow_run", relay) == []
    with pytest.raises(github.GitHubError, match="trusted"):
        action.targets(api, REF.repo, "pull_request_review", {})


def test_action_blocks_shared_test_merge_status_across_pull_requests(api):
    api.reviews = [review("owner")]
    api.peers = [{"number": REF.number + 1, "merge_commit_sha": TREES.merge,
                  "base": {"ref": "release", "sha": TREES.base}, "head": {"sha": TREES.head}}]
    with pytest.raises(github.GitHubError, match="Another open PR"):
        action.publish(api, REF)
    assert api.statuses[0]["state"] == "error"


def test_composite_action_and_documented_workflows_match():
    root = Path(__file__).resolve().parents[1]
    composite = yaml.safe_load((root / "action.yml").read_text(encoding="utf-8"))
    assert composite["runs"]["using"] == "composite"
    assert all("checkout" not in step.get("uses", "") for step in composite["runs"]["steps"])
    readme = (root / "README.md").read_text(encoding="utf-8")
    workflows = [yaml.load(block.split("```", 1)[0], Loader=yaml.BaseLoader)
                 for block in readme.split("```yaml\n")[1:]]
    gate_workflow, signal = (workflow for workflow in workflows if isinstance(workflow, dict) and "on" in workflow)
    assert gate_workflow["on"]["workflow_run"]["workflows"] == [signal["name"]]
    assert signal["on"]["pull_request_review"]["types"] == ["submitted", "dismissed"]
    assert signal["permissions"] == {}
