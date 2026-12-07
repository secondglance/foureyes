"""Compile slash-separated globs used by the rule catalog and CODEOWNERS."""

import re


def glob_expression(glob: str, *, question_wildcard: bool = False) -> str:
    parts = re.split(r"(?:(?<=/)|^)\*\*(?:/|$)", glob)
    expressions = []
    for part in parts:
        expression = re.escape(part).replace(r"\*", "[^/]*")
        if question_wildcard:
            expression = expression.replace(r"\?", "[^/]")
        expressions.append(expression)
    return "(?:[^/]+/)*".join(expressions) + (".*" if glob == "**" or glob.endswith("/**") else "")
