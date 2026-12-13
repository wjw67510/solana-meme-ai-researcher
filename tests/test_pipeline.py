import unittest
import os
from datetime import datetime, timezone, timedelta

from meme_researcher.telegram import send_candidate_alerts

from meme_researcher.pipeline import analyze_pair, render_markdown, build_launchpad_scanner_status, merge_launch_metadata, _pool_candidate_identity

class LaunchSafetyHardGateTests(unittest.TestCase):
    def test_low_liquidity_remains_hard_blocked_but_wallet_clusters_are_observations(self):
        from meme_researcher.decision import launch_safety_hard_blockers, launch_wallet_risk_observations
        self.assertTrue(any("低于$10,000" in x for x in launch_safety_hard_blockers({"liquidity_usd": 3400})))
        clustered = {"liquidity_usd": 15000, "sniper_count": 3, "bundler_count": 6}
        self.assertFalse(any("狙击钱包" in x or "捆绑地址" in x for x in launch_safety_hard_blockers(clustered)))
        observations = launch_wallet_risk_observations(clustered)
        self.assertTrue(any("3个狙击钱包" in x for x in observations))
        self.assertTrue(any("6个捆绑地址" in x for x in observations))

    def test_risk_tags_are_observations_and_launchpad_must_be_migrated(self):
        from meme_researcher.decision import launch_safety_hard_blockers, launch_wallet_risk_observations
        tags = {"liquidity_usd": 20000, "ave_risk_flags": ["狙击(6)", "捆绑地址(18)"]}
        blockers = launch_safety_hard_blockers(tags)
        observations = launch_wallet_risk_observations(tags)
        self.assertFalse(any("狙击钱包" in x or "捆绑地址" in x for x in blockers))
        self.assertTrue(any("6个狙击钱包" in x for x in observations))
        self.assertTrue(any("18个捆绑地址" in x for x in observations))
        self.assertTrue(any("尚未确认毕业" in x for x in launch_safety_hard_blockers({
            "liquidity_usd": 20000, "launchpad": "Pump.fun", "is_migrated": False
        })))
        self.assertTrue(any("低于60%" in x for x in launch_safety_hard_blockers({
            "liquidity_usd": 20000, "launchpad": "Bags", "is_migrated": True,
            "bonding_curve_progress": 42
        })))
        self.assertTrue(any("低于60%" in x for x in launch_safety_hard_blockers({
            "liquidity_usd": 20000, "launchpad": "Pump.fun", "is_migrated": False,
            "bonding_curve_progress": 0.42
        })))

    def test_migrated_external_pool_with_good_liquidity_passes_launch_gate(self):
        from meme_researcher.decision import launch_safety_hard_blockers
        self.assertEqual(launch_safety_hard_blockers({
            "liquidity_usd": 50000, "dex": "raydium", "is_migrated": True,
            "sniper_count": 0, "bundler_count": 0
        }), [])


class PipelineTests(unittest.TestCase):
    def test_trending_evidence_merge_repairs_null_fields_without_duplicates(self):
        from meme_researcher.pipeline import _append_unique_candidate_values
        candidate = {"sources": None, "research_notes": "legacy-malformed"}
        _append_unique_candidate_values(candidate, "sources", ["GeckoTerminal Trending", "GeckoTerminal Trending"])
        _append_unique_candidate_values(candidate, "research_notes", ["trend evidence"])
        self.assertEqual(candidate["sources"], ["GeckoTerminal Trending"])
        self.assertEqual(candidate["research_notes"], ["trend evidence"])

    def test_gmgn_homepage_trending_can_discover_new_exact_market_candidates(self):
        from meme_researcher.pipeline import add_gmgn_discovery_candidates
        results = [{"chain": "solana", "token_address": "ExistingMint", "sources": ["DexScreener"]}]
        trending = {
            "solana": [
                {"chain": "solana", "token_address": "ExistingMint", "gmgn_rank": 2, "gmgn_source": "GMGN"},
                {"chain": "solana", "token_address": "FreshMint", "gmgn_rank": 1, "gmgn_source": "GMGN"},
                {"chain": "solana", "token_address": "NoPoolMint", "gmgn_rank": 3, "gmgn_source": "GMGN"},
            ]
        }
        def pair_fetcher(address, chain):
            if address == "FreshMint":
                return [{"baseToken": {"address": "FreshMint"}, "chainId": "solana", "pairAddress": "PoolFresh"}]
            return []
        def analyzer(pair, chain):
            return {"chain": chain, "token_address": pair["baseToken"]["address"],
                    "pair_address": pair["pairAddress"], "sources": ["DexScreener"],
                    "research_score": 10, "liquidity_usd": 5000}
        summary = add_gmgn_discovery_candidates(
            results, trending, pair_fetcher=pair_fetcher, analyzer=analyzer,
            social_summarizer=lambda: {"social_presence": "unknown"},
        )
        self.assertEqual(summary["matched_existing"], 1)
        self.assertEqual(summary["new_market_confirmed"], 1)
        self.assertEqual(summary["no_exact_market_pair"], 1)
        fresh = next(row for row in results if row["token_address"] == "FreshMint")
        self.assertTrue(fresh["gmgn_trending"])
        self.assertEqual(set(fresh["sources"]), {"DexScreener", "GMGN"})
        self.assertEqual(len(results), 2)


    def test_wallet_flow_pool_eligibility_reports_missing_and_old_pool_reasons(self):
        from meme_researcher.pipeline import _wallet_flow_pool_ineligibility
        base = {"pair_address": "PoolA", "pool_created_at_unix": 1000, "pool_age_hours": 0.5}
        self.assertIsNone(_wallet_flow_pool_ineligibility(base))
        self.assertEqual(_wallet_flow_pool_ineligibility({**base, "pair_address": ""}), "missing_pool_address")
        self.assertEqual(_wallet_flow_pool_ineligibility({**base, "pool_created_at_unix": None}), "missing_pool_creation_time")
        self.assertEqual(_wallet_flow_pool_ineligibility({**base, "pool_age_hours": None}), "missing_or_invalid_pool_age")
        for age in (2.01, 6.0, 12.0):
            self.assertIsNone(_wallet_flow_pool_ineligibility({**base, "pool_age_hours": age}))
        self.assertEqual(
            _wallet_flow_pool_ineligibility({**base, "pool_age_hours": 12.01}),
            "outside_twelve_hour_recommendation_window",
        )

    def test_wallet_flow_scheduler_includes_fresh_rolling_evidence_through_twelve_hours(self):
        from meme_researcher.pipeline import _wallet_flow_pool_ineligibility
        from meme_researcher.wallet_flow import select_wallet_flow_targets, select_wallet_flow_scan_targets

        rows = [
            {
                "chain": "solana", "token_address": f"MintAge{age}",
                "pair_address": f"PoolAge{age}", "pool_created_at_unix": 1000,
                "pool_age_hours": age, "liquidity_usd": 50000,
                "volume_24h_usd": 10000, "buyers_5m": 5,
            }
            for age in (0.1, 2.01, 6.0, 12.0, 12.01)
        ]
        eligible = [row for row in rows if _wallet_flow_pool_ineligibility(row) is None]
        selected_by_lens = select_wallet_flow_targets(eligible, limit=len(eligible))
        selected, deferred = select_wallet_flow_scan_targets(
            {"solana": selected_by_lens}, request_limit=4, scan_slot=0
        )
        self.assertEqual(
            {row["pool_age_hours"] for row in eligible},
            {0.1, 2.01, 6.0, 12.0},
        )
        self.assertEqual({row["pool_age_hours"] for row in selected}, {0.1, 2.01, 6.0, 12.0})
        self.assertEqual(deferred, [])

    def test_followup_market_row_uses_exact_tracked_pool(self):
        from meme_researcher.pipeline import _find_current_pool_row
        rows = [
            {"chain": "solana", "token_address": "MintA", "pair_address": "PoolA", "price_usd": 1},
            {"chain": "solana", "token_address": "MintA", "pair_address": "PoolB", "price_usd": 2},
        ]
        tracked = {"chain": "solana", "token_address": "MintA", "pool_address": "PoolB"}
        self.assertEqual(_find_current_pool_row(tracked, rows)["pair_address"], "PoolB")

    def test_legacy_followup_refuses_ambiguous_multi_pool_match(self):
        from meme_researcher.pipeline import _find_current_pool_row
        rows = [
            {"chain": "solana", "token_address": "MintA", "pair_address": "PoolA"},
            {"chain": "solana", "token_address": "MintA", "pair_address": "PoolB"},
        ]
        tracked = {"chain": "solana", "token_address": "MintA"}
        self.assertIsNone(_find_current_pool_row(tracked, rows))
        self.assertEqual(
            _find_current_pool_row(tracked, rows[:1])["pair_address"], "PoolA"
        )

    def test_pool_candidate_identity_keeps_sibling_pools_separate(self):
        first = {"chain": "solana", "token_address": "MintA", "pair_address": "PoolA"}
        second = {"chain": "solana", "token_address": "MintA", "pair_address": "PoolB"}
        same_pool = {"chain": "solana", "token_address": "MintA", "pair_address": "PoolA"}
        self.assertNotEqual(_pool_candidate_identity(first, "u1"), _pool_candidate_identity(second, "u2"))
        self.assertEqual(_pool_candidate_identity(first, "u1"), _pool_candidate_identity(same_pool, "u3"))
        self.assertNotEqual(
            _pool_candidate_identity({**first, "pair_address": ""}, "legacy-1"),
            _pool_candidate_identity({**first, "pair_address": ""}, "legacy-2"),
        )

    def test_security_provider_errors_are_scoped_to_one_candidate(self):
        from meme_researcher.pipeline import format_security_provider_errors
        first = format_security_provider_errors("BSC", "0x1234567890", ["GoPlus: timeout"])
        second = format_security_provider_errors("base", "0xabcdef1234", ["Honeypot.is: 404"])
        self.assertEqual(first, ["bsc:0x123456… GoPlus: timeout"])
        self.assertEqual(second, ["base:0xabcdef… Honeypot.is: 404"])
        self.assertEqual(len(first + second), 2)

    def test_nonfatal_launch_scanner_failures_are_reported_in_research_status(self):
        statuses, errors = build_launchpad_scanner_status("failure", "success")
        self.assertEqual(statuses, {"Four.Meme": "failure", "Genius.fun": "success"})
        self.assertEqual(len(errors), 1)
        self.assertIn("Four.Meme launch scanner failed", errors[0])
        self.assertIn("missing newly launched tokens", errors[0])

    def test_skipped_or_unreported_launch_scanners_are_not_marked_as_success(self):
        statuses, errors = build_launchpad_scanner_status("skipped", None)
        self.assertEqual(statuses, {"Four.Meme": "skipped", "Genius.fun": "not_reported"})
        self.assertEqual(errors, [])

    def test_cancelled_launch_scanner_is_reported_as_incomplete(self):
        statuses, errors = build_launchpad_scanner_status("cancelled", "success")
        self.assertEqual(statuses["Four.Meme"], "cancelled")
        self.assertTrue(any("cancelled" in error for error in errors))

    def test_low_supply_watchlist_is_observation_only_and_uses_exact_addresses(self):
        from meme_researcher.pipeline import build_supply_scarcity_watchlist
        rows = [
            {"chain": "solana", "token_symbol": "SCARCE", "token_address": "MintA", "ave_total_supply": 2_100_000, "pool_age_hours": 2, "market_cap_usd": 500_000},
            {"chain": "base", "token_symbol": "HUGE", "token_address": "0x" + "1" * 40, "ave_total_supply": 1_000_000_000},
            {"chain": "ethereum", "token_symbol": "UNKNOWN", "token_address": "0x" + "2" * 40, "ave_total_supply": None},
        ]
        watch = build_supply_scarcity_watchlist(rows)
        self.assertEqual(len(watch), 1)
        self.assertEqual(watch[0]["token_address"], "MintA")
        self.assertIn("不是买入信号", watch[0]["watch_status"])
        self.assertIn("尚未链上核实", watch[0]["watch_status"])
    def test_ave_supply_observations_stay_separate_from_pool_metrics(self):
        from meme_researcher.pipeline import merge_ave_market_fields, build_ave_only_radar_candidate
        merged = merge_ave_market_fields({"sources": ["DexScreener"]}, {
            "total_supply": 21_000_000, "circulating_supply": 6_000_000,
            "circulating_supply_pct": 28.5714, "supply_mintable": False,
            "supply_scarcity_band": "under_21m_reference", "supply_source": "AVE",
        })
        self.assertEqual(merged["ave_total_supply"], 21_000_000)
        self.assertNotIn("total_supply", merged)
        radar = build_ave_only_radar_candidate({
            "chain": "solana", "token_address": "MintSupply", "total_supply": 21_000_000,
            "circulating_supply": 6_000_000, "supply_mintable": False,
            "supply_scarcity_band": "under_21m_reference",
        })
        self.assertEqual(radar["ave_total_supply"], 21_000_000)
        self.assertIsNone(radar["total_supply"])
        self.assertIn("仅由 AVE 发现", radar["risk_flags"][0])

    def test_ave_metrics_never_fill_canonical_pool_metrics(self):
        from meme_researcher.pipeline import merge_ave_market_fields
        existing = {
            "chain": "base", "token_address": "0x" + "1" * 40,
            "pair_address": "0x" + "2" * 40,
            "price_usd": None, "liquidity_usd": None, "volume_24h_usd": None,
            "buys_24h": None, "sells_24h": None, "sources": ["DexScreener"],
        }
        candidate = {
            "price_usd": 0.025, "liquidity_usd": 90000, "volume_24h_usd": 250000,
            "buys_24h": 140, "sells_24h": 20, "price_change_24h_pct": 66,
            "holders": 1200, "ave_source_topics": ["new", "gainer"],
            "ave_listing_age_hours": 3.5,
        }
        result = merge_ave_market_fields(existing, candidate)
        for field in ("price_usd", "liquidity_usd", "volume_24h_usd", "buys_24h", "sells_24h"):
            self.assertIsNone(result[field])
        self.assertEqual(result["ave_price_usd"], 0.025)
        self.assertEqual(result["ave_liquidity_usd"], 90000)
        self.assertEqual(result["ave_volume_24h_usd"], 250000)
        self.assertEqual(result["ave_buys_24h"], 140)
        self.assertEqual(result["ave_sells_24h"], 20)
        self.assertEqual(result["ave_price_change_24h_pct"], 66)
        self.assertEqual(result["ave_holders"], 1200)
        self.assertEqual(result["ave_source_topics"], ["gainer", "new"])
        self.assertEqual(set(result["sources"]), {"AVE", "DexScreener"})

    def test_ave_metrics_do_not_overwrite_observed_dex_pool_metrics(self):
        from meme_researcher.pipeline import merge_ave_market_fields
        existing = {
            "price_usd": 0.02, "liquidity_usd": 20000, "volume_24h_usd": 30000,
            "buys_24h": 50, "sells_24h": 10, "sources": ["DexScreener"],
        }
        candidate = {
            "price_usd": 0.03, "liquidity_usd": 90000, "volume_24h_usd": 250000,
            "buys_24h": 140, "sells_24h": 20,
        }
        result = merge_ave_market_fields(existing, candidate)
        self.assertEqual(result["liquidity_usd"], 20000)
        self.assertEqual(result["volume_24h_usd"], 30000)
        self.assertEqual(result["buys_24h"], 50)
        self.assertEqual(result["ave_liquidity_usd"], 90000)
        self.assertEqual(result["ave_volume_24h_usd"], 250000)

    def test_ave_discovery_pair_crosscheck_stops_after_dexscreener_429(self):
        from urllib.error import HTTPError
        from unittest.mock import patch
        from meme_researcher.pipeline import enrich_ave_only_candidates
        rows = [
            {
                "chain": "solana", "token_address": f"MintRateLimit{i}",
                "sources": ["AVE"], "ave_source_topics": ["new"],
                "ave_listing_age_hours": float(i + 1),
            }
            for i in range(3)
        ]
        error = HTTPError("https://api.dexscreener.com/latest/dex/tokens/MintRateLimit0", 429, "Too Many Requests", {}, None)
        with patch("meme_researcher.pipeline.fetch_token_pairs", side_effect=error) as lookup:
            summary = enrich_ave_only_candidates(rows, per_chain_limit=5)
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual(summary["attempted"], 1)
        self.assertTrue(summary["rate_limited"])
        self.assertEqual(len(summary["errors"]), 1)
        self.assertEqual(rows[0]["ave_market_crosscheck_status"], "rate_limited")

    def test_ave_only_discovery_is_radar_only_without_pool_age_or_market_metrics(self):
        from meme_researcher.pipeline import build_ave_only_radar_candidate
        result = build_ave_only_radar_candidate({
            "chain": "solana", "token_address": "MintOnlyAVE",
            "price_usd": 0.01, "liquidity_usd": 50000, "volume_24h_usd": 120000,
            "buys_24h": 100, "sells_24h": 10, "price_change_24h_pct": 75,
            "pool_age_hours": 1.2, "ave_listing_age_hours": 4.0,
            "pair_address": "fake-pool", "pool_created_at_unix": 123,
        })
        self.assertEqual(result["sources"], ["AVE"])
        self.assertIsNone(result["pool_age_hours"])
        self.assertIsNone(result["pool_created_at_unix"])
        self.assertIsNone(result["pair_address"])
        for field in ("price_usd", "liquidity_usd", "volume_24h_usd", "buys_24h", "sells_24h"):
            self.assertIsNone(result[field])
        self.assertEqual(result["ave_liquidity_usd"], 50000)
        self.assertEqual(result["ave_volume_24h_usd"], 120000)
        self.assertEqual(result["ave_price_change_24h_pct"], 75)
        self.assertEqual(result["ave_listing_age_hours"], 4.0)
        self.assertEqual(result["research_score"], 0)

    def test_security_targets_prioritize_only_verified_early_pool_window(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "solana", "token_address": "MATURE", "pool_age_hours": 240,
             "liquidity_usd": 9_000_000, "volume_24h_usd": 90_000_000},
            {"chain": "solana", "token_address": "UNKNOWN", "pool_age_hours": None,
             "liquidity_usd": 8_000_000, "volume_24h_usd": 80_000_000},
            {"chain": "solana", "token_address": "NEWBORN", "pool_age_hours": 0.01,
             "liquidity_usd": 7_000_000, "volume_5m_usd": 20_000, "buyers_5m": 20,
             "buys_5m": 40, "volume_24h_usd": 70_000_000},
            {"chain": "solana", "token_address": "FAST_EARLY", "pool_age_hours": 0.1,
             "liquidity_usd": 80_000, "volume_5m_usd": 8_000, "buyers_5m": 15,
             "buys_5m": 20, "volume_24h_usd": 35_000},
            {"chain": "solana", "token_address": "EARLY_LIQUID", "pool_age_hours": 0.6,
             "liquidity_usd": 100_000, "volume_24h_usd": 50_000},
            {"chain": "solana", "token_address": "EARLY_FRESH", "pool_age_hours": 0.3,
             "liquidity_usd": 20_000, "volume_24h_usd": 10_000},
            {"chain": "bsc", "token_address": "BSC_EARLY", "pool_age_hours": 1.0,
             "liquidity_usd": 50_000, "volume_24h_usd": 20_000},
            {"chain": "base", "token_address": "BASE_STALE", "pool_age_hours": 3.0,
             "liquidity_usd": 9_000_000, "volume_24h_usd": 90_000_000},
        ]
        selected = select_security_targets(rows, per_chain_limit=5)
        identities = {(row["chain"], row["token_address"]) for row in selected}
        self.assertEqual(identities, {
            ("solana", "NEWBORN"),
            ("solana", "FAST_EARLY"),
            ("solana", "EARLY_FRESH"),
            ("solana", "EARLY_LIQUID"),
            ("bsc", "BSC_EARLY"),
        })

    def test_security_rotation_includes_cross_source_candidates_with_unknown_pool_age(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "solana", "token_address": "NEWBORN",
             "launchpad_discovered": True, "token_age_hours": 0.004,
             "pool_age_hours": None},
            {"chain": "solana", "token_address": "VERIFIED_POOL",
             "pool_age_hours": 0.5, "liquidity_usd": 100_000},
            {"chain": "solana", "token_address": "UNKNOWN_POOL_A",
             "pool_age_hours": None, "token_age_hours": 1.0,
             "source_count": 3, "sources": ["DexScreener", "GeckoTerminal", "Binance Web3"]},
            {"chain": "solana", "token_address": "UNKNOWN_POOL_B",
             "pool_age_hours": None, "ave_listing_age_hours": 3.0,
             "ave_market_crosscheck_status": "matched_exact_token_pool"},
            {"chain": "solana", "token_address": "UNKNOWN_POOL_C",
             "pool_age_hours": None, "token_age_hours": 5.0,
             "sources": ["DexScreener", "GeckoTerminal"]},
            {"chain": "solana", "token_address": "STALE_UNKNOWN_POOL",
             "pool_age_hours": None, "token_age_hours": 13.0,
             "source_count": 4, "sources": ["DexScreener", "GeckoTerminal"]},
            {"chain": "solana", "token_address": "SINGLE_SOURCE_UNKNOWN_POOL",
             "pool_age_hours": None, "token_age_hours": 2.0,
             "source_count": 1, "sources": ["DexScreener"]},
        ]
        first = select_security_targets(rows, per_chain_limit=4, newborn_limit=1, scan_slot=0)
        second = select_security_targets(rows, per_chain_limit=4, newborn_limit=1, scan_slot=1)
        first_ids = {row["token_address"] for row in first}
        second_ids = {row["token_address"] for row in second}
        self.assertIn("NEWBORN", first_ids)
        self.assertIn("VERIFIED_POOL", first_ids)
        self.assertTrue(first_ids.intersection({
            "UNKNOWN_POOL_A", "UNKNOWN_POOL_B", "UNKNOWN_POOL_C"
        }))
        self.assertTrue(second_ids.intersection({
            "UNKNOWN_POOL_A", "UNKNOWN_POOL_B", "UNKNOWN_POOL_C"
        }))
        self.assertNotIn("STALE_UNKNOWN_POOL", first_ids)
        self.assertNotIn("SINGLE_SOURCE_UNKNOWN_POOL", first_ids)
        self.assertLessEqual(len(first), 4)
        self.assertLessEqual(len(second), 4)
        # Unknown pool age is selected for security inspection only; it remains unknown.
        self.assertIsNone(next(
            row["pool_age_hours"] for row in first
            if row["token_address"].startswith("UNKNOWN_POOL_")
        ))

    def test_security_rotation_audit_reports_eligible_selected_and_deferred_candidates(self):
        from meme_researcher.pipeline import select_security_targets, build_security_rotation_audit
        rows = [
            {"chain": "solana", "token_address": "NEWBORN", "launchpad_discovered": True,
             "token_age_hours": 0.001, "pool_age_hours": None},
            {"chain": "solana", "token_address": "VERIFIED_POOL", "pool_age_hours": 0.5},
            {"chain": "solana", "token_address": "UNKNOWN_A", "pool_age_hours": None,
             "token_age_hours": 1.0, "sources": ["AVE", "Binance Web3"],
             "ave_source_topics": ["trending:solana"], "binance_web3_boards": ["volume_5m"]},
            {"chain": "solana", "token_address": "UNKNOWN_B", "pool_age_hours": None,
             "ave_listing_age_hours": 2.0, "sources": ["Binance Web3"],
             "binance_web3_boards": ["meme_rush_new"]},
            {"chain": "solana", "token_address": "STALE", "pool_age_hours": None,
             "token_age_hours": 13.0, "sources": ["AVE", "Binance Web3"]},
        ]
        selected = select_security_targets(rows, per_chain_limit=4, newborn_limit=1, scan_slot=0)
        audit = build_security_rotation_audit(rows, selected)
        solana = audit["by_chain"]["solana"]
        self.assertEqual(solana["unknown_pool_age_eligible_count"], 2)
        self.assertEqual(solana["unknown_pool_age_selected_count"], 2)
        self.assertEqual(solana["unknown_pool_age_deferred_count"], 0)
        lanes = {row["token_address"]: row["security_precheck_lane"] for row in selected}
        self.assertEqual(lanes["NEWBORN"], "newborn_launch")
        self.assertEqual(lanes["VERIFIED_POOL"], "verified_young_pool")
        self.assertEqual(lanes["UNKNOWN_A"], "unknown_pool_age_professional_source")
        self.assertEqual(lanes["UNKNOWN_B"], "unknown_pool_age_professional_source")
        self.assertNotIn("STALE", lanes)
        self.assertIsNone(next(row["pool_age_hours"] for row in selected if row["token_address"] == "UNKNOWN_A"))


    def test_security_rotation_prioritizes_professional_cross_source_candidates_over_single_board(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "solana", "token_address": "FRESH_BINANCE_ONLY",
             "pool_age_hours": None, "token_age_hours": 0.01,
             "sources": ["Binance Web3"], "source_count": 1,
             "binance_web3_boards": ["meme_rush_new"]},
            {"chain": "solana", "token_address": "AVE_BINANCE_CROSSMATCH",
             "pool_age_hours": None, "ave_listing_age_hours": 1.69,
             "sources": ["AVE", "Binance Web3"], "source_count": 2,
             "ave_source_topics": ["trending:solana"],
             "binance_web3_boards": ["meme_rush_new"]},
            {"chain": "solana", "token_address": "SECOND_CROSSMATCH",
             "pool_age_hours": None, "ave_listing_age_hours": 2.04,
             "sources": ["AVE", "Binance Web3"], "source_count": 2,
             "ave_source_topics": ["trending:solana"],
             "binance_web3_boards": ["meme_rush_new"]},
        ]
        selected = select_security_targets(
            rows, per_chain_limit=3, newborn_limit=1, scan_slot=0,
        )
        selected_ids = {row["token_address"] for row in selected}
        self.assertIn("AVE_BINANCE_CROSSMATCH", selected_ids)
        self.assertIn("SECOND_CROSSMATCH", selected_ids)
        self.assertNotIn("FRESH_BINANCE_ONLY", selected_ids)
        self.assertIsNone(next(
            row["pool_age_hours"] for row in selected
            if row["token_address"] == "AVE_BINANCE_CROSSMATCH"
        ))

    def test_verified_launch_event_is_security_checked_before_pool_is_indexed(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "bsc", "token_address": "LAUNCH_PENDING_POOL",
             "launchpad_discovered": True, "token_age_hours": 0.004,
             "pool_age_hours": None},
            {"chain": "bsc", "token_address": "UNVERIFIED_NO_POOL",
             "launchpad_discovered": False, "token_age_hours": 0.004,
             "pool_age_hours": None},
            {"chain": "bsc", "token_address": "OLD_LAUNCH_NO_POOL",
             "launchpad_discovered": True, "token_age_hours": 0.10,
             "pool_age_hours": None},
            {"chain": "bsc", "token_address": "NEW_POOL",
             "launchpad_discovered": True, "token_age_hours": 0.002,
             "pool_age_hours": 0.005},
        ]
        selected = select_security_targets(rows, per_chain_limit=2, newborn_limit=2)
        self.assertEqual({row["token_address"] for row in selected},
                         {"LAUNCH_PENDING_POOL", "NEW_POOL"})

    def test_newborn_precheck_budget_is_reserved_without_starving_active_early_pool_slots(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "bsc", "token_address": f"NEW{i}", "pool_age_hours": 0.01 + i / 1000,
             "liquidity_usd": 10000 + i * 1000, "volume_5m_usd": i * 1000}
            for i in range(4)
        ] + [
            {"chain": "bsc", "token_address": "FAST1", "pool_age_hours": 0.08,
             "liquidity_usd": 80000, "volume_5m_usd": 9000},
            {"chain": "bsc", "token_address": "FAST2", "pool_age_hours": 0.12,
             "liquidity_usd": 70000, "volume_5m_usd": 8000},
            {"chain": "bsc", "token_address": "FAST3", "pool_age_hours": 0.20,
             "liquidity_usd": 60000, "volume_5m_usd": 7000},
        ]
        selected = select_security_targets(rows, per_chain_limit=5, newborn_limit=2)
        identities = [row["token_address"] for row in selected]
        self.assertEqual(len(selected), 5)
        self.assertIn("NEW3", identities)
        self.assertIn("NEW2", identities)
        self.assertIn("FAST1", identities)
        self.assertIn("FAST2", identities)
        self.assertIn("FAST3", identities)

    def test_security_target_budget_is_applied_per_chain(self):
        from meme_researcher.pipeline import select_security_targets
        rows = [
            {"chain": "ethereum", "token_address": f"T{i}", "pool_age_hours": 0.3 + i / 10,
             "liquidity_usd": 1000 * i, "volume_24h_usd": 1000 * i}
            for i in range(8)
        ]
        selected = select_security_targets(rows, per_chain_limit=3)
        self.assertEqual(len(selected), 3)
        self.assertEqual([row["token_address"] for row in selected], ["T0", "T1", "T2"])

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


    def test_candidate_report_keeps_unknown_x_mentions_distinct_from_zero(self):
        report = {
            "generated_at": "2026-12-07T00:00:00+00:00",
            "source": "test",
            "discovered_profiles_by_chain": {},
            "analyzed_tokens": 2,
            "errors": [],
            "results": [],
            "decision_summary": {
                "summary": "test",
                "near_misses": [],
                "top_candidates": [
                    {
                        "chain": "solana", "token_symbol": "UNK", "token_name": "Unknown feed",
                        "x_mention_count": None, "x_mention_quality": {"source_status": "unavailable"},
                    },
                    {
                        "chain": "base", "token_symbol": "ZERO", "token_name": "Successful empty feed",
                        "x_mention_count": 0, "x_mention_quality": {"source_status": "active"},
                    },
                ],
            },
        }
        rendered = render_markdown(report)
        self.assertIn("X 监控提及：未知 个监控账号", rendered)
        self.assertIn("来源状态=unavailable", rendered)
        self.assertIn("X 监控提及：0 个监控账号", rendered)
        self.assertIn("来源状态=active", rendered)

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
                "coverage_attestation_status": "unattested_recent_trades_sample",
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
        self.assertIn("成交覆盖证明：unattested_recent_trades_sample", text)
        self.assertIn("近期样本不等于完整窗口", text)

    def test_markdown_handles_legacy_wallet_performance_string_summaries(self):
        text = render_markdown({
            "generated_at": "2026-01-01T00:00:00+00:00", "source": "test",
            "discovered_profiles": 0, "analyzed_tokens": 0, "errors": [], "results": [],
            "cross_token_wallet_performance": {
                "status": "observed",
                "wallet_samples": {
                    "legacy-wallet": "历史摘要字符串",
                    "mixed-wallet": {
                        "1h": "旧格式1小时摘要",
                        "6h": {
                            "sample_count": 3,
                            "average_token_return_pct": 12.5,
                            "positive_rate_pct": 66.7,
                            "evidence_grade": "limited",
                        },
                    },
                    "current-wallet": {
                        "chain": "solana",
                        "wallet_address": "WalletAddress",
                        "horizons": {
                            "15m": {
                                "sample_count": 2,
                                "average_token_return_pct": -4.0,
                                "positive_rate_pct": 0.0,
                                "evidence_grade": "PRELIMINARY",
                            },
                        },
                    },
                },
            },
        })
        self.assertIn("历史摘要：历史摘要字符串", text)
        self.assertIn("旧格式1小时摘要", text)
        self.assertIn("样本3", text)
        self.assertIn("均值12.5%", text)
        self.assertIn("15m:样本2、均值-4.0%", text)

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
                "chain": "solana", "token_address": "MINT", "pair_address": "MINT-POOL", "liquidity_usd": 100000,
                "buys_1h": 100, "sells_1h": 50,
                "wallet_risk": {"level": "LOW"},
            }]})
            current = [{
                "chain": "solana", "token_address": "MINT", "pair_address": "MINT-POOL", "liquidity_usd": 65000,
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
                "volume_5m_usd": 2000, "volume_15m_usd": 3500,
                "buys_24h": 300, "sells_24h": 250, "price_change_24h_pct": 12,
                "price_change_5m_pct": 12, "risk_flags": [],
                "sources": ["DexScreener", "GeckoTerminal"], "buys_5m": 6, "sells_5m": 2,
                "buyers_5m": 5, "sellers_5m": 2,
                "ave_risk_checked": True, "security_checked_at": datetime.now(timezone.utc).isoformat(), "ave_security_complete": True,
                "ave_security_missing_fields": [], "ave_security_status": "关键风险字段齐全",
                "rugcheck_lp_locked_pct": 100,
                "goplus_lp_holder_analysis": {"lock_coverage_complete": True, "locked_lp_share_pct": 100},
                "wallet_flow": {
                    "status": "observed",
                    "flow_quality": {
                        "status": "BUY_SIDE_BUILDING", "evidence_complete": True,
                        "feed_coverage_status": "provider_attested_complete",
                        "unique_buyers_5m": 5, "buy_sell_amount_ratio_5m": 1.8,
                        "top_buyer_token_share_5m_pct": 25,
                    },
                    "latest_observed_trade_timestamp": datetime.now(timezone.utc).timestamp(),
                    "rolling_windows": {
                        "1m": {"buy_transactions": 2, "sell_transactions": 1, "independent_buyers": 2,
                               "independent_sellers": 1, "buy_sell_amount_ratio": 2.0,
                               "token_amount_concentration": {"top1_share_pct": 40}},
                        "3m": {"buy_transactions": 3, "sell_transactions": 1, "independent_buyers": 2,
                               "independent_sellers": 1, "buy_sell_amount_ratio": 2.0,
                               "token_amount_concentration": {"top1_share_pct": 40}},
                        "5m": {"buy_transactions": 4, "sell_transactions": 2, "independent_buyers": 3,
                               "independent_sellers": 2, "buy_sell_amount_ratio": 1.8,
                               "token_amount_concentration": {"top1_share_pct": 25}},
                    },
                    "wallet_behavior": {
                        "creator_wallet": "CREATOR",
                        "creator_sell_status": "no_creator_sell_in_observed_feed",
                    },
                }}

    def test_fresh_active_token_can_be_recommended_for_research(self):
        from meme_researcher.decision import assess_token
        result = assess_token(self.candidate(1.0))
        self.assertEqual(result["decision"], "SHORTLIST")
        self.assertEqual(result["trade_action"], "可考虑买入")
        self.assertIn("关键风险字段齐全", result["security_status"])
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertGreaterEqual(result["gem_score"], 70)


    def test_wallet_gate_numeric_boundaries_and_malformed_values_fail_closed(self):
        from copy import deepcopy
        from meme_researcher.decision import assess_token

        def set_rolling_metric(candidate, key, value):
            quality = candidate["wallet_flow"]["flow_quality"]
            quality[key] = value
            for window in candidate["wallet_flow"]["rolling_windows"].values():
                if key == "unique_buyers_5m":
                    window["independent_buyers"] = value
                elif key == "buy_sell_amount_ratio_5m":
                    window["buy_sell_amount_ratio"] = value
                elif key == "top_buyer_token_share_5m_pct":
                    window["token_amount_concentration"]["top1_share_pct"] = value

        boundary_pass = self.candidate(1.0)
        set_rolling_metric(boundary_pass, "unique_buyers_5m", 3)
        set_rolling_metric(boundary_pass, "buy_sell_amount_ratio_5m", 1.01)
        set_rolling_metric(boundary_pass, "top_buyer_token_share_5m_pct", 49.99)
        self.assertEqual(assess_token(boundary_pass)["gem_grade"], "STRONG_WATCH")

        for key, value in (
            ("unique_buyers_5m", 1),
            ("buy_sell_amount_ratio_5m", 1),
            ("top_buyer_token_share_5m_pct", 50),
        ):
            candidate = deepcopy(self.candidate(1.0))
            set_rolling_metric(candidate, key, value)
            with self.subTest(key=key, value=value):
                self.assertEqual(assess_token(candidate)["gem_grade"], "WATCH")

        for key in ("unique_buyers_5m", "buy_sell_amount_ratio_5m", "top_buyer_token_share_5m_pct"):
            for value in (None, True, float("nan"), float("inf")):
                candidate = deepcopy(self.candidate(1.0))
                set_rolling_metric(candidate, key, value)
                with self.subTest(key=key, malformed=value):
                    self.assertEqual(assess_token(candidate)["gem_grade"], "WATCH")

    def test_unattested_recent_trade_sample_cannot_pass_strict_wallet_gate(self):
        from meme_researcher.decision import assess_token
        candidate = self.candidate(1.0)
        candidate["wallet_flow"]["flow_quality"]["feed_coverage_status"] = "unknown_recent_feed_may_be_truncated"
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("未证明完整覆盖5分钟窗口" in reason for reason in result["wallet_quality_gate"]["blockers"]))

    def test_wallet_gate_failure_reaches_decision_and_telegram_without_false_security_warning(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from datetime import datetime, timezone
        from meme_researcher.decision import build_decisions

        candidate = self.candidate(1.0)
        candidate.pop("wallet_flow")
        summary = build_decisions([candidate])
        self.assertEqual(summary["top_candidates"], [])
        self.assertTrue(any("独立钱包成交尚未核验" in row["reason"] for row in summary["diagnostics"]["top_blockers"]))
        self.assertTrue(any("独立钱包成交尚未核验" in row["blockers"][0] for row in summary["near_misses"]))
        self.assertFalse(any("合约安全尚未验证" in reason for reason in summary["near_misses"][0]["blockers"]))

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_candidate_alerts({
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "decision_summary": summary,
            }, Path(folder) / "sent.json")
        self.assertEqual(result["status"], "no_candidates")
        mocked.assert_not_called()

    def test_missing_independent_wallet_flow_never_reaches_strong_watch(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x.pop("wallet_flow")
        result = assess_token(x)
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertEqual(result["trade_action"], "不买")
        self.assertFalse(result["wallet_quality_gate"]["passed"])
        self.assertTrue(any("独立钱包成交尚未核验" in item for item in result["wallet_quality_gate"]["blockers"]))

    def test_incomplete_wallet_flow_sell_coverage_never_reaches_strong_watch(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x["wallet_flow"]["flow_quality"]["evidence_complete"] = False
        result = assess_token(x)
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertTrue(any("成交覆盖不完整" in item for item in result["wallet_quality_gate"]["blockers"]))

    def test_wallet_flow_sell_pressure_never_reaches_strong_watch(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x["wallet_flow"]["flow_quality"]["status"] = "SELL_PRESSURE"
        result = assess_token(x)
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertTrue(any("未形成健康买盘" in item for item in result["wallet_quality_gate"]["blockers"]))

    def test_creator_wallet_unknown_never_reaches_strong_watch(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x["wallet_flow"]["wallet_behavior"].pop("creator_wallet")
        result = assess_token(x)
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertTrue(any("创建者钱包地址未知" in item for item in result["wallet_quality_gate"]["blockers"]))

    def test_concentrated_early_buyer_never_reaches_strong_watch(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1.0)
        x["wallet_flow"]["flow_quality"]["top_buyer_token_share_5m_pct"] = 65
        result = assess_token(x)
        self.assertEqual(result["gem_grade"], "WATCH")
        self.assertTrue(any("买入过度集中" in item for item in result["wallet_quality_gate"]["blockers"]))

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

    def test_tokens_over_twelve_hours_are_never_recommended(self):
        from meme_researcher.decision import assess_token
        for age in (12.01, 24, 72):
            result = assess_token(self.candidate(age))
            self.assertNotEqual(result["decision"], "SHORTLIST")
            self.assertTrue(any("超过12小时硬性推荐上限" in item for item in result["objections"]))

    def test_two_to_twelve_hour_tokens_receive_full_recheck_not_early_bonus(self):
        from meme_researcher.decision import assess_token
        for age in (2.01, 6, 8, 12):
            result = assess_token(self.candidate(age))
            self.assertFalse(any("超过12小时硬性推荐上限" in item for item in result["objections"]))
            self.assertTrue(any("完整安全与当前买盘复核" in item for item in result["reasons"]))

    def test_unknown_age_is_never_early_recommended(self):
        from meme_researcher.decision import assess_token
        x = self.candidate(1)
        x["pool_age_hours"] = None
        self.assertNotEqual(assess_token(x)["decision"], "SHORTLIST")

    def test_one_to_fifteen_minute_pool_can_be_strictly_recommended(self):
        from meme_researcher.decision import assess_token
        result = assess_token(self.candidate(0.1))
        self.assertEqual(result["decision"], "SHORTLIST")
        self.assertEqual(result["trade_action"], "可考虑买入")
        self.assertTrue(any("1至15分钟极速早期筛选" in item for item in result["reasons"]))

    def test_under_one_minute_pool_stays_in_precheck_only(self):
        from meme_researcher.decision import assess_token
        result = assess_token(self.candidate(0.01))
        self.assertNotEqual(result["decision"], "SHORTLIST")
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("不足1分钟" in item for item in result["reasons"] + result["entry_momentum_blockers"]))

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
    def test_one_to_fifteen_minute_token_is_in_fast_early_radar(self):
        from meme_researcher.decision import classify_radar
        result = classify_radar({"pool_age_hours": 0.2, "liquidity_usd": 900, "volume_24h_usd": 100})
        self.assertEqual(result["radar_stage"], "FAST_EARLY")
        self.assertTrue(any("严格门槛" in item for item in result["radar_reasons"]))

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

    def test_verified_launch_time_waits_for_pool_identity_before_buy_path(self):
        from meme_researcher.decision import classify_radar, assess_token
        result = classify_radar({
            "token_age_hours": 0.1,
            "pool_age_hours": None,
            "liquidity_usd": None,
            "volume_24h_usd": None,
        })
        self.assertEqual(result["radar_stage"], "LAUNCH_PENDING_POOL")
        self.assertIn("交易池", result["radar_reasons"][0])
        decision = assess_token({
            "token_age_hours": 0.1, "pool_age_hours": None,
            "liquidity_usd": 100000, "volume_24h_usd": 500000,
            "buys_5m": 50, "sells_5m": 5, "buyers_5m": 40, "sellers_5m": 3,
            "sources": ["DexScreener", "GeckoTerminal"],
            "ave_risk_checked": True, "ave_security_complete": True,
            "security_checked_at": datetime.now(timezone.utc).isoformat(),
        })
        self.assertEqual(decision["trade_action"], "不买")
        self.assertNotEqual(decision["decision"], "SHORTLIST")

    def test_under_one_minute_verified_launch_with_unknown_pool_is_precheck_stage(self):
        from meme_researcher.decision import classify_radar
        result = classify_radar({"token_age_hours": 0.004, "pool_age_hours": None,
                                 "launchpad_discovered": True})
        self.assertEqual(result["radar_stage"], "ULTRA_NEW_PRECHECK")
        self.assertIn("真实交易池年龄尚未确认", result["radar_reasons"][0])

    def test_verified_launch_time_does_not_promote_to_early_active_without_pool_age(self):
        from meme_researcher.decision import classify_radar
        result = classify_radar({
            "token_age_hours": 1.0,
            "pool_age_hours": None,
            "liquidity_usd": 100000,
            "volume_24h_usd": 100000,
            "buys_24h": 100,
            "sells_24h": 100,
        })
        self.assertEqual(result["radar_stage"], "WATCH_NEEDS_DATA")
        self.assertNotEqual(result["radar_stage"], "EARLY_ACTIVE")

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


class AvePoolEvidenceIsolationTests(unittest.TestCase):
    def test_ave_token_metrics_never_fill_missing_exact_pool_metrics(self):
        from meme_researcher.pipeline import merge_ave_market_fields
        pooled = {
            "chain": "bsc", "token_address": "0xabc", "pair_address": "pool-a",
            "liquidity_usd": None, "volume_24h_usd": None, "buys_24h": None,
            "sells_24h": None, "price_usd": None,
        }
        ave = {
            "liquidity_usd": 50000, "volume_24h_usd": 90000,
            "buys_24h": 700, "sells_24h": 100, "price_usd": 0.01,
        }
        result = merge_ave_market_fields(pooled, ave)
        for field in ("liquidity_usd", "volume_24h_usd", "buys_24h", "sells_24h", "price_usd"):
            self.assertIsNone(result[field], field)
            self.assertEqual(result[f"ave_{field}"], ave[field], field)

    def test_ave_metrics_never_become_pool_evidence_without_pool_identity(self):
        from meme_researcher.pipeline import merge_ave_market_fields
        unpooled = {"pair_address": "", "liquidity_usd": 0, "volume_24h_usd": None}
        result = merge_ave_market_fields(unpooled, {"liquidity_usd": 50000, "volume_24h_usd": 90000})
        self.assertEqual(result["liquidity_usd"], 0)  # Preserve an explicitly observed zero.
        self.assertIsNone(result["volume_24h_usd"])
        self.assertEqual(result["ave_liquidity_usd"], 50000)
        self.assertEqual(result["ave_volume_24h_usd"], 90000)

    def test_ave_only_candidate_keeps_market_metrics_out_of_pool_fields(self):
        from meme_researcher.pipeline import merge_ave_market_fields
        candidate = {"pair_address": None, "price_usd": None, "liquidity_usd": None,
                     "volume_24h_usd": None, "buys_24h": None, "sells_24h": None}
        result = merge_ave_market_fields(candidate, {
            "price_usd": 0.01, "liquidity_usd": 50000, "volume_24h_usd": 90000,
            "buys_24h": 700, "sells_24h": 100,
        })
        for field in ("price_usd", "liquidity_usd", "volume_24h_usd", "buys_24h", "sells_24h"):
            self.assertIsNone(result[field], field)
            self.assertIsNotNone(result[f"ave_{field}"], field)


    def test_research_notifications_are_disabled_unless_strict_gold_candidate(self):
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.pipeline import send_research_alert_channels
        report = {"results": [], "golden_tracker": {}}
        with patch("meme_researcher.pipeline.send_no_recommendation_digest") as digest, \
             patch("meme_researcher.pipeline.send_supply_scarcity_alerts") as supply, \
             patch("meme_researcher.pipeline.send_x_public_signal_alerts") as social:
            send_research_alert_channels(report, Path("state"))
        digest.assert_not_called()
        supply.assert_not_called()
        social.assert_not_called()
        for name in ("no_recommendation_digest", "supply_scarcity_alerts", "x_public_signal_alerts"):
            self.assertEqual(report[name]["status"], "disabled_non_recommendation")
            self.assertEqual(report[name]["sent"], 0)

    def test_research_notifications_test_mode_also_sends_no_observation_alerts(self):
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.pipeline import send_research_alert_channels
        report = {"results": [], "golden_tracker": {}}
        with patch("meme_researcher.pipeline.send_no_recommendation_digest") as digest:
            send_research_alert_channels(report, Path("state"), test_mode=True)
        digest.assert_not_called()
        self.assertEqual(report["no_recommendation_digest"]["status"], "disabled_non_recommendation")

    def test_launchpad_market_enrichment_is_bounded_and_newest_first(self):
        from meme_researcher.pipeline import prioritize_launchpad_enrichment

        now = datetime.now(timezone.utc).timestamp()

        def launch(address, chain="bsc", age_seconds=60, source="Four.Meme"):
            row = {
                "chain": chain,
                "token_address": address,
                "launchpad": source,
                "launchpad_created_at": now - age_seconds,
                "sources": [source],
            }
            return row

        existing = {
            "chain": "bsc",
            "token_address": "ALREADY_INDEXED",
            "sources": ["DexScreener"],
        }
        rows = [
            launch("BSC_OLD", age_seconds=90 * 60),
            launch("BSC_MID", age_seconds=30 * 60),
            launch("BSC_NEW", age_seconds=60),
            launch("BSC_STALE", age_seconds=3 * 3600),
            {"chain": "bsc", "token_address": "BSC_NO_TIMESTAMP", "launchpad": "four.meme"},
            launch("BSC_NEW", age_seconds=60, source="Bags"),
            launch("ALREADY_INDEXED", age_seconds=20, source="Four.Meme"),
            launch("SOL_NEW", chain="solana", age_seconds=10, source="Pump.fun"),
        ]

        selected, stats = prioritize_launchpad_enrichment(
            rows, [existing], per_chain_limit=2, now_unix=now
        )

        bsc_selected = {
            row["token_address"] for row in selected if row["chain"] == "bsc"
        }
        self.assertEqual(bsc_selected, {"BSC_NEW", "BSC_MID"})
        self.assertEqual(
            {row["token_address"] for row in selected if row["chain"] == "solana"},
            {"SOL_NEW"},
        )
        self.assertEqual(stats["by_chain"]["bsc"]["eligible_unindexed"], 3)
        self.assertEqual(stats["by_chain"]["bsc"]["selected_for_market_lookup"], 2)
        self.assertEqual(stats["by_chain"]["bsc"]["deferred_by_budget"], 1)
        self.assertEqual(stats["already_indexed_merged"], 1)
        self.assertEqual(stats["duplicate_sources_merged"], 1)
        self.assertEqual(
            set(existing["launchpads"]), {"Four.Meme"}
        )
        newest = next(row for row in selected if row["token_address"] == "BSC_NEW")
        self.assertEqual(set(newest["launchpads"]), {"Bags", "Four.Meme"})

    def test_launchpad_enrichment_rotates_backlog_between_five_minute_scans(self):
        from meme_researcher.pipeline import prioritize_launchpad_enrichment

        now = datetime.now(timezone.utc).timestamp()
        rows = [
            {
                "chain": "solana",
                "token_address": f"Mint{i}",
                "launchpad": "Pump.fun",
                "launchpad_created_at": now - (20 + i * 10) * 60,
                "sources": ["Pump.fun"],
            }
            for i in range(5)
        ]

        first, first_stats = prioritize_launchpad_enrichment(
            rows, [], per_chain_limit=3, now_unix=now
        )
        second, second_stats = prioritize_launchpad_enrichment(
            rows, [], per_chain_limit=3, now_unix=now + 300
        )

        first_ids = {row["token_address"] for row in first}
        second_ids = {row["token_address"] for row in second}
        self.assertEqual(len(first_ids), 3)
        self.assertEqual(len(second_ids), 3)
        # The two newest leads remain in the fast lane; the third slot rotates.
        self.assertTrue({"Mint0", "Mint1"}.issubset(first_ids))
        self.assertTrue({"Mint0", "Mint1"}.issubset(second_ids))
        self.assertNotEqual(first_ids, second_ids)
        self.assertEqual(first_stats["by_chain"]["solana"]["rotating_backlog_selected"], 1)
        self.assertEqual(second_stats["by_chain"]["solana"]["rotating_backlog_selected"], 1)

    def test_launchpad_enrichment_rejects_old_and_undated_ledger_rows(self):
        from meme_researcher.pipeline import prioritize_launchpad_enrichment

        now = datetime.now(timezone.utc).timestamp()
        rows = [
            {
                "chain": "bsc",
                "token_address": "OLD_WITH_DISCOVERY_TIME",
                "launchpad_created_at": now - 6 * 3600,
                "launchpad_discovered_at": now - 60,
                "launchpad": "four.meme",
            },
            {
                "chain": "bsc",
                "token_address": "OLD_DISCOVERED",
                "launchpad_discovered_at": now - 3 * 3600,
                "launchpad": "four.meme",
            },
            {
                "chain": "bsc",
                "token_address": "NO_TIME",
                "launchpad": "four.meme",
            },
        ]
        selected, stats = prioritize_launchpad_enrichment(
            rows, [], per_chain_limit=10, now_unix=now
        )
        self.assertEqual(selected, [])
        self.assertEqual(stats["eligible_unindexed"], 0)
        self.assertEqual(stats["expired_or_invalid_timestamp"], 3)

    def test_social_launch_post_provenance_does_not_become_token_creation_time(self):
        candidate = {
            "chain": "solana", "token_address": "MintA",
            "token_created_at_unix": None, "token_age_hours": None,
        }
        launch = {
            "launchpad": "X public-account launch post",
            "launchpad_created_at": None,
            "launchpad_discovered_at": "2026-12-08T09:00:00+00:00",
            "social_signal_kind": "new_launch",
            "social_signal_handle": "founder",
            "social_signal_post_url": "https://x.com/founder/status/1",
            "social_signal_creation_time_note": "帖子发布时间不是代币创建时间",
        }
        merged = merge_launch_metadata(candidate, launch)
        self.assertEqual(merged["social_signal_handle"], "founder")
        self.assertEqual(merged["social_signal_post_url"], launch["social_signal_post_url"])
        self.assertIsNone(merged["token_created_at_unix"])
        self.assertIsNone(merged["token_age_hours"])
        self.assertEqual(merged["token_creation_time_status"], "unknown")



    def test_security_target_rotation_prevents_early_pool_starvation(self):
        from meme_researcher.pipeline import select_security_targets

        rows = [
            {
                "chain": "solana",
                "token_address": f"EARLY_{index}",
                "pool_age_hours": 0.05 + index / 100,
                "liquidity_usd": 100_000 - index * 1000,
                "volume_5m_usd": 10_000 - index * 100,
            }
            for index in range(6)
        ]
        first = select_security_targets(
            rows, per_chain_limit=3, newborn_limit=0, scan_slot=0
        )
        second = select_security_targets(
            rows, per_chain_limit=3, newborn_limit=0, scan_slot=1
        )
        third = select_security_targets(
            rows, per_chain_limit=3, newborn_limit=0, scan_slot=2
        )
        first_ids = [row["token_address"] for row in first]
        second_ids = [row["token_address"] for row in second]
        third_ids = [row["token_address"] for row in third]

        self.assertEqual(first_ids, ["EARLY_0", "EARLY_1", "EARLY_2"])
        self.assertEqual(second_ids, ["EARLY_0", "EARLY_2", "EARLY_3"])
        self.assertEqual(third_ids, ["EARLY_0", "EARLY_3", "EARLY_4"])
        self.assertEqual(len(set(first_ids + second_ids + third_ids)), 5)

    def test_security_target_rotation_keeps_top_newborn_and_rotates_remaining(self):
        from meme_researcher.pipeline import select_security_targets

        rows = [
            {
                "chain": "bsc",
                "token_address": f"NEW_{index}",
                "pool_age_hours": 0.005 + index / 1000,
                "liquidity_usd": 100_000 - index * 1000,
                "volume_5m_usd": 20_000 - index * 100,
                "buyers_5m": 20 - index,
            }
            for index in range(5)
        ]
        first = select_security_targets(
            rows, per_chain_limit=2, newborn_limit=2, scan_slot=0
        )
        second = select_security_targets(
            rows, per_chain_limit=2, newborn_limit=2, scan_slot=1
        )
        self.assertEqual(
            [row["token_address"] for row in first], ["NEW_0", "NEW_1"]
        )
        self.assertEqual(
            [row["token_address"] for row in second], ["NEW_0", "NEW_2"]
        )

    def test_gecko_trending_budget_keeps_solana_fresh_and_rotates_evm_chains(self):
        from meme_researcher.pipeline import select_gecko_trending_chains

        self.assertEqual(select_gecko_trending_chains(0), ("solana", "bsc"))
        self.assertEqual(select_gecko_trending_chains(1), ("solana", "base"))
        self.assertEqual(select_gecko_trending_chains(2), ("solana", "ethereum"))
        self.assertEqual(select_gecko_trending_chains(3), ("solana", "bsc"))


class ExpandedSecurityWindowRegressionTests(unittest.TestCase):
    def test_security_rotation_can_cover_fresh_pools_up_to_twelve_hours(self):
        from meme_researcher.pipeline import select_security_targets

        rows = [
            {"chain": "solana", "token_address": "VERY_NEW", "pool_age_hours": 0.02},
            {"chain": "solana", "token_address": "MID_WINDOW", "pool_age_hours": 8.0},
            {"chain": "solana", "token_address": "STALE", "pool_age_hours": 12.01},
        ]
        selected = select_security_targets(
            rows, per_chain_limit=5, newborn_limit=2, max_pool_age_hours=12.0
        )
        identities = {row["token_address"] for row in selected}
        self.assertIn("VERY_NEW", identities)
        self.assertIn("MID_WINDOW", identities)
        self.assertNotIn("STALE", identities)

    def test_security_window_default_remains_two_hours(self):
        from meme_researcher.pipeline import select_security_targets

        rows = [
            {"chain": "solana", "token_address": "FRESH", "pool_age_hours": 0.5},
            {"chain": "solana", "token_address": "OLDER", "pool_age_hours": 3.0},
        ]
        selected = select_security_targets(rows)
        self.assertEqual([row["token_address"] for row in selected], ["FRESH"])


class SecurityRotationCoverageAndDedupRegressionTests(unittest.TestCase):
    def test_unknown_pool_age_lane_uses_more_budget_without_starving_newborn_or_verified_pool(self):
        from meme_researcher.pipeline import select_security_targets

        rows = [
            {"chain": "base", "token_address": f"NEW_{i}",
             "launchpad_discovered": True, "token_age_hours": 0.001 + i / 10000,
             "pool_age_hours": None}
            for i in range(2)
        ]
        rows += [
            {"chain": "base", "token_address": f"EARLY_{i}",
             "pool_age_hours": 0.05 + i / 100}
            for i in range(3)
        ]
        rows += [
            {"chain": "base", "token_address": f"UNKNOWN_{i}",
             "pool_age_hours": None, "token_age_hours": 0.1 + i / 100,
             "source_count": 2, "sources": ["AVE", "Binance Web3"]}
            for i in range(10)
        ]

        selected = select_security_targets(
            rows, per_chain_limit=8, newborn_limit=2, scan_slot=0,
            max_pool_age_hours=12.0,
        )
        lanes = [row["security_precheck_lane"] for row in selected]
        self.assertEqual(len(selected), 8)
        self.assertEqual(lanes.count("newborn_launch"), 2)
        self.assertEqual(lanes.count("unknown_pool_age_professional_source"), 5)
        self.assertEqual(lanes.count("verified_young_pool"), 1)
        self.assertTrue(all(
            row["pool_age_hours"] is None
            for row in selected
            if row["security_precheck_lane"] == "unknown_pool_age_professional_source"
        ))

    def test_sibling_pools_for_one_contract_are_deduplicated_and_source_evidence_merged(self):
        from meme_researcher.pipeline import (
            select_security_targets, build_security_rotation_audit,
        )

        rows = [
            {"chain": "solana", "token_address": "SAME_MINT",
             "pair_address": "POOL_A", "pool_age_hours": None,
             "token_age_hours": 0.1, "source_count": 1,
             "sources": ["Binance Web3"], "binance_web3_boards": ["meme_rush_new"]},
            {"chain": "solana", "token_address": "SAME_MINT",
             "pair_address": "POOL_B", "pool_age_hours": None,
             "ave_listing_age_hours": 0.2, "source_count": 1,
             "sources": ["AVE"], "ave_source_topics": ["trending:solana"]},
        ]
        selected = select_security_targets(
            rows, per_chain_limit=8, newborn_limit=2, scan_slot=0,
            max_pool_age_hours=12.0,
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["token_address"], "SAME_MINT")
        self.assertEqual(set(selected[0]["sources"]), {"AVE", "Binance Web3"})
        self.assertEqual(selected[0]["source_count"], 2)
        self.assertIsNone(selected[0]["pool_age_hours"])

        audit = build_security_rotation_audit(rows, selected)
        solana = audit["by_chain"]["solana"]
        self.assertEqual(solana["unknown_pool_age_eligible_count"], 1)
        self.assertEqual(solana["unknown_pool_age_selected_count"], 1)
        self.assertEqual(solana["unknown_pool_age_deferred_count"], 0)

class SolanaSecurityProviderCoverageTests(unittest.TestCase):
    def test_unconfigured_provider_is_not_counted_as_a_security_check(self):
        from meme_researcher.pipeline import _record_security_provider_result

        results = []
        counters = {"RugCheck": 0, "GoPlusSolanaBeta": 0, "SolanaRPC": 0}
        _record_security_provider_result(
            results, counters, "RugCheck",
            {"provider": "RugCheck", "checked": True, "status": "partial"},
        )
        _record_security_provider_result(
            results, counters, "GoPlusSolanaBeta",
            {"provider": "GoPlusSolanaBeta", "checked": False, "status": "not_configured"},
        )
        _record_security_provider_result(
            results, counters, "SolanaRPC",
            {"provider": "SolanaRPC", "checked": True, "status": "partial"},
        )

        self.assertEqual(counters, {"RugCheck": 1, "GoPlusSolanaBeta": 0, "SolanaRPC": 1})
        self.assertEqual(len(results), 3)

    def test_solana_status_does_not_claim_unconfigured_goplus_was_checked(self):
        from meme_researcher.pipeline import _solana_security_coverage_status

        status = _solana_security_coverage_status([
            ("RugCheck", {"checked": True, "status": "partial"}),
            ("GoPlusSolanaBeta", {"checked": False, "status": "not_configured"}),
            ("SolanaRPC", {"checked": True, "status": "partial"}),
        ])

        self.assertIn("RugCheck 与 Solana RPC", status)
        self.assertNotIn("GoPlus Solana Beta 均已返回", status)

    def test_no_valid_solana_provider_report_means_unknown_status(self):
        from meme_researcher.pipeline import _solana_security_coverage_status

        status = _solana_security_coverage_status([
            ("GoPlusSolanaBeta", {"checked": False, "status": "not_configured"}),
        ])

        self.assertIn("安全状态未知", status)

