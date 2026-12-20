#!/usr/bin/env python3
"""Entry point that works from any working directory."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from minieq.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
