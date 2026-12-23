"""Run everything a pull request must pass: python check.py. The pre-push hook in .githooks runs it."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

# In this order, and the tests only when ruff passes: they take minutes, ruff a second.
CHECKS = [["ruff", "check", "."], ["pytest", "-q"]]
# Runs the tests on every core of this PC. Copies installed before it was added run them one at a time.
ON_EVERY_CORE = ["-n", "auto"]


# Some tools switch off Python's compiled files for what they run. Then every program that a test starts
# compiles Plank and its libraries again, which made the tests half as slow again
ENVIRONMENT = {name: value for name, value in os.environ.items() if name != "PYTHONDONTWRITEBYTECODE"}


def main() -> int:
    failed = []
    checks = [list(check) for check in CHECKS]
    if importlib.util.find_spec("xdist"):
        checks[-1] += ON_EVERY_CORE
    else:
        print('pytest-xdist is missing, so the tests run one at a time. Install it: pip install -e ".[dev]"')
    for check in checks:
        print(f"== {' '.join(check)}", flush=True)
        result = subprocess.run([sys.executable, "-m", *check], cwd=Path(__file__).parent, env=ENVIRONMENT)
        if result.returncode != 0:
            failed.append(check[0])
            break
    print(f"FAILED: {', '.join(failed)}" if failed else "All checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
