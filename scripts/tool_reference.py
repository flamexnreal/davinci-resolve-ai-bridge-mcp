"""Generate the MCP reference from the SDK using a throwaway runtime."""

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs/TOOLS.md"


def render():
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory() as runtime:
        os.environ["RESOLVE_AI_BRIDGE_HOME"] = runtime
        os.environ.pop("RESOLVE_AI_BRIDGE_TOKEN", None)
        from bridge.server import mcp

        tools = asyncio.run(mcp.list_tools())
    if len({tool.name for tool in tools}) != 46:
        sys.exit("Unexpected MCP tool count. Review the public API before changing this check.")
    lines = [
        "# MCP tool reference",
        "",
        "Generated with `python3 scripts/tool_reference.py`. Required inputs are bold.",
        "See [compatibility](COMPATIBILITY.md) for Free support and live test limits.",
        "",
    ]
    for tool in sorted(tools, key=lambda t: t.name):
        schema = tool.inputSchema
        required = set(schema.get("required", []))
        names = [f"**`{k}`**" if k in required else f"`{k}`" for k in schema.get("properties", {})]
        lines.extend(
            [
                f"## `{tool.name}`",
                "",
                (tool.description or "").strip().splitlines()[0],
                "",
                "Inputs — " + (", ".join(names) or "none"),
                "",
            ]
        )
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    output = render()
    if parser.parse_args().check:
        if REFERENCE.read_text(encoding="utf-8") != output:
            sys.exit("MCP tools changed. Regenerate docs/TOOLS.md and review the diff.")
    else:
        REFERENCE.write_text(output, encoding="utf-8")
