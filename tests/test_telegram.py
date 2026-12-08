import json
import os
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qs
from unittest.mock import patch

from meme_researcher.telegram import send_candidate_alerts, send_test_message, _money, _token_links, send_golden_leaderboard, send_growth_alerts



def _fresh_gecko_pool_fields(age_hours: float) -> dict:
    now = datetime.now(timezone.utc).timestamp()
    pool = f"PoolTest{int(age_hours * 1000)}"
    return {
        "pair_address": pool,
        "gecko_pool_identity_verified": True,
        "gecko_pool_address": pool,
        "pool_created_at_unix": now - age_hours * 3600,
        "gecko_observed_at_unix": now,
    }


def _fresh_wallet_flow_observation() -> dict:
    return {
        "observation_coverage": {
            "last_observed_trade_timestamp": datetime.now(timezone.utc).timestamp()
        }
    }


class TelegramTests(unittest.TestCase):
    def test_candidate_message_uses_plain_buy_or_no_buy_and_lists_community_links(self):
        from meme_researcher.telegram import _message
        message = _message({"generated_at": "2026-12-07T00:00:00Z"}, [{
            "chain": "solana", "token_name": "Example", "token_symbol": "EX",
            "token_address": "MintExample", "trade_action": "不买",
            "trade_action_reason": "LP锁仓比例未知",
            "community_activity_status": "仅发现联系方式；社区活跃度尚未核验",
            "x_url": "https://x.com/example", "telegram_url": "https://t.me/example",
            "github_url": "https://github.com/example/project",
        }])
        self.assertIn("🔴 不买", message)
        self.assertIn("LP锁仓比例未知", message)
        self.assertIn("社区活跃度尚未核验", message)
        self.assertIn("https://github.com/example/project", message)

    def test_growth_alert_rejects_missing_tracker_timestamp(self):
        tracker = {"updated_at": None, "tokens": {
            "solana:abc": {"chain": "solana", "symbol": "AAA", "address": "ABC123",
                "current_multiple": 1.3, "peak_multiple": 1.3, "drawdown_from_peak_pct": 0,
                "first_seen_at": "2026-12-06T08:00:00+00:00", "peak_at": "2026-12-06T08:30:00+00:00",
                "liquidity_usd": 25000, "volume_24h_usd": 50000, "price_change_1h_pct": 40}
        }}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_growth_alerts(tracker, Path(folder) / "growth.json")
        self.assertEqual(result["status"], "stale_data")
        mocked.assert_not_called()

    def test_growth_alert_rejects_yesterdays_discovery_even_with_fresh_snapshot(self):
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        tracker = {"updated_at": now.isoformat(), "tokens": {
            "bsc:pira": {"chain": "bsc", "symbol": "PIRA", "address": "0x25ac79cfb5f872d09edcaf95e2c69054a9046b48",
                "current_multiple": 1.3, "peak_multiple": 1.3, "drawdown_from_peak_pct": 0,
                "first_seen_at": (now - timedelta(hours=19)).isoformat(), "peak_at": now.isoformat(),
                "liquidity_usd": 19800, "volume_24h_usd": 13600, "price_change_1h_pct": 106.6}
        }}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_growth_alerts(tracker, Path(folder) / "growth.json")
        self.assertEqual(result["status"], "stale_data")
        self.assertEqual(result["stale_rows_skipped"], 1)
        mocked.assert_not_called()

    def test_growth_alert_rejects_stale_token_row_even_when_tracker_was_refreshed(self):
        now = datetime.now(timezone.utc)
        tracker = {"updated_at": now.isoformat(), "tokens": {
            "solana:stale-row": {
                "chain": "solana", "symbol": "STALE", "address": "MintStaleRow",
                "current_multiple": 1.6, "peak_multiple": 1.6, "drawdown_from_peak_pct": 0,
                "first_seen_at": (now - timedelta(hours=1)).isoformat(),
                "last_seen_at": (now - timedelta(minutes=31)).isoformat(),
                "peak_at": now.isoformat(), "price_change_1h_pct": 50,
            }
        }}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_growth_alerts(tracker, Path(folder) / "growth.json")
        self.assertEqual(result["status"], "stale_data")
        self.assertEqual(result["stale_rows_skipped"], 1)
        mocked.assert_not_called()

    def test_growth_alert_rejects_stale_tracker_snapshot(self):
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
        tracker = {"updated_at": (now - timedelta(hours=1)).isoformat(), "tokens": {
            "bsc:old": {"chain": "bsc", "symbol": "OLD", "address": "0xold",
                "current_multiple": 1.3, "peak_multiple": 1.3, "drawdown_from_peak_pct": 0,
                "first_seen_at": now.isoformat(), "last_seen_at": now.isoformat(), "peak_at": now.isoformat(), "price_change_1h_pct": 50}
        }}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_growth_alerts(tracker, Path(folder) / "growth.json")
        self.assertEqual(result["status"], "stale_data")
        mocked.assert_not_called()

    def test_growth_acceleration_cooldown_uses_token_observation_not_tracker_refresh(self):
        now = datetime.now(timezone.utc)
        tracker = {"updated_at": now.isoformat(), "tokens": {
            "solana:unchanged": {
                "chain": "solana", "symbol": "UNCHANGED", "address": "MintUnchanged",
                "current_multiple": 1.6, "peak_multiple": 1.6, "drawdown_from_peak_pct": 0,
                "first_seen_at": (now - timedelta(hours=2)).isoformat(),
                "last_seen_at": (now - timedelta(minutes=20)).isoformat(),
                "peak_at": now.isoformat(), "price_change_1h_pct": 45,
            }
        }}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "growth.json"
            state.write_text(json.dumps({
                "solana:unchanged": {
                    "last_milestone": 1.5,
                    "last_acceleration_at": (now - timedelta(minutes=70)).isoformat(),
                }
            }))
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as mocked:
                result = send_growth_alerts(tracker, state)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_missing_secrets_does_not_send(self):
        report = {"decision_summary": {"top_candidates": [{"chain": "solana", "token_address": "abc"}]}}
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {}, clear=True):
                result = send_candidate_alerts(report, Path(folder) / "sent.json")
        self.assertEqual(result["status"], "not_configured")

    def test_candidate_alert_rejects_non_strict_or_missing_security_evidence(self):
        rejected = [
            {"chain": "bsc", "token_address": "0x111", "gem_grade": "WATCH",
             "trade_action": "不买", "security_checked": True, "security_complete": True, "security_fresh": True},
            {"chain": "bsc", "token_address": "0x222", "gem_grade": "STRONG_WATCH",
             "trade_action": "可考虑买入", "security_checked": True, "security_complete": False, "security_fresh": True},
            {"chain": "bsc", "token_address": "0x333", "gem_grade": "STRONG_WATCH",
             "trade_action": "可考虑买入", "security_checked": True, "security_complete": True, "security_fresh": False},
        ]
        with tempfile.TemporaryDirectory() as folder:
            env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
            with patch.dict(os.environ, env):
                with patch("meme_researcher.telegram.urlopen") as mocked:
                    result = send_candidate_alerts({"decision_summary": {"top_candidates": rejected}}, Path(folder) / "sent.json")
            self.assertEqual(result["status"], "no_strict_golden_candidates")
            self.assertEqual(result["rejected_non_strict_count"], 3)
            mocked.assert_not_called()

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


    def test_candidate_alert_reports_missing_or_unsupported_identity(self):
        from datetime import datetime, timezone
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "decision_summary": {"top_candidates": [
                {"chain": "solana", "token_address": "", "gem_grade": "STRONG_WATCH",
                 "trade_action": "可考虑买入", "security_checked": True,
                 "security_complete": True, "security_fresh": True},
                {"chain": "unknown-chain", "token_address": "0xabc", "gem_grade": "STRONG_WATCH",
                 "trade_action": "可考虑买入", "security_checked": True,
                 "security_complete": True, "security_fresh": True},
            ]},
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_candidate_alerts(report, Path(folder) / "sent.json")
        self.assertEqual(result["status"], "invalid_candidate_identity")
        self.assertEqual(result["invalid_identity_count"], 2)
        mocked.assert_not_called()

    def test_candidate_alert_skips_invalid_identity_but_sends_valid_candidate(self):
        from datetime import datetime, timezone
        valid = {
            "chain": "base", "token_address": "0xabc", "gem_grade": "STRONG_WATCH",
            "trade_action": "可考虑买入", "security_checked": True,
            "security_complete": True, "security_fresh": True,
        }
        invalid = {**valid, "chain": "not-a-chain", "token_address": "0xdef"}
        report = {"generated_at": datetime.now(timezone.utc).isoformat(),
                  "decision_summary": {"top_candidates": [invalid, valid]}}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as mocked:
            result = send_candidate_alerts(report, Path(folder) / "sent.json")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["invalid_identity_count"], 1)
        self.assertEqual(mocked.call_count, 2)



    def test_candidate_alert_retries_only_address_after_detail_was_delivered(self):
        from datetime import datetime, timezone
        report = {"generated_at": datetime.now(timezone.utc).isoformat(),
                  "decision_summary": {"top_candidates": [{
                      "chain": "base", "token_address": "0xretry", "gem_grade": "STRONG_WATCH",
                      "trade_action": "可考虑买入", "security_checked": True,
                      "security_complete": True, "security_fresh": True,
                  }]}}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }):
            state = Path(folder) / "sent.json"
            with patch("meme_researcher.telegram._send_text", side_effect=[
                {"status": "sent"}, {"status": "send_failed", "message": "address failed"}
            ]) as first:
                result = send_candidate_alerts(report, state)
            self.assertEqual(result["status"], "partial_or_failed")
            self.assertEqual(first.call_count, 2)
            saved = json.loads(state.read_text())
            self.assertTrue(saved["base:0xretry"]["detail"])
            self.assertFalse(saved["base:0xretry"]["address"])
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as retry:
                result = send_candidate_alerts(report, state)
            self.assertEqual(result["status"], "sent")
            self.assertEqual(retry.call_count, 1)
            self.assertEqual(json.loads(state.read_text())["base:0xretry"], {"detail": True, "address": True})

    def test_candidate_alert_does_not_resend_completed_candidate_when_later_candidate_fails(self):
        from datetime import datetime, timezone
        base = {"chain": "base", "gem_grade": "STRONG_WATCH", "trade_action": "可考虑买入",
                "security_checked": True, "security_complete": True, "security_fresh": True}
        report = {"generated_at": datetime.now(timezone.utc).isoformat(),
                  "decision_summary": {"top_candidates": [
                      {**base, "token_address": "0xone"},
                      {**base, "token_address": "0xtwo"},
                  ]}}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }):
            state = Path(folder) / "sent.json"
            with patch("meme_researcher.telegram._send_text", side_effect=[
                {"status": "sent"}, {"status": "sent"},
                {"status": "send_failed", "message": "second detail failed"},
            ]) as first:
                result = send_candidate_alerts(report, state)
            self.assertEqual(result["status"], "partial_or_failed")
            self.assertEqual(first.call_count, 3)
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as retry:
                result = send_candidate_alerts(report, state)
            self.assertEqual(result["status"], "sent")
            self.assertEqual(retry.call_count, 2)
            saved = json.loads(state.read_text())
            self.assertEqual(saved["base:0xone"], {"detail": True, "address": True})
            self.assertEqual(saved["base:0xtwo"], {"detail": True, "address": True})


    def test_success_sends_and_deduplicates(self):
        from datetime import datetime, timezone
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "decision_summary": {"top_candidates": [{
                "chain": "base", "token_address": "0xabc", "token_name": "Test",
                "token_symbol": "TST", "decision": "重点观察", "liquidity_usd": 50000,
                "contract_source_verified": True, "ave_risk_score_pct": 32.0,
                "ave_risk_score_block_threshold": 70.0, "ave_risk_level": "low",
                "ave_risk_flags": [],
                "volume_24h_usd": 80000, "buys_24h": 20, "sells_24h": 10,
                "gem_score": 82, "gem_grade": "STRONG_WATCH",
                "trade_action": "可考虑买入", "security_checked": True,
                "security_complete": True, "security_fresh": True,
                "short_window_signal": {"window": "5分钟", "buys": 8, "sells": 2, "buyers": 6, "buy_pressure_pct": 80},
                "source_count": 2, "sources": ["DexScreener", "GeckoTerminal"],
                "reasons": ["5分钟买盘较强"], "objections": ["合约安全尚未验证"],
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
                self.assertEqual(result["messages_sent"], 2)
                self.assertTrue(state.exists())
                detail = parse_qs(mocked.call_args_list[0].args[0].data.decode())["text"][0]
                address = parse_qs(mocked.call_args_list[1].args[0].data.decode())["text"][0]
                self.assertIn("信号分：82/100", detail)
                self.assertIn("5分钟买盘较强", detail)
                self.assertIn("源码验证：已验证开源", detail)
                self.assertIn("AVE风险分数：32.0 /100", detail)
                self.assertEqual(address, "0xabc")
                second = send_candidate_alerts(report, state)
                self.assertEqual(second["status"], "already_sent")
        self.assertEqual(mocked.call_count, 2)

    def test_golden_message_sends_token_and_address_as_separate_messages(self):
        self.assertEqual(_money(42629), "$42.6K")
        chart, explorer = _token_links("solana", "So111111")
        self.assertIn("dexscreener.com/solana/So111111", chart)
        self.assertIn("solscan.io/token/So111111", explorer)
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"ok": true, "result": {"message_id": 9}}'
        tracker = {
            "cohort_count_24h": 1, "observed_count_24h": 1, "awaiting_followup_count_24h": 0, "updated_at": "2026-12-06T08:30:00+00:00",
            "top_10_24h": [{
                "chain": "solana", "symbol": "ZEPE", "address": "So111111",
                "first_seen_at": "2026-12-06T08:00:00+00:00", "peak_at": "2026-12-06T08:20:00+00:00", "last_seen_at": "2026-12-06T08:30:00+00:00",
                "metric": "market_cap", "initial_market_cap_usd": 42629,
                "peak_market_cap_usd": 67115, "current_market_cap_usd": 65200,
                "peak_multiple": 1.57, "current_multiple": 1.53, "drawdown_from_peak_pct": -2.7,
            }],
        }
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with patch.dict(os.environ, env):
            with patch("meme_researcher.telegram.urlopen", return_value=Response()) as mocked:
                result = send_golden_leaderboard(tracker)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["tokens_sent"], 1)
        self.assertEqual(mocked.call_count, 2)
        detail = parse_qs(mocked.call_args_list[0].args[0].data.decode())["text"][0]
        address_only = parse_qs(mocked.call_args_list[1].args[0].data.decode())["text"][0]
        self.assertIn("刚发现时市值", detail)
        self.assertIn("首次发现：2026-12-06 16:00:00", detail)
        self.assertIn("最高点时间：2026-12-06 16:20:00", detail)
        self.assertIn("最近更新：2026-12-06 16:30:00", detail)
        self.assertIn("dexscreener.com/solana/So111111", detail)
        self.assertEqual(address_only, "So111111")


    def test_golden_leaderboard_retries_only_failed_address_without_resending_detail(self):
        import json
        from meme_researcher.telegram import send_golden_leaderboard

        tracker = {"updated_at": "2026-12-06T08:30:00+00:00", "top_10_24h": [{
            "chain": "solana", "symbol": "AAA", "address": "SoRetry",
            "first_seen_at": "2026-12-06T08:00:00+00:00", "peak_at": "2026-12-06T08:20:00+00:00",
            "last_seen_at": "2026-12-06T08:30:00+00:00", "metric": "market_cap",
            "initial_market_cap_usd": 10000, "peak_market_cap_usd": 20000,
            "current_market_cap_usd": 18000, "peak_multiple": 2.0,
            "current_multiple": 1.8, "drawdown_from_peak_pct": -10,
        }]}
        calls = []
        def flaky_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            if len(calls) == 2:
                return {"status": "failed", "message": "temporary error"}
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "golden-state.json"
            with patch("meme_researcher.telegram._send_text", side_effect=flaky_send):
                first = send_golden_leaderboard(tracker, state)
            self.assertEqual(first["status"], "partial_or_failed")
            self.assertEqual(first["sent"], 1)
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertTrue(next(iter(saved["sent"].values()))["detail"])
            self.assertFalse(next(iter(saved["sent"].values()))["address"])

            with patch("meme_researcher.telegram._send_text", side_effect=flaky_send):
                second = send_golden_leaderboard(tracker, state)
            self.assertEqual(second["status"], "sent")
            self.assertEqual(second["tokens_sent"], 1)
        self.assertEqual(len(calls), 3)
        self.assertIn("观察榜", calls[0])
        self.assertIn("非买入推荐", calls[0])
        self.assertEqual(calls[2], "SoRetry")

    def test_golden_leaderboard_does_not_resend_completed_token_same_day(self):
        from meme_researcher.telegram import send_golden_leaderboard
        tracker = {"updated_at": "2026-12-06T08:30:00+00:00", "top_10_24h": [{
            "chain": "base", "symbol": "BBB", "address": "0xAlready",
            "initial_market_cap_usd": 100, "peak_market_cap_usd": 200,
            "current_market_cap_usd": 150, "peak_multiple": 2, "current_multiple": 1.5,
            "drawdown_from_peak_pct": -25,
        }]}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "golden-state.json"
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                self.assertEqual(send_golden_leaderboard(tracker, state)["status"], "sent")
                self.assertEqual(send_golden_leaderboard(tracker, state)["status"], "sent")
            self.assertEqual(mocked.call_count, 2)

    def test_growth_alerts_only_send_new_milestones_and_include_copyable_address(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"ok": true, "result": {"message_id": 10}}'
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        tracker = {"updated_at": now.isoformat(), "tokens": {
            "solana:abc": {"chain": "solana", "symbol": "AAA", "address": "ABC123",
                "current_multiple": 1.6, "peak_multiple": 1.6, "drawdown_from_peak_pct": 0,
                "first_seen_at": now.isoformat(), "last_seen_at": now.isoformat(), "peak_at": now.isoformat(),
                "liquidity_usd": 25000, "volume_24h_usd": 50000, "price_change_1h_pct": 5}
        }}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "growth.json"
            with patch.dict(os.environ, env):
                with patch("meme_researcher.telegram.urlopen", return_value=Response()) as mocked:
                    first = send_growth_alerts(tracker, state)
                self.assertEqual(first["status"], "sent")
                body = parse_qs(mocked.call_args.args[0].data.decode())["text"][0]
                self.assertIn("1.5 倍", body)
                self.assertIn("<pre>ABC123</pre>", body)
                with patch("meme_researcher.telegram.urlopen", return_value=Response()) as mocked_again:
                    second = send_growth_alerts(tracker, state)
                self.assertEqual(second["status"], "no_new_signal")
                self.assertEqual(mocked_again.call_count, 0)


class NoRecommendationDigestTests(unittest.TestCase):
    def test_sends_diagnostic_once_then_obeys_six_hour_cooldown(self):
        import json
        from meme_researcher.telegram import send_no_recommendation_digest
        report = {
            "generated_at": "2026-12-06T14:00:00+00:00",
            "analyzed_tokens": 12,
            "decision_summary": {
                "top_candidates": [],
                "eligible_before_strict_gate_count": 2,
                "watch_only_count": 2,
                "diagnostics": {
                    "analyzed_count": 12, "security_checked_count": 0,
                    "security_complete_count": 0, "security_not_checked_count": 12,
                    "short_window_data_count": 8, "short_window_positive_count": 2,
                    "watch_count": 2, "no_recommendation_count": 10,
                    "top_blockers": [{"reason": "未完成独立合约风险检查", "count": 12}],
                },
                "near_misses": [{
                    "chain": "solana", "token_symbol": "AAA", "gem_score": 68,
                    "liquidity_usd": 12000, "blockers": ["缺少合约安全数据"],
                    "token_address": "MintAAA",
                }],
            },
            "errors": ["AVE 未连接：缺少 AVE_API_KEY"],
        }
        calls = []
        def fake_send(token, chat_id, message):
            calls.append(message)
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "digest.json"
            with patch("meme_researcher.telegram._send_text", side_effect=fake_send):
                first = send_no_recommendation_digest(report, state)
                second = send_no_recommendation_digest(report, state)
            self.assertEqual(first["status"], "sent")
            self.assertEqual(second["status"], "cooldown")
            self.assertIn("市场门槛：2 个进入基础观察", calls[0])
            self.assertIn("仅观察 2 个", calls[0])
            self.assertIn("结论：不买", calls[0])
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertIn("last_sent_at", saved)
        self.assertEqual(len(calls), 1)
        self.assertIn("未完成独立合约风险检查", calls[0])
        self.assertIn("MintAAA", calls[0])
        self.assertIn("仅雷达，不是推荐", calls[0])

    def test_digest_aggregates_per_chain_diagnostics_and_near_misses(self):
        from meme_researcher.telegram import send_no_recommendation_digest
        report = {
            "analyzed_tokens": 10,
            "decision_summary": {
                "top_candidates": [],
                "by_chain": {
                    "solana": {
                        "diagnostics": {
                            "analyzed_count": 7, "security_checked_count": 2,
                            "security_incomplete_count": 1, "security_not_checked_count": 5,
                            "short_window_data_count": 4, "short_window_positive_count": 1,
                            "top_blockers": [{"reason": "缺少安全审查", "count": 5}],
                        },
                        "near_misses": [{
                            "chain": "solana", "token_symbol": "AAA", "gem_score": 66,
                            "liquidity_usd": 12000, "blockers": ["安全字段不完整"],
                            "token_address": "MintAAA",
                        }],
                    },
                    "bsc": {
                        "diagnostics": {
                            "analyzed_count": 3, "security_checked_count": 1,
                            "security_incomplete_count": 0, "security_not_checked_count": 2,
                            "short_window_data_count": 2, "short_window_positive_count": 1,
                            "top_blockers": [{"reason": "缺少安全审查", "count": 2}],
                        },
                        "near_misses": [{
                            "chain": "bsc", "token_symbol": "BBB", "gem_score": 70,
                            "liquidity_usd": 15000, "blockers": ["池龄待核实"],
                            "token_address": "0xBBB",
                        }],
                    },
                },
            },
        }
        messages = []
        def fake_send(token, chat_id, message):
            messages.append(message)
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", side_effect=fake_send):
                result = send_no_recommendation_digest(report, Path(folder) / "digest.json")
        self.assertEqual(result["status"], "sent")
        self.assertIn("本轮分析：10 个代币", messages[0])
        self.assertIn("已检查 3｜完整 2｜未检查 7", messages[0])
        self.assertIn("缺少安全审查 ×7", messages[0])
        self.assertIn("BBB", messages[0])
        self.assertIn("0xBBB", messages[0])


    def test_digest_is_skipped_when_strong_candidates_exist(self):
        from meme_researcher.telegram import send_no_recommendation_digest
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            result = send_no_recommendation_digest(
                {"decision_summary": {"top_candidates": [{"token_address": "Mint"}]}},
                Path(folder) / "digest.json",
            )
        self.assertEqual(result["status"], "not_needed")


    def test_candidate_alert_rejects_missing_or_malformed_scan_timestamp(self):
        candidate = {
            "chain": "solana", "token_address": "MintFresh", "gem_grade": "STRONG_WATCH",
            "trade_action": "可考虑买入", "security_checked": True,
            "security_complete": True, "security_fresh": True,
        }
        env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
        for report in (
            {"decision_summary": {"top_candidates": [candidate]}},
            {"generated_at": "not-a-date", "decision_summary": {"top_candidates": [candidate]}},
            {"generated_at": "2026-12-07T10:00:00", "decision_summary": {"top_candidates": [candidate]}},
        ):
            with self.subTest(report=report):
                with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
                    with patch("meme_researcher.telegram._send_text") as mocked:
                        result = send_candidate_alerts(report, Path(folder) / "sent.json")
                self.assertEqual(result["status"], "stale_data")
                mocked.assert_not_called()

    def test_candidate_alert_rejects_old_and_future_scan_timestamps(self):
        from datetime import datetime, timezone, timedelta
        candidate = {
            "chain": "solana", "token_address": "MintFresh", "gem_grade": "STRONG_WATCH",
            "trade_action": "可考虑买入", "security_checked": True,
            "security_complete": True, "security_fresh": True,
        }
        now = datetime.now(timezone.utc)
        env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
        for generated in (now - timedelta(minutes=16), now + timedelta(minutes=3)):
            report = {"generated_at": generated.isoformat(),
                      "decision_summary": {"top_candidates": [candidate]}}
            with self.subTest(generated=generated), tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
                with patch("meme_researcher.telegram._send_text") as mocked:
                    result = send_candidate_alerts(report, Path(folder) / "sent.json")
            self.assertEqual(result["status"], "stale_data")
            mocked.assert_not_called()

    def test_candidate_freshness_accepts_exact_age_and_future_skew_boundaries(self):
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import _candidate_report_is_fresh

        now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
        for age in (timedelta(seconds=900), timedelta(seconds=-120)):
            report = {"generated_at": (now - age).isoformat()}
            self.assertTrue(_candidate_report_is_fresh(report, now=now)[0], str(age))

        for age in (timedelta(seconds=900, microseconds=1),
                    timedelta(seconds=-120, microseconds=-1)):
            report = {"generated_at": (now - age).isoformat()}
            self.assertFalse(_candidate_report_is_fresh(report, now=now)[0], str(age))

    def test_candidate_alert_rechecks_freshness_before_each_candidate(self):
        import tempfile
        from pathlib import Path
        import json
        from datetime import datetime, timezone, timedelta
        from unittest.mock import patch
        from meme_researcher.telegram import send_candidate_alerts

        generated = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
        candidate = {
            "chain": "solana", "gem_grade": "STRONG_WATCH",
            "trade_action": "可考虑买入", "security_checked": True,
            "security_complete": True, "security_fresh": True,
        }
        report = {
            "generated_at": generated.isoformat(),
            "decision_summary": {"top_candidates": [
                {**candidate, "token_address": "MintOne"},
                {**candidate, "token_address": "MintTwo"},
            ]},
        }
        clock_values = iter((
            generated + timedelta(minutes=1),  # initial admission check
            generated + timedelta(minutes=2),  # before first candidate
            generated + timedelta(minutes=16), # before second candidate
        ))
        sent = []
        def fake_send(token, chat_id, message, parse_mode=None):
            sent.append(message)
            return {"status": "sent", "sent": 1}

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", side_effect=fake_send):
            state_path = Path(folder) / "sent.json"
            result = send_candidate_alerts(
                report, state_path,
                now_provider=lambda: next(clock_values),
            )
            state = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "stale_data")
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["messages_sent"], 2)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[1], "MintOne")
        self.assertIn("solana:MintOne", state)
        self.assertNotIn("solana:MintTwo", state)

    def test_candidate_alert_accepts_recent_timezone_aware_scan_timestamp(self):
        from datetime import datetime, timezone
        candidate = {
            "chain": "solana", "token_address": "MintFresh", "gem_grade": "STRONG_WATCH",
            "trade_action": "可考虑买入", "security_checked": True,
            "security_complete": True, "security_fresh": True,
        }
        report = {"generated_at": datetime.now(timezone.utc).isoformat(),
                  "decision_summary": {"top_candidates": [candidate]}}
        from meme_researcher.telegram import _candidate_report_is_fresh
        self.assertEqual(_candidate_report_is_fresh(report)[0], True)



if __name__ == "__main__":
    unittest.main()



class RadarActivityAlertTests(unittest.TestCase):
    def test_first_minutes_radar_uses_stronger_buy_side_threshold(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(0.08), "chain": "base", "token_address": "0xearly",
            "token_symbol": "EARLY", "token_name": "Early pool",
            "pool_age_hours": 0.08, "token_age_hours": 0.08, "liquidity_usd": 12000,
            "buyers_5m": 8, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 8.5, "price_change_15m_pct": 12,
        }
        calls = []
        def fake_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", side_effect=fake_send):
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "sent")
        self.assertIn("新池早期", calls[0])
        self.assertIn("交易池年龄：4.8 分钟", calls[0])
        self.assertEqual(calls[1], "0xearly")

    def test_gecko_new_pool_can_alert_without_claiming_token_issue_age(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(0.5), "chain": "solana", "token_address": "MintAgeUnknown",
            "token_symbol": "AGEUNK", "token_name": "Pool age known",
            "pool_age_hours": 0.5, "token_age_hours": None, "liquidity_usd": 12000,
            "buyers_5m": 5, "buys_5m": 7, "sells_5m": 2,
            "price_change_5m_pct": 6, "price_change_15m_pct": 9,
        }
        calls = []
        def fake_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", side_effect=fake_send):
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "sent")
        self.assertIn("代币发行年龄：未知", calls[0])
        self.assertIn("交易池年龄：30.0 分钟", calls[0])

    def test_first_minutes_radar_rejects_weak_buy_side(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(0.08), "chain": "solana", "token_address": "MintWeak",
            "token_symbol": "WEAK", "pool_age_hours": 0.0, "token_age_hours": 0.08, "token_age_hours": 0.08, "liquidity_usd": 12000,
            "buyers_5m": 4, "buys_5m": 5, "sells_5m": 4,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()


    def test_early_activity_alert_sends_detail_and_separate_contract(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(1.0), "chain": "bsc", "token_address": "0xabc",
            "token_symbol": "ALM", "token_name": "Example",
            "pool_age_hours": 1.0, "token_age_hours": 1.0, "liquidity_usd": 12000, "buyers_5m": 2, "buys_5m": 2, "sells_5m": 1,
            "price_change_5m_pct": 12.5, "price_change_15m_pct": 20
        }
        calls = []
        def fake_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            return {"status": "sent", "sent": 1}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", side_effect=fake_send):
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
            self.assertEqual(result["status"], "sent")
            self.assertEqual(len(calls), 2)
            self.assertIn("新币活跃雷达", calls[0])
            self.assertEqual(calls[1], "0xabc")
            again = send_radar_activity_alerts([row], Path(folder) / "radar.json")
            self.assertEqual(again["status"], "no_new_signal")
            self.assertEqual(len(calls), 2)


    def test_radar_suppresses_activity_alert_after_extreme_5m_and_15m_crash(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        base = {
            "chain": "base", "token_address": "0xb0cfd5a47237772f4f72ec0e3645dd3ff8172d9c",
            "token_symbol": "XCHAT", "pool_age_hours": 17.7 / 60, "token_age_hours": 17.7 / 60, "liquidity_usd": 9900,
            "buyers_5m": 13, "buys_5m": 14, "sells_5m": 8,
            "price_change_5m_pct": -99.99, "price_change_15m_pct": -99.99,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_radar_activity_alerts([base], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_suppresses_each_observed_crash_horizon_independently(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        base = {
            "chain": "base", "token_address": "0xcrash", "token_symbol": "CRASH",
            "pool_age_hours": 0.8, "token_age_hours": 0.8, "liquidity_usd": 12000,
            "buyers_5m": 8, "buys_5m": 9, "sells_5m": 3,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        for field, value in (
            ("price_change_5m_pct", -35.0),
            ("price_change_15m_pct", -50.0),
            ("price_change_1h_pct", -60.0),
            ("price_change_24h_pct", -80.0),
        ):
            row = {**base, field: value}
            with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
                with patch("meme_researcher.telegram._send_text") as mocked:
                    result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
            self.assertEqual(result["status"], "no_new_signal", field)
            mocked.assert_not_called()

    def test_radar_does_not_mark_suppressed_crash_as_already_alerted(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        base = {
            "chain": "base", "token_address": "0xrecover-observation", "token_symbol": "REC",
            "pool_age_hours": 0.08, "token_age_hours": 0.08, "liquidity_usd": 12000,
            "pair_address": "RecoveryPool", "pool_created_at_unix": datetime.now(timezone.utc).timestamp() - 0.08 * 3600,
            "wallet_flow": _fresh_wallet_flow_observation(),
            "buyers_5m": 8, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": -99.99,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "radar.json"
            with patch("meme_researcher.telegram._send_text") as mocked:
                blocked = send_radar_activity_alerts([base], state)
            self.assertEqual(blocked["status"], "no_new_signal")
            self.assertFalse(state.exists())
            healthy = {**base, "price_change_5m_pct": 4.5}
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as mocked:
                allowed = send_radar_activity_alerts([healthy], state)
            self.assertEqual(allowed["status"], "sent")
            self.assertEqual(mocked.call_count, 2)




    def test_radar_rejects_old_token_relisted_in_a_new_pool(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts
        row = {
            "chain": "ethereum", "token_address": "0xold-pei", "token_symbol": "PEI",
            "pool_age_hours": 33.2 / 60, "token_age_hours": 15 * 24 + 6,
            "liquidity_usd": 3800, "buyers_5m": 6, "buys_5m": 7, "sells_5m": 4,
            "price_change_5m_pct": 78.01, "price_change_15m_pct": 323.83,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_rejects_unknown_token_age_even_when_pool_is_young(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts
        row = {
            "chain": "base", "token_address": "0xunknown-age", "token_symbol": "UNKNOWN",
            "pool_age_hours": 0.2, "liquidity_usd": 12000,
            "buyers_5m": 8, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 8.0, "price_change_15m_pct": 12.0,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

class RadarWalletFlowFallbackTests(unittest.TestCase):
    def test_non_gecko_candidate_can_alert_from_verified_wallet_flow_windows(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "chain": "solana", "token_address": "MintFromLaunchpad",
            "token_symbol": "FLOW", "token_name": "Launchpad pool",
            "pool_age_hours": 0.08, "token_age_hours": 0.08, "liquidity_usd": 12000,
            "pair_address": "LaunchPool", "pool_created_at_unix": datetime.now(timezone.utc).timestamp() - 0.08 * 3600,
            "wallet_flow": {**_fresh_wallet_flow_observation(), "windows": {
                "5m": {"independent_buyers": 5, "buy_transactions": 7, "sell_transactions": 1},
                "15m": {"independent_buyers": 5, "buy_transactions": 8, "sell_transactions": 3},
            }},
        }
        calls = []
        def fake_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            return {"status": "sent", "sent": 1}

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", side_effect=fake_send):
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")

        self.assertEqual(result["status"], "sent")
        self.assertIn("新币活跃雷达", calls[0])
        self.assertIn("$FLOW", calls[0])
        self.assertEqual(calls[1], "MintFromLaunchpad")

    def test_wallet_flow_missing_sell_counts_do_not_create_positive_alert(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "chain": "base", "token_address": "0xunknown-sells",
            "pool_age_hours": 1.0, "token_age_hours": 1.0, "liquidity_usd": 12000,
            "wallet_flow": {"windows": {
                "5m": {"independent_buyers": 5, "buy_transactions": 9},
            }},
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")

        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

class RadarDataQualityGateTests(unittest.TestCase):
    def _send(self, row):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        row = dict(row)
        flow = row.setdefault("wallet_flow", {})
        if isinstance(flow, dict):
            flow.setdefault("observation_coverage", _fresh_wallet_flow_observation()["observation_coverage"])
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        return result, mocked

    def _base(self):
        return {
            "chain": "base", "token_address": "0xquality", "token_symbol": "QUALITY",
            "pool_age_hours": 0.08, "token_age_hours": 0.08, "liquidity_usd": 12000,
            "pair_address": "QualityPool", "pool_created_at_unix": datetime.now(timezone.utc).timestamp() - 0.08 * 3600,
            "buyers_5m": 8, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 3.0, "price_change_15m_pct": 5.0,
        }

    def test_radar_rejects_non_finite_pool_age_and_liquidity(self):
        for field, value in (("pool_created_at_unix", float("nan")),
                             ("pool_created_at_unix", float("inf")),
                             ("liquidity_usd", float("nan")),
                             ("liquidity_usd", float("inf"))):
            with self.subTest(field=field, value=value):
                result, mocked = self._send({**self._base(), field: value})
                self.assertEqual(result["status"], "no_new_signal")
                mocked.assert_not_called()

    def test_radar_rejects_whale_dominated_buy_amount_concentration(self):
        row = self._base()
        row["wallet_flow"] = {"windows": {"5m": {
            "independent_buyers": 8, "buy_transactions": 9, "sell_transactions": 3,
            "token_amount_concentration": {"top1_share_pct": 76.0, "top3_share_pct": 94.0},
        }}}
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_rejects_materially_sell_dominated_token_flow(self):
        row = self._base()
        row["wallet_flow"] = {"windows": {"5m": {
            "independent_buyers": 8, "buy_transactions": 9, "sell_transactions": 3,
            "buy_sell_amount_ratio": 0.62,
        }}}
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_keeps_unknown_concentration_as_unknown_not_zero(self):
        row = self._base()
        row["wallet_flow"] = {"windows": {"5m": {
            "independent_buyers": 8, "buy_transactions": 9, "sell_transactions": 3,
        }}}
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 2)

class RadarIntegratedFlowQualityTests(unittest.TestCase):
    def _send(self, row):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        row = dict(row)
        flow = row.setdefault("wallet_flow", {})
        if isinstance(flow, dict):
            flow.setdefault("observation_coverage", _fresh_wallet_flow_observation()["observation_coverage"])
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        return result, mocked

    def _base(self):
        return {
            "chain": "base", "token_address": "0xquality-integrated", "token_symbol": "QUALITY",
            "pool_age_hours": 0.08, "token_age_hours": 0.08, "liquidity_usd": 12000,
            "pair_address": "QualityIntegratedPool", "pool_created_at_unix": datetime.now(timezone.utc).timestamp() - 0.08 * 3600,
            "buyers_5m": 8, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 3.0, "price_change_15m_pct": 5.0,
            "wallet_flow": {"windows": {"5m": {
                "independent_buyers": 8, "buy_transactions": 9, "sell_transactions": 3,
                "buy_sell_amount_ratio": 1.25,
                "token_amount_concentration": {"top1_share_pct": 35.0, "top3_share_pct": 72.0},
            }}},
        }

    def test_incomplete_wallet_flow_evidence_suppresses_activity_alert(self):
        row = self._base()
        row["wallet_flow"]["flow_quality"] = {
            "status": "INSUFFICIENT_EVIDENCE", "evidence_complete": False,
            "top_buyer_token_share_5m_pct": None,
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_sell_pressure_flow_quality_suppresses_activity_alert(self):
        row = self._base()
        row["wallet_flow"]["flow_quality"] = {
            "status": "SELL_PRESSURE", "evidence_complete": True,
            "top_buyer_token_share_5m_pct": 35.0,
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_concentrated_buy_flow_quality_suppresses_activity_alert(self):
        row = self._base()
        row["wallet_flow"]["flow_quality"] = {
            "status": "CONCENTRATED_BUYS", "evidence_complete": True,
            "top_buyer_token_share_5m_pct": 55.0,
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_complete_balanced_buy_flow_can_still_trigger_observation_alert(self):
        row = self._base()
        row["wallet_flow"]["flow_quality"] = {
            "status": "BUY_SIDE_BUILDING", "evidence_complete": True,
            "top_buyer_token_share_5m_pct": 35.0,
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 2)


    def test_growth_alert_explains_first_observed_multiple_baseline_and_pool_lag(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        tracker = {"updated_at": now.isoformat(), "tokens": {
            "bsc:si": {"chain": "bsc", "symbol": "SI", "address": "0xabc",
                "current_multiple": 1.21, "peak_multiple": 1.21, "drawdown_from_peak_pct": 0,
                "first_seen_at": now.isoformat(), "last_seen_at": now.isoformat(), "peak_at": now.isoformat(),
                "initial_market_cap_usd": 70000000, "metric": "market_cap",
                "pool_age_hours_at_first_observation": 17.0, "discovery_lag_seconds": 61200,
                "liquidity_usd": 100000, "volume_24h_usd": 1000000}
        }}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as mocked:
            result = send_growth_alerts(tracker, Path(folder) / "growth.json")
        self.assertEqual(result["status"], "sent")
        message = mocked.call_args.args[2]
        self.assertIn("首次观测基准市值", message)
        self.assertIn("不是开盘价、发行价或历史最低价", message)
        self.assertIn("首次观测时池龄：17.00小时", message)


class NotificationCheckpointRegressionTests(unittest.TestCase):
    def test_empty_leaderboard_is_rate_limited_and_later_nonempty_board_still_sends(self):
        from meme_researcher.telegram import send_golden_leaderboard
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        calls = []
        def fake_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            return {"status": "sent", "sent": 1}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "golden-state.json"
            with patch("meme_researcher.telegram._send_text", side_effect=fake_send):
                first = send_golden_leaderboard({"updated_at": datetime.now(timezone.utc).isoformat()}, state)
                second = send_golden_leaderboard({"updated_at": datetime.now(timezone.utc).isoformat()}, state)
                nonempty = send_golden_leaderboard({
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "top_10_24h": [{
                        "chain": "solana", "symbol": "AAA", "address": "MintAAA",
                        "first_seen_at": datetime.now(timezone.utc).isoformat(),
                        "initial_market_cap_usd": 100, "peak_market_cap_usd": 160,
                        "current_market_cap_usd": 150, "peak_multiple": 1.6,
                        "current_multiple": 1.5, "drawdown_from_peak_pct": -6.25,
                    }],
                }, state)
                empty_again = send_golden_leaderboard({"updated_at": datetime.now(timezone.utc).isoformat()}, state)
        self.assertEqual(first["status"], "sent")
        self.assertEqual(second["status"], "cooldown")
        self.assertEqual(nonempty["status"], "sent")
        self.assertEqual(empty_again["status"], "cooldown")
        self.assertEqual(len(calls), 3)

    def test_failed_empty_leaderboard_send_is_retryable(self):
        from meme_researcher.telegram import send_golden_leaderboard
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "golden-state.json"
            with patch("meme_researcher.telegram._send_text", side_effect=[
                {"status": "failed", "message": "temporary"},
                {"status": "sent", "sent": 1},
            ]) as mocked:
                first = send_golden_leaderboard({"updated_at": datetime.now(timezone.utc).isoformat()}, state)
                second = send_golden_leaderboard({"updated_at": datetime.now(timezone.utc).isoformat()}, state)
        self.assertEqual(first["status"], "failed")
        self.assertEqual(second["status"], "sent")
        self.assertEqual(mocked.call_count, 2)

    def test_growth_progress_is_checkpointed_after_each_successful_token(self):
        from meme_researcher.telegram import send_growth_alerts
        now = datetime.now(timezone.utc)
        tracker = {"updated_at": now.isoformat(), "tokens": {
            "solana:first": {"chain": "solana", "symbol": "AAA", "address": "MintA",
                "current_multiple": 1.6, "peak_multiple": 1.6, "drawdown_from_peak_pct": 0,
                "first_seen_at": now.isoformat(), "last_seen_at": now.isoformat(), "peak_at": now.isoformat(), "price_change_1h_pct": 0},
            "solana:second": {"chain": "solana", "symbol": "BBB", "address": "MintB",
                "current_multiple": 1.6, "peak_multiple": 1.6, "drawdown_from_peak_pct": 0,
                "first_seen_at": now.isoformat(), "last_seen_at": now.isoformat(), "peak_at": now.isoformat(), "price_change_1h_pct": 0},
        }}
        calls = []
        def flaky_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            if len(calls) == 2:
                return {"status": "failed", "message": "temporary"}
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "growth.json"
            with patch("meme_researcher.telegram._send_text", side_effect=flaky_send):
                first = send_growth_alerts(tracker, state)
            self.assertEqual(first["status"], "partial_or_failed")
            saved = __import__("json").loads(state.read_text(encoding="utf-8"))
            self.assertEqual(saved["solana:first"]["last_milestone"], 1.5)
            self.assertNotIn("last_milestone", saved["solana:second"])
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as retry:
                second = send_growth_alerts(tracker, state)
            self.assertEqual(second["status"], "sent")
            self.assertEqual(retry.call_count, 1)
            self.assertIn("BBB", retry.call_args.args[2])

    def test_real_golden_tracker_timestamp_enables_growth_milestone_alert(self):
        from meme_researcher.golden import update_golden_tracker
        from meme_researcher.telegram import send_growth_alerts
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }):
            history = Path(folder) / "golden.json"
            first = update_golden_tracker(history, [{
                "chain": "solana", "token_address": "MintReal", "token_symbol": "REAL",
                "market_cap_usd": 100, "pool_age_hours": 0.1,
            }], now.isoformat())
            tracker = update_golden_tracker(history, [{
                "chain": "solana", "token_address": "MintReal", "token_symbol": "REAL",
                "market_cap_usd": 160, "pool_age_hours": 0.12,
            }], (now + timedelta(minutes=1)).isoformat())
            self.assertEqual(tracker["updated_at"], (now + timedelta(minutes=1)).isoformat())
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                result = send_growth_alerts(tracker, Path(folder) / "growth.json")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 1)
        self.assertIn("达到 1.5 倍", mocked.call_args.args[2])

    def test_radar_retries_only_address_after_detail_was_delivered(self):
        from meme_researcher.telegram import send_radar_activity_alerts
        row = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(0.5),
            "chain": "solana", "token_address": "MintRetryRadar",
            "token_symbol": "RETRY", "token_name": "Retry radar",
            "pool_age_hours": 0.5, "token_age_hours": None, "liquidity_usd": 12000,
            "buyers_5m": 5, "buys_5m": 7, "sells_5m": 2,
        }
        calls = []
        def flaky_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            if len(calls) == 2:
                return {"status": "failed", "message": "address temporary failure"}
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "radar.json"
            with patch("meme_researcher.telegram._send_text", side_effect=flaky_send):
                first = send_radar_activity_alerts([row], state)
            self.assertEqual(first["status"], "partial_or_failed")
            saved = __import__("json").loads(state.read_text(encoding="utf-8"))
            progress = next(iter(saved.values()))
            self.assertTrue(progress["detail"])
            self.assertFalse(progress["address"])
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as retry:
                second = send_radar_activity_alerts([row], state)
            self.assertEqual(second["status"], "sent")
            self.assertEqual(retry.call_count, 1)
            self.assertEqual(retry.call_args.args[2], "MintRetryRadar")

    def test_wallet_flow_fallback_expires_after_first_five_minutes(self):
        from meme_researcher.telegram import send_radar_activity_alerts
        now = datetime.now(timezone.utc).timestamp()
        row = {
            "chain": "solana", "token_address": "MintSixMinutePool",
            "pair_address": "PoolSixMinutePool",
            "pool_created_at_unix": now - 360,
            "pool_age_hours": 0.1, "token_age_hours": 0.1,
            "liquidity_usd": 12000, "buyers_5m": 5, "buys_5m": 7, "sells_5m": 2,
            "wallet_flow": {
                "observation_coverage": {"last_observed_trade_timestamp": now - 30},
                "windows": {"5m": {"independent_buyers": 5, "buy_transactions": 7, "sell_transactions": 2}},
            },
        }
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_wallet_flow_fallback_can_alert_inside_first_five_minutes(self):
        from meme_researcher.telegram import send_radar_activity_alerts
        now = datetime.now(timezone.utc).timestamp()
        row = {
            "chain": "solana", "token_address": "MintFourMinutePool",
            "pair_address": "PoolFourMinutePool",
            "pool_created_at_unix": now - 240,
            "pool_age_hours": 0.0667, "token_age_hours": 0.0667,
            "liquidity_usd": 12000, "buyers_5m": 5, "buys_5m": 7, "sells_5m": 2,
            "wallet_flow": {
                "observation_coverage": {"last_observed_trade_timestamp": now - 30},
                "windows": {"5m": {"independent_buyers": 5, "buy_transactions": 7, "sell_transactions": 2}},
            },
        }
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 2)

    def test_legacy_lowercased_solana_radar_key_is_migrated_before_deduplication(self):
        import json
        from meme_researcher.telegram import send_radar_activity_alerts
        address = "AbCDefMintCaseSensitive"
        row = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(0.5),
            "chain": "solana", "token_address": address,
            "token_age_hours": None, "liquidity_usd": 12000,
            "buyers_5m": 5, "buys_5m": 7, "sells_5m": 2,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "radar.json"
            legacy_key = f"solana:{address.lower()}"
            current_key = f"solana:{address}"
            state.write_text(json.dumps({legacy_key: {"first_alerted_at": datetime.now(timezone.utc).isoformat()}}), encoding="utf-8")
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_radar_activity_alerts([row], state)
            saved = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()
        self.assertIn(current_key, saved)
        self.assertNotIn(legacy_key, saved)

    def test_radar_recomputes_pool_age_at_send_time(self):
        from meme_researcher.telegram import send_radar_activity_alerts
        base_now = datetime.now(timezone.utc)
        row = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(1.99),
            "chain": "solana", "token_address": "MintExpiredPool",
            "token_symbol": "EXPIRED", "token_name": "Expired pool",
            "token_age_hours": None, "liquidity_usd": 12000,
            "buyers_5m": 5, "buys_5m": 7, "sells_5m": 2,
        }
        future_now = base_now + timedelta(minutes=2)
        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return future_now if tz else future_now.replace(tzinfo=None)
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram.datetime", FrozenDateTime):
                with patch("meme_researcher.telegram._send_text") as mocked:
                    result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_rejects_stale_gecko_short_window_snapshot(self):
        from meme_researcher.telegram import send_radar_activity_alerts
        row = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(0.5),
            "gecko_observed_at_unix": datetime.now(timezone.utc).timestamp() - 600,
            "chain": "solana", "token_address": "MintStaleSnapshot",
            "token_symbol": "STALE", "token_name": "Stale pool",
            "token_age_hours": None, "liquidity_usd": 12000,
            "buyers_5m": 5, "buys_5m": 7, "sells_5m": 2,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_pool_b_cannot_use_pool_a_or_ave_liquidity_to_trigger_radar(self):
        from meme_researcher.pipeline import merge_ave_market_fields
        from meme_researcher.telegram import send_radar_activity_alerts

        # Pool B is otherwise fully eligible for the early radar. Its only
        # missing requirement is its own liquidity; Pool A/AVE liquidity must
        # never be borrowed merely because both pools share the same token.
        pool_b = {
            "gecko_new_pool": True, **_fresh_gecko_pool_fields(0.08),
            "chain": "solana", "token_address": "MintTwoPools",
            "pair_address": "PoolB", "gecko_pool_address": "PoolB",
            "token_age_hours": None, "liquidity_usd": None,
            "buyers_5m": 8, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 8.0, "price_change_15m_pct": 12.0,
        }
        # AVE supplies token-level liquidity only; it cannot fill Pool B.
        merge_ave_market_fields(pool_b, {"liquidity_usd": 12000})
        self.assertIsNone(pool_b["liquidity_usd"])
        self.assertEqual(pool_b["ave_liquidity_usd"], 12000)

        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_radar_activity_alerts([pool_b], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

        # Positive control: the same exact pool can alert when its own source
        # explicitly reports sufficient liquidity.
        same_pool = {**pool_b, "liquidity_usd": 12000}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                result = send_radar_activity_alerts([same_pool], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 2)
