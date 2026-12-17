# Troubleshooting

Run `python3 tools/doctor.py` on macOS or `py tools/doctor.py` on Windows before changing files. With Resolve open it reports which transport is live and round-trips a real request.

## Resolve Free 21.1+ has no Py3 tab

Use **Workspace > Scripts > Resolve AI Bridge > Start AI Bridge (Lua)**.
The native-file Lua connector is live-tested on macOS Free **21.1.2.10**.
It uses Fusion's `OpenFile` and `RunScript` APIs instead of `dofile`, `io` or
FFI. Python runs only in the external MCP server. Reinstalling Python will not
restore the missing Py3 tab. Reinstall the bridge, restart Resolve, and refresh
your MCP server after upgrading from v1.13.1.

For Console fallback, select **Lua** and use `lua-console-command.txt` from the
runtime. Use **Stop AI Bridge (Lua)** to stop it after active work finishes.
If the menu entry is missing, run `python3 tools/doctor.py --offline` (Windows:
`py tools/doctor.py --offline`). Check **Workspace > Scripts Lua launcher**
and **Installed Lua worker** separately. An installed Python launcher alone
does not make the Lua entry available. Reinstall without `--no-menu`, then
fully quit and reopen Resolve so it scans the menu again.
Custom runtime folders work through their installed menu entries; the portable
Console line uses the default home unless Resolve has `RESOLVE_AI_BRIDGE_HOME` set.
For a new custom runtime, choose an empty directory. Setup and uninstall refuse
to replace or remove a directory they do not recognize as a bridge installation.
See [compatibility evidence](COMPATIBILITY.md) for measured scope and limitations.

## The One-Line Installer Downloads but Stops

Older shell installers expected the repository's previous folder name. Rerun the current [one-line install command](../README.md#option-b-one-line-shell-install); it now finds the extracted project by its `install.py` file. Download progress alone does not mean installation finished—wait for **INSTALL COMPLETE**.

On Windows, install **Python 3.10+**, reopen PowerShell, and retry. You can also double-click `install-windows.bat` in a complete downloaded project folder. Keeping that folder on D: is fine; the installer puts the menu scripts in Resolve's per-user script folder. After setup, fully quit and reopen Resolve and check **Workspace > Scripts > Resolve AI Bridge**, including **Utility**.

If setup still fails, share the final installer error and your Resolve version. Do not include your token or private client configuration.

## My AI Says The Bridge Is Offline

In this order:

1. Open DaVinci Resolve with a project.
2. Run doctor and read the **Direct attach to Resolve** line.
3. If it says the library loads but Resolve did not answer, check **Preferences > System > General > External scripting using**. For external scripting, **Local** is the normal setting. Resolve Free users should use Start AI Bridge without enabling external access.
4. If direct attach is unavailable, use **Start AI Bridge (Lua)** on Free 21.1+, or **Start AI Bridge** on Python-enabled builds. Confirm with `resolve_status`.
5. If that menu is missing, run the installer again and restart Resolve once. Resolve only scans for new menu scripts while it starts up.
6. As a fallback, use `lua-console-command.txt` in the **Lua** Console, or `console-command.txt` in **Py3** on Python-enabled builds.

## The Workspace > Scripts Menu Entry Is Missing

Resolve enumerates script folders at startup only.

1. Run `python3 install.py` again and read the path it prints.
2. Fully quit and reopen DaVinci Resolve.
3. Look under **Workspace > Scripts > Resolve AI Bridge**.

The launchers are installed here:

- macOS: `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/Resolve AI Bridge`
- Windows: `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\Resolve AI Bridge`
- Linux: `~/.local/share/DaVinciResolve/Fusion/Scripts/Utility/Resolve AI Bridge`

## Lua Worker Stays Busy on Windows

A short file lock can delay a Lua request. The updated bridge retries rejected
file replacements before delivery. It does not resend an edit after delivery.
If a tool reports that worker cleanup could not be confirmed, check **Bridge
Status (Lua)**, let the active operation's deadline pass, then inspect the
timeline before retrying. Restart Resolve if the worker remains unresponsive.

## Installed Console Worker Is Missing

Run the installer again from the complete downloaded repository. The required installed files are:

```text
~/.resolve-ai-bridge/ResolveConsole.py
~/.resolve-ai-bridge/bridge/operations.py
```

The downloaded repository folder may be renamed. Do not rename the installed files.

## Console Says Resolve's API Object Was Not Found

1. Confirm the command ran inside Resolve, not in a normal terminal.
2. Confirm the Console language tab is **Py3**.
3. Confirm a normal Resolve project is open.
4. Paste the exact line from `~/.resolve-ai-bridge/console-command.txt`.
5. Copy the full Console error into a private support request. Do not include the token.

## Resolve Becomes Unresponsive

The Console fallback starts a daemon worker and returns after a startup handshake capped at one second. The menu launcher instead keeps Resolve's separate `fuscript` process alive while it serves the same queue; that menu script may appear busy, but the editing UI remains usable. Choose **Stop AI Bridge** to stop either route. Stop takes effect after the current operation; it is not cancellation of an active edit. Closing Resolve ends its menu worker.

The launcher uses Resolve's injected API object, not a new external scripting connection or UIManager. On macOS Free 21.0.3.7, simply returning from a menu script kills its background worker. Also, printing from a worker thread can raise `PyCapsule_GetPointer` / `SystemError` on this build; the updated worker prints startup messages on the invoking thread. Reinstall the updated runtime and menu files if you still see the old clipboard instructions.

A duplicate start is refused using an OS lock at `~/.resolve-ai-bridge.worker-lock`; **do not delete this lock file** while a worker or installer is running. The OS releases the lock when its process exits, including after a crash. A new worker can replace a dead updated worker's stale heartbeat. Older workers without this lock must be stopped before upgrading. A sibling `.install-lock` prevents startup during an update.

## Console Worker Reports Stale

The MCP process treats the worker as offline when `agent.json` is missing or older than 25 seconds. That is expected after Resolve quits, and harmless when direct attach is in use.

1. Keep Resolve open.
2. Run **Bridge Status** from the Workspace > Scripts menu.
3. Run **Start AI Bridge** again. It reports an existing worker rather than starting a second one. A held lock can also mean an unresponsive/busy worker; inspect status and logs before restarting Resolve.
4. Run doctor again.

## Token Mismatch or Authentication

The bridge uses a private local token file stored at `~/.resolve-ai-bridge/token.txt` (chmod `0600`).
Both the MCP server and Resolve Console worker read the same file automatically, so no token needs to be typed or configured in your AI client.

If you previously hardcoded an old `RESOLVE_AI_BRIDGE_TOKEN` in your AI client's MCP configuration, remove just that entry from `env`. Keep `RESOLVE_AI_BRIDGE_HOME` if you use a custom runtime folder. The server will read the local token file automatically.

Rotate a leaked token with:

```bash
python3 install.py --rotate-token
```

## MCP Server Does Not Appear

- Use absolute paths from the generated `mcp-config.json`.
- Preserve valid JSON commas and braces when merging with existing servers.
- Confirm the private venv Python exists.
- Fully restart the AI client after changing its MCP config.
- Check the AI client's MCP log for the first Python exception.

Do not run `bridge/server.py` in a visible terminal and type into it. The AI client starts it and communicates over stdio.

## An Image Only Lasts One Frame

The image was appended as ordinary footage. Use `add_image` with `duration_seconds`, then read `actual_duration_frames` in the reply.

If Resolve shortens the still anyway, raise **Preferences > Editing > Standard still duration** and try again. `add_image` reports when this happened rather than reporting a false success.

## An Image Is Not Visible

It is probably underneath your footage. Put overlays on `track_index` 2 or higher, then confirm with `timeline_overview` that the item label is `V2.x` and that the clip is enabled.

## insert_title Reports text_set false

Setting a title's text through the scripting API is not supported on every Resolve build. Type the text in the Inspector, or build the title in Remotion and import the rendered clip.

## An Edit Tool Returns An Error

Resolve rejected the operation. Call `timeline_overview` again and check the open timeline, ids, frame rate, and permissions. Do not assume the edit happened.

Some Resolve APIs differ by version. Include the Resolve version, operating system, exact tool call, returned error, and a redacted `logs/agent.log` when reporting a bug.

## Forcing A Transport While Testing

```bash
RESOLVE_AI_BRIDGE_MODE=console python3 tools/doctor.py
RESOLVE_AI_BRIDGE_MODE=direct python3 tools/doctor.py
RESOLVE_AI_BRIDGE_MODE=lua python3 tools/doctor.py
```

Set the same variable in your MCP entry's `env` block to pin one route permanently.
Pinned direct mode reports offline when direct attach is unavailable; it never
dispatches to a worker. Use `auto` to allow automatic transport selection and
pre-dispatch fallback.

## Remotion Command Is Not Found

1. Install the current Node.js LTS release.
2. Close and reopen the terminal.
3. Confirm `node --version` and `npm --version` work.
4. Run Remotion commands from the Remotion project folder, not the Resolve Console.

## New tools are missing after an update

Reinstall from the updated checkout, then restart/refresh the MCP server in your AI client. The running Console worker reloads operations per request, but clients cache tool schemas. `resolve_status` can work without a timeline; timeline tools require one.

## Free frame capture needs a decoder

Install the optional private binary with `python3 install.py --with-ffmpeg`, or provide ffmpeg on PATH. A custom absolute binary path can be provided through RESOLVE_AI_BRIDGE_FFMPEG. Source fallback cannot show timeline effects; use the actual Resolve viewer to verify those when composite export is unavailable.

## Split or cleanup refuses a clip

Reconstruction is restricted where source timing or effect preservation is uncertain. Use Resolve's manual razor for Fusion clips, retimed/mixed-rate material, or complex linked edits. Checkpoint/preview names are returned for recovery. Never delete the original/checkpoint before reviewing the result.

## Speed reset does not remove an older TimeSpeed node

The updated bridge only resets nodes tagged as its own. User-made and older untagged TimeSpeed nodes are preserved because their ownership cannot be determined safely. Inspect/remove the old node manually if appropriate. Reverse mapping is not verified and is refused.

## A Fusion effect replaced another, or a blur did nothing

Before 1.13.0, each Fusion effect rewired the clip on its own: a new zoom could cut out a blur, a spotlight could cut out a zoom, and a blur with the default name was never connected. Apply any one effect again with 1.13.0 or later: the bridge reconnects every bridge effect it finds (including ones named `AIBridge...` by older versions) in one chain, without moving your own nodes. Check the result with `inspect_fusion`.

If a bridge effect sits before one of your own Fusion nodes, it is left where it is and reported in `left_in_place`. Resetting it there is refused so your chain is not broken; remove it on the Fusion page instead.

## Effect frames are refused as outside the clip

Fusion effect frames count from the clip's first frame. A clip starting at timeline frame 1000 with 120 frames accepts `start_frame` 0 to 119. Pass `timeline_start_frame` / `timeline_end_frame` (or keyframe `timeline_frame`) to give absolute timeline frames instead.

## Existing client configuration was not updated

Malformed JSON or an unexpected structure is preserved rather than overwritten. Fix the existing configuration, then rerun setup. Successful merges create a timestamped .backup file next to the original.

## Unknown outcome, busy worker, or stale context

Do not repeat an edit after a client timeout or direct-dispatch connection failure. A native operation may already have applied it or may still be running. The timeout includes the queue request ID; inspect `requests/<id>.json` under the runtime and fresh Resolve state. `running` after a crash is uncertain, not confirmed cancellation. `failed` can include partial edits: inspect the error and timeline. A heartbeat's `busy`/`state` fields describe the worker, while project/timeline details remain cached during jobs. Expired work is rejected before dispatch. Session/context errors require restarting outdated workers or inspecting the intended timeline before submitting a new request.

## Interrupted installation or rollback

Quit MCP clients and use **Stop AI Bridge (Lua)** or **Stop AI Bridge** before updating, uninstalling, or recovering. Let any active operation finish first. A fresh worker heartbeat or held operation lock blocks setup and uninstall.

If the installer was killed, first verify no install or uninstall process remains, then remove the sibling `.resolve-ai-bridge.install-lock` directory and rerun installation. If the runtime is missing, the installer restores `.resolve-ai-bridge.previous` before staging again. For manual rollback, move the current runtime aside and rename `.resolve-ai-bridge.previous` to `.resolve-ai-bridge`. Retain both directories until verified. Earlier backups have timestamp suffixes. Abandoned `.stage-*` directories can be removed after recovery.

The private environment is invoked through its Python executable (`python -m pip` for maintenance); generated standalone dependency scripts can retain staging paths. Stop/restart clients and the Console worker after activation. `--skip-deps` is for file/setup diagnostics, not a verified usable MCP installation. Client/menu setup failures after activation do not roll back runtime files; rerun setup. Use `python3 tools/doctor.py --offline` to avoid all Resolve calls.

### Share request counts without sending a journal

Run `python3 tools/request_metrics.py` from the checkout. This read-only
diagnostic prints a JSON summary of retained Lua and Console requests.
It excludes IDs, paths, results, arguments and error text. It sends nothing.
Direct calls have no queue records. Counts exclude pruned records, and
malformed files and files over 4 MiB are counted separately. If a request
is running or its outcome is unknown, inspect Resolve before retrying.

For a shareable log, run `python3 tools/doctor.py --offline --jsonl`.
Each JSON line reports a check name and outcome or summary counts. The
formatter drops paths, exception messages and config details. An offline
round trip is marked skipped. The usual doctor command stays human-readable.

For local monitoring, `python3 tools/request_metrics.py --prometheus`
prints gauges in Prometheus text format. Counts reflect retained records
and can decrease after cleanup. A value of 1 for
`resolve_bridge_inspect_before_retry` means a request is running or its
outcome is unknown. Inspect the timeline before repeating an edit.
Both commands run on demand and send no diagnostics to a server.
