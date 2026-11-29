"""Replay recorded fixtures into a target base URL, normalise, compare and write a Markdown report.

Same as `bin/parity replay`; the engine lives in paritylib/replay.py.
    uv run python replay/replay.py <flow|all> [--target http://localhost] [--recording rec-1] [--poll-timeout 600]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paritylib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(["replay", *sys.argv[1:]]))
