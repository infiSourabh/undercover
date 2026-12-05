"""The command line for one claim."""

from __future__ import annotations

import sys

from agent import graph


def cli() -> None:
    """Work the one claim named on the command line."""
    args = sys.argv[1:]
    if len(args) == 1 and not args[0].isdigit():
        print(graph.work(args[0])[0])
        return
    print("Usage: uv run -m agent CLM-1001")
