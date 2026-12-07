"""Parse CODEOWNERS and resolve the last matching rule for each path."""

import re
from dataclasses import dataclass
from enum import Enum, auto
from typing import Iterable


MAX_FILE_BYTES = 3 * 1024 * 1024 - 1


_ACCOUNT = r"[a-z0-9]+(?:-[a-z0-9]+)*"
_USER = re.compile(rf"@{_ACCOUNT}(?:_{_ACCOUNT})?", re.IGNORECASE | re.ASCII)
_TEAM = re.compile(rf"@{_ACCOUNT}/[a-z0-9]+(?:[-_][a-z0-9]+)*", re.IGNORECASE | re.ASCII)
_EMAIL = re.compile(r"[a-z0-9!#$%&'*+/=?^_{}|~-]+(?:\.[a-z0-9!#$%&'*+/=?^_{}|~-]+)*"
                    r"@[a-z0-9]+(?:[.-][a-z0-9]+)*", re.IGNORECASE | re.ASCII)
_PATTERN_TOKEN = re.compile(r"(?:\\[^\r\n]|[^\s\\])+")


class Wildcard(Enum):
    STAR = auto()
    ONE = auto()


@dataclass(frozen=True)
class Component:
    tokens: tuple[str | Wildcard, ...]

    def matches(self, name: str) -> bool:
        """Match one path component using the last star as the retry point."""
        token_index = char_index = 0
        star = -1
        consumed = 0
        while char_index < len(name):
            token = self.tokens[token_index] if token_index < len(self.tokens) else None
            if token is Wildcard.STAR:
                star = token_index
                consumed = char_index
                token_index += 1
            elif token is Wildcard.ONE or token == name[char_index]:
                token_index += 1
                char_index += 1
            elif star != -1:
                consumed += 1
                char_index = consumed
                token_index = star + 1
            else:
                return False
        return all(token is Wildcard.STAR for token in self.tokens[token_index:])


_ANY_COMPONENT = Component((Wildcard.STAR,))


def _component(value: str) -> Component:
    tokens = []
    chars = iter(value)
    for char in chars:
        if char == "\\":
            escaped = next(chars, None)
            if escaped is None:
                raise ValueError("dangling escape in path pattern")
            tokens.append(escaped)
        elif char in "[]":
            raise ValueError("bracket ranges are unsupported")
        elif char == "*":
            tokens.append(Wildcard.STAR)
        elif char == "?":
            tokens.append(Wildcard.ONE)
        else:
            tokens.append(char)
    return Component(tuple(tokens))


@dataclass(frozen=True)
class Pattern:
    segments: tuple[Component | None, ...]

    def matches(self, path: tuple[str, ...]) -> bool:
        # None represents a double-star segment. Keep all reachable pattern
        # positions so repeated wildcards never need recursive backtracking.
        end = len(self.segments)
        positions = {0}
        for component in path:
            following = set()
            for position in positions:
                while position < end and self.segments[position] is None:
                    following.add(position)
                    position += 1
                if position < end and self.segments[position].matches(component):
                    following.add(position + 1)
            if not following:
                return False
            positions = following
        return end in positions or (self.segments[-1] is None and end - 1 in positions)


def _pattern(value: str) -> Pattern:
    if value.startswith(("!", r"\#")) or "//" in value:
        raise ValueError("unsupported path pattern")
    anchored = value.startswith("/")
    directory_only = value.endswith("/")
    components = value.strip("/").split("/")
    if any(part in {"", ".", ".."} for part in components):
        raise ValueError("invalid path pattern")
    segments = []
    if not anchored and len(components) == 1:
        segments.append(None)
    if value.endswith("/**"):
        components[-1:] = ["*", "**"]
    for part in components:
        if part == "**":
            if not segments or segments[-1] is not None:
                segments.append(None)
            continue
        segments.append(_component(part))
    if directory_only:
        # A trailing slash requires at least one entry beneath the directory.
        segments.extend((_ANY_COMPONENT, None))
    elif not value.endswith("/*") and segments[-1] is not None:
        segments.append(None)
    return Pattern(tuple(segments))


def owner_kind(owner: str) -> str | None:
    if _TEAM.fullmatch(owner):
        return "team"
    if _USER.fullmatch(owner):
        return "user"
    if _EMAIL.fullmatch(owner):
        return "email"
    return None


@dataclass(frozen=True)
class Rule:
    pattern: Pattern
    owners: tuple[str, ...]
    line: int


@dataclass(frozen=True)
class Assignment:
    owners: tuple[str, ...] = ()
    line: int | None = None


@dataclass(frozen=True)
class Diagnostic:
    line: int
    message: str


@dataclass(frozen=True)
class Codeowners:
    rules: tuple[Rule, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    def resolve(self, path: str) -> Assignment:
        parts = tuple(path.split("/"))
        for rule in reversed(self.rules):
            if rule.pattern.matches(parts):
                return Assignment(rule.owners, rule.line)
        return Assignment()

    def authority_map(self, paths: Iterable[str]) -> dict[str, Assignment]:
        return {path: self.resolve(path) for path in sorted(set(paths))}


def parse(data: bytes) -> Codeowners:
    rules = []
    diagnostics = []
    for number, line in enumerate(data.decode("utf-8-sig", errors="replace").splitlines(), 1):
        line = line.lstrip()
        if not line or line.startswith("#"):
            continue
        try:
            token = _PATTERN_TOKEN.match(line)
            if token is None or (token.end() < len(line) and not line[token.end()].isspace()):
                raise ValueError("invalid path pattern")
            pattern = _pattern(token.group())
            if "\ufffd" in line:
                raise ValueError("invalid UTF-8")
            owners = []
            for owner in line[token.end():].split():
                if owner.startswith("#"):
                    break
                if owner_kind(owner) is None:
                    raise ValueError(f"malformed owner {owner!r}")
                owners.append(owner.lower())
        except ValueError as error:
            diagnostics.append(Diagnostic(number, str(error)))
            continue
        # An empty owner tuple is a real rule that can override earlier owners.
        rules.append(Rule(pattern, tuple(sorted(set(owners))), number))
    return Codeowners(tuple(rules), tuple(diagnostics))
