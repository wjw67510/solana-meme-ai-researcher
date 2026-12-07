import unittest
from datetime import datetime, timezone, timedelta

from meme_researcher.decision import assess_token, build_decisions


def observed_wallet_flow():
    return {
        "status": "observed",
        "observation_coverage": {
            "source_rows_received": 7,
            "invalid_source_rows_rejected": 0,
            "valid_swap_rows_before_dedup": 7,
            "unique_swap_rows_counted": 7,
            "duplicate_swap_events_removed": 0,
            "conflicting_swap_rows_rejected": 0,
            "conflicting_swap_event_ids": 0,
            "valid_rows_without_stable_event_id_retained": 0,
        },
        "flow_quality": {"evidence_complete": True},
        "liquidity_observations": [
            {"timestamp": 1000, "liquidity_usd": 50000},
            {"timestamp": 1100, "liquidity_usd": 50000},
        ],
        "windows": {
            "5m": {
                "transactions": 7,
                "buy_transactions": 5,
                "sell_transactions": 2,
                "independent_buyers": 5,
                "independent_sellers": 2,
                "wallets": ["buyer-1", "buyer-2", "buyer-3", "buyer-4", "buyer-5", "seller-1", "seller-2"],
                "net_buy_token_amount": 125,
                "buy_sell_amount_ratio": 1.8,
                "buy_token_amount": 281.25,
                "sell_token_amount": 156.25,
                "repeat_buyers": 0,
                "repeat_buy_transactions": 0,
                "repeat_buyer_rate_pct": 0,
                "token_amount_concentration": {"top1_share_pct": 20},
            },
        },
    }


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
        "research_score": 80,
        "wallet_flow": observed_wallet_flow(),
    }


class StrictGoldenGateTests(unittest.TestCase):

    def test_trade_action_is_plain_language_and_never_buy_without_all_strict_gates(self):
        candidate = strong_candidate(security_checked=True)
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "可考虑买入")
        candidate["rugcheck_lp_locked_pct"] = 50
        blocked = assess_token(candidate)
        self.assertEqual(blocked["trade_action"], "不买")
        self.assertIn("LP 锁仓", blocked["trade_action_reason"])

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

    def test_missing_wallet_evidence_does_not_create_false_risk_but_blocks_strong(self):
        candidate = strong_candidate(security_checked=True)
        candidate.pop("wallet_flow")
        result = assess_token(candidate)
        self.assertEqual(result["wallet_risk"]["level"], "LOW")
        self.assertFalse(result["wallet_risk"]["signals"])
        self.assertIsNone(result["wallet_risk"]["early_buyer_sell_ratio_pct"])
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(result["decision"], "SHORTLIST")
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("深度池内成交钱包流未通过" in item for item in result["objections"]))

    def test_observed_consistent_wallet_flow_is_required_for_strong(self):
        result = assess_token(strong_candidate(security_checked=True))
        self.assertTrue(result["wallet_flow_confirmation"]["passed"])
        self.assertEqual(result["wallet_flow_confirmation"]["status"], "observed_consistent")
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")

    def test_rate_limited_wallet_flow_cannot_pass_strong_gate(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"] = {"status": "rate_limited"}
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(result["decision"], "SHORTLIST")
        self.assertEqual(result["trade_action"], "不买")

    def test_wallet_flow_count_or_coverage_conflict_blocks_strong(self):
        candidate = strong_candidate(security_checked=True)
        five = candidate["wallet_flow"]["windows"]["5m"]
        five["transactions"] = 8
        five["buy_transactions"] = 6
        five["independent_buyers"] = 5
        coverage = candidate["wallet_flow"]["observation_coverage"]
        coverage["source_rows_received"] = 8
        coverage["valid_swap_rows_before_dedup"] = 8
        coverage["unique_swap_rows_counted"] = 8
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

    def test_wallet_flow_deduplication_count_must_balance(self):
        import copy
        for source_rows, valid_rows, unique_rows in ((6, 7, 7), (7, 6, 7), (7, 7, 6)):
            with self.subTest(source_rows=source_rows, valid_rows=valid_rows, unique_rows=unique_rows):
                candidate = strong_candidate(security_checked=True)
                coverage = candidate["wallet_flow"]["observation_coverage"]
                coverage["source_rows_received"] = source_rows
                coverage["valid_swap_rows_before_dedup"] = valid_rows
                coverage["unique_swap_rows_counted"] = unique_rows
                coverage["duplicate_swap_events_removed"] = 0
                rejected = assess_token(candidate)
                self.assertFalse(rejected["wallet_flow_confirmation"]["passed"])
                self.assertEqual(rejected["gem_grade"], "WATCH")
                self.assertEqual(build_decisions([candidate])["shortlist_count"], 0)

        for key, invalid in (("source_rows_received", None), ("valid_swap_rows_before_dedup", True),
                             ("unique_swap_rows_counted", float("inf"))):
            with self.subTest(key=key, invalid=invalid):
                candidate = strong_candidate(security_checked=True)
                candidate["wallet_flow"]["observation_coverage"][key] = invalid
                rejected = assess_token(candidate)
                self.assertFalse(rejected["wallet_flow_confirmation"]["passed"])
                self.assertEqual(rejected["gem_grade"], "WATCH")
                self.assertEqual(build_decisions([candidate])["shortlist_count"], 0)

        candidate = strong_candidate(security_checked=True)
        coverage = candidate["wallet_flow"]["observation_coverage"]
        coverage["source_rows_received"] = 7
        coverage["valid_swap_rows_before_dedup"] = 7
        coverage["unique_swap_rows_counted"] = 7
        coverage["duplicate_swap_events_removed"] = 0
        accepted = assess_token(candidate)
        self.assertTrue(accepted["wallet_flow_confirmation"]["passed"])
        self.assertEqual(accepted["gem_grade"], "STRONG_WATCH")

    def test_malformed_source_rows_block_strict_wallet_confirmation(self):
        for invalid_count in (1, True, None):
            candidate = strong_candidate(security_checked=True)
            candidate["wallet_flow"]["observation_coverage"]["invalid_source_rows_rejected"] = invalid_count
            result = assess_token(candidate)
            self.assertFalse(result["wallet_flow_confirmation"]["passed"])
            self.assertEqual(result["gem_grade"], "WATCH")
            self.assertEqual(build_decisions([candidate])["shortlist_count"], 0)

    def test_unkeyed_swap_rows_cannot_confirm_strong_wallet_flow(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"]["observation_coverage"]["valid_rows_without_stable_event_id_retained"] = 1
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(build_decisions([candidate])["shortlist_count"], 0)

    def test_wallet_flow_extra_buy_without_repeat_buyer_is_rejected(self):
        candidate = strong_candidate(security_checked=True)
        five = candidate["wallet_flow"]["windows"]["5m"]
        five["buy_transactions"] = 6
        five["transactions"] = 8
        five["repeat_buy_transactions"] = 1
        five["repeat_buyers"] = 0
        five["repeat_buyer_rate_pct"] = 0
        coverage = candidate["wallet_flow"]["observation_coverage"]
        coverage["source_rows_received"] = 8
        coverage["valid_swap_rows_before_dedup"] = 8
        coverage["unique_swap_rows_counted"] = 8
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(build_decisions([candidate])["shortlist_count"], 0)

    def test_wallet_flow_raw_amounts_must_match_derived_net_and_ratio(self):
        candidate = strong_candidate(security_checked=True)
        five = candidate["wallet_flow"]["windows"]["5m"]
        five["buy_token_amount"] = 100
        five["sell_token_amount"] = 150
        five["net_buy_token_amount"] = 125
        five["buy_sell_amount_ratio"] = 1.8
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(build_decisions([candidate])["shortlist_count"], 0)

        valid = strong_candidate(security_checked=True)
        valid_result = assess_token(valid)
        self.assertTrue(valid_result["wallet_flow_confirmation"]["passed"])

    def test_wallet_flow_negative_net_buy_alone_blocks_strong(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"]["windows"]["5m"]["net_buy_token_amount"] = -125
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(build_decisions([candidate])["shortlist_count"], 0)

    def test_wallet_flow_low_buy_sell_ratio_alone_blocks_strong(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"]["windows"]["5m"]["buy_sell_amount_ratio"] = 0.8
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(build_decisions([candidate])["shortlist_count"], 0)

    def test_wallet_flow_sell_pressure_blocks_strong(self):
        candidate = strong_candidate(security_checked=True)
        five = candidate["wallet_flow"]["windows"]["5m"]
        five["net_buy_token_amount"] = -125
        five["buy_sell_amount_ratio"] = 0.8
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

    def test_wallet_flow_repeat_metrics_must_match_buy_counts(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"]["windows"]["5m"]["repeat_buyer_rate_pct"] = 12
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

    def test_wallet_flow_top1_share_must_be_possible_for_buyer_count(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"]["windows"]["5m"]["token_amount_concentration"]["top1_share_pct"] = 10
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

    def test_wallet_flow_concentration_blocks_strong(self):
        candidate = strong_candidate(security_checked=True)
        candidate["wallet_flow"]["windows"]["5m"]["token_amount_concentration"]["top1_share_pct"] = 65
        result = assess_token(candidate)
        self.assertFalse(result["wallet_flow_confirmation"]["passed"])
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")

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


    def test_missing_net_buy_amount_fails_closed_without_raising(self):
        from meme_researcher.decision import _wallet_flow_confirmation

        flow = observed_wallet_flow()
        flow["windows"]["5m"]["net_buy_token_amount"] = None

        result = _wallet_flow_confirmation(flow)

        self.assertFalse(result["passed"])
        self.assertEqual(result["status"], "missing_or_incomplete")


if __name__ == "__main__":
    unittest.main()