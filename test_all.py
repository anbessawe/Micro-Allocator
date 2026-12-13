#!/usr/bin/env python3
"""
Root-level test runner (delegates to the tests package).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    from tests.test_runner import main as run_core

    return run_core()


if __name__ == "__main__":
    sys.exit(main())
