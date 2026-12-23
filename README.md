# FourEyes

[![CI](https://github.com/secondglance/foureyes/actions/workflows/ci.yml/badge.svg)](https://github.com/secondglance/foureyes/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/foureyes)](https://pypi.org/project/foureyes/)
[![M8ven Score](https://m8ven.ai/badge/mcp/secondglance-foureyes-faawnz?v=3ecc2ca5a1f98c08d544bb0f9c79183d)](https://m8ven.ai/mcp/secondglance-foureyes-faawnz?s=readme)

![Simulated pull request clears CI ownership. FourEyes shows who loses authority, blocks the PR, then passes when a current CI owner approves.](docs/approval-demo.gif)

FourEyes shows who gains and loses review authority when CODEOWNERS
changes. Its GitHub Action can require approval from the current owners.

## Install

Requires Python 3.10 or later and Git.

```sh
pip install foureyes
foureyes --version
```

For MCP Support:

```sh
pip install "foureyes[mcp]"
```

From a development checkout:


```sh
pip install ".[test]"
pytest
```

##  Example


Appending an ownerless line can remove a team's review authority:

```diff
 /.github/workflows/ @example/ci
+/.github/workflows/
```

FourEyes reports that `@example/ci` loses ownership of the tracked workflow
files. The gate requires approval from a verified base owner, such as an
independent member of `@example/ci`. The demo uses a simulated PR.

## Scan review authority

```sh
foureyes scan
foureyes scan --path .github/workflows/ci.yml
foureyes scan --ref main --json
```

The first command audits the committed tree at `HEAD`. It prints the total
number of paths, counts for owned and unowned paths, and counts for paths
with one individual owner or any team owner. It also shows whether the
active CODEOWNERS file itself has an owner. Use `--list` for every path,
`--path` for selected repo-relative paths, or `--json` for the full map.
Pass a repository directory to scan another checkout. Uncommitted files
are outside the audit. An explicit `--path` can be a path you plan to add.

For example, this CODEOWNERS file leaves `ci/experimental/test.yml`
unowned even though `ci/build.yml` is assigned to `@acme/platform`:

```text
/ci/ @acme/platform
/ci/experimental/
```

The last valid matching rule wins. A rule with no owners clears ownership.
A single `*` stays within a path segment. A leading slash anchors a pattern
at the repo root, so `/docs/` covers the root docs directory and its contents.
FourEyes checks `.github/CODEOWNERS`, `CODEOWNERS`, and
`docs/CODEOWNERS` in that order and uses the first one present. With
no source, it reports all paths as unowned. A JSON path entry identifies
the winning line when there is one, including a rule that clears ownership.

The scan covers CODEOWNERS only. It validates owner syntax locally.
GitHub checks whether a named user or team exists and can write, and
whether branch settings require their review. GitHub uses the base
branch's CODEOWNERS to route a pull request. FourEyes reads Git objects
locally and makes no LLM calls.

## Compare review authority

```sh
foureyes diff main..HEAD
foureyes diff base.CODEOWNERS proposed.CODEOWNERS
```

The first command compares the two exact Git refs and uses each ref's
active CODEOWNERS file. It checks every tracked path that exists in either
ref against both rule sets. Adding or deleting a file alone leaves the
rules for that path intact. The two-file form compares the named files
against the paths tracked at `HEAD`, so you can test a proposed rule edit
before committing it. Use `--repo` to select a different checkout.

The report starts with counts, then lists the paths that share each
ownership change. It shows the owners gained or lost, paths left unowned,
and paths that went from zero or several owners to exactly one. A team
counts as one declared owner. The comparison covers declared CODEOWNERS
assignments. GitHub still decides which accounts and teams can review.

`foureyes diff` exits 0 when ownership stays the same, 1 when at least
one path changes ownership, and 2 when it cannot compare the inputs.

For an on-demand pre-commit check, add this entry under `repos` in
`.pre-commit-config.yaml`. Replace `main..HEAD` with the committed
range to compare. Pin `rev` to a reviewed commit for regular use.

```yaml
- repo: https://github.com/secondglance/foureyes
  rev: main
  hooks:
    - id: foureyes-diff
      args: [main..HEAD]
```

Run `pre-commit run --hook-stage manual foureyes-diff` to check that
range before opening a PR.

## Gate changes to review authority on GitHub

FourEyes compares the base branch with the tree GitHub would merge. It reads
CODEOWNERS in GitHub's source order and uses the base map for approval.
Each changed ownership group needs a verified base owner to approve the
current PR head. The PR author, the recorded delegator, and bot or known
agent reviewers cannot supply that approval. Different base owners can cover
different groups. If a group has no base owners, approvals alone cannot pass.
A PR with zero authority changes gets a passing status without a new comment.

FourEyes reports GitHub account and commit trailer evidence of agent
involvement. Commit messages can name an agent, but they cannot prove who
delegated the work. A repository admin who can verify that identity can post
`/foureyes delegator @login HEAD_SHA` on the PR using its full current head
SHA. Use a new comment for each revision. FourEyes blocks on missing or
conflicting delegation evidence when delegation is indicated.

When approval is impossible, a repository admin can apply the
`foureyes:bypass` label. FourEyes reads the label event and verifies
the actor's admin access. It records the actor and UTC time in its PR
comment before posting a passing status. The record stays in that comment
after label removal. An active bypass applies to the whole PR until removed.

### Workflow example

Add these two workflows to the default branch. In this example it is
`main`. For ongoing use, pin the action to a reviewed commit SHA. While
the action repository is private, another repository needs access to use it.

`.github/workflows/foureyes.yml`

```yaml
name: FourEyes authority gate
on:
  pull_request_target:
    branches: [main]
    types: [opened, reopened, synchronize, edited, ready_for_review, labeled, unlabeled]
  workflow_run:
    workflows: [FourEyes review signal]
    types: [completed]
  issue_comment:
    types: [created, edited, deleted]
  push:
    branches: [main]
  schedule:
    - cron: "17,47 * * * *"
  workflow_dispatch:

permissions: {}
concurrency:
  group: foureyes-authority
  cancel-in-progress: false

jobs:
  authority:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
      statuses: write
    steps:
      - uses: secondglance/foureyes@main
        # Add the input below if team metadata is not visible to GITHUB_TOKEN.
        # with:
        #   members-token: ${{ secrets.FOUREYES_MEMBERS_TOKEN }}
```

`.github/workflows/foureyes-reviews.yml`

```yaml
name: FourEyes review signal
on:
  pull_request_review:
    types: [submitted, dismissed]
permissions: {}
jobs:
  signal:
    runs-on: ubuntu-latest
    steps:
      - run: 'true'
```

The review workflow signals that approvals changed. The gate reads the PR
and reviews again from GitHub. It reads Git trees without checkout and
executes only the installed action. Keep PR code, artifacts, and caches
out of the workflow that holds the write token. Fork settings can delay the
review signal. The scheduled run checks open PRs again, and
`/foureyes recheck` requests a refresh from the PR.

After the first successful run, require the **FourEyes / authority**
status from **GitHub Actions** in the target branch's protection rules
and require branches to be up to date. Keep status write access out of
workflows that execute PR code. FourEyes publishes on GitHub's test merge
commit to bind the status to the base and head. GitHub applies the merge
restriction. The example covers ordinary PRs into `main`. Merge queues
need separate support. See [GitHub's required status check
documentation](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks).

GitHub must confirm write access for each qualifying reviewer. A team
also needs explicit repository write access, visibility, and verified
membership. If the default token lacks team visibility, supply a read-only
token with access to the repository and organization members. For an email
owner, FourEyes can verify only a matching public profile email.
The gate uses GitHub's CODEOWNERS paths even when the local scan has custom
sources. It covers CODEOWNERS changes only. Reviews and label events are
processed asynchronously. GitHub's own review rules still apply.

### Audit a pull request without posting

```sh
foureyes audit https://github.com/OWNER/REPO/pull/123
```

The command reads GitHub and prints the verdict without updating a comment
or status. Set `FOUREYES_GITHUB_TOKEN` for private repositories or API
access, or use `GH_TOKEN` or `GITHUB_TOKEN`. Set `FOUREYES_MEMBERS_TOKEN`
when team data requires separate access. Exit codes are 0 for a passing
verdict, 1 for a blocked verdict, and 2 if the audit cannot run.

## Check a proposed change from an MCP client
 
Install the optional MCP dependency:

```sh
pip install "foureyes[mcp]"
```

Configure a local stdio server. Use the executable from the environment
where you installed FourEyes if it is outside your client's PATH.

```json
{
  "mcpServers": {
    "foureyes": {
      "command": "foureyes",
      "args": ["mcp", "/absolute/path/to/repo"]
    }
  }
}
```

- `scan` reports ownership counts, the active CODEOWNERS source, and up
  to five diagnostics.
- `check` takes proposed complete CODEOWNERS text as `codeowners`. It
  returns delta counts and up to five transfer groups, with up to five
  example paths per group. Pass `next_offset` back as `offset` for more
  groups.
- `explain` takes a repository-relative `path` and optional proposed
  `codeowners` text. It shows the winning rule line and owners before
  and after. Pass `next_owner_offset` back as `owner_offset` for more
  owners.

All three tools default to committed `HEAD`. Use `ref` to choose a
different commit or pin a follow-up request to the returned commit SHA.
`check` compares ownership on the tracked paths in the chosen commit.
Use `explain` to preview a path you plan to add. These are local
CODEOWNERS checks. They do not evaluate GitHub reviews, change files or
refs, fetch Git objects from a remote, or call an LLM.

## Authority rule set

The packaged [v1 rule set](src/foureyes/rules/v1.yaml) defines the source
search order and messages. Each rule has an `id`, `category`, `impact`
message, and one `match` entry:

- `authority-source` rules use a `path` matcher. The `glob` value is
  a literal repo-relative CODEOWNERS path. The source rules run in order.
- `authority-audit` rules use an `audit` matcher and a `check`.
  Supported checks are `missing-source`, `unowned-source`, and
  `single-individual-source`. Set the `severity` to `info` or `warning`.

The committed repo-root `.foureyes.toml` accepts `schema_version = 1`,
`disable_rules`, and additional `[[rules]]`. IDs must be unique. An
added rule cannot reuse a built-in ID. Added sources come after any
remaining built-in sources. A custom audit configuration changes what
FourEyes reads and reports. GitHub keeps its own source order.

```toml
schema_version = 1
disable_rules = ["single-owner-codeowners"]

[[rules]]
id = "ownership-reminder"
category = "authority-audit"
severity = "warning"
impact = "Only one individual owns CODEOWNERS."

match = [{ kind = "audit", check = "single-individual-source" }]
```

The scan exits 0 when it produces a report, including reports with
warnings. Input and Git errors that prevent the scan exit 2.

## Related projects

[DoNotEdit](https://github.com/secondglance/donotedit) guards generated
files against hand edits. OffScript is a paired-patch corpus for evaluating pull request gates: https://github.com/secondglance/offscript

## Release verification

Run the Release workflow manually to test and build the wheel and source
distribution. A manual run saves the files as a workflow artifact.

For the first release, update the package version to `0.1.0` and update
the install instructions in the same commit. Register the PyPI trusted
publisher for `secondglance/foureyes`, workflow `release.yml`, and
environment `pypi`. Publishing the matching GitHub Release
`v0.1.0` then triggers the PyPI upload. Verify the PyPI package page and
a fresh install before making the repository public.
## Tokens and permissions

FourEyes reads GitHub tokens from the environment. They stay on your machine or in your CI runner; the tool sends them only to the GitHub API.

- `FOUREYES_GITHUB_TOKEN` (falls back to `GH_TOKEN`, then `GITHUB_TOKEN`): used by the GitHub Action to read open pull requests and CODEOWNERS state, and to publish the verdict as a pull request comment and a commit status. In GitHub Actions the built-in `GITHUB_TOKEN` is enough; it needs `pull-requests: write` and `statuses: write` on the repository, plus read access to contents and metadata. No other scopes are used.
- `FOUREYES_MEMBERS_TOKEN` (optional): a separate read-only token used only to resolve team membership when a CODEOWNERS entry names a team, so FourEyes can tell whether an approver is a current member. A fine-grained token with read-only organization members access is enough. If it is not set, team owners are treated conservatively and the check asks for a human decision instead of guessing.

The MCP server tools (`scan`, `check`, `explain`) are read-only: they summarize and compare CODEOWNERS coverage and never write to the repository.
