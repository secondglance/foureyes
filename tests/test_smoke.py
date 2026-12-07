import subprocess
import sys
from importlib.metadata import version
from importlib.resources import files

import pytest
import yaml

from foureyes.changes import Change, parse_name_status


def test_module_cli():
    command = [sys.executable, "-m", "foureyes"]
    help_result = subprocess.run([*command, "--help"], check=True, capture_output=True, text=True)
    version_result = subprocess.run([*command, "--version"], check=True, capture_output=True, text=True)

    assert "usage: foureyes" in help_result.stdout
    assert version_result.stdout.strip() == f"foureyes {version('foureyes')}"


def test_packaged_rules():
    rules_file = files("foureyes").joinpath("rules", "v1.yaml")
    catalog = yaml.safe_load(rules_file.read_text(encoding="utf-8"))

    assert catalog["schema_version"] == 1
    assert isinstance(catalog["rules"], list)


def test_git_changes_keep_both_paths():
    data = (
        b"R100\0.github/workflows/old.yml\0archived workflow.yml\0"
        b"C100\0original\0copy\0"
        b"A\0notes\0"
        b"D\0obsolete\0"
        b"M\0path\twith-tab\0"
        b"T\0changed-type\0"
    )

    assert parse_name_status(data) == [
        Change("R", ".github/workflows/old.yml", "archived workflow.yml"),
        Change("C", "original", "copy"),
        Change("A", None, "notes"),
        Change("D", "obsolete", None),
        Change("M", "path\twith-tab", "path\twith-tab"),
        Change("T", "changed-type", "changed-type"),
    ]
    assert parse_name_status(b"") == []


@pytest.mark.parametrize("data", [b"A\0file", b"R100\0old\0", b"U\0conflict\0"])
def test_git_changes_reject_invalid_input(data):
    with pytest.raises(ValueError):
        parse_name_status(data)
