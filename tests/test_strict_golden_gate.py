import unittest
import os
from datetime import datetime, timezone, timedelta

from meme_researcher.decision import assess_token, build_decisions


def strong_candidate(security_checked=True):
    return {
        "chain": "solana",
        "token_name": "Example",
        "token_symbol": "EX",
        "token_address": "ExampleMint111",
        "pool_age_hours": 0.5,
        "liquidity_usd": 120000,
        "volume_24h_usd": 150000,
        "buys_24h": 220,
        "sells_24h": 130,
        "price_change_24h_pct": 12,
        "price_change_1h_pct": 8,
        "buys_5m": 12,
        "sells_5m": 4,
        "buyers_5m": 10,
        "sellers_5m": 3,
        "price_change_5m_pct": 4,
        "volume_5m_usd": 8000,
        "volume_15m_usd": 12000,
        "sources": ["DexScreener", "GeckoTerminal"],
        "risk_flags": [],
        "ave_risk_checked": security_checked,
        "security_checked_at": datetime.now(timezone.utc).isoformat() if security_checked else None,
        "ave_security_complete": security_checked,
        "ave_security_missing_fields": [] if security_checked else ["is_honeypot"],
        "ave_security_status": "已取得 AVE 合约风险报告；仍需人工复核" if security_checked else None,
        "ave_risk_flags": [],
        "rugcheck_lp_locked_pct": 100,
        "goplus_lp_holder_analysis": {"lock_coverage_complete": True, "locked_lp_share_pct": 100},
        "wallet_flow": {
            "status": "observed",
            "flow_quality": {
                "status": "BUY_SIDE_BUILDING",
                "evidence_complete": True,
                "feed_coverage_status": "provider_attested_complete",
                "unique_buyers_5m": 8,
                "buy_sell_amount_ratio_5m": 2.5,
                "top_buyer_token_share_5m_pct": 20,
            },
            "windows": {
                "1m": {
                    "buy_transactions": 2, "sell_transactions": 1,
                    "independent_buyers": 2, "independent_sellers": 1,
                    "buy_sell_amount_ratio": 2.0,
                    "token_amount_concentration": {"top1_share_pct": 40, "top3_share_pct": 100},
                },
                "3m": {
                    "buy_transactions": 3, "sell_transactions": 1,
                    "independent_buyers": 2, "independent_sellers": 1,
                    "buy_sell_amount_ratio": 2.0,
                    "token_amount_concentration": {"top1_share_pct": 40, "top3_share_pct": 100},
                },
                "5m": {
                    "buy_transactions": 4, "sell_transactions": 2,
                    "independent_buyers": 3, "independent_sellers": 2,
                    "buy_sell_amount_ratio": 2.0,
                    "token_amount_concentration": {"top1_share_pct": 40, "top3_share_pct": 100},
                },
            },
            "rolling_windows": {
                "1m": {
                    "buy_transactions": 2, "sell_transactions": 1,
                    "independent_buyers": 2, "independent_sellers": 1,
                    "buy_sell_amount_ratio": 2.0,
                    "token_amount_concentration": {"top1_share_pct": 40, "top3_share_pct": 100},
                },
                "3m": {
                    "buy_transactions": 3, "sell_transactions": 1,
                    "independent_buyers": 2, "independent_sellers": 1,
                    "buy_sell_amount_ratio": 2.0,
                    "token_amount_concentration": {"top1_share_pct": 40, "top3_share_pct": 100},
                },
                "5m": {
                    "buy_transactions": 4, "sell_transactions": 2,
                    "independent_buyers": 3, "independent_sellers": 2,
                    "buy_sell_amount_ratio": 2.0,
                    "token_amount_concentration": {"top1_share_pct": 40, "top3_share_pct": 100},
                },
            },
            "latest_observed_trade_timestamp": datetime.now(timezone.utc).timestamp(),
            "wallet_behavior": {
                "creator_wallet": "VerifiedCreatorWallet",
                "creator_sell_status": "no_creator_sell_in_observed_feed",
            },
        },
        "research_score": 80,
    }


class StrictGoldenGateTests(unittest.TestCase):

    def test_strict_candidate_projection_preserves_pump_fun_observation_only_data(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pump_fun_activity"] = {
            "status": "alert", "event_count": 8, "rolling_buy_sol": 14.0,
            "rolling_sell_sol": 3.0, "rolling_cvd_sol": 11.0,
            "rolling_independent_buyers": 5, "rolling_window_seconds": 60,
            "coverage": "partial_decoded_events_only", "buy_signal": False,
            "decision_effect": "observation_only; does_not_override_security_or_homepage_gates",
        }
        candidate["pump_fun_activity_observed"] = True
        summary = build_decisions([candidate])
        self.assertEqual(summary["shortlist_count"], 1)
        projected = summary["top_candidates"][0]
        self.assertEqual(projected["pump_fun_activity"]["rolling_cvd_sol"], 11.0)
        self.assertFalse(projected["pump_fun_activity"]["buy_signal"])
        self.assertTrue(projected["pump_fun_activity_observed"])

    def test_strict_candidate_projection_preserves_ave_listing_age(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_listing_age_hours"] = 11.5
        summary = build_decisions([candidate])
        self.assertEqual(summary["shortlist_count"], 1)
        self.assertEqual(summary["top_candidates"][0]["ave_listing_age_hours"], 11.5)

    def test_older_ave_listing_age_blocks_newer_pool_in_final_shortlist(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = 0.01
        candidate["ave_listing_age_hours"] = 12.5
        summary = build_decisions([candidate])
        self.assertEqual(summary["shortlist_count"], 0)
        self.assertTrue(any("超过12小时硬性推荐上限" in item for item in summary["near_misses"][0]["blockers"]))

    def test_clean_one_to_fifteen_minute_pool_can_pass_fast_early_gate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = 0.10
        candidate["price_change_24h_pct"] = 950
        candidate["price_change_1h_pct"] = 230
        candidate["price_change_5m_pct"] = 12
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertEqual(result["trade_action"], "可考虑买入")
        self.assertTrue(any("1至15分钟极速早期筛选" in item for item in result["reasons"]))
        self.assertFalse(any("24小时价格波动过大" in item for item in result["objections"]))
        self.assertFalse(any("1小时价格波动过大" in item for item in result["objections"]))

    def test_newborn_pool_uses_real_short_window_volume_not_full_day_thresholds(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = 0.10
        candidate["volume_24h_usd"] = 3200
        candidate["buys_24h"] = 7
        candidate["sells_24h"] = 4
        candidate["price_change_24h_pct"] = None
        candidate["price_change_1h_pct"] = None
        candidate["volume_5m_usd"] = 3000
        candidate["volume_15m_usd"] = 3600
        candidate["price_change_5m_pct"] = 12
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertEqual(result["trade_action"], "可考虑买入")
        self.assertFalse(any("24小时成交量低于" in item for item in result["objections"]))
        self.assertFalse(any("24小时买卖活跃度低于" in item for item in result["objections"]))
        self.assertFalse(any("24小时价格变化数据未知" in item for item in result["objections"]))
        self.assertTrue(any("真实5分钟成交额" in item for item in result["reasons"]))
        self.assertEqual(result["turnover_observation_window"], "5分钟")
        self.assertIsNone(result["volume_liquidity_turnover_24h"])
        self.assertIsNotNone(result["turnover_to_liquidity_ratio"])

    def test_newborn_pool_can_signal_before_short_window_volume_stacks_up(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = 0.10
        candidate["volume_24h_usd"] = None
        candidate["buys_24h"] = None
        candidate["sells_24h"] = None
        candidate["price_change_24h_pct"] = None
        candidate["price_change_1h_pct"] = None
        candidate["volume_5m_usd"] = 100
        candidate["volume_15m_usd"] = 150
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertEqual(result["buyer_decision"], "BUY_READY")
        self.assertEqual(result["early_entry_signal"]["window"], "1分钟")
        self.assertFalse(any("极速早期5分钟成交额不足" in item for item in result["objections"]))

    def test_fast_early_path_checks_both_short_price_windows_for_blowoff(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = 0.10
        candidate["price_change_5m_pct"] = 12
        candidate["price_change_15m_pct"] = 160
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("15分钟价格波动过热" in item for item in result["objections"]))

    def test_pool_younger_than_one_minute_only_sends_observation_not_buy_ready(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = 0.01
        result = assess_token(candidate)
        self.assertEqual(result["buyer_decision"], "WAIT")
        self.assertNotEqual(result["decision"], "SHORTLIST")
        self.assertTrue(result["entry_momentum_confirmed"])
        self.assertTrue(any("不足1分钟" in item for item in result["entry_momentum_blockers"]))
        missing = strong_candidate(security_checked=True)
        missing["pool_age_hours"] = 0.01
        missing["wallet_flow"]["windows"] = {}
        waiting = assess_token(missing)
        self.assertEqual(waiting["buyer_decision"], "WAIT")
        self.assertFalse(waiting["entry_momentum_confirmed"])

    def test_fast_early_path_still_blocks_excessive_five_minute_blowoff(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = 0.10
        candidate["price_change_5m_pct"] = 95
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("价格波动过热" in item for item in result["objections"]))

    def test_fast_early_gate_rejects_malformed_trade_counts(self):
        malformed = ("not-a-number", True, float("nan"), 1.5, -1)
        for value in malformed:
            with self.subTest(value=repr(value)):
                candidate = strong_candidate(security_checked=True)
                candidate["pool_age_hours"] = 0.10
                candidate["buys_5m"] = value
                result = assess_token(candidate)
                self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
                self.assertEqual(result["trade_action"], "不买")
                self.assertTrue(any("5分钟买入笔数数值无效" in item for item in result["objections"]))

    def test_fast_early_path_does_not_relax_security_or_liquidity_gates(self):
        candidate = strong_candidate(security_checked=False)
        candidate["pool_age_hours"] = 0.10
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("未完成独立合约风险检查" in item for item in result["objections"]))

    def test_radar_labels_zero_to_one_and_one_to_fifteen_minute_stages(self):
        from meme_researcher.decision import classify_radar
        precheck = classify_radar({"pool_age_hours": 0.01})
        fast = classify_radar({"pool_age_hours": 0.10})
        detected = classify_radar({
            "pool_age_hours": 0.01,
            "wallet_flow": strong_candidate()["wallet_flow"],
        })
        self.assertEqual(precheck["radar_stage"], "ULTRA_NEW_PRECHECK")
        self.assertEqual(fast["radar_stage"], "FAST_EARLY")
        self.assertEqual(detected["radar_stage"], "EARLY_ENTRY_SIGNAL")

    def test_buyer_view_recommends_when_safe_and_real_short_momentum_is_rising(self):
        candidate = strong_candidate(security_checked=True)
        result = assess_token(candidate)
        self.assertEqual(result["buyer_decision"], "BUY_READY")
        self.assertEqual(result["buyer_action"], "🟢 现在可考虑介入")
        self.assertTrue(result["entry_momentum_confirmed"])
        self.assertIn("当前独立买家持续买入", result["buyer_action_reason"])

    def test_buyer_view_waits_when_safe_but_turnover_is_not_accelerating(self):
        candidate = strong_candidate(security_checked=True)
        candidate["volume_5m_usd"] = 3600
        candidate["volume_15m_usd"] = 12000
        result = assess_token(candidate)
        self.assertEqual(result["buyer_decision"], "BUY_READY")
        self.assertEqual(result["buyer_action"], "🟢 现在可考虑介入")
        self.assertTrue(result["entry_momentum_confirmed"])
        self.assertFalse(any("成交额占近15分钟" in item for item in result["entry_momentum_blockers"]))

    def test_buyer_ranking_prefers_earliest_wallet_signal_over_stale_score(self):
        slower = strong_candidate(security_checked=True)
        slower["token_address"] = "SlowerMint111"
        slower["research_score"] = 99
        slower["volume_5m_usd"] = 8000
        slower["wallet_flow"]["windows"] = {"5m": slower["wallet_flow"]["windows"]["5m"]}
        slower["wallet_flow"]["rolling_windows"] = {"5m": slower["wallet_flow"]["rolling_windows"]["5m"]}
        faster = strong_candidate(security_checked=True)
        faster["token_address"] = "FasterMint111"
        faster["research_score"] = 40
        faster["volume_5m_usd"] = 10000
        summary = build_decisions([slower, faster])
        self.assertEqual(summary["top_candidates"][0]["token_address"], "FasterMint111")
        self.assertEqual(summary["top_candidates"][0]["early_entry_signal"]["window"], "1分钟")

    def test_early_wallet_signal_without_current_upward_price_stays_wait(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = 0.1
        candidate.pop("price_change_5m_pct", None)
        candidate.pop("price_change_15m_pct", None)
        result = assess_token(candidate)
        self.assertEqual(result["buyer_decision"], "WAIT")
        self.assertFalse(result["entry_momentum_confirmed"])
        self.assertTrue(any("价格尚未明确向上" in item for item in result["entry_momentum_blockers"]))

    def test_buyer_view_never_overrides_security_blockers(self):
        candidate = strong_candidate(security_checked=False)
        result = assess_token(candidate)
        self.assertEqual(result["buyer_decision"], "DO_NOT_BUY")
        self.assertEqual(result["buyer_action"], "🔴 不买")
        # Momentum may be positive, but it never overrides a security blocker.
        self.assertTrue(result["entry_momentum_confirmed"])
        self.assertTrue(any("未完成独立合约风险检查" in item for item in result["objections"]))

    def test_trade_action_is_plain_language_and_never_buy_without_all_strict_gates(self):
        candidate = strong_candidate(security_checked=True)
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "可考虑买入")
        candidate["rugcheck_lp_locked_pct"] = 50
        blocked = assess_token(candidate)
        self.assertEqual(blocked["trade_action"], "不买")
        self.assertIn("LP 锁仓", blocked["trade_action_reason"])

    def test_unavailable_creator_history_blocks_recommendation_and_telegram(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from datetime import datetime, timezone
        from meme_researcher.telegram import send_candidate_alerts

        candidate = strong_candidate(security_checked=True)
        candidate["creator_history_status"] = "history_unavailable"
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("创建者历史不可读" in reason for reason in result["objections"]))

        summary = build_decisions([candidate])
        self.assertEqual(summary["top_candidates"], [])
        self.assertTrue(any("创建者历史不可读" in reason for reason in summary["near_misses"][0]["blockers"]))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            alert = send_candidate_alerts({
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "decision_summary": summary,
            }, Path(folder) / "sent.json")
        self.assertIn(alert["status"], {"no_strict_golden_candidates", "no_candidates"})
        mocked.assert_not_called()

    def test_conflicting_creator_history_blocks_recommendation_and_telegram(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from datetime import datetime, timezone
        from meme_researcher.telegram import send_candidate_alerts

        candidate = strong_candidate(security_checked=True)
        candidate["creator_history_status"] = "history_conflicted"
        candidate["creator_history"] = {"history_conflicted": True}
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("同快照价格冲突" in reason for reason in result["objections"]))

        summary = build_decisions([candidate])
        self.assertEqual(summary["top_candidates"], [])
        self.assertTrue(any("同快照价格冲突" in reason for reason in summary["near_misses"][0]["blockers"]))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            alert = send_candidate_alerts({
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "decision_summary": summary,
            }, Path(folder) / "sent.json")
        self.assertIn(alert["status"], {"no_strict_golden_candidates", "no_candidates"})
        mocked.assert_not_called()

    def test_readable_creator_history_without_hard_block_remains_eligible(self):
        candidate = strong_candidate(security_checked=True)
        candidate["creator_history_status"] = "observed"
        candidate["creator_history"] = {"prior_observed_token_count": 1}
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")

    def test_missing_security_never_gets_buy_action(self):
        result = assess_token(strong_candidate(security_checked=False))
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(result["trade_action_reason"])

    def test_unknown_solana_lp_lock_blocks_recommendation(self):
        candidate = strong_candidate(security_checked=True)
        candidate.pop("rugcheck_lp_locked_pct")
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "NO_RECOMMENDATION")
        self.assertTrue(any("LP 锁仓比例未知" in item for item in result["objections"]))

    def test_low_solana_lp_lock_blocks_recommendation(self):
        candidate = strong_candidate(security_checked=True)
        candidate["rugcheck_lp_locked_pct"] = 72
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "NO_RECOMMENDATION")
        self.assertTrue(any("低于90%严格门槛" in item for item in result["objections"]))

    def test_unknown_evm_lp_lock_coverage_blocks_recommendation(self):
        candidate = strong_candidate(security_checked=True)
        candidate["chain"] = "base"
        candidate["goplus_lp_holder_analysis"] = {"lock_coverage_complete": False, "locked_lp_share_pct": 100}
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "NO_RECOMMENDATION")
        self.assertTrue(any("LP 持有人锁仓覆盖不完整" in item for item in result["objections"]))

    def test_low_evm_lp_lock_share_blocks_recommendation(self):
        candidate = strong_candidate(security_checked=True)
        candidate["chain"] = "bsc"
        candidate["goplus_lp_holder_analysis"] = {"lock_coverage_complete": True, "locked_lp_share_pct": 45}
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "NO_RECOMMENDATION")
        self.assertTrue(any("低于90%严格门槛" in item for item in result["objections"]))

    def test_creator_concentration_blocks_recommendation(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_creator_percent"] = 12
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "NO_RECOMMENDATION")
        self.assertTrue(any("创建者持仓达到" in item for item in result["objections"]))

    def test_top10_holder_concentration_blocks_recommendation(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_top10_holder_percent"] = 65
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "NO_RECOMMENDATION")
        self.assertTrue(any("前10持有人合计达到" in item for item in result["objections"]))

    def test_ave_explicit_high_risk_flag_blocks_strong_candidate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_risk_flags"] = ["AVE 明确标记为高风险：high"]
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("明确标记为高风险" in item for item in result["objections"]))

    def test_ave_numeric_risk_score_80_percent_blocks_strong_candidate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["risk_flags"] = [
            "AVE 数值风险评分达到本项目高风险拦截线：80.0/100（阈值 70.0/100）"
        ]
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("安全硬拦截" in item and "高风险拦截线" in item for item in result["objections"]))

    def test_closed_or_unknown_evm_source_blocks_strong_candidate(self):
        for value in (False, None):
            candidate = strong_candidate(security_checked=True)
            candidate["chain"] = "base"
            candidate["contract_source_verified"] = value
            result = assess_token(candidate)
            self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
            self.assertTrue(any("合约源码" in item for item in result["objections"]))
    def test_string_false_security_flags_do_not_pass_audit_gate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_risk_checked"] = "false"
        candidate["ave_security_complete"] = "true"
        result = assess_token(candidate)
        self.assertFalse(result["security_checked"])
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("未完成独立合约风险检查" in item for item in result["objections"]))

    def test_string_false_security_completeness_does_not_pass_audit_gate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_security_complete"] = "false"
        result = assess_token(candidate)
        self.assertTrue(result["security_checked"])
        self.assertFalse(result["security_complete"])
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("关键权限/持仓字段未知" in item for item in result["objections"]))

    def test_zero_security_flags_do_not_pass_audit_gate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_risk_checked"] = 0
        candidate["ave_security_complete"] = 0
        result = assess_token(candidate)
        self.assertFalse(result["security_checked"])
        self.assertFalse(result["security_complete"])
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

    def test_contract_risk_unknown_blocks_strong_candidate(self):
        result = assess_token(strong_candidate(security_checked=False))
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertFalse(result["security_checked"])
        self.assertTrue(any("未完成独立合约风险检查" in x for x in result["objections"]))

    def test_verified_clean_contract_can_pass_market_gates(self):
        result = assess_token(strong_candidate(security_checked=True))
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(result["security_checked"])

    def test_stale_security_report_blocks_strong_candidate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["security_checked_at"] = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertFalse(result["security_fresh"])
        self.assertTrue(any("超过15分钟" in item for item in result["objections"]))

    def test_missing_security_timestamp_blocks_strong_candidate(self):
        candidate = strong_candidate(security_checked=True)
        candidate.pop("security_checked_at")
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertFalse(result["security_fresh"])

    def test_future_security_timestamp_is_rejected(self):
        candidate = strong_candidate(security_checked=True)
        candidate["security_checked_at"] = (datetime.now(timezone.utc) + timedelta(minutes=3)).isoformat()
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertFalse(result["security_fresh"])

    def test_partial_contract_audit_blocks_strong_candidate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_security_complete"] = False
        candidate["ave_security_missing_fields"] = ["token_holders_rank"]
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertFalse(result["security_complete"])
        self.assertTrue(any("关键权限/持仓字段未知" in x for x in result["objections"]))

    def test_gmgn_honeypot_warning_blocks_even_with_complete_ave(self):
        candidate = strong_candidate(security_checked=True)
        candidate["chain"] = "base"
        candidate["gmgn_is_honeypot"] = "true"
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("GMGN 检测到 Honeypot" in x for x in result["objections"]))

    def test_honeypot_is_hard_blocked_even_when_other_security_report_is_complete(self):
        candidate = strong_candidate(security_checked=True)
        candidate["honeypot_is_result"] = {"is_honeypot": True}
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("安全硬拦截" in item and "Honeypot" in item for item in result["objections"]))

    def test_critical_goplus_permissions_are_hard_blocked(self):
        candidate = strong_candidate(security_checked=True)
        candidate["ave_permissions"] = {"cannot_sell_all": "1"}
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("无法全部卖出" in item for item in result["objections"]))

    def test_solana_active_mint_authority_is_hard_blocked(self):
        candidate = strong_candidate(security_checked=True)
        candidate["rugcheck_mint_authority"] = "CreatorMintAuthority"
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("Mint Authority 仍存在" in item for item in result["objections"]))

    def test_generic_low_liquidity_warning_is_not_misclassified_as_rug(self):
        candidate = strong_candidate(security_checked=True)
        candidate["risk_flags"] = ["RugCheck 警告：Low Liquidity"]
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")

    def test_evm_unverified_source_is_a_hard_block(self):
        candidate = strong_candidate(security_checked=True)
        candidate["chain"] = "base"
        candidate["contract_source_verified"] = False
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("源码未开源/未验证" in item for item in result["objections"]))

    def test_evm_unknown_source_status_is_a_hard_block(self):
        candidate = strong_candidate(security_checked=True)
        candidate["chain"] = "ethereum"
        candidate.pop("contract_source_verified", None)
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("源码验证状态未知" in item for item in result["objections"]))

    def test_unreviewed_evm_proxy_is_hard_blocked_even_when_source_is_verified(self):
        candidate = strong_candidate(security_checked=True)
        candidate["chain"] = "base"
        candidate["contract_source_verified"] = True
        candidate["evm_proxy_detected"] = True
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("代理实现与管理员权限" in item for item in result["objections"]))

    def test_evm_verified_open_source_can_continue_to_other_gates(self):
        candidate = strong_candidate(security_checked=True)
        candidate["chain"] = "bsc"
        candidate["contract_source_verified"] = True
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")

    def test_gmgn_false_string_is_not_treated_as_honeypot(self):
        candidate = strong_candidate(security_checked=True)
        candidate["chain"] = "base"
        candidate["contract_source_verified"] = True
        candidate["gmgn_is_honeypot"] = "false"
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")

    def test_high_gmgn_rug_ratio_blocks_candidate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["gmgn_rug_ratio"] = 0.45
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("Rug 风险比例偏高" in x for x in result["objections"]))

    def test_early_buyer_sell_pressure_is_a_candidate_blocker(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"] = {
            "wallet_behavior": {
                "early_buyer_later_sells": [
                    {"early_buy_token_amount": 100, "later_sell_token_amount": 35},
                ],
                "creator_sell_status": "unknown_no_creator_wallet",
            },
            "windows": {"5m": {"buy_token_amount": 100, "sell_token_amount": 20,
                                "independent_buyers": 5, "independent_sellers": 2}},
            "rapid_liquidity_drop": False,
        }
        result = assess_token(candidate)
        self.assertEqual(result["wallet_risk"]["level"], "ELEVATED")
        self.assertEqual(result["wallet_risk"]["early_buyer_sell_ratio_pct"], 35)
        self.assertTrue(any("早期买家出现后续卖出" in item for item in result["objections"]))

    def test_creator_sell_and_rapid_liquidity_drop_raise_high_wallet_risk(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"] = {
            "wallet_behavior": {
                "early_buyer_later_sells": [],
                "creator_sell_status": "observed",
                "creator_sell_token_amount": 12.5,
            },
            "windows": {"5m": {"buy_token_amount": 100, "sell_token_amount": 150,
                                "independent_buyers": 3, "independent_sellers": 4}},
            "rapid_liquidity_drop": True,
        }
        result = assess_token(candidate)
        self.assertEqual(result["wallet_risk"]["level"], "HIGH")
        self.assertTrue(result["wallet_risk"]["net_sell_pressure_5m"])
        self.assertTrue(result["wallet_risk"]["rapid_liquidity_drop"])
        self.assertTrue(any("创建者地址卖出" in item for item in result["objections"]))
        self.assertTrue(any("流动性快速下降" in item for item in result["objections"]))
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

    def test_creator_funded_early_buyers_who_sell_raise_elevated_risk(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"] = {
            "wallet_behavior": {
                "early_buyer_later_sells": [],
                "creator_sell_status": "no_creator_sell_in_observed_feed",
                "creator_funded_early_buyers_that_sold": ["A", "B"],
                "shared_funder_early_seller_clusters": {"CREATOR": ["A", "B"]},
            },
            "windows": {"5m": {"buy_token_amount": 100, "sell_token_amount": 10,
                                "independent_buyers": 5, "independent_sellers": 1}},
            "rapid_liquidity_drop": False,
        }
        result = assess_token(candidate)
        self.assertEqual(result["wallet_risk"]["level"], "ELEVATED")
        self.assertEqual(result["wallet_risk"]["creator_funded_early_buyers_that_sold"], 2)
        self.assertIn("CREATOR", result["wallet_risk"]["shared_funder_early_seller_clusters"])
        self.assertTrue(any("创建者直接注资的早期买家" in item for item in result["objections"]))
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

    def test_missing_wallet_evidence_does_not_create_false_risk(self):
        result = assess_token(strong_candidate(security_checked=True))
        self.assertEqual(result["wallet_risk"]["level"], "LOW")
        self.assertFalse(result["wallet_risk"]["signals"])
        self.assertIsNone(result["wallet_risk"]["early_buyer_sell_ratio_pct"])

    def test_repeated_creator_rug_history_blocks_candidate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["creator_history_hard_block"] = True
        candidate["creator_history_block_reason"] = "创建者历史硬拦截：3个历史代币中有2个出现至少80%观察回撤"
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "NO_RECOMMENDATION")
        self.assertTrue(any("创建者历史硬拦截" in item for item in result["objections"]))
        summary = build_decisions([candidate])
        self.assertEqual(summary["shortlist_count"], 0)

    def test_unverified_candidate_never_enters_recommendation_shortlist(self):
        summary = build_decisions([strong_candidate(security_checked=False)])
        self.assertEqual(summary["status"], "NO_RECOMMENDATION")
        self.assertEqual(summary["shortlist_count"], 0)
        self.assertEqual(summary["top_candidates"], [])
        self.assertEqual(summary["diagnostics"]["security_not_checked_count"], 1)
        self.assertEqual(len(summary["near_misses"]), 1)
        self.assertTrue(summary["near_misses"][0]["diagnostic_only"])
        self.assertTrue(summary["near_misses"][0]["blockers"])
        self.assertEqual(summary["diagnostics"]["short_window_positive_count"], 1)
        self.assertTrue(summary["diagnostics"]["top_blockers"])


    def test_wallet_only_blockers_appear_in_near_miss_and_top_diagnostics(self):
        candidate = strong_candidate(security_checked=True)
        candidate.pop("wallet_flow")
        summary = build_decisions([candidate])
        self.assertEqual(summary["shortlist_count"], 0)
        self.assertEqual(summary["top_candidates"], [])
        wallet_reasons = summary["near_misses"][0]["blockers"]
        self.assertTrue(any("独立钱包成交尚未核验" in reason for reason in wallet_reasons))
        top_reasons = [item["reason"] for item in summary["diagnostics"]["top_blockers"]]
        self.assertTrue(any("独立钱包成交尚未核验" in reason for reason in top_reasons))
        self.assertFalse(any("合约安全尚未验证" in reason for reason in wallet_reasons))


    def test_non_finite_market_values_cannot_inflate_recommendation_score(self):
        candidate = strong_candidate(security_checked=True)
        candidate["liquidity_usd"] = float("nan")
        candidate["volume_24h_usd"] = float("inf")
        candidate["price_change_24h_pct"] = float("nan")
        candidate["ave_honeypot"] = float("nan")
        result = assess_token(candidate)
        self.assertTrue(0 <= result["gem_score"] <= 100)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

    def test_synchronized_price_and_liquidity_collapse_is_hard_blocked(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"] = {
            "status": "observed",
            "rapid_liquidity_drop": False,
            "risk_timeline": {
                "coincidence_checks": [{
                    "drop_event_type": "price_drop",
                    "nearby_events": [
                        {"event_type": "price_drop", "seconds_from_drop": 0},
                        {"event_type": "liquidity_drop", "seconds_from_drop": 120},
                    ],
                }],
            },
        }
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "NO_RECOMMENDATION")
        self.assertTrue(any("联合崩跌硬拦截" in item for item in result["objections"]))
        self.assertTrue(result["wallet_risk"]["synchronized_price_liquidity_collapse"])

    def test_price_drop_without_liquidity_drop_is_not_called_a_rug(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"] = {
            "status": "observed",
            "rapid_liquidity_drop": False,
            "risk_timeline": {
                "coincidence_checks": [{
                    "drop_event_type": "price_drop",
                    "nearby_events": [
                        {"event_type": "price_drop", "seconds_from_drop": 0},
                    ],
                }],
            },
        }
        result = assess_token(candidate)
        self.assertFalse(result["wallet_risk"]["synchronized_price_liquidity_collapse"])
        self.assertFalse(any("联合崩跌硬拦截" in item for item in result["objections"]))

    def test_15m_crash_blocks_even_when_5m_signal_is_positive(self):
        candidate = strong_candidate(security_checked=True)
        candidate["price_change_5m_pct"] = 8
        candidate["price_change_15m_pct"] = -62
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("15分钟价格下跌62.0%" in item for item in result["objections"]))
        summary = build_decisions([candidate])
        self.assertEqual(summary["shortlist_count"], 0)
        self.assertEqual(summary["status"], "NO_RECOMMENDATION")

    def test_5m_crash_cannot_be_hidden_by_positive_15m_signal(self):
        candidate = strong_candidate(security_checked=True)
        candidate["price_change_5m_pct"] = -42
        candidate["price_change_15m_pct"] = 6
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("5分钟价格下跌42.0%" in item for item in result["objections"]))

    def test_24h_rugged_price_drop_is_hard_blocked(self):
        candidate = strong_candidate(security_checked=True)
        candidate["price_change_24h_pct"] = -91
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("24小时价格下跌91.0%" in item for item in result["objections"]))


    def test_nan_pool_age_cannot_pass_as_a_valid_early_pool(self):
        candidate = strong_candidate(security_checked=True)
        candidate["pool_age_hours"] = float("nan")
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("交易池年龄数值无效" in item for item in result["objections"]))

    def test_malformed_price_change_is_not_coerced_to_zero(self):
        candidate = strong_candidate(security_checked=True)
        candidate["price_change_5m_pct"] = "not-a-number"
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("5分钟价格变化不是有效有限数值" in item for item in result["objections"]))

    def test_negative_short_window_counts_are_hard_blocked(self):
        candidate = strong_candidate(security_checked=True)
        candidate["buyers_5m"] = -4
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("5分钟独立买家数数值无效或为负数" in item for item in result["objections"]))

    def test_boolean_liquidity_is_not_accepted_as_numeric_evidence(self):
        candidate = strong_candidate(security_checked=True)
        candidate["liquidity_usd"] = True
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("流动性数值无效或为负数" in item for item in result["objections"]))

    def test_out_of_range_gmgn_ratio_is_not_treated_as_clean(self):
        candidate = strong_candidate(security_checked=True)
        candidate["gmgn_rug_ratio"] = 1.7
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("GMGN Rug风险比例超出有效范围" in item for item in result["objections"]))


if __name__ == "__main__":
    unittest.main()
