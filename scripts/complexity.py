"""Prevent new C901 violations or increases in existing complex functions."""

import json
import re
import subprocess
import sys
from pathlib import Path

BASELINE = Path(__file__).with_name("complexity.json")


def measure():
    command = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--select",
        "C901",
        "--output-format",
        "json",
        "bridge",
        "tools",
        "agent",
        "scripts",
        "install.py",
    ]
    report = subprocess.run(command, stdout=subprocess.PIPE, encoding="utf-8")
    if report.returncode not in (0, 1):
        report.check_returncode()
    counts = {}
    for item in json.loads(report.stdout):
        name, score = re.search(r"`([^`]+)` is too complex \((\d+) >", item["message"]).groups()
        path = Path(item["filename"]).relative_to(Path.cwd()).as_posix()
        key = f"{path}:{name}"
        counts.setdefault(key, []).append(int(score))
    return {key: sorted(values, reverse=True) for key, values in counts.items()}


if __name__ == "__main__":
    current = measure()
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    increased = []
    for key, scores in current.items():
        previous = baseline.get(key, [])
        for index, score in enumerate(scores):
            limit = previous[index] if index < len(previous) else 10
            if score > limit:
                increased.append(f"{key} complexity {score} exceeds {limit}")
    print(f"Functions above complexity 10: {sum(map(len, current.values()))}")
    if increased:
        sys.exit("\n".join(increased))
