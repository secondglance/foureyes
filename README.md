# FourEyes

[![CI](https://github.com/secondglance/foureyes/actions/workflows/ci.yml/badge.svg)](https://github.com/secondglance/foureyes/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

FourEyes shows who owns the files that control how a repository runs. It
reports when an unchanged workflow loses its declared owners and when a
protected hook points to a script with different review coverage.

## Install

Use Python 3.10 or later. The PyPI install command `pip install foureyes` is
a placeholder for the first release. Install from this checkout:

```sh
python -m pip install ".[test]"
foureyes --help
foureyes --version
python -m pytest
```

## Scan the control plane

```sh
foureyes scan
foureyes scan --base main --head HEAD
foureyes scan --base main --head HEAD --json
```

The first command inventories regular tracked files at `HEAD`. Use
`--ref` to inspect a different commit. The comparison uses the two named
commits as supplied. Pass their merge base as `--base` for a branch-only
comparison. Add a path to run against another Git worktree. All commands
read committed files, so they also work with a dirty checkout.

For example, `.pre-commit-config.yaml` might be owned by `@acme/security`
and run `scripts/verify.py`. If only `@acme/dev` owns the script, the report
names both files and shows that the script has an owner outside the hook
config's owner set. The comparison also shows when a CODEOWNERS edit changes
an unchanged control-plane path's owners.

FourEyes reads agent instructions, MCP configs, hooks, CI workflows, dev
containers, package install settings, and CODEOWNERS. Literal pre-commit
local entries and npm install lifecycle commands can classify tracked
scripts by reference. Shell expansions, chained commands after the first
command, and dynamic references are outside the scan's coverage. The scan
never executes repository commands or calls an LLM.

The owner report applies supported GitHub CODEOWNERS matching rules to both
snapshots. It reports declared users and teams. GitHub account access, team
membership, branch protection, and approval enforcement are outside Phase 1.
Malformed or unsupported ownership rules produce warnings.

## Rule format

The packaged [v1 rule set](src/foureyes/rules/v1.yaml) has a numeric
`schema_version` and a `rules` list. Each rule has a stable, unique `id`,
a `category`, an `impact` sentence, and a `match` list. A rule can match
through any of its entries. Each entry names one matcher and its inputs:

- `path` requires a `glob`. Paths are case-sensitive and relative to the
  repo root, with `/` as the separator. `*` stays within one segment and
  `**` matches zero or more directory segments.
- `content` requires a `glob` and a literal `marker`. Both must match.
- `reference` requires a `glob` for the config file and an `extractor`
  identifier for a built-in reader. The reader yields repo-relative file
  paths, which are the paths the rule classifies. Readers inspect data and
  never run commands.

The classifier considers both the old and new sides of a change. This is an
excerpt from the packaged catalog:

```yaml
schema_version: 1
rules:
  - id: github-workflow
    category: ci
    impact: This can change what runs in GitHub Actions.
    match:
      - kind: path
        glob: ".github/workflows/**/*.yml"
      - kind: path
        glob: ".github/workflows/**/*.yaml"
```

The repo-root `.foureyes.toml` accepts lists of rule IDs to disable
and rules to add. Added rules use the same fields as YAML. Unknown IDs and
duplicate IDs are errors. To replace a built-in rule, disable it and add a
rule with a new ID. The classifier reads config from the trusted base
revision when comparing commits. A single-revision scan reads policy from
that revision.

```toml
schema_version = 1
disable_rules = ["github-workflow"]

[[rules]]
id = "local-ci"
category = "ci"
impact = "This can change what runs in the repo's deployment pipeline."
match = [{ kind = "path", glob = "automation/**/*.yml" }]
```

## Report format

Reports follow [DoNotEdit](https://github.com/secondglance/donotedit)
with a count, paths, and plain language impact lines. JSON includes
`schema_version`, `status`, `warnings`, and `findings`. The comparison adds
before and after paths, rules, references, and owner sets. A rename can
appear even if the destination is outside the control plane.

A successful scan exits 0, including when it finds ownership changes.
Input and Git errors exit 2.
