"""Resolve operation implementations shared by every transport.

This module is imported in two very different places:

* inside DaVinci Resolve, by ``ResolveConsole.py`` running in the Py3 Console
  or from the Workspace > Scripts menu
* outside DaVinci Resolve, by ``bridge/direct.py`` when the MCP server attaches
  to Resolve itself

Because of that it must stay dependent on the standard library only. Never
import ``mcp``, ``fusionscript``, or anything from ``bridge.server`` here.
"""

import json
import math
import operator
import os
import time
import uuid
from pathlib import Path


AGENT_VERSION = "1.15.0"
PROTOCOL_VERSION = 2

IMAGE_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp",
    ".exr", ".dpx", ".tga", ".psd", ".heic", ".heif", ".jp2", ".cin",
}

# Names accepted by set_clip_transform for "composite_mode", mapped to the
# integer constants documented in Resolve's scripting README.
COMPOSITE_MODES = {
    "normal": 0, "add": 1, "subtract": 2, "diff": 3, "difference": 3,
    "multiply": 4, "screen": 5, "overlay": 6, "hardlight": 7, "hard_light": 7,
    "softlight": 8, "soft_light": 8, "darken": 9, "lighten": 10,
    "color_dodge": 11, "colordodge": 11, "color_burn": 12, "colorburn": 12,
    "exclusion": 13, "hue": 14, "saturate": 15, "colorize": 16,
    "luma_mask": 17, "divide": 18, "linear_dodge": 19, "linear_burn": 20,
    "linear_light": 21, "vivid_light": 22, "pin_light": 23, "hard_mix": 24,
    "lighter_color": 25, "darker_color": 26, "foreground": 27, "alpha": 28,
    "inverted_alpha": 29, "lum": 30, "inverted_lum": 31,
}

# Scalar transform keys exposed by set_clip_transform, mapped to the Resolve
# property key. Values are passed through float().
TRANSFORM_FLOATS = {
    "pan": "Pan",
    "tilt": "Tilt",
    "zoom_x": "ZoomX",
    "zoom_y": "ZoomY",
    "rotation": "RotationAngle",
    "anchor_x": "AnchorPointX",
    "anchor_y": "AnchorPointY",
    "pitch": "Pitch",
    "yaw": "Yaw",
    "crop_left": "CropLeft",
    "crop_right": "CropRight",
    "crop_top": "CropTop",
    "crop_bottom": "CropBottom",
    "crop_softness": "CropSoftness",
    "opacity": "Opacity",
    "distortion": "Distortion",
}

TRANSFORM_BOOLS = {
    "flip_x": "FlipX",
    "flip_y": "FlipY",
    "zoom_gang": "ZoomGang",
    "crop_retain": "CropRetain",
}

# Enum transform keys exposed by set_clip_transform. Each maps friendly names to
# the integer constants documented in Resolve's scripting README (section
# "Looking up Timeline item properties"). Names are matched lowercased with
# spaces turned into underscores.
DYNAMIC_ZOOM_EASE = {
    "linear": 0, "ease_in": 1, "in": 1, "ease_out": 2, "out": 2,
    "ease_in_and_out": 3, "ease_in_out": 3, "in_and_out": 3, "in_out": 3,
}
SCALING_MODES = {
    "use_project": 0, "project": 0, "crop": 1, "fit": 2, "fill": 3, "stretch": 4,
}
RESIZE_FILTERS = {
    "use_project": 0, "project": 0, "sharper": 1, "smoother": 2, "bicubic": 3,
    "bilinear": 4, "bessel": 5, "box": 6, "catmull_rom": 7, "cubic": 8,
    "gaussian": 9, "lanczos": 10, "mitchell": 11, "nearest_neighbor": 12,
    "nearest": 12, "quadratic": 13, "sinc": 14, "linear": 15,
}
RETIME_PROCESS = {
    "use_project": 0, "project": 0, "nearest": 1, "frame_blend": 2,
    "optical_flow": 3,
}
MOTION_ESTIMATION = {
    "use_project": 0, "project": 0, "standard_faster": 1, "standard_better": 2,
    "enhanced_faster": 3, "enhanced_better": 4, "speed_warp_better": 5,
    "speed_warp_faster": 6,
}

# param name -> (Resolve property key, name->int table)
TRANSFORM_ENUMS = {
    "dynamic_zoom_ease": ("DynamicZoomEase", DYNAMIC_ZOOM_EASE),
    "scaling": ("Scaling", SCALING_MODES),
    "resize_filter": ("ResizeFilter", RESIZE_FILTERS),
    "retime_process": ("RetimeProcess", RETIME_PROCESS),
    "motion_estimation": ("MotionEstimation", MOTION_ESTIMATION),
}

READABLE_TRANSFORM_KEYS = (
    "Pan", "Tilt", "ZoomX", "ZoomY", "ZoomGang", "RotationAngle",
    "AnchorPointX", "AnchorPointY", "Pitch", "Yaw", "FlipX", "FlipY",
    "CropLeft", "CropRight", "CropTop", "CropBottom", "CropSoftness",
    "CropRetain", "DynamicZoomEase", "CompositeMode", "Opacity", "Distortion",
    "RetimeProcess", "MotionEstimation", "Scaling", "ResizeFilter",
)

PAGES = ("media", "cut", "edit", "fusion", "color", "fairlight", "deliver")

# Delivery ceilings of DaVinci Resolve (Free); Studio has none of these.
FREE_MAX_LONG_EDGE = 3840
FREE_MAX_SHORT_EDGE = 2160
FREE_MAX_FPS = 60


# Default unknown/new operations to mutations for queue context protection.
QUEUE_READ_ONLY = frozenset({
    "status", "project_info", "list_timelines", "timeline_overview", "list_media",
    "get_clip_transform", "get_clip_grade", "inspect_fusion", "list_render_presets",
    "bridge_capabilities", "project_health", "compare_timelines", "timeline_audio",
    "render_status",
})


class OperationError(RuntimeError):
    """A Resolve operation failed for a reason the user or model can act on."""


def call(obj, method, default=None, *args):
    """Call an optional Resolve API method without raising."""
    try:
        function = getattr(obj, method, None)
        return function(*args) if callable(function) else default
    except Exception:
        return default


def plain(value):
    """Convert Resolve's native objects into JSON-safe values."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return str(value)


def _absolute(value):
    return str(Path(str(value)).expanduser().resolve())


# Bridge-made frame stills and audio slices live in the system temp folder so
# the caller can open them. Keep them long enough to use, then delete them.
TEMP_OUTPUT_MAX_AGE = 3600


def _sum_squares(values):
    """Sum of squares of integer PCM samples, without a per-sample Python loop."""
    return sum(map(operator.mul, values, values))


def _prune_temp_outputs(directory, patterns, max_age=TEMP_OUTPUT_MAX_AGE, now=None):
    """Best-effort removal of this bridge's own old temp outputs. Returns the count removed."""
    now = time.time() if now is None else now
    removed = 0
    for pattern in patterns:
        for path in Path(directory).glob(pattern):
            try:
                if path.is_file() and now - path.stat().st_mtime > max_age:
                    path.unlink()
                    removed += 1
            except OSError:
                pass  # In use or already gone; try again on the next call.
    return removed


# Reverse of TRANSFORM_FLOATS/BOOLS: Resolve property key -> set_clip_transform
# param name, used to re-apply a read-back transform onto rebuilt clip halves.
# CompositeMode and the enum modes read back as their integer constant, which
# _apply_transform accepts directly, so they are mapped through too.
_PROP_TO_PARAM = {"CompositeMode": "composite_mode"}
for _pname, _pkey in list(TRANSFORM_FLOATS.items()) + list(TRANSFORM_BOOLS.items()):
    _PROP_TO_PARAM[_pkey] = _pname
for _pname, (_pkey, _table) in TRANSFORM_ENUMS.items():
    _PROP_TO_PARAM[_pkey] = _pname


def transform_params_from_props(props):
    """Turn a {"Pan": .., "ZoomX": ..} read-back into set_clip_transform params."""
    params = {}
    if not isinstance(props, dict):
        return params
    for key, value in props.items():
        name = _PROP_TO_PARAM.get(key)
        if name is not None:
            params[name] = value
    return params


# ------------------------------------------------------------------ fusion
#
# Bridge Fusion effects share one segment directly in front of MediaOut:
#
#   <user chain or MediaIn> -> blur -> spotlight -> zoom -> saturation -> color_fx -> MediaOut
#
# Rebuilding the segment keeps whatever already feeds it, so user nodes and the
# other bridge effects stay connected. Only nodes tagged as bridge-owned (or the
# AIBridge* names earlier versions created) are moved or deleted.

FUSION_OWNER = "resolve-ai-bridge.fusion.v1"
FUSION_OWNER_KEY = "ResolveAIBridgeOwner"
FUSION_STAGE_KEY = "ResolveAIBridgeStage"
FUSION_ROLE_KEY = "ResolveAIBridgeRole"
FUSION_LUA_KEY = "ResolveAIBridgeLua"
FUSION_STAGE_ORDER = ("blur", "spotlight", "zoom", "saturation", "color_fx", "speed")
# Names created before stages were tagged: prefix -> (stage kind, role).
LEGACY_FUSION_PREFIXES = (
    ("AIBridgeBlur_", "blur", "main"),
    ("AIBridgeMask_", "blur", "mask"),
    ("AIBridgeSpotlightBase_", "spotlight", "base"),
    ("AIBridgeSpotlightGain_", "spotlight", "gain"),
    ("AIBridgeSpotlightMerge_", "spotlight", "merge"),
    ("AIBridgeSpotlightMask_", "spotlight", "mask"),
)
# Lua keeps per-function constant tables small; split long key lists.
LUA_KEY_CHUNK = 2000
LUA_KEYS_HELPER = ("local function aib_keys(set, first, values) "
                   "for i = 1, #values do set(first + i - 1, values[i]) end end")


def _lua_num(value):
    value = float(value)
    if not math.isfinite(value):
        raise OperationError("Fusion values must be finite numbers.")
    return "%.6g" % value


def _fusion_name(tool):
    try:
        return str(tool.Name)
    except Exception:
        return str(call(tool, "GetAttrs", "", "TOOLS_Name") or "")


def _fusion_tools(comp):
    tools = call(comp, "GetToolList", None, False) or {}
    return list(tools.values()) if isinstance(tools, dict) else list(tools)


def _fusion_role(tool):
    """Return (stage key, role) for a bridge-owned node, otherwise None."""
    if (call(tool, "GetData", None, FUSION_OWNER_KEY) == "resolve-ai-bridge.change_clip_speed.v1"
            and call(tool, "GetAttrs", None, "TOOLS_RegID") == "TimeSpeed"):
        return "speed", "main"
    if call(tool, "GetData", None, FUSION_OWNER_KEY) == FUSION_OWNER:
        stage = call(tool, "GetData", None, FUSION_STAGE_KEY)
        role = call(tool, "GetData", None, FUSION_ROLE_KEY)
        return (str(stage), str(role)) if stage and role and role != "retired" else None
    name = _fusion_name(tool)
    if name == "AIBridgeZoom":
        return "zoom", "main"
    for prefix, kind, role in LEGACY_FUSION_PREFIXES:
        tag = name[len(prefix):]
        if name.startswith(prefix) and tag.isalnum():
            return "%s:%s" % (kind, tag), role
    return None


def _is_retired(tool):
    return (call(tool, "GetData", None, FUSION_OWNER_KEY) == FUSION_OWNER
            and call(tool, "GetData", None, FUSION_ROLE_KEY) == "retired")


def _fusion_stages(comp):
    stages = {}
    for tool in _fusion_tools(comp):
        owned = _fusion_role(tool)
        if owned:
            stages.setdefault(owned[0], {})[owned[1]] = tool
    return stages


def _stage_ports(nodes):
    """Return ([(entry tool, input name or None for main)], output tool), or None if incomplete."""
    if "merge" in nodes:
        if "base" not in nodes:
            return None
        entries = [(nodes["base"], None)]
        # Spotlights from earlier versions fed Foreground directly when gain was 1.
        entries.append((nodes["gain"], None) if "gain" in nodes else (nodes["merge"], "Foreground"))
        return entries, nodes["merge"]
    if "main" in nodes:
        return [(nodes["main"], None)], nodes["main"]
    return None


def _stage_sort_key(key):
    kind, _, tag = key.partition(":")
    order = FUSION_STAGE_ORDER.index(kind) if kind in FUSION_STAGE_ORDER else len(FUSION_STAGE_ORDER)
    return order, tag


def _fusion_endpoint(comp, kind):
    tool = call(comp, "FindTool", None, kind + "1")
    if tool is not None:
        return tool
    for candidate in _fusion_tools(comp):
        if call(candidate, "GetAttrs", None, "TOOLS_RegID") == kind:
            return candidate
    return None


def _main_source(tool):
    main = call(tool, "FindMainInput", None, 1)
    return call(main, "GetConnectedOutput", None) if main is not None else None


def _fusion_walk(media_out, stages):
    """Follow MediaOut upstream through bridge stages.

    Returns (first non-bridge output, stage keys in downstream-first order).
    """
    by_output = {}
    for key, nodes in stages.items():
        ports = _stage_ports(nodes)
        if ports:
            by_output[_fusion_name(ports[1])] = (key, ports)
    keys = []
    output = _main_source(media_out)
    for _ in range(1000):
        if output is None:
            break
        tool = call(output, "GetTool", None)
        hit = by_output.get(_fusion_name(tool)) if tool is not None else None
        if hit is None:
            if tool is not None and _is_retired(tool):
                # A node being replaced in this edit: look through it.
                output = _main_source(tool)
                continue
            break
        if hit[0] in keys:
            raise OperationError("The clip's Fusion chain loops through %s; inspect it on the Fusion page." % hit[0])
        keys.append(hit[0])
        output = _main_source(hit[1][0][0][0])
    return output, keys


def _upstream_names(output, limit=400):
    """Names of every tool feeding ``output``, bounded for very large comps."""
    names, pending = set(), [output]
    while pending and len(names) < limit:
        tool = call(pending.pop(), "GetTool", None)
        if tool is None:
            continue
        name = _fusion_name(tool)
        if name in names:
            continue
        names.add(name)
        inputs = call(tool, "GetInputList", None) or {}
        for inp in (inputs.values() if isinstance(inputs, dict) else inputs):
            connected = call(inp, "GetConnectedOutput", None)
            if connected is not None:
                pending.append(connected)
    return names


def _output_name(output):
    tool = call(output, "GetTool", None) if output is not None else None
    return _fusion_name(tool) if tool is not None else None


def fusion_rebuild(comp, remove=()):
    """Place every bridge stage, in order, directly before MediaOut.

    Stages listed in ``remove`` are disconnected and deleted. MediaOut is
    restored to its previous source if any step fails or does not read back.
    """
    media_out = _fusion_endpoint(comp, "MediaOut")
    if media_out is None:
        raise OperationError("Cannot locate MediaOut in this clip's Fusion composition; nothing was changed.")
    out_input = call(media_out, "FindMainInput", None, 1)
    if out_input is None:
        raise OperationError("MediaOut has no main input this build exposes; nothing was changed.")
    stages = _fusion_stages(comp)
    original = call(out_input, "GetConnectedOutput", None)
    source, _ = _fusion_walk(media_out, stages)
    if source is None:
        media_in = _fusion_endpoint(comp, "MediaIn")
        source = call(media_in, "FindMainOutput", None, 1) if media_in is not None else None
    if source is None:
        raise OperationError("MediaOut has no source and no MediaIn was found; nothing was changed.")
    upstream = _upstream_names(source)
    placed, left_in_place, incomplete = [], [], []
    for key in sorted(stages, key=_stage_sort_key):
        ports = _stage_ports(stages[key])
        output_name = _fusion_name(ports[1]) if ports else None
        if key in remove:
            if output_name in upstream:
                raise OperationError(
                    "%s sits before your own Fusion node; remove it on the Fusion page so your chain "
                    "is not broken. Nothing was changed." % key)
            continue
        if ports is None:
            incomplete.append(key)
        elif output_name in upstream:
            left_in_place.append(key)
        else:
            placed.append(key)
    kept = {key: nodes for key, nodes in stages.items() if key not in remove}
    try:
        previous = source
        for key in placed:
            entries, output_tool = _stage_ports(stages[key])
            for tool, input_name in entries:
                if input_name is None:
                    if not call(call(tool, "FindMainInput", None, 1), "ConnectTo", False, previous):
                        raise OperationError("Fusion refused to connect %s." % _fusion_name(tool))
                else:
                    call(tool, "ConnectInput", None, input_name, previous)
            previous = call(output_tool, "FindMainOutput", None, 1)
            if previous is None:
                raise OperationError("%s has no main output this build exposes." % _fusion_name(output_tool))
        if not call(out_input, "ConnectTo", False, previous):
            raise OperationError("Fusion refused to connect the bridge effects to MediaOut.")
        after_source, after = _fusion_walk(media_out, kept)
        if after != list(reversed(placed)) or _output_name(after_source) != _output_name(source):
            raise OperationError("The rebuilt Fusion chain did not read back as expected; MediaOut was restored.")
    except Exception:
        call(out_input, "ConnectTo", None, original)
        raise
    removed = []
    for key in remove:
        for node in stages.get(key, {}).values():
            call(node, "Delete", None)
        if key in stages:
            removed.append(key)
    return {"source": _output_name(source), "stages": placed, "left_in_place": left_in_place,
            "incomplete": incomplete, "removed": removed}


class FusionEdit:
    """One locked edit of a clip's comp: tag nodes, run Lua, rebuild the bridge chain."""

    def __init__(self, ops, comp, stage):
        self.ops = ops
        self.comp = comp
        self.stage = stage
        self.nodes = _fusion_stages(comp).get(stage, {})
        self.created = []
        self.retired = []
        self.bindings = {}
        self.actions = []
        value = call(comp, "GetAttrs", None, "COMPN_RenderStart")
        try:
            value = float(value)
            self.t0 = value if math.isfinite(value) else 0.0
        except (TypeError, ValueError):
            self.t0 = 0.0

    @staticmethod
    def name(tool):
        return _fusion_name(tool)

    def _retire(self, node):
        role = call(node, "GetData", None, FUSION_ROLE_KEY)
        self.retired.append((node, _fusion_name(node), call(node, "GetData", None, FUSION_OWNER_KEY), role))
        call(node, "SetData", None, FUSION_OWNER_KEY, FUSION_OWNER)
        call(node, "SetData", None, FUSION_ROLE_KEY, "retired")
        call(node, "SetAttrs", None, {"TOOLS_Name": "AIBridgeRetired_%s" % uuid.uuid4().hex[:8]})

    def node(self, role, reg_ids, name):
        """Reuse this stage's node for ``role``, or create one of the first available type."""
        existing = self.nodes.get(role)
        if existing is not None:
            reg_id = call(existing, "GetAttrs", None, "TOOLS_RegID")
            if reg_id is None or reg_id in reg_ids:
                self._mark(existing, role, name)
                return existing
            self._retire(existing)
        node = None
        for reg_id in reg_ids:
            node = call(self.comp, "AddTool", None, reg_id, -32768, -32768)
            if node is not None:
                break
        if node is None:
            raise OperationError("Fusion could not add a %s node on this build." % " or ".join(reg_ids))
        self.created.append(node)
        self._mark(node, role, name)
        self.nodes[role] = node
        return node

    def drop(self, role):
        """Delete this stage's ``role`` node once the chain has been rebuilt."""
        node = self.nodes.pop(role, None)
        if node is not None:
            self._retire(node)

    def _mark(self, node, role, name):
        if _fusion_name(node) != name:
            call(node, "SetAttrs", None, {"TOOLS_Name": name})
        call(node, "SetData", None, FUSION_OWNER_KEY, FUSION_OWNER)
        call(node, "SetData", None, FUSION_STAGE_KEY, self.stage)
        call(node, "SetData", None, FUSION_ROLE_KEY, role)
        if call(node, "GetData", None, FUSION_STAGE_KEY) != self.stage:
            raise OperationError("Could not tag the bridge-owned Fusion node %s." % name)

    @staticmethod
    def has_input(node, input_name):
        return call(node, "GetInput", None, input_name) is not None

    def bind(self, var, node):
        self.bindings[var] = node
        name = json.dumps(_fusion_name(node))
        return "local %s = comp:FindTool(%s)\nassert(%s, %s)" % (
            var, name, var, json.dumps("Fusion lost " + _fusion_name(node)))

    def static(self, var, input_name, value):
        self.actions.append(("static", var, input_name, value))
        return ['%s:ConnectInput("%s", nil)' % (var, input_name), "%s.%s = %s" % (var, input_name, _lua_num(value))]

    def static_point(self, var, input_name, x, y):
        self.actions.append(("static", var, input_name, (x, y)))
        return ['%s:ConnectInput("%s", nil)' % (var, input_name),
                "%s.%s = {%s, %s}" % (var, input_name, _lua_num(x), _lua_num(y))]

    def connect(self, var, input_name, target=None):
        self.actions.append(("connect", var, input_name, target))
        return '%s:ConnectInput("%s", %s)' % (var, input_name, target or "nil")

    def _keys(self, target, pairs):
        """Key ``target`` once per listed clip frame, in compact Lua chunks."""
        lines = []
        runs = []
        for frame, value in pairs:
            if runs and frame == runs[-1][0] + len(runs[-1][1]) and len(runs[-1][1]) < LUA_KEY_CHUNK:
                runs[-1][1].append(value)
            else:
                runs.append((int(frame), [value]))
        for first, values in runs:
            # Values sit in their own function so no chunk outgrows Lua's constant table.
            lines.append("aib_keys(function(t, x) %s[t] = x end, %s, (function() return {%s} end)())"
                         % (target, _lua_num(self.t0 + first), ",".join(_lua_num(v) for v in values)))
        return lines

    def animate(self, var, input_name, pairs):
        self.actions.append(("animate", var, input_name, pairs))
        return ["%s.%s = BezierSpline()" % (var, input_name)] + self._keys("%s.%s" % (var, input_name), pairs)

    def animate_point(self, var, input_name, xs, ys):
        self.actions.append(("point", var, input_name, (xs, ys)))
        path = "%s_%s" % (var, input_name.lower())
        lines = ["%s.%s = XYPath()" % (var, input_name),
                 "local %s = %s.%s:GetConnectedOutput():GetTool()" % (path, var, input_name),
                 "%s.X = BezierSpline()" % path, "%s.Y = BezierSpline()" % path]
        return lines + self._keys(path + ".X", xs) + self._keys(path + ".Y", ys)

    @staticmethod
    def _input(node, name):
        inputs = call(node, "GetInputList", {}) or {}
        return next((inp for inp in (inputs.values() if isinstance(inputs, dict) else inputs)
                     if call(inp, "GetAttrs", None, "INPS_ID") == name), None)

    @staticmethod
    def _verify_value(node, name, value, time=None):
        actual = call(node, "GetInput", None, name, time) if time is not None else call(node, "GetInput", None, name)
        try:
            if isinstance(value, tuple):
                actual = [actual.get(i, actual.get(str(i))) for i in (1, 2)] if isinstance(actual, dict) else actual
                valid = all(math.isclose(float(a), b, rel_tol=1e-7, abs_tol=1e-7) for a, b in zip(actual, value)) and len(actual) >= 2
            else:
                valid = math.isclose(float(actual), float(value), rel_tol=1e-7, abs_tol=1e-7)
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise OperationError("Fusion did not preserve %s.%s at %s; inspect the clip." % (_fusion_name(node), name, time))

    def _native_curve(self, node, name, pairs):
        call(node, "ConnectInput", None, name, None)
        if not call(node, "AddModifier", False, name, "BezierSpline"):
            raise OperationError("Fusion could not animate %s.%s on this build." % (_fusion_name(node), name))
        for frame, value in pairs:
            node.SetInput(name, value, self.t0 + frame)
        for frame, value in (pairs[0], pairs[-1]):
            self._verify_value(node, name, value, self.t0 + frame)

    def _native(self):
        # A resident Python menu worker can hold Fusion's shared script executor.
        # Use ordinary native input/modifier APIs instead of queuing another script.
        for kind, var, name, value in self.actions:
            node = self.bindings[var]
            if kind == "static":
                call(node, "ConnectInput", None, name, None)
                node.SetInput(name, {1: value[0], 2: value[1]} if isinstance(value, tuple) else value)
                self._verify_value(node, name, value)
            elif kind == "animate":
                self._native_curve(node, name, value)
            elif kind == "point":
                call(node, "ConnectInput", None, name, None)
                if not call(node, "AddModifier", False, name, "XYPath"):
                    raise OperationError("Fusion could not add the animated point path.")
                port = self._input(node, name)
                output = call(port, "GetConnectedOutput", None)
                path = call(output, "GetTool", None)
                if path is None:
                    raise OperationError("Fusion did not expose the animated point path.")
                xs, ys = value
                self._native_curve(path, "X", xs)
                self._native_curve(path, "Y", ys)
                for index in (0, -1):
                    self._verify_value(node, name, (xs[index][1], ys[index][1]), self.t0 + xs[index][0])
            elif kind == "connect":
                target = self.bindings[value] if value is not None else None
                node.ConnectInput(name, target)
                output = call(self._input(node, name), "GetConnectedOutput", None)
                if _output_name(output) != (_fusion_name(target) if target is not None else None):
                    raise OperationError("Fusion did not connect %s.%s." % (_fusion_name(node), name))
        return True

    def lua(self, lines):
        """Run Lua in the comp: True if it finished, False if it stopped, None if unknowable."""
        if self.ops.transport == "console":
            return self._native()
        nonce = uuid.uuid4().hex
        call(self.comp, "SetData", None, FUSION_LUA_KEY, "pending")
        error_key = FUSION_LUA_KEY + "Error"
        call(self.comp, "SetData", None, error_key, None)
        before = call(self.comp, "GetData", None, FUSION_LUA_KEY)
        script = "\n".join(["local aib_ok, aib_error = pcall(function()", LUA_KEYS_HELPER] + list(lines) + [
            "end)",
            'if not aib_ok then comp:SetData("%s", tostring(aib_error)); return end' % error_key,
            'comp:SetData("%s", "%s")' % (FUSION_LUA_KEY, nonce)])
        call(self.comp, "Execute", None, script)
        after = call(self.comp, "GetData", None, FUSION_LUA_KEY)
        error = call(self.comp, "GetData", None, error_key)
        if error:
            raise OperationError("Fusion Lua failed: %s. The bridge effect was not connected." % error)
        if after == nonce:
            return True
        return False if before == "pending" else None

    def check(self, node, input_name, clip_frame, expected, tolerance=1e-3):
        """Read an animated value back: True/False, or None when the build will not say."""
        value = call(node, "GetInput", None, input_name, self.t0 + clip_frame)
        try:
            return abs(float(value) - float(expected)) <= tolerance
        except (TypeError, ValueError):
            return None

    def finish(self):
        chain = fusion_rebuild(self.comp)
        for node, _, _, _ in self.retired:
            call(node, "Delete", None)
        self.retired = []
        self.created = []
        return chain

    def rollback(self):
        for node in self.created:
            call(node, "Delete", None)
        for node, name, owner, role in self.retired:
            call(node, "SetAttrs", None, {"TOOLS_Name": name})
            call(node, "SetData", None, FUSION_OWNER_KEY, owner)
            call(node, "SetData", None, FUSION_ROLE_KEY, role)
        self.created = []
        self.retired = []


# Each field maps to the *unavailable API* default used by call(). An API
# that exists but returns None must stay distinct from a missing method.
_ITEM_FIELDS = {
    "GetMediaPoolItem.GetUniqueId": None, "GetUniqueId": None, "GetName": "",
    "GetStart": None, "GetEnd": None, "GetDuration": None,
    "GetLeftOffset": 0, "GetRightOffset": 0, "GetClipEnabled": None, "GetClipColor": "",
}
_HEALTH_FIELDS = {
    "GetUniqueId": None, "GetStart": None, "GetEnd": None, "GetClipEnabled": None,
    "GetMediaPoolItem.FilePath": "",
}
_IDENTITY_FIELDS = {"GetUniqueId": None, "GetName": None}


def _clip_label(kind, track, position):
    return "%s%d.%d" % ({"video": "V", "audio": "A", "subtitle": "S"}[kind], track, position)


class ResolveOperations:
    """Every bridge operation, implemented against a live Resolve object.

    ``provider`` is a zero-argument callable that returns the Resolve API
    object. It is called on every operation so a transport that can lose its
    connection (direct attach) is able to reconnect transparently. Workers can
    supply ``runtime_home`` when their installed path differs from the process environment.
    """

    def __init__(self, provider, token_id=None, transport="unknown", *, runtime_home=None, read_many=None):
        self._provider = provider
        # Optional transport optimization only. No cached values between reads.
        self._read_many = read_many
        self.token_id = token_id
        self.transport = transport
        self.runtime_home = runtime_home

    # ------------------------------------------------------------------ core

    @property
    def resolve(self):
        instance = self._provider()
        if instance is None:
            raise OperationError(
                "DaVinci Resolve is not reachable. Open Resolve with a project, then try again."
            )
        return instance

    def _project(self):
        manager = self.resolve.GetProjectManager()
        if manager is None:
            raise OperationError("Resolve did not return a Project Manager.")
        project = manager.GetCurrentProject()
        if project is None:
            raise OperationError("No project is open in Resolve. Open a project and try again.")
        return project

    def _timeline(self):
        timeline = self._project().GetCurrentTimeline()
        if timeline is None:
            raise OperationError("No timeline is open. Open or create a timeline, then try again.")
        return timeline

    def _media_pool(self):
        pool = self._project().GetMediaPool()
        if pool is None:
            raise OperationError("Resolve did not return a Media Pool.")
        return pool

    def _project_rate(self):
        project = self._project()
        timeline = call(project, "GetCurrentTimeline", None)
        raw = call(timeline, "GetSetting", None, "timelineFrameRate")
        raw = raw or call(project, "GetSetting", "24", "timelineFrameRate") or "24"
        try:
            rate = float(str(raw).replace(" DF", "").strip())
            for nominal in (24, 30, 48, 60, 120):
                if abs(rate - nominal / 1.001) < 0.002:
                    return nominal / 1.001
            return rate if math.isfinite(rate) and rate > 0 else 24.0
        except (ValueError, TypeError):
            return 24.0

    def _project_resolution(self):
        project = self._project()
        timeline = call(project, "GetCurrentTimeline", None)
        try:
            width = int(call(timeline, "GetSetting", None, "timelineResolutionWidth") or call(project, "GetSetting", 1920, "timelineResolutionWidth") or 1920)
            height = int(call(timeline, "GetSetting", None, "timelineResolutionHeight") or call(project, "GetSetting", 1080, "timelineResolutionHeight") or 1080)
        except (TypeError, ValueError):
            width, height = 1920, 1080
        return width, height

    def _tc_frames(self, value, fps):
        drop = ";" in str(value)
        parts = str(value).replace(";", ":").split(":")
        if len(parts) != 4:
            raise OperationError("Invalid timecode: %s. Use HH:MM:SS:FF or HH:MM:SS;FF." % value)
        try:
            hours, minutes, seconds, frames = [int(part) for part in parts]
        except ValueError:
            raise OperationError("Invalid timecode: %s." % value)
        rounded = max(1, int(round(fps)))
        if min(hours, minutes, seconds, frames) < 0 or minutes >= 60 or seconds >= 60 or frames >= rounded:
            raise OperationError("Timecode out of range: %s." % value)
        total = ((hours * 3600 + minutes * 60 + seconds) * rounded) + frames
        if drop:
            if rounded not in (30, 60) or abs(fps - rounded / 1.001) > 0.01:
                raise OperationError("Drop-frame timecode requires 29.97 or 59.94 fps.")
            skipped = 2 if rounded == 30 else 4
            if minutes % 10 and seconds == 0 and frames < skipped:
                raise OperationError("Timecode uses a skipped drop-frame label: %s." % value)
            total_minutes = hours * 60 + minutes
            total -= skipped * (total_minutes - total_minutes // 10)
        return total

    def _frames_tc(self, frame, fps, drop=False):
        """Convert a timecode frame count to a valid SMPTE label."""
        frame = int(frame)
        if frame < 0:
            raise OperationError("Timecode cannot be negative.")
        nominal = max(1, int(round(fps)))
        if drop:
            if nominal not in (30, 60) or abs(fps - nominal / 1.001) > 0.01:
                raise OperationError("Drop-frame timecode requires 29.97 or 59.94 fps.")
            skipped = 2 if nominal == 30 else 4
            ten_minutes = nominal * 600 - skipped * 9
            minute = nominal * 60 - skipped
            blocks, remainder = divmod(frame, ten_minutes)
            frame += skipped * 9 * blocks + skipped * max(0, (remainder - skipped) // minute)
        seconds, frames = divmod(frame, nominal)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return "%02d:%02d:%02d%s%02d" % (hours, minutes, seconds, ";" if drop else ":", frames)

    def _current_marker_frame(self, timeline):
        current = call(timeline, "GetCurrentTimecode", "00:00:00:00")
        start = call(timeline, "GetStartTimecode", "00:00:00:00")
        fps = self._project_rate()
        return max(0, self._tc_frames(current, fps) - self._tc_frames(start, fps))

    # -------------------------------------------------------------- lookups

    def _read_fields(self, items, fields):
        """Read selected scalar fields, preserving the same defaults on all routes."""
        if self._read_many is not None:
            yield from self._read_many(items, fields)
            return
        for item in items:
            row = {}
            for field, default in fields.items():
                if field == "GetMediaPoolItem.GetUniqueId":
                    row[field] = call(call(item, "GetMediaPoolItem"), "GetUniqueId", default)
                elif field == "GetMediaPoolItem.FilePath":
                    row[field] = call(call(item, "GetMediaPoolItem"), "GetClipProperty", default, "File Path")
                else:
                    row[field] = call(item, field, default)
            yield row

    def _summaries(self, items, track_type, track_index, first=1):
        for position, row in enumerate(self._read_fields(items, _ITEM_FIELDS), first):
            label = _clip_label(track_type, track_index, position)
            unique_id = row["GetUniqueId"]
            yield {
                "id": str(unique_id) if unique_id else label,
                "label": label,
                "unique_id": unique_id,
                "name": row["GetName"],
                "track_type": track_type,
                "track_index": track_index,
                "start": row["GetStart"],
                "end": row["GetEnd"],
                "duration": row["GetDuration"],
                "left_offset": row["GetLeftOffset"],
                "right_offset": row["GetRightOffset"],
                "enabled": row["GetClipEnabled"],
                "color": row["GetClipColor"],
                "media_pool_id": row["GetMediaPoolItem.GetUniqueId"],
            }

    def _item_summary(self, item, track_type, track_index, item_index):
        return next(self._summaries([item], track_type, track_index, item_index))

    @staticmethod
    def _tracks(timeline):
        for kind in ("video", "audio", "subtitle"):
            count = int(call(timeline, "GetTrackCount", 0, kind) or 0)
            for index in range(1, count + 1):
                items = call(timeline, "GetItemListInTrack", [], kind, index) or []
                yield kind, index, items

    def _timeline_items(self, timeline=None):
        timeline = self._timeline() if timeline is None else timeline
        results = []
        for kind, index, items in self._tracks(timeline):
            results.extend(zip(items, self._summaries(items, kind, index)))
        return results

    def _find_timeline_items(self, identifiers):
        wanted = [str(item) for item in identifiers]
        # Index requested targets in one pass instead of rescanning the whole
        # timeline for every ID. Names never override an ID or positional label.
        requested = set(wanted)
        exact, names, ambiguous = {}, {}, set()
        for pair in self._timeline_items():
            info = pair[1]
            for key in ("id", "label", "unique_id"):
                if info.get(key) and str(info[key]) in requested:
                    exact.setdefault(str(info[key]), pair)
            name = str(info["name"])
            if info["name"] and name in requested:
                if name in names:
                    ambiguous.add(name)
                names[name] = pair

        found, missing = [], []
        for identifier in wanted:
            if identifier.strip().lower() in ("playhead", "current", "under_playhead", "at_playhead"):
                try:
                    found.append(self._resolve_one_item(identifier))
                    continue
                except OperationError:
                    pass  # It might be the literal name of a clip.
            if identifier in exact:
                found.append(exact[identifier])
            elif identifier in ambiguous:
                raise OperationError(
                    "Clip name '%s' is ambiguous. Use an id such as V1.2 from timeline_overview."
                    % identifier
                )
            elif identifier in names:
                found.append(names[identifier])
            else:
                missing.append(identifier)
        if missing:
            raise OperationError(
                "Timeline item not found: %s. Call timeline_overview for valid ids."
                % ", ".join(missing)
            )
        return found

    def _delete_timeline_items(self, timeline, targets, ripple=False):
        """Confirm removal on the affected tracks before reporting success or rebuilding."""
        if not targets:
            raise OperationError("Could not identify clips to delete. Nothing was removed.")
        unique = {info["id"]: (item, info) for item, info in targets}
        tracks = {}
        for item, info in unique.values():
            track = (info["track_type"], info["track_index"])
            tracks.setdefault(track, []).append((item, info.get("unique_id")))

        def read_track(track):
            items = call(timeline, "GetItemListInTrack", None, *track)
            if isinstance(items, dict):
                return list(items.values())
            return items if isinstance(items, (list, tuple)) else None

        before = {}
        for track, selected in tracks.items():
            items = read_track(track)
            if items is None or len(items) < len(selected):
                raise OperationError("Could not read the selected tracks before deletion. Nothing was removed.")
            before[track] = len(items)

        if not timeline.DeleteClips([item for item, _ in unique.values()], ripple):
            raise OperationError("Resolve rejected the deletion. It may have applied in part. Inspect the timeline before retrying.")

        unverified = "Could not verify clip removal on %s track %d. Inspect the timeline before retrying."
        for track, selected in tracks.items():
            remaining = read_track(track)
            if remaining is None or len(remaining) > before[track] - len(selected):
                raise OperationError(unverified % track)
            wanted_ids = {str(uid) for _, uid in selected if uid}
            without_ids = [item for item, uid in selected if not uid]
            for candidate in remaining:
                if candidate in without_ids:
                    raise OperationError(unverified % track)
                if wanted_ids:
                    uid = call(candidate, "GetUniqueId", None)
                    if not uid or str(uid) in wanted_ids:
                        raise OperationError(unverified % track)
        return list(unique)

    def _playhead_frame(self, timeline):
        """Absolute timeline frame under the playhead (same space as GetStart)."""
        return int(call(timeline, "GetStartFrame", 0) or 0) + self._current_marker_frame(timeline)

    def _resolve_one_item(self, item_id, track_hint=None):
        """Return a single (item, info) pair.

        ``item_id`` may be an explicit id such as V1.2, a unique id, or a clip
        name. It may also be empty or one of "playhead"/"current"/"under_playhead"
        to select the clip sitting under the playhead, so an AI can act on "the
        clip I am looking at" without first reading every id.
        """
        token = str(item_id or "").strip().lower()
        if token and token not in ("playhead", "current", "under_playhead", "at_playhead"):
            return self._find_timeline_items([item_id])[0]

        timeline = self._timeline()
        frame = self._playhead_frame(timeline)
        want_track = None
        want_type = "video"
        if track_hint is not None:
            hint_str = str(track_hint).strip().lower()
            if hint_str in ("audio", "video"):
                want_type = hint_str
            elif hint_str.isdigit():
                want_track = int(hint_str)
            elif isinstance(track_hint, int):
                want_track = int(track_hint)

        selected = self._playhead_item(timeline, frame, want_type, want_track)
        if selected is None:
            raise OperationError(
                "No %s clip sits under the playhead (timeline frame %d). Move the playhead "
                "onto a clip, or pass an explicit item_id from timeline_overview." % (want_type, frame)
            )
        return selected

    def _playhead_item(self, timeline, frame, want_type, want_track):
        # Topmost enabled track wins; lower layers, unrelated tracks and
        # off-playhead clips need no full metadata or Media Pool inspection.
        count = int(call(timeline, "GetTrackCount", 0, want_type) or 0)
        for track in range(count, 0, -1):
            if want_track is not None and track != want_track:
                continue
            if call(timeline, "GetIsTrackEnabled", True, want_type, track) is False:
                continue
            items = call(timeline, "GetItemListInTrack", [], want_type, track) or []
            fields = {"GetStart": None, "GetEnd": None, "GetClipEnabled": None}
            for position, row in enumerate(self._read_fields(items, fields), 1):
                start, end = row["GetStart"], row["GetEnd"]
                if start is None or end is None or row["GetClipEnabled"] is False:
                    continue
                if float(start) <= frame < float(end):
                    item = items[position - 1]
                    info = self._item_summary(item, want_type, track, position)
                    if (info["enabled"] is False or info["start"] != start or info["end"] != end):
                        raise OperationError("Playhead clip changed during inspection. Refresh timeline_overview.")
                    return item, info
        return None

    def _item_id_after_rebuild(self, timeline, created_item):
        """Unique ID (positional label only on older builds) after rebuilding."""
        unique = call(created_item, "GetUniqueId", None)
        for item, info in self._timeline_items(timeline):
            if (unique is not None and str(info.get("unique_id")) == str(unique)) or item == created_item:
                return info.get("id")
        return unique

    def _walk_media(self, folder, prefix="", limit=2000):
        output = []
        folder_name = call(folder, "GetName", "Media Pool")
        location = (prefix + "/" + folder_name).strip("/")
        for clip in call(folder, "GetClipList", []) or []:
            props = call(clip, "GetClipProperty", {}) or {}
            output.append({
                "id": call(clip, "GetUniqueId", None),
                "name": call(clip, "GetName", props.get("Clip Name", "")),
                "bin": location,
                "file_path": props.get("File Path"),
                "duration": props.get("Duration"),
                "frames": props.get("Frames"),
                "resolution": props.get("Resolution"),
                "type": props.get("Type"),
            })
            if len(output) >= limit:
                return output
        for child in call(folder, "GetSubFolderList", []) or []:
            remaining = max(0, limit - len(output))
            if not remaining:
                break
            output.extend(self._walk_media(child, location, remaining))
        return output

    def _find_media_items(self, identifiers):
        # Folder order is not edit order. Resolve each selector independently;
        # a duplicate name must not mask a missing ID and append the wrong clip.
        wanted = [str(value) for value in identifiers]
        requested = set(wanted)
        by_id, by_name, ambiguous = {}, {}, set()

        def visit(folder):
            clips = call(folder, "GetClipList", []) or []
            for clip, row in zip(clips, self._read_fields(clips, _IDENTITY_FIELDS)):
                uid, name = row["GetUniqueId"], row["GetName"]
                if uid and str(uid) in requested:
                    by_id[str(uid)] = clip
                if name and str(name) in requested:
                    if str(name) in by_name:
                        ambiguous.add(str(name))
                    by_name[str(name)] = clip
            for child in call(folder, "GetSubFolderList", []) or []:
                visit(child)

        visit(self._media_pool().GetRootFolder())
        found = []
        for value in wanted:
            if value in by_id:
                found.append(by_id[value])
            elif value in ambiguous:
                raise OperationError("Media name '%s' is ambiguous. Use a unique ID from list_media." % value)
            elif value in by_name:
                found.append(by_name[value])
            else:
                raise OperationError("Media item not found: %s. Call list_media and use unique ids." % value)
        return found

    def _ensure_video_track(self, timeline, track_index, allow_create=True):
        """Make sure video track ``track_index`` exists, adding tracks if allowed."""
        if track_index is None:
            return None
        wanted = int(track_index)
        if wanted < 1:
            raise OperationError("track_index must be 1 or greater.")
        count = int(call(timeline, "GetTrackCount", 0, "video") or 0)
        if wanted <= count:
            return wanted
        if not allow_create:
            raise OperationError(
                "Video track V%d does not exist. The timeline has %d video track(s)."
                % (wanted, count)
            )
        for _ in range(wanted - count):
            if not call(timeline, "AddTrack", False, "video"):
                raise OperationError(
                    "Resolve refused to add a video track. The timeline has %d video track(s)."
                    % int(call(timeline, "GetTrackCount", 0, "video") or 0)
                )
        return wanted

    def _apply_transform(self, item, params, verify=False):
        """Apply transforms; reconstruction also verifies the resulting values."""
        applied = {}
        rejected = {}
        width, height = self._project_resolution()

        requests = []
        if params.get("pan_percent") is not None:
            requests.append(("Pan", float(params["pan_percent"]) / 100.0 * width))
        if params.get("tilt_percent") is not None:
            requests.append(("Tilt", float(params["tilt_percent"]) / 100.0 * height))
        zoom = params.get("zoom")
        if zoom is not None:
            requests.append(("ZoomX", float(zoom)))
            requests.append(("ZoomY", float(zoom)))
        for name, key in TRANSFORM_FLOATS.items():
            if params.get(name) is not None:
                requests.append((key, float(params[name])))
        for name, key in TRANSFORM_BOOLS.items():
            if params.get(name) is not None:
                requests.append((key, bool(params[name])))
        mode = params.get("composite_mode")
        if mode is not None:
            if isinstance(mode, str):
                resolved = COMPOSITE_MODES.get(mode.strip().lower().replace(" ", "_"))
                if resolved is None:
                    raise OperationError(
                        "Unknown composite_mode '%s'. Valid names: %s"
                        % (mode, ", ".join(sorted(COMPOSITE_MODES)))
                    )
                requests.append(("CompositeMode", resolved))
            else:
                requests.append(("CompositeMode", int(mode)))

        for name, (key, table) in TRANSFORM_ENUMS.items():
            value = params.get(name)
            if value is None:
                continue
            if isinstance(value, str):
                resolved = table.get(value.strip().lower().replace(" ", "_"))
                if resolved is None:
                    raise OperationError(
                        "Unknown %s '%s'. Valid names: %s"
                        % (name, value, ", ".join(sorted(table)))
                    )
                requests.append((key, resolved))
            else:
                requests.append((key, int(value)))

        for key, value in requests:
            accepted = call(item, "SetProperty", False, key, value)
            if verify:
                # Some builds expose read-only defaults such as AnchorPointX/Y.
                # An already matching value is preserved even if its setter is
                # rejected; a reported success with a different value is not.
                current = call(item, "GetProperty", None, key)
                accepted = current == value
                if isinstance(current, (int, float)) and isinstance(value, float):
                    accepted = math.isclose(current, value, rel_tol=1e-7, abs_tol=1e-7)
            if accepted:
                applied[key] = value
            else:
                rejected[key] = value
        return applied, rejected

    def _read_transform(self, item):
        values = {}
        snapshot = call(item, "GetProperty", None)
        if isinstance(snapshot, dict):
            for key in READABLE_TRANSFORM_KEYS:
                if key in snapshot:
                    values[key] = plain(snapshot[key])
            if values:
                return values
        for key in READABLE_TRANSFORM_KEYS:
            value = call(item, "GetProperty", None, key)
            if value is not None:
                values[key] = plain(value)
        return values

    def _newest_item_on_track(self, timeline, track_index):
        items = call(timeline, "GetItemListInTrack", [], "video", track_index) or []
        if not items:
            return None, None
        index = len(items)
        return items[-1], self._item_summary(items[-1], "video", track_index, index)

    # ----------------------------------------------------------- operations

    def _op_status(self, _params):
        instance = self._provider()
        manager = instance.GetProjectManager() if instance is not None else None
        project = manager.GetCurrentProject() if manager else None
        timeline = project.GetCurrentTimeline() if project else None
        return {
            "online": instance is not None,
            "transport": self.transport,
            "agent_version": AGENT_VERSION,
            "protocol": PROTOCOL_VERSION,
            "resolve_version": call(instance, "GetVersionString", None),
            "product": call(instance, "GetProductName", None),
            "page": call(instance, "GetCurrentPage", None),
            "project": call(project, "GetName", None) if project else None,
            "timeline": call(timeline, "GetName", None) if timeline else None,
            "token_id": self.token_id,
        }

    def _op_project_info(self, _params):
        project = self._project()
        timeline = project.GetCurrentTimeline()
        width, height = self._project_resolution()
        return {
            "name": project.GetName(),
            "timeline": call(timeline, "GetName", None) if timeline else None,
            "timeline_count": call(project, "GetTimelineCount", 0),
            "frame_rate": self._project_rate(),
            "resolution_width": width,
            "resolution_height": height,
        }

    def _op_list_timelines(self, _params):
        project = self._project()
        current = project.GetCurrentTimeline()
        timelines = []
        for index in range(1, int(project.GetTimelineCount() or 0) + 1):
            item = project.GetTimelineByIndex(index)
            timelines.append({
                "id": call(item, "GetUniqueId", None),
                "index": index,
                "name": call(item, "GetName", ""),
                "current": self._same_timeline(item, current),
                "start_frame": call(item, "GetStartFrame", None),
                "end_frame": call(item, "GetEndFrame", None),
            })
        return {"timelines": timelines}

    def _op_open_timeline(self, params):
        project = self._project()
        name = params.get("name")
        index = params.get("index")
        timeline_id = params.get("timeline_id")
        if sum((bool(name), index is not None, bool(timeline_id))) != 1:
            raise OperationError("Pass exactly one of name, index, or timeline_id.")
        matches = []
        for item_index in range(1, int(project.GetTimelineCount() or 0) + 1):
            item = project.GetTimelineByIndex(item_index)
            if (index is not None and int(index) == item_index) or (name and item.GetName() == name) or (timeline_id and call(item, "GetUniqueId", None) == timeline_id):
                matches.append(item)
        if not matches:
            raise OperationError("Timeline not found. Call list_timelines for valid names and indexes.")
        if len(matches) != 1:
            raise OperationError("Timeline name is ambiguous. Use a unique ID or index from list_timelines.")
        selected = matches[0]
        if not self._activate_timeline(project, selected):
            raise OperationError("Could not verify that Resolve opened the requested timeline.")
        return {"opened": selected.GetName()}

    def _op_timeline_overview(self, params):
        timeline = self._timeline()
        max_items = max(1, min(int(params.get("max_items", 500) or 500), 2000))
        paged = params.get("offset") is not None
        offset = int(params["offset"]) if paged else 0
        if offset < 0:
            raise OperationError("offset must be zero or greater.")
        tracks, clips = [], []
        total = 0
        for kind, index, items in self._tracks(timeline):
            tracks.append({
                "type": kind,
                "index": index,
                "name": call(timeline, "GetTrackName", "", kind, index),
                "enabled": call(timeline, "GetIsTrackEnabled", None, kind, index),
                "items": len(items),
            })
            skip = max(0, offset - total)
            remaining = max_items - len(clips)
            if remaining and skip < len(items):
                clips.extend(self._summaries(items[skip:skip + remaining], kind, index, skip + 1))
            total += len(items)
        result = {
            "name": timeline.GetName(),
            "id": call(timeline, "GetUniqueId", None),
            "item_id_note": "id uses Resolve's unique ID when available; label (V1.2) is positional and can change after edits.",
            "start_frame": call(timeline, "GetStartFrame", None),
            "end_frame": call(timeline, "GetEndFrame", None),
            "current_timecode": call(timeline, "GetCurrentTimecode", None),
            "frame_rate": self._project_rate(),
            "tracks": tracks,
            "clips": clips,
            "clips_truncated": offset + len(clips) < total,
            "markers": plain(call(timeline, "GetMarkers", {}) or {}),
        }
        if paged:
            result.update(offset=offset, total_clips=total,
                          next_offset=offset + len(clips) if result["clips_truncated"] else None)
        return result

    def _op_list_media(self, params):
        limit = max(1, min(int(params.get("limit", 1000) or 1000), 5000))
        items = self._walk_media(self._media_pool().GetRootFolder(), "", limit)
        return {"items": items, "count": len(items), "limited_to": limit}

    def _op_import_media(self, params):
        paths = [_absolute(value) for value in params.get("paths", [])]
        if not paths:
            raise OperationError("paths must contain at least one absolute media file path.")
        missing = [path for path in paths if not Path(path).exists()]
        if missing:
            raise OperationError("Media file not found: %s" % ", ".join(missing))
        imported = self._media_pool().ImportMedia(paths) or []
        if not imported:
            raise OperationError(
                "Resolve imported none of the requested files. Confirm the format is supported "
                "and that a project is open."
            )
        return {
            "imported": [
                {
                    "id": call(item, "GetUniqueId", None),
                    "name": call(item, "GetName", ""),
                    "frames": (call(item, "GetClipProperty", {}) or {}).get("Frames"),
                }
                for item in imported
            ],
            "requested": len(paths),
            "imported_count": len(imported),
        }

    def _op_append_media(self, params):
        media_ids = params.get("media_ids") or []
        paths = params.get("paths") or []
        items = None
        if paths:
            absolute = [_absolute(value) for value in paths]
            missing = [path for path in absolute if not Path(path).exists()]
            if missing:
                raise OperationError("Media file not found: %s" % ", ".join(missing))
            items = list(self._media_pool().ImportMedia(absolute) or [])
            if not items:
                raise OperationError("Resolve did not import any of the requested media files.")
        if items is None and not media_ids:
            raise OperationError(
                "Nothing to append. Pass either media_ids (unique ids from list_media, for clips "
                "already in the Media Pool) or paths (absolute file paths to import and append). "
                "For a still image, use add_image instead so its duration is set."
            )
        if items is None:
            items = self._find_media_items(media_ids)

        timeline = self._timeline()
        # Resolve interprets mediaType=1 as VIDEO ONLY. Leave it out by default
        # so positioning an AV clip does not silently discard its audio.
        media_type = params.get("media_type")
        requested_type = params.get("track_type")
        if media_type is None and requested_type is not None:
            if str(requested_type).lower() not in ("audio", "video"):
                raise OperationError("track_type must be audio or video.")
            media_type = 2 if str(requested_type).lower() == "audio" else 1
        if media_type is not None:
            if media_type not in (1, 2):
                raise OperationError("media_type must be 1 (video only), 2 (audio only), or omitted for both.")
            media_type = int(media_type)
        track_type = "audio" if media_type == 2 else "video"
        track_index = params.get("track_index")
        if track_index is not None:
            track_index = int(track_index)
            if track_index < 1:
                raise OperationError("track_index must be at least 1.")
            if track_type == "audio":
                count = int(call(timeline, "GetTrackCount", 0, "audio") or 0)
                if track_index > count:
                    if not params.get("create_track", True):
                        raise OperationError("Audio track A%d does not exist and create_track is false." % track_index)
                    for _ in range(track_index - count):
                        if not call(timeline, "AddTrack", False, "audio"):
                            raise OperationError("Resolve refused to create the requested audio track.")
            else:
                track_index = self._ensure_video_track(
                    timeline, track_index, bool(params.get("create_track", True))
                )
        record_frame = params.get("record_frame")

        payload = items
        if (track_index is not None or record_frame is not None or media_type is not None
                or params.get("start_frame") is not None or params.get("end_frame") is not None):
            payload = []
            for item in items:
                clip_info = {"mediaPoolItem": item}
                if track_index is not None:
                    clip_info["trackIndex"] = int(track_index)
                if record_frame is not None:
                    clip_info["recordFrame"] = int(record_frame)
                if media_type is not None:
                    clip_info["mediaType"] = media_type
                frames = (call(item, "GetClipProperty", {}) or {}).get("Frames")
                try:
                    total = int(frames)
                except (TypeError, ValueError):
                    total = 0
                sf = int(params.get("start_frame", 0) or 0)
                ef = params.get("end_frame")
                if ef is not None:
                    ef = int(ef)
                    sub = call(item, "CreateSubClip", None, f"sub_{sf}_{ef}", sf, ef)
                    if sub is not None:
                        clip_info["mediaPoolItem"] = sub
                    else:
                        clip_info.update({"startFrame": sf, "endFrame": ef + 1})
                elif total > 1:
                    # AppendToTimeline's source end is exclusive (live checked
                    # in both Python and Lua on macOS Free 21.0.3.7).
                    ef = total
                    clip_info.update({"startFrame": sf, "endFrame": ef})
                payload.append(clip_info)

        created = self._media_pool().AppendToTimeline(payload) or []
        if not created:
            raise OperationError(
                "Resolve appended nothing. A still image needs add_image, and an explicit "
                "record_frame must land on empty space on that track."
            )
        return {
            "appended_count": len(created),
            "requested": len(items),
            "track_index": track_index,
            "record_frame": record_frame,
        }

    def _op_add_image(self, params):
        """Import one still image and place it on the timeline with a real duration."""
        raw_path = str(params.get("path", "")).strip()
        if not raw_path:
            raise OperationError("path is required and must be an absolute image file path.")
        path = _absolute(raw_path)
        if not Path(path).exists():
            raise OperationError("Image file not found: %s" % path)
        suffix = Path(path).suffix.lower()

        timeline = self._timeline()
        fps = self._project_rate()
        duration_frames = params.get("duration_frames")
        if duration_frames is None:
            seconds = params.get("duration_seconds")
            seconds = 5.0 if seconds is None else float(seconds)
            duration_frames = int(round(seconds * fps))
        duration_frames = max(1, int(duration_frames))

        track_index = self._ensure_video_track(
            timeline,
            params.get("track_index") or 1,
            bool(params.get("create_track", True)),
        )
        record_frame = params.get("record_frame")
        if record_frame is None and params.get("at_playhead"):
            record_frame = (
                int(call(timeline, "GetStartFrame", 0) or 0) + self._current_marker_frame(timeline)
            )

        pool = self._media_pool()
        existing = None
        for candidate in self._walk_media(pool.GetRootFolder(), "", 5000):
            if candidate.get("file_path") and _absolute(candidate["file_path"]) == path:
                existing = candidate.get("id")
                break
        if existing:
            media_item = self._find_media_items([existing])[0]
            reused = True
        else:
            imported = pool.ImportMedia([path]) or []
            if not imported:
                raise OperationError(
                    "Resolve could not import %s. Confirm the file is a supported image format." % path
                )
            media_item = imported[0]
            reused = False

        available = (call(media_item, "GetClipProperty", {}) or {}).get("Frames")
        try:
            available_frames = int(available)
        except (TypeError, ValueError):
            available_frames = 0

        clip_info = {
            "mediaPoolItem": media_item,
            "startFrame": 0,
            "endFrame": duration_frames,
            "trackIndex": int(track_index),
        }
        if record_frame is not None:
            clip_info["recordFrame"] = int(record_frame)

        created = pool.AppendToTimeline([clip_info]) or []
        fallback_used = False
        if not created and available_frames > 1:
            # Some builds refuse an endFrame beyond the still's reported length.
            clip_info["endFrame"] = min(duration_frames, available_frames)
            created = pool.AppendToTimeline([clip_info]) or []
            fallback_used = bool(created)
        if not created:
            clip_info.pop("startFrame", None)
            clip_info.pop("endFrame", None)
            created = pool.AppendToTimeline([clip_info]) or []
            fallback_used = bool(created)
        if not created:
            raise OperationError(
                "Resolve placed nothing on V%d. If record_frame was given, that space may already "
                "be occupied. Try another record_frame, another track_index, or omit both to append "
                "at the end of the track." % track_index
            )

        item = created[0]
        actual = call(item, "GetDuration", None)
        applied, rejected = self._apply_transform(item, params)
        result = {
            "item": self._item_id_after_rebuild(timeline, item),
            "name": call(item, "GetName", ""),
            "media_pool_id": call(media_item, "GetUniqueId", None),
            "reused_existing_media": reused,
            "is_recognised_image_format": suffix in IMAGE_SUFFIXES,
            "track_index": track_index,
            "record_frame": record_frame,
            "start": call(item, "GetStart", None),
            "requested_duration_frames": duration_frames,
            "actual_duration_frames": actual,
            "frame_rate": fps,
            "transform_applied": applied,
        }
        if rejected:
            result["transform_rejected"] = rejected
        notes = []
        if fallback_used:
            notes.append(
                "Resolve would not honour the exact requested length, so a shorter or default "
                "still duration was used."
            )
        try:
            if actual is not None and int(actual) != duration_frames:
                notes.append(
                    "Requested %d frames, Resolve created %d. Check Preferences > Editing > "
                    "Standard still duration or adjust the still manually in Resolve."
                    % (duration_frames, int(actual))
                )
        except (TypeError, ValueError):
            pass
        if notes:
            result["notes"] = notes
        return result

    def _op_set_clip_transform(self, params):
        item, info = self._resolve_one_item(params.get("item_id"), params.get("track_index"))
        applied, rejected = self._apply_transform(item, params)
        if not applied and not rejected:
            raise OperationError(
                "No transform values were supplied. Pass at least one of pan, tilt, pan_percent, "
                "tilt_percent, zoom, zoom_x, zoom_y, rotation, opacity, composite_mode, flip_x, "
                "flip_y, a crop value, or a mode such as scaling, resize_filter, dynamic_zoom_ease, "
                "retime_process, or motion_estimation."
            )
        result = {"item": info["id"], "applied": applied, "current": self._read_transform(item)}
        if rejected:
            result["rejected"] = rejected
            result["note"] = (
                "Resolve rejected the listed keys. Confirm they are supported on this clip type "
                "and Resolve version."
            )
        return result

    def _op_get_clip_transform(self, params):
        item, info = self._resolve_one_item(params.get("item_id"), params.get("track_index"))
        width, height = self._project_resolution()
        return {
            "item": info["id"],
            "timeline_resolution": {"width": width, "height": height},
            "transform": self._read_transform(item),
        }

    def _op_split_clip(self, params):
        """Rebuild a normal-speed clip, keeping a verified timeline checkpoint."""
        timeline = self._timeline()
        item, info = self._resolve_one_item(params.get("item_id"), params.get("track_index"))
        if info.get("track_type") not in ("video", "audio"):
            raise OperationError("Only normal-speed media clips can be split.")
        if call(item, "GetFusionCompCount", 0):
            raise OperationError("This clip has Fusion effects. Rebuilding would lose them; split it in Resolve instead.")
        if call(timeline, "GetIsTrackLocked", False, info["track_type"], info["track_index"]):
            raise OperationError("The clip's track is locked.")
        start, end = float(info["start"]), float(info["end"])
        if not start.is_integer() or not end.is_integer():
            raise OperationError("Subframe audio boundaries cannot be rebuilt safely by this tool.")
        start, end = int(start), int(end)
        frame = params.get("frame")
        if frame is not None and params.get("timecode"):
            raise OperationError("Pass frame or timecode, not both.")
        if frame is None and params.get("timecode"):
            fps = self._project_rate()
            frame = int(timeline.GetStartFrame()) + self._tc_frames(params["timecode"], fps) - self._tc_frames(timeline.GetStartTimecode(), fps)
        frame = self._playhead_frame(timeline) if frame is None else int(frame)
        if not start < frame < end:
            raise OperationError("Cut frame must be strictly inside the clip's [%d, %d) range." % (start, end))
        media = call(item, "GetMediaPoolItem", None)
        source_start = call(item, "GetSourceStartFrame", None)
        if media is None or source_start is None:
            raise OperationError("Resolve did not provide a media source range; nothing was changed.")
        # Source extraction's range validation also catches detectable retiming.
        self._source_window(item, start)
        source_fps = call(media, "GetClipProperty", None, "FPS")
        try:
            if source_fps and abs(float(source_fps) - self._project_rate()) > 0.01:
                raise OperationError("Mixed source/timeline frame rates cannot be split safely by reconstruction. Use Resolve's razor.")
        except (TypeError, ValueError):
            raise OperationError("Source frame rate could not be verified.")
        checkpoint, checkpoint_info = self._duplicate_current("Before split", open_duplicate=False)
        checkpoint_items = call(checkpoint, "GetItemListInTrack", [], info["track_type"], info["track_index"]) or []
        # The checkpoint is verified in track order; retain the copied item for grade copying.
        original_items = timeline.GetItemListInTrack(info["track_type"], info["track_index"]) or []
        source_index = next((index for index, candidate in enumerate(original_items)
                             if (info.get("unique_id") is not None and call(candidate, "GetUniqueId", None) == info.get("unique_id")) or candidate == item), None)
        if source_index is None or source_index >= len(checkpoint_items):
            raise OperationError("Could not identify the checkpoint clip; original was not removed.")
        saved_item = checkpoint_items[source_index]
        transform = self._read_transform(item)
        color = call(item, "GetClipColor", "")
        enabled = call(item, "GetClipEnabled", None)
        source_start = int(source_start)
        segments = []
        for begin, finish in ((start, frame), (frame, end)):
            segments.append({"mediaPoolItem": media, "startFrame": source_start + begin - start,
                             "endFrame": source_start + finish - start, "recordFrame": begin,
                             "trackIndex": info["track_index"], "mediaType": 1 if info["track_type"] == "video" else 2})
        if not self._is_current_timeline(self._project(), timeline):
            raise OperationError("The active timeline changed before the split. Nothing was removed; checkpoint: %s." % checkpoint_info["name"])
        try:
            self._delete_timeline_items(timeline, [(item, info)])
            pool = self._media_pool()
            if not self._is_current_timeline(self._project(), timeline):
                raise OperationError("The active timeline changed before the halves could be placed.")
            created = pool.AppendToTimeline(segments) or []
            if len(created) != 2:
                raise OperationError("Resolve created %d of 2 halves." % len(created))
            for piece, segment in zip(created, segments):
                expected_end = segment["recordFrame"] + segment["endFrame"] - segment["startFrame"]
                if call(piece, "GetStart", None) != segment["recordFrame"] or call(piece, "GetEnd", None) != expected_end:
                    raise OperationError("Resolve rebuilt a half at an unexpected position or duration.")
                _, rejected = self._apply_transform(piece, transform_params_from_props(transform), verify=True)
                if rejected:
                    raise OperationError("Resolve rejected restored transforms: %s." % sorted(rejected))
                if enabled is not None and not call(piece, "SetClipEnabled", False, enabled):
                    raise OperationError("Could not restore clip enabled state.")
                if color and not call(piece, "SetClipColor", False, color):
                    raise OperationError("Could not restore clip color.")
            # CopyGrades is part of the regular Resolve API, not a Studio AI feature.
            grade_copied = bool(call(saved_item, "CopyGrades", False, created)) if info["track_type"] == "video" else None
            if info["track_type"] == "video" and not grade_copied:
                raise OperationError("Could not preserve the current color-grade layer.")
        except Exception as exc:
            reopened = self._activate_timeline(self._project(), checkpoint)
            raise OperationError("Split failed: %s. Checkpoint '%s' contains the pre-edit timeline; %s. The attempted timeline may contain partial edits and has been retained."
                                 % (exc, checkpoint_info["name"], "opened the checkpoint for recovery" if reopened else "open that checkpoint manually"))
        return {"original": info["id"], "cut_frame": frame, "checkpoint": checkpoint_info,
                "halves": [{"side": side, "id": self._item_id_after_rebuild(timeline, piece),
                            "start": call(piece, "GetStart", None), "end": call(piece, "GetEnd", None), "duration": call(piece, "GetDuration", None)}
                           for side, piece in zip(("left", "right"), created)],
                "transform_preserved": True, "current_grade_layer_copied": grade_copied,
                "note": "Checkpoint retained. Rebuilt halves preserve static transforms, enabled state, clip color and current grade layer. Other grade layers, audio links, clip markers, fades and keyframes are not guaranteed; compare with the checkpoint before continuing."}

    def _build_ease_func(self, easing_name):
        import math
        easing = str(easing_name).lower().strip()

        def ease_fn(t):
            t_clamp = max(0.0, min(1.0, t))
            if easing in ("linear", "none_linear"):
                return t_clamp
            elif easing in ("ease_in", "quad_in"):
                return t_clamp * t_clamp
            elif easing in ("cubic_in",):
                return t_clamp * t_clamp * t_clamp
            elif easing in ("ease_out", "quad_out"):
                return 1.0 - (1.0 - t_clamp) * (1.0 - t_clamp)
            elif easing in ("cubic_out", "snap_in", "punch_in"):
                return 1.0 - math.pow(1.0 - t_clamp, 3)
            elif easing in ("ease", "quad_ease", "ease_in_out", "smoothstep"):
                return 2.0 * t_clamp * t_clamp if t_clamp < 0.5 else 1.0 - math.pow(-2.0 * t_clamp + 2.0, 2) / 2.0
            elif easing in ("cubic_ease", "smootherstep", "cinematic"):
                return t_clamp * t_clamp * t_clamp * (t_clamp * (t_clamp * 6.0 - 15.0) + 10.0)
            elif easing in ("circular_ease", "circ_ease", "circular"):
                return (1.0 - math.sqrt(1.0 - math.pow(2.0 * t_clamp, 2))) / 2.0 if t_clamp < 0.5 else (math.sqrt(1.0 - math.pow(-2.0 * t_clamp + 2.0, 2)) + 1.0) / 2.0
            elif easing in ("rebound_in", "back_in", "anticipation"):
                c1 = 1.70158
                c3 = c1 + 1.0
                return c3 * t_clamp * t_clamp * t_clamp - c1 * t_clamp * t_clamp
            elif easing in ("rebound_out", "back_out", "overshoot", "pop"):
                c1 = 1.70158
                c3 = c1 + 1.0
                return 1.0 + c3 * math.pow(t_clamp - 1.0, 3) + c1 * math.pow(t_clamp - 1.0, 2)
            elif easing in ("rebound_ease", "back_ease", "back_in_out"):
                c1 = 1.70158 * 1.525
                return (math.pow(2.0 * t_clamp, 2) * ((c1 + 1.0) * 2.0 * t_clamp - c1)) / 2.0 if t_clamp < 0.5 else (math.pow(2.0 * t_clamp - 2.0, 2) * ((c1 + 1.0) * (t_clamp * 2.0 - 2.0) + c1) + 2.0) / 2.0
            elif easing in ("elastic_out", "elastic", "spring"):
                c4 = (2.0 * math.pi) / 3.0
                return 0.0 if t_clamp == 0 else (1.0 if t_clamp == 1 else math.pow(2.0, -10.0 * t_clamp) * math.sin((t_clamp * 10.0 - 0.75) * c4) + 1.0)
            elif easing in ("none", "step"):
                return 1.0 if t_clamp >= 1.0 else 0.0
            return t_clamp * t_clamp * t_clamp * (t_clamp * (t_clamp * 6.0 - 15.0) + 10.0)

        return ease_fn

    def _op_animate_zoom(self, params):
        """Animate a clip's scale and framing with a bridge-owned Fusion Transform.

        Supports standard easing curves, Zoom Out direction, multi-keyframe
        arrays and presets. The Transform joins the bridge's Fusion segment, so
        blur, spotlight and user nodes stay connected.
        """
        item, info = self._resolve_one_item(params.get("item_id"), params.get("track_index"))
        if params.get("reset"):
            return self._fusion_reset(item, info, "zoom")

        preset = str(params.get("preset", params.get("scenario", ""))).lower().strip()
        direction = str(params.get("direction", params.get("zoom_type", "in"))).lower().strip()
        raw_start_zoom = params.get("start_zoom")
        raw_end_zoom = params.get("end_zoom")
        easing = str(params.get("easing", "")).lower().strip()

        # preset -> (default start, default end, default easing)
        presets = {
            "punch_in": (1.0, 1.35, "cubic_out"), "snap_in": (1.0, 1.35, "cubic_out"),
            "pop_in": (1.0, 1.38, "rebound_out"), "rebound": (1.0, 1.38, "rebound_out"),
            "overshoot": (1.0, 1.38, "rebound_out"),
            "slow_push": (1.0, 1.15, "linear"), "ken_burns": (1.0, 1.15, "linear"),
            "dramatic": (1.0, 1.60, "cubic_in"), "build_up": (1.0, 1.60, "cubic_in"),
            "reveal": (1.40, 1.0, "cubic_out"), "zoom_out": (1.40, 1.0, "cubic_out"),
            "cinematic": (1.0, 1.25, "cubic_ease"), "glide": (1.0, 1.25, "cubic_ease"),
        }
        if preset in presets:
            default_start, default_end, default_easing = presets[preset]
        elif direction in ("out", "zoom_out"):
            default_start, default_end, default_easing = 1.40, 1.0, "cubic_out"
        else:
            default_start, default_end, default_easing = 1.0, 1.5, "smootherstep"
        start_zoom = float(raw_start_zoom if raw_start_zoom is not None else default_start)
        end_zoom = float(raw_end_zoom if raw_end_zoom is not None else default_end)
        easing = easing or default_easing
        if direction in ("out", "zoom_out") and start_zoom < end_zoom:
            start_zoom, end_zoom = end_zoom, start_zoom

        start_cx = float(params.get("start_center_x", params.get("center_x", 0.5)))
        start_cy = float(params.get("start_center_y", params.get("center_y", 0.5)))
        end_cx = float(params.get("target_center_x", params.get("target_x", 0.5)))
        end_cy = float(params.get("target_center_y", params.get("target_y", 0.5)))

        raw_keyframes = params.get("keyframes")
        if isinstance(raw_keyframes, list) and len(raw_keyframes) >= 2:
            pairs = self._keyframe_offsets(item, raw_keyframes)
            series = self._sample_keyframes(pairs, {
                "size": lambda k: float(k.get("zoom", k.get("size", 1.0))),
                "x": lambda k: float(k.get("center_x", k.get("cx", 0.5))),
                "y": lambda k: float(k.get("center_y", k.get("cy", 0.5))),
            })
            start_frame, end_frame = pairs[0][0], pairs[-1][0]
            start_zoom, end_zoom = series["size"][0][1], series["size"][-1][1]
            easing = "multi_segment_keyframes"
            animate_center = True
        else:
            start_frame, end_frame = self._effect_range(item, params)
            series = {"size": self._sample_range(start_frame, end_frame, start_zoom, end_zoom, easing)}
            animate_center = any(abs(v - 0.5) > 1e-9 for v in (start_cx, start_cy, end_cx, end_cy))
            if animate_center:
                series["x"] = self._sample_range(start_frame, end_frame, start_cx, end_cx, easing)
                series["y"] = self._sample_range(start_frame, end_frame, start_cy, end_cy, easing)
        if min(value for _, value in series["size"]) <= 0:
            raise OperationError("Zoom values must be greater than 0 (1.0 is original size).")

        comp = self._fusion_comp(item, info)
        comp.Lock()
        edit = FusionEdit(self, comp, "zoom")
        try:
            node = edit.node("main", ("Transform",), "AIBridgeZoom")
            lines = [edit.bind("zoom", node)]
            lines += edit.animate("zoom", "Size", series["size"])
            if animate_center:
                lines += edit.animate_point("zoom", "Center", series["x"], series["y"])
            else:
                lines += edit.static_point("zoom", "Center", 0.5, 0.5)
            lua_ok = edit.lua(lines)
            fallback = False
            if lua_ok is False:
                # Keep the honest static fallback: a scale that holds, not a claimed animation.
                call(node, "ConnectInput", None, "Size", None)
                call(node, "SetInput", None, "Size", end_zoom)
                fallback = edit.check(node, "Size", end_frame, end_zoom) is True
            chain = edit.finish()
        except Exception:
            edit.rollback()
            raise
        finally:
            comp.Unlock()

        verified = edit.check(node, "Size", end_frame, end_zoom) if lua_ok is not False else False
        result = {
            "item": info["id"],
            "node": edit.name(node),
            # None: this build reported neither the script's end nor the value.
            "keyframes_created": lua_ok if lua_ok is not None else verified,
            "keyframes_verified": verified,
            "start_zoom": start_zoom,
            "end_zoom": end_zoom,
            "easing": easing,
            "start_frame": start_frame,
            "end_frame": end_frame,
            "frames": "clip offsets (0 = first frame of the clip)",
            "fusion_start_frame": edit.t0,
            "fusion_chain": chain,
        }
        if lua_ok is False:
            result["note"] = (
                "Fusion did not finish the keyframe script on this build. %s Open the clip on the "
                "Fusion page to animate it, or use set_clip_transform for a static scale."
                % ("A static Size of %.3f was applied instead." % end_zoom if fallback else "No zoom was applied.")
            )
        elif verified is None:
            result["note"] = ("Keyframes were sent, but this build did not let the bridge read the Size back. "
                              "Check the clip on the Fusion page or with inspect_fusion.")
        elif not verified:
            result["note"] = ("Size reads back differently from the requested end zoom. "
                              "Inspect the clip with inspect_fusion before continuing.")
        else:
            result["note"] = "%s zoom on %s, clip frames %d to %d." % (easing, info["id"], start_frame, end_frame)
        return result

    def _op_add_track(self, params):
        timeline = self._timeline()
        track_type = str(params.get("track_type", "video")).strip().lower()
        if track_type not in ("video", "audio", "subtitle"):
            raise OperationError("track_type must be video, audio, or subtitle.")
        count = max(1, min(int(params.get("count", 1) or 1), 8))
        added = 0
        for _ in range(count):
            if call(timeline, "AddTrack", False, track_type):
                added += 1
            else:
                break
        if not added:
            raise OperationError("Resolve refused to add a %s track." % track_type)
        return {
            "track_type": track_type,
            "added": added,
            "total": call(timeline, "GetTrackCount", 0, track_type),
        }

    def _op_set_track_name(self, params):
        timeline = self._timeline()
        track_type = str(params.get("track_type", "video")).strip().lower()
        index = int(params.get("track_index", 1))
        name = str(params.get("name", "")).strip()
        if not name:
            raise OperationError("name is required.")
        if not call(timeline, "SetTrackName", False, track_type, index, name):
            raise OperationError("Resolve refused to rename %s track %d." % (track_type, index))
        return {"track_type": track_type, "track_index": index, "name": name}

    def _op_insert_title(self, params):
        """Insert a title at the playhead. Text setting is best effort."""
        timeline = self._timeline()
        title = str(params.get("title_name", "") or "Text+").strip()
        item = None
        used = None
        for method in ("InsertFusionTitleIntoTimeline", "InsertTitleIntoTimeline"):
            function = getattr(timeline, method, None)
            if not callable(function):
                continue
            try:
                candidate = function(title)
            except Exception:
                candidate = None
            if candidate:
                item, used = candidate, method
                break
        if item is None:
            raise OperationError(
                "Resolve did not insert a title named '%s'. Use the exact name shown in the Edit "
                "page Titles list, for example 'Text+' or 'Text'. This depends on the Resolve "
                "version and installed title templates." % title
            )

        text = params.get("text")
        text_set = None
        if text is not None:
            text_set = self._set_title_text(item, str(text))
        applied, rejected = self._apply_transform(item, params)
        result = {
            "inserted": call(item, "GetName", title),
            "method": used,
            "start": call(item, "GetStart", None),
            "duration": call(item, "GetDuration", None),
            "text_set": text_set,
            "transform_applied": applied,
        }
        if rejected:
            result["transform_rejected"] = rejected
        if text is not None and not text_set:
            result["note"] = (
                "The title was inserted but its text could not be set through the scripting API. "
                "Type the text in the Inspector, or render the text with Remotion instead."
            )
        return result

    def _set_title_text(self, item, text):
        count = call(item, "GetFusionCompCount", 0) or 0
        for index in range(1, int(count) + 1):
            comp = call(item, "GetFusionCompByIndex", None, index)
            if comp is None:
                continue
            tools = call(comp, "GetToolList", None, False) or {}
            candidates = tools.values() if isinstance(tools, dict) else list(tools)
            for tool in candidates:
                for attribute in ("StyledText", "Text"):
                    current = call(tool, "GetInput", None, attribute)
                    if isinstance(current, str):
                        if current != text:
                            # Explicit setters work through the Lua proxy, where
                            # assigning a Python attribute is not supported.
                            call(tool, "SetInput", None, attribute, text)
                        if call(tool, "GetInput", None, attribute) == text:
                            return True
                    else:
                        # Some native Python wrappers only expose a string property.
                        try:
                            if isinstance(getattr(tool, attribute, None), str):
                                setattr(tool, attribute, text)
                                if getattr(tool, attribute, None) == text:
                                    return True
                        except Exception:
                            continue
        return False

    def _op_create_timeline(self, params):
        name = str(params.get("name", "")).strip()
        if not name:
            raise OperationError("name is required.")
        timeline = self._media_pool().CreateEmptyTimeline(name)
        if not timeline:
            raise OperationError(
                "Resolve could not create the timeline. The name may already be in use."
            )
        if isinstance(timeline, bool):
            return {"created": None, "active": None, "note": "Resolve did not identify the new timeline. Inspect list_timelines before editing or retrying."}
        result = {"created": timeline.GetName(), "active": self._activate_timeline(self._project(), timeline)}
        if not result["active"]:
            result["note"] = "The timeline was created, but Resolve did not confirm opening it. Inspect or open it before editing."
        return result

    def _op_set_playhead(self, params):
        timecode = str(params.get("timecode", "")).strip()
        if not timecode:
            raise OperationError("timecode is required in HH:MM:SS:FF format.")
        if not self._timeline().SetCurrentTimecode(timecode):
            raise OperationError(
                "Resolve rejected the timecode. Use the timeline's frame rate and HH:MM:SS:FF."
            )
        return {"timecode": timecode}

    def _op_open_page(self, params):
        page = str(params.get("page", "")).strip().lower()
        if page not in PAGES:
            raise OperationError("page must be one of: %s" % ", ".join(PAGES))
        self.resolve.OpenPage(page)
        return {"page": call(self.resolve, "GetCurrentPage", page)}

    def _marker_offset(self, timeline, params, required=False):
        """Resolve marker keys are offsets from timeline start; timeline_frame is absolute.

        Every other public frame (timeline_overview, split_clip, timeline_audio) is an
        absolute timeline frame, so accept that space explicitly and range-check both.
        """
        frame, absolute = params.get("frame"), params.get("timeline_frame")
        if frame is not None and absolute is not None:
            raise OperationError("Pass frame (relative to timeline start) or timeline_frame (absolute), not both.")
        start = int(call(timeline, "GetStartFrame", 0) or 0)
        if absolute is not None:
            offset = int(absolute) - start
        elif frame is not None:
            offset = int(frame)
        elif required:
            raise OperationError("Pass frame (relative to timeline start) or timeline_frame (absolute).")
        else:
            return self._current_marker_frame(timeline)
        end = call(timeline, "GetEndFrame", None)
        try:
            length = int(end) - start if end is not None else None
        except (TypeError, ValueError):
            length = None
        if offset < 0 or (length is not None and offset > length):
            raise OperationError(
                "Marker position is outside this timeline: offset %d, timeline_frame %d. Valid offsets are 0 to %s "
                "(timeline_frame %d to %s). Frames from timeline_overview and timeline_audio are absolute; "
                "pass them as timeline_frame." % (offset, start + offset, length if length is not None else "?",
                                                  start, start + length if length is not None else "?"))
        return offset

    @staticmethod
    def _marker_at(timeline, offset):
        markers = call(timeline, "GetMarkers", {}) or {}
        # JSON transports stringify numeric dictionary keys.
        return any(str(key) in (str(offset), "%s.0" % offset) for key in markers)

    def _op_add_marker(self, params):
        timeline = self._timeline()
        frame = self._marker_offset(timeline, params)
        color = str(params.get("color", "Blue"))
        name = str(params.get("name", "AI marker"))
        note = str(params.get("note", ""))
        duration = max(1, int(params.get("duration", 1) or 1))
        custom_data = str(params.get("custom_data", "resolve-ai-bridge"))
        start = int(call(timeline, "GetStartFrame", 0) or 0)
        if self._marker_at(timeline, frame):
            raise OperationError("A marker already exists at offset %d (timeline_frame %d). Delete it first or pick another frame."
                                 % (frame, start + frame))
        if not timeline.AddMarker(int(frame), color, name, note, duration, custom_data):
            raise OperationError(
                "Resolve could not add the marker at offset %d (timeline_frame %d). Check the colour name "
                "(for example Blue, Green, Red or Yellow)." % (frame, start + frame)
            )
        return {"frame": int(frame), "timeline_frame": start + int(frame), "frame_space": "frame is relative to timeline start",
                "color": color, "name": name}

    def _op_delete_marker(self, params):
        timeline = self._timeline()
        frame = self._marker_offset(timeline, params, required=True)
        start = int(call(timeline, "GetStartFrame", 0) or 0)
        if not timeline.DeleteMarkerAtFrame(frame):
            raise OperationError("No marker was deleted at offset %d (timeline_frame %d)." % (frame, start + frame))
        return {"deleted_frame": frame, "timeline_frame": start + frame}

    def _op_set_clip_property(self, params):
        item, info = self._find_timeline_items([params.get("item_id")])[0]
        name = str(params.get("property_name", "")).strip()
        if not name:
            raise OperationError("property_name is required.")
        value = params.get("value")
        if not item.SetProperty(name, value):
            available = plain(call(item, "GetProperty", {}) or {})
            raise OperationError(
                "Resolve rejected property '%s'. Current values: %s" % (name, json.dumps(available))
            )
        actual = plain(call(item, "GetProperty", None, name))
        result = {"item": info["id"], "property": name, "value": value, "read_back": actual}
        if actual is not None and str(actual) != str(value):
            try:
                same = abs(float(actual) - float(value)) < 1e-6
            except (TypeError, ValueError):
                same = False
            if not same:
                result["note"] = "Resolve accepted the call but reports %r, not %r." % (actual, value)
        return result

    def _op_set_clip_enabled(self, params):
        item, info = self._find_timeline_items([params.get("item_id")])[0]
        enabled = bool(params.get("enabled", True))
        if not item.SetClipEnabled(enabled):
            raise OperationError("Resolve could not change the clip enabled state.")
        actual = call(item, "GetClipEnabled", None)
        if actual is not None and bool(actual) != enabled:
            raise OperationError("Resolve accepted the change but the clip still reads enabled=%s." % bool(actual))
        return {"item": info["id"], "enabled": enabled}

    def _op_set_clip_color(self, params):
        item, info = self._find_timeline_items([params.get("item_id")])[0]
        color = str(params.get("color", "")).strip()
        ok = item.SetClipColor(color) if color else item.ClearClipColor()
        if not ok:
            raise OperationError(
                "Resolve rejected the clip color. Use a standard Resolve color name, or an empty "
                "value to clear it."
            )
        actual = call(item, "GetClipColor", None)
        if actual is not None and str(actual).lower() != color.lower():
            raise OperationError("Resolve accepted the color but the clip reads %r." % actual)
        return {"item": info["id"], "color": color or None}

    def _op_get_clip_grade(self, params):
        item, info = self._resolve_one_item(params.get("item_id"), track_hint="video")
        graph = call(item, "GetNodeGraph")
        num_nodes = call(graph, "GetNumNodes", 0) if graph else 0
        comp_count = call(item, "GetFusionCompCount", 0) or 0
        comp_names = call(item, "GetFusionCompNameList", []) or []
        versions = call(item, "GetVersionNameList", [], 0) or []
        current_version = call(item, "GetCurrentVersion", {}) or {}
        return {
            "item": info["id"],
            "name": info["name"],
            "num_color_nodes": num_nodes,
            "fusion_comp_count": comp_count,
            "fusion_comp_names": comp_names,
            "versions": versions,
            "current_version": current_version,
        }

    def _op_set_clip_grade(self, params):
        item, info = self._resolve_one_item(params.get("item_id"), track_hint="video")
        saturation = params.get("saturation")
        slope = params.get("slope", "1.0 1.0 1.0")
        offset = params.get("offset", "0.0 0.0 0.0")
        power = params.get("power", "1.0 1.0 1.0")
        node_index = str(params.get("node_index", 1))
        reset = bool(params.get("reset", False))

        graph = call(item, "GetNodeGraph")
        if reset and graph:
            call(graph, "ResetAllGrades")

        cdl_map = {"NodeIndex": str(node_index)}
        if saturation is not None:
            cdl_map["Saturation"] = str(float(saturation))
        if slope:
            cdl_map["Slope"] = " ".join(str(v) for v in slope) if isinstance(slope, (list, tuple)) else str(slope)
        if offset:
            cdl_map["Offset"] = " ".join(str(v) for v in offset) if isinstance(offset, (list, tuple)) else str(offset)
        if power:
            cdl_map["Power"] = " ".join(str(v) for v in power) if isinstance(power, (list, tuple)) else str(power)

        ok = item.SetCDL(cdl_map)
        return {
            "item": info["id"],
            "name": info["name"],
            "cdl": cdl_map,
            "applied": bool(ok),
        }

    # ------------------------------------------------------------- fusion ops

    def _fusion_comp(self, item, info, create=True):
        comp = call(item, "GetFusionCompByIndex", None, 1)
        if comp is None and create:
            comp = call(item, "AddFusionComp", None)
            if comp is None:
                raise OperationError(
                    "Resolve did not return a Fusion composition for %s. This clip type may not "
                    "accept Fusion effects." % info["id"])
        return comp

    def _fusion_reset(self, item, info, kind):
        """Remove every bridge stage of ``kind``; user nodes and other effects stay connected."""
        comp = self._fusion_comp(item, info, create=False)
        if comp is None:
            return {"item": info["id"], "reset": True, "removed": [], "note": "No Fusion composition; nothing to reset."}
        comp.Lock()
        try:
            keys = [key for key in _fusion_stages(comp) if key.partition(":")[0] == kind]
            chain = fusion_rebuild(comp, remove=keys) if keys else None
        finally:
            comp.Unlock()
        return {"item": info["id"], "reset": True, "removed": keys, "fusion_chain": chain,
                "note": ("Removed the bridge %s nodes; your own Fusion nodes and other bridge effects stay connected." % kind)
                if keys else "No bridge %s nodes were found; nothing was changed." % kind}

    def _effect_range(self, item, params):
        """Return clip-relative (start, end) offsets for an effect.

        ``start_frame``/``end_frame`` count from the clip's first frame.
        ``timeline_start_frame``/``timeline_end_frame`` take absolute timeline frames.
        """
        duration = int(call(item, "GetDuration", 0) or 0)
        clip_start = int(call(item, "GetStart", 0) or 0)

        def offset(key, default):
            absolute = params.get("timeline_" + key)
            if absolute is not None:
                return int(absolute) - clip_start
            value = params.get(key)
            return default if value is None else int(value)

        start = offset("start_frame", 0)
        end = offset("end_frame", duration - 1 if duration > 1 else start + 1)
        last = duration - 1 if duration > 0 else None
        if start < 0 or end <= start or (last is not None and end > last):
            raise OperationError(
                "Effect frames %d..%d (clip offsets) are outside this clip, which spans offsets 0..%s "
                "(timeline frames %d..%s). end must be after start."
                % (start, end, last if last is not None else "?", clip_start,
                   clip_start + last if last is not None else "?"))
        return start, end

    def _keyframe_offsets(self, item, keyframes):
        """Sort keyframes into (clip offset, dict); ``timeline_frame`` takes an absolute frame."""
        duration = int(call(item, "GetDuration", 0) or 0)
        clip_start = int(call(item, "GetStart", 0) or 0)
        pairs = []
        for key in keyframes:
            if not isinstance(key, dict):
                raise OperationError("Each keyframe must be an object with a frame or timeline_frame.")
            frame = int(key["timeline_frame"]) - clip_start if key.get("timeline_frame") is not None else int(key.get("frame", 0))
            if frame < 0 or (duration > 0 and frame > duration - 1):
                raise OperationError("Keyframe at clip offset %d is outside this clip (0..%d)." % (frame, duration - 1))
            pairs.append((frame, key))
        pairs.sort(key=lambda pair: pair[0])
        if any(a[0] == b[0] for a, b in zip(pairs, pairs[1:])):
            raise OperationError("Two keyframes share the same frame; give each keyframe its own frame.")
        return pairs

    def _sample_keyframes(self, pairs, fields, default_easing="smootherstep"):
        """Per-frame values between keyframes; ``fields`` maps a series name to a getter."""
        series = {name: [] for name in fields}
        for index in range(len(pairs) - 1):
            (f0, k0), (f1, k1) = pairs[index], pairs[index + 1]
            ease = self._build_ease_func(str(k1.get("easing", k0.get("easing", default_easing))).lower().strip())
            stop = f1 + 1 if index == len(pairs) - 2 else f1
            for frame in range(f0, stop):
                eased = ease((frame - f0) / float(f1 - f0))
                for name, get in fields.items():
                    a, b = get(k0), get(k1)
                    series[name].append((frame, a + (b - a) * eased))
        return series

    def _sample_range(self, start, end, a, b, easing):
        ease = self._build_ease_func(easing)
        span = float(end - start)
        return [(frame, a + (b - a) * ease((frame - start) / span)) for frame in range(start, end + 1)]

    @staticmethod
    def _fusion_summary(verified, lua_ok):
        if lua_ok is False:
            return "Fusion stopped before the bridge script finished; the Resolve Console shows the Lua error. Nothing was connected."
        if verified is None:
            return "Sent to Fusion. This build did not let the bridge read the result back; check it with inspect_fusion or the Fusion page."
        if not verified:
            return "The value Fusion reads back differs from the request. Inspect the clip with inspect_fusion."
        return None

    def _op_keyframe_clip_saturation(self, params):
        item, info = self._resolve_one_item(params.get("item_id"), track_hint="video")
        if params.get("reset"):
            return self._fusion_reset(item, info, "saturation")
        start_frame, end_frame = self._effect_range(item, params)
        start_sat = float(params.get("start_saturation", 1.0))
        end_sat = float(params.get("end_saturation", 0.0))
        easing = str(params.get("easing", "linear")).lower().strip()
        comp = self._fusion_comp(item, info)
        comp.Lock()
        edit = FusionEdit(self, comp, "saturation")
        try:
            node = edit.node("main", ("BrightnessContrast",), "AIBridgeSaturation")
            if not edit.has_input(node, "Saturation"):
                raise OperationError("Fusion's BrightnessContrast exposes no Saturation input on this build.")
            lines = [edit.bind("sat", node)]
            lines += edit.animate("sat", "Saturation", self._sample_range(start_frame, end_frame, start_sat, end_sat, easing))
            lua_ok = edit.lua(lines)
            if lua_ok is False:
                raise OperationError(self._fusion_summary(None, False))
            chain = edit.finish()
        except Exception:
            edit.rollback()
            raise
        finally:
            comp.Unlock()
        verified = edit.check(node, "Saturation", end_frame, end_sat)
        result = {"item": info["id"], "name": info["name"], "node": edit.name(node),
                  "start_frame": start_frame, "end_frame": end_frame, "frames": "clip offsets",
                  "start_saturation": start_sat, "end_saturation": end_sat, "easing": easing,
                  "fusion_start_frame": edit.t0, "applied": True, "verified": verified, "fusion_chain": chain}
        note = self._fusion_summary(verified, lua_ok)
        if note:
            result["note"] = note
        return result

    def _op_animate_color_fx(self, params):
        import random

        item, info = self._resolve_one_item(params.get("item_id"), track_hint="video")
        if params.get("reset"):
            return self._fusion_reset(item, info, "color_fx")
        start_frame, end_frame = self._effect_range(item, params)
        rainbow = params.get("rainbow", True)
        rainbow_cycles = float(rainbow) if isinstance(rainbow, (int, float)) and not isinstance(rainbow, bool) else (1.5 if rainbow else 0.0)
        tint_strength = float(params.get("tint_strength", 0.70))
        flicker = params.get("flicker", True)
        flicker_amp = float(flicker) if isinstance(flicker, (int, float)) and not isinstance(flicker, bool) else (0.05 if flicker else 0.0)
        flicker_freq = float(params.get("flicker_frequency", 2.2))
        saturation = float(params.get("saturation", 1.3))

        comp = self._fusion_comp(item, info)
        comp.Lock()
        edit = FusionEdit(self, comp, "color_fx")
        try:
            node = edit.node("main", ("ColorCorrector",), "AIBridgeColorFX")

            def first_input(*names):
                return next((name for name in names if edit.has_input(node, name)), None)

            sat_input = first_input("MasterSaturation", "Saturation1", "WheelSaturation1")
            angle_input = first_input("WheelTintAngle1")
            length_input = first_input("WheelTintLength1")
            gain_input = first_input("MasterRGBGain")
            missing = []
            lines = [edit.bind("cc", node)]
            if sat_input:
                lines += edit.static("cc", sat_input, saturation)
            else:
                missing.append("saturation")
            if rainbow_cycles > 0:
                if angle_input and length_input:
                    lines += edit.static("cc", length_input, tint_strength)
                    steps = max(16, (end_frame - start_frame) // 2)
                    keys = {}
                    for step in range(steps + 1):
                        frame = int(round(start_frame + (end_frame - start_frame) * step / float(steps)))
                        keys[frame] = (step / float(steps)) * rainbow_cycles
                    lines += edit.animate("cc", angle_input, sorted(keys.items()))
                else:
                    missing.append("rainbow tint")
            if flicker_amp > 0:
                if gain_input:
                    rng = random.Random(42)
                    pairs = []
                    for frame in range(start_frame, end_frame + 1):
                        wave = math.sin(frame * flicker_freq * 0.8) * 0.55 + math.cos(frame * flicker_freq * 1.6) * 0.30
                        pairs.append((frame, 1.0 + (wave + (rng.random() - 0.5) * 0.30) * flicker_amp))
                    lines += edit.animate("cc", gain_input, pairs)
                else:
                    missing.append("flicker")
            requested = 1 + (rainbow_cycles > 0) + (flicker_amp > 0)
            if len(missing) == requested:
                raise OperationError("Fusion's ColorCorrector exposes none of the inputs this effect needs on this build.")
            lua_ok = edit.lua(lines)
            if lua_ok is False:
                raise OperationError(self._fusion_summary(None, False))
            chain = edit.finish()
        except Exception:
            edit.rollback()
            raise
        finally:
            comp.Unlock()
        result = {"item": info["id"], "name": info["name"], "node": edit.name(node),
                  "start_frame": start_frame, "end_frame": end_frame, "frames": "clip offsets",
                  "rainbow_cycles": rainbow_cycles, "tint_strength": tint_strength,
                  "flicker_amplitude": flicker_amp, "saturation": saturation,
                  "fusion_start_frame": edit.t0, "applied": True, "fusion_chain": chain}
        if missing:
            result["not_applied"] = missing
            result["note"] = "This build's ColorCorrector lacks the inputs for: %s. Those parts were skipped." % ", ".join(missing)
        elif lua_ok is None:
            result["note"] = self._fusion_summary(None, None)
        return result

    # blur_type keyword -> (Fusion tool IDs to try, size inputs to try)
    BLUR_TYPES = (
        ("defocus", ("Defocus",), ("XDefocusSize", "YDefocusSize", "DefocusSize")),
        ("mosaic", ("Mosaic", "MosaicBlur"), ("BlockSize", "Size")),
        ("pixel", ("Mosaic", "MosaicBlur"), ("BlockSize", "Size")),
        ("directional", ("DirectionalBlur",), ("Length",)),
        ("motion", ("DirectionalBlur",), ("Length",)),
        ("", ("Blur",), ("XBlurSize", "YBlurSize")),
    )

    def _op_apply_blur_effect(self, params):
        """Apply a static or gradual blur to the full frame or a masked region."""
        item, info = self._resolve_one_item(params.get("item_id"), track_hint=params.get("track_index"))
        if params.get("reset"):
            return self._fusion_reset(item, info, "blur")
        blur_type = str(params.get("blur_type", "gaussian")).lower().strip()
        reg_ids, size_inputs = next((ids, inputs) for word, ids, inputs in self.BLUR_TYPES if word in blur_type)
        blur_size = float(params.get("blur_size", params.get("size", 20.0)))
        cx = float(params.get("center_x", params.get("x", 0.50)))
        cy = float(params.get("center_y", params.get("y", 0.50)))
        w = float(params.get("width", params.get("w", 1.0)))
        h = float(params.get("height", params.get("h", 1.0)))
        corner_radius = float(params.get("corner_radius", 0.0))
        soft_edge = float(params.get("soft_edge", 0.015))
        mask_shape = str(params.get("mask_shape", "rectangle")).lower().strip()
        tag = "".join(c for c in str(params.get("mask_name", params.get("name", "1"))) if c.isalnum()) or "1"
        animate = bool(params.get("animate", False))
        start_blur = float(params.get("start_blur", 0.0))
        end_blur = float(params.get("end_blur", blur_size))
        easing = str(params.get("easing", "smootherstep")).lower().strip()
        raw_keyframes = params.get("keyframes")
        use_keys = isinstance(raw_keyframes, list) and len(raw_keyframes) >= 2
        has_mask = w < 0.999 or h < 0.999 or cx != 0.50 or cy != 0.50 or use_keys
        start_frame, end_frame = self._effect_range(item, params)
        series = {}
        if use_keys:
            pairs = self._keyframe_offsets(item, raw_keyframes)
            series = self._sample_keyframes(pairs, {
                "size": lambda k: float(k.get("blur_size", k.get("size", blur_size))),
                "x": lambda k: float(k.get("center_x", k.get("cx", cx))),
                "y": lambda k: float(k.get("center_y", k.get("cy", cy))),
                "w": lambda k: float(k.get("width", k.get("w", w))),
                "h": lambda k: float(k.get("height", k.get("h", h))),
            })
            start_frame, end_frame = pairs[0][0], pairs[-1][0]
            final_size = series["size"][-1][1]
        elif animate:
            series["size"] = self._sample_range(start_frame, end_frame, start_blur, end_blur, easing)
            final_size = end_blur
        else:
            final_size = blur_size

        comp = self._fusion_comp(item, info)
        comp.Lock()
        edit = FusionEdit(self, comp, "blur:" + tag)
        try:
            node = edit.node("main", reg_ids, "AIBridgeBlur_" + tag)
            inputs = [name for name in size_inputs if edit.has_input(node, name)]
            if not inputs:
                raise OperationError("Fusion's %s node exposes none of %s on this build; choose blur_type='gaussian'."
                                     % (" / ".join(reg_ids), ", ".join(size_inputs)))
            lines = [edit.bind("blur", node)]
            for name in inputs:
                lines += edit.animate("blur", name, series["size"]) if "size" in series else edit.static("blur", name, blur_size)
            mask = None
            if has_mask:
                shape = "EllipseMask" if "ellipse" in mask_shape or "circle" in mask_shape else "RectangleMask"
                mask = edit.node("mask", (shape,), "AIBridgeMask_" + tag)
                lines.append(edit.bind("mask", mask))
                if use_keys:
                    lines += edit.animate("mask", "Width", series["w"]) + edit.animate("mask", "Height", series["h"])
                    lines += edit.animate_point("mask", "Center", series["x"], series["y"])
                else:
                    lines += edit.static("mask", "Width", w) + edit.static("mask", "Height", h)
                    lines += edit.static_point("mask", "Center", cx, cy)
                if shape == "RectangleMask":
                    lines += edit.static("mask", "CornerRadius", corner_radius)
                lines += edit.static("mask", "SoftEdge", soft_edge)
                lines.append(edit.connect("blur", "EffectMask", "mask"))
            else:
                lines.append(edit.connect("blur", "EffectMask"))
                edit.drop("mask")
            lua_ok = edit.lua(lines)
            if lua_ok is False:
                raise OperationError(self._fusion_summary(None, False))
            chain = edit.finish()
        except Exception:
            edit.rollback()
            raise
        finally:
            comp.Unlock()
        verified = edit.check(node, inputs[0], end_frame, final_size) if "size" in series else edit.check(node, inputs[0], 0, blur_size)
        result = {
            "item": info["id"],
            "blur_node": edit.name(node),
            "blur_type": call(node, "GetAttrs", None, "TOOLS_RegID") or reg_ids[0],
            "size_inputs": inputs,
            "mask_node": edit.name(mask) if mask is not None else None,
            "blur_size": blur_size,
            "animated": "size" in series,
            "start_blur": start_blur if animate and not use_keys else None,
            "end_blur": final_size if "size" in series else None,
            "start_frame": start_frame if series else None,
            "end_frame": end_frame if series else None,
            "frames": "clip offsets",
            "center": [cx, cy] if has_mask else [0.5, 0.5],
            "dimensions": [w, h] if has_mask else [1.0, 1.0],
            "verified": verified,
            "fusion_start_frame": edit.t0,
            "fusion_chain": chain,
        }
        result["note"] = self._fusion_summary(verified, lua_ok) or "Applied %s %s blur on %s." % (
            "animated" if series else "static", blur_type, info["id"])
        return result

    def _op_apply_spotlight_mask(self, params):
        """Apply a static or animated spotlight: dim the frame outside a soft mask."""
        item, info = self._resolve_one_item(params.get("item_id"), track_hint=params.get("track_index"))
        if params.get("reset"):
            return self._fusion_reset(item, info, "spotlight")
        cx = float(params.get("center_x", params.get("x", 0.50)))
        cy = float(params.get("center_y", params.get("y", 0.50)))
        radius = float(params.get("radius", params.get("size", 0.20)))
        sized = "radius" in params or "size" in params
        w = float(params.get("width", params.get("w", radius * 2 if sized else 0.40)))
        h = float(params.get("height", params.get("h", radius * 2 if sized else 0.40)))
        soft_edge = float(params.get("soft_edge", params.get("feather", 0.08)))
        ambient = max(0.0, min(1.0, float(params.get("ambient_brightness", params.get("base_gain", 0.08)))))
        spotlight_gain = float(params.get("spotlight_gain", params.get("gain", 1.0)))
        mask_shape = str(params.get("shape", params.get("mask_shape", "ellipse"))).lower().strip()
        tag = "".join(c for c in str(params.get("mask_name", params.get("name", "1"))) if c.isalnum()) or "1"
        raw_keyframes = params.get("keyframes")
        start_frame, end_frame = self._effect_range(item, params)
        series = {}
        if isinstance(raw_keyframes, list) and len(raw_keyframes) >= 2:
            pairs = self._keyframe_offsets(item, raw_keyframes)

            def size(axis):
                def get(k):
                    r = float(k.get("radius", k.get("size", radius)))
                    return float(k.get(axis, k.get(axis[0], r * 2)))
                return get
            series = self._sample_keyframes(pairs, {
                "x": lambda k: float(k.get("x", k.get("center_x", cx))),
                "y": lambda k: float(k.get("y", k.get("center_y", cy))),
                "w": size("width"), "h": size("height"),
            })
            start_frame, end_frame = pairs[0][0], pairs[-1][0]
        elif params.get("animate"):
            start_rad = float(params.get("start_radius", radius))
            end_rad = float(params.get("end_radius", 2.0 if params.get("expand") else radius))
            easing = str(params.get("easing", "cubic_out")).lower().strip()
            radii = self._sample_range(start_frame, end_frame, start_rad, end_rad, easing)
            series = {"w": [(f, r * 2) for f, r in radii], "h": [(f, r * 2) for f, r in radii]}

        comp = self._fusion_comp(item, info)
        comp.Lock()
        edit = FusionEdit(self, comp, "spotlight:" + tag)
        try:
            base = edit.node("base", ("BrightnessContrast",), "AIBridgeSpotlightBase_" + tag)
            gain = edit.node("gain", ("BrightnessContrast",), "AIBridgeSpotlightGain_" + tag)
            shape = "RectangleMask" if "rect" in mask_shape else "EllipseMask"
            mask = edit.node("mask", (shape,), "AIBridgeSpotlightMask_" + tag)
            merge = edit.node("merge", ("Merge",), "AIBridgeSpotlightMerge_" + tag)
            lines = [edit.bind("base", base), edit.bind("gain", gain), edit.bind("mask", mask), edit.bind("merge", merge)]
            lines += edit.static("base", "Gain", ambient) + edit.static("gain", "Gain", spotlight_gain)
            if "w" in series:
                lines += edit.animate("mask", "Width", series["w"]) + edit.animate("mask", "Height", series["h"])
            else:
                lines += edit.static("mask", "Width", w) + edit.static("mask", "Height", h)
            if "x" in series:
                lines += edit.animate_point("mask", "Center", series["x"], series["y"])
            else:
                lines += edit.static_point("mask", "Center", cx, cy)
            lines += edit.static("mask", "SoftEdge", soft_edge)
            lines += [edit.connect("merge", "Background", "base"), edit.connect("merge", "Foreground", "gain"),
                      edit.connect("merge", "EffectMask", "mask")]
            lua_ok = edit.lua(lines)
            if lua_ok is False:
                raise OperationError(self._fusion_summary(None, False))
            chain = edit.finish()
        except Exception:
            edit.rollback()
            raise
        finally:
            comp.Unlock()
        final_w = series["w"][-1][1] if "w" in series else w
        verified = edit.check(mask, "Width", end_frame if series else 0, final_w)
        result = {
            "item": info["id"],
            "base_node": edit.name(base),
            "gain_node": edit.name(gain),
            "mask_node": edit.name(mask),
            "merge_node": edit.name(merge),
            "ambient_brightness": ambient,
            "spotlight_gain": spotlight_gain,
            "center": [cx, cy],
            "dimensions": [w, h],
            "soft_edge": soft_edge,
            "animated": bool(series),
            "start_frame": start_frame if series else None,
            "end_frame": end_frame if series else None,
            "frames": "clip offsets",
            "verified": verified,
            "fusion_start_frame": edit.t0,
            "fusion_chain": chain,
        }
        result["note"] = self._fusion_summary(verified, lua_ok) or "Applied spotlight mask to %s." % info["id"]
        return result

    def _op_inspect_fusion(self, params):
        """Read-only view of a clip's Fusion nodes and the bridge segment. Never creates a comp."""
        item, info = self._resolve_one_item(params.get("item_id"), track_hint=params.get("track_index") or "video")
        comp = self._fusion_comp(item, info, create=False)
        if comp is None:
            return {"item": info["id"], "has_fusion": False, "tools": {}, "bridge_stages": {}}
        attrs = {key: call(comp, "GetAttrs", None, "COMPN_" + key) for key in ("GlobalStart", "GlobalEnd", "RenderStart", "RenderEnd")}
        tools = {}
        for tool in _fusion_tools(comp):
            inputs = []
            listed = call(tool, "GetInputList", None) or {}
            for inp in (listed.values() if isinstance(listed, dict) else listed):
                connected = call(inp, "GetConnectedOutput", None)
                source = call(connected, "GetTool", None) if connected is not None else None
                if source is not None:
                    inputs.append({"id": str(call(inp, "GetAttrs", "", "INPS_ID")), "connected_to": _fusion_name(source)})
            owned = _fusion_role(tool)
            tools[_fusion_name(tool)] = {"reg_id": call(tool, "GetAttrs", None, "TOOLS_RegID"),
                                         "connected_inputs": inputs,
                                         "bridge_stage": owned[0] if owned else None}
        stages = _fusion_stages(comp)
        media_out = _fusion_endpoint(comp, "MediaOut")
        chain = None
        if media_out is not None:
            try:
                source, keys = _fusion_walk(media_out, stages)
                chain = {"source": _output_name(source), "stages_before_media_out": list(reversed(keys))}
            except OperationError as exc:
                chain = {"error": str(exc)}
        return {"item": info["id"], "has_fusion": True, "comp": attrs, "tools": tools,
                "bridge_stages": {key: {role: _fusion_name(node) for role, node in nodes.items()} for key, nodes in stages.items()},
                "bridge_chain": chain}

    def _op_delete_clips(self, params):
        ids = params.get("item_ids") or []
        if not ids:
            raise OperationError("item_ids is required. Call timeline_overview for valid ids.")
        targets = self._find_timeline_items(ids)
        ripple = bool(params.get("ripple", False))
        deleted = self._delete_timeline_items(self._timeline(), targets, ripple)
        return {"deleted": deleted, "ripple": ripple}

    def _op_save_project(self, _params):
        if not self.resolve.GetProjectManager().SaveProject():
            raise OperationError("Resolve could not save the current project.")
        return {"saved": True, "project": self._project().GetName()}

    def _op_list_render_presets(self, _params):
        project = self._project()
        return {
            "presets": plain(call(project, "GetRenderPresetList", []) or []),
            "formats": plain(call(project, "GetRenderFormats", {}) or {}),
        }

    def _op_render_current_timeline(self, params):
        project = self._project()
        raw_output_dir = str(params.get("output_dir", "")).strip()
        if not raw_output_dir:
            raise OperationError("output_dir is required.")
        output_dir = _absolute(raw_output_dir)
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        preset = str(params.get("preset", "")).strip()
        if preset and not project.LoadRenderPreset(preset):
            raise OperationError(
                "Render preset '%s' was not found. Call list_render_presets for valid names."
                % preset
            )
        settings = {"TargetDir": output_dir}
        if params.get("name"):
            settings["CustomName"] = str(params["name"])
        if not project.SetRenderSettings(settings):
            raise OperationError("Resolve rejected the render settings.")
        job_id = project.AddRenderJob()
        if not job_id:
            raise OperationError("Resolve could not add a render job.")
        started = bool(project.StartRendering(job_id)) if params.get("start") else False
        return {
            "job_id": job_id,
            "started": started,
            "output_dir": output_dir,
            "preset": preset or None,
        }

    def _op_render_status(self, params):
        """Progress of queued render jobs, from Resolve's ordinary render API (works in Free)."""
        project = self._project()
        wanted = str(params.get("job_id") or "").strip()
        jobs = call(project, "GetRenderJobList", None)
        if isinstance(jobs, dict):
            # Lua may serialize an empty or keyed table as a mapping.
            jobs = list(jobs.values())
        if not isinstance(jobs, (list, tuple)) or any(not isinstance(job, dict) or not job.get("JobId") for job in jobs):
            raise OperationError("Resolve did not return a usable render queue. Check the Deliver page for queued jobs.")
        listed = {str(job["JobId"]): job for job in jobs}
        if wanted and wanted not in listed:
            raise OperationError("Render job '%s' is not in the queue. Call render_status without job_id to list jobs." % wanted)
        report = []
        for job_id in ([wanted] if wanted else list(listed)):
            job = listed[job_id]
            status = call(project, "GetRenderJobStatus", None, job_id)
            status = status if isinstance(status, dict) else {}
            entry = {
                "job_id": job_id,
                "status": status.get("JobStatus"),
                "percent": status.get("CompletionPercentage"),
                "time_remaining_ms": status.get("EstimatedTimeRemainingInMs"),
                "time_taken_ms": status.get("TimeTakenToRenderInMs"),
                "timeline": job.get("TimelineName"),
                "output": str(Path(job["TargetDir"]) / job["OutputFilename"]) if job.get("TargetDir") and job.get("OutputFilename") else None,
            }
            if status.get("Error"):
                entry["error"] = status["Error"]
            if not status:
                entry["note"] = "Resolve returned no status for this job."
            report.append(entry)
        rendering = call(project, "IsRenderingInProgress", None)
        return {"rendering": rendering if isinstance(rendering, bool) else None, "jobs": report,
                "note": None if report else "The render queue is empty."}

    def _source_window(self, item, timeline_frame):
        """Normal-speed source mapping; refuse known retiming rather than guessing."""
        fps = self._project_rate()
        media = call(item, "GetMediaPoolItem", None)
        source_fps = call(media, "GetClipProperty", None, "FPS")
        try:
            source_fps = float(source_fps)
            if not math.isfinite(source_fps) or source_fps <= 0:
                source_fps = fps
        except (ValueError, TypeError):
            source_fps = fps
        start = float(call(item, "GetStart", 0) or 0)
        end = float(call(item, "GetEnd", start) or start)
        source_start = call(item, "GetSourceStartFrame", None)
        if source_start is None:
            source_start = call(item, "GetLeftOffset", 0) or 0
        source_end = call(item, "GetSourceEndFrame", None)
        if source_end is not None:
            source_seconds = (float(source_end) - float(source_start) + 1) / source_fps
            if abs(source_seconds - (end - start) / fps) > max(2 / source_fps, 2 / fps):
                raise OperationError("Source extraction cannot map this retimed clip reliably. Use a rendered clip or normal-speed source.")
        position = min(max(float(timeline_frame), start), end)
        return float(source_start) / source_fps + (position - start) / fps, max(0, (end - position) / fps)

    @staticmethod
    def _ffmpeg_path(runtime_home=None):
        """Find a user-installed decoder or the installer's optional private binary."""
        import shutil
        binary = os.environ.get("RESOLVE_AI_BRIDGE_FFMPEG") or shutil.which("ffmpeg")
        if binary:
            return binary
        home = Path(runtime_home or os.environ.get("RESOLVE_AI_BRIDGE_HOME", Path.home() / ".resolve-ai-bridge")).expanduser()
        try:
            path = Path((home / "ffmpeg-path.txt").read_text(encoding="utf-8").strip())
            if not path.is_absolute():
                path = home / path
            return str(path) if path.is_file() and os.access(path, os.X_OK) else None
        except OSError:
            return None

    @staticmethod
    def _image_dimensions(path):
        """Read PNG/JPEG dimensions without optional Python image libraries."""
        import struct
        with Path(path).open("rb") as handle:
            header = handle.read(24)
            if header.startswith(b"\x89PNG\r\n\x1a\n") and len(header) == 24:
                return struct.unpack(">II", header[16:24])
            if header[:2] == b"\xff\xd8":
                handle.seek(2)
                while True:
                    byte = handle.read(1)
                    if not byte:
                        break
                    if byte != b"\xff":
                        continue
                    marker = handle.read(1)
                    while marker == b"\xff":
                        marker = handle.read(1)
                    if not marker or marker in (b"\xda", b"\xd9"):
                        break
                    if marker == b"\x01" or 0xD0 <= marker[0] <= 0xD8:
                        continue
                    length = handle.read(2)
                    if len(length) != 2:
                        break
                    length = struct.unpack(">H", length)[0]
                    if marker[0] in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        data = handle.read(5)
                        if len(data) == 5:
                            height, width = struct.unpack(">HH", data[1:])
                            return width, height
                        break
                    if length < 2:
                        break
                    handle.seek(length - 2, 1)
        return None, None

    def _op_timeline_frame(self, params):
        import base64
        import shutil
        import subprocess
        import tempfile

        timeline = self._timeline()
        fps = self._project_rate()
        requested_tc = params.get("timecode")
        requested_frame = params.get("frame")
        if requested_tc and requested_frame is not None:
            raise OperationError("Pass timecode or frame, not both.")
        if requested_frame is not None:
            # Public frame inputs are absolute, like timeline_overview and split_clip.
            start_tc = call(timeline, "GetStartTimecode", "00:00:00:00")
            offset = int(requested_frame) - int(call(timeline, "GetStartFrame", 0) or 0)
            requested_tc = self._frames_tc(self._tc_frames(start_tc, fps) + offset, fps, ";" in start_tc)
        if requested_tc:
            self._tc_frames(requested_tc, fps)
            if not timeline.SetCurrentTimecode(str(requested_tc)):
                raise OperationError("Resolve refused to seek to %s." % requested_tc)
        current_tc = call(timeline, "GetCurrentTimecode", "00:00:00:00")
        current_frame = self._playhead_frame(timeline)
        mode = str(params.get("mode", "auto")).lower()
        if mode not in ("auto", "source", "composite"):
            raise OperationError("mode must be auto, source, or composite.")
        fmt = str(params.get("format", "jpg")).lower().lstrip(".")
        if fmt == "jpeg":
            fmt = "jpg"
        if fmt not in ("png", "jpg"):
            raise OperationError("format must be jpg or png.")
        max_width = int(params.get("max_width", 1280))
        capture_dir = Path(tempfile.gettempdir()) / "resolve-frame-captures"
        capture_dir.mkdir(parents=True, exist_ok=True)
        _prune_temp_outputs(capture_dir, ("frame_*.png", "frame_*.jpg"))
        path = capture_dir / ("frame_%s.%s" % (uuid.uuid4().hex, fmt))
        method = None
        clip_name = None
        if mode in ("auto", "composite"):
            if call(self._project(), "ExportCurrentFrameAsStill", False, str(path)) and path.exists() and path.stat().st_size:
                method = "export_current_frame_as_still"
        if method is None and mode in ("auto", "source"):
            item, info = self._resolve_one_item("playhead")
            clip_name = info.get("name")
            media = call(item, "GetMediaPoolItem", None)
            file_path = call(media, "GetClipProperty", "", "File Path")
            if not file_path or not Path(file_path).is_file():
                raise OperationError("The visible clip has no readable source file. Source fallback cannot capture generators or offline media.")
            source_seconds, _ = self._source_window(item, current_frame) if Path(file_path).suffix.lower() not in IMAGE_SUFFIXES else (0.0, 0.0)
            ffmpeg = self._ffmpeg_path(self.runtime_home)
            if not ffmpeg:
                raise OperationError("Source capture needs ffmpeg on PATH (Free-compatible). Composite capture was unavailable.")
            try:
                result = subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", "%.9f" % source_seconds, "-i", str(file_path), "-frames:v", "1", str(path)], capture_output=True, timeout=45)
            except subprocess.TimeoutExpired:
                raise OperationError("Source frame extraction timed out.")
            if result.returncode == 0 and path.exists() and path.stat().st_size:
                method = "source_ffmpeg"
        if method is None:
            raise OperationError("Composite capture is unavailable on this Resolve build. Try mode='source' with ffmpeg installed; source images exclude timeline effects.")
        width, height = self._image_dimensions(path)
        resized = False
        if width and max_width > 0 and width > max_width:
            target = path.with_name(path.stem + "_small" + path.suffix)
            ffmpeg = self._ffmpeg_path(self.runtime_home)
            sips = shutil.which("sips")
            command = ([ffmpeg, "-v", "error", "-y", "-i", str(path), "-vf", "scale=%d:-1" % max_width, str(target)] if ffmpeg else
                       [sips, "--resampleWidth", str(max_width), str(path), "--out", str(target)] if sips else None)
            if command:
                try:
                    result = subprocess.run(command, capture_output=True, timeout=30)
                    if result.returncode == 0 and target.exists() and target.stat().st_size:
                        path.unlink()
                        path = target
                        width, height = self._image_dimensions(path)
                        resized = True
                except (OSError, subprocess.TimeoutExpired):
                    pass
        return {"timecode": current_tc, "frame": current_frame, "frame_space": "absolute_timeline",
                "clip_name": clip_name, "method": method, "composited": method == "export_current_frame_as_still",
                "note": "Source fallback excludes grades, Fusion, transforms, overlays and timeline retiming." if method == "source_ffmpeg" else "Native timeline still.",
                "width": width, "height": height, "resized": resized, "format": fmt,
                "image_base64": base64.b64encode(path.read_bytes()).decode("ascii"), "file_path": str(path),
                "file_kept_seconds": TEMP_OUTPUT_MAX_AGE}

    def _op_timeline_audio(self, params):
        import shutil
        import subprocess
        import tempfile
        import wave

        timeline = self._timeline()
        fps = self._project_rate()
        action = str(params.get("action", "analyze")).lower()
        actions = ("analyze", "silence_cuts", "energy_envelope", "onsets", "vad_clusters", "export_slice")
        if action not in actions:
            raise OperationError("Unknown audio action. Choose: %s" % ", ".join(actions))
        current_frame = self._playhead_frame(timeline)
        requested = params.get("item_id")
        if requested:
            target, info = self._find_timeline_items([requested])[0]
        else:
            track = int(params.get("track_index", 1))
            selected = (self._playhead_item(timeline, current_frame, "audio", track) or
                        self._playhead_item(timeline, current_frame, "video", track))
            if selected is None:
                raise OperationError("No enabled audio/video clip under the playhead on track %d. Pass an explicit item_id." % track)
            target, info = selected
        media = call(target, "GetMediaPoolItem", None)
        file_path = call(media, "GetClipProperty", "", "File Path")
        if not file_path or not Path(file_path).is_file():
            raise OperationError("Selected clip has no readable source audio file.")
        clip_start = float(call(target, "GetStart", 0) or 0)
        clip_end = float(call(target, "GetEnd", 0) or 0)
        origin = current_frame if clip_start <= current_frame < clip_end else clip_start
        if params.get("whole_clip"):
            origin = clip_start
        source_seconds, duration = self._source_window(target, origin)
        max_seconds = float(params.get("max_duration_seconds", 300))
        if not math.isfinite(max_seconds) or not 0 < max_seconds <= 3600:
            raise OperationError("max_duration_seconds must be between 0 and 3600.")
        duration = min(duration, max_seconds)
        if duration <= 0:
            raise OperationError("The selected source range is empty.")
        threshold = float(params.get("silence_threshold_db", -40))
        minimum = float(params.get("min_silence_duration", 0.3))
        if not math.isfinite(threshold) or not -120 <= threshold <= 0 or not math.isfinite(minimum) or minimum < 0:
            raise OperationError("Use a finite threshold from -120 to 0 dBFS and a nonnegative silence duration.")
        audio_dir = Path(tempfile.gettempdir()) / "resolve-audio-analysis"
        audio_dir.mkdir(parents=True, exist_ok=True)
        _prune_temp_outputs(audio_dir, ("slice_*.wav", "decode_*.wav"))
        slice_path = audio_dir / ("slice_%s.wav" % uuid.uuid4().hex)
        full_path = audio_dir / ("decode_%s.wav" % uuid.uuid4().hex)
        ffmpeg, afconvert = self._ffmpeg_path(self.runtime_home), shutil.which("afconvert")
        # Decoding time grows with the requested range; keep short calls on the old limit.
        decode_timeout = 90 + duration / 20
        keep_slice = False
        try:
            if ffmpeg:
                command = [ffmpeg, "-v", "error", "-y", "-ss", "%.9f" % source_seconds, "-i", str(file_path), "-t", "%.9f" % duration,
                           "-vn", "-acodec", "pcm_s16le", "-ar", "48000", str(slice_path)]
                result = subprocess.run(command, capture_output=True, timeout=decode_timeout)
                if result.returncode:
                    raise OperationError("ffmpeg could not decode the selected audio range: %s" % result.stderr.decode(errors="replace")[-500:])
            elif afconvert:
                result = subprocess.run([afconvert, "-f", "WAVE", "-d", "LEI16@48000", str(file_path), str(full_path)], capture_output=True, timeout=decode_timeout)
                if result.returncode:
                    raise OperationError("afconvert could not decode audio. Install ffmpeg for additional formats.")
                with wave.open(str(full_path), "rb") as source:
                    source.setpos(min(source.getnframes(), round(source_seconds * source.getframerate())))
                    remaining = min(source.getnframes() - source.tell(), round(duration * source.getframerate()))
                    with wave.open(str(slice_path), "wb") as output:
                        output.setparams(source.getparams())
                        output.setnframes(remaining)
                        while remaining:
                            size = min(remaining, 32768)
                            raw = source.readframes(size)
                            if len(raw) != size * source.getnchannels() * source.getsampwidth():
                                raise OperationError("Decoder returned incomplete audio.")
                            output.writeframesraw(raw)
                            remaining -= size
            else:
                raise OperationError("Audio analysis requires ffmpeg or macOS afconvert; neither requires Resolve Studio.")
            with wave.open(str(slice_path), "rb") as source:
                channels, rate, count = source.getnchannels(), source.getframerate(), source.getnframes()
                if source.getsampwidth() != 2:
                    raise OperationError("Decoder did not return 16-bit PCM audio.")
                if not count:
                    raise OperationError("No audio samples were decoded in the selected range.")
                duration = count / rate
                report = {"action": action, "item_id": info.get("id"), "clip_name": call(target, "GetName", ""),
                          "track_type": info.get("track_type"), "timecode": call(timeline, "GetCurrentTimecode", None),
                          "source_start_sec": source_seconds, "timeline_start_frame": origin, "frame_rate": fps,
                          "duration_sec": duration, "sample_rate": rate, "channels": channels,
                          "truncated": duration + 1 / fps < (clip_end - origin) / fps,
                          "scope": "source_audio", "note": "Source PCM only: excludes timeline gain, mute, fades, Fairlight effects, mixing and Fusion retiming."}
                if action == "export_slice":
                    # Confirm the declared last frame exists without allocating the whole WAV.
                    source.setpos(count - 1)
                    if len(source.readframes(1)) != channels * 2:
                        raise OperationError("Decoder returned incomplete audio.")
                    report.update(wav_path=str(slice_path), wav_kept_seconds=TEMP_OUTPUT_MAX_AGE)
                else:
                    self._analyze_pcm(source, report, params, threshold, minimum)
            keep_slice = action == "export_slice"
            return report
        except subprocess.TimeoutExpired:
            raise OperationError("Audio decoding timed out; select a shorter source or install ffmpeg for efficient range decoding.")
        finally:
            full_path.unlink(missing_ok=True)
            if not keep_slice:
                slice_path.unlink(missing_ok=True)

    @staticmethod
    def _analyze_pcm(source, report, params, threshold, minimum):
        """Stream PCM in bounded blocks. Keep exact integer sums and the original
        output window boundaries, including the last partial window."""
        import array
        import sys

        action, duration = report["action"], report["duration_sec"]
        fps, origin = report["frame_rate"], report["timeline_start_frame"]
        channels, rate, count = source.getnchannels(), source.getframerate(), source.getnframes()

        def blocks(size):
            for begin in range(0, count, size):
                finish = min(count, begin + size)
                raw = source.readframes(finish - begin)
                if len(raw) != (finish - begin) * channels * 2:
                    raise OperationError("Decoder returned incomplete audio.")
                block = array.array("h", raw)
                if sys.byteorder != "little":
                    block.byteswap()
                yield begin, finish, block

        def db(value):
            return 20 * math.log10(max(1e-6, value))
        def windows(seconds):
            size = max(1, round(rate * seconds))
            for begin, finish, block in blocks(size):
                energy = _sum_squares(block) / len(block) / (32768.0 ** 2)
                yield begin / rate, finish / rate, db(math.sqrt(energy))
        def interval(begin, finish):
            relative_start, relative_end = round(begin * fps), round(finish * fps)
            return {"start_sec": begin, "end_sec": finish, "duration_sec": finish - begin,
                    "start_frame": relative_start, "end_frame": relative_end,
                    "timeline_start_frame": origin + relative_start, "timeline_end_frame": origin + relative_end}
        if action == "analyze":
            peaks, squares = [0] * channels, [0] * channels
            for _, _, block in blocks(32768):
                for channel in range(channels):
                    values = block[channel::channels]
                    peaks[channel] = max(peaks[channel], max(values), -min(values))
                    squares[channel] += _sum_squares(values)
            levels = []
            for channel in range(channels):
                peak = peaks[channel] / 32768.0
                rms = math.sqrt(squares[channel] / count) / 32768.0
                levels.append({"channel": channel + 1, "peak_dbfs": round(db(peak), 2), "rms_dbfs": round(db(rms), 2), "is_clipping": peak >= 32767 / 32768})
            peak = max(level["peak_dbfs"] for level in levels)
            rms = db(math.sqrt(sum(squares) / (count * channels)) / 32768.0)
            report.update(peak_dbfs=peak, rms_dbfs=round(rms, 2), is_clipping=any(level["is_clipping"] for level in levels),
                          channel_levels=levels, health="warning_loud" if peak >= -0.5 else "warning_quiet" if rms <= -35 else "healthy")
        elif action in ("silence_cuts", "vad_clusters"):
            speech = action == "vad_clusters"
            boundary = float(params.get("threshold_db", -34)) if speech else threshold
            if not math.isfinite(boundary):
                raise OperationError("threshold_db must be finite.")
            regions, beginning = [], None
            for begin, finish, level in windows(0.05):
                selected = level > boundary if speech else level <= boundary
                if selected and beginning is None:
                    beginning = begin
                if not selected and beginning is not None:
                    if begin - beginning + 1e-9 >= (0 if speech else minimum):
                        regions.append(interval(beginning, begin))
                    beginning = None
            if beginning is not None and duration - beginning + 1e-9 >= (0 if speech else minimum):
                regions.append(interval(beginning, duration))
            report.update(threshold_db=boundary, frame_space="slice_relative; timeline_* fields are absolute", end_exclusive=True)
            report.update({"clusters" if speech else "cuts": regions, "clusters_count" if speech else "silence_intervals_count": len(regions)})
        elif action == "energy_envelope":
            envelope = [{"time_sec": begin, "rms_dbfs": round(level, 2)} for begin, _, level in windows(0.05)]
            report.update(envelope=envelope, samples_count=len(envelope))
        elif action == "onsets":
            previous, onsets = -120, []
            lead = float(params.get("lead_offset_ms", 160)) / 1000
            if not math.isfinite(lead):
                raise OperationError("lead_offset_ms must be finite.")
            for begin, _, level in windows(0.01):
                if level > -34 and level - previous > 6:
                    moment = max(0, begin - lead)
                    onsets.append({"onset_sec": moment, "frame": round(moment * fps), "timeline_frame": origin + round(moment * fps)})
                previous = level
            report.update(onsets=onsets, onsets_count=len(onsets), lead_offset_ms=lead * 1000)

    def _op_change_clip_speed(self, params):
        item, info = self._resolve_one_item(params.get("item_id"), track_hint=params.get("track_index") or "video")
        if info.get("track_type") != "video":
            raise OperationError("Fusion speed changes support video only; linked audio is unchanged.")
        supplied = [(key, params[key]) for key in ("speed", "speed_multiplier", "speed_percent", "slow_down_percent", "speed_up_percent") if params.get(key) is not None]
        if len(supplied) != 1:
            raise OperationError("Provide exactly one speed value: speed, speed_percent, slow_down_percent, or speed_up_percent.")
        key, value = supplied[0]
        try:
            speed = float(value)
            if key == "speed_percent":
                speed /= 100
            elif key == "slow_down_percent":
                speed = 1 - speed / 100
            elif key == "speed_up_percent":
                speed = 1 + speed / 100
        except (ValueError, TypeError):
            raise OperationError("Invalid speed value.")
        if not math.isfinite(speed) or speed <= 0:
            raise OperationError("speed must be finite and greater than zero.")
        method = str(params.get("method", "fusion")).lower()
        reverse = bool(params.get("reverse", False))
        if method in ("clip_attributes", "media_pool", "fps"):
            if reverse:
                raise OperationError("Clip FPS attributes cannot reverse playback.")
            media = call(item, "GetMediaPoolItem", None)
            try:
                original_fps = float(call(media, "GetClipProperty", None, "FPS"))
            except (ValueError, TypeError):
                raise OperationError("Resolve did not report the source frame rate.")
            new_fps = round(original_fps * speed, 6)
            if not math.isfinite(new_fps) or new_fps <= 0 or not call(media, "SetClipProperty", False, "FPS", str(new_fps)):
                raise OperationError("Resolve refused the new source frame rate.")
            actual = call(media, "GetClipProperty", None, "FPS")
            if actual is None or abs(float(actual) - new_fps) > 0.01:
                raise OperationError("Clip FPS read-back differs from the request. Inspect clip attributes before continuing.")
            return {"item_id": info["id"], "method": "clip_attributes_fps", "speed": speed,
                    "previous_clip_fps": original_fps, "clip_fps": actual,
                    "scope": "media_pool", "note": "Changes source interpretation for EVERY use of this media, relative to its current FPS. Does not provide a per-clip reset."}
        if method != "fusion":
            raise OperationError("method must be fusion or clip_attributes.")
        if reverse:
            raise OperationError("Reverse TimeSpeed source-range mapping is not verified; use Resolve's Change Clip Speed dialog for reverse playback.")
        comp = call(item, "GetFusionCompByIndex", None, 1)
        if not comp and abs(speed - 1) < 1e-9:
            return {"item_id": info["id"], "speed": 1.0, "changed": False, "note": "No bridge-owned speed node to reset."}
        comp = comp or call(item, "AddFusionComp", None)
        if not comp:
            raise OperationError("Could not access this clip's Fusion composition.")
        owner = "resolve-ai-bridge.change_clip_speed.v1"
        comp.Lock()
        created = False
        node = None
        output_input = None
        previous_output = None
        try:
            tools = comp.GetToolList(False) or {}
            values = list(tools.values()) if isinstance(tools, dict) else list(tools)
            owned = [tool for tool in values if call(tool, "GetData", None, "ResolveAIBridgeOwner") == owner]
            if len(owned) > 1:
                raise OperationError("Multiple bridge speed nodes found. Inspect Fusion before changing speed.")
            node = owned[0] if owned else None
            if node is None and abs(speed - 1) < 1e-9:
                return {"item_id": info["id"], "speed": 1.0, "changed": False,
                        "note": "No bridge-owned speed node to reset. Existing user/legacy TimeSpeed nodes were preserved."}
            if node is None:
                media_out = comp.FindTool("MediaOut1")
                if not media_out:
                    raise OperationError("Cannot locate MediaOut1; inspect Fusion before changing speed.")
                output_input = media_out.FindMainInput(1)
                previous_output = output_input.GetConnectedOutput() if output_input else None
                if not previous_output:
                    raise OperationError("MediaOut has no connected source; nothing was changed.")
                node = comp.AddTool("TimeSpeed")
                if not node:
                    raise OperationError("Resolve could not create the Free-compatible TimeSpeed node.")
                created = True
                node.SetAttrs({"TOOLS_Name": "ResolveAIBridgeTimeSpeed"})
                node.SetData("ResolveAIBridgeOwner", owner)
                if call(node, "GetData", None, "ResolveAIBridgeOwner") != owner:
                    raise OperationError("Could not mark the bridge-owned speed node.")
                if not node.FindMainInput(1).ConnectTo(previous_output):
                    raise OperationError("Could not connect the speed node to the existing Fusion chain.")
            # Neutral speed leaves every pre-existing connection intact.
            node.SetInput("Speed", speed)
            actual = call(node, "GetInput", None, "Speed")
            if actual is None or not math.isfinite(float(actual)) or abs(float(actual) - speed) > 1e-6:
                raise OperationError("TimeSpeed did not accept the requested speed; inspect Fusion.")
            interpolate = bool(params.get("interpolate_frames", True))
            interpolation_set = bool(call(node, "SetInput", False, "InterpolateBetweenFrames", 1.0 if interpolate else 0.0))
            if created and not output_input.ConnectTo(node.FindMainOutput(1)):
                raise OperationError("Could not connect the speed node to MediaOut.")
        except Exception:
            if created and node:
                if output_input and previous_output:
                    output_input.ConnectTo(previous_output)
                node.Delete()
            raise
        finally:
            comp.Unlock()
        return {"item_id": info["id"], "name": info.get("name"), "method": "fusion_timespeed", "speed": speed,
                "speed_percent": speed * 100, "reverse": False, "tool": getattr(node, "Name", "ResolveAIBridgeTimeSpeed"),
                "interpolate_frames": interpolate, "interpolation_set": interpolation_set,
                "note": "Video-only constant speed. Timeline duration and linked audio are unchanged. Existing Fusion connections are preserved; 1x neutralizes only the bridge-owned node."}

    def _op_create_compound_clip(self, params):
        timeline = self._timeline()
        ids = params.get("item_ids")
        if not ids:
            item_id = params.get("item_id")
            if item_id:
                ids = [item_id]
        if not ids:
            ids = ["playhead"]

        targets = self._find_timeline_items(ids)
        items = [item for item, _ in targets]

        clip_info = {}
        name = params.get("name")
        if name:
            clip_info["name"] = str(name).strip()
        tc = params.get("start_timecode")
        if tc:
            clip_info["startTimecode"] = str(tc).strip()

        created_item = timeline.CreateCompoundClip(items, clip_info) if clip_info else timeline.CreateCompoundClip(items)
        if not created_item:
            raise OperationError("Resolve could not create compound clip from the specified items.")

        new_id = self._item_id_after_rebuild(timeline, created_item) if not isinstance(created_item, bool) else None
        result = {
            "created_compound_clip": {
                "id": new_id,
                "name": str(call(created_item, "GetName", clip_info.get("name", "Compound Clip"))) if not isinstance(created_item, bool) else clip_info.get("name", "Compound Clip"),
                "duration": call(created_item, "GetDuration", None),
                "start_frame": call(created_item, "GetStart", None),
                "end_frame": call(created_item, "GetEnd", None),
                "unique_id": call(created_item, "GetUniqueId", None),
            },
            "source_items": [info["id"] for _, info in targets],
        }
        if not new_id:
            result["note"] = "Resolve reported creation but did not identify the new item. Inspect timeline_overview before targeting it."
        return result

    def _timeline_snapshot(self, timeline, include_track_state=True):
        """Read comparable structure without changing the active timeline."""
        tracks = []
        for kind in ("video", "audio", "subtitle"):
            for index in range(1, int(call(timeline, "GetTrackCount", 0, kind) or 0) + 1):
                clips = []
                items = call(timeline, "GetItemListInTrack", [], kind, index) or []
                for item, info in zip(items, self._summaries(items, kind, index)):
                    # Copies have new UUIDs, but identical source ranges and properties.
                    for key in ("id", "unique_id"):
                        info.pop(key, None)
                    info["source_start"] = call(item, "GetSourceStartFrame", None)
                    info["source_end"] = call(item, "GetSourceEndFrame", None)
                    info["properties"] = plain(call(item, "GetProperty", {}) or {})
                    info["fusion_count"] = call(item, "GetFusionCompCount", 0)
                    clips.append(info)
                tracks.append({"type": kind, "index": index, "name": call(timeline, "GetTrackName", "", kind, index),
                               "enabled": call(timeline, "GetIsTrackEnabled", None, kind, index) if include_track_state else None,
                               "locked": call(timeline, "GetIsTrackLocked", None, kind, index) if include_track_state else None, "clips": clips})
        return {"start": call(timeline, "GetStartFrame", None), "end": call(timeline, "GetEndFrame", None),
                "settings": {key: call(timeline, "GetSetting", None, key) for key in ("timelineFrameRate", "timelineResolutionWidth", "timelineResolutionHeight")},
                "tracks": tracks}

    def _timeline_fingerprint(self, timeline):
        import hashlib
        return hashlib.sha256(json.dumps(self._timeline_snapshot(timeline), sort_keys=True).encode()).hexdigest()

    @staticmethod
    def _timeline_identity(timeline):
        return {"id": call(timeline, "GetUniqueId", None), "name": call(timeline, "GetName", "")}

    @staticmethod
    def _same_timeline(first, second):
        if first is None or second is None:
            return False
        first_id = call(first, "GetUniqueId", None)
        second_id = call(second, "GetUniqueId", None)
        return str(first_id) == str(second_id) if first_id and second_id else first == second

    def _is_current_timeline(self, project, timeline):
        return self._same_timeline(call(project, "GetCurrentTimeline", None), timeline)

    def _activate_timeline(self, project, timeline):
        call(project, "SetCurrentTimeline", False, timeline)
        return self._is_current_timeline(project, timeline)

    def _duplicate_current(self, name, open_duplicate=True):
        project, original = self._project(), self._timeline()
        before = self._timeline_snapshot(original)
        unique_name = "%s — %s" % (str(name or (original.GetName() + " preview"))[:120], uuid.uuid4().hex[:8])
        duplicate = call(original, "DuplicateTimeline", None, unique_name)
        if duplicate is None or isinstance(duplicate, bool) or self._same_timeline(original, duplicate):
            raise OperationError("Resolve did not return a separate timeline copy; no clip edits were attempted.")
        try:
            # DuplicateTimeline may activate its copy. Resolve can report false
            # track-enabled flags on inactive timelines, so verify each while open.
            if not self._activate_timeline(project, original):
                raise OperationError("Could not reopen the original to verify its checkpoint.")
            if self._timeline_snapshot(original) != before:
                raise OperationError("Timeline changed while it was being copied; inspect both timelines before editing.")
            if not self._activate_timeline(project, duplicate):
                raise OperationError("Could not open the duplicate to verify its structure.")
            if self._timeline_snapshot(duplicate) != before:
                raise OperationError("The duplicate did not match the original timeline structure; no edit was attempted.")
            target = duplicate if open_duplicate else original
            if not self._activate_timeline(project, target):
                raise OperationError("Could not open the requested timeline after duplication.")
        except Exception:
            call(project, "SetCurrentTimeline", False, original)
            raise
        return duplicate, self._timeline_identity(duplicate)

    def _op_preview_timeline(self, params):
        original = self._timeline_identity(self._timeline())
        _, preview = self._duplicate_current(params.get("name"), open_duplicate=True)
        return {"original": original, "preview": preview, "active": "preview",
                "note": "Original retained. Call timeline_overview for NEW clip IDs, apply edits to the preview, then compare_timelines. No edits have been applied yet."}

    def _find_timeline(self, identifier):
        matches = []
        project = self._project()
        for index in range(1, int(project.GetTimelineCount() or 0) + 1):
            item = project.GetTimelineByIndex(index)
            if str(identifier) in (str(call(item, "GetUniqueId", None)), str(call(item, "GetName", ""))):
                matches.append(item)
        if len(matches) != 1:
            raise OperationError("Timeline identifier is missing or ambiguous. Use a unique ID from list_timelines.")
        return matches[0]

    def _op_compare_timelines(self, params):
        original = self._find_timeline(params.get("original"))
        preview = self._find_timeline(params.get("preview"))
        # Comparing without opening either timeline cannot reliably compare track
        # enabled/locked flags on all builds. Omit those flags from both snapshots.
        before = self._timeline_snapshot(original, include_track_state=False)
        after = self._timeline_snapshot(preview, include_track_state=False)
        changes = []
        for key in ("start", "end", "settings"):
            if before[key] != after[key]:
                changes.append({"field": key, "before": before[key], "after": after[key]})
        old = {(track["type"], track["index"]): track for track in before["tracks"]}
        new = {(track["type"], track["index"]): track for track in after["tracks"]}
        for key in sorted(old.keys() | new.keys()):
            if old.get(key) != new.get(key):
                changes.append({"track": "%s%d" % key, "before": old.get(key), "after": new.get(key)})
        before_markers = plain(call(original, "GetMarkers", {}) or {})
        after_markers = plain(call(preview, "GetMarkers", {}) or {})
        if before_markers != after_markers:
            changes.append({"field": "markers", "before": before_markers, "after": after_markers})
        return {"original": self._timeline_identity(original), "preview": self._timeline_identity(preview),
                "structurally_equal": not changes, "changes": changes,
                "limitations": "Compares track names/counts, ranges, source references, readable clip properties, Fusion counts and markers. Track enabled/locked flags are omitted because inactive timelines can report them incorrectly. Does not compare rendered pixels, internal Fusion graphs, full color grades or Fairlight processing."}

    def _op_project_health(self, params):
        timeline, project = self._timeline(), self._project()
        findings = []
        start, end = float(timeline.GetStartFrame()), float(timeline.GetEndFrame())
        # Health does not need full properties, Fusion graphs or two complete
        # passes. Preserve finding order: track issues, then missing sources.
        seen, missing = set(), []
        for kind, index, items in self._tracks(timeline):
            label = "%s%d" % (kind, index)
            if call(timeline, "GetIsTrackEnabled", None, kind, index) is False:
                findings.append({"type": "disabled_track", "track": label, "severity": "info"})
            if call(timeline, "GetIsTrackLocked", None, kind, index):
                findings.append({"type": "locked_track", "track": label, "severity": "info"})
            cursor = start
            spans = []
            check_gaps = True
            for position, row in enumerate(self._read_fields(items, _HEALTH_FIELDS), 1):
                clip_label = _clip_label(kind, index, position)
                path = row["GetMediaPoolItem.FilePath"]
                if path and path not in seen:
                    seen.add(path)
                    if not Path(path).exists():
                        uid = row["GetUniqueId"]
                        missing.append({"type": "missing_source", "item_id": str(uid) if uid else clip_label,
                                        "path": path, "severity": "warning"})
                left, right = row["GetStart"], row["GetEnd"]
                if (not all(type(value) in (float, int) and math.isfinite(value) for value in (left, right))
                        or right < left):
                    # Incomplete ranges can hide an occupied span. Do not invent
                    # gaps or abort unrelated health checks on other tracks.
                    check_gaps = False
                    findings.append({"type": "unreadable_range", "clip": clip_label, "severity": "warning",
                                     "note": "Cannot verify gaps on this track; refresh and inspect in Resolve."})
                    if row["GetClipEnabled"] is False:
                        findings.append({"type": "disabled_clip", "clip": clip_label, "severity": "info"})
                    continue
                spans.append((left, right, row["GetClipEnabled"], clip_label))
            for left, right, enabled, clip_label in sorted(spans, key=lambda span: span[0]):
                if enabled is False:
                    findings.append({"type": "disabled_clip", "clip": clip_label, "severity": "info"})
                if check_gaps and left > cursor:
                    findings.append({"type": "gap", "track": label, "start_frame": cursor, "end_frame": left, "severity": "info"})
                cursor = max(cursor, right)
            if check_gaps and spans and cursor < end:
                findings.append({"type": "gap", "track": label, "start_frame": cursor, "end_frame": end, "severity": "info"})
        findings.extend(missing)
        expected_fps = params.get("expected_frame_rate")
        expected_width, expected_height = params.get("expected_width"), params.get("expected_height")
        width, height = self._project_resolution()
        fps = self._project_rate()
        for field, actual, expected in (("frame_rate", fps, expected_fps), ("width", width, expected_width), ("height", height, expected_height)):
            if expected is not None and abs(float(actual) - float(expected)) > 0.01:
                findings.append({"type": "delivery_mismatch", "field": field, "actual": actual, "expected": expected, "severity": "warning"})
        findings.extend(self._free_limits(width, height, fps))
        return {"project": project.GetName(), "timeline": self._timeline_identity(timeline), "findings": findings,
                "warning_count": sum(f["severity"] == "warning" for f in findings),
                "scope": "Active timeline. Gaps/disabled tracks can be intentional. Missing-file checks may flag image-sequence patterns. Delivery settings are compared with the expectations you supply and, on Resolve Free, with Free's UHD/60 fps delivery ceiling; this does not inspect Fairlight mute automation or queued render settings."}

    def _free_limits(self, width, height, fps):
        """Timeline settings DaVinci Resolve (Free) cannot deliver: above UHD or 60 fps."""
        product = str(call(self.resolve, "GetProductName", "") or "")
        if "studio" in product.lower():
            return []
        severity = "warning" if product else "info"
        limits = []
        try:
            if max(int(width), int(height)) > FREE_MAX_LONG_EDGE or min(int(width), int(height)) > FREE_MAX_SHORT_EDGE:
                limits.append({"type": "free_resolution_limit", "actual": "%dx%d" % (int(width), int(height)),
                               "limit": "%dx%d" % (FREE_MAX_LONG_EDGE, FREE_MAX_SHORT_EDGE), "severity": severity,
                               "note": "DaVinci Resolve (Free) renders at most UHD. Lower the timeline resolution or render with Studio."})
            if float(fps) > FREE_MAX_FPS + 0.01:
                limits.append({"type": "free_frame_rate_limit", "actual": round(float(fps), 3), "limit": FREE_MAX_FPS,
                               "severity": severity,
                               "note": "DaVinci Resolve (Free) delivers at most 60 fps. Lower the timeline frame rate or render with Studio."})
        except (TypeError, ValueError):
            return []
        if limits and not product:
            for finding in limits:
                finding["note"] += " Resolve did not report its edition, so this applies only if you use the Free version."
        return limits

    def _op_bridge_capabilities(self, _params):
        import shutil
        instance = self.resolve
        project = call(call(instance, "GetProjectManager", None), "GetCurrentProject", None)
        timeline = call(project, "GetCurrentTimeline", None)
        ffmpeg = self._ffmpeg_path(self.runtime_home)
        return {"bridge_version": AGENT_VERSION, "resolve_version": call(instance, "GetVersionString", None),
                "product": call(instance, "GetProductName", None), "transport": self.transport,
                "timeline_open": timeline is not None,
                "api_present": {method: callable(getattr(timeline, method, None)) if timeline is not None else None for method in ("DuplicateTimeline", "GetMarkers", "AddMarker", "DeleteClips", "GetUniqueId")},
                "source_frame_decoder": ffmpeg is not None,
                "source_audio_decoder": bool(ffmpeg or shutil.which("afconvert")),
                "free_workflow": "On Free 21.1+, use Start AI Bridge (Lua): authenticated native file APIs carry the shared operations without Python inside Resolve. The older Python worker remains available on Python-enabled builds. Review tools use ordinary APIs and source decoding.",
                "limitations": ["API presence is not proof a call will succeed on this build; each operation checks its result.",
                                "Composite frame export is attempted at capture time; source fallback needs ffmpeg and excludes timeline effects.",
                                "Audio analysis reads source PCM, not the processed timeline mix.",
                                "Dialogue cut application supports an isolated clip or one aligned video/audio pair; complex timelines receive markers for manual review."]}

    def _op_review_silence(self, params):
        timeline = self._timeline()
        fingerprint = self._timeline_fingerprint(timeline)
        analysis_params = dict(params, action="silence_cuts", whole_clip=True)
        analysis = self._op_timeline_audio(analysis_params)
        if self._timeline_fingerprint(timeline) != fingerprint:
            raise OperationError("Timeline changed during analysis; no markers were added. Inspect the timeline and retry.")
        existing = call(timeline, "GetMarkers", {}) or {}
        markers, skipped = [], []
        timeline_start = float(timeline.GetStartFrame())
        for cut in analysis["cuts"]:
            start, end = cut["timeline_start_frame"], cut["timeline_end_frame"]
            marker_frame = start - timeline_start
            if end <= start or marker_frame in existing or str(marker_frame) in existing:
                skipped.append(cut)
                continue
            marker_id = uuid.uuid4().hex
            data = {"bridge": "silence-review-v1", "id": marker_id, "timeline_id": call(timeline, "GetUniqueId", None),
                    "fingerprint": fingerprint, "item_id": analysis["item_id"], "start": start, "end": end}
            ok = timeline.AddMarker(marker_frame, "Yellow", "Review silence", "Source audio appears silent; review before cutting.", end - start, json.dumps(data))
            if ok:
                markers.append(dict(cut, marker_id=marker_id, marker_frame=marker_frame))
            else:
                skipped.append(cut)
        return {"item_id": analysis["item_id"], "timeline": self._timeline_identity(timeline), "markers": markers,
                "skipped": skipped, "analysis_truncated": analysis["truncated"],
                "note": "Markers only; no clips removed. Audition candidates, then pass selected marker_ids to apply_silence_cuts. Selection applies on a new duplicate timeline."}

    def _op_apply_silence_cuts(self, params):
        """Apply reviewed ranges only to a dedicated dialogue clip or aligned AV pair."""
        timeline = self._timeline()
        wanted = params.get("marker_ids") or []
        if not wanted or len(wanted) != len(set(wanted)):
            raise OperationError("Provide a nonempty list of distinct reviewed marker_ids.")
        fingerprint = self._timeline_fingerprint(timeline)
        reviews = {}
        for marker in (call(timeline, "GetMarkers", {}) or {}).values():
            try:
                data = json.loads(marker.get("customData", ""))
            except (ValueError, TypeError):
                continue
            if isinstance(data, dict) and data.get("bridge") == "silence-review-v1":
                reviews[data.get("id")] = data
        selected = []
        for key in wanted:
            data = reviews.get(key)
            if not data or data.get("timeline_id") != call(timeline, "GetUniqueId", None) or data.get("fingerprint") != fingerprint:
                raise OperationError("A review marker is missing or stale. Run review_silence again after timeline edits.")
            selected.append(data)
        if len({data["item_id"] for data in selected}) != 1:
            raise OperationError("Select review markers from one dialogue clip at a time.")
        targets = self._timeline_items()
        # Whole-timeline ripple across arbitrary clips is deliberately not guessed.
        if not 1 <= len(targets) <= 2 or any(info["track_type"] not in ("audio", "video") for _, info in targets):
            raise OperationError("Automatic cleanup needs an isolated dialogue clip or one aligned video/audio pair. Use the review markers for manual cuts on this multi-clip timeline.")
        starts = {info["start"] for _, info in targets}
        ends = {info["end"] for _, info in targets}
        if len(starts) != 1 or len(ends) != 1 or (len(targets) == 2 and {info["track_type"] for _, info in targets} != {"audio", "video"}):
            raise OperationError("The video/audio pair must have identical timeline boundaries.")
        start, end = float(next(iter(starts))), float(next(iter(ends)))
        if not start.is_integer() or not end.is_integer():
            raise OperationError("Subframe clip boundaries cannot be rebuilt by this workflow.")
        start, end = int(start), int(end)
        ranges = sorted((int(data["start"]), int(data["end"])) for data in selected)
        if any(a < start or b > end or a >= b for a, b in ranges) or any(ranges[i][0] < ranges[i-1][1] for i in range(1, len(ranges))):
            raise OperationError("Selected silence ranges are invalid or overlap.")
        kept, cursor = [], start
        for begin, finish in ranges:
            if begin > cursor:
                kept.append((cursor, begin))
            cursor = finish
        if cursor < end:
            kept.append((cursor, end))
        if not kept:
            raise OperationError("These cuts would remove the entire dialogue clip. Nothing was changed.")
        originals = []
        for item, info in targets:
            if call(item, "GetFusionCompCount", 0) or call(timeline, "GetIsTrackLocked", False, info["track_type"], info["track_index"]):
                raise OperationError("Unlock tracks and use dialogue clips without Fusion compositions for automatic cleanup.")
            self._source_window(item, start)
            media = call(item, "GetMediaPoolItem", None)
            source = call(item, "GetSourceStartFrame", None)
            raw_fps = call(media, "GetClipProperty", None, "FPS")
            if media is None or source is None or (raw_fps and abs(float(raw_fps) - self._project_rate()) > 0.01):
                raise OperationError("Cannot safely rebuild this source range or mixed frame rate.")
            originals.append((item, info, media, int(source), self._read_transform(item)))
        original_identity = self._timeline_identity(timeline)
        preview, preview_identity = self._duplicate_current(params.get("name") or "Dialogue cleanup", open_duplicate=True)
        try:
            self._delete_timeline_items(preview, self._timeline_items(preview))
            batches = []
            record = start
            for begin, finish in kept:
                segment_items = []
                for original, info, media, source, transform in originals:
                    request = {"mediaPoolItem": media, "startFrame": source + begin - start,
                               "endFrame": source + finish - start, "recordFrame": record,
                               "trackIndex": info["track_index"], "mediaType": 1 if info["track_type"] == "video" else 2}
                    pool = self._media_pool()
                    if not self._is_current_timeline(self._project(), preview):
                        raise OperationError("The active timeline changed before dialogue could be placed on the preview.")
                    created = pool.AppendToTimeline([request]) or []
                    if len(created) != 1 or call(created[0], "GetStart", None) != record or call(created[0], "GetEnd", None) != record + finish - begin:
                        raise OperationError("Resolve returned an incorrect rebuilt dialogue segment.")
                    piece = created[0]
                    _, rejected = self._apply_transform(piece, transform_params_from_props(transform), verify=True)
                    if rejected:
                        raise OperationError("Could not restore the dialogue transform.")
                    if info.get("enabled") is not None and not call(piece, "SetClipEnabled", False, info["enabled"]):
                        raise OperationError("Could not restore enabled state.")
                    if info.get("color") and not call(piece, "SetClipColor", False, info["color"]):
                        raise OperationError("Could not restore clip color.")
                    if info["track_type"] == "video" and not call(original, "CopyGrades", False, [piece]):
                        raise OperationError("Could not copy the current grade layer.")
                    segment_items.append(piece)
                if len(segment_items) == 2 and not preview.SetClipsLinked(segment_items, True):
                    raise OperationError("Could not link the rebuilt video/audio segment.")
                batches.append({"start": record, "end": record + finish - begin, "item_ids": [call(piece, "GetUniqueId", None) for piece in segment_items]})
                record += finish - begin
            # Markers refer to the original timing. Clear only bridge review markers on the copy;
            # other markers remain, explicitly reported below rather than silently re-timed.
            for offset, marker in (call(preview, "GetMarkers", {}) or {}).items():
                try:
                    data = json.loads(marker.get("customData", ""))
                    if isinstance(data, dict) and data.get("bridge") == "silence-review-v1":
                        # JSON transports stringify numeric dictionary keys.
                        if not preview.DeleteMarkerAtFrame(float(offset)):
                            raise OperationError("Could not remove stale review markers on the preview.")
                except (ValueError, TypeError):
                    pass
        except Exception as exc:
            reopened = self._activate_timeline(self._project(), timeline)
            raise OperationError("Dialogue cleanup failed: %s. Original '%s' is intact%s. Partial preview '%s' retained for inspection."
                                 % (exc, original_identity["name"], " and reopened" if reopened else "; open it manually", preview_identity["name"]))
        return {"original": original_identity, "preview": preview_identity, "removed_frames": sum(b-a for a, b in ranges),
                "segments": batches, "selected_marker_ids": wanted,
                "note": "Original retained. Only selected intervals removed, with remaining segments closed up. Current grade layer and static transforms copied. Review fades, audio gain, other grade layers, clip metadata and any non-review markers before accepting the preview."}


    # ------------------------------------------------------------- dispatch

    def handlers(self):
        return {
            "status": self._op_status,
            "preview_timeline": self._op_preview_timeline,
            "compare_timelines": self._op_compare_timelines,
            "project_health": self._op_project_health,
            "bridge_capabilities": self._op_bridge_capabilities,
            "review_silence": self._op_review_silence,
            "apply_silence_cuts": self._op_apply_silence_cuts,
            "project_info": self._op_project_info,
            "list_timelines": self._op_list_timelines,
            "open_timeline": self._op_open_timeline,
            "timeline_overview": self._op_timeline_overview,
            "list_media": self._op_list_media,
            "import_media": self._op_import_media,
            "append_media": self._op_append_media,
            "add_image": self._op_add_image,
            "insert_title": self._op_insert_title,
            "set_clip_transform": self._op_set_clip_transform,
            "get_clip_transform": self._op_get_clip_transform,
            "split_clip": self._op_split_clip,
            "animate_zoom": self._op_animate_zoom,
            "add_track": self._op_add_track,
            "set_track_name": self._op_set_track_name,
            "create_timeline": self._op_create_timeline,
            "set_playhead": self._op_set_playhead,
            "open_page": self._op_open_page,
            "add_marker": self._op_add_marker,
            "delete_marker": self._op_delete_marker,
            "set_clip_property": self._op_set_clip_property,
            "set_clip_enabled": self._op_set_clip_enabled,
            "set_clip_color": self._op_set_clip_color,
            "get_clip_grade": self._op_get_clip_grade,
            "set_clip_grade": self._op_set_clip_grade,
            "keyframe_clip_saturation": self._op_keyframe_clip_saturation,
            "animate_color_fx": self._op_animate_color_fx,
            "apply_blur_effect": self._op_apply_blur_effect,
            "apply_spotlight_mask": self._op_apply_spotlight_mask,
            "apply_mask": self._op_apply_spotlight_mask,
            "inspect_fusion": self._op_inspect_fusion,
            "delete_clips": self._op_delete_clips,
            "save_project": self._op_save_project,
            "list_render_presets": self._op_list_render_presets,
            "render_current_timeline": self._op_render_current_timeline,
            "render_status": self._op_render_status,
            "timeline_frame": self._op_timeline_frame,
            "timeline_audio": self._op_timeline_audio,
            "create_compound_clip": self._op_create_compound_clip,
            "change_clip_speed": self._op_change_clip_speed,
        }

    def dispatch(self, operation, params=None):
        handlers = self.handlers()
        handler = handlers.get(str(operation))
        if handler is None:
            raise OperationError(
                "Unknown operation '%s'. Available: %s" % (operation, ", ".join(sorted(handlers)))
            )
        return plain(handler(params or {}))

    def queue_context(self):
        project = self.resolve.GetProjectManager().GetCurrentProject()
        timeline = project.GetCurrentTimeline() if project is not None else None
        def identity(obj):
            if obj is None:
                return None
            value = call(obj, "GetUniqueId", None)
            if not value:
                raise OperationError("Stable project/timeline identity unavailable; queued edits refused.")
            return str(value)
        return {"project_id": identity(project), "timeline_id": identity(timeline)}

    def heartbeat_payload(self, extra=None):
        payload = self._op_status({})
        payload.update({"pid": os.getpid(), "time": time.time()})
        if extra:
            payload.update(extra)
        return plain(payload)
