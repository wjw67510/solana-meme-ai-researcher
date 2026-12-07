import unittest

from meme_researcher.wallet_flow import analyze_early_wallet_flow


class EarlyWalletFlowTests(unittest.TestCase):
    def test_counts_unique_buyers_and_time_windows(self):
        rows = [
            {"timestamp": 1001, "slot": 501, "buyer_wallet": "A", "token_delta": 10},
            {"timestamp": 1002, "slot": 502, "buyer_wallet": "A", "token_delta": 5},
            {"timestamp": 1061, "slot": 502, "buyer_wallet": "B", "token_delta": 7},
            {"timestamp": 1299, "slot": 504, "buyer_wallet": "C", "token_delta": 9},
        ]
        result = analyze_early_wallet_flow(rows, 1000, launch_slot=500)
        self.assertEqual(result["windows"]["1m"]["independent_buyers"], 1)
        self.assertEqual(result["windows"]["3m"]["independent_buyers"], 2)
        self.assertEqual(result["windows"]["5m"]["independent_buyers"], 3)
        self.assertEqual(result["sniper_wallets_first_3_slots"], ["A", "B"])

    def test_first_observed_buyer_slots_are_not_claimed_as_verified_snipers(self):
        rows = [
            {"timestamp": 1001, "slot": 701, "buyer_wallet": "A", "token_delta": 1},
            {"timestamp": 1002, "slot": 702, "buyer_wallet": "B", "token_delta": 1},
            {"timestamp": 1003, "slot": 703, "buyer_wallet": "C", "token_delta": 1},
        ]
        result = analyze_early_wallet_flow(rows, 1000, launch_slot=None)
        self.assertEqual(result["early_buyers_first_3_observed_slots"], ["A", "B", "C"])
        self.assertIsNone(result["sniper_wallets_first_3_slots"])
        self.assertEqual(result["first_three_slot_basis"], "first_observed_buy_slot")

    def test_unique_buyers_five_minutes_excludes_later_buys(self):
        rows = [
            {"timestamp": 1001, "slot": 1, "buyer_wallet": "A", "token_delta": 1},
            {"timestamp": 1002, "slot": 2, "buyer_wallet": "B", "token_delta": 1},
            {"timestamp": 1400, "slot": 20, "buyer_wallet": "C", "token_delta": 1},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["unique_buyers_5m"], 2)

    def test_missing_actual_launch_slot_remains_missing_when_buy_slots_exist(self):
        rows = [
            {"timestamp": 1001, "slot": 701, "buyer_wallet": "A", "token_delta": 1},
        ]
        result = analyze_early_wallet_flow(rows, 1000, launch_slot=None)
        self.assertIn("launch_slot", result["missing"])
        self.assertIsNone(result["sniper_wallets_first_3_slots"])

    def test_creator_funding_and_shared_funder_are_explicit_edges_only(self):
        rows = [
            {"timestamp": 1001, "slot": 11, "buyer_wallet": "A", "token_delta": 1,
             "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.2, "timestamp": 1000, "signature": "sig-a"}]},
            {"timestamp": 1002, "slot": 12, "buyer_wallet": "B", "token_delta": 1,
             "native_transfers": [{"source": "CREATOR", "destination": "B", "amount": 0.2, "timestamp": 1000, "signature": "sig-b"}]},
            {"timestamp": 1003, "slot": 13, "buyer_wallet": "C", "token_delta": 1,
             "native_transfers": [{"source": "FUNDER", "destination": "C", "amount": 0.1, "timestamp": 1000, "signature": "sig-c"}]},
            {"timestamp": 1004, "slot": 14, "buyer_wallet": "D", "token_delta": 1,
             "native_transfers": [{"source": "FUNDER", "destination": "D", "amount": 0.1, "timestamp": 1000, "signature": "sig-d"}]},
        ]
        result = analyze_early_wallet_flow(rows, 1000, launch_slot=10, creator_wallet="CREATOR")
        self.assertEqual(result["creator_funded_wallets"], ["A", "B"])
        self.assertEqual(result["shared_funder_clusters"], {"CREATOR": ["A", "B"], "FUNDER": ["C", "D"]})

    def test_creator_funded_early_buyers_who_later_sell_are_identified_by_direct_transfer(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100,
             "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.5, "timestamp": 1000, "signature": "sig-a"}]},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 100,
             "native_transfers": [{"source": "CREATOR", "destination": "B", "amount": 0.5, "timestamp": 1000, "signature": "sig-b"}]},
            {"timestamp": 1003, "wallet_address": "C", "side": "buy", "token_delta": 100,
             "native_transfers": [{"source": "FUNDER", "destination": "C", "amount": 0.2, "timestamp": 1000, "signature": "sig-c"}]},
            {"timestamp": 1300, "wallet_address": "A", "side": "sell", "token_delta": 30},
            {"timestamp": 1301, "wallet_address": "B", "side": "sell", "token_delta": 40},
        ]
        result = analyze_early_wallet_flow(rows, 1000, creator_wallet="CREATOR")
        behavior = result["wallet_behavior"]
        self.assertEqual(behavior["creator_funded_early_buyers"], ["A", "B"])
        self.assertEqual(behavior["creator_funded_early_buyers_that_sold"], ["A", "B"])
        self.assertEqual(behavior["shared_funder_early_seller_clusters"], {"CREATOR": ["A", "B"]})
        self.assertEqual(behavior["funding_link_status"], "observed")
        self.assertEqual(behavior["decoded_native_transfer_rows"], 3)
        self.assertNotIn("decoded_native_transfers", result["missing"])

    def test_funding_edges_without_signature_or_timestamp_are_not_evidence(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 1,
             "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.5,
                                   "timestamp": 1000}]},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 1,
             "native_transfers": [{"source": "CREATOR", "destination": "B", "amount": 0.5,
                                   "signature": "sig-b"}]},
        ]
        behavior = analyze_early_wallet_flow(rows, 1000, creator_wallet="CREATOR")["wallet_behavior"]
        self.assertEqual(behavior["decoded_native_transfer_rows"], 0)
        self.assertEqual(behavior["creator_funded_early_buyers"], [])
        self.assertEqual(behavior["funding_link_status"], "unknown_no_decoded_native_transfers")

    def test_funding_transfer_after_associated_buy_is_rejected(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 1,
             "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.5,
                                   "timestamp": 1002, "signature": "future-funding"}]},
        ]
        behavior = analyze_early_wallet_flow(rows, 1000, creator_wallet="CREATOR")["wallet_behavior"]
        self.assertEqual(behavior["decoded_native_transfer_rows"], 0)
        self.assertEqual(behavior["creator_funded_early_buyers"], [])

    def test_rejected_funding_edges_are_reported_as_missing_evidence(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 1,
             "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.5,
                                   "timestamp": 1000}]},
        ], 1000, creator_wallet="CREATOR")
        self.assertEqual(result["wallet_behavior"]["decoded_native_transfer_rows"], 0)
        self.assertEqual(result["wallet_behavior"]["funding_link_status"], "unknown_no_decoded_native_transfers")
        self.assertIn("decoded_native_transfers", result["missing"])

    def test_valid_funding_edges_cover_24_hour_window_boundaries(self):
        for transfer_ts in (92800, 13600):
            with self.subTest(transfer_timestamp=transfer_ts):
                result = analyze_early_wallet_flow([
                    {"timestamp": 100000, "wallet_address": "A", "side": "buy", "token_delta": 1,
                     "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.5,
                                           "timestamp": transfer_ts, "signature": f"sig-{transfer_ts}"}]},
                ], 100000, creator_wallet="CREATOR")
                self.assertEqual(result["wallet_behavior"]["decoded_native_transfer_rows"], 1)
                self.assertEqual(result["creator_funded_wallets"], ["A"])
                self.assertNotIn("decoded_native_transfers", result["missing"])

    def test_funding_edges_outside_24_hour_window_are_rejected(self):
        for transfer_ts in (13599, 100000, 100001):
            with self.subTest(transfer_timestamp=transfer_ts):
                result = analyze_early_wallet_flow([
                    {"timestamp": 100000, "wallet_address": "A", "side": "buy", "token_delta": 1,
                     "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.5,
                                           "timestamp": transfer_ts, "signature": f"sig-{transfer_ts}"}]},
                ], 100000, creator_wallet="CREATOR")
                self.assertEqual(result["wallet_behavior"]["decoded_native_transfer_rows"], 0)
                self.assertEqual(result["creator_funded_wallets"], [])
                self.assertIn("decoded_native_transfers", result["missing"])

    def test_malformed_funding_timestamps_are_rejected(self):
        for transfer_ts in (float("nan"), float("inf"), float("-inf"), "not-a-time", 10 ** 400):
            with self.subTest(transfer_timestamp=transfer_ts):
                result = analyze_early_wallet_flow([
                    {"timestamp": 100000, "wallet_address": "A", "side": "buy", "token_delta": 1,
                     "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.5,
                                           "timestamp": transfer_ts, "signature": "bad-time"}]},
                ], 100000, creator_wallet="CREATOR")
                self.assertEqual(result["wallet_behavior"]["decoded_native_transfer_rows"], 0)
                self.assertEqual(result["creator_funded_wallets"], [])
                self.assertIn("decoded_native_transfers", result["missing"])

    def test_funding_transfer_older_than_24_hours_is_not_linked(self):
        rows = [
            {"timestamp": 100000, "wallet_address": "A", "side": "buy", "token_delta": 1,
             "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.5,
                                   "timestamp": 1000, "signature": "stale-funding"}]},
        ]
        behavior = analyze_early_wallet_flow(rows, 1000, creator_wallet="CREATOR")["wallet_behavior"]
        self.assertEqual(behavior["decoded_native_transfer_rows"], 0)
        self.assertEqual(behavior["creator_funded_early_buyers"], [])

    def test_funding_relationships_are_unknown_without_decoded_transfer_evidence(self):
        result = analyze_early_wallet_flow(
            [{"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 1}],
            1000,
        )
        behavior = result["wallet_behavior"]
        self.assertEqual(behavior["funding_link_status"], "unknown_no_decoded_native_transfers")
        self.assertEqual(behavior["creator_funded_early_buyers"], [])
        self.assertEqual(behavior["shared_funder_early_seller_clusters"], {})

    def test_repeat_buyers_are_counted_per_wallet_inside_each_window(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10},
            {"timestamp": 1002, "wallet_address": "A", "side": "buy", "token_delta": 5},
            {"timestamp": 1065, "wallet_address": "B", "side": "buy", "token_delta": 7},
            {"timestamp": 1070, "wallet_address": "B", "side": "buy", "token_delta": 3},
            {"timestamp": 1299, "wallet_address": "C", "side": "buy", "token_delta": 2},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        one_minute = result["windows"]["1m"]
        five_minutes = result["windows"]["5m"]
        self.assertEqual(one_minute["repeat_buyers"], 1)
        self.assertEqual(one_minute["repeat_buy_transactions"], 1)
        self.assertEqual(five_minutes["repeat_buyers"], 2)
        self.assertEqual(five_minutes["repeat_buy_transactions"], 2)
        self.assertEqual(five_minutes["repeat_buyer_rate_pct"], 66.67)

    def test_early_buyer_repeat_buy_and_rebuy_after_sell_are_reported_without_claiming_holding(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 10},
            {"timestamp": 1100, "wallet_address": "A", "side": "sell", "token_delta": 3},
            {"timestamp": 1200, "wallet_address": "A", "side": "buy", "token_delta": 2},
        ]
        behavior = analyze_early_wallet_flow(rows, 1000)["wallet_behavior"]
        self.assertEqual(behavior["early_buyer_repeat_buyer_count"], 1)
        self.assertEqual(behavior["early_buyer_repeat_buy_transactions"], 1)
        self.assertEqual(behavior["early_buyer_rebuy_after_sell_wallets"], ["A"])
        self.assertEqual(behavior["early_buyer_observed_sell_rate_pct"], 50.0)
        self.assertIn("不等于仍持有", behavior["early_buyer_quality_note"])

    def test_repeated_funding_edges_are_deduplicated_across_trade_rows(self):
        edge = {
            "signature": "funding-signature",
            "source": "FUNDER",
            "destination": "A",
            "amount": 0.25,
            "lamports": 250000000,
            "timestamp": 999,
        }
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10, "native_transfers": [edge]},
            {"timestamp": 1002, "wallet_address": "A", "side": "buy", "token_delta": 5, "native_transfers": [edge]},
        ]
        behavior = analyze_early_wallet_flow(rows, 1000)["wallet_behavior"]
        self.assertEqual(behavior["decoded_native_transfer_rows"], 1)
        self.assertEqual(behavior["funding_link_status"], "observed")
        self.assertEqual(behavior["creator_funded_early_buyers"], [])

    def test_liquidity_delta_requires_two_valid_observations(self):
        result = analyze_early_wallet_flow(
            [], 1000, liquidity_observations=[
                {"timestamp": 1001, "liquidity_usd": 1000},
                {"timestamp": 1010, "liquidity_usd": 1250},
            ],
        )
        self.assertEqual(result["liquidity_change_pct"], 25.0)
        self.assertEqual(result["status"], "no_verified_pool_swaps")

    def test_invalid_or_failed_transactions_are_ignored(self):
        rows = [
            {"timestamp": 1001, "slot": 1, "buyer_wallet": "A", "token_delta": 2, "error": "failed"},
            {"timestamp": 999, "slot": 2, "buyer_wallet": "B", "token_delta": 3},
            {"timestamp": 1002, "slot": 3, "buyer_wallet": "C", "token_delta": -1},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["unique_buyers_5m"], 0)
        self.assertEqual(result["status"], "no_verified_pool_swaps")

    def test_early_buyer_concentration_reports_transaction_and_token_amount_shares(self):
        rows = [
            {"timestamp": 1001, "slot": 1, "buyer_wallet": "A", "token_delta": 90},
            {"timestamp": 1002, "slot": 2, "buyer_wallet": "A", "token_delta": 10},
            {"timestamp": 1003, "slot": 3, "buyer_wallet": "B", "token_delta": 50},
            {"timestamp": 1004, "slot": 4, "buyer_wallet": "C", "token_delta": 50},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        concentration = result["windows"]["5m"]["buy_transaction_concentration"]
        amount_concentration = result["windows"]["5m"]["token_amount_concentration"]
        self.assertEqual(concentration["top1_share_pct"], 50.0)
        self.assertEqual(concentration["top3_share_pct"], 100.0)
        self.assertEqual(amount_concentration["top1_share_pct"], 50.0)
        self.assertAlmostEqual(concentration["hhi"], 0.375)
        self.assertIn("不代表钱包属于同一人", result["windows"]["5m"]["concentration_note"])

    def test_explicit_sell_swaps_are_counted_separately_and_net_flow_is_correct(self):
        rows = [
            {"timestamp": 1001, "slot": 1, "wallet_address": "A", "side": "buy", "token_delta": 100},
            {"timestamp": 1002, "slot": 2, "wallet_address": "B", "side": "buy", "token_delta": 50},
            {"timestamp": 1003, "slot": 3, "wallet_address": "A", "side": "sell", "token_delta": 40},
            {"timestamp": 1004, "slot": 4, "wallet_address": "C", "side": "sell", "token_delta": 10},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        flow = result["windows"]["5m"]
        self.assertEqual(flow["buy_transactions"], 2)
        self.assertEqual(flow["sell_transactions"], 2)
        self.assertEqual(flow["independent_buyers"], 2)
        self.assertEqual(flow["independent_sellers"], 2)
        self.assertEqual(flow["buy_token_amount"], 150)
        self.assertEqual(flow["sell_token_amount"], 50)
        self.assertEqual(flow["net_buy_token_amount"], 100)
        self.assertEqual(flow["buy_sell_amount_ratio"], 3.0)
        self.assertEqual(result["unique_sellers_5m"], 2)

    def test_later_sells_are_linked_only_to_exact_early_buyer_wallets(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "EARLY", "side": "buy", "token_delta": 100},
            {"timestamp": 1002, "wallet_address": "OTHER", "side": "buy", "token_delta": 50},
            {"timestamp": 1301, "wallet_address": "EARLY", "side": "sell", "token_delta": 30},
            {"timestamp": 1302, "wallet_address": "LATE_ONLY", "side": "sell", "token_delta": 20},
            {"timestamp": 1400, "wallet_address": "EARLY", "side": "sell", "token_delta": 10},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        behavior = result["wallet_behavior"]
        self.assertEqual(behavior["early_buyer_wallets_in_first_5m"], 2)
        self.assertEqual(behavior["early_buyers_with_later_observed_sells"], 1)
        self.assertEqual(behavior["early_buyer_later_sells"][0]["wallet_address"], "EARLY")
        self.assertEqual(behavior["early_buyer_later_sells"][0]["later_sell_transactions"], 2)
        self.assertEqual(behavior["early_buyer_later_sells"][0]["later_sell_token_amount"], 40)

    def test_creator_sells_require_exact_explicit_creator_address(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "CREATOR", "side": "sell", "token_delta": 25},
            {"timestamp": 1002, "wallet_address": "NOT_CREATOR", "side": "sell", "token_delta": 99},
        ]
        result = analyze_early_wallet_flow(rows, 1000, creator_wallet="CREATOR")
        behavior = result["wallet_behavior"]
        self.assertEqual(behavior["creator_sell_status"], "observed")
        self.assertEqual(behavior["creator_sell_transactions"], 1)
        self.assertEqual(behavior["creator_sell_token_amount"], 25)

    def test_missing_creator_wallet_keeps_creator_sell_status_unknown(self):
        result = analyze_early_wallet_flow(
            [{"timestamp": 1001, "wallet_address": "A", "side": "sell", "token_delta": 1}],
            1000,
        )
        self.assertEqual(result["wallet_behavior"]["creator_sell_status"], "unknown_no_creator_wallet")
        self.assertIsNone(result["wallet_behavior"]["creator_sell_token_amount"])

    def test_unknown_swap_kinds_and_failed_rows_are_not_counted_as_sells(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "transfer", "token_delta": 20},
            {"timestamp": 1002, "wallet_address": "B", "side": "sell", "token_delta": 20, "error": "failed"},
            {"timestamp": 1003, "wallet_address": "C", "side": "buy", "token_delta": 10},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["windows"]["5m"]["sell_transactions"], 0)
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 1)
        self.assertIn("verified_sell_swaps", result["missing"])

    def test_sell_only_window_does_not_count_sellers_as_buyers(self):
        rows = [{"timestamp": 1001, "wallet_address": "S", "side": "sell", "token_delta": 12}]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["unique_buyers_5m"], 0)
        self.assertEqual(result["unique_sellers_5m"], 1)
        self.assertEqual(result["status"], "sell_only")
        self.assertEqual(result["windows"]["5m"]["buy_sell_amount_ratio"], 0.0)

    def test_flow_quality_flags_sell_pressure_when_verified_sell_volume_dominates(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 10},
            {"timestamp": 1003, "wallet_address": "C", "side": "buy", "token_delta": 5},
            {"timestamp": 1004, "wallet_address": "D", "side": "sell", "token_delta": 40},
            {"timestamp": 1005, "wallet_address": "E", "side": "sell", "token_delta": 10},
        ]
        quality = analyze_early_wallet_flow(rows, 1000)["flow_quality"]
        self.assertEqual(quality["status"], "SELL_PRESSURE")
        self.assertEqual(quality["buy_sell_amount_ratio_5m"], 0.5)
        self.assertTrue(quality["evidence_complete"])
        self.assertTrue(any("卖出代币数量超过买入" in flag for flag in quality["flags"]))

    def test_flow_quality_does_not_treat_missing_sells_as_zero_risk(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 10},
            {"timestamp": 1003, "wallet_address": "C", "side": "buy", "token_delta": 10},
        ]
        quality = analyze_early_wallet_flow(rows, 1000)["flow_quality"]
        self.assertEqual(quality["status"], "INSUFFICIENT_EVIDENCE")
        self.assertFalse(quality["evidence_complete"])
        self.assertEqual(quality["buy_sell_amount_ratio_5m"], "no_observed_sells")
        self.assertTrue(any("卖压未知" in flag for flag in quality["flags"]))

    def test_flow_quality_marks_concentrated_buys_instead_of_calling_them_strong(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 90},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 10},
            {"timestamp": 1003, "wallet_address": "C", "side": "buy", "token_delta": 10},
            {"timestamp": 1004, "wallet_address": "D", "side": "sell", "token_delta": 5},
        ]
        quality = analyze_early_wallet_flow(rows, 1000)["flow_quality"]
        self.assertEqual(quality["status"], "CONCENTRATED_BUYS")
        self.assertEqual(quality["top_buyer_token_share_5m_pct"], 81.82)

    def test_flow_quality_reports_buyer_growth_only_from_observed_unique_addresses(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 1},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 1},
            {"timestamp": 1061, "wallet_address": "C", "side": "buy", "token_delta": 1},
            {"timestamp": 1181, "wallet_address": "D", "side": "buy", "token_delta": 1},
            {"timestamp": 1182, "wallet_address": "E", "side": "sell", "token_delta": 1},
        ]
        quality = analyze_early_wallet_flow(rows, 1000)["flow_quality"]
        self.assertEqual(quality["unique_buyers_1m"], 2)
        self.assertEqual(quality["unique_buyers_5m"], 4)
        self.assertEqual(quality["unique_buyer_growth_1m_to_5m_pct"], 100.0)


    def test_empty_window_concentration_is_unknown_not_zero(self):
        result = analyze_early_wallet_flow([], 1000)
        concentration = result["windows"]["1m"]["buy_transaction_concentration"]
        self.assertIsNone(concentration["top1_share_pct"])
        self.assertIsNone(concentration["hhi"])


class SwapEventDeduplicationTests(unittest.TestCase):
    def test_duplicate_event_id_is_counted_once_in_flow_metrics(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10, "signature": "SIG1", "event_id": "evt-1"},
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10, "signature": "SIG1", "event_id": "evt-1"},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 5, "signature": "SIG2", "log_index": 7},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        flow = result["windows"]["5m"]
        coverage = result["observation_coverage"]
        self.assertEqual(flow["buy_transactions"], 2)
        self.assertEqual(flow["buy_token_amount"], 15)
        self.assertEqual(flow["independent_buyers"], 2)
        self.assertEqual(coverage["source_rows_received"], 3)
        self.assertEqual(coverage["valid_swap_rows_before_dedup"], 3)
        self.assertEqual(coverage["unique_swap_rows_counted"], 2)
        self.assertEqual(coverage["duplicate_swap_events_removed"], 1)

    def test_signature_and_log_index_deduplicate_but_missing_event_ids_are_retained(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 4, "signature": "SIG", "log_index": 3},
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 4, "signature": "SIG", "log_index": 3},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 6},
            {"timestamp": 1003, "wallet_address": "B", "side": "buy", "token_delta": 6},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        coverage = result["observation_coverage"]
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 3)
        self.assertEqual(coverage["duplicate_swap_events_removed"], 1)
        self.assertEqual(coverage["valid_rows_without_stable_event_id_retained"], 2)

    def test_coverage_metadata_does_not_claim_complete_window_coverage(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 1},
            {"timestamp": 1121, "wallet_address": "B", "side": "sell", "token_delta": 1},
        ], 1000)
        coverage = result["observation_coverage"]
        self.assertEqual(coverage["observed_trade_span_seconds"], 120)
        self.assertIn("不能据此证明完整覆盖", coverage["coverage_note"])


    def test_early_buyer_sell_followup_records_explicit_sells_and_latency_by_window(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "EARLY", "side": "buy", "token_delta": 100},
            {"timestamp": 1100, "wallet_address": "EARLY", "side": "sell", "token_delta": 25},
            {"timestamp": 1400, "wallet_address": "OTHER", "side": "buy", "token_delta": 1},
        ]
        behavior = analyze_early_wallet_flow(rows, 1000)["wallet_behavior"]
        followup = behavior["early_buyer_sell_followup_windows"][0]["horizons"]
        self.assertEqual(followup["5m"]["status"], "sell_observed")
        self.assertEqual(followup["5m"]["sell_transactions"], 1)
        self.assertEqual(followup["5m"]["first_sell_latency_seconds"], 99)
        self.assertEqual(followup["5m"]["sell_amount_vs_early_buy_pct"], 25.0)
        self.assertEqual(followup["15m"]["status"], "sell_observed")

    def test_no_sell_is_only_reported_when_returned_feed_reaches_window_end(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "EARLY", "side": "buy", "token_delta": 100},
            {"timestamp": 1302, "wallet_address": "OTHER", "side": "buy", "token_delta": 1},
            {"timestamp": 1303, "wallet_address": "EARLY", "side": "transfer", "token_delta": 99},
        ]
        behavior = analyze_early_wallet_flow(rows, 1000)["wallet_behavior"]
        followup = behavior["early_buyer_sell_followup_windows"][0]["horizons"]
        self.assertEqual(followup["5m"]["status"], "no_sell_observed_in_returned_feed")
        self.assertEqual(followup["5m"]["sell_transactions"], 0)
        self.assertIsNone(followup["5m"]["sell_amount_vs_early_buy_pct"])
        self.assertEqual(followup["15m"]["status"], "awaiting_window")
        self.assertIn("不证明完整成交覆盖、未卖出或仍持有", behavior["sell_followup_note"])

    def test_later_sell_is_assigned_only_to_windows_it_falls_inside(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "EARLY", "side": "buy", "token_delta": 100},
            {"timestamp": 2000, "wallet_address": "EARLY", "side": "sell", "token_delta": 40},
            {"timestamp": 2001, "wallet_address": "OTHER", "side": "buy", "token_delta": 1},
        ]
        followup = analyze_early_wallet_flow(rows, 1000)["wallet_behavior"]["early_buyer_sell_followup_windows"][0]["horizons"]
        self.assertEqual(followup["5m"]["status"], "no_sell_observed_in_returned_feed")
        self.assertEqual(followup["15m"]["status"], "no_sell_observed_in_returned_feed")
        self.assertEqual(followup["1h"]["status"], "sell_observed")
        self.assertEqual(followup["1h"]["sell_token_amount"], 40)
        self.assertEqual(followup["6h"]["status"], "sell_observed")

    def test_price_decline_or_transfer_never_becomes_a_verified_wallet_sell(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "EARLY", "side": "buy", "token_delta": 100},
            {"timestamp": 1302, "wallet_address": "OTHER", "side": "buy", "token_delta": 1,
             "price_usd": 0.01, "price_change_pct": -90},
            {"timestamp": 1303, "wallet_address": "EARLY", "side": "transfer", "token_delta": 100},
        ]
        behavior = analyze_early_wallet_flow(rows, 1000)["wallet_behavior"]
        followup = behavior["early_buyer_sell_followup_windows"][0]["horizons"]
        self.assertEqual(followup["5m"]["status"], "no_sell_observed_in_returned_feed")
        self.assertEqual(followup["5m"]["sell_transactions"], 0)
        self.assertEqual(behavior["early_buyers_with_later_observed_sells"], 0)


    def test_risk_timeline_aligns_liquidity_price_and_verified_sells(self):
        result = analyze_early_wallet_flow(
            [
                {"timestamp": 1001, "wallet_address": "EARLY", "side": "buy", "token_delta": 100},
                {"timestamp": 1300, "wallet_address": "EARLY", "side": "sell", "token_delta": 40},
                {"timestamp": 1310, "wallet_address": "CREATOR", "side": "sell", "token_delta": 25},
            ],
            1000,
            creator_wallet="CREATOR",
            liquidity_observations=[
                {"timestamp": 1005, "liquidity_usd": 1000},
                {"timestamp": 1305, "liquidity_usd": 600},
            ],
            price_observations=[
                {"timestamp": 1005, "price_usd": 1.0},
                {"timestamp": 1306, "price_usd": 0.6},
            ],
        )
        timeline = result["risk_timeline"]
        self.assertEqual(timeline["counts"]["verified_early_buyer_sells"], 1)
        self.assertEqual(timeline["counts"]["verified_creator_sells"], 1)
        self.assertEqual(timeline["counts"]["liquidity_drop_events"], 1)
        self.assertEqual(timeline["counts"]["price_drop_events"], 1)
        liquidity_check = next(row for row in timeline["coincidence_checks"] if row["drop_event_type"] == "liquidity_drop")
        nearby_types = {row["event_type"] for row in liquidity_check["nearby_events"]}
        self.assertIn("early_buyer_sell", nearby_types)
        self.assertIn("creator_sell", nearby_types)
        self.assertIn("price_drop", nearby_types)
        self.assertIn("不证明因果", timeline["note"])

    def test_risk_timeline_does_not_infer_missing_price_or_creator_activity(self):
        result = analyze_early_wallet_flow(
            [{"timestamp": 1001, "wallet_address": "EARLY", "side": "buy", "token_delta": 100}],
            1000,
            liquidity_observations=[{"timestamp": 1005, "liquidity_usd": 1000}],
        )
        timeline = result["risk_timeline"]
        self.assertEqual(timeline["counts"]["price_snapshots"], 0)
        self.assertEqual(timeline["counts"]["verified_creator_sells"], 0)
        self.assertEqual(timeline["counts"]["verified_early_buyer_sells"], 0)
        self.assertEqual(timeline["status"], "observed")


    def test_early_buyer_cohort_sell_pressure_uses_wallet_relative_horizons(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 100},
            {"timestamp": 1100, "wallet_address": "A", "side": "sell", "token_delta": 30},
            {"timestamp": 1600, "wallet_address": "B", "side": "sell", "token_delta": 10},
        ], 1000)
        five = result["wallet_behavior"]["early_buyer_sell_pressure_horizons"]["5m"]
        fifteen = result["wallet_behavior"]["early_buyer_sell_pressure_horizons"]["15m"]
        self.assertEqual(five["early_buyer_wallets"], 2)
        self.assertEqual(five["feed_reached_wallet_horizons"], 2)
        self.assertEqual(five["wallets_with_observed_sells"], 1)
        self.assertEqual(five["observed_sell_token_amount"], 30)
        self.assertEqual(five["observed_sell_flow_vs_early_buy_flow_pct"], 15.0)
        self.assertEqual(five["top_seller_share_of_observed_sell_flow_pct"], 100.0)
        self.assertEqual(five["measure"], "observed_pool_sell_flow_vs_first_5m_buy_flow_not_wallet_holdings")
        self.assertEqual(fifteen["status"], "awaiting_window")
        self.assertEqual(fifteen["awaiting_wallet_horizons"], 2)

    def test_early_buyer_cohort_sell_pressure_does_not_treat_missing_feed_as_zero_risk(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 100},
        ], 1000)
        five = result["wallet_behavior"]["early_buyer_sell_pressure_horizons"]["5m"]
        self.assertEqual(five["status"], "awaiting_window")
        self.assertEqual(five["awaiting_wallet_horizons"], 2)
        self.assertIsNone(five["observed_sell_flow_vs_early_buy_flow_pct"])
        self.assertIn("不证明完整成交覆盖", five["coverage_note"])



    def test_creator_sell_monitoring_flags_verified_sell_in_first_minute(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1010, "wallet_address": "creator", "side": "buy", "token_delta": 100, "volume_usd": 20},
            {"timestamp": 1045, "wallet_address": "creator", "side": "sell", "token_delta": 40, "volume_usd": 15, "signature": "sig1", "log_index": 1},
            {"timestamp": 1070, "wallet_address": "buyer", "side": "buy", "token_delta": 30, "volume_usd": 12},
        ], 1000, creator_wallet="creator")
        monitor = result["creator_sell_monitoring"]
        self.assertEqual(monitor["status"], "creator_sell_observed")
        self.assertEqual(monitor["first_sell_latency_seconds"], 45)
        self.assertEqual(monitor["sell_transactions_1m"], 1)
        self.assertEqual(monitor["sell_token_amount_1m"], 40)
        self.assertEqual(monitor["sell_volume_usd_1m"], 15)
        self.assertEqual(monitor["usd_coverage_status_5m"], "complete")

    def test_creator_sell_monitoring_does_not_treat_transfers_as_sells(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1010, "wallet_address": "creator", "side": "buy", "token_delta": 100,
             "native_transfers": [{"source": "creator", "destination": "buyer", "amount": 1}]},
        ], 1000, creator_wallet="creator")
        self.assertEqual(result["creator_sell_monitoring"]["status"], "no_verified_creator_sell_observed")
        self.assertEqual(result["creator_sell_monitoring"]["sell_transactions_1m"], 0)

    def test_creator_sell_monitoring_keeps_missing_creator_unknown(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1010, "wallet_address": "buyer", "side": "buy", "token_delta": 10}
        ], 1000)
        self.assertEqual(result["creator_sell_monitoring"]["status"], "creator_wallet_missing")
        self.assertIsNone(result["creator_sell_monitoring"]["first_sell_latency_seconds"])

    def test_malformed_row_conflicts_reject_identity_group_in_either_input_order(self):
        valid = {
            "timestamp": 1001, "wallet_address": "BUYER", "side": "buy",
            "token_delta": 10, "signature": "SIG-MALFORMED-CONFLICT",
            "event_id": "evt-7",
        }
        malformed = {
            **valid,
            "wallet_address": "OTHER",
            "token_delta": -1,
            "source_row_invalid": True,
        }
        for rows in ([valid, malformed], [malformed, valid]):
            with self.subTest(order=[row["wallet_address"] for row in rows]):
                result = analyze_early_wallet_flow(list(rows), 1000)
                coverage = result["observation_coverage"]
                self.assertEqual(result["windows"]["5m"]["buy_transactions"], 0)
                self.assertEqual(coverage["unique_swap_rows_counted"], 0)
                self.assertEqual(coverage["conflicting_swap_event_ids"], 1)
                self.assertEqual(coverage["conflicting_swap_rows_rejected"], 2)


if __name__ == "__main__":
    unittest.main()



class WalletFlowSamplingTests(unittest.TestCase):
    def test_sampling_covers_liquidity_freshness_and_early_activity(self):
        from meme_researcher.wallet_flow import select_wallet_flow_targets
        rows = [
            {"chain": "solana", "token_address": "deep", "liquidity_usd": 500000,
             "pool_age_hours": 1.0, "buyers_5m": 2, "buys_5m": 3},
            {"chain": "solana", "token_address": "fresh", "liquidity_usd": 8000,
             "pool_age_hours": 0.02, "buyers_5m": 1, "buys_5m": 1},
            {"chain": "solana", "token_address": "active", "liquidity_usd": 12000,
             "pool_age_hours": 0.5, "buyers_5m": 35, "buys_5m": 60},
            {"chain": "solana", "token_address": "middle", "liquidity_usd": 20000,
             "pool_age_hours": 0.8, "buyers_5m": 4, "buys_5m": 5},
        ]
        selected = select_wallet_flow_targets(rows, limit=3)
        self.assertEqual({row["token_address"] for row in selected}, {"deep", "fresh", "active"})

    def test_sampling_preserves_case_sensitive_solana_addresses_and_ignores_invalid_metrics(self):
        from meme_researcher.wallet_flow import select_wallet_flow_targets
        rows = [
            {"chain": "solana", "token_address": "MintA", "liquidity_usd": True,
             "pool_age_hours": float("nan"), "buyers_5m": True},
            {"chain": "solana", "token_address": "minta", "liquidity_usd": 1000,
             "pool_age_hours": 0.5, "buyers_5m": 2},
            {"chain": "bsc", "token_address": "0xA", "liquidity_usd": 2000,
             "pool_age_hours": 0.7, "buyers_5m": 3},
        ]
        selected = select_wallet_flow_targets(rows, limit=3)
        self.assertEqual(len(selected), 3)
        self.assertEqual(
            {(row["chain"], row["token_address"]) for row in selected},
            {("solana", "MintA"), ("solana", "minta"), ("bsc", "0xA")},
        )

    def test_sampling_limit_rejects_boolean_and_out_of_range_values(self):
        from meme_researcher.wallet_flow import select_wallet_flow_targets
        for invalid in (True, 0, 21, 1.5):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    select_wallet_flow_targets([], limit=invalid)


class ChainAwareWalletFlowSamplingIdentityTests(unittest.TestCase):
    def test_solana_base58_case_distinct_token_addresses_are_not_deduplicated(self):
        from meme_researcher.wallet_flow import select_wallet_flow_targets

        rows = [
            {"chain": "solana", "token_address": "AbCd", "liquidity_usd": 100,
             "pool_age_hours": 1, "buyers_5m": 1},
            {"chain": "solana", "token_address": "aBcD", "liquidity_usd": 90,
             "pool_age_hours": 2, "buyers_5m": 2},
        ]
        selected = select_wallet_flow_targets(rows, limit=3)
        self.assertEqual(len(selected), 2)
        self.assertEqual({row["token_address"] for row in selected}, {"AbCd", "aBcD"})

    def test_boolean_liquidity_cannot_win_a_single_sampling_slot(self):
        from meme_researcher.wallet_flow import select_wallet_flow_targets

        rows = [
            {"chain": "solana", "token_address": "invalid-bool", "liquidity_usd": True,
             "pool_age_hours": 1, "buyers_5m": 1, "volume_24h_usd": 0},
            {"chain": "solana", "token_address": "valid-number", "liquidity_usd": 0.5,
             "pool_age_hours": 1, "buyers_5m": 1, "volume_24h_usd": 0},
        ]
        selected = select_wallet_flow_targets(rows, limit=1)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["token_address"], "valid-number")

    def test_evm_hex_token_addresses_remain_case_insensitive_for_deduplication(self):
        from meme_researcher.wallet_flow import select_wallet_flow_targets

        rows = [
            {"chain": "ethereum", "token_address": "0xAbCd", "liquidity_usd": 100,
             "pool_age_hours": 1, "buyers_5m": 1},
            {"chain": "ethereum", "token_address": "0xabcd", "liquidity_usd": 90,
             "pool_age_hours": 2, "buyers_5m": 2},
        ]
        selected = select_wallet_flow_targets(rows, limit=3)
        self.assertEqual(len(selected), 1)


class UsdTurnoverEvidenceTests(unittest.TestCase):
    def test_usd_turnover_is_reported_only_with_complete_swap_price_coverage(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100, "volume_usd": 50},
            {"timestamp": 1002, "wallet_address": "B", "side": "sell", "token_delta": 40, "volume_usd": 20},
        ], 1000)
        five = result["windows"]["5m"]
        self.assertEqual(five["buy_volume_usd_observed"], 50)
        self.assertEqual(five["sell_volume_usd_observed"], 20)
        self.assertEqual(five["net_buy_volume_usd"], 30)
        self.assertEqual(five["buy_sell_volume_usd_ratio"], 2.5)
        self.assertEqual(five["volume_usd_coverage_status"], "complete")
        self.assertEqual(result["flow_quality"]["net_buy_volume_usd_5m"], 30)

    def test_partial_usd_coverage_never_claims_net_usd_flow(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100, "volume_usd": 50},
            {"timestamp": 1002, "wallet_address": "B", "side": "sell", "token_delta": 40},
        ], 1000)
        five = result["windows"]["5m"]
        self.assertEqual(five["volume_usd_coverage_status"], "partial")
        self.assertEqual(five["volume_usd_coverage_pct"], 50)
        self.assertIsNone(five["net_buy_volume_usd"])
        self.assertIsNone(five["buy_sell_volume_usd_ratio"])

    def test_invalid_or_missing_usd_values_remain_unknown(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100, "volume_usd": float("nan")},
            {"timestamp": 1002, "wallet_address": "B", "side": "sell", "token_delta": 40, "volume_usd": -5},
        ], 1000)
        five = result["windows"]["5m"]
        self.assertEqual(five["volume_usd_coverage_status"], "unavailable")
        self.assertIsNone(five["buy_volume_usd_observed"])
        self.assertIsNone(five["net_buy_volume_usd"])


    def test_boolean_usd_volume_is_not_accepted_by_wallet_flow(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100, "volume_usd": True},
            {"timestamp": 1002, "wallet_address": "B", "side": "sell", "token_delta": 40, "volume_usd": 20},
        ], 1000)
        five = result["windows"]["5m"]
        self.assertEqual(five["volume_usd_coverage_status"], "partial")
        self.assertIsNone(five["buy_volume_usd_observed"])
        self.assertIsNone(five["net_buy_volume_usd"])



class WashTradeRoundTripTests(unittest.TestCase):
    def test_same_wallet_atomic_buy_and_sell_signature_is_flagged(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100, "signature": "same", "log_index": 1},
            {"timestamp": 1001, "wallet_address": "A", "side": "sell", "token_delta": 99, "signature": "same", "log_index": 2},
        ], 1000)
        diag = result["wash_trade_diagnostics"]
        self.assertEqual(diag["atomic_same_wallet_buy_sell_signatures"], 1)
        self.assertEqual(diag["status"], "SUSPICIOUS_SELF_ROUND_TRIPS")

    def test_near_equal_same_wallet_buy_then_sell_within_30_seconds_is_flagged_as_pattern_not_proof(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100, "signature": "buy"},
            {"timestamp": 1020, "wallet_address": "A", "side": "sell", "token_delta": 95, "signature": "sell"},
            {"timestamp": 1021, "wallet_address": "B", "side": "buy", "token_delta": 20, "signature": "other"},
        ], 1000)
        diag = result["wash_trade_diagnostics"]
        self.assertEqual(diag["rapid_same_wallet_round_trips_30s"], 1)
        self.assertEqual(diag["status"], "LIMITED_SELF_ROUND_TRIP_PATTERN")
        self.assertIn("不等于已证实洗量", diag["note"])

    def test_no_sell_evidence_is_unknown_not_clean(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100}
        ], 1000)
        self.assertEqual(result["wash_trade_diagnostics"]["status"], "INSUFFICIENT_SELL_EVIDENCE")

    def test_different_wallets_are_not_misclassified_as_self_round_trip(self):
        result = analyze_early_wallet_flow([
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 100},
            {"timestamp": 1002, "wallet_address": "B", "side": "sell", "token_delta": 100},
        ], 1000)
        self.assertEqual(result["wash_trade_diagnostics"]["status"], "NO_PATTERN_OBSERVED")
        self.assertEqual(result["wash_trade_diagnostics"]["rapid_same_wallet_round_trips_30s"], 0)


class TxHashLogIndexIdentityTests(unittest.TestCase):
    def test_event_id_plus_index_alias_deduplicates_index_only_row(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "signature": "SIG", "event_id": "SIG:raydium-clmm:2", "event_index": 2},
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "signature": "SIG", "log_index": 2},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 1)
        self.assertEqual(result["observation_coverage"]["duplicate_swap_events_removed"], 1)
        self.assertEqual(result["observation_coverage"]["valid_rows_without_stable_event_id_retained"], 0)

    def test_raydim_event_id_only_alias_matches_event_id_plus_index_in_both_orders(self):
        base = {
            "timestamp": 1001, "wallet_address": "A", "side": "buy",
            "token_delta": 10, "signature": "SIG",
        }
        with_index = {**base, "event_id": "SIG:raydium-clmm:2", "event_index": 2}
        id_only = {**base, "event_id": "SIG:raydium-clmm:2"}
        for rows in ([with_index, id_only], [id_only, with_index]):
            result = analyze_early_wallet_flow(list(rows), 1000)
            self.assertEqual(result["windows"]["5m"]["buy_transactions"], 1)
            self.assertEqual(result["observation_coverage"]["duplicate_swap_events_removed"], 1)
            self.assertEqual(result["observation_coverage"]["invalid_source_rows_rejected"], 0)

    def test_invalid_row_with_same_event_identity_rejects_group_in_either_order(self):
        valid = {
            "timestamp": 1001, "wallet_address": "A", "side": "buy",
            "token_delta": 10, "signature": "SIG", "event_id": "SIG:pool-event:1",
        }
        invalid = {
            "timestamp": 1001, "wallet_address": "A", "side": "buy",
            "token_delta": "malformed", "signature": "SIG", "event_id": "SIG:pool-event:1",
        }
        for rows in ([valid, invalid], [invalid, valid]):
            with self.subTest(order=rows[0]["token_delta"]):
                result = analyze_early_wallet_flow(rows, 1000)
                self.assertEqual(result["windows"]["5m"]["buy_transactions"], 0)
                self.assertEqual(result["observation_coverage"]["conflicting_swap_event_ids"], 1)
                self.assertEqual(result["observation_coverage"]["conflicting_swap_rows_rejected"], 2)

    def test_conflicting_raydim_event_id_only_alias_rejects_the_whole_event(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy",
             "token_delta": 10, "signature": "SIG",
             "event_id": "SIG:raydium-clmm:2", "event_index": 2},
            {"timestamp": 1001, "wallet_address": "A", "side": "buy",
             "token_delta": 11, "signature": "SIG",
             "event_id": "SIG:raydium-clmm:2"},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 0)
        self.assertEqual(result["observation_coverage"]["conflicting_swap_rows_rejected"], 2)

    def test_malformed_swap_rows_are_counted_as_incomplete_source_evidence(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "signature": "SIG", "event_index": 1},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": "bad",
             "signature": "SIG", "event_index": 2},
        ]
        coverage = analyze_early_wallet_flow(rows, 1000)["observation_coverage"]
        self.assertEqual(coverage["source_rows_received"], 2)
        self.assertEqual(coverage["invalid_source_rows_rejected"], 1)
        self.assertEqual(coverage["valid_swap_rows_before_dedup"], 1)

    def test_tx_hash_with_distinct_nonnegative_log_indexes_is_per_swap_identity(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "tx_hash": "SIG", "log_index": 2},
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "tx_hash": "SIG", "log_index": 2},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 5,
             "tx_hash": "SIG", "log_index": 3},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        coverage = result["observation_coverage"]
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 2)
        self.assertEqual(coverage["duplicate_swap_events_removed"], 1)
        self.assertEqual(coverage["valid_rows_without_stable_event_id_retained"], 0)



class ConflictingSwapEventIdentityTests(unittest.TestCase):
    def test_event_id_without_transaction_signature_is_not_a_stable_identity(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10, "event_id": "evt-1"},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 5, "event_id": "evt-1"},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 2)
        self.assertEqual(result["observation_coverage"]["valid_rows_without_stable_event_id_retained"], 2)

    def test_tx_hash_alone_is_not_treated_as_a_unique_swap_identity(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10, "tx_hash": "SIG"},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 5, "tx_hash": "SIG"},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 2)
        self.assertEqual(result["observation_coverage"]["valid_rows_without_stable_event_id_retained"], 2)

    def test_boolean_negative_and_fractional_event_indexes_are_not_stable(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 1, "signature": "SIG", "log_index": True},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 1, "signature": "SIG", "log_index": -1},
            {"timestamp": 1003, "wallet_address": "C", "side": "buy", "token_delta": 1, "signature": "SIG", "log_index": 1.5},
            {"timestamp": 1004, "wallet_address": "D", "side": "buy", "token_delta": 1, "signature": "SIG", "log_index": "1.5"},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 4)
        self.assertEqual(result["observation_coverage"]["valid_rows_without_stable_event_id_retained"], 4)

    def test_same_signature_and_event_id_with_conflicting_swap_data_rejects_all_rows(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "signature": "SIG", "event_id": "evt-1"},
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 11,
             "signature": "SIG", "event_id": "evt-1"},
            {"timestamp": 1002, "wallet_address": "B", "side": "buy", "token_delta": 5,
             "signature": "SIG", "event_id": "evt-2"},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        coverage = result["observation_coverage"]
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 1)
        self.assertEqual(coverage["conflicting_swap_event_ids"], 1)
        self.assertEqual(coverage["conflicting_swap_rows_rejected"], 2)
        self.assertEqual(coverage["valid_swap_rows_before_dedup"],
                         coverage["unique_swap_rows_counted"]
                         + coverage["duplicate_swap_events_removed"]
                         + coverage["conflicting_swap_rows_rejected"])

    def test_conflict_reclassifies_earlier_exact_duplicates_as_rejected(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "signature": "SIG", "event_id": "evt-1"},
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "signature": "SIG", "event_id": "evt-1"},
            {"timestamp": 1001, "wallet_address": "B", "side": "buy", "token_delta": 11,
             "signature": "SIG", "event_id": "evt-1"},
        ]
        coverage = analyze_early_wallet_flow(rows, 1000)["observation_coverage"]
        self.assertEqual(coverage["duplicate_swap_events_removed"], 0)
        self.assertEqual(coverage["conflicting_swap_rows_rejected"], 3)
        self.assertEqual(coverage["valid_swap_rows_before_dedup"], 3)
        self.assertEqual(coverage["unique_swap_rows_counted"], 0)

    def test_later_rows_for_a_conflicted_event_id_are_also_rejected(self):
        rows = [
            {"timestamp": 1001, "wallet_address": "A", "side": "buy", "token_delta": 10,
             "signature": "SIG", "event_id": "evt-1"},
            {"timestamp": 1001, "wallet_address": "B", "side": "buy", "token_delta": 10,
             "signature": "SIG", "event_id": "evt-1"},
            {"timestamp": 1002, "wallet_address": "C", "side": "buy", "token_delta": 10,
             "signature": "SIG", "event_id": "evt-1"},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["windows"]["5m"]["buy_transactions"], 0)
        self.assertEqual(result["observation_coverage"]["conflicting_swap_rows_rejected"], 3)
