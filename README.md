# FourEyes

[![CI](https://github.com/secondglance/foureyes/actions/workflows/ci.yml/badge.svg)](https://github.com/secondglance/foureyes/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

FourEyes is being built to require an independent reviewer when a pull request
changes who or what can act in a repo. Those files include agent instructions,
MCP settings, Git hooks, GitHub Actions workflows, and CODEOWNERS.

## Install

Use Python 3.10 or later. The PyPI install command `pip install foureyes` is
a placeholder for the first release. Install Phase 0 from this checkout:

```sh
python -m pip install ".[test]"
foureyes --help
foureyes --version
python -m pytest
```

## Phase 0

The CLI prints help and the installed version. The Git diff parser keeps both
paths in a rename, so a future scan can detect that a workflow was moved out of
`.github/workflows/`. Phase 0 ships the rules file format and runs the package
tests on every push and pull request. Classification, approvals, and the
consumer hooks and action are planned for later phases. FourEyes runs locally
or in your CI and makes no LLM calls.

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

The classifier will consider both the old and new sides of a change. The
catalog starts empty. This example shows the intended shape:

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

The repo-root `.foureyes.toml` will accept lists of rule IDs to disable
and rules to add. Added rules use the same fields as YAML. Unknown IDs and
duplicate IDs are errors. To replace a built-in rule, disable it and add a
rule with a new ID. The classifier reads config from the trusted base
revision when evaluating a proposed change. Phase 0 defines the format.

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

Planned reports follow [DoNotEdit](https://github.com/secondglance/donotedit).
The check will print a verdict and a count, followed by one line per finding.
The JSON form will include `schema_version`, `status`, and `findings`.
Each finding will carry the file path, matching rule ID, and impact sentence.
