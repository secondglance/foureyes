# FourEyes

[![CI](https://github.com/secondglance/foureyes/actions/workflows/ci.yml/badge.svg)](https://github.com/secondglance/foureyes/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

FourEyes audits the review authority declared in CODEOWNERS. It shows who
owns each tracked path and who owns the CODEOWNERS file itself.

## Install

Use Python 3.10 or later and Git. The PyPI install command
`pip install foureyes` is a placeholder for the first release. Install
from this checkout:

```sh
python -m pip install ".[test]"
foureyes --version
python -m pytest
```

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
