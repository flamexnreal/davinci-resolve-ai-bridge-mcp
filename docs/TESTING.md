# Testing

## v1.14.0 current Free checks

See [COMPATIBILITY.md](COMPATIBILITY.md) for live native-file Lua tests on macOS
Free 21.1.2.10. The previous socket/FFI prototype failed; the native file API
works without those libraries. The current connector keeps shared editing
operations in Python outside Resolve. Automated tests alone do not establish
compatibility on another Resolve build or platform.

`tests/test_lua_transport.py` exercises the actual Lua RPC/authentication module
in an optional Lua 5.1 interpreter, including HMAC vectors, invalid/replayed
requests, sessions, leases, expired deadlines and explicit truncation. Python
checks cover partial native file writes, private staged IPC slots, custom homes
and refusal to replay a failed Lua dispatch through another transport. The Lua
worker and Python client are tested with injected file contention. Windows CI
also checks replacement of a file held open by a real Windows read handle.

## Automated checks

Use Python 3.10+ with `requirements.txt` installed:

```bash
python3 -m unittest discover -s tests -v
node tools/check-package.mjs
npm run build
python3 tools/doctor.py
```

The standard-library unit tests use in-memory Resolve API doubles and synthetic PCM. `tests/test_fusion.py` drives the Fusion effects against an in-memory comp; with the optional `lupa` package installed (`python3 -m pip install lupa`) it also runs generated Lua and checks where the keyframes land. It prefers LuaJIT when that runtime is available and otherwise uses the Lua runtime bundled with lupa. Without `lupa` those Lua cases skip. A simulated comp is not a live Fusion page. MCP-specific tests use the actual installed MCP SDK, with an isolated bridge home. Tests never invoke live editing or publishing. The package check validates a real temporary tarball, including requirements.txt and excluding website runtime dependencies/assets and Python cache files. Per-folder `.npmignore` rules keep caches out even after running tests.

The doctor is a separate installed-runtime diagnostic. It can make a read-only status round trip to Resolve. A missing/stopped Console worker is a runtime warning, not proof of a code failure.

Retention regressions cover Lua-only operation cleanup, bounded cleanup frequency,
and 30-day retention of both crashed `running` records and explicit `unknown`
outcomes. Transport regressions ensure pinned direct mode never dispatches to
a worker or reports one as its active route. These checks use temporary runtimes
and simulated Resolve objects.

## Measuring timeline reads offline

Install the optional test dependency `lupa` (with `lupa.luajit21`) in your
development environment, not in Resolve. From the checkout under test run:

```sh
python3 tests/benchmark_reads.py --clips 50 --runs 5
```

Use the same script, interpreter, dependencies, clip count and machine for both
revisions. When testing an older checkout, invoke the updated script by absolute
path while in that checkout. Compare `result_sha256` first, then `rpcs` and
`median_ms`. The fixture exercises the Python MCP wrappers, on-disk signed
requests and Lua handler with synthetic Resolve objects. There is one warmup.
It excludes native editor calls and polling latency; it is not a live speedup.
For integration, compare a full overview with concatenated pages on an unchanged
scratch timeline. Verify an older worker still accepts ordinary reads, restart
the updated menu worker, and check mixed video, audio, subtitle and Fusion clips.

## Shell installer regressions

`tests/test_bootstrap.py` runs the actual `install.ps1` and `install.sh` against temporary ZIP/tar fixtures and a harmless Python installer. It covers the current archive folder name, renamed folders, Python/downloader fallbacks, argument forwarding, invalid archives, failed downloads, nonzero installer exits, and temporary-file cleanup. PowerShell also checks the documented `Invoke-Expression` route and restores the caller's working folder. Downloads are mocked; extraction and Python execution are real. No Resolve files or client settings are changed.

These tests run with the full unittest suite. PowerShell cases run when `pwsh` or Windows PowerShell is available; otherwise they skip. To use a temporary PowerShell executable, set `RESOLVE_BRIDGE_TEST_POWERSHELL` to its absolute path. POSIX Bash cases skip on Windows. PowerShell is a test tool, not an added bridge dependency. These checks do not substitute for a live Windows/Resolve installation test.

Client registration tests redirect the home folder and Windows profile paths
(`APPDATA`, `LOCALAPPDATA`, `USERPROFILE`) into temporary directories. A
regression verifies that an existing Claude Desktop config and its backup
files outside the fixture are untouched.

## Manual Resolve Free integration checklist

Use a disposable project/timeline with short media. Start the Console worker, then refresh your MCP client. Do not use valuable edits for first-run integration testing.

1. Confirm `resolve_status` reports DaVinci Resolve (Free), then inspect `bridge_capabilities` and `timeline_overview`.
2. On a timeline starting at 01:00:00:00, request a source `timeline_frame` at the playhead. Confirm it is visible as an image and labeled source-only.
3. Place adjacent clips and target the exact cut frame. Confirm `get_clip_transform(item_id="playhead")` selects the right-hand clip.
4. Call `preview_timeline`, edit a static transform, then compare the original and preview by timeline IDs. Confirm the original remains untouched.
5. Split a normal-rate clip with a simple grade. Inspect both halves and the retained checkpoint. On a disposable duplicate, delete the last clip on a track and confirm the bridge reports it removed. Use Resolve manually for Fusion clips, speed changes or advanced clip metadata.
6. On a clip with a pre-existing Fusion effect, use `change_clip_speed(speed=0.75)` then `speed=1`. Confirm the existing effect chain remains connected. Reset does not claim ownership of legacy/user TimeSpeed nodes.
7. Analyze stereo audio, trailing silence, and a trimmed source range. Confirm each channel's peak is visible and exported WAV duration matches the selection.
8. On one isolated dialogue clip or aligned AV pair, call `review_silence`. Audition yellow markers. Pass only accepted marker IDs to `apply_silence_cuts`. Confirm the original is intact and the preview closes the selected gaps. Check audio gain, fades and sync manually.
9. Move/trim a clip after creating review markers. Confirm applying the stale markers is refused.
10. Supply delivery dimensions to `project_health`; verify mismatch findings. Treat track gaps and disabled clips as informational until reviewed. On a UHD-plus or above-60 fps timeline, confirm the Free limit findings appear.
11. On a clip with your own Fusion node (for example a Glow), apply `animate_zoom`, then `apply_blur_effect` with a `mask_name`, then `apply_spotlight_mask`. Confirm with `inspect_fusion` and the Fusion page that all three and your node are connected, and that the zoom keyframes start at the clip's first frame. Reset each effect and confirm your node stays connected.
12. Queue a short render, start it with approval, and follow it with `render_status` until it reports complete.

Record Resolve version, edition, OS, decoder, result, and limitations in the release notes. A passing mock test is not a claim of live Free-version validation.

## Reliability regressions

`tests/test_reliability.py` uses mocks and temporary runtime directories: no native Resolve imports or live project edits. It covers uncertain direct dispatch, safe pre-dispatch fallback, deadline rejection, context changes, concurrent clients, duplicate records, busy heartbeat/client timeout and installer failure/interruption. Run the full unittest suite and npm package/build checks. Doctor `--offline` checks installation without contacting Resolve.

Manual Free verification remains required on a disposable project: run a job longer than 25 seconds, observe busy heartbeats and eventual completion after client timeout, queue edits from two clients then switch timelines/projects, confirm stale work is rejected, and restart after an interrupted job to inspect its durable record. Do not use a production project for these checks. Also validate update/recovery on macOS, Windows and Linux. Native calls holding the GIL, UI changes during execution and power-loss filesystem durability are outside mock guarantees.


## One-click startup validation

`tests/test_startup.py` covers real cross-process OS locking, crash lock release,
legacy-worker exclusion, startup/install exclusion, main-thread Console output,
non-blocking Console startup, duplicate starts, authenticated session-bound Stop,
and Stop waiting for active work. Native Resolve objects are mocked in these tests.

Live checked on 2026-09-06: macOS, Resolve **Free 21.0.3.7**, Python **3.14.6**,
with an empty open project. No timeline edits or rendering were needed:

- A Workspace > Scripts invocation receives working injected Resolve objects.
- It runs as `fuscript`, a child of Resolve, and normally exits when the script returns.
- Start AI Bridge starts the updated queue worker without opening/pasting into Py3.
- A real authenticated `status` request succeeds; repeated Start retains one session/PID.
- Stop from the menu removes the heartbeat and ends the menu worker.
- Quit Resolve while the worker runs: both processes exit and the heartbeat is removed.
- Reopen Resolve/project and Start again: a new session serves a real status request.
- The Py3 Console fallback prints READY, returns control, serves status, and can be stopped from the menu.

The menu worker was about 44 MiB RSS in one idle snapshot (not a cross-platform
benchmark). No dependency or AI call was added. Existing queue polling remains;
Stop checks and a twice-per-second parent-lifetime check are the added recurring work.
Windows/Linux and other Resolve/Python builds have not been live-tested here.
This evidence validates startup/lifetime, not every editing operation.
