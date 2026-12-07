"""Load the authority source order and report messages for a snapshot."""

from dataclasses import dataclass
from importlib.resources import files

import yaml

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from .snapshot import Snapshot


_CHECKS = {"missing-source", "unowned-source", "single-individual-source"}


@dataclass(frozen=True)
class Source:
    id: str
    path: str
    impact: str


@dataclass(frozen=True)
class Template:
    id: str
    check: str
    severity: str
    impact: str


def select_source(snapshot: Snapshot, sources: list[Source]) -> Source | None:
    return next((source for source in sources if source.path in snapshot.files), None)


def repository_path(path: str) -> str:
    if "\0" in path or any(part in {"", ".", ".."} for part in path.split("/")):
        raise ValueError(f"Expected a repository-relative path: {path!r}.")
    return path


def _rules(document: object, *, override: bool = False) -> tuple[list[Source | Template], set[str]]:
    fields = {"schema_version", "rules", "disable_rules"} if override else {"schema_version", "rules"}
    if not isinstance(document, dict) or document.keys() - fields:
        raise ValueError("Invalid authority rule set fields.")
    version = document.get("schema_version")
    if type(version) is not int or version != 1:
        raise ValueError("The authority rule set requires schema_version = 1.")
    definitions = document.get("rules", [])
    disabled = document.get("disable_rules", [])
    if not isinstance(definitions, list) or not isinstance(disabled, list) or any(
        not isinstance(item, str) for item in disabled
    ):
        raise ValueError("rules and disable_rules must be lists of rules and rule IDs, respectively.")
    rules = []
    for rule in definitions:
        if not isinstance(rule, dict) or not {"id", "category", "impact", "match"} <= rule.keys():
            raise ValueError("An authority rule requires id, category, impact, and match.")
        identifier, category, impact = (rule[key] for key in ("id", "category", "impact"))
        if any(not isinstance(value, str) or not value.strip() for value in (identifier, category, impact)):
            raise ValueError("Rule ID, category, and impact must be nonempty strings.")
        match = rule["match"]
        if not isinstance(match, list) or len(match) != 1 or not isinstance(match[0], dict):
            raise ValueError(f"Rule {identifier!r} requires one matcher.")
        matcher = match[0]
        fields = {"id", "category", "impact", "match"}
        if category == "authority-source" and rule.keys() == fields:
            path = matcher.get("glob")
            if (
                matcher.keys() != {"kind", "glob"} or matcher["kind"] != "path"
                or not isinstance(path, str) or any(char in path for char in "*?[]\\")
            ):
                raise ValueError(f"Source {identifier!r} requires a literal path matcher.")
            rules.append(Source(identifier, repository_path(path), impact))
        elif category == "authority-audit" and rule.keys() == fields | {"severity"}:
            check, severity = matcher.get("check"), rule["severity"]
            if (
                matcher.keys() != {"kind", "check"} or matcher["kind"] != "audit"
                or not isinstance(check, str) or check not in _CHECKS or severity not in ("info", "warning")
            ):
                raise ValueError(f"Audit rule {identifier!r} has an unknown check or severity.")
            rules.append(Template(identifier, check, severity, impact))
        else:
            raise ValueError(f"Invalid authority rule {identifier!r}.")
    identifiers = {rule.id for rule in rules}
    if len(identifiers) != len(rules):
        raise ValueError("Authority rule IDs must be unique.")
    return rules, set(disabled)


def load_policy(snapshot: Snapshot) -> tuple[list[Source], list[Template]]:
    resource = files("foureyes").joinpath("rules", "v1.yaml")
    rules, _ = _rules(yaml.safe_load(resource.read_text(encoding="utf-8")))
    config = ".foureyes.toml"
    if config in snapshot.files:
        document = tomllib.loads(snapshot.read_regular_file(config, 1_000_000).decode("utf-8"))
        added, disabled = _rules(document, override=True)
        builtins = {rule.id for rule in rules}
        if unknown := disabled - builtins:
            raise ValueError(f"Unknown rule IDs in disable_rules: {', '.join(sorted(unknown))}.")
        if builtins & {rule.id for rule in added}:
            raise ValueError("Added rule IDs must be different from built-in IDs.")
        rules = [rule for rule in rules if rule.id not in disabled] + added
    return (
        [rule for rule in rules if isinstance(rule, Source)],
        [rule for rule in rules if isinstance(rule, Template)],
    )
