"""Inventory control-plane files and compare their declared owners."""

from pathlib import Path

from .classifier import Rule, Surface, classify, load_rules
from .codeowners import Ownership, read_codeowners
from .snapshot import Snapshot


def _rules(rules: list[Rule]) -> list[dict[str, str]]:
    return [{"rule_id": rule.id, "category": rule.category, "impact": rule.impact} for rule in rules]


def _references(surface: Surface, ownership: Ownership, target: str) -> list[dict]:
    result = []
    target_owners = set(ownership.owners(target))
    for reference in sorted(surface.references.get(target, ())):
        source_owners = ownership.owners(reference.source)
        extra_owners = sorted(target_owners - set(source_owners))
        gap = None
        if source_owners:
            if not target_owners:
                gap = "target-unowned"
            elif extra_owners:
                gap = "additional-target-owners"
        result.append({
            "source": reference.source,
            "rule_id": reference.rule_id,
            "source_owners": source_owners,
            "additional_target_owners": extra_owners if source_owners else [],
            "gap": gap,
        })
    return result


def inventory(repo: Path, ref: str) -> dict:
    snapshot = Snapshot(repo, ref)
    control = classify(snapshot, load_rules(snapshot))
    ownership = read_codeowners(snapshot)
    return {
        "schema_version": 1,
        "status": "ok",
        "commit": snapshot.commit,
        "codeowners": ownership.path,
        "warnings": [{"side": "ref", "message": warning} for warning in ownership.warnings],
        "findings": [
            {"path": path, "owners": ownership.owners(path), "rules": _rules(control.rules[path]),
             "references": _references(control, ownership, path)}
            for path in sorted(control.rules)
        ],
    }


def compare(repo: Path, base_ref: str, head_ref: str) -> dict:
    base, head = Snapshot(repo, base_ref), Snapshot(repo, head_ref)
    rules = load_rules(base)
    base_control, head_control = classify(base, rules), classify(head, rules)
    base_owners, head_owners = read_codeowners(base), read_codeowners(head)
    renamed = {}
    changed_paths = set()
    for change in base.changes_to(head):
        if change.kind == "R":
            renamed[change.before] = change.after
        changed_paths.update(path for path in (change.before, change.after) if path is not None)

    pairs = [(path, renamed.get(path, path)) for path in sorted(base.files)]
    paired_head_paths = {after for _, after in pairs}
    pairs.extend((path, path) for path in sorted(head.files.keys() - paired_head_paths))

    findings = []
    for old, new in pairs:
        old_rules, new_rules = base_control.rules.get(old, []), head_control.rules.get(new, [])
        if not old_rules and not new_rules:
            continue
        before_path = old if old in base.files else None
        after_path = new if new in head.files else None
        before_owners = base_owners.owners(old) if before_path is not None else ()
        after_owners = head_owners.owners(new) if after_path is not None else ()
        lost = sorted(set(before_owners) - set(after_owners))
        gained = sorted(set(after_owners) - set(before_owners))
        before_refs = _references(base_control, base_owners, old)
        after_refs = _references(head_control, head_owners, new)
        changed = old in changed_paths or new in changed_paths
        if not (changed or lost or gained or old_rules != new_rules or before_refs != after_refs):
            continue
        findings.append({
            "before_path": before_path,
            "after_path": after_path,
            "before_rules": _rules(old_rules),
            "after_rules": _rules(new_rules),
            "before_owners": before_owners,
            "after_owners": after_owners,
            "owners_removed": lost,
            "owners_added": gained,
            "before_references": before_refs,
            "after_references": after_refs,
        })
    return {
        "schema_version": 1,
        "status": "ok",
        "base": base.commit,
        "head": head.commit,
        "before_codeowners": base_owners.path,
        "after_codeowners": head_owners.path,
        "warnings": [
            {"side": side, "message": warning}
            for side, ownership in (("base", base_owners), ("head", head_owners))
            for warning in ownership.warnings
        ],
        "findings": findings,
    }
