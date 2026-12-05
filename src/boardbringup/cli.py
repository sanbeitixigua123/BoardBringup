"""Minimal package entry point for version and command discovery."""

from __future__ import annotations

import argparse

from boardbringup import __version__


def main() -> int:
    parser = argparse.ArgumentParser(prog="boardbringup", description="BoardBringup core contracts")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.parse_args()
    parser.print_help()
    return 0
