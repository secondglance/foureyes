"""Print the same authority and approval verdict in the CLI and on GitHub."""

import json
import re
from html import escape, unescape
from typing import Sequence

from .delta import Transfer
from .gate import Bypass, Verdict


COMMENT_MARKER = "<!-- foureyes:authority -->"
_RECEIPT = re.compile(r"Bypass label applied by ([a-z0-9][a-z0-9_-]*) at "
                      r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z) \(label event (\d+)\)\.")


def cell(value: str) -> str:
    return value if value.isprintable() and "|" not in value else json.dumps(value, ensure_ascii=True)


def owners(values: Sequence[str]) -> str:
    return ", ".join(map(cell, values)) or "(unowned)"


def delta_counts(transfers: Sequence[Transfer]) -> dict[str, int]:
    return {
        "affected_paths": sum(len(group.paths) for group in transfers),
        "gaining_owners": len({owner for group in transfers for owner in group.gained}),
        "losing_owners": len({owner for group in transfers for owner in group.lost}),
        "newly_unowned": sum(len(group.paths) for group in transfers if group.became_unowned),
        "newly_single_owner": sum(len(group.paths) for group in transfers if group.became_single_owner),
    }


def delta_lines(transfers: Sequence[Transfer], *, compact: bool = False) -> list[str]:
    if not transfers:
        return ["FourEyes authority diff (CODEOWNERS only). Authority transfers: 0."]
    counts = delta_counts(transfers)
    lines = [
        f"FourEyes authority diff (CODEOWNERS only). Paths affected: {counts['affected_paths']}.",
        f"Owners gaining: {counts['gaining_owners']}. Owners losing: {counts['losing_owners']}.",
        f"Paths becoming unowned: {counts['newly_unowned']}. Paths becoming single-owner: {counts['newly_single_owner']}.",
    ]
    visible = transfers[:12] if compact else transfers
    for group in visible:
        count = len(group.paths)
        noun = "path" if count == 1 else "paths"
        summary = [f"On {count} {noun}, declared owners change from {owners(group.before)} to {owners(group.after)}."]
        if group.gained:
            summary.append(f"Owners gained: {owners(group.gained)}.")
        if group.lost:
            summary.append(f"Owners lost: {owners(group.lost)}.")
        if group.became_single_owner:
            summary.append(f"{owners(group.after)} becomes the sole owner.")
        lines.append(" ".join(summary))
        lines.extend(f"  {cell(path)}" for path in (group.paths[:3] if compact else group.paths))
        if compact and count > 3:
            lines.append(f"  {count - 3} more paths in this group.")
    if compact and len(transfers) > len(visible):
        lines.append(f"{len(transfers) - len(visible)} more groups. Run foureyes audit for details.")
    return lines


def decision_lines(verdict: Verdict, *, compact: bool = False) -> list[str]:
    lines = [f"FourEyes gate: {verdict.status}."]
    if verdict.source:
        lines.append(f"Base CODEOWNERS: {cell(verdict.source)}.")
    else:
        lines.append("Base CODEOWNERS: none. The base branch declares no code owners.")
    if attribution := verdict.attribution:
        lines.append(f"PR author: {attribution.author or 'unknown'}.")
        lines.append("Agent evidence: " + (", ".join(attribution.agents) or "none found") + ".")
        delegation = attribution.delegator or ("unknown" if attribution.needs_delegator else "none indicated")
        lines.append(f"Delegator: {delegation}.")
        lines.append("Current head approvals: " + (", ".join(verdict.approvals) or "none") + ".")
        lines.append("Qualifying base owners: " + (", ".join(verdict.qualifying) or "none") + ".")
    missing = verdict.missing[:12] if compact else verdict.missing
    lines.extend(f"Missing approval: {item}" for item in missing)
    if len(missing) < len(verdict.missing):
        lines.append(f"{len(verdict.missing) - len(missing)} more requirements. Run foureyes audit for details.")
    return lines


def receipt(bypass: Bypass) -> str:
    return f"Bypass label applied by {bypass.actor} at {bypass.time} (label event {bypass.event_id})."


def verdict_lines(verdict: Verdict) -> list[str]:
    lines = delta_lines(verdict.transfers) + decision_lines(verdict)
    if verdict.bypass:
        lines.append(receipt(verdict.bypass))
    return lines


def comment_body(verdict: Verdict, previous: str = "") -> str:
    # Only read canonical receipts from the existing bot comment's ledger.
    ledger = previous.partition("\n### Bypass history\n")[2]
    recorded = [match.group() for line in unescape(ledger).splitlines()
                if (match := _RECEIPT.fullmatch(line))]
    if verdict.bypass and (entry := receipt(verdict.bypass)) not in recorded:
        recorded.append(entry)

    def block(lines: list[str]) -> str:
        safe = escape("\n".join(lines), quote=False).replace("@", "&#64;")
        return f"<pre>\n{safe}\n</pre>"

    delta = delta_lines(verdict.transfers, compact=True)
    decision = decision_lines(verdict, compact=True)
    # Bound generated output while preserving counts, the verdict and the ledger.
    delta = [line[:480] for line in delta]
    decision = [line[:480] for line in decision]
    body = f"{COMMENT_MARKER}\n{block(delta + [''] + decision)}"
    if recorded:
        body += f"\n### Bypass history\n{block(recorded)}"
    if len(body.encode("utf-8")) > 60_000:
        delta = delta[:3] + ["Run foureyes audit for details."]
        body = f"{COMMENT_MARKER}\n{block(delta + [''] + decision)}"
        if recorded:
            body += f"\n### Bypass history\n{block(recorded)}"
    if len(body.encode("utf-8")) > 60_000:
        raise ValueError("The PR comment cannot fit the complete public bypass history.")
    return body
