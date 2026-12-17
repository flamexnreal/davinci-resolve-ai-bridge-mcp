"""Run the regression suite with coverage and report timing to the CI summary."""

import os
import subprocess
import sys
import time
from pathlib import Path


def run(*args):
    subprocess.run([sys.executable, "-m", *args], check=True)


if __name__ == "__main__":
    start = time.monotonic()
    run("coverage", "run", "-m", "unittest", "discover", "-s", "tests", "-v")
    elapsed = time.monotonic() - start
    run("coverage", "run", "--append", "scripts/tool_reference.py", "--check")
    run("coverage", "report")
    size = Path("dist/index.html").stat().st_size
    summary = f"Tests took {elapsed:.1f}s. Website bundle {size:,} bytes (600,000 byte budget)."
    print(summary)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as log:
            print(summary, file=log)
    if size > 600000:
        sys.exit("Website exceeds its size budget. Review bundled dependencies and assets.")
