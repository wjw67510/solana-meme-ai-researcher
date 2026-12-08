import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from meme_researcher.pipeline import _checkpoint_json_to_github
from meme_researcher.telegram import send_recommendation_followup_alerts


class _FakeResponse:
    def __init__(self, body=b"{}"):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def _security_summary(risk_count=1):
    risks = [f"安全风险-{index}：" + ("X" * 1700) for index in range(risk_count)]
    return {
        "records": [{
            "chain": "solana",
            "token_address": "MintDurableAlert",
            "token_symbol": "DURABLE",
            "status": "严重回撤/风险升高",
            "checked_this_run": True,
            "attempted_this_run": True,
            "security_alert_pending": True,
            "security_alert_pending_reasons": ["推荐资格撤销：检测到无法卖出"],
            "security_alert_pending_observed_risks": risks,
            "security_alert_pending_event_id": "event-durable-1",
            "security_review": {"status": "复核发现关键风险", "complete": True},
            "security_review_status": "本轮已完成安全复核",
            "entry_price_usd": 0.001,
            "current_price_usd": 0.0004,
            "current_multiple": 0.4,
            "max_multiple": 1.0,
            "max_drawdown_pct": -60,
            "liquidity_change_pct": -70,
        }]
    }


class DurableFollowupTelegramTests(unittest.TestCase):
    def setUp(self):
        self.env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}

    def test_failed_delivery_is_retryable_and_event_is_acknowledged_only_after_all_chunks(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, self.env):
            state_path = Path(folder) / "followup.json"
            sends = [
                {"status": "send_failed", "sent": 0, "message": "temporary network failure"},
            ]
            with patch("meme_researcher.telegram._send_text", side_effect=sends) as sender:
                first = send_recommendation_followup_alerts(_security_summary(1), state_path)

            self.assertEqual(first["status"], "partial_or_failed")
            self.assertEqual(first["sent_events"], [])
            state = json.loads(state_path.read_text(encoding="utf-8"))
            saved = state["solana:MintDurableAlert"]
            self.assertFalse(saved["complete"])
            self.assertEqual(saved["delivered_chunks"], [])
            self.assertEqual(saved["event_id"], "event-durable-1")
            self.assertEqual(sender.call_count, 1)

            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as retry:
                second = send_recommendation_followup_alerts(_security_summary(1), state_path)

            self.assertEqual(second["status"], "sent")
            self.assertEqual(len(second["sent_events"]), 1)
            self.assertEqual(second["sent_events"][0]["event_id"], "event-durable-1")
            self.assertEqual(second["sent_events"][0]["pending_reasons"], ["推荐资格撤销：检测到无法卖出"])
            self.assertEqual(retry.call_count, 1)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertTrue(state["solana:MintDurableAlert"]["complete"])

    def test_partial_multi_message_delivery_resumes_only_undelivered_chunks(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, self.env):
            state_path = Path(folder) / "followup.json"
            report = _security_summary(8)
            with patch(
                "meme_researcher.telegram._send_text",
                side_effect=[
                    {"status": "sent", "sent": 1},
                    {"status": "send_failed", "sent": 0, "message": "rate limited"},
                ],
            ) as first_sender:
                first = send_recommendation_followup_alerts(report, state_path)

            self.assertEqual(first["status"], "partial_or_failed")
            self.assertEqual(first["sent_events"], [])
            self.assertEqual(first_sender.call_count, 2)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            saved = state["solana:MintDurableAlert"]
            self.assertFalse(saved["complete"])
            delivered_before_retry = saved["delivered_chunks"]
            self.assertEqual(len(delivered_before_retry), 1)

            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as retry_sender:
                second = send_recommendation_followup_alerts(report, state_path)

            self.assertEqual(second["status"], "sent")
            self.assertEqual(len(second["sent_events"]), 1)
            self.assertEqual(second["sent_events"][0]["event_id"], "event-durable-1")
            self.assertEqual(retry_sender.call_count, saved["expected_chunks"] - len(delivered_before_retry))
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertTrue(state["solana:MintDurableAlert"]["complete"])
            self.assertEqual(
                len(state["solana:MintDurableAlert"]["delivered_chunks"]),
                state["solana:MintDurableAlert"]["expected_chunks"],
            )

    def test_checkpoint_must_succeed_before_telegram_delivery(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, self.env):
            state_path = Path(folder) / "followup.json"
            callback = lambda *_args: False
            with patch("meme_researcher.telegram._send_text") as sender:
                result = send_recommendation_followup_alerts(
                    _security_summary(1), state_path, checkpoint_callback=callback
                )
            self.assertEqual(result["status"], "partial_or_failed")
            self.assertEqual(result["sent_events"], [])
            sender.assert_not_called()


class DurableGitHubCheckpointTests(unittest.TestCase):
    def test_checkpoint_uses_main_contents_api_and_stores_exact_state(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendation_tracker.json"
            state = {"recommendations": [{"token_address": "MintA", "pending": True}]}
            get_body = json.dumps({"sha": "existing-file-sha"}).encode("utf-8")
            with patch.dict(os.environ, {
                "GITHUB_REPOSITORY": "wjw67510/solana-meme-ai-researcher",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REF": "refs/heads/main",
            }), patch(
                "meme_researcher.pipeline.urlopen",
                side_effect=[_FakeResponse(get_body), _FakeResponse(b"{}")],
            ) as opener:
                result = _checkpoint_json_to_github(path, state)

            self.assertTrue(result)
            self.assertEqual(opener.call_count, 2)
            get_request = opener.call_args_list[0].args[0]
            put_request = opener.call_args_list[1].args[0]
            self.assertIn("/contents/", get_request.full_url)
            self.assertIn("?ref=main", get_request.full_url)
            self.assertEqual(put_request.method, "PUT")
            payload = json.loads(put_request.data.decode("utf-8"))
            self.assertEqual(payload["branch"], "main")
            self.assertEqual(payload["sha"], "existing-file-sha")
            restored = json.loads(base64.b64decode(payload["content"]).decode("utf-8"))
            self.assertEqual(restored, state)

    def test_checkpoint_retries_content_conflict_with_fresh_sha(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendation_tracker.json"
            state = {"pending": ["risk-a"]}
            conflict = HTTPError("https://api.github.com", 409, "conflict", {}, None)
            get_old = _FakeResponse(json.dumps({"sha": "old-sha"}).encode("utf-8"))
            get_new = _FakeResponse(json.dumps({"sha": "new-sha"}).encode("utf-8"))
            with patch.dict(os.environ, {
                "GITHUB_REPOSITORY": "wjw67510/solana-meme-ai-researcher",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REF": "refs/heads/main",
            }), patch(
                "meme_researcher.pipeline.urlopen",
                side_effect=[get_old, conflict, get_new, _FakeResponse(b"{}")],
            ) as opener:
                result = _checkpoint_json_to_github(path, state)

            self.assertTrue(result)
            self.assertEqual(opener.call_count, 4)
            second_put = opener.call_args_list[3].args[0]
            self.assertEqual(json.loads(second_put.data.decode("utf-8"))["sha"], "new-sha")

    def test_checkpoint_refuses_non_main_or_missing_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            with patch.dict(os.environ, {
                "GITHUB_REPOSITORY": "wjw67510/solana-meme-ai-researcher",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REF": "refs/heads/feature/test",
            }):
                self.assertFalse(_checkpoint_json_to_github(path, {"pending": True}))
            with patch.dict(os.environ, {
                "GITHUB_REPOSITORY": "wjw67510/solana-meme-ai-researcher",
                "GITHUB_TOKEN": "",
                "GITHUB_REF": "refs/heads/main",
            }):
                self.assertFalse(_checkpoint_json_to_github(path, {"pending": True}))


if __name__ == "__main__":
    unittest.main()
