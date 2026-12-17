"""Authenticated file-queue client used by the MCP server."""

import json
import os
import secrets
import time
import uuid
from pathlib import Path

from bridge import lifecycle
from bridge.operations import QUEUE_READ_ONLY


HOME = Path(os.environ.get("RESOLVE_AI_BRIDGE_HOME", Path.home() / ".resolve-ai-bridge")).expanduser()
INBOX = HOME / "inbox"
OUTBOX = HOME / "outbox"
TOKEN_FILE = HOME / "token.txt"
HEARTBEAT_FILE = HOME / "agent.json"
# Per MCP process: bind edits to what this client last observed, not another
# client's latest heartbeat context. Assignment replaces the snapshot atomically.
_observed = None


class BridgeError(RuntimeError):
    pass


class BridgeOffline(BridgeError):
    pass


class BridgeTimeout(BridgeError):
    pass


class BridgeCallError(BridgeError):
    pass


def _ensure_dirs():
    for path in (HOME, INBOX, OUTBOX):
        lifecycle.private_directory(path)


def _token():
    value = os.environ.get("RESOLVE_AI_BRIDGE_TOKEN", "").strip()
    if value:
        return value
    try:
        return lifecycle.load_token(TOKEN_FILE)
    except OSError:
        # Unwritable home: direct attach still works; the queue will report a mismatch.
        return "rab_" + secrets.token_urlsafe(32)


def _read_json(path):
    last_error = None
    for attempt in range(4):
        try:
            with Path(path).open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError) as exc:
            # The Console heartbeat is replaced atomically. Lua-only installs
            # normally have no agent.json; absence isn't a partial write.
            if path == HEARTBEAT_FILE and isinstance(exc, FileNotFoundError):
                raise
            last_error = exc
            if attempt < 3:
                time.sleep(0.025)
    raise last_error


def _atomic_json(path, data):
    lifecycle.atomic_json(path, data)


def heartbeat(max_age=25.0):
    try:
        data = _read_json(HEARTBEAT_FILE)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        age = time.time() - float(data.get("time", 0))
    except (TypeError, ValueError, OverflowError):
        return None
    if not -10 <= age <= max_age:
        return None
    data["heartbeat_age_seconds"] = round(max(0.0, age), 2)
    return data


def require_online():
    data = heartbeat()
    if data is None:
        raise BridgeOffline(
            "The Resolve bridge worker is not running. On Free 21.1+, choose Workspace > Scripts > "
            "Resolve AI Bridge > Start AI Bridge (Lua), with transport mode auto or lua. "
            "On Python-enabled builds choose Start AI Bridge, or paste the line in "
            "~/.resolve-ai-bridge/console-command.txt into Workspace > Console (Py3)."
        )
    return data


def call(operation, params=None, timeout=30.0):
    global _observed
    worker = require_online()
    if worker.get("queue_protocol") != 2:
        raise BridgeCallError("Restart the updated Console worker before sending requests.")
    observed = _observed
    if operation not in QUEUE_READ_ONLY and (
        not observed or observed.get("session") != worker.get("session")
    ):
        raise BridgeCallError("Inspect status or timeline_overview in this client before editing.")
    _ensure_dirs()
    request_id = uuid.uuid4().hex
    request_path = INBOX / (request_id + ".json")
    response_path = OUTBOX / (request_id + ".json")
    request = {
        "id": request_id,
        "op": str(operation),
        "params": params or {},
        "token": _token(),
        "sent": time.time(),
        "deadline": time.time() + float(timeout),
        "context": (observed or {}).get("context"),
        "session": worker.get("session"),
    }
    _atomic_json(request_path, request)
    deadline = time.monotonic() + float(timeout)
    while time.monotonic() < deadline:
        if response_path.exists():
            try:
                response = _read_json(response_path)
                if (not isinstance(response, dict) or response.get("id") != request_id
                        or not isinstance(response.get("ok"), bool)
                        or (response["ok"] and response.get("session") != worker.get("session"))):
                    raise ValueError("invalid response identity or shape")
            except (OSError, ValueError) as exc:
                _observed = None
                raise BridgeCallError(
                    "Resolve returned an unreadable or mismatched reply for %s. Outcome unknown; "
                    "inspect the request record and Resolve before retrying." % request_id
                ) from exc
            finally:
                try:
                    response_path.unlink()
                except OSError:
                    pass
            if not response.get("ok"):
                raise BridgeCallError(response.get("error", "Resolve returned an unknown error."))
            _observed = None if response.get("recovery_record_pending") else {
                "context": response.get("context"), "session": response.get("session")
            }
            return response.get("result")
        time.sleep(0.06)
    _observed = None
    try:
        request_path.unlink()
    except OSError:
        pass
    raise BridgeTimeout(
        "Client timed out waiting for %s (%s) after %.0f seconds. This is not confirmed "
        "cancellation: an active native operation may still finish. Do not replay an edit; "
        "inspect the request record in requests/ and Resolve state."
        % (operation, request_id, timeout)
    )
