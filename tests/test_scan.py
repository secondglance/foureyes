import json
import subprocess
import sys
from pathlib import Path

import pytest


def git(repo: Path, *args: str) -> str:
    command = ["git", "-C", str(repo), "-c", "user.name=Tester", "-c", "user.email=test@example.com", *args]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def write(repo: Path, path: str, content: str) -> None:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content, encoding="utf-8")


def commit(repo: Path) -> str:
    git(repo, "add", "--all")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "fixture")
    return git(repo, "rev-parse", "HEAD")


def scan(repo: Path, *args: str) -> dict:
    command = [sys.executable, "-m", "foureyes", "scan", str(repo), "--json", *args]
    return json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "--quiet")
    return tmp_path


def test_inventory_detects_control_paths_and_literal_script_references(repo):
    files = {
        "docs/workflows.md": "Mentions GitHub workflows and AGENTS.md.",
        "nested/AGENTS.md": "",
        "nested/CLAUDE.md": "",
        ".github/workflows/build.yml": "name: build\n",
        ".mcp.json": "{}",
        ".codex/config.toml": "[mcp_servers.tools]\n",
        ".devcontainer/devcontainer.json": "{}",
        ".codespaces/config.json": "{}",
        ".githooks/pre-commit": "",
        ".npmrc": "",
        "packages/plain/package.json": '{"scripts": {"test": "postinstall"}}',
        "packages/lib/package.json": '{"scripts": {"postinstall": "node setup.js"}}',
        "packages/lib/setup.js": "",
        ".pre-commit-config.yaml": (
            'repos:\n- repo: local\n  hooks:\n  - entry: python "scripts/local hook.py"\n'
            '  - entry: sh ../../outside.sh\n'
            '- repo: https://example.com/elsewhere\n  hooks:\n  - entry: python scripts/other.py\n'
        ),
        "scripts/local hook.py": "",
        "scripts/other.py": "",
        "CODEOWNERS": "/.pre-commit-config.yaml @acme/security\n/scripts/ @acme/dev\n",
    }
    for path, content in files.items():
        write(repo, path, content)
    commit(repo)
    write(repo, "untracked/AGENTS.md", "")
    findings = {item["path"]: item for item in scan(repo)["findings"]}

    assert set(findings) == files.keys() - {"docs/workflows.md", "packages/plain/package.json", "scripts/other.py"}
    assert findings["scripts/local hook.py"]["references"] == [{
        "source": ".pre-commit-config.yaml",
        "rule_id": "pre-commit",
        "source_owners": ["@acme/security"],
        "additional_target_owners": ["@acme/dev"],
        "gap": "additional-target-owners",
    }]


def test_compare_keeps_renamed_workflow_and_reports_untouched_targets(repo):
    write(repo, "CODEOWNERS", "* @ignored\n")
    write(repo, ".github/CODEOWNERS", "* @default\n/.github/workflows/ @old\n/.pre-commit-config.yaml @security\n")
    write(repo, ".github/workflows/build.yml", "name: build\n")
    write(repo, ".github/workflows/test.yml", "name: test\n")
    write(repo, "docs/example.md", "workflows and hooks\n")
    write(repo, ".pre-commit-config.yaml", "repos:\n- repo: local\n  hooks:\n  - entry: sh script.sh\n")
    write(repo, "script.sh", "#!/bin/sh\n")
    base = commit(repo)
    git(repo, "mv", ".github/workflows/build.yml", "docs/old build.yml")
    write(repo, ".github/CODEOWNERS", "* @default\n/.github/workflows/ @new\n/.pre-commit-config.yaml @default\n")
    head = commit(repo)
    report = scan(repo, "--base", base, "--head", head)
    findings = {item["before_path"]: item for item in report["findings"]}

    assert report["before_codeowners"] == ".github/CODEOWNERS"
    assert "docs/example.md" not in findings
    renamed = findings[".github/workflows/build.yml"]
    assert renamed["after_path"] == "docs/old build.yml"
    assert renamed["before_rules"][0]["rule_id"] == "github-workflow"
    assert renamed["after_rules"] == []
    assert findings[".github/workflows/test.yml"]["owners_removed"] == ["@old"]
    assert findings[".github/workflows/test.yml"]["owners_added"] == ["@new"]
    assert findings["script.sh"]["before_references"][0]["gap"] == "additional-target-owners"
    assert findings["script.sh"]["after_references"][0]["gap"] is None


def test_compare_uses_base_policy_and_renders_content_matches(repo):
    write(repo, ".foureyes.toml", """
schema_version = 1
disable_rules = ["github-workflow"]
[[rules]]
id = "local"
category = "ci"
impact = "Local CI controls job routing."
match = [{kind = "content", glob = "tasks/*.cfg", marker = "run=yes"}]
""".lstrip())
    write(repo, ".github/workflows/ci.yml", "name: CI\n")
    write(repo, "tasks/first.cfg", "run=yes\n")
    write(repo, "tasks/second.cfg", "run=no\n")
    base = commit(repo)
    write(repo, ".foureyes.toml", "schema_version = 1\ndisable_rules = ['unknown']\n")
    write(repo, "tasks/first.cfg", "run=no\n")
    commit(repo)

    report = scan(repo, "--base", base)
    findings = {item["before_path"]: item for item in report["findings"]}
    assert set(findings) == {".foureyes.toml", "tasks/first.cfg"}
    assert findings["tasks/first.cfg"]["before_rules"][0]["rule_id"] == "local"
    assert findings["tasks/first.cfg"]["after_rules"] == []
    result = subprocess.run(
        [sys.executable, "-m", "foureyes", "scan", str(repo), "--json"], capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "Unknown rule IDs" in json.loads(result.stdout)["error"]


def test_codeowners_pattern_precedence_case_and_empty_owner_rules(repo):
    write(repo, "CODEOWNERS", (
        "* @default\n"
        "tooling/ @team\n"
        "/work/* @direct\n"
        "/work/.githooks/\n"
        "/with\\ space/ @spaces # a comment\n"
        "!AGENTS.md @invalid\n"
    ))
    for path in ("AGENTS.md", "nested/tooling/AGENTS.md", "another/Tooling/AGENTS.md", "work/AGENTS.md",
                 "work/.githooks/pre-commit", "work/nested/AGENTS.md", "with space/AGENTS.md"):
        write(repo, path, "")
    commit(repo)
    report = scan(repo)
    owners = {item["path"]: item["owners"] for item in report["findings"]}

    assert owners["AGENTS.md"] == ["@default"]
    assert owners["nested/tooling/AGENTS.md"] == ["@team"]
    assert owners["another/Tooling/AGENTS.md"] == ["@default"]
    assert owners["work/AGENTS.md"] == ["@direct"]
    assert owners["work/.githooks/pre-commit"] == []
    assert owners["work/nested/AGENTS.md"] == ["@default"]
    assert owners["with space/AGENTS.md"] == ["@spaces"]
    assert "CODEOWNERS:6" in report["warnings"][0]["message"]
