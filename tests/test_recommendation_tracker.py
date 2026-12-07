import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from meme_researcher.recommendation_tracker import (
    acknowledge_security_alerts,
    load_recommendation_targets,
    update_recommendation_tracker,
)


class RecommendationTrackerTests(unittest.TestCase):
    def test_registers_recommendation_and_tracks_multiples_and_drawdown(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            first = update_recommendation_tracker(
                path, [],
                [{"chain": "solana", "token_address": "MintA", "token_symbol": "AAA",
                  "price_usd": "0.01", "liquidity_usd": 100000}],
                observed_at="2026-12-07T00:00:00+00:00",
            )
            self.assertEqual(first["newly_tracked_count"], 1)
            second = update_recommendation_tracker(
                path,
                [{"chain": "solana", "token_address": "MintA", "price_usd": "0.03",
                  "liquidity_usd": 120000}],
                [],
                observed_at="2026-12-07T00:05:00+00:00",
            )
            row = second["records"][0]
            self.assertEqual(row["current_multiple"], 3.0)
            self.assertEqual(row["max_multiple"], 3.0)
            self.assertEqual(row["status"], "上涨")
            third = update_recommendation_tracker(
                path,
                [{"chain": "solana", "token_address": "MintA", "price_usd": "0.015",
                  "liquidity_usd": 90000}],
                [],
                observed_at="2026-12-07T00:10:00+00:00",
            )
            row = third["records"][0]
            self.assertEqual(row["current_multiple"], 1.5)
            self.assertEqual(row["max_multiple"], 3.0)
            self.assertEqual(row["max_drawdown_pct"], -50.0)

    def test_flags_severe_price_collapse_or_liquidity_drain_as_suspected_not_confirmed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": "MintB", "price_usd": 1, "liquidity_usd": 10000}
            ])
            result = update_recommendation_tracker(path, [
                {"chain": "solana", "token_address": "MintB", "price_usd": 0.05, "liquidity_usd": 500}
            ], [])
            self.assertEqual(result["records"][0]["status"], "疑似跑路/严重崩盘")

    def test_missing_market_data_is_not_zero_or_confirmed_rug(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": "MintC", "price_usd": 0.1, "liquidity_usd": 1000}
            ])
            result = update_recommendation_tracker(path, [], [])
            row = result["records"][0]
            self.assertEqual(row["status"], "本轮未取得数据")
            self.assertEqual(row["current_price_usd"], 0.1)
            self.assertEqual(row["current_multiple"], 1.0)

    def test_new_security_risk_flag_is_detected_and_persisted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintSecurity", "price_usd": 1,
                "liquidity_usd": 10000, "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True, "security_provider": "RugCheck + SolanaRPC",
                "contract_source_status": "verified_open_source", "ave_risk_flags": [],
            }], observed_at="2026-12-07T00:00:00+00:00")
            changed = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintSecurity", "price_usd": 1,
                "liquidity_usd": 10000, "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True, "security_provider": "RugCheck + SolanaRPC",
                "contract_source_status": "verified_open_source",
                "ave_risk_flags": ["Mint authority active"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertTrue(row["security_alert_this_run"])
            self.assertEqual(row["security_new_risk_flags"], ["Mint authority active"])
            self.assertIn("Mint authority active", row["security_alert_reasons"][0])

    def test_invalid_security_fields_trigger_follow_up_data_quality_alert(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xInvalidEvidence", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
                "ave_security_invalid_fields": [],
            }], observed_at="2026-12-07T00:00:00+00:00")
            changed = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xInvalidEvidence", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
                "ave_security_invalid_fields": ["creator_percent"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertTrue(row["security_alert_this_run"])
            self.assertTrue(any("安全数据质量异常" in item for item in row["security_alert_reasons"]))
            self.assertTrue(any("creator_percent" in item for item in row["security_alert_reasons"]))
            self.assertTrue(any("不是已确认的持仓比例/集中度测量" in item for item in row["security_alert_reasons"]))

    def test_holder_concentration_wording_change_does_not_replay_same_risk(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintStableRiskId", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["前十持有人集中度偏高：约41.0%"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            changed = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintStableRiskId", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["已观测持有人集中度下限偏高：至少约45.0%（名单不完整）"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertFalse(row["security_alert_this_run"])
            self.assertEqual(row["security_new_risk_flags"], [])

    def test_stale_security_evidence_does_not_overwrite_last_fresh_review(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintStale", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True, "ave_risk_flags": ["known flag"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            stale = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintStale", "price_usd": 1,
                "security_checked_at": "2026-12-06T23:00:00+00:00",
                "security_complete": False, "ave_risk_flags": [],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = stale["records"][0]
            self.assertFalse(row["security_review_checked_this_run"])
            self.assertEqual(row["security_review"]["risk_flags"], ["known flag"])
            self.assertFalse(row["security_alert_this_run"])

    def test_previous_run_security_alert_is_not_replayed_when_token_disappears(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintAlertReset", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
            }], observed_at="2026-12-07T00:00:00+00:00")
            flagged = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintAlertReset", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True, "ave_risk_flags": ["New risk"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            self.assertTrue(flagged["records"][0]["security_alert_this_run"])
            missing = update_recommendation_tracker(
                path, [], [], observed_at="2026-12-07T00:15:00+00:00"
            )
            row = missing["records"][0]
            self.assertFalse(row["security_alert_this_run"])
            self.assertEqual(row["security_alert_reasons"], [])
            self.assertIn("不代表当前安全", row["security_review_status"])

    def test_permission_change_alerts_even_if_risk_flags_are_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintPermissionDelta", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": False, "ave_risk_flags": [],
                "rugcheck_mint_authority_revoked": True,
                "ave_permissions": {"cannot_sell_all": False},
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintPermissionDelta", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": False, "ave_risk_flags": [],
                "rugcheck_mint_authority_revoked": False,
                "ave_permissions": {"cannot_sell_all": True},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            reasons = result["records"][0]["security_alert_reasons"]
            self.assertTrue(any("Mint Authority" in reason for reason in reasons))
            self.assertTrue(any("cannot_sell_all" in reason for reason in reasons))

    def test_ave_risk_score_crossing_threshold_triggers_alert(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xRiskScore", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
                "ave_risk_score_pct": 55,
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xRiskScore", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
                "ave_risk_score_pct": 72,
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            self.assertTrue(any("跨过项目警戒线" in reason for reason in result["records"][0]["security_alert_reasons"]))

    def test_honeypot_transition_triggers_alert(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "bsc", "token_address": "0xHoneypotDelta", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
                "honeypot_is_result": {"is_honeypot": False},
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "bsc", "token_address": "0xHoneypotDelta", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
                "honeypot_is_result": {"is_honeypot": True},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            self.assertTrue(any("Honeypot 检测由否变为是" in reason for reason in result["records"][0]["security_alert_reasons"]))

    def test_same_address_on_different_chains_is_not_mixed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": "Same", "price_usd": 1, "liquidity_usd": 100}
            ])
            result = update_recommendation_tracker(path, [
                {"chain": "bsc", "token_address": "Same", "price_usd": 10, "liquidity_usd": 100}
            ], [])
            self.assertEqual(len(result["records"]), 1)
            self.assertEqual(result["records"][0]["chain"], "solana")
            self.assertEqual(result["records"][0]["current_multiple"], 1.0)

    def test_newest_recommendation_is_always_first_recheck_target(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": "Older", "price_usd": 1}
            ], observed_at="2026-12-07T00:00:00+00:00")
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": "Newest", "price_usd": 2}
            ], observed_at="2026-12-07T00:05:00+00:00")
            target = load_recommendation_targets(path, limit=1)[0]
            self.assertEqual(target["token_address"], "Newest")
            update_recommendation_tracker(
                path, [], [], observed_at="2026-12-07T00:10:00+00:00",
                attempted_identities=[("solana", "Newest")],
            )
            next_target = load_recommendation_targets(path, limit=1)[0]
            self.assertEqual(next_target["token_address"], "Older")

    def test_unavailable_attempts_rotate_to_other_recommendations(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": f"Mint{i}", "price_usd": 1}
                for i in range(15)
            ], observed_at="2026-12-07T00:00:00+00:00")
            first_batch = load_recommendation_targets(path, limit=5)
            attempted = [
                (item["chain"], item["token_address"]) for item in first_batch
            ]
            update_recommendation_tracker(
                path, [], [], observed_at="2026-12-07T00:05:00+00:00",
                attempted_identities=attempted,
            )
            second_batch = load_recommendation_targets(path, limit=5)
            self.assertFalse(set(attempted) & {
                (item["chain"], item["token_address"]) for item in second_batch
            })

    def test_telegram_followup_digest_includes_previous_recommendation_before_new_pick(self):
        import os
        from unittest.mock import patch
        from meme_researcher.telegram import send_recommendation_followup_alerts
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alerts.json"
            summary = {"records": [
                {"chain": "solana", "token_address": "NEW", "checked_this_run": False,
                 "status": "刚推荐/等待下轮回验"},
                {"chain": "solana", "token_address": "OLD", "token_symbol": "OLD",
                 "checked_this_run": True, "status": "上涨", "entry_price_usd": 0.01,
                 "current_price_usd": 0.025, "current_multiple": 2.5,
                 "max_multiple": 3.0, "max_drawdown_pct": -16.7,
                 "liquidity_change_pct": 10.0},
            ]}
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "test-chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as sender:
                    result = send_recommendation_followup_alerts(summary, path, include_all=True)
            self.assertEqual(result["sent"], 1)
            message = sender.call_args.args[2]
            self.assertIn("上一轮推荐回验结果", message)
            self.assertIn("2.5x", message)
            self.assertIn("上涨", message)

    def test_telegram_digest_reports_unavailable_previous_coin_instead_of_silence(self):
        import os
        from unittest.mock import patch
        from meme_researcher.telegram import send_recommendation_followup_alerts
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alerts.json"
            summary = {"records": [
                {"chain": "solana", "token_address": "OLD", "token_symbol": "OLD",
                 "attempted_this_run": True, "checked_this_run": False,
                 "status": "本轮未取得数据", "entry_price_usd": 0.01,
                 "current_price_usd": 0.02, "current_multiple": 2.0,
                 "max_multiple": 2.0, "max_drawdown_pct": 0.0,
                 "liquidity_change_pct": 0.0},
            ]}
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "test-chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as sender:
                    result = send_recommendation_followup_alerts(summary, path, include_all=True)
            self.assertEqual(result["sent"], 1)
            message = sender.call_args.args[2]
            self.assertIn("本轮行情未取得", message)
            self.assertIn("本轮未取得数据", message)

    def test_telegram_sends_security_change_even_without_price_drop(self):
        import os
        from unittest.mock import patch
        from meme_researcher.telegram import send_recommendation_followup_alerts
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alerts.json"
            summary = {"records": [{
                "chain": "solana", "token_address": "MintRisk", "token_symbol": "RISK",
                "checked_this_run": False, "attempted_this_run": False,
                "security_alert_this_run": True,
                "security_alert_reasons": ["新增安全风险标记：Mint authority active"],
                "security_review": {"status": "权限风险", "complete": False},
                "status": "上涨", "entry_price_usd": 1, "current_price_usd": 1,
                "current_multiple": 1.0, "max_multiple": 1.0,
                "max_drawdown_pct": 0.0, "liquidity_change_pct": 0.0,
            }]}
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "test-chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as sender:
                    result = send_recommendation_followup_alerts(summary, path)
            self.assertEqual(result["sent"], 1)
            message = sender.call_args.args[2]
            self.assertIn("新增安全风险标记", message)
            self.assertIn("Mint authority active", message)

    def test_targets_are_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": f"Mint{i}", "price_usd": 1}
                for i in range(25)
            ])
            self.assertEqual(len(load_recommendation_targets(path, limit=7)), 7)


    def test_rapid_liquidity_drop_within_15_minutes_triggers_alert(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": "MintFastDrain", "price_usd": 1, "liquidity_usd": 100000}
            ], observed_at="2026-12-07T00:00:00+00:00")
            update_recommendation_tracker(path, [
                {"chain": "solana", "token_address": "MintFastDrain", "price_usd": 1, "liquidity_usd": 100000}
            ], [], observed_at="2026-12-07T00:05:00+00:00")
            result = update_recommendation_tracker(path, [
                {"chain": "solana", "token_address": "MintFastDrain", "price_usd": 1, "liquidity_usd": 60000}
            ], [], observed_at="2026-12-07T00:10:00+00:00")
            row = result["records"][0]
            self.assertTrue(row["liquidity_alert_this_run"])
            self.assertEqual(row["liquidity_interval_change_pct"], -40.0)
            self.assertEqual(row["liquidity_interval_minutes"], 5.0)
            self.assertEqual(row["status"], "流动性快速撤出预警")

    def test_liquidity_drop_outside_15_minute_window_is_not_called_rapid(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [
                {"chain": "solana", "token_address": "MintSlowDrain", "price_usd": 1, "liquidity_usd": 100000}
            ], observed_at="2026-12-07T00:00:00+00:00")
            update_recommendation_tracker(path, [
                {"chain": "solana", "token_address": "MintSlowDrain", "price_usd": 1, "liquidity_usd": 100000}
            ], [], observed_at="2026-12-07T00:05:00+00:00")
            result = update_recommendation_tracker(path, [
                {"chain": "solana", "token_address": "MintSlowDrain", "price_usd": 1, "liquidity_usd": 60000}
            ], [], observed_at="2026-12-07T00:25:00+00:00")
            row = result["records"][0]
            self.assertFalse(row["liquidity_alert_this_run"])
            self.assertIsNone(row["liquidity_interval_change_pct"])


    def test_telegram_followup_sends_rapid_liquidity_drain_alert(self):
        import os
        from unittest.mock import patch
        from meme_researcher.telegram import send_recommendation_followup_alerts
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alerts.json"
            summary = {"records": [{
                "chain": "solana", "token_address": "MintFastAlert", "token_symbol": "FAST",
                "checked_this_run": False, "attempted_this_run": False,
                "liquidity_alert_this_run": True,
                "liquidity_alert_reason": "短时间流动性下降40.0%（5.0分钟内）",
                "liquidity_interval_change_pct": -40.0,
                "liquidity_interval_minutes": 5.0,
                "status": "流动性快速撤出预警",
                "entry_price_usd": 1, "current_price_usd": 1,
                "current_multiple": 1.0, "max_multiple": 1.0,
                "max_drawdown_pct": 0.0, "liquidity_change_pct": -40.0,
            }]}
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "test-chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as sender:
                    result = send_recommendation_followup_alerts(summary, path)
            self.assertEqual(result["sent"], 1)
            message = sender.call_args.args[2]
            self.assertIn("短时间流动性下降40.0%", message)
            self.assertIn("-40.0%", message)


    def test_explicit_honeypot_evidence_revokes_existing_recommendation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xHoney", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "honeypot_is_result": {"is_honeypot": False},
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xHoney", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "honeypot_is_result": {"is_honeypot": True},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = result["records"][0]
            self.assertTrue(row["recommendation_revoked"])
            self.assertTrue(row["recommendation_revoked_this_run"])
            self.assertEqual(row["status"], "已撤销推荐资格")
            self.assertIn("Honeypot", row["recommendation_revoked_reason"])
            self.assertEqual(result["revoked_this_run_count"], 1)

    def test_explicit_cannot_sell_permission_revokes_recommendation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintCannotSell", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "ave_permissions": {"cannot_sell_all": False},
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintCannotSell", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "ave_permissions": {"cannot_sell_all": True},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = result["records"][0]
            self.assertTrue(row["recommendation_revoked"])
            self.assertIn("无法正常全部卖出", row["recommendation_revoked_reason"])

    def test_missing_or_stale_security_does_not_revoke_and_revocation_is_sticky(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xSticky", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "honeypot_is_result": {"is_honeypot": False},
            }], observed_at="2026-12-07T00:00:00+00:00")
            flagged = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xSticky", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "honeypot_is_result": {"is_honeypot": True},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            self.assertTrue(flagged["records"][0]["recommendation_revoked"])
            missing = update_recommendation_tracker(path, [], [], observed_at="2026-12-07T00:10:00+00:00")
            row = missing["records"][0]
            self.assertTrue(row["recommendation_revoked"])
            self.assertFalse(row["recommendation_revoked_this_run"])
            self.assertEqual(row["status"], "已撤销推荐资格")
            self.assertIn("Honeypot", row["recommendation_revoked_reason"])

    def test_revocation_does_not_trigger_from_incomplete_or_noncritical_risk_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xRiskOnly", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": False, "ave_risk_flags": ["Mint authority active"],
                "ave_permissions": {"has_mint_method": True},
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xRiskOnly", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": False, "ave_risk_flags": ["Mint authority active"],
                "ave_permissions": {"has_mint_method": True},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            self.assertFalse(result["records"][0]["recommendation_revoked"])

    def test_telegram_sends_explicit_revocation_notification(self):
        import os
        from unittest.mock import patch
        from meme_researcher.telegram import send_recommendation_followup_alerts
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alerts.json"
            summary = {"records": [{
                "chain": "base", "token_address": "0xRevoked", "token_symbol": "BAD",
                "checked_this_run": True, "status": "已撤销推荐资格",
                "recommendation_revoked": True, "recommendation_revoked_this_run": True,
                "recommendation_revoked_reason": "Honeypot 检测明确返回是",
                "security_alert_this_run": True,
                "security_alert_reasons": ["推荐资格撤销：Honeypot 检测明确返回是"],
                "security_review": {"status": "danger", "complete": True},
            }]}
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "test-chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as sender:
                    result = send_recommendation_followup_alerts(summary, path)
            self.assertEqual(result["sent"], 1)
            message = sender.call_args.args[2]
            self.assertIn("已撤销推荐资格", message)
            self.assertIn("Honeypot 检测明确返回是", message)


    def test_revoked_identity_remains_excluded_after_display_record_is_pruned(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xPersist", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "honeypot_is_result": {"is_honeypot": False},
            }], observed_at="2026-12-07T00:00:00+00:00")
            revoked = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xPersist", "price_usd": 0.01,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "honeypot_is_result": {"is_honeypot": True},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            self.assertEqual(revoked["revoked_count"], 1)

            # Simulate bounded display-history pruning: durable identity ledger remains.
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved["recommendations"] = []
            path.write_text(json.dumps(saved), encoding="utf-8")

            later = update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xPersist", "price_usd": 1.2,
                "security_checked_at": "2026-12-07T00:10:00+00:00",
                "honeypot_is_result": {"is_honeypot": False},
            }], observed_at="2026-12-07T00:10:00+00:00")
            self.assertEqual(later["newly_tracked_count"], 0)
            self.assertEqual(later["records"], [])
            self.assertEqual(later["revoked_identities"], [
                {"chain": "base", "token_address": "0xpersist"}
            ])

    def test_decision_summary_excludes_revoked_tokens_from_global_and_chain_shortlists(self):
        from meme_researcher.recommendation_tracker import exclude_revoked_from_decision_summary
        summary = {
            "status": "STRONG_CANDIDATES_AVAILABLE",
            "top_candidates": [
                {"chain": "base", "token_address": "0xBAD"},
                {"chain": "base", "token_address": "0xGOOD"},
                {"chain": "solana", "token_address": "CaseSensitiveMint"},
            ],
            "by_chain": {
                "base": {"shortlist_count": 7, "top_candidates": [
                    {"token_address": "0xbad"}, {"token_address": "0xgood"}
                ]},
                "solana": {"shortlist_count": 2, "top_candidates": [
                    {"token_address": "CaseSensitiveMint"}
                ]},
            },
        }
        excluded = exclude_revoked_from_decision_summary(
            summary, {("base", "0xbad"), ("solana", "OtherMint")}
        )
        self.assertEqual(excluded, 1)
        self.assertEqual(summary["revoked_excluded_count"], 1)
        self.assertEqual(summary["by_chain"]["base"]["shortlist_count"], 6)
        self.assertEqual(len(summary["top_candidates"]), 2)
        self.assertEqual(len(summary["by_chain"]["base"]["top_candidates"]), 1)
        self.assertEqual(summary["status"], "STRONG_CANDIDATES_AVAILABLE")

    def test_revoked_candidate_filter_is_chain_scoped_and_case_normalized(self):
        from meme_researcher.recommendation_tracker import filter_revoked_candidates
        revoked = {("base", "0xdead")}
        rows = [
            {"chain": "base", "token_address": "0xDEAD", "token_symbol": "BAD"},
            {"chain": "ethereum", "token_address": "0xDEAD", "token_symbol": "OTHER"},
            {"chain": "base", "token_address": "0xgood", "token_symbol": "GOOD"},
        ]
        kept, excluded = filter_revoked_candidates(rows, revoked)
        self.assertEqual(excluded, 1)
        self.assertEqual([row["token_symbol"] for row in kept], ["OTHER", "GOOD"])


    def test_fixed_horizon_outcomes_are_recorded_once_at_5m_and_15m(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintHorizons", "price_usd": 1.0,
            }], observed_at="2026-12-07T00:00:00+00:00")

            five = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintHorizons", "price_usd": 1.5,
            }], [], observed_at="2026-12-07T00:06:00+00:00")
            row = five["records"][0]
            self.assertEqual(row["forward_horizons"]["5m"]["status"], "observed")
            self.assertEqual(row["forward_horizons"]["5m"]["return_pct"], 50.0)
            self.assertEqual(row["forward_horizons"]["15m"]["status"], "pending")
            self.assertEqual(five["forward_performance"]["5m"]["observed_count"], 1)
            self.assertEqual(five["forward_performance"]["5m"]["positive_rate_pct"], 100.0)

            fifteen = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintHorizons", "price_usd": 0.8,
            }], [], observed_at="2026-12-07T00:16:00+00:00")
            row = fifteen["records"][0]
            self.assertEqual(row["forward_horizons"]["5m"]["return_pct"], 50.0)
            self.assertEqual(row["forward_horizons"]["15m"]["status"], "observed")
            self.assertEqual(row["forward_horizons"]["15m"]["return_pct"], -20.0)
            self.assertEqual(fifteen["forward_performance"]["15m"]["negative_count"], 1)
            self.assertEqual(
                row["forward_horizons"]["15m"]["measure"],
                "pool_price_proxy_not_wallet_pnl",
            )

    def test_missed_fixed_horizon_is_counted_without_fabricating_a_return(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintMissedWindow", "price_usd": 2.0,
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintMissedWindow", "price_usd": 1.0,
            }], [], observed_at="2026-12-07T00:11:00+00:00")
            outcome = result["records"][0]["forward_horizons"]["5m"]
            self.assertEqual(outcome["status"], "missed_window")
            self.assertNotIn("return_pct", outcome)
            self.assertEqual(result["forward_performance"]["5m"]["observed_count"], 0)
            self.assertEqual(result["forward_performance"]["5m"]["missed_window_count"], 1)

    def test_fixed_horizon_waits_for_valid_price_and_never_uses_missing_as_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintNoPrice", "price_usd": 1.0,
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintNoPrice", "price_usd": None,
            }], [], observed_at="2026-12-07T00:06:00+00:00")
            outcome = result["records"][0]["forward_horizons"]["5m"]
            self.assertEqual(outcome["status"], "pending")
            self.assertNotIn("return_pct", outcome)
            self.assertEqual(result["forward_performance"]["5m"]["observed_count"], 0)

    def test_security_complete_false_string_is_not_snapshotted_as_true(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            result = update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintFalseAudit", "price_usd": 1.0,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": "false",
            }], observed_at="2026-12-07T00:00:00+00:00")
            self.assertIs(result["records"][0]["security_review"]["complete"], False)


    def test_outcome_attribution_uses_frozen_evidence_and_minimum_sample(self):
        from meme_researcher.recommendation_tracker import _outcome_attribution
        records = []
        for value in (10.0, -5.0, 20.0, 0.0, 5.0):
            records.append({
                "recommendation_evidence": {
                    "creator_history_group": "prior_history_no_hard_block",
                    "contract_source_group": "verified_open_source",
                    "security_audit_group": "complete",
                },
                "forward_horizons": {
                    "5m": {"status": "observed", "return_pct": value},
                    "15m": {"status": "missed_window"},
                    "1h": {"status": "pending"},
                },
            })
        # Missing and missed outcomes are excluded rather than turned into losses.
        records.append({
            "recommendation_evidence": {"creator_history_group": "prior_history_no_hard_block"},
            "forward_horizons": {"5m": {"status": "observed", "return_pct": None}},
        })
        report = _outcome_attribution(records, min_sample=5)
        cohort = report["axes"]["creator_history_group"]["groups"]["prior_history_no_hard_block"]["5m"]
        self.assertEqual(cohort["observed_count"], 5)
        self.assertEqual(cohort["positive_count"], 3)
        self.assertEqual(cohort["negative_count"], 1)
        self.assertEqual(cohort["flat_count"], 1)
        self.assertEqual(cohort["positive_rate_pct"], 60.0)
        self.assertEqual(cohort["sample_status"], "样本达到最低观察数")
        self.assertNotIn("15m", report["axes"]["creator_history_group"]["groups"]["prior_history_no_hard_block"])
        self.assertIn("不是因果证明", report["note"])

    def test_small_outcome_cohort_is_preliminary_not_a_pattern(self):
        from meme_researcher.recommendation_tracker import _outcome_attribution
        report = _outcome_attribution([{
            "recommendation_evidence": {"contract_source_group": "unverified_or_closed"},
            "forward_horizons": {"5m": {"status": "observed", "return_pct": -80.0}},
        }], min_sample=5)
        cohort = report["axes"]["contract_source_group"]["groups"]["unverified_or_closed"]["5m"]
        self.assertEqual(cohort["observed_count"], 1)
        self.assertEqual(cohort["sample_status"], "样本不足，仅作记录")

    def test_new_recommendation_freezes_creator_source_and_audit_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            result = update_recommendation_tracker(path, [], [{
                "chain": "solana",
                "token_address": "EvidenceMint",
                "price_usd": 0.01,
                "liquidity_usd": 25000,
                "contract_source_status": "verified_open_source",
                "creator_history_hard_block": False,
                "creator_history": {"status": "observed", "prior_observed_token_count": 2},
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["mint authority active"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            row = result["records"][0]
            evidence = row["recommendation_evidence"]
            self.assertEqual(evidence["creator_history_group"], "prior_history_no_hard_block")
            self.assertEqual(evidence["contract_source_group"], "verified_open_source")
            self.assertEqual(evidence["security_audit_group"], "complete")
            self.assertEqual(evidence["entry_liquidity_usd"], 25000)
            self.assertEqual(evidence["entry_liquidity_group"], "10k_to_50k")
            self.assertEqual(evidence["captured_at"], "2026-12-07T00:00:00+00:00")
            self.assertIn("outcome_attribution", result)



    def test_later_scan_does_not_rewrite_recommendation_time_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base",
                "token_address": "FrozenEvidence",
                "price_usd": 1.0,
                "liquidity_usd": 20000,
                "contract_source_status": "unverified_or_closed",
                "creator_history": {"status": "no_prior_observed_tokens"},
            }], observed_at="2026-12-07T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "base",
                "token_address": "FrozenEvidence",
                "price_usd": 0.5,
                "liquidity_usd": 10000,
                "contract_source_status": "verified_open_source",
                "creator_history_hard_block": True,
                "creator_history": {"status": "observed", "prior_observed_token_count": 4},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            evidence = result["records"][0]["recommendation_evidence"]
            self.assertEqual(evidence["contract_source_group"], "unverified_or_closed")
            self.assertEqual(evidence["creator_history_group"], "no_prior_history")
            self.assertEqual(evidence["entry_liquidity_group"], "10k_to_50k")


    def test_adverse_outcome_diagnostics_buckets_losses_and_excludes_missing(self):
        from meme_researcher.recommendation_tracker import _adverse_outcome_diagnostics
        records = [
            {"forward_horizons": {"5m": {"status": "observed", "return_pct": -80.0}}},
            {"forward_horizons": {"5m": {"status": "observed", "return_pct": -35.0}}},
            {"forward_horizons": {"5m": {"status": "observed", "return_pct": -10.0}}},
            {"forward_horizons": {"5m": {"status": "observed", "return_pct": 0.0}}},
            {"forward_horizons": {"5m": {"status": "observed", "return_pct": 150.0}}},
            {"forward_horizons": {"5m": {"status": "missed_window"}}},
            {"forward_horizons": {"5m": {"status": "pending"}}},
            {"forward_horizons": {"5m": {"status": "observed", "return_pct": None}}},
        ]
        report = _adverse_outcome_diagnostics(records, min_sample=5)
        horizon = report["horizons"]["5m"]
        self.assertEqual(horizon["observed_count"], 5)
        self.assertEqual(horizon["missed_window_count"], 1)
        self.assertEqual(horizon["pending_count"], 1)
        self.assertEqual(horizon["invalid_count"], 1)
        self.assertEqual(horizon["distribution"]["severe_loss_le_minus_50"]["count"], 1)
        self.assertEqual(horizon["distribution"]["loss_minus_50_to_minus_20"]["count"], 1)
        self.assertEqual(horizon["distribution"]["loss_minus_20_to_zero"]["count"], 1)
        self.assertEqual(horizon["distribution"]["flat"]["count"], 1)
        self.assertEqual(horizon["distribution"]["gain_at_least_100"]["count"], 1)
        self.assertEqual(horizon["sample_status"], "达到最低观察数")
        self.assertIn("不等于已证实跑路", report["note"])

    def test_adverse_outcome_diagnostics_marks_small_sample_as_insufficient(self):
        from meme_researcher.recommendation_tracker import _adverse_outcome_diagnostics
        report = _adverse_outcome_diagnostics([{
            "forward_horizons": {"15m": {"status": "observed", "return_pct": -99.0}},
        }], min_sample=5)
        horizon = report["horizons"]["15m"]
        self.assertEqual(horizon["observed_count"], 1)
        self.assertEqual(horizon["sample_status"], "样本不足，仅作记录")
        self.assertEqual(horizon["distribution"]["severe_loss_le_minus_50"]["rate_pct"], 100.0)


    def test_distinct_goplus_solana_fields_trigger_separate_security_alerts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintGoPlusFields", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["GoPlus Solana 风险信号：mintable=True"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            changed = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintGoPlusFields", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": [
                    "GoPlus Solana 风险信号：mintable=1",
                    "GoPlus Solana 风险信号：freezable=True",
                ],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertTrue(row["security_alert_this_run"])
            self.assertEqual(row["security_new_risk_flags"], [
                "GoPlus Solana 风险信号：freezable=True"
            ])

    def test_rugcheck_risk_names_remain_distinct_but_severity_wording_is_stable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintRugCheckNames", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["RugCheck 高风险：LP unlocked"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            changed = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintRugCheckNames", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": [
                    "RugCheck 警告：LP unlocked",
                    "RugCheck 高风险：Top holder concentration",
                ],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertTrue(row["security_alert_this_run"])
            self.assertEqual(row["security_new_risk_flags"], [
                "RugCheck 高风险：Top holder concentration"
            ])



    def test_distinct_rugcheck_names_with_same_authority_keyword_alert_separately(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintRugAuthorityNames", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["RugCheck 高风险：Mint Authority still enabled"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            changed = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintRugAuthorityNames", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": [
                    "RugCheck 警告：Mint Authority still enabled",
                    "RugCheck 高风险：Mint Authority can be changed by an external owner",
                ],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertTrue(row["security_alert_this_run"])
            self.assertEqual(row["security_new_risk_flags"], [
                "RugCheck 高风险：Mint Authority can be changed by an external owner"
            ])

    def test_rugcheck_generic_authority_recovery_does_not_duplicate_rpc_alert(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintAuthorityRecovery", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": [
                    "Solana RPC 镜像确认 Mint Authority 仍存在",
                    "Solana RPC 镜像确认 Freeze Authority 仍存在",
                ],
            }], observed_at="2026-12-07T00:00:00+00:00")
            changed = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintAuthorityRecovery", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": [
                    "Solana RPC 镜像确认 Mint Authority 仍存在",
                    "Solana RPC 镜像确认 Freeze Authority 仍存在",
                    "RugCheck：Mint Authority 仍存在，代币增发权限未撤销",
                    "RugCheck：Freeze Authority 仍存在，账户冻结权限未撤销",
                ],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertFalse(row["security_alert_this_run"])
            self.assertEqual(row["security_new_risk_flags"], [])

    def test_legacy_snapshot_without_raw_flags_rebases_once_with_data_quality_alert(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintLegacyNoRawFlags", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["GoPlus Solana 风险信号：mintable=True"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            saved = json.loads(path.read_text(encoding="utf-8"))
            legacy = saved["recommendations"][0]["security_review"]
            legacy.pop("risk_flags", None)
            legacy["risk_flag_ids"] = ["goplus solana 风险信号"]
            path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

            rebased = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintLegacyNoRawFlags", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["GoPlus Solana 风险信号：mintable=True"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            first = rebased["records"][0]
            self.assertTrue(first["security_alert_this_run"])
            self.assertEqual(first["security_new_risk_flags"], [])
            self.assertTrue(any("历史安全快照缺少原始风险标记" in reason
                                for reason in first["security_alert_reasons"]))
            self.assertTrue(first["security_alert_pending"])
            self.assertIn("GoPlus Solana 风险信号：mintable=True",
                          first["security_alert_pending_observed_risks"])

            stable = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintLegacyNoRawFlags", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:10:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["GoPlus Solana 风险信号：mintable=True"],
            }], [], observed_at="2026-12-07T00:10:00+00:00")
            self.assertFalse(stable["records"][0]["security_alert_this_run"])
            self.assertTrue(stable["records"][0]["security_alert_pending"])
            from meme_researcher.recommendation_tracker import acknowledge_security_alerts
            from meme_researcher.identity import token_identity
            stable_row = stable["records"][0]
            acknowledged = acknowledge_security_alerts(path, [{
                "chain": "solana", "token_address": "MintLegacyNoRawFlags",
                "event_id": stable_row["security_alert_pending_event_id"],
                "pending_reasons": stable_row["security_alert_pending_reasons"],
                "observed_risks": stable_row["security_alert_pending_observed_risks"],
            }])
            self.assertEqual(acknowledged, 1)
            persisted = json.loads(path.read_text(encoding="utf-8"))
            self.assertFalse(persisted["recommendations"][0]["security_alert_pending"])

    def test_legacy_snapshot_missing_both_raw_flags_and_ids_emits_rebaseline_warning(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintLegacyNoIds", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["RugCheck 高风险：LP unlocked"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            saved = json.loads(path.read_text(encoding="utf-8"))
            legacy = saved["recommendations"][0]["security_review"]
            legacy.pop("risk_flags", None)
            legacy.pop("risk_flag_ids", None)
            path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

            result = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintLegacyNoIds", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["RugCheck 高风险：LP unlocked"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = result["records"][0]
            self.assertTrue(row["security_alert_pending"])
            self.assertEqual(row["security_new_risk_flags"], [])
            self.assertIn("RugCheck 高风险：LP unlocked",
                          row["security_alert_pending_observed_risks"])
            self.assertTrue(any("历史安全快照缺少原始风险标记" in reason
                                for reason in row["security_alert_pending_reasons"]))

    def test_tracker_atomic_write_keeps_previous_state_on_replace_failure(self):
        import json
        from unittest.mock import patch
        from meme_researcher.recommendation_tracker import _atomic_write_json
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text('{"revoked_identities": [{"chain": "solana", "token_address": "MintSafe"}]}',
                            encoding="utf-8")
            with patch("meme_researcher.recommendation_tracker.os.replace",
                       side_effect=OSError("simulated interrupted write")):
                with self.assertRaises(OSError):
                    _atomic_write_json(path, {"recommendations": []})
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["revoked_identities"][0]["token_address"], "MintSafe")
            self.assertEqual(list(Path(folder).glob(".tracker.json.*.tmp")), [])

    def test_security_alert_episode_gets_new_event_id_after_resolve_and_recur(self):
        from meme_researcher.recommendation_tracker import acknowledge_security_alerts
        from meme_researcher.identity import token_identity
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintRiskEpisode", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
            }], observed_at="2026-12-07T00:00:00+00:00")
            first = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintRiskEpisode", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["GoPlus Solana 风险信号：mintable=True"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")["records"][0]
            first_event = first["security_alert_pending_event_id"]
            self.assertTrue(first_event)
            self.assertEqual(acknowledge_security_alerts(path, [{
                "chain": "solana", "token_address": "MintRiskEpisode",
                "event_id": first_event,
                "pending_reasons": first["security_alert_pending_reasons"],
                "observed_risks": first["security_alert_pending_observed_risks"],
            }]), 1)

            update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintRiskEpisode", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:10:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
            }], [], observed_at="2026-12-07T00:10:00+00:00")
            second = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintRiskEpisode", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:15:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["GoPlus Solana 风险信号：mintable=True"],
            }], [], observed_at="2026-12-07T00:15:00+00:00")["records"][0]
            self.assertTrue(second["security_alert_pending"])
            self.assertNotEqual(second["security_alert_pending_event_id"], first_event)

    def test_acknowledgement_preserves_risk_added_after_delivery_snapshot(self):
        import json
        from meme_researcher.recommendation_tracker import acknowledge_security_alerts
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintConcurrentAck", "price_usd": 1,
                "security_checked_at": "2026-12-07T01:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": [],
            }], observed_at="2026-12-07T01:00:00+00:00")
            first = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintConcurrentAck", "price_usd": 1,
                "security_checked_at": "2026-12-07T01:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["原始风险A"],
            }], [], observed_at="2026-12-07T01:05:00+00:00")["records"][0]
            event_id = first["security_alert_pending_event_id"]
            self.assertTrue(event_id)
            sent_snapshot = {
                "chain": "solana", "token_address": "MintConcurrentAck",
                "event_id": event_id,
                "pending_reasons": first["security_alert_pending_reasons"],
                "observed_risks": first["security_alert_pending_observed_risks"],
            }
            # Simulate another scan adding evidence after Telegram captured its
            # message snapshot but before the acknowledgement reaches disk.
            saved = json.loads(path.read_text(encoding="utf-8"))
            row = saved["recommendations"][0]
            row["security_alert_pending_reasons"].append("并发新增原因")
            row["security_alert_pending_observed_risks"].append("并发新增风险B")
            path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

            acknowledged = acknowledge_security_alerts(path, [sent_snapshot])
            self.assertEqual(acknowledged, 1)
            persisted = json.loads(path.read_text(encoding="utf-8"))["recommendations"][0]
            self.assertTrue(persisted["security_alert_pending"])
            self.assertEqual(persisted["security_alert_pending_event_id"], event_id)
            self.assertEqual(persisted["security_alert_pending_reasons"], ["并发新增原因"])
            self.assertEqual(persisted["security_alert_pending_observed_risks"], ["并发新增风险B"])

    def test_pending_security_alert_survives_beyond_500_recent_history_rows(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            rows = [{
                "chain": "solana", "token_address": f"MintHistory{i}",
                "security_alert_pending": i == 0,
                "security_alert_pending_reasons": ["必须送达的历史告警"] if i == 0 else [],
                "security_alert_pending_observed_risks": ["观察风险"] if i == 0 else [],
            } for i in range(501)]
            path.write_text(json.dumps({"recommendations": rows}), encoding="utf-8")
            result = update_recommendation_tracker(path, [], [], observed_at="2026-12-07T00:20:00+00:00")
            saved = json.loads(path.read_text(encoding="utf-8"))
            pending = [
                row for row in saved["recommendations"]
                if row.get("security_alert_pending")
            ]
            self.assertEqual(len(saved["recommendations"]), 501)
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["token_address"], "MintHistory0")
            self.assertTrue(pending[0]["security_alert_pending"])

    def test_honeypot_dynamic_risk_score_does_not_replay_but_new_risk_alerts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xHoneypotScore", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["Honeypot.is 综合风险等级偏高：High / 70"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            changed = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xHoneypotScore", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": [
                    "Honeypot.is 综合风险等级偏高：High / 71",
                    "Honeypot.is 卖出税偏高：20%",
                ],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertTrue(row["security_alert_this_run"])
            self.assertEqual(row["security_new_risk_flags"], ["Honeypot.is 卖出税偏高：20%"])

    def test_legacy_generic_risk_ids_are_recomputed_from_saved_source_flags(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintLegacyRiskIds", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["GoPlus Solana 风险信号：mintable=True"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved["recommendations"][0]["security_review"]["risk_flag_ids"] = [
                "goplus solana 风险信号"
            ]
            path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
            changed = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintLegacyRiskIds", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
                "ave_risk_flags": ["GoPlus Solana 风险信号：mintable=True"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = changed["records"][0]
            self.assertFalse(row["security_alert_this_run"])
            self.assertEqual(row["security_new_risk_flags"], [])

    def test_same_revocation_evidence_does_not_requeue_after_successful_ack(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xNoRepeatRevocation", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "honeypot_is_result": {"is_honeypot": False},
            }], observed_at="2026-12-07T00:00:00+00:00")
            revoked = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xNoRepeatRevocation", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "honeypot_is_result": {"is_honeypot": True},
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            row = revoked["records"][0]
            self.assertTrue(row["security_alert_pending"])
            event = {
                "chain": "base", "token_address": "0xNoRepeatRevocation",
                "event_id": row["security_alert_pending_event_id"],
                "pending_reasons": row["security_alert_pending_reasons"],
                "observed_risks": row["security_alert_pending_observed_risks"],
            }
            self.assertEqual(acknowledge_security_alerts(path, [event]), 1)
            repeated = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xNoRepeatRevocation", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:10:00+00:00",
                "honeypot_is_result": {"is_honeypot": True},
            }], [], observed_at="2026-12-07T00:10:00+00:00")
            row = repeated["records"][0]
            self.assertTrue(row["recommendation_revoked"])
            self.assertFalse(row["recommendation_revoked_this_run"])
            self.assertFalse(row["security_alert_this_run"])
            self.assertFalse(row["security_alert_pending"])

    def test_rugcheck_same_named_risk_severity_upgrade_alerts_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintSeverityUpgrade", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True, "ave_risk_flags": ["RugCheck 警告：LP unlocked"],
            }], observed_at="2026-12-07T00:00:00+00:00")
            upgraded = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintSeverityUpgrade", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True, "ave_risk_flags": ["RugCheck 高风险：LP unlocked"],
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            self.assertTrue(upgraded["records"][0]["security_alert_this_run"])
            self.assertEqual(upgraded["records"][0]["security_new_risk_flags"], [
                "RugCheck 高风险：LP unlocked"
            ])
            unchanged = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintSeverityUpgrade", "price_usd": 1,
                "security_checked_at": "2026-12-07T00:10:00+00:00",
                "security_complete": True, "ave_risk_flags": ["RugCheck 高风险：LP unlocked"],
            }], [], observed_at="2026-12-07T00:10:00+00:00")
            self.assertFalse(unchanged["records"][0]["security_alert_this_run"])


    def test_legacy_pending_security_alert_gets_stable_event_id(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            path.write_text(json.dumps({
                "schema_version": 2,
                "recommendations": [{
                    "chain": "solana", "token_address": "MintLegacyPending",
                    "security_alert_pending": True,
                    "security_alert_pending_reasons": ["旧版安全告警待发送"],
                    "security_alert_pending_observed_risks": ["LP unlocked"],
                    "security_review": {"risk_flags": ["LP unlocked"]},
                }],
                "revoked_identities": [],
            }), encoding="utf-8")
            first = update_recommendation_tracker(path, [], [], observed_at="2026-12-07T00:10:00+00:00")
            first_id = first["records"][0]["security_alert_pending_event_id"]
            second = update_recommendation_tracker(path, [], [], observed_at="2026-12-07T00:15:00+00:00")
            self.assertTrue(first_id)
            self.assertEqual(second["records"][0]["security_alert_pending_event_id"], first_id)
            self.assertTrue(second["records"][0]["security_alert_pending"])


    def test_rapid_liquidity_alert_remains_pending_after_this_run_flag_clears(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            baseline = {
                "chain": "solana", "token_address": "MintLiquidityPending",
                "price_usd": 1, "liquidity_usd": 10000,
                "security_checked_at": "2026-12-07T00:00:00+00:00",
                "security_complete": True,
            }
            update_recommendation_tracker(path, [baseline], [baseline],
                                          observed_at="2026-12-07T00:00:00+00:00")
            update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintLiquidityPending",
                "price_usd": 1, "liquidity_usd": 10000,
                "security_checked_at": "2026-12-07T00:05:00+00:00",
                "security_complete": True,
            }], [], observed_at="2026-12-07T00:05:00+00:00")
            dropped = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintLiquidityPending",
                "price_usd": 1, "liquidity_usd": 6000,
                "security_checked_at": "2026-12-07T00:10:00+00:00",
                "security_complete": True,
            }], [], observed_at="2026-12-07T00:10:00+00:00")
            first = dropped["records"][0]
            self.assertTrue(first["liquidity_alert_this_run"])
            self.assertTrue(first["security_alert_pending"])
            self.assertTrue(any(reason.startswith("流动性警报：")
                                for reason in first["security_alert_pending_reasons"]))
            event_id = first["security_alert_pending_event_id"]

            next_run = update_recommendation_tracker(
                path, [], [], observed_at="2026-12-07T00:10:00+00:00"
            )
            pending = next_run["records"][0]
            self.assertFalse(pending["liquidity_alert_this_run"])
            self.assertTrue(pending["security_alert_pending"])
            self.assertEqual(pending["security_alert_pending_event_id"], event_id)
            self.assertTrue(any(reason.startswith("流动性警报：")
                                for reason in pending["security_alert_pending_reasons"]))
            event = {
                "chain": "solana", "token_address": "MintLiquidityPending",
                "event_id": event_id,
                "pending_reasons": pending["security_alert_pending_reasons"],
                "observed_risks": pending["security_alert_pending_observed_risks"],
            }
            self.assertEqual(acknowledge_security_alerts(path, [event]), 1)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertFalse(saved["recommendations"][0]["security_alert_pending"])


    def test_legacy_pending_alert_retry_returns_pipeline_acknowledgement(self):
        from meme_researcher.telegram import send_recommendation_followup_alerts
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }):
            tracker_path = Path(folder) / "recommendations.json"
            telegram_state = Path(folder) / "telegram_sent.json"
            tracker_path.write_text(json.dumps({
                "schema_version": 2,
                "recommendations": [{
                    "chain": "solana", "token_address": "MintLegacyRetry",
                    "security_alert_pending": True,
                    "security_alert_pending_reasons": ["旧版安全告警待发送"],
                    "security_alert_pending_observed_risks": ["LP unlocked"],
                    "security_review": {"risk_flags": ["LP unlocked"]},
                }],
                "revoked_identities": [],
            }), encoding="utf-8")
            migrated = update_recommendation_tracker(
                tracker_path, [], [], observed_at="2026-12-07T00:10:00+00:00"
            )
            row = migrated["records"][0]
            event_id = row["security_alert_pending_event_id"]
            self.assertTrue(event_id)

            with patch("meme_researcher.telegram._send_text",
                       return_value={"status": "failed", "message": "temporary"}):
                failed = send_recommendation_followup_alerts(
                    {"records": migrated["records"]}, telegram_state
                )
            self.assertEqual(failed["sent_events"], [])
            still_pending = json.loads(tracker_path.read_text(encoding="utf-8"))
            self.assertTrue(still_pending["recommendations"][0]["security_alert_pending"])

            with patch("meme_researcher.telegram._send_text",
                       return_value={"status": "sent"}):
                sent = send_recommendation_followup_alerts(
                    {"records": migrated["records"]}, telegram_state
                )
            self.assertEqual(sent["sent"], 1)
            self.assertEqual(sent["sent_events"][0]["event_id"], event_id)
            self.assertEqual(
                acknowledge_security_alerts(tracker_path, sent["sent_events"]), 1
            )
            saved = json.loads(tracker_path.read_text(encoding="utf-8"))
            self.assertFalse(saved["recommendations"][0]["security_alert_pending"])


if __name__ == "__main__":
    unittest.main()
