import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.telegram import send_candidate_alerts, send_test_message, send_golden_leaderboard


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

    def test_golden_leaderboard_is_readable_and_has_contract_link(self):
        tracker = {
            "tracked_tokens": 1, "observed_count_24h": 1, "awaiting_followup_count_24h": 0,
            "top_10_24h": [{
                "chain": "solana", "symbol": "ZEPE", "name": "Zepe Token",
                "address": "So11111111111111111111111111111111111111112",
                "initial_market_cap_usd": 10000, "current_market_cap_usd": 15000,
                "peak_market_cap_usd": 16000, "current_multiple": 1.5,
                "peak_multiple": 1.6, "drawdown_from_peak_pct": -6.25,
                "liquidity_usd": 5000, "volume_24h_usd": 12000,
                "risk_flags": ["流动性偏低"],
            }],
        }
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}):
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                result = send_golden_leaderboard(tracker)
        message = sender.call_args.args[2]
        self.assertEqual(result["status"], "sent")
        self.assertIn("\\n", message)
        self.assertIn("So11111111111111111111111111111111111111112", message)
        self.assertIn("https://solscan.io/token/", message)
        self.assertIn("风险提示：流动性偏低", message)
        self.assertNotIn("\\\\n", message)


if __name__ == "__main__":
    unittest.main()
