"""
Standalone runner for the core test suite (no pytest required).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

import tests.test_core as core_tests


def main() -> int:
    passed = 0
    failed = 0
    for name in sorted(dir(core_tests)):
        if not name.startswith("test_"):
            continue
        func = getattr(core_tests, name)
        if not callable(func):
            continue
        try:
            func()
            print(f"PASS {name}")
            passed += 1
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL {name}: {exc!r}")
            failed += 1

    print(f"Results: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
