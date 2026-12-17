"""Time the Vite build and record its size and duration in the GitHub run."""

import os
import shutil
import subprocess
import time
from pathlib import Path

if __name__ == "__main__":
    start = time.monotonic()
    subprocess.run([shutil.which("npm") or "npm", "run", "build"], check=True)
    elapsed = time.monotonic() - start
    size = Path("dist/index.html").stat().st_size
    message = f"Website built in {elapsed:.2f}s ({size:,} bytes)."
    print(message)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
            print(message, file=output)
