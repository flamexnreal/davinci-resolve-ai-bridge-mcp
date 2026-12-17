# Contributing

Use Python 3.10+ and Node 24. The dev container supports offline bridge
development with simulated projects. Live tests require a host running Resolve.

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
npm ci
python3 -m pre_commit install
```

On Windows activate the environment with `.venv\Scripts\Activate.ps1`.
Keep this development environment separate from your installed worker.

## Before a pull request

```sh
python3 -m pre_commit run --all-files
python3 scripts/tool_reference.py --check
npm run build
npx --no-install tsc --noEmit
python3 scripts/quality.py
node tools/check-package.mjs
npm audit --audit-level=high
```

Ruff checks correctness and naming across Python. Use `ruff format scripts`
for development scripts. Keep broad formatting changes out of editing fixes.
The quality check runs unittest with a 70% coverage floor and checks the
600,000-byte website budget. Use [testing guidance](docs/TESTING.md) for
live checks. Document simulated and live results separately.

## Triage

Use the bug or enhancement form. Label documentation-only changes
`documentation` and reproducible beginner tasks `good first issue`. Link
deferred work in source comments as `TODO(#123)`. Follow
[private reporting guidance](SECURITY.md) for security concerns.
