import json
import unittest
from unittest.mock import patch

from ruview_sensing.node_ui import server


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.worker = server.AutoCalibrator("local", "", idle_seconds=30)
        self.status = dict(
            status="collecting", boot_epoch="boot", session_id="manual",
            binding_digest="binding", source_node_ids=[1], grid_binding={"status": "active"},
            frame_count=1000, min_frames=1000, elapsed_s=600, min_duration_s=600,
        )
        self.presence = False
        self.age = 0
        self.posts = []
        self.success = True
        mock = patch.object(server, "server_request", side_effect=self.api)
        mock.start()
        self.addCleanup(mock.stop)

    def api(self, base, token, method, path, body=None):
        if method == "POST":
            self.posts.append((path.split("/")[-1], body))
            data = dict(success=self.success, session_id="next")
        elif path.endswith("/latest"):
            data = dict(age_ms=self.age * 1000, classification={"presence": self.presence})
        elif path.endswith("/status"):
            data = self.status
        else:
            self.fail(path)
        return 200, json.dumps(data).encode(), None

    def test_manual_finish_even_when_autostart_disabled(self):
        self.worker.enabled = False
        self.worker.mark_manual_start()
        self.presence = True
        self.worker.step(1)
        self.assertEqual(self.posts, [("stop", dict(boot_epoch="boot", session_id="manual",
                         binding_digest="binding", source_node_ids=[1]))])

    def test_stop_requires_time_frames_and_live_sources(self):
        for key, value in [("elapsed_s", 599), ("frame_count", 999), ("min_frames", 0),
                           ("grid_binding", {"status": "stale"}), ("missing_source_node_ids", [1]),
                           ("boot_epoch", None), ("session_id", None)]:
            with self.subTest(key=key), patch.dict(self.status, {key: value}):
                self.worker.step(1)
                self.assertFalse(self.posts)

    def test_auto_occupancy_cancels_before_finish(self):
        self.worker.auto_session_id = "manual"
        self.presence = True
        self.worker.step(0)
        self.assertEqual(self.posts[0][0], "cancel")

    def test_restart_preserves_binding_and_requires_continuous_empty_room(self):
        self.status.update(sequence_fault_node_ids=[1])
        self.worker.step(0)
        self.status = {"status": "none"}
        self.worker.step(5)
        self.age = 60
        self.worker.step(35)
        self.age = 0
        self.worker.step(40)
        self.worker.step(69)
        self.assertEqual([a for a, _ in self.posts], ["cancel"])
        self.worker.step(70)
        self.assertEqual(self.posts[1], ("start", {"binding_digest": "binding", "source_node_ids": [1]}))
        self.assertEqual(self.worker.auto_session_id, "next")

    def test_no_reset_of_completed_model(self):
        for status in ["fresh", "stale"]:
            self.status.update(status=status, sequence_fault_node_ids=[1])
            self.worker.step(0)
            self.assertEqual(self.worker.phase, "recovering_csi")
            self.assertFalse(self.posts)

    def test_failed_cancel_retries_without_starting_another_session(self):
        self.success = False
        self.status.update(sequence_fault_node_ids=[1])
        self.worker.step(0)
        self.worker.step(5)
        self.success = True
        self.worker.step(30)
        self.assertEqual([a for a, _ in self.posts], ["cancel", "cancel"])

    def test_automatic_finish(self):
        self.worker.auto_session_id = "manual"
        self.worker.step(0)
        self.assertEqual(self.posts[0][0], "stop")
        self.assertEqual(self.worker.phase, "fresh")

    def test_disabled_does_not_start_new_sessions(self):
        self.worker.enabled = False
        self.status = {"status": "none"}
        self.worker.step(0)
        self.worker.step(60)
        self.assertFalse(self.posts)
