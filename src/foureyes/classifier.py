"""Classify regular tracked paths with a versioned catalog."""

import re
from dataclasses import dataclass
from importlib.resources import files

import yaml

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from .patterns import glob_expression
from .references import EXTRACTORS
from .snapshot import Snapshot


@dataclass(frozen=True)
class Matcher:
    kind: str
    pattern: re.Pattern[str]
    argument: str = ""


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    impact: str
    matchers: tuple[Matcher, ...]


@dataclass(frozen=True, order=True)
class Reference:
    source: str
    rule_id: str


@dataclass
class Surface:
    rules: dict[str, list[Rule]]
    references: dict[str, set[Reference]]


def _record(value: object, allowed: set[str], label: str) -> dict:
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError(f"Invalid {label}. Expected fields from {', '.join(sorted(allowed))}.")
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string.")
    return value


def _rules(values: object) -> list[Rule]:
    if not isinstance(values, list):
        raise ValueError("rules must be a list.")
    rules = []
    for value in values:
        rule = _record(value, {"id", "category", "impact", "match"}, "rule")
        rule_id = _text(rule.get("id"), "rule id")
        if not isinstance(rule.get("match"), list) or not rule["match"]:
            raise ValueError(f"Rule {rule_id!r} needs at least one matcher.")
        matchers = []
        arguments = {"path": None, "content": "marker", "reference": "extractor"}
        for value in rule["match"]:
            kind = value.get("kind") if isinstance(value, dict) else None
            if not isinstance(kind, str) or kind not in arguments:
                raise ValueError(f"Unknown matcher kind for {rule_id!r}.")
            argument = arguments[kind]
            fields = {"kind", "glob"}
            if argument:
                fields.add(argument)
            matcher = _record(value, fields, "matcher")
            glob = _text(matcher.get("glob"), "matcher glob")
            if any(part in {"", ".", ".."} for part in glob.split("/")) or "\\" in glob:
                raise ValueError(f"Matcher glob must be relative to the repository root: {glob!r}.")
            detail = _text(matcher.get(argument), argument) if argument else ""
            if kind == "reference" and detail not in EXTRACTORS:
                raise ValueError(f"Unknown reference extractor {detail!r}.")
            matchers.append(Matcher(kind, re.compile(glob_expression(glob)), detail))
        rules.append(Rule(rule_id, _text(rule.get("category"), "category"), _text(rule.get("impact"), "impact"), tuple(matchers)))
    if len({rule.id for rule in rules}) != len(rules):
        raise ValueError("Rule IDs must be unique.")
    return rules


def _check_version(config: dict, label: str) -> None:
    if type(config.get("schema_version")) is not int or config["schema_version"] != 1:
        raise ValueError(f"{label} requires schema_version = 1.")


def load_rules(policy: Snapshot) -> list[Rule]:
    resource = files("foureyes").joinpath("rules", "v1.yaml")
    catalog = _record(yaml.safe_load(resource.read_text(encoding="utf-8")), {"schema_version", "rules"}, "rule catalog")
    _check_version(catalog, "The rule catalog")
    defaults = _rules(catalog.get("rules"))
    path = ".foureyes.toml"
    if path not in policy.files:
        return defaults
    config = _record(tomllib.loads(policy.read(path).decode("utf-8")), {"schema_version", "disable_rules", "rules"}, path)
    _check_version(config, path)
    disabled = config.get("disable_rules", [])
    if not isinstance(disabled, list) or any(not isinstance(item, str) for item in disabled):
        raise ValueError("disable_rules must be a list of rule IDs.")
    builtin = {rule.id for rule in defaults}
    unknown = set(disabled) - builtin
    if unknown:
        raise ValueError(f"Unknown rule IDs in disable_rules: {', '.join(sorted(unknown))}.")
    added = _rules(config.get("rules", []))
    if builtin & {rule.id for rule in added}:
        raise ValueError("Added rule IDs must be different from built-in IDs.")
    return [rule for rule in defaults if rule.id not in disabled] + added


def classify(snapshot: Snapshot, rules: list[Rule]) -> Surface:
    surface = Surface({}, {})
    for rule in rules:
        matched: set[str] = set()
        for matcher in rule.matchers:
            for path in snapshot.files:
                if not matcher.pattern.fullmatch(path):
                    continue
                if matcher.kind == "path":
                    matched.add(path)
                elif matcher.kind == "content":
                    if matcher.argument.encode("utf-8") in snapshot.read(path):
                        matched.add(path)
                else:
                    try:
                        references = EXTRACTORS[matcher.argument](path, snapshot.read(path))
                    except (ValueError, yaml.YAMLError) as error:
                        raise ValueError(f"Could not read references from {path!r}: {error}") from error
                    targets = references & snapshot.files.keys()
                    matched.update(targets)
                    for target in targets - {path}:
                        surface.references.setdefault(target, set()).add(Reference(path, rule.id))
        for path in sorted(matched):
            surface.rules.setdefault(path, []).append(rule)
    return surface
