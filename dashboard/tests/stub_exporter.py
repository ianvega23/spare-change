"""Stub exporter: prints the hand-made golden snapshot. Lets the bridge be tested without spare-change.

Run directly: python tests/stub_exporter.py [path-to-golden.json]
"""
import sys
from pathlib import Path

GOLDEN = Path(__file__).resolve().parent.parent / "contract" / "healthy.minimal.json"

if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else GOLDEN
    sys.stdout.write(path.read_text(encoding="utf-8"))
