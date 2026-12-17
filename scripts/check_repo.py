"""Offline repository checks. Run at the root after staging new files."""

import ast
import re
import subprocess
import sys
from pathlib import Path


def check():
    files = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    for name in filter(None, files):
        path = Path(name)
        if not path.is_file():
            continue
        limit = 11 if name == "assets/demo.gif" else 1
        if path.stat().st_size > limit * 1024 * 1024:
            yield f"{name} exceeds {limit} MiB. Move large fixtures outside Git."
        if path.suffix not in {".lua", ".py", ".ts", ".tsx", ".js", ".mjs", ".sh", ".ps1"}:
            continue
        source = path.read_text(encoding="utf-8")
        for n, line in enumerate(source.splitlines(), 1):
            if re.match(r"^\s*(?:#|//|--)\s*(?:TODO|FIXME)\b(?!\(#\d+\))", line):
                yield f"{name}:{n} link the follow-up as TODO(#123)"
        if path.suffix != ".py":
            continue
        for node in ast.walk(ast.parse(source, filename=name)):
            if isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                root = module.split(".")[0]
                if name == "bridge/operations.py" and root not in sys.stdlib_module_names:
                    yield f"{name}:{node.lineno} keep operations standard library only"
                if root in {"fusionscript", "DaVinciResolveScript"} and name != "bridge/direct.py":
                    yield f"{name}:{node.lineno} native imports belong in direct.py"
    for doc in ("AGENTS.md", "README.md"):
        text = Path(doc).read_text(encoding="utf-8")
        for command in (
            "python3 -m unittest discover -s tests -v",
            "node tools/check-package.mjs",
            "npm run build",
        ):
            if command not in text:
                yield f"{doc} missing CI command {command}"
        for target in re.findall(r"\]\(([^)# :]+)(?:#[^)]*)?\)", text):
            if not Path(target).exists():
                yield f"{doc} broken link {target}"


if __name__ == "__main__":
    errors = list(check())
    if errors:
        sys.exit("\n".join(errors))
