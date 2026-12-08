import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from meme_researcher import telegram


class NoRecommendationDigestRetrySafetyTests(unittest.TestCase):
    def setUp(self):
        self.env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        self.report = {"decision_summary": {"top_candidates": [], "diagnostics": {}}}

    def test_attempt_is_persisted_before_send_and_failed_delivery_enters_cooldown(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, self.env):
            state_path = Path(folder) / "nested" / "digest.json"

            def fail_after_reading_attempt(*args, **kwargs):
                state = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertIn("last_attempt_at", state)
                self.assertEqual(state["last_status"], "no_recommendation_send_attempted")
                return {"status": "network_error", "message": "delivery outcome unknown"}

            with patch("meme_researcher.telegram._send_text", side_effect=fail_after_reading_attempt):
                result = telegram.send_no_recommendation_digest(self.report, state_path)
            self.assertEqual(result["status"], "send_failed")

            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state["last_status"], "no_recommendation_send_failed_or_unknown")
            self.assertIn("last_attempt_at", state)
            with patch("meme_researcher.telegram._send_text") as retry:
                blocked = telegram.send_no_recommendation_digest(self.report, state_path)
            self.assertEqual(blocked["status"], "cooldown")
            retry.assert_not_called()

    def test_latest_attempt_takes_precedence_over_older_successful_send(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, self.env):
            state_path = Path(folder) / "digest.json"
            now = datetime.now(timezone.utc)
            state_path.write_text(json.dumps({
                "last_sent_at": (now - timedelta(hours=10)).isoformat(),
                "last_attempt_at": now.isoformat(),
            }), encoding="utf-8")
            with patch("meme_researcher.telegram._send_text") as retry:
                result = telegram.send_no_recommendation_digest(self.report, state_path)
            self.assertEqual(result["status"], "cooldown")
            retry.assert_not_called()

    def test_naive_or_future_cooldown_timestamps_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, self.env):
            state_path = Path(folder) / "digest.json"
            for timestamp in (
                "2026-12-08T10:00:00",
                (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            ):
                with self.subTest(timestamp=timestamp):
                    state_path.write_text(json.dumps({"last_attempt_at": timestamp}), encoding="utf-8")
                    with patch("meme_researcher.telegram._send_text") as send:
                        result = telegram.send_no_recommendation_digest(self.report, state_path)
                    self.assertEqual(result["status"], "invalid_cooldown_state")
                    send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
