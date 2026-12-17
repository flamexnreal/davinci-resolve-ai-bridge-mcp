import errno
import functools
import hashlib
import hmac
import importlib.util
import io
import json
import operator
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from bridge import client, lifecycle, lua_transport, transport

try:
    from lupa.lua51 import LuaRuntime
except ImportError:
    LuaRuntime = None

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "rab_" + "test-only-token-" * 4


def envelope(value):
    payload = lua_transport._canonical(value)
    return {"payload": payload, "signature": hmac.new(TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()}


def sharing_violation():
    error = PermissionError(errno.EACCES, "simulated Windows sharing violation")
    error.winerror = 5
    return error


@unittest.skipIf(LuaRuntime is None, "optional lupa Lua 5.1 test runtime unavailable")
class LuaProtocolTests(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        mask = 0xffffffff
        # The portable Lua 5.1 wheel has no LuaJIT bit module. Supply its integer
        # semantics for these tests; the real Resolve host supplies bit itself.
        self.lua.globals().bit = self.lua.table_from({
            "band": lambda *v: functools.reduce(operator.and_, (int(n) & mask for n in v)),
            "bxor": lambda *v: functools.reduce(operator.xor, (int(n) & mask for n in v)),
            "bnot": lambda v: (~int(v)) & mask,
            "rshift": lambda v, n: (int(v) & mask) >> int(n),
            "ror": lambda v, n: (((int(v) & mask) >> (int(n) % 32)) |
                                 ((int(v) & mask) << ((32 - int(n)) % 32))) & mask,
            "tohex": lambda v: "%08x" % (int(v) & mask),
        })
        self.modules = {}
        self.lua.globals().require = lambda name: self.modules[name]
        for name in ("json_raw", "sha256", "rpc"):
            self.modules[name] = self.lua.execute((ROOT / "agent/lua" / (name + ".lua")).read_text())
        self.rpc, self.json = self.modules["rpc"], self.modules["json_raw"]
        self.resolve = self.lua.execute('''
            local value={count=0}
            function value:GetVersionString() return "21.1.2.10" end
            function value:Increment(v) self.count=self.count+v; return self.count end
            function value:Items() return {1,2,3} end
            return setmetatable(value,{__resolve_object=true})
        ''')
        self.ops = self.rpc.new_ops(self.resolve, self.lua.table())
        self.nonces = self.rpc.new_nonces(60)
        self.config = self.lua.table_from({"token": TOKEN, "auth_clock_skew_seconds": 60})
        self.transaction = "transaction-for-tests-0001"

    def request(self, op, args=None, **changes):
        value = {"protocol": "1.0", "id": os.urandom(16).hex(), "timestamp": int(time.time()),
                 "nonce": os.urandom(16).hex(), "operation": op, "arguments": args or {},
                 "deadline": time.time() + 30, "expected_session": self.ops.session,
                 "transaction": self.transaction}
        value.update(changes)
        value["signature"] = hmac.new(TOKEN.encode(), lua_transport._canonical(value).encode(), hashlib.sha256).hexdigest()
        return value

    def process(self, request):
        result = self.rpc.process(lua_transport._canonical(request), self.ops, self.config, self.nonces)
        return json.loads(self.json.encode(result))

    def begin(self):
        result = self.process(self.request("begin_operation", {"deadline": time.time() + 30}))
        self.assertTrue(result["ok"], result)

    def test_read_fields_signed_lease_and_scalar_defaults(self):
        handle = self.ops.mint(self.ops, self.lua.execute("""
            local media = {GetUniqueId=function() return "source" end,
                           GetClipProperty=function(_, key) assert(key == 'File Path'); return "movie.mov" end}
            return {GetName=function() return 'Shot 🌁' end, GetStart=function() return 0 end,
                    GetClipEnabled=function() return false end, GetClipColor=function() return nil end,
                    GetMediaPoolItem=function() return media end}
        """), "fake")
        args = {"targets": [handle], "fields": ["GetName", "GetStart", "GetClipEnabled", "GetClipColor",
                                                "GetUniqueId", "GetMediaPoolItem.GetUniqueId", "GetMediaPoolItem.FilePath"]}
        self.assertEqual(self.process(self.request("read_fields", args))["error"]["code"], "lease_mismatch")
        self.assertTrue(self.process(self.request("health"))["result"]["read_fields_v1"])
        self.begin()
        request = self.request("read_fields", args)
        result = self.process(request)
        self.assertEqual(result["result"]["rows"], [["Shot 🌁", 0, False, None, {"unavailable": True}, "source", "movie.mov"]])
        self.assertEqual(self.process(request)["error"]["code"], "replayed_request")
        for changes, reason in (({"transaction": "other"}, "lease_mismatch"),
                                ({"deadline": time.time() - 1}, "expired"),
                                ({"expected_session": "old"}, "session_changed")):
            self.assertEqual(self.process(self.request("read_fields", args, **changes))["error"]["code"], reason)

    def test_read_fields_rejects_edits_stale_handles_bad_sizes_and_unexpected_objects(self):
        self.begin()
        handle = self.ops.mint(self.ops, self.resolve, "fake")
        bad = self.lua.execute("""
            return {GetStart=function() error("unavailable") end, GetName=function() return {1, 2} end}
        """)
        bad_handle = self.ops.mint(self.ops, bad, "fake")
        for targets, fields, code in (
                ([handle], ["Increment"], "method_not_allowed"),
                ([handle], ["__class__"], "method_not_allowed"),
                (["h:stale"], ["GetName"], "stale_handle"),
                (["resolve"], ["GetName"], "invalid_arguments"),
                ([handle] * 33, ["GetName"], "invalid_arguments"),
                ([handle], ["GetName"] * 13, "invalid_arguments"),
                ([], ["GetName"], "invalid_arguments"),
                ([handle], {}, "invalid_arguments"),
                ([bad_handle], ["GetStart"], "resolve_raised"),
                ([bad_handle], ["GetName"], "invalid_result")):
            with self.subTest(code=code):
                reply = self.process(self.request("read_fields", {"targets": targets, "fields": fields}))
                self.assertEqual(reply["error"]["code"], code)
        self.assertEqual(self.resolve.count, 0)

    def test_sha_and_hmac_vectors(self):
        for message in ("", "abc", "hello 🦊 é" * 10):
            self.assertEqual(self.modules["sha256"].sha256(message), hashlib.sha256(message.encode()).hexdigest())
            self.assertEqual(self.modules["sha256"].hmac_sha256(TOKEN, message),
                             hmac.new(TOKEN.encode(), message.encode(), hashlib.sha256).hexdigest())

    def test_unsigned_or_wrong_key_cannot_mutate(self):
        self.begin()
        request = self.request("call", {"target": "resolve", "method": "Increment", "args": [1]})
        request["signature"] = "0" * 64
        self.assertEqual(self.process(request)["error"]["code"], "unauthorized")
        self.assertEqual(self.resolve.count, 0)

    def test_valid_call_is_not_replayed(self):
        self.begin()
        request = self.request("call", {"target": "resolve", "method": "Increment", "args": [1]})
        self.assertTrue(self.process(request)["ok"])
        self.assertEqual(self.process(request)["error"]["code"], "replayed_request")
        self.assertEqual(self.resolve.count, 1)

    def test_duplicate_fields_cannot_change_a_captured_signed_request(self):
        self.begin()
        request = self.request("call", {"target": "resolve", "method": "Increment", "args": [1]})
        self.assertTrue(self.process(request)["ok"])
        # Prepend a different nonce and edit, preserving the signed values at the end.
        forged = ('{"nonce":"forged-nonce-0001","arguments":'
                  '{"target":"resolve","method":"Increment","args":[100]},'
                  + lua_transport._canonical(request)[1:])
        result = self.rpc.process(forged, self.ops, self.config, self.nonces)
        self.assertEqual(json.loads(self.json.encode(result))["error"]["code"], "invalid_json")
        self.assertEqual(self.resolve.count, 1)

    def test_full_nonce_cache_still_rejects_replays(self):
        self.nonces.limit = 1
        self.assertTrue(self.nonces.check_and_add(self.nonces, "original", 100))
        self.assertEqual(self.nonces.check_and_add(self.nonces, "new", 100), (False, "nonce_capacity"))
        self.assertEqual(self.nonces.check_and_add(self.nonces, "original", 100), (False, "replayed_request"))
        self.assertTrue(self.nonces.check_and_add(self.nonces, "new", 221))

    def test_json_handles_raw_del_and_rejects_invalid_utf8(self):
        for value in (b'"\x7f"', '"é 🦊"'.encode()):
            parsed = self.json.parse(value)
            self.assertEqual(json.loads(self.json.canonical(parsed)), json.loads(value))
        for value in (b'"\xf0"', b'"\xc0\x80"', b'"\\ud800"', b'{"x": 1, "\\u0078": 2}'):
            node, error = self.json.parse(value)
            self.assertIsNone(node, error)
        self.assertEqual(json.loads(self.json.encode_string(b"partial \xf0")), "partial \ufffd")

    def test_session_lease_and_deadline_are_checked_before_mutation(self):
        args = {"target": "resolve", "method": "Increment", "args": [1]}
        self.assertEqual(self.process(self.request("call", args))["error"]["code"], "lease_mismatch")
        self.begin()
        for change, code in (({"expected_session": "old"}, "session_changed"),
                             ({"transaction": "other"}, "lease_mismatch"),
                             ({"deadline": time.time() - 1}, "expired"),
                             ({"timestamp": int(time.time()) - 120}, "stale_request")):
            self.assertEqual(self.process(self.request("call", args, **change))["error"]["code"], code)
        self.assertEqual(self.resolve.count, 0)

    def test_finish_releases_lease_and_handles(self):
        self.begin()
        self.assertTrue(self.process(self.request("finish_operation"))["ok"])
        self.assertIsNone(self.ops.transaction)
        result = self.process(self.request("get_attribute", {"target": "resolve", "name": "Increment"}))
        self.assertEqual(result["error"]["code"], "lease_mismatch")

    def test_expired_lease_cannot_dispatch_with_a_new_request_deadline(self):
        self.begin()
        self.ops.transaction_deadline = time.time() - 2
        result = self.process(self.request("call", {"target": "resolve", "method": "Increment", "args": [1]}))
        self.assertEqual(result["error"]["code"], "lease_mismatch")
        self.assertIsNone(self.ops.transaction)
        self.assertEqual(self.resolve.count, 0)

    def test_lost_begin_reply_releases_only_its_lease_without_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "token.txt").write_text(TOKEN)
            save = lifecycle.atomic_json
            read = lua_transport.LuaClient._read_reply
            requests = []

            def publish(path, data, *args, **kwargs):
                save(path, data, *args, **kwargs)
                if path.name != "lua-inbox.json":
                    return
                requests.append(data)
                reply = json.dumps(envelope(self.process(data))) + "\n"
                (home / "lua-outbox.json").write_text(reply)

            def read_reply(connection, request_id):
                if requests[-1]["operation"] == "begin_operation":
                    self.assertEqual(self.ops.transaction, requests[-1]["transaction"])
                    raise lua_transport._ReplyFailure("simulated missing begin reply")
                return read(connection, request_id)

            with patch.object(client, "HOME", home), patch.object(lua_transport, "_observed", None), \
                    patch.object(lua_transport, "_last_cleanup", (None, 0.0)), \
                    patch.object(lifecycle, "atomic_json", side_effect=publish), \
                    patch.object(lua_transport.LuaClient, "_read_reply", read_reply):
                with self.assertRaisesRegex(client.BridgeCallError, "dispatch not started"):
                    lua_transport.call("status")
            self.assertEqual([request["operation"] for request in requests],
                             ["health", "begin_operation", "finish_operation"])
            self.assertEqual(requests[1]["transaction"], requests[2]["transaction"])
            self.assertEqual(requests[1]["expected_session"], requests[2]["expected_session"])
            self.assertIsNone(self.ops.transaction)
            self.assertFalse((home / "requests").exists())

    def test_blocked_inbox_writes_do_not_replay_edits_or_strand_the_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "token.txt").write_text(TOKEN)
            replace = os.replace
            blocked = {}
            received = []

            def publish(source, destination):
                if Path(destination).name != "lua-inbox.json":
                    return replace(source, destination)
                raw = Path(source).read_bytes()
                request = json.loads(raw)
                operation = request["operation"]
                if operation in ("call", "finish_operation") and operation not in blocked:
                    blocked[operation] = raw
                    raise sharing_violation()
                if operation in blocked and operation not in received:
                    self.assertEqual(raw, blocked[operation])
                replace(source, destination)
                received.append(operation)
                (home / "lua-outbox.json").write_text(json.dumps(envelope(self.process(request))) + "\n")

            class ProbeOperations:
                def __init__(self, get_resolve, **kwargs):
                    self.resolve = get_resolve()

                def queue_context(self):
                    return {"project_id": "p", "timeline_id": "t"}

                def dispatch(self, operation, params):
                    return {"count": self.resolve.Increment(1)}

            with patch.object(client, "HOME", home), patch.object(lua_transport, "_observed", None), \
                    patch.object(lua_transport, "_last_cleanup", (None, 0.0)), \
                    patch.object(lua_transport, "ResolveOperations", ProbeOperations), \
                    patch.object(lifecycle, "_WINDOWS", True), patch.object(os, "replace", side_effect=publish):
                self.assertEqual(lua_transport.call("status"), {"count": 1})
                self.assertIsNone(self.ops.transaction)
                self.assertEqual(lua_transport.call("status"), {"count": 2})
            self.assertEqual(received.count("call"), 2)
            self.assertEqual(received.count("finish_operation"), 2)
            self.assertEqual(set(blocked), {"call", "finish_operation"})

    def run_worker_with_native_slots(self, maintenance_after_heartbeat=False, owner=None):
        files = {name: (ROOT / "agent/lua" / name).read_text(encoding="utf-8")
                 for name in ("json_raw.lua", "sha256.lua", "rpc.lua")}
        files.update({"token.txt": TOKEN, "lua-agent.json": "", "lua-inbox.json": "{}"})
        self.lua.globals().files = self.lua.table_from(files)
        self.lua.globals().BRIDGE_HOME = "fixture"
        self.lua.globals().maintenance_after_heartbeat = maintenance_after_heartbeat
        self.lua.execute('''
            opens, writes, messages = 0, {}, {}
            fusion = {data = {}}
            function fusion:GetData(key) return self.data[key] end
            function fusion:SetData(key, value) self.data[key] = value end
            function fusion:OpenFile(path, mode)
              local key = path:match("[^/]+$")
              if files[key] == nil then return nil end
              if mode == 2 then
                opens = opens + 1
                if opens <= 2 then return nil end
              end
              local offset = 1
              return {
                Close = function() end, Flush = function() return true end,
                GetFileSize = function() return #files[key] end,
                ReadLine = function()
                  if offset > #files[key] then return nil end
                  local eol = files[key]:find("\\n", offset, true) or #files[key] + 1
                  local line = files[key]:sub(offset, eol - 1)
                  offset = eol + 1
                  return line
                end,
                WriteLine = function(_, value)
                  writes[#writes + 1] = value
                  files[key] = value
                  return true
                end
              }
            end
            bmd = {getpid = function() return 123 end, wait = function(seconds)
              if seconds == 0.005 then fusion:SetData("ResolveAIBridge.NativeSession", nil) end
            end, direxists = function(path)
              return path == "fixture.install-lock" and maintenance_after_heartbeat and #writes > 0
            end}
            resolve = {GetVersionString = function() return "21.1.2.10" end,
                       GetProductName = function() return "DaVinci Resolve" end}
            print = function(message) messages[#messages + 1] = message end
        ''')
        if owner:
            self.lua.execute('fusion:SetData("ResolveAIBridge.NativeSession", "existing")')
            if owner != "unknown":
                marker = self.lua.eval("tostring(fusion)") if owner == "current" else "old-app"
                self.lua.globals().fusion.data["ResolveAIBridge.NativeApp"] = marker
        self.lua.execute((ROOT / "agent/ResolveLua.lua").read_text(encoding="utf-8"))

    def test_new_runtime_recovers_stale_app_marker_but_preserves_current_worker(self):
        for owner in ("current", "unknown"):
            with self.subTest(owner=owner):
                self.run_worker_with_native_slots(owner=owner)
                self.assertIn("already running", self.lua.globals().messages[1])
                self.assertEqual(self.lua.globals().opens, 0)
        self.run_worker_with_native_slots(owner="previous")
        self.assertEqual(self.lua.globals().messages[1], "RESOLVE AI BRIDGE LUA READY")

    def test_worker_survives_a_temporarily_unavailable_native_write_slot(self):
        self.run_worker_with_native_slots()
        self.assertEqual(list(self.lua.globals().messages.values()), ["RESOLVE AI BRIDGE LUA READY"])
        self.assertEqual(self.lua.globals().opens, 3)
        heartbeat = json.loads(json.loads(self.lua.globals().writes[1])["payload"])
        self.assertTrue(heartbeat["active"])

    def test_worker_does_not_start_serving_during_runtime_maintenance(self):
        self.run_worker_with_native_slots(maintenance_after_heartbeat=True)
        lua = self.lua.globals()
        self.assertIn("install or uninstall is in progress", lua.messages[1])
        self.assertEqual(len(lua.messages), 1)
        heartbeat = json.loads(json.loads(lua.writes[2])["payload"])
        self.assertFalse(heartbeat["active"])
        self.assertEqual(heartbeat["served"], 0)

    def test_private_attributes_and_truncation_are_explicit(self):
        self.begin()
        result = self.process(self.request("get_attribute", {"target": "resolve", "name": "__secret"}))
        self.assertEqual(result["error"]["code"], "method_not_allowed")
        self.ops.max_items = 2
        result = self.process(self.request("call", {"target": "resolve", "method": "Items", "args": []}))
        self.assertTrue(result["result"]["truncated"])


class FileTransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        (self.home / "token.txt").write_text(TOKEN)
        lifecycle.atomic_json(self.home / "lua-outbox.json", {})

    def test_operations_clean_stale_records_without_losing_unknown_outcomes(self):
        records = self.home / "requests"
        records.mkdir()
        old = records / "old-completed.json"
        unknown = records / "unknown.json"
        for path, state in ((old, "completed"), (unknown, "unknown")):
            lifecycle.atomic_json(path, {"state": state})
            stamp = time.time() - 8 * 86400
            os.utime(path, (stamp, stamp))
        ops = Mock()
        ops.queue_context.return_value = {"project_id": "p", "timeline_id": "t"}
        ops.dispatch.return_value = {"online": True}
        with patch.object(client, "HOME", self.home), \
                patch.object(lua_transport.LuaClient, "health"), \
                patch.object(lua_transport.LuaClient, "request"), \
                patch.object(lua_transport, "ResolveOperations", return_value=ops), \
                patch.object(lua_transport, "_observed", None), \
                patch.object(lua_transport, "_last_cleanup", (None, 0.0)), \
                patch.object(lua_transport.time, "monotonic", side_effect=[10, 11, 611]), \
                patch.object(lifecycle, "prune_runtime", wraps=lifecycle.prune_runtime) as cleanup:
            self.assertEqual(lua_transport.call("status"), {"online": True})
            lua_transport.call("status")
            self.assertEqual(cleanup.call_count, 1)
            lua_transport.call("status")
            self.assertEqual(cleanup.call_count, 2)
        self.assertFalse(old.exists())
        self.assertTrue(unknown.exists())
        self.assertEqual(len(list(records.glob("*.json"))), 4)

    def test_batch_negotiation_older_workers_and_malformed_replies(self):
        connection = lua_transport.LuaClient(self.home)
        for flag in ({}, {"read_fields_v1": "1"}, {"read_fields_v1": True}):
            with patch.object(connection, "request", return_value=dict(flag, connected=True, session="worker")):
                connection.health()
            self.assertIs(connection.supports_read_fields, flag.get("read_fields_v1") is True)
        item = lua_transport._Proxy(connection, "h:item")
        for invalid in (None, {}, {"rows": []}, {"rows": [[]]}, {"rows": [[{}]]},
                        {"rows": [[{"unavailable": 1}]]}, {"rows": [[[]]]}):
            with self.subTest(invalid=invalid), patch.object(connection, "request", return_value=invalid) as send:
                with self.assertRaises(lua_transport._WireFailure):
                    list(connection.read_fields([item], {"GetName": ""}))
                send.assert_called_once()
        other = lua_transport._Proxy(lua_transport.LuaClient(self.home), "h:other")
        with patch.object(connection, "request") as send, self.assertRaises(lua_transport._WireFailure):
            list(connection.read_fields([other], {"GetName": ""}))
        send.assert_not_called()

    def test_bounded_batches_preserve_order_false_null_and_unavailable_without_caching(self):
        connection = lua_transport.LuaClient(self.home)
        clips = [lua_transport._Proxy(connection, "h:%s" % i) for i in range(65)]
        fields = {"GetName": "", "GetStart": 123, "GetLeftOffset": 0, "GetClipEnabled": True}

        def read(op, args):
            self.assertEqual(op, "read_fields")
            self.assertLessEqual(len(args["targets"]), 32)
            self.assertEqual(args["fields"], list(fields))
            return {"rows": [[key, None, {"unavailable": True}, False] for key in args["targets"]]}

        with patch.object(connection, "request", side_effect=read) as send:
            actual = list(connection.read_fields(clips, fields))
            self.assertEqual(send.call_count, 3)
            self.assertEqual(actual, [dict(GetName=clip._target, GetStart=None, GetLeftOffset=0,
                                           GetClipEnabled=False) for clip in clips])
            self.assertEqual(list(connection.read_fields(clips[:1], fields)), actual[:1])
            self.assertEqual(send.call_count, 4)

    def test_heartbeat_requires_signature_and_fresh_live_session(self):
        value = {"time": time.time(), "session": "current", "active": True}
        lifecycle.atomic_json(self.home / "lua-agent.json", envelope(value))
        self.assertTrue(lua_transport.probe(self.home)["connected"])
        for field in ({"time": time.time() - 60}, {"active": False}, {"session": None}):
            lifecycle.atomic_json(self.home / "lua-agent.json", envelope(dict(value, **field)))
            self.assertFalse(lua_transport.probe(self.home)["connected"])
        bad = envelope(value); bad["signature"] = "0" * 64
        lifecycle.atomic_json(self.home / "lua-agent.json", bad)
        self.assertFalse(lua_transport.probe(self.home)["connected"])

    def test_partial_reply_is_waited_for_without_resending_request(self):
        requests = []
        def worker():
            for _ in range(200):
                try:
                    request = json.loads((self.home / "lua-inbox.json").read_text())
                    break
                except (OSError, ValueError):
                    time.sleep(0.002)
            else:
                return
            requests.append(request["id"])
            reply = json.dumps(envelope({"id": request["id"], "ok": True, "result": {"ready": True}})) + "\n"
            with (self.home / "lua-outbox.json").open("w") as out:
                out.write(reply[:20]); out.flush(); time.sleep(0.02)
                out.write(reply[20:]); out.flush()
        thread = threading.Thread(target=worker)
        thread.start()
        self.addCleanup(thread.join)
        connection = lua_transport.LuaClient(self.home, timeout=2)
        self.assertEqual(connection.request("health"), {"ready": True})
        self.assertEqual(len(requests), 1)

    def test_valid_reply_without_final_newline_is_reread(self):
        connection = lua_transport.LuaClient(self.home, timeout=2)
        original_open = Path.open
        reads = []

        def open_file(path, mode="r", *args, **kwargs):
            if path != self.home / "lua-outbox.json" or mode != "rb":
                return original_open(path, mode, *args, **kwargs)
            request = json.loads((self.home / "lua-inbox.json").read_text())
            reads.append(request["id"])
            reply = json.dumps(envelope({"id": request["id"], "ok": True, "result": {"ready": True}}))
            return io.BytesIO((reply + ("\n" if len(reads) > 1 else "")).encode())

        with patch.object(Path, "open", open_file):
            self.assertEqual(connection.request("health"), {"ready": True})
        self.assertEqual(len(reads), 2)
        self.assertEqual(len(set(reads)), 1)

    def test_oversized_old_reply_does_not_abort_a_new_request(self):
        connection = lua_transport.LuaClient(self.home, timeout=2)
        original_open = Path.open
        reads = []

        def open_file(path, mode="r", *args, **kwargs):
            if path != self.home / "lua-outbox.json" or mode != "rb":
                return original_open(path, mode, *args, **kwargs)
            request = json.loads((self.home / "lua-inbox.json").read_text())
            reads.append(request["id"])
            if len(reads) == 1:
                return io.BytesIO(b"x" * 513)
            reply = envelope({"id": request["id"], "ok": True, "result": {"ready": True}})
            return io.BytesIO((json.dumps(reply) + "\n").encode())

        with patch.object(Path, "open", open_file), patch.object(lua_transport, "MAX_MESSAGE_BYTES", 512):
            self.assertEqual(connection.request("health"), {"ready": True})
        self.assertEqual(len(reads), 2)
        self.assertEqual(len(set(reads)), 1)

    def test_expired_publication_keeps_the_previous_inbox(self):
        inbox = self.home / "lua-inbox.json"
        lifecycle.atomic_json(inbox, {"id": "previous"})
        with patch.object(lifecycle, "_WINDOWS", True), \
                patch.object(os, "replace", side_effect=sharing_violation()) as replace, \
                patch.object(time, "time", side_effect=[100, 100, 101]), patch.object(time, "sleep"):
            with self.assertRaises(TimeoutError):
                lifecycle.atomic_json(inbox, {"id": "expired"}, deadline=100.1)
        replace.assert_called_once()
        self.assertEqual(json.loads(inbox.read_text()), {"id": "previous"})
        self.assertFalse(list(self.home.glob("*.tmp")))

    def test_request_size_limit_matches_the_published_encoding(self):
        connection = lua_transport.LuaClient(self.home, timeout=2)
        # Separators make the serialized inbox larger than the signed bytes.
        arguments = {"items": [0] * 200}
        with patch.object(lua_transport, "MAX_REQUEST_BYTES", 800):
            with self.assertRaisesRegex(lua_transport._WireFailure, "request size limit"):
                connection.request("call", arguments)
        self.assertFalse((self.home / "lua-inbox.json").exists())

    @unittest.skipUnless(os.name == "nt", "Windows file sharing semantics")
    def test_actual_windows_read_handle_temporarily_blocks_replacement(self):
        import ctypes
        from ctypes import wintypes

        inbox = self.home / "lua-inbox.json"
        lifecycle.atomic_json(inbox, {"id": "previous"})
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        # Open for reading without FILE_SHARE_DELETE, as a polling reader can.
        handle = kernel.CreateFileW(str(inbox), 0x80000000, 0x3, None, 3, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        replace = os.replace
        failures = []

        def release():
            nonlocal handle
            if handle is not None:
                kernel.CloseHandle(handle)
                handle = None

        def publish(source, target):
            try:
                return replace(source, target)
            except PermissionError as exc:
                failures.append(exc.winerror)
                release()
                raise

        self.addCleanup(release)
        with patch.object(os, "replace", side_effect=publish):
            lifecycle.atomic_json(inbox, {"id": "new"})
        self.assertEqual(len(failures), 1)
        self.assertEqual(json.loads(inbox.read_text()), {"id": "new"})

    def test_failed_finish_keeps_the_successful_result_and_warns(self):
        ops = Mock()
        ops.queue_context.return_value = {"project_id": "p", "timeline_id": "t"}
        ops.dispatch.return_value = {"online": True}

        def request(operation, arguments=None):
            if operation == "finish_operation":
                raise lua_transport._WireFailure("simulated cleanup failure")

        with patch.object(client, "HOME", self.home), patch.object(lua_transport, "_observed", None), \
                patch.object(lua_transport, "_last_cleanup", (None, 0.0)), \
                patch.object(lua_transport.LuaClient, "health"), \
                patch.object(lua_transport.LuaClient, "request", side_effect=request), \
                patch.object(lua_transport, "ResolveOperations", return_value=ops), \
                self.assertLogs("bridge.lua_transport", level="WARNING") as logs:
            result = lua_transport.call("status")
        self.assertTrue(result["online"])
        self.assertIn("busy", result["transport_warning"])
        self.assertIn("busy", logs.output[0])
        record = json.loads(next((self.home / "requests").glob("*.json")).read_text())
        self.assertEqual(record["state"], "completed")

    def test_terminal_journal_write_failure_preserves_success_and_running_record(self):
        ops = Mock()
        ops.queue_context.return_value = {"project_id": "p", "timeline_id": "t"}
        ops.dispatch.return_value = {"online": True}
        save = lifecycle.atomic_json

        def fail_final_write(path, data, **kwargs):
            if data.get("state") in ("completed", "failed"):
                raise OSError(errno.ENOSPC, "simulated full disk")
            return save(path, data, **kwargs)

        with patch.object(client, "HOME", self.home), patch.object(lua_transport, "_observed", None), \
                patch.object(lua_transport, "_last_cleanup", (None, 0.0)), \
                patch.object(lua_transport.LuaClient, "health"), \
                patch.object(lua_transport.LuaClient, "request"), \
                patch.object(lua_transport, "ResolveOperations", return_value=ops), \
                patch.object(lifecycle, "atomic_json", side_effect=fail_final_write), \
                self.assertLogs("bridge.lua_transport", level="WARNING"):
            result = lua_transport.call("status")
            self.assertIsNone(lua_transport._observed)
        self.assertTrue(result["online"])
        self.assertIn("could not save", result["transport_warning"])
        ops.dispatch.assert_called_once()
        record = json.loads(next((self.home / "requests").glob("*.json")).read_text())
        self.assertEqual(record["state"], "running")

    def test_auto_lua_dispatch_failure_never_replays_to_python(self):
        with patch.object(lua_transport, "probe", return_value={"connected": True}), \
             patch.object(lua_transport, "call", side_effect=client.BridgeCallError("outcome unknown")), \
             patch.object(transport, "direct_operations") as direct, patch.object(client, "call") as queue, \
             patch.dict(os.environ, RESOLVE_AI_BRIDGE_MODE="auto"):
            with self.assertRaisesRegex(client.BridgeCallError, "unknown"):
                transport.call("set_clip_transform", {"zoom": 2})
            direct.assert_not_called(); queue.assert_not_called()

    def test_forced_lua_without_a_worker_does_not_write_or_probe_direct(self):
        with patch.dict(os.environ, RESOLVE_AI_BRIDGE_MODE="lua"), \
                patch.object(lua_transport, "probe", return_value={"connected": False}), \
                patch.object(lua_transport, "call") as lua, patch.object(transport.direct, "probe") as direct, \
                patch.object(client, "call") as queue:
            with self.assertRaisesRegex(client.BridgeOffline, "No request was dispatched"):
                transport.call("status")
            self.assertIn("Start AI Bridge (Lua)", transport.offline_help())
            self.assertNotIn("Py3", transport.offline_help())
            lua.assert_not_called(); direct.assert_not_called(); queue.assert_not_called()

    def test_uncertain_reply_blocks_cleanup_mutations_too(self):
        connection = lua_transport.LuaClient(self.home)
        with patch.object(connection, "_request", side_effect=lua_transport._WireFailure("lost reply")) as send:
            with self.assertRaises(lua_transport._WireFailure):
                connection.request("call", {"method": "SetProperty"})
            with self.assertRaisesRegex(lua_transport._WireFailure, "halted"):
                connection.request("call", {"method": "SetCurrentTimeline"})
            self.assertEqual(send.call_count, 1)

    def test_partial_heartbeat_does_not_trigger_python_fallback(self):
        value = envelope({"time": time.time(), "session": "current", "active": True})
        path = self.home / "lua-agent.json"
        path.write_text('{"payload":')
        thread = threading.Thread(target=lambda: (time.sleep(0.01), path.write_text(json.dumps(value)+"\n")))
        thread.start(); self.addCleanup(thread.join)
        self.assertTrue(lua_transport.probe(self.home)["connected"])

    def test_staged_lua_paths_use_destination_and_private_slots(self):
        spec = importlib.util.spec_from_file_location("lua_installer", ROOT / "install.py")
        installer = importlib.util.module_from_spec(spec); spec.loader.exec_module(installer)
        stage = self.home / "stage"
        destination = self.home / "runtime with spaces"
        with patch.object(installer, "HOME", stage):
            installer.copy_runtime(runtime_home=destination)
        start = (stage / "ResolveLua.lua").read_text()
        literal = start.splitlines()[0].split(" = ", 1)[1]
        installed_home = json.loads(literal)
        self.assertEqual(installed_home, str(destination))
        self.assertNotIn(str(stage), installed_home)
        if LuaRuntime is not None:
            self.assertEqual(LuaRuntime().execute("return " + literal), str(destination))
        for name in ("lua-inbox.json", "lua-outbox.json", "lua-agent.json", "lua-stop.json"):
            if os.name != "nt":
                self.assertEqual((stage / name).stat().st_mode & 0o777, 0o600)
