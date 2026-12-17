import json
import tempfile
import unittest
from pathlib import Path

from tools.request_metrics import MAX_BYTES, prometheus, summarize


class RequestMetricsTests(unittest.TestCase):
    def test_summary_redacts_user_data_and_flags_uncertainty(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for i, state in enumerate(["completed", "unknown", "running", "failed", "private-value", []]):
                record = {"state": state, "error": "private-value", "result": {"path": "private-value"}}
                (root / f"{i}.json").write_text(json.dumps(record))
            result = summarize(root)
            self.assertNotIn("private-value", json.dumps(result))
            self.assertTrue(result["inspect_before_retry"])
            metrics = "\n".join(prometheus(result))
            self.assertIn('resolve_bridge_requests{state="unknown"} 1', metrics)
            self.assertIn("resolve_bridge_inspect_before_retry 1", metrics)
            self.assertNotIn("private-value", metrics)
            self.assertEqual(result["counts"]["invalid"], 2)
            self.assertEqual(result["counts"]["completed"], 1)
            self.assertEqual(len(list(root.iterdir())), 6)

    def test_partial_and_large_records_are_counted_separately(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "partial.json").write_bytes(b"{")
            (root / "large.json").write_bytes(b"x" * (MAX_BYTES + 1))
            counts = summarize(root)["counts"]
            self.assertEqual(counts["invalid"], 1)
            self.assertEqual(counts["oversized"], 1)
