"""CLI entry point for running HyperLED standalone via ``python3 -m hyperled``."""

from __future__ import annotations

import sys

from .controller import main_cli

if __name__ == "__main__":
    sys.exit(main_cli())
