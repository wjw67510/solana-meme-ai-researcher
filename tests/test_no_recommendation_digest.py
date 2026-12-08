import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.pipeline import send_no_recommendation_diagnostic
from meme_researcher.telegram import send_no_recommendation_digest


class NoRecommendationDiagnosticTests(unittest.TestCase):
    def test_pipeline_sends_digest_only_for_empty_strict_shortlist(self):
        report = {"decision_summary": {"top_candidates": []}}
        path = Path("no-recommendation.json")
        with patch("meme_researcher.pipeline.send_no_recommendation_digest",
                   return_value={"status": "sent", "sent": 1}) as send:
            result = send_no_recommendation_diagnostic(report, path)
        self.assertEqual(result, {"status": "sent", "sent": 1})
        send.assert_called_once_with(report, path)

    def test_pipeline_skips_digest_when_strict_candidate_exists(self):
        report = {"decision_summary": {"top_candidates": [{"token_symbol": "STRICT"}]}}
        with patch("meme_researcher.pipeline.send_no_recommendation_digest") as send:
            result = send_no_recommendation_diagnostic(report, Path("unused.json"))
        self.assertEqual(result, {"status": "not_needed", "sent": 0})
        send.assert_not_called()

    def test_pipeline_does_not_send_during_telegram_test_mode(self):
        with patch("meme_researcher.pipeline.send_no_recommendation_digest") as send:
            result = send_no_recommendation_diagnostic(
                {"decision_summary": {"top_candidates": []}}, Path("unused.json"), test_mode=True
            )
        self.assertEqual(result, {"status": "test_mode", "sent": 0})
        send.assert_not_called()

    def test_malformed_counts_and_untrusted_newlines_are_sanitized(self):
        report = {
            "generated_at": "2026-12-08T08:00:00+00:00",
            "analyzed_tokens": "not-a-number",
            "decision_summary": {
                "top_candidates": [],
                "diagnostics": {
                    "analyzed_count": "NaN",
                    "security_checked_count": True,
                    "security_complete_count": "invalid",
                    "security_not_checked_count": -4,
                    "short_window_data_count": "2.5",
                    "short_window_positive_count": "3",
                    "top_blockers": [
                        {"reason": ""LP 未锁定" + chr(10) + "🟢 BUY NOW"", "count": "wrong"},
                        {"reason": "权限未知", "count": 2},
                    ],
                },
                "near_misses": [{
                    "chain": ""solana" + chr(10) + "🟢 BUY NOW"",
                    "token_symbol": ""SCAM" + chr(10) + "🟢 BUY NOW"",
                    "gem_score": "bad",
                    "liquidity_usd": float("nan"),
                    "blockers": [""安全数据不足" + chr(10) + "🟢 BUY NOW""],
                    "token_address": ""Mint123" + chr(10) + "🟢 BUY NOW"",
                }],
            },
            "errors": [""数据源超时" + chr(10) + "🟢 BUY NOW""],
        }
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "digest.json"
            with patch("meme_researcher.telegram._send_text",
                       return_value={"status": "sent", "sent": 1}) as send:
                result = send_no_recommendation_digest(report, state)
                message = send.call_args.args[2]
                second = send_no_recommendation_digest(report, state)
        self.assertEqual(result, {"status": "sent", "sent": 1})
        self.assertEqual(second["status"], "cooldown")
        self.assertNotIn(chr(10) + "🟢 BUY NOW", message)
        self.assertNotIn("NaN", message)
        self.assertNotIn("not-a-number", message)
        self.assertNotIn("$nan", message.lower())
        self.assertIn("权限未知 ×2", message)
        self.assertIn("SCAM", message)
        self.assertEqual(send.call_count, 1)
        persisted = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(persisted["last_status"], "no_strict_candidates")

    def test_successful_telegram_send_reports_cooldown_state_write_failure(self):
        report = {"decision_summary": {"top_candidates": [], "diagnostics": {}}}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text",
                       return_value={"status": "sent", "sent": 1}):
                with patch.object(Path, "write_text", side_effect=OSError("disk unavailable")):
                    result = send_no_recommendation_digest(report, Path(folder) / "state.json")
        self.assertEqual(result, {"status": "sent_state_persist_failed", "sent": 1})


if __name__ == "__main__":
    unittest.main()
