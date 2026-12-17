"""Summarize retained local request records without exporting project data."""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

STATES = ("completed", "failed", "unknown", "running")
MAX_BYTES = 4 * 1024 * 1024


def summarize(directory):
    # Only aggregate allowlisted states. Never copy a path, message, argument,
    # project ID or result into this shareable diagnostic.
    counts = Counter()
    for file in directory.glob("*.json"):
        try:
            if file.is_symlink() or not file.is_file():
                continue
            with file.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                counts["oversized"] += 1
                continue
            record = json.loads(data)
            state = record.get("state") if isinstance(record, dict) else None
            counts[state if state in STATES else "invalid"] += 1
        except (ValueError, OSError, RecursionError):
            counts["invalid"] += 1
    return {
        "event": "bridge.request_summary",
        "counts": {key: counts[key] for key in (*STATES, "oversized", "invalid")},
        "inspect_before_retry": bool(counts["running"] or counts["unknown"]),
    }


def prometheus(summary):
    """Snapshot gauges for a local Prometheus textfile collector. No network listener."""
    yield "# HELP resolve_bridge_requests Retained request records by state."
    yield "# TYPE resolve_bridge_requests gauge"
    for state, count in summary["counts"].items():
        yield f'resolve_bridge_requests{{state="{state}"}} {count}'
    yield "# HELP resolve_bridge_inspect_before_retry Running or uncertain records exist."
    yield "# TYPE resolve_bridge_inspect_before_retry gauge"
    yield f"resolve_bridge_inspect_before_retry {int(summary['inspect_before_retry'])}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prometheus", action="store_true", help="Emit local Prometheus text format")
    args = parser.parse_args()
    home = Path(os.environ.get("RESOLVE_AI_BRIDGE_HOME") or "~/.resolve-ai-bridge").expanduser()
    directory = home / "requests"
    if not directory.is_dir():
        sys.exit("No local request journal found. Check the runtime directory.")
    summary = summarize(directory)
    if args.prometheus:
        print("\n".join(prometheus(summary)))
    else:
        print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
