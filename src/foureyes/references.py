"""Read literal local script references without executing hook commands."""

import json
import posixpath
import re
import shlex

import yaml


_SCRIPT_RUNNERS = {"bash", "sh", "zsh", "node", "python", "python3", "ruby", "perl", "pwsh"}
_SCRIPT_SUFFIXES = (".sh", ".bash", ".py", ".js", ".mjs", ".cjs", ".rb", ".pl", ".ps1", ".cmd", ".bat")
_INSTALL_HOOKS = {"preinstall", "install", "postinstall", "prepublish", "preprepare", "prepare", "postprepare"}


def _script_path(command: object, directory: str) -> str | None:
    if not isinstance(command, str) or not command.strip():
        return None
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        return None
    if not words:
        return None
    candidate = words[0]
    if candidate in _SCRIPT_RUNNERS:
        if len(words) < 2 or words[1].startswith("-"):
            return None
        candidate = words[1]
    elif not (candidate.startswith("./") or candidate.endswith(_SCRIPT_SUFFIXES) or "/" in candidate):
        return None
    if candidate.startswith(("/", "~", "-")) or re.search(r"[$`\\:|;&<>*?{}]", candidate):
        return None
    path = posixpath.normpath(posixpath.join(directory, candidate))
    return path if path not in {".", ".."} and not path.startswith("../") else None


def pre_commit(path: str, data: bytes) -> set[str]:
    config = yaml.safe_load(data)
    if not isinstance(config, dict) or not isinstance(config.get("repos"), list):
        return set()
    commands = (
        hook.get("entry")
        for repo in config["repos"]
        if isinstance(repo, dict) and repo.get("repo") == "local" and isinstance(repo.get("hooks"), list)
        for hook in repo["hooks"]
        if isinstance(hook, dict)
    )
    return {script for command in commands if (script := _script_path(command, "")) is not None}


def npm_lifecycle(path: str, data: bytes) -> set[str]:
    config = json.loads(data)
    scripts = config.get("scripts") if isinstance(config, dict) else None
    if not isinstance(scripts, dict):
        return set()
    hooks = [scripts[name] for name in _INSTALL_HOOKS & scripts.keys() if isinstance(scripts[name], str)]
    if not hooks:
        return set()
    directory = posixpath.dirname(path)
    return {path} | {script for command in hooks if (script := _script_path(command, directory)) is not None}


EXTRACTORS = {"pre-commit": pre_commit, "npm-lifecycle": npm_lifecycle}
