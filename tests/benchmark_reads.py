"""Offline benchmark: actual Python MCP wrappers, signed file RPCs, LuaJIT, fake Resolve.

Run from the checkout to measure, using the same script and dependencies for
each revision. No Resolve installation, customer project or real token is used.
The worker responds synchronously, not on Resolve's normal polling interval.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

from lupa.luajit21 import LuaRuntime


def serve(root, home, clips):
    """Stand in only for Resolve's native file host and the project objects."""
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.globals().path = (root / "agent/lua/?.lua").as_posix()
    lua.globals().size = clips
    lua.globals().token = (home / "token.txt").read_text().strip()
    return lua.execute("""
        package.path = path
        local json, rpc, sha = require("json_raw"), require("rpc"), require("sha256")
        local function object(t) return setmetatable(t, {__resolve_object = true}) end
        local timeline, project, resolve, items = object({}), object({}), object({}), {}
        function resolve:GetProjectManager() return self end
        function resolve:GetCurrentProject() return project end
        function resolve:GetVersionString() return "test" end
        function resolve:GetProductName() return "DaVinci Resolve" end
        function project:GetName() return "benchmark" end
        function project:GetUniqueId() return "project-1" end
        function project:GetCurrentTimeline() return timeline end
        function timeline:GetName() return "timeline" end
        function timeline:GetUniqueId() return "timeline-1" end
        function timeline:GetCurrentTimecode() return "00:00:00:00" end
        function timeline:GetStartTimecode() return "00:00:00:00" end
        function timeline:GetStartFrame() return 0 end
        function timeline:GetEndFrame() return size * 24 end
        function timeline:GetSetting(k)
            return ({timelineFrameRate="24", timelineResolutionWidth="1920",
                     timelineResolutionHeight="1080"})[k]
        end
        function timeline:GetMarkers() return {} end
        function timeline:GetTrackCount(kind) return kind == "video" and 1 or 0 end
        function timeline:GetItemListInTrack(kind, index) return items end
        function timeline:GetTrackName() return "Video 1" end
        function timeline:GetIsTrackEnabled() return true end
        function timeline:GetIsTrackLocked() return false end
        for i=1,size do
            local clip, media = object({}), object({})
            function media:GetUniqueId() return "media-" .. i end
            function media:GetClipProperty(key) return nil end
            function clip:GetMediaPoolItem() return media end
            function clip:GetUniqueId() return "clip-" .. i end
            function clip:GetName() return "Shot " .. i end
            function clip:GetStart() return (i - 1) * 24 end
            function clip:GetEnd() return i * 24 end
            function clip:GetDuration() return 24 end
            function clip:GetLeftOffset() return 0 end
            function clip:GetRightOffset() return 0 end
            function clip:GetClipEnabled() return i % 10 ~= 0 end
            function clip:GetClipColor() return "" end
            function clip:GetSourceStartFrame() return 0 end
            function clip:GetSourceEndFrame() return 23 end
            function clip:GetProperty() return {ZoomX=1.0, ZoomY=1.0} end
            function clip:GetFusionCompCount() return 0 end
            items[i] = clip
        end
        local ops, nonces = rpc.new_ops(resolve, {}), rpc.new_nonces(60)
        local config = {token=token, auth_clock_skew_seconds=60}
        local function sign(data)
            local payload = json.encode(json.object(data))
            return json.encode(json.object({payload=payload,signature=sha.hmac_sha256(token,payload)}))
        end
        return function(request)
            if not request then return sign({time=os.time(),session=ops.session,active=true}) end
            return sign(rpc.process(request, ops, config, nonces))
        end
    """)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clips", type=int, default=50)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.clips <= 500 or not 1 <= args.runs <= 50:
        parser.error("Use 1–500 clips and 1–50 runs.")
    root = Path.cwd()
    sys.path.insert(0, str(root))
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory) / "bridge"
        os.environ.update(RESOLVE_AI_BRIDGE_HOME=str(home), RESOLVE_AI_BRIDGE_MODE="lua")
        os.environ.pop("RESOLVE_AI_BRIDGE_TOKEN", None)
        from bridge import lifecycle, server

        handle = serve(root, home, args.clips)
        counts = Counter()
        write = lifecycle.atomic_json

        def publish(path, value, *pargs, **kwargs):
            write(path, value, *pargs, **kwargs)
            if path.name == "lua-inbox.json":
                counts[value["operation"]] += 1
                response = handle(path.read_text(encoding="utf-8"))
                (home / "lua-outbox.json").write_text(response + "\n", encoding="utf-8")

        with patch.object(lifecycle, "atomic_json", publish):
            for tool in (server.timeline_overview, server.project_health):
                elapsed, hashes = [], set()
                for _ in range(args.runs + 1):
                    counts.clear()
                    (home / "lua-agent.json").write_text(handle(None) + "\n", encoding="utf-8")
                    start = time.perf_counter()
                    reply = json.loads(tool())
                    elapsed.append((time.perf_counter() - start) * 1000)
                    if not reply["ok"] or reply["transport"] != "lua":
                        raise RuntimeError(reply)
                    hashes.add(hashlib.sha256(json.dumps(reply["result"], sort_keys=True).encode()).hexdigest())
                if len(hashes) != 1:
                    raise RuntimeError("Result changed between iterations")
                print(json.dumps({"tool": tool.__name__, "clips": args.clips, "runs": args.runs,
                                  "median_ms": round(statistics.median(elapsed[1:]), 2),
                                  "rpcs": sum(counts.values()), "breakdown": counts,
                                  "result_sha256": hashes.pop()}), flush=True)


if __name__ == "__main__":
    main()
