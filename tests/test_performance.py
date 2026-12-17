"""Regression tests for incremental reads. No user projects or native imports."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from bridge import client, direct, lua_transport, transport
from bridge.operations import OperationError, ResolveOperations
from fakes import Clip, Media, Project, Resolve


class TimelineReadTests(unittest.TestCase):
    def setUp(self):
        self.clips = [Clip(0, 24), Clip(24, 48), Clip(0, 48, track=2),
                      Clip(0, 48, kind="audio"), Clip(0, 10, kind="subtitle")]
        self.project = Project(self.clips)
        self.timeline = self.project.current
        self.ops = ResolveOperations(lambda: Resolve(self.project))

    def test_pages_match_default_with_track_local_labels(self):
        full = self.ops.dispatch("timeline_overview")
        self.assertNotIn("next_offset", full)
        self.assertFalse(full["clips_truncated"])
        combined = []
        for offset, after in ((0, 2), (2, 4), (4, None), (100, None)):
            page = self.ops.dispatch("timeline_overview", {"offset": offset, "max_items": 2})
            self.assertEqual(page["tracks"], full["tracks"])
            self.assertEqual(page["offset"], offset)
            self.assertEqual(page["total_clips"], 5)
            self.assertEqual(page["next_offset"], after)
            self.assertEqual(page["clips_truncated"], after is not None)
            self.assertEqual(page["clips"], full["clips"][offset:offset + 2])
            combined.extend(page["clips"])
        self.assertEqual(combined, full["clips"])
        self.assertEqual([c["label"] for c in combined], ["V1.1", "V1.2", "V2.1", "A1.1", "S1.1"])
        with self.assertRaisesRegex(OperationError, "offset"):
            self.ops.dispatch("timeline_overview", {"offset": -1})

    def test_page_skips_off_page_metadata_and_preserves_missing_id_fallback(self):
        for item in self.clips:
            item.GetName = Mock(return_value="clip")
        self.clips[1].uid = None
        page = self.ops.dispatch("timeline_overview", {"offset": 1, "max_items": 1})
        self.assertEqual(page["clips"][0]["id"], "V1.2")
        self.assertEqual([item.GetName.call_count for item in self.clips], [0, 1, 0, 0, 0])

    def test_target_order_id_name_collisions_and_duplicates(self):
        first, second, third = self.clips[:3]
        first.name = "V1.2"
        third.name = second.uid
        pairs = self.ops._find_timeline_items(["V1.2", first.uid, second.uid, first.uid])
        self.assertEqual([item for item, _ in pairs], [second, first, second, first])
        with self.assertRaisesRegex(OperationError, "ambiguous"):
            self.ops._find_timeline_items(["clip"])
        with self.assertRaisesRegex(OperationError, "nope"):
            self.ops._find_timeline_items(["nope"])

    def test_topmost_playhead_short_circuits_and_uses_fresh_values(self):
        read_track = self.timeline.GetItemListInTrack
        with patch.object(self.timeline, "GetItemListInTrack", wraps=read_track) as read:
            self.assertIs(self.ops._resolve_one_item("current")[0], self.clips[2])
            read.assert_called_once_with("video", 2)
            self.clips[2].enabled = False
            self.assertIs(self.ops._resolve_one_item("playhead")[0], self.clips[0])
            self.assertIs(self.ops._resolve_one_item("playhead", "audio")[0], self.clips[3])
            self.clips[0].GetStart = Mock(side_effect=[0, 20])
            with self.assertRaisesRegex(OperationError, "changed"):
                self.ops._resolve_one_item("playhead", 1)

    def test_health_single_pass_skips_effects_checks_each_path_once_and_keeps_order(self):
        self.clips[0].enabled = False
        self.timeline.disabled.add(("video", 1))
        self.timeline.locked.add(("video", 2))
        for item in self.clips:
            item.GetProperty = Mock()
            item.media.props["File Path"] = "missing.mov"
        with patch.object(Path, "exists", return_value=False) as exists, \
                patch.object(self.timeline, "GetItemListInTrack", wraps=self.timeline.GetItemListInTrack) as read:
            health = self.ops.dispatch("project_health", {"expected_frame_rate": 30})
        self.assertEqual(read.call_count, 4)
        exists.assert_called_once()
        for item in self.clips:
            item.GetProperty.assert_not_called()
        self.assertEqual([row["type"] for row in health["findings"]],
                         ["disabled_track", "disabled_clip", "locked_track", "gap",
                          "missing_source", "delivery_mismatch"])
        self.assertEqual(health["findings"][-2]["item_id"], self.clips[0].uid)
        self.assertEqual(health["warning_count"], 2)

    def test_unreadable_range_warns_without_inventing_gaps_or_hiding_other_tracks(self):
        self.clips[0].GetStart = lambda: None
        health = self.ops.dispatch("project_health")
        self.assertEqual([row["clip"] for row in health["findings"] if row["type"] == "unreadable_range"],
                         ["V1.1"])
        self.assertEqual([row["track"] for row in health["findings"] if row["type"] == "gap"],
                         ["subtitle1"])

    def test_append_preserves_requested_order_and_repeated_ids_across_bins(self):
        first, second = self.media_bins()
        result = self.ops.dispatch("append_media", {"media_ids": [second.uid, first.uid, second.uid]})
        self.assertEqual(result["requested"], 3)
        self.project.pool.AppendToTimeline.assert_called_once_with([second, first, second])

    def media_bins(self):
        root, child = Mock(), Mock()
        first, second = Media(), Media()
        first.GetName = second.GetName = lambda: "same.mov"
        root.GetClipList.return_value = [first]
        root.GetSubFolderList.return_value = [child]
        child.GetClipList.return_value = [second]
        child.GetSubFolderList.return_value = []
        self.project.pool.GetRootFolder = Mock(return_value=root)
        self.project.pool.AppendToTimeline = Mock(side_effect=lambda payload: payload)
        return first, second

    def test_duplicate_names_cannot_mask_missing_ids_or_override_a_unique_id(self):
        first, second = self.media_bins()
        for wanted in (["same.mov"], ["same.mov", "missing"], ["missing", second.uid]):
            with self.assertRaises(OperationError):
                self.ops.dispatch("append_media", {"media_ids": wanted})
        self.project.pool.AppendToTimeline.assert_not_called()
        first.GetName = lambda: second.uid
        self.assertEqual(self.ops._find_media_items([second.uid]), [second])


class StartupTests(unittest.TestCase):
    def test_absent_and_unused_heartbeats_do_not_sleep(self):
        with tempfile.TemporaryDirectory() as folder, patch("time.sleep") as sleep:
            home = Path(folder)
            with patch.object(client, "HEARTBEAT_FILE", home / "agent.json"):
                self.assertIsNone(client.heartbeat())
            self.assertFalse(lua_transport.probe(home)["connected"])
            (home / "token.txt").write_text("fixture-only")
            (home / "lua-agent.json").write_text("{}")
            self.assertFalse(lua_transport.probe(home)["connected"])
            sleep.assert_not_called()

    def test_missing_library_probe_once_per_retry_window_including_after_describe(self):
        process = Mock(returncode=0, stdout='{"ok":false,"loadable":false}')
        with patch.dict(os.environ, RESOLVE_AI_BRIDGE_MODE="auto"), \
                patch.dict(direct._cache, probed=None, probed_at=0.0), \
                patch.dict(transport._state, ops=None), \
                patch.object(transport.lua_transport, "probe", return_value={"connected": False}), \
                patch.object(transport.client, "heartbeat", return_value=None), \
                patch.object(direct.subprocess, "run", return_value=process) as probe, \
                patch.object(direct.time, "monotonic", return_value=100.0) as clock:
            transport.describe()
            self.assertIsNone(transport.direct_operations())
            self.assertEqual(probe.call_count, 1)
            clock.return_value += transport.RETRY_SECONDS
            self.assertIsNone(transport.direct_operations())
            self.assertEqual(probe.call_count, 2)
            self.assertIsNone(transport.direct_operations(force=True))
            self.assertEqual(probe.call_count, 3)

    def test_aborted_or_invalid_probe_cannot_authorize_native_import(self):
        for code, payload in ((1, {"ok": True, "loadable": True}), (0, None), (0, {"loadable": "false"})):
            with self.subTest(code=code, payload=payload), patch.dict(direct._cache, probed=None), \
                    patch.object(direct.subprocess, "run",
                                 return_value=Mock(returncode=code, stdout=json.dumps(payload), stderr="")):
                self.assertIs(direct.probe()["loadable"], False)
