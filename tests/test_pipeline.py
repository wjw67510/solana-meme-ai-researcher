import unittest
from datetime import datetime, timezone, timedelta

from meme_researcher.pipeline import analyze_pair, render_markdown

class PipelineTests(unittest.TestCase):
    def test_security_targets_prioritize_real_early_entry_window(self):
        from meme_researcher.pipeline import select_security_targets
        old_high_volume = {
            "chain": "solana", "token_address": "OLD",
             "pair_address": "POOL",
            "pool_created_at_unix": 2000000000 - 48 * 3600, "research_score": 99,
            "liquidity_usd": 900000, "volume_24h_usd": 9000000,
        }
        early_lower_volume = {
            "chain": "solana", "token_address": "EARLY",
             "pair_address": "POOL",
            "pool_created_at_unix": 2000000000 - 1.2 * 3600, "research_score": 20,
            "liquidity_usd": 30000, "volume_24h_usd": 15000,
        }
        very_new = {
            "chain": "solana", "token_address": "TOO_NEW",
             "pair_address": "POOL",
            "pool_created_at_unix": 2000000000 - 0.05 * 3600, "research_score": 80,
            "liquidity_usd": 200000, "volume_24h_usd": 500000,
        }
        selected = select_security_targets([old_high_volume, very_new, early_lower_volume], now_ts=2000000000)
        self.assertEqual([row["token_address"] for row in selected], ["EARLY", "TOO_NEW", "OLD"])

    def test_security_target_age_boundaries_and_invalid_ages(self):
        from meme_researcher.pipeline import select_security_targets
        ages = [
            ("AGE_025", 0.25), ("AGE_2", 2), ("AGE_015", 0.15),
            ("AGE_6", 6), ("AGE_0", 0), ("AGE_6_PLUS", 6.01),
            ("AGE_UNKNOWN", None), ("AGE_NEGATIVE", -0.1),
            ("AGE_NAN", float("nan")),
        ]
        now_ts = 2000000000
        rows = [{"chain": "solana", "token_address": name,
                  "pair_address": "POOL",
            "pool_created_at_unix": (now_ts - age * 3600) if age is not None else None,
                 "research_score": 1, "liquidity_usd": 1, "volume_24h_usd": 1}
                for name, age in ages]
        selected = select_security_targets(rows, per_chain_limit=20, now_ts=now_ts)
        order = [row["token_address"] for row in selected]
        self.assertEqual(order[:5], ["AGE_025", "AGE_2", "AGE_015", "AGE_0", "AGE_6"])
        self.assertEqual(set(order[5:]), {"AGE_6_PLUS", "AGE_UNKNOWN", "AGE_NEGATIVE", "AGE_NAN"})

    def test_security_target_ties_use_research_score_then_liquidity_then_volume(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "solana", "token_address": "LOW_SCORE",  "pair_address": "POOL",
            "pool_created_at_unix": 2000000000 - 3600,
             "research_score": 1, "liquidity_usd": 999, "volume_24h_usd": 999},
            {"chain": "solana", "token_address": "HIGH_SCORE",  "pair_address": "POOL",
            "pool_created_at_unix": 2000000000 - 3600,
             "research_score": 2, "liquidity_usd": 1, "volume_24h_usd": 1},
            {"chain": "solana", "token_address": "HIGH_LIQ",  "pair_address": "POOL",
            "pool_created_at_unix": 2000000000 - 3600,
             "research_score": 2, "liquidity_usd": 3, "volume_24h_usd": 1},
            {"chain": "solana", "token_address": "HIGH_VOL",  "pair_address": "POOL",
            "pool_created_at_unix": 2000000000 - 3600,
             "research_score": 2, "liquidity_usd": 3, "volume_24h_usd": 4},
        ]
        selected = select_security_targets(rows, per_chain_limit=10, now_ts=2000000000)
        self.assertEqual([row["token_address"] for row in selected],
                         ["HIGH_VOL", "HIGH_LIQ", "HIGH_SCORE", "LOW_SCORE"])

    def test_security_target_selection_ignores_unsupported_chains_and_missing_addresses(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "ethereum", "token_address": "ETH", "pool_age_hours": 1},
            {"chain": "base", "token_address": "BASE", "pool_age_hours": 1},
            {"chain": "arbitrum", "token_address": "OTHER", "pool_age_hours": 1},
            {"chain": "solana", "token_address": "", "pool_age_hours": 1},
        ]
        selected = select_security_targets(rows, per_chain_limit=10)
        self.assertEqual({row["token_address"] for row in selected}, {"ETH", "BASE"})

    def test_gecko_pool_age_is_not_borrowed_from_a_different_pool_of_same_token(self):
        from meme_researcher.pipeline import merge_gecko_market_fields
        existing = {
            "chain": "base", "token_address": "0x" + "1" * 40,
            "pair_address": "0x" + "2" * 40, "pool_age_hours": None,
             "pair_address": "POOL",
            "pool_created_at_unix": None, "sources": ["DexScreener"],
        }
        gecko = {
            "chain": "base", "token_address": "0x" + "1" * 40,
            "pair_address": "0x" + "3" * 40, "pool_age_hours": 0.5,
             "pair_address": "POOL",
            "pool_created_at_unix": 1790000000, "buyers_5m": 20, "sells_5m": 1,
        }
        merged = merge_gecko_market_fields(existing, gecko)
        self.assertIsNone(merged["pool_age_hours"])
        self.assertIsNone(merged["pool_created_at_unix"])
        self.assertEqual(merged["gecko_pool_match_status"], "different_pool_not_merged")
        self.assertNotIn("buyers_5m", merged)
        self.assertNotIn("sells_5m", merged)
        self.assertNotIn("gecko_new_pool", merged)

    def test_gecko_pool_age_merges_when_pair_identity_matches(self):
        from meme_researcher.pipeline import merge_gecko_market_fields
        pair = "0x" + "2" * 40
        existing = {"chain": "base", "token_address": "0x" + "1" * 40,
                    "pair_address": pair, "pool_age_hours": None,
                     "pair_address": "POOL",
            "pool_created_at_unix": None, "sources": ["DexScreener"]}
        gecko = {"chain": "base", "token_address": "0x" + "1" * 40,
                 "pair_address": pair.upper(), "pool_age_hours": 0.5,
                  "pair_address": "POOL",
            "pool_created_at_unix": 1790000000, "buyers_5m": 8, "sells_5m": 2}
        merged = merge_gecko_market_fields(existing, gecko)
        self.assertEqual(merged["pool_age_hours"], 0.5)
        self.assertEqual(merged["pool_created_at_unix"], 1790000000)
        self.assertEqual(merged["buyers_5m"], 8)
        self.assertEqual(merged["sells_5m"], 2)
        self.assertEqual(merged["gecko_pool_match_status"], "matched")

    def test_security_priority_uses_exact_creation_time_not_rounded_age(self):
        from meme_researcher.pipeline import select_security_targets
        now_ts = 2000000000
        rows = [
            {"chain": "solana", "token_address": "IN_WINDOW",
              "pair_address": "POOL",
            "pool_created_at_unix": now_ts - 2 * 3600, "research_score": 1},
            {"chain": "solana", "token_address": "JUST_OUTSIDE",
              "pair_address": "POOL",
            "pool_created_at_unix": now_ts - (2 * 3600 + 1), "research_score": 999},
            {"chain": "solana", "token_address": "FUTURE",
              "pair_address": "POOL",
            "pool_created_at_unix": now_ts + 60, "research_score": 9999},
            {"chain": "solana", "token_address": "NO_TIMESTAMP",
             "pool_age_hours": 0.5, "research_score": 99999},
        ]
        selected = select_security_targets(rows, per_chain_limit=10, now_ts=now_ts)
        order = [row["token_address"] for row in selected]
        self.assertEqual(order[:2], ["IN_WINDOW", "JUST_OUTSIDE"])
        self.assertEqual(set(order[2:]), {"FUTURE", "NO_TIMESTAMP"})

    def test_old_candidate_does_not_displace_current_early_pools_as_clock_advances(self):
        from meme_researcher.pipeline import select_security_targets
        start = 2000000000
        rows = [
            {"chain": "solana", "token_address": "A",  "pair_address": "POOL",
            "pool_created_at_unix": start - 2 * 3600, "research_score": 999},
            *[
                {"chain": "solana", "token_address": f"EARLY_{i}",
                  "pair_address": "POOL",
            "pool_created_at_unix": start - (1.5 * 3600) - i}
                for i in range(5)
            ],
        ]
        before = select_security_targets(rows, per_chain_limit=5, now_ts=start)
        after = select_security_targets(rows, per_chain_limit=5, now_ts=start + 120)
        self.assertIn("A", [row["token_address"] for row in before])
        self.assertNotIn("A", [row["token_address"] for row in after])
        self.assertEqual(len(after), 5)

    def test_missing_pool_address_does_not_receive_early_age_priority(self):
        from meme_researcher.pipeline import select_security_targets
        now_ts = 2000000000
        rows = [
            {"chain": "solana", "token_address": "NO_POOL_ID",
             "pool_created_at_unix": now_ts - 0.5 * 3600, "research_score": 9999,
             "liquidity_usd": 999999, "volume_24h_usd": 999999},
            {"chain": "solana", "token_address": "VERIFIED_POOL",
             "pair_address": "POOL-VERIFIED",
             "pool_created_at_unix": now_ts - 1.5 * 3600, "research_score": 10,
             "liquidity_usd": 10000, "volume_24h_usd": 10000},
            {"chain": "solana", "token_address": "OLDER_VERIFIED_POOL",
             "pair_address": "POOL-OLDER",
             "pool_created_at_unix": now_ts - 10 * 3600, "research_score": 500,
             "liquidity_usd": 100000, "volume_24h_usd": 100000},
        ]
        selected = select_security_targets(rows, per_chain_limit=1, now_ts=now_ts)
        self.assertEqual([row["token_address"] for row in selected], ["VERIFIED_POOL"])

    def test_security_target_budget_remains_five_per_chain(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "solana", "token_address": f"S{i}", "pool_age_hours": 1,
             "research_score": i, "liquidity_usd": 30000, "volume_24h_usd": 15000}
            for i in range(9)
        ] + [
            {"chain": "bsc", "token_address": f"B{i}", "pool_age_hours": 1,
             "research_score": i, "liquidity_usd": 30000, "volume_24h_usd": 15000}
            for i in range(7)
        ]
        selected = select_security_targets(rows, per_chain_limit=5, now_ts=2000000000)
        self.assertEqual(sum(row["chain"] == "solana" for row in selected), 5)
        self.assertEqual(sum(row["chain"] == "bsc" for row in selected), 5)

    def test_boolean_market_fields_are_not_accepted_as_numeric_evidence(self):
        result = analyze_pair({
            "baseToken": {"address": "MINT", "name": "Bool", "symbol": "BOOL"},
            "liquidity": {"usd": True},
            "volume": {"h24": True},
            "txns": {"h1": {"buys": True, "sells": False},
                     "h24": {"buys": True, "sells": False}},
            "priceChange": {"h1": True, "h24": False},
            "fdv": True,
            "pairCreatedAt": True,
            "priceUsd": True,
        })
        self.assertIsNone(result["liquidity_usd"])
        self.assertIsNone(result["volume_24h_usd"])
        self.assertIsNone(result["buys_1h"])
        self.assertIsNone(result["sells_1h"])
        self.assertIsNone(result["buys_24h"])
        self.assertIsNone(result["sells_24h"])
        self.assertIsNone(result["price_change_1h_pct"])
        self.assertIsNone(result["price_change_24h_pct"])
        self.assertIsNone(result["fdv_usd"])
        self.assertIsNone(result["pool_created_at_unix"])
        self.assertIsNone(result["pool_age_hours"])
        self.assertIsNone(result["price_usd"])

    def test_boolean_liquidity_cannot_create_false_drain_observation(self):
        from meme_researcher.pipeline import _append_liquidity_observation
        observations = []
        self.assertFalse(_append_liquidity_observation(observations, True, 123.0))
        self.assertFalse(_append_liquidity_observation(observations, False, 124.0))
        self.assertEqual(observations, [])




    def test_provider_boolean_parser_rejects_false_strings_and_non_one_numbers(self):
        from meme_researcher.pipeline import _provider_bool
        for value in (None, False, 0, 2, float("nan"), "false", "0", "no", "", "unknown"):
            self.assertFalse(_provider_bool(value), repr(value))
        for value in (True, 1, 1.0, "true", "TRUE", "1", "yes", "y"):
            self.assertTrue(_provider_bool(value), repr(value))

    def test_launch_metadata_preserves_creator_and_multiple_source_attribution(self):
        from meme_researcher.pipeline import merge_launch_metadata
        candidate = {"chain": "solana", "token_address": "MINT",
                     "launchpad": "Raydium LaunchLab", "sources": ["DexScreener"]}
        launch = {"launchpad": "LetsBonk", "launchpad_created_at": 1790000000,
                  "creator_address": "CREATOR", "launch_wallet": "LAUNCH_WALLET",
                  "launch_signature": "SIGNATURE", "launch_slot": 12345,
                  "launch_protocol": "LetsBonk"}
        merged = merge_launch_metadata(candidate, launch)
        self.assertEqual(merged["creator_address"], "CREATOR")
        self.assertEqual(merged["launch_wallet"], "LAUNCH_WALLET")
        self.assertEqual(merged["launch_signature"], "SIGNATURE")
        self.assertEqual(merged["launch_slot"], 12345)
        self.assertEqual(merged["launchpad"], "Raydium LaunchLab")
        self.assertEqual(set(merged["launchpads"]), {"Raydium LaunchLab", "LetsBonk"})
        self.assertEqual(set(merged["sources"]), {"DexScreener", "LetsBonk"})

    def test_missing_launch_provenance_is_not_fabricated(self):
        from meme_researcher.pipeline import merge_launch_metadata
        merged = merge_launch_metadata({"sources": ["DexScreener"]},
                                       {"launchpad": "Bags", "creator_address": None})
        self.assertNotIn("creator_address", merged)
        self.assertEqual(merged["launchpad"], "Bags")
        self.assertEqual(merged["sources"], ["Bags", "DexScreener"])

    def test_liquidity_and_volume_raise_observation_score(self):
        pair = {
            "baseToken": {"address": "So111", "name": "Example", "symbol": "EX"},
            "liquidity": {"usd": 150000},
            "volume": {"h24": 120000},
            "txns": {"h24": {"buys": 300, "sells": 250}},
            "priceChange": {"h1": 2, "h24": 8},
            "fdv": 1000000,
            "pairCreatedAt": 0,
        }
        result = analyze_pair(pair)
        self.assertGreaterEqual(result["research_score"], 50)
        self.assertEqual(result["token_symbol"], "EX")
        self.assertEqual(result["risk_flags"], [])

    def test_thin_liquidity_is_flagged(self):
        result = analyze_pair({
            "baseToken": {"address": "So111", "name": "Thin", "symbol": "THIN"},
            "liquidity": {"usd": 100}, "volume": {"h24": 0}, "txns": {},
            "priceChange": {"h24": 180},
        })
        self.assertIn("流动性极低或缺失", result["risk_flags"])
        self.assertIn("24小时价格波动超过100%", result["risk_flags"])
        self.assertLessEqual(result["research_score"], 70)

    def test_pair_rank_key_handles_missing_liquidity_and_volume(self):
        from meme_researcher.pipeline import _pair_rank_key
        rows = [
            {"liquidity_usd": None, "volume_24h_usd": 5000},
            {"liquidity_usd": 1000, "volume_24h_usd": 100},
            {"liquidity_usd": 2000, "volume_24h_usd": None},
        ]
        self.assertEqual(max(rows, key=_pair_rank_key)["liquidity_usd"], 2000)
        # Launchpad pair selection must tolerate provider fields that are unknown.
        self.assertEqual(max([{"liquidity_usd": None, "volume_24h_usd": 9000}, {"liquidity_usd": 500, "volume_24h_usd": None}], key=_pair_rank_key)["liquidity_usd"], 500)

    def test_missing_dex_metrics_remain_unknown_not_zero(self):
        result = analyze_pair({
            "baseToken": {"address": "MintUnknown", "name": "Unknown", "symbol": "UNK"},
            "liquidity": {"usd": 50000},
            "txns": {"h1": {}, "h24": {"buys": 12}},
            "priceChange": {"h1": 2},
            "pairCreatedAt": 0,
        })
        self.assertIsNone(result["volume_24h_usd"])
        self.assertEqual(result["buys_24h"], 12)
        self.assertIsNone(result["sells_24h"])
        self.assertIsNone(result["buys_1h"])
        self.assertIsNone(result["price_change_24h_pct"])
        self.assertIsNone(result["fdv_usd"])
        self.assertIn("24小时成交量数据未知", result["risk_flags"])
        self.assertIn("24小时买卖笔数数据不完整", result["risk_flags"])

    def test_explicit_zero_volume_and_trade_counts_are_preserved(self):
        result = analyze_pair({
            "baseToken": {"address": "MintZero", "name": "Zero", "symbol": "ZERO"},
            "liquidity": {"usd": 50000},
            "volume": {"h24": 0},
            "txns": {"h24": {"buys": 0, "sells": 0}},
            "priceChange": {"h24": 0},
            "pairCreatedAt": 0,
        })
        self.assertEqual(result["volume_24h_usd"], 0)
        self.assertEqual(result["buys_24h"], 0)
        self.assertEqual(result["sells_24h"], 0)
        self.assertEqual(result["price_change_24h_pct"], 0)
        self.assertIn("24小时成交量明确为零", result["risk_flags"])

    def test_missing_liquidity_is_unknown_not_zero(self):
        result = analyze_pair({
            "baseToken": {"address": "So111", "name": "Unknown", "symbol": "UNK"},
            "volume": {"h24": 1000}, "txns": {}, "priceChange": {},
        })
        self.assertIsNone(result["liquidity_usd"])
        self.assertIn("流动性极低或缺失", result["risk_flags"])

    def test_explicit_zero_liquidity_is_preserved_as_observed(self):
        result = analyze_pair({
            "baseToken": {"address": "So111", "name": "Drained", "symbol": "DRN"},
            "liquidity": {"usd": 0}, "volume": {"h24": 1000}, "txns": {},
            "priceChange": {},
        })
        self.assertEqual(result["liquidity_usd"], 0)

    def test_missing_or_invalid_liquidity_does_not_create_snapshot(self):
        from meme_researcher.pipeline import _append_liquidity_observation
        observations = []
        for value in (None, "", "not-a-number", float("nan"), float("inf"), -1):
            self.assertFalse(_append_liquidity_observation(observations, value, 1000))
        self.assertEqual(observations, [])
        self.assertTrue(_append_liquidity_observation(observations, 0, 1001))
        self.assertEqual(observations, [{"timestamp": 1001, "liquidity_usd": 0.0}])

    def test_markdown_handles_empty_results(self):
        text = render_markdown({
            "generated_at": "2026-01-01T00:00:00+00:00", "source": "test",
            "discovered_profiles": 0, "analyzed_tokens": 0, "errors": [], "results": [],
        })
        self.assertIn("暂无可用数据", text)
        self.assertIn("Important limitations", text)

    def test_markdown_reports_custom_public_wallet_monitor_separately(self):
        text = render_markdown({
            "generated_at": "2026-01-01T00:00:00+00:00", "source": "test",
            "discovered_profiles": 0, "analyzed_tokens": 0, "errors": [], "results": [],
            "public_wallet_watch": {"status": "not_configured", "wallet_count": 0,
                "monitored_count": 0, "observed_count": 0, "errors": [],
                "note": "仅监控用户明确加入名单的公开地址。"}
        })
        self.assertIn("自定义公开钱包观察", text)
        self.assertIn("仅监控用户明确加入名单", text)

    def test_markdown_shows_per_chain_forward_performance(self):
        text = render_markdown({
            "generated_at": "2026-01-01T00:00:00+00:00", "source": "test",
            "discovered_profiles": 0, "analyzed_tokens": 0, "errors": [], "results": [],
            "golden_tracker": {"forward_performance_by_chain": {
                "solana": {"cohort_count": 2, "observed_count": 1, "forward_performance": {
                    "1h": {"sample_count": 1, "average_return_pct": -25.0, "median_return_pct": -25.0, "positive_rate_pct": 0.0}
                }}
            }}
        })
        self.assertIn("SOLANA", text)
        self.assertIn("平均 -25.0%", text)
        self.assertIn("不是可成交收益", text)

    def test_missing_market_metrics_are_reported_as_unknown_not_zero(self):
        from meme_researcher.decision import assess_token
        result = assess_token({
            "pool_age_hours": 1,
            "liquidity_usd": 50000,
            "volume_24h_usd": None,
            "buys_24h": None,
            "sells_24h": None,
            "price_change_24h_pct": None,
            "price_change_1h_pct": None,
            "risk_flags": [],
        })
        joined = "；".join(result["objections"])
        self.assertIn("24小时成交量数据未知", joined)
        self.assertIn("24小时买入/卖出笔数数据未知", joined)
        self.assertIn("24小时价格变化数据未知", joined)
        self.assertNotIn("24小时成交量低于USD 10,000", joined)
        self.assertNotIn("24小时买卖活跃度低于80笔", joined)

    def test_extreme_price_move_never_enters_shortlist(self):
        from meme_researcher.decision import assess_token
        x = {"pool_age_hours": 1, "liquidity_usd": 50000, "volume_24h_usd": 50000,
             "buys_24h": 300, "sells_24h": 200, "price_change_24h_pct": 11131.59, "risk_flags": []}
        result = assess_token(x)
        self.assertNotEqual(result["decision"], "SHORTLIST")
        self.assertTrue(any("价格波动过大" in item for item in result["objections"]))


    def test_markdown_reports_wallet_flow_attempts_failures_and_skips_separately(self):
        text = render_markdown({
            "generated_at": "2026-01-01T00:00:00+00:00", "source": "test",
            "discovered_profiles": 0, "analyzed_tokens": 0, "errors": [], "results": [],
            "wallet_flow_tracking": {
                "status": "rate_limited",
                "eligible_pool_trade_feeds": 8,
                "pool_trade_feeds_requested": 4,
                "pool_trade_feeds_successful": 3,
                "pool_trade_feeds_failed": 1,
                "pool_trade_feeds_skipped_by_request_budget": 0,
                "pool_trade_feeds_skipped_after_rate_limit": 4,
                "provider_errors": 1,
                "pools_with_verified_buy_wallets": 2,
                "funding_wallets_checked": 0,
                "funding_wallet_lookup_cap": 10,
                "note": "test coverage note",
            },
        })
        self.assertIn("符合追踪条件的交易池：8 个", text)
        self.assertIn("实际请求/成功/失败：4/3/1 个", text)
        self.assertIn("因429限流跳过：4 个", text)
        self.assertIn("本轮状态：rate_limited", text)

    def test_markdown_reports_early_buyer_sell_followup_statuses_by_horizon(self):
        text = render_markdown({
            "generated_at": "2026-01-01T00:00:00+00:00", "source": "test",
            "discovered_profiles": 0, "analyzed_tokens": 1, "errors": [],
            "results": [{
                "chain": "solana", "token_symbol": "TEST", "token_name": "Test Token",
                "risk_flags": [], "research_score": 0,
                "wallet_flow": {"wallet_behavior": {
                    "early_buyer_sell_followup_windows": [
                        {"wallet_address": "W1", "horizons": {
                            "5m": {"status": "sell_observed"},
                            "15m": {"status": "awaiting_window"},
                            "1h": {"status": "awaiting_window"},
                            "6h": {"status": "awaiting_window"},
                        }},
                        {"wallet_address": "W2", "horizons": {
                            "5m": {"status": "no_sell_observed_in_returned_feed"},
                            "15m": {"status": "awaiting_window"},
                            "1h": {"status": "awaiting_window"},
                            "6h": {"status": "awaiting_window"},
                        }},
                    ]
                }}
            }],
        })
        self.assertIn("早期买家后续卖出观察", text)
        self.assertIn("早期买家2个", text)
        self.assertIn("5m:明确卖出1/返回记录未见卖出1/窗口未覆盖0", text)
        self.assertIn("15m:明确卖出0/返回记录未见卖出0/窗口未覆盖2", text)
        self.assertIn("返回记录未见卖出不代表钱包仍持有", text)

    def test_launch_timestamp_normalization_accepts_seconds_milliseconds_and_iso(self):
        from meme_researcher.pipeline import _launch_timestamp_unix
        self.assertEqual(_launch_timestamp_unix(1700000000), 1700000000)
        self.assertEqual(_launch_timestamp_unix(1700000000000), 1700000000)
        self.assertEqual(_launch_timestamp_unix("2023-11-14T22:13:20Z"), 1700000000)
        self.assertEqual(_launch_timestamp_unix("2023-11-15T06:13:20+08:00"), 1700000000)

    def test_launch_timestamp_normalization_rejects_future_and_malformed_values(self):
        from meme_researcher.pipeline import _launch_timestamp_unix
        self.assertIsNone(_launch_timestamp_unix(True))
        self.assertIsNone(_launch_timestamp_unix("not-a-time"))
        self.assertIsNone(_launch_timestamp_unix(datetime.now(timezone.utc).timestamp() + 3600))



class HistoryTests(unittest.TestCase):
    def test_adjacent_snapshots_measure_forward_change(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.history import append_snapshot, review_history
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            first_time = datetime.now(timezone.utc).replace(microsecond=0)
            second_time = first_time + timedelta(seconds=1)
            append_snapshot(path, {"generated_at": first_time.isoformat(), "results": [
                {"token_address": "A", "price_usd": "2", "research_score": 70}]})
            append_snapshot(path, {"generated_at": second_time.isoformat(), "results": [
                {"token_address": "A", "price_usd": "3", "research_score": 80}]})
            result = review_history(path, now=second_time + timedelta(minutes=1))
            self.assertEqual(result["sample_count"], 1)
            self.assertEqual(result["average_forward_return_pct"], 50.0)
            self.assertEqual(result["positive_rate_pct"], 100.0)

    def test_no_history_is_not_reported_as_zero_return(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.history import review_history
        with tempfile.TemporaryDirectory() as folder:
            result = review_history(Path(folder) / "missing.jsonl")
            self.assertIsNone(result["average_forward_return_pct"])
            self.assertEqual(result["sample_count"], 0)


    def test_candidate_recheck_detects_large_liquidity_drop_and_high_wallet_risk(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.history import append_snapshot, compare_candidate_rechecks
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "2026-12-06T10:00:00+00:00", "results": [{
                "chain": "solana", "token_address": "MINT", "liquidity_usd": 100000,
                "buys_1h": 100, "sells_1h": 50,
                "wallet_risk": {"level": "LOW"},
            }]})
            current = [{
                "chain": "solana", "token_address": "MINT", "liquidity_usd": 65000,
                "buys_1h": 40, "sells_1h": 80,
                "wallet_risk": {"level": "HIGH"},
            }]
            result = compare_candidate_rechecks(path, current)
            self.assertEqual(result["risk_escalation_count"], 1)
            review = result["risk_escalations"][0]
            self.assertEqual(review["liquidity_delta_pct"], -35.0)
            self.assertEqual(review["buy_pressure_delta_pct"], -75.0)
            self.assertIn("钱包卖压风险升至HIGH", review["signals"])
            self.assertIn("流动性较上次观察下降至少30%", review["signals"])

    def test_candidate_recheck_uses_exact_chain_and_contract_identity(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.history import append_snapshot, compare_candidate_rechecks
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "2026-12-06T10:00:00+00:00", "results": [{
                "chain": "solana", "token_address": "SAME", "liquidity_usd": 100000,
            }]})
            result = compare_candidate_rechecks(path, [{
                "chain": "bsc", "token_address": "SAME", "liquidity_usd": 100,
            }])
            self.assertEqual(result["first_observation_count"], 1)
            self.assertEqual(result["risk_escalation_count"], 0)
            self.assertEqual(result["observations"][0]["status"], "FIRST_OBSERVATION")

    def test_candidate_recheck_missing_metrics_do_not_become_zero_or_risk(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.history import append_snapshot, compare_candidate_rechecks
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "2026-12-06T10:00:00+00:00", "results": [{
                "chain": "solana", "token_address": "MINT", "liquidity_usd": 100000,
            }]})
            result = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MINT", "wallet_risk": {},
            }])
            review = result["observations"][0]
            self.assertIsNone(review["liquidity_delta_pct"])
            self.assertEqual(review["status"], "STABLE_OR_INSUFFICIENT_CHANGE")
            self.assertEqual(result["risk_escalation_count"], 0)


class EarlyTokenDecisionTests(unittest.TestCase):
    def candidate(self, age):
        return {"chain": "solana", "pool_age_hours": age, "liquidity_usd": 50000, "volume_24h_usd": 50000,
                "buys_24h": 300, "sells_24h": 250, "price_change_24h_pct": 12, "risk_flags": [],
                "sources": ["DexScreener", "GeckoTerminal"], "buys_5m": 6, "sells_5m": 2,
                "buyers_5m": 5, "sellers_5m": 2,
                "ave_risk_checked": True, "security_checked_at": datetime.now(timezone.utc).isoformat(), "ave_security_complete": True,
                "ave_security_missing_fields": [], "ave_security_status": "关键风险字段齐全",
                "rugcheck_lp_locked_pct": 100,
                "goplus_lp_holder_analysis": {"lock_coverage_complete": True, "locked_lp_share_pct": 100}}

    def test_fresh_active_token_can_be_recommended_for_research(self):
        from meme_researcher.decision import assess_token
        result = assess_token(self.candidate(1.0))
        self.assertEqual(result["decision"], "SHORTLIST")
        self.assertEqual(result["trade_action"], "可考虑买入")
        self.assertIn("关键风险字段齐全", result["security_status"])
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertGreaterEqual(result["gem_score"], 70)


    def test_short_window_sell_pressure_blocks_recommendation(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x.update({"buys_5m": 1, "sells_5m": 9, "buyers_5m": 1, "sellers_5m": 7})
        result = assess_token(x)
        self.assertNotEqual(result["decision"], "SHORTLIST")
        self.assertTrue(any("买盘尚未形成共振" in item for item in result["objections"]))

    def test_more_unique_sellers_than_buyers_blocks_recommendation(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x.update({"buyers_5m": 2, "sellers_5m": 6})
        result = assess_token(x)
        self.assertNotEqual(result["decision"], "SHORTLIST")
        self.assertTrue(any("独立卖家多于买家" in item for item in result["objections"]))

    def test_extreme_turnover_to_liquidity_is_flagged_for_review(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x.update({"liquidity_usd": 25000, "volume_24h_usd": 600000})
        result = assess_token(x)
        self.assertNotEqual(result["decision"], "SHORTLIST")
        self.assertTrue(any("异常换手" in item for item in result["objections"]))

    def test_15m_sell_pressure_blocks_even_when_5m_buy_signal_is_strong(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x.update({
            "buys_5m": 8, "sells_5m": 2, "buyers_5m": 7, "sellers_5m": 2,
            "buys_15m": 12, "sells_15m": 20, "buyers_15m": 8, "sellers_15m": 11,
        })
        result = assess_token(x)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("15分钟买卖方向与独立钱包同时显示卖压" in item for item in result["objections"]))

    def test_5m_sell_pressure_cannot_be_hidden_by_positive_15m_window(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x.update({
            "buys_5m": 1, "sells_5m": 9, "buyers_5m": 1, "sellers_5m": 7,
            "buys_15m": 18, "sells_15m": 10, "buyers_15m": 12, "sellers_15m": 7,
        })
        result = assess_token(x)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertTrue(any("5分钟买卖方向与独立钱包同时显示卖压" in item for item in result["objections"]))

    def test_five_minute_volume_share_can_confirm_acceleration(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x.update({"volume_5m_usd": 700, "volume_15m_usd": 1000})
        result = assess_token(x)
        self.assertGreaterEqual(result["volume_acceleration_ratio"], 0.7)
        self.assertTrue(any("成交正在加速" in item for item in result["reasons"]))
    def test_extreme_five_minute_spike_is_not_recommended(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x["price_change_5m_pct"] = 75
        result = assess_token(x)
        self.assertNotEqual(result["decision"], "SHORTLIST")
        self.assertTrue(any("价格波动过热" in item for item in result["objections"]))

    def test_missing_short_window_data_is_watch_not_strong(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        for key in ("buys_5m", "sells_5m", "buyers_5m", "sellers_5m"):
            x.pop(key)
        result = assess_token(x)
        self.assertEqual(result["decision"], "SHORTLIST")
        self.assertEqual(result["gem_grade"], "WATCH")

    def test_older_than_two_hours_is_never_early_recommended(self):
        from meme_researcher.decision import assess_token
        for age in (2.01, 6, 8, 24, 72):
            self.assertNotEqual(assess_token(self.candidate(age))["decision"], "SHORTLIST")

    def test_unknown_age_is_never_early_recommended(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1)
        x["pool_age_hours"] = None
        self.assertNotEqual(assess_token(x)["decision"], "SHORTLIST")

    def test_too_new_is_observed_but_not_recommended(self):
        from meme_researcher.decision import assess_token
        self.assertNotEqual(assess_token(self.candidate(0.1))["decision"], "SHORTLIST")

    def test_old_or_risky_token_is_rejected(self):
        from meme_researcher.decision import assess_token
        x = {"pool_age_hours": 72, "liquidity_usd": 100, "volume_24h_usd": 0,
             "buys_24h": 0, "sells_24h": 0, "risk_flags": ["流动性极低或缺失"]}
        self.assertNotEqual(assess_token(x)["decision"], "SHORTLIST")

    def test_blocker_categories_group_missing_data_and_security_reasons(self):
        from meme_researcher.decision import _blocker_categories
        categories = _blocker_categories([
            "安全硬拦截：合约源码验证状态未知",
            "24小时成交量数据未知，无法确认门槛",
            "缺少5分钟/15分钟独立买家数据，短线买盘未确认",
            "近5分钟出现净卖压",
        ])
        self.assertEqual(
            categories,
            ["security", "sell_pressure", "short_window", "volume"],
        )

    def test_blocker_categories_do_not_duplicate_category_per_token(self):
        from meme_researcher.decision import _blocker_categories
        categories = _blocker_categories([
            "24小时成交量数据未知",
            "24小时成交量低于门槛",
        ])
        self.assertEqual(categories, ["volume"])

    def test_empty_results_means_no_recommendation(self):
        from meme_researcher.decision import build_decisions
        self.assertEqual(build_decisions([])["status"], "NO_RECOMMENDATION")

    def test_only_strong_watch_candidates_enter_recommendation_shortlist(self):
        from meme_researcher.decision import build_decisions
        strong = self.candidate(1.0)
        strong["token_address"] = "STRONG"
        weak = self.candidate(1.0)
        weak["token_address"] = "WATCH"
        for key in ("buys_5m", "sells_5m", "buyers_5m", "sellers_5m"):
            weak.pop(key)
        summary = build_decisions([weak, strong])
        self.assertEqual(summary["status"], "STRONG_CANDIDATES_AVAILABLE")
        self.assertEqual(summary["shortlist_count"], 1)
        self.assertEqual(summary["watch_only_count"], 1)
        self.assertEqual([item["token_address"] for item in summary["top_candidates"]], ["STRONG"])

    def test_watch_only_results_never_trigger_recommendation(self):
        from meme_researcher.decision import build_decisions
        weak = self.candidate(1.0)
        weak["token_address"] = "WATCH"
        for key in ("buys_5m", "sells_5m", "buyers_5m", "sellers_5m"):
            weak.pop(key)
        summary = build_decisions([weak])
        self.assertEqual(summary["status"], "NO_STRONG_CANDIDATES")
        self.assertEqual(summary["top_candidates"], [])
        self.assertEqual(summary["watch_only_count"], 1)


class EarlyRadarTests(unittest.TestCase):
    def test_very_new_token_is_kept_on_radar_not_recommended(self):
        from meme_researcher.decision import classify_radar
        result = classify_radar({"pool_age_hours": 0.2, "liquidity_usd": 900, "volume_24h_usd": 100})
        self.assertEqual(result["radar_stage"], "NEW_TOKEN_RADAR")
        self.assertIn("不直接推荐", result["radar_reasons"][0])

    def test_active_token_between_half_and_two_hours_is_early_active(self):
        from meme_researcher.decision import classify_radar
        active = classify_radar({"pool_age_hours": 1, "liquidity_usd": 30000, "volume_24h_usd": 12000,
                                 "buys_24h": 50, "sells_24h": 40})
        weak = classify_radar({"pool_age_hours": 1, "liquidity_usd": 8000, "volume_24h_usd": 2500,
                               "buys_24h": 20, "sells_24h": 18})
        self.assertEqual(active["radar_stage"], "EARLY_ACTIVE")
        self.assertEqual(weak["radar_stage"], "WATCH_NEEDS_DATA")

    def test_two_to_six_hours_is_watch_only(self):
        from meme_researcher.decision import classify_radar
        self.assertEqual(classify_radar({"pool_age_hours": 3})["radar_stage"], "WATCH_ONLY")

    def test_six_to_twenty_four_hours_is_excluded_from_recommendations(self):
        from meme_researcher.decision import classify_radar
        self.assertEqual(classify_radar({"pool_age_hours": 8})["radar_stage"], "OUT_OF_RECOMMENDATION")

    def test_missing_age_is_data_pending(self):
        from meme_researcher.decision import classify_radar
        self.assertEqual(classify_radar({})["radar_stage"], "DATA_PENDING")

    def test_radar_summary_counts_stages_and_chains(self):
        from meme_researcher.decision import classify_radar, build_radar_summary
        rows = [
            {"chain": "solana", **classify_radar({"pool_age_hours": 0.5})},
            {"chain": "bsc", **classify_radar({"pool_age_hours": 3})},
        ]
        summary = build_radar_summary(rows)
        self.assertEqual(summary["discovered_total"], 2)
        self.assertEqual(summary["by_stage"]["EARLY_ACTIVE"], 0)
        self.assertEqual(summary["by_stage"]["WATCH_ONLY"], 1)
        self.assertEqual(summary["by_chain"]["solana"]["NEW_TOKEN_RADAR"], 0)

    def test_malformed_nested_market_fields_do_not_crash(self):
        result = analyze_pair({
            "baseToken": "not-an-object",
            "liquidity": "bad-data",
            "volume": None,
            "txns": {"h1": "bad-data", "h24": []},
            "priceChange": "bad-data",
            "fdv": "not-a-number",
            "priceUsd": "nan",
        })
        self.assertIsNone(result["liquidity_usd"])
        self.assertIsNone(result["volume_24h_usd"])
        self.assertEqual(result["token_address"], "")
        self.assertIsNone(result["price_usd"])
        self.assertIn("缺少代币地址", result["risk_flags"])

    def test_non_finite_market_numbers_are_normalized(self):
        result = analyze_pair({
            "baseToken": {"address": "MINT", "name": "Example", "symbol": "EX"},
            "liquidity": {"usd": float("nan")},
            "volume": {"h24": float("inf")},
            "txns": {"h1": {"buys": float("nan"), "sells": 1}},
            "priceChange": {"h1": float("inf"), "h24": float("nan")},
            "priceUsd": float("inf"),
        })
        self.assertIsNone(result["liquidity_usd"])
        self.assertIsNone(result["volume_24h_usd"])
        self.assertIsNone(result["buys_1h"])
        self.assertIsNone(result["price_usd"])
