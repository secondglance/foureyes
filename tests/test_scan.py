import json
import subprocess
import sys
from pathlib import Path

import pytest

from foureyes.codeowners import parse


def git(repo: Path, *args: str) -> str:
    command = ["git", "-C", str(repo), "-c", "user.name=Tester", "-c", "user.email=test@example.com", *args]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def commit(repo: Path, files: dict[str, str]) -> str:
    for path, contents in files.items():
        file = repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(contents, encoding="utf-8", newline="")
    git(repo, "add", "--all")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "fixture")
    return git(repo, "rev-parse", "HEAD")


def scan(repo: Path, *args: str, json_output: bool = True):
    command = [sys.executable, "-m", "foureyes", "scan", str(repo), *args]
    if json_output:
        command.append("--json")
    return subprocess.run(command, capture_output=True, text=True, check=False)


def report(repo: Path, *args: str) -> dict:
    result = scan(repo, *args)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def diff(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "foureyes", "diff", "--repo", str(repo), *args]
    return subprocess.run(command, capture_output=True, text=True, check=False)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "--quiet")
    return tmp_path


def test_last_match_and_ownerless_path(repo):
    files = {
        ".github/CODEOWNERS": (
            "# Owners\n\n"
            "/ci/ @org/platform\n"
            "/ci/ @org/second\n"
            "/absent/ @nobody\n"
            "/.github/CODEOWNERS @owner # explanation\n"
            "/ci/internal/\n"
            "*.md docs@example.com\n"
        ),
        "ci/build.yml": "",
        "ci/internal/lint.yml": "",
        "docs/guide.md": "This guide mentions CODEOWNERS.",
        "payload.py": "",
    }
    before = commit(repo, files)
    commit(repo, {".github/CODEOWNERS": files[".github/CODEOWNERS"] + "/ci/ @replacement\n"})
    base, head = report(repo, "--ref", before), report(repo)
    base_paths = {item["path"]: item for item in base["paths"]}
    head_paths = {item["path"]: item for item in head["paths"]}

    assert base["counts"] == {"total": 5, "owned": 3, "unowned": 2, "single_individual": 2, "team_owned": 1}
    assert base_paths["ci/build.yml"]["owners"] == ["@org/second"]
    assert base_paths["ci/internal/lint.yml"] == {"path": "ci/internal/lint.yml", "owners": [], "line": 7}
    assert set(base_paths) == files.keys()
    assert head_paths["ci/build.yml"]["owners"] == ["@replacement"]
    assert head_paths["ci/internal/lint.yml"]["owners"] == ["@replacement"]
    assert head["source"]["owners"] == ["@owner"]


def test_codeowners_search_order_and_fallback(repo):
    docs = commit(repo, {"docs/CODEOWNERS": "* @docs\n", "docs/note.md": "mentions CODEOWNERS\n"})
    root = commit(repo, {"CODEOWNERS": "* @root\n"})
    github = commit(repo, {".github/CODEOWNERS": "# Present but empty.\n"})
    docs_report = report(repo, "--ref", docs)
    assert docs_report["source"]["path"] == "docs/CODEOWNERS"
    assert all(item["owners"] == ["@docs"] for item in docs_report["paths"])
    root_report = report(repo, "--ref", root)
    assert root_report["source"]["path"] == "CODEOWNERS"
    assert all(item["owners"] == ["@root"] for item in root_report["paths"])
    all_sources = report(repo, "--ref", github)
    assert all_sources["source"]["path"] == ".github/CODEOWNERS"
    assert all_sources["counts"]["owned"] == 0
    assert {item["id"] for item in all_sources["diagnostics"]} == {"unowned-codeowners"}


def test_github_delta_cannot_be_hidden_by_a_repository_policy_override(repo):
    from foureyes.delta import compare_snapshots
    from foureyes.snapshot import Snapshot

    before = commit(repo, {".github/CODEOWNERS": "* @owner\n", "README.md": ""})
    after = commit(repo, {
        ".github/CODEOWNERS": "* @other\n",
        ".foureyes.toml": 'schema_version = 1\ndisable_rules = ["github-codeowners"]\n',
    })
    source, changes = compare_snapshots(Snapshot(repo, before), Snapshot(repo, after), github=True)
    assert source == ".github/CODEOWNERS"
    assert len(changes) == 1
    assert changes[0].before == ("@owner",)
    assert changes[0].after == ("@other",)
    assert "README.md" in changes[0].paths


def test_cli_keeps_ownerless_assignment_and_respects_slash_boundaries(repo):
    commit(repo, {
        "CODEOWNERS": (
            "* @fallback\r\n"
            "src/*.py @python\r\n"
            "/docs/ @docs\r\n"
            "/docs/private/ # Clear the earlier assignment.\r\n"
        ),
        "docs/topic/nested.md": "",
        "docs/private/secret.md": "",
        "example/docs/nested.md": "",
        "src/top.py": "",
        "src/sub/deeper.py": "",
    })
    result = report(repo)
    assignments = {item["path"]: (item["owners"], item["line"]) for item in result["paths"]}
    assert assignments == {
        "CODEOWNERS": (["@fallback"], 1),
        "docs/private/secret.md": ([], 4),
        "docs/topic/nested.md": (["@docs"], 3),
        "example/docs/nested.md": (["@fallback"], 1),
        "src/sub/deeper.py": (["@fallback"], 1),
        "src/top.py": (["@python"], 2),
    }
    assert not any(item["id"] == "invalid-rule" for item in result["diagnostics"])


def test_component_wildcards_and_escapes():
    rules = parse(
        br"/reports/**/run-*-?.log @logs" + b"\n"
        + br"/reports/literal\*-\?.log @literal" + b"\n"
        + br"/reports/[invalid].log @invalid" + b"\n"
    )
    expected = {
        "reports/run--1.log": ("@logs",),
        "reports/nested/run-snapshot-1.log": ("@logs",),
        "reports/nested/run-snapshot-12.log": (),
        "reports/run-snapshot-/.log": (),
        "reports/literal*-?.log": ("@literal",),
        "reports/literalX-1.log": (),
    }
    assert {path: match.owners for path, match in rules.authority_map(expected).items()} == expected
    assert [diagnostic.line for diagnostic in rules.diagnostics] == [3]


def test_no_authority_source(repo):
    commit(repo, {"docs/about.md": "Mentions CODEOWNERS", "examples/CODEOWNERS": "* @example\n"})
    result = report(repo)
    assert result["source"] is None
    assert result["counts"] == {"total": 2, "owned": 0, "unowned": 2, "single_individual": 0, "team_owned": 0}
    assert result["diagnostics"][0]["id"] == "missing-codeowners"
    assert "No CODEOWNERS file governs" in scan(repo, json_output=False).stdout


def test_pattern_matching_and_diagnostics():
    rules = parse(
        b"* @default\n"
        b"*.js @octocat @org/js\n"
        b"docs/* docs@example.com\n"
        b"/build/logs/ @logs\n"
        b"apps/ @apps\n"
        b"/apps/github\n"
        b"**/logs @other-logs\n"
        b"/root/**/ci?.yaml @org/ci\n"
        b"/deep/** @deep\n"
        b"with\\ space/file.txt @spaces\n"
        b"!apps/private @bad\n"
        b"\\#ignored @bad\n"
        b"/bad[1-5] @bad\n"
        b"/bad-name @owner @bad/name/extra\n"
    )
    expected = {
        "index.js": ("@octocat", "@org/js"),
        "lib/index.js": ("@octocat", "@org/js"),
        "docs/guide.md": ("docs@example.com",),
        "docs/nested/guide.md": ("@default",),
        "Docs/guide.md": ("@default",),
        "build/logs/daily/report.txt": ("@other-logs",),
        "libs/apps/config": ("@apps",),
        "apps/github/nested/path": (),
        "root/ci1.yaml": ("@org/ci",),
        "root/nested/a/ci2.yaml": ("@org/ci",),
        "deep": ("@default",),
        "deep/leaf": ("@deep",),
        "with space/file.txt": ("@spaces",),
        "bad-name": ("@default",),
    }
    assert {path: match.owners for path, match in rules.authority_map(expected).items()} == expected
    assert [diagnostic.line for diagnostic in rules.diagnostics] == [11, 12, 13, 14]


def test_path_list_from_subdirectory_and_custom_rule_set(repo):
    commit(repo, {
        ".foureyes.toml": """
schema_version = 1
disable_rules = ["github-codeowners", "root-codeowners", "docs-codeowners"]

[[rules]]
id = "local-codeowners"
category = "authority-source"
impact = "Authority source for this audit."
match = [{kind = "path", glob = "config/OWNERS"}]
""".lstrip(),
        "config/OWNERS": "* @org/team\n",
        "src/package.py": "",
        "README.md": "",
    })
    result = report(repo / "src", "--path", "README.md", "--path", "new.py", "--path", "README.md")
    assert result["source"]["path"] == "config/OWNERS"
    assert result["counts"]["team_owned"] == 2
    assert [item["path"] for item in result["paths"]] == ["README.md", "new.py"]
    assert report(repo / "src")["counts"]["total"] == 4
    assert scan(repo, "--path", "../escape").returncode == 2


def test_diff_reordered_rules_change_only_paths_with_a_new_winning_owner(repo):
    base = commit(repo, {
        "CODEOWNERS": "* @default\n/docs/ @org/docs\n",
        "docs/guide.md": "",
        "src/module.py": "",
    })
    commit(repo, {"CODEOWNERS": "/docs/ @org/docs\n* @default\n"})

    result = diff(repo, f"{base}..HEAD")

    assert result.returncode == 1
    assert result.stderr == ""
    assert result.stdout.splitlines() == [
        "FourEyes authority diff (CODEOWNERS only). Paths affected: 1.",
        "Owners gaining: 1. Owners losing: 1.",
        "Paths becoming unowned: 0. Paths becoming single-owner: 0.",
        "On 1 path, declared owners change from @org/docs to @default. Owners gained: @default. Owners lost: @org/docs.",
        "  docs/guide.md",
    ]


def test_diff_comment_only_change_reports_zero_transfers(repo):
    base = commit(repo, {"CODEOWNERS": "*.py @owner\n", "module.py": ""})
    commit(repo, {"CODEOWNERS": "# Review rules\n\n*.py @owner # Keep this team\n"})

    result = diff(repo, f"{base}..HEAD")

    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout.splitlines() == ["FourEyes authority diff (CODEOWNERS only). Authority transfers: 0."]


def test_diff_team_rename_groups_paths_by_their_owner_sets(repo):
    base = commit(repo, {
        ".github/CODEOWNERS": "/docs/ @org/old\n/build/ @org/build\n",
        "docs/one.txt": "",
        "docs/deep/two.txt": "",
        "build/run.sh": "",
    })
    commit(repo, {".github/CODEOWNERS": "/docs/ @org/new\n/build/ @org/build\n"})

    result = diff(repo, f"{base}..HEAD")

    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert len(lines) == 6
    assert lines[0].endswith("Paths affected: 2.")
    assert lines[1] == "Owners gaining: 1. Owners losing: 1."
    assert lines[3] == (
        "On 2 paths, declared owners change from @org/old to @org/new. "
        "Owners gained: @org/new. Owners lost: @org/old."
    )
    assert lines[4:] == ["  docs/deep/two.txt", "  docs/one.txt"]


def test_diff_appended_catch_all_counts_distinct_owners_and_new_single_owner_paths(repo):
    before = "/docs/ @docs\n/src/ @org/core @org/backend\n"
    base = commit(repo, {"CODEOWNERS": before, "docs/one.txt": "", "src/one.py": ""})
    commit(repo, {"CODEOWNERS": before + "* @owner\n"})

    result = diff(repo, f"{base}..HEAD")

    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert lines[:3] == [
        "FourEyes authority diff (CODEOWNERS only). Paths affected: 3.",
        "Owners gaining: 1. Owners losing: 3.",
        "Paths becoming unowned: 0. Paths becoming single-owner: 2.",
    ]
    assert [line.strip() for line in lines if line.startswith("  ")] == ["CODEOWNERS", "docs/one.txt", "src/one.py"]
    assert sum(line.endswith("@owner becomes the sole owner.") for line in lines) == 2


def test_diff_two_files_reports_only_paths_cleared_by_an_ownerless_rule(repo):
    commit(repo, {"src/internal/secret.py": "", "src/public.py": ""})
    first = repo / "base.CODEOWNERS"
    second = repo / "head.CODEOWNERS"
    first.write_text("/src/ @org/core\n", encoding="utf-8")
    second.write_text("/src/ @org/core\n/src/internal/\n", encoding="utf-8")

    result = diff(repo, str(first), str(second))

    assert result.returncode == 1
    assert result.stdout.splitlines() == [
        "FourEyes authority diff (CODEOWNERS only). Paths affected: 1.",
        "Owners gaining: 0. Owners losing: 1.",
        "Paths becoming unowned: 1. Paths becoming single-owner: 0.",
        "On 1 path, declared owners change from @org/core to (unowned). Owners lost: @org/core.",
        "  src/internal/secret.py",
    ]


def test_diff_path_additions_and_deletions_with_the_same_rules_are_not_transfers(repo):
    base = commit(repo, {"CODEOWNERS": "*.py @owner\n", "old.py": ""})
    (repo / "old.py").unlink()
    commit(repo, {"new.py": ""})

    result = diff(repo, f"{base}..HEAD")

    assert result.returncode == 0
    assert result.stdout.splitlines() == ["FourEyes authority diff (CODEOWNERS only). Authority transfers: 0."]


@pytest.mark.parametrize("args", [("HEAD...HEAD",), ("missing..HEAD",), ("missing-before", "missing-after")])
def test_diff_reports_input_errors_with_exit_two(repo, args):
    commit(repo, {"README.md": ""})
    result = diff(repo, *args)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "foureyes diff:" in result.stderr
