"""Command-line entry point for FourEyes."""

import argparse
from importlib.metadata import version


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="foureyes",
        description="Require independent review of control plane changes.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('foureyes')}")
    parser.parse_args()
    parser.print_help()
