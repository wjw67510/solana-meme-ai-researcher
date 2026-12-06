import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.telegram import send_candidate_alerts, send_test_message


class TelegramTests(unittest.TestCase):
    def test_missing_secrets_does_not_send(self):
        report = {"decision_summary": {"top_candidates": [{"chain": "solana", "token_address": "abc"}]}}
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {}, clear=True):
                result = send_candidate_alerts(report, Path(folder) / "sent.json")
        self.assertEqual(result["status"], "not_configured")

    def test_no_candidates_does_not_send(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
            with patch.dict(os.environ, env):
                result = send_candidate_alerts({"decision_summary": {"top_candidates": []}}, Path(folder) / "sent.json")
        self.assertEqual(result["status"], "no_candidates")


    def test_test_message_sends_without_candidate_report(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"ok": true, "result": {"message_id": 2}}'
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with patch.dict(os.environ, env):
            with patch("meme_researcher.telegram.urlopen", return_value=Response()) as mocked:
                result = send_test_message()
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 1)

    def test_success_sends_and_deduplicates(self):
        report = {
            "generated_at": "2026-12-06T00:00:00+00:00",
            "decision_summary": {"top_candidates": [{
                "chain": "solana", "token_address": "So111", "token_name": "Test",
                "token_symbol": "TST", "decision": "重点观察", "liquidity_usd": 50000,
                "volume_24h_usd": 80000, "buys_24h": 20, "sells_24h": 10,
            }]},
        }
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"ok": true, "result": {"message_id": 1}}'
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "sent.json"
            env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
            with patch.dict(os.environ, env):
                with patch("meme_researcher.telegram.urlopen", return_value=Response()) as mocked:
                    result = send_candidate_alerts(report, state)
                self.assertEqual(result["status"], "sent")
                self.assertEqual(result["sent"], 1)
                self.assertTrue(state.exists())
                second = send_candidate_alerts(report, state)
                self.assertEqual(second["status"], "already_sent")
        self.assertEqual(mocked.call_count, 1)


if __name__ == "__main__":
    unittest.main()
