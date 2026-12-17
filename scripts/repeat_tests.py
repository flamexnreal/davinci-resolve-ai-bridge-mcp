"""Detect inconsistent outcomes without hiding a failure behind a retry."""

import os
import subprocess
import sys

if __name__ == "__main__":
    failed = []
    for seed in ("17", "401"):
        print(f"Checking for flaky tests with PYTHONHASHSEED={seed}", flush=True)
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            env=dict(os.environ, PYTHONHASHSEED=seed),
        )
        if result.returncode:
            failed.append(seed)
    if failed:
        sys.exit(f"Regression or unstable tests on seeds {failed}. Compare the failure logs before retrying.")
