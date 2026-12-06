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
             "native_transfers": [{"source": "CREATOR", "destination": "A", "amount": 0.2}]},
            {"timestamp": 1002, "slot": 12, "buyer_wallet": "B", "token_delta": 1,
             "native_transfers": [{"source": "CREATOR", "destination": "B", "amount": 0.2}]},
            {"timestamp": 1003, "slot": 13, "buyer_wallet": "C", "token_delta": 1,
             "native_transfers": [{"source": "FUNDER", "destination": "C", "amount": 0.1}]},
            {"timestamp": 1004, "slot": 14, "buyer_wallet": "D", "token_delta": 1,
             "native_transfers": [{"source": "FUNDER", "destination": "D", "amount": 0.1}]},
        ]
        result = analyze_early_wallet_flow(rows, 1000, launch_slot=10, creator_wallet="CREATOR")
        self.assertEqual(result["creator_funded_wallets"], ["A", "B"])
        self.assertEqual(result["shared_funder_clusters"], {"CREATOR": ["A", "B"], "FUNDER": ["C", "D"]})

    def test_liquidity_delta_requires_two_valid_observations(self):
        result = analyze_early_wallet_flow(
            [], 1000, liquidity_observations=[
                {"timestamp": 1001, "liquidity_usd": 1000},
                {"timestamp": 1010, "liquidity_usd": 1250},
            ],
        )
        self.assertEqual(result["liquidity_change_pct"], 25.0)
        self.assertEqual(result["status"], "no_verified_buy_transactions")

    def test_invalid_or_failed_transactions_are_ignored(self):
        rows = [
            {"timestamp": 1001, "slot": 1, "buyer_wallet": "A", "token_delta": 2, "error": "failed"},
            {"timestamp": 999, "slot": 2, "buyer_wallet": "B", "token_delta": 3},
            {"timestamp": 1002, "slot": 3, "buyer_wallet": "C", "token_delta": -1},
        ]
        result = analyze_early_wallet_flow(rows, 1000)
        self.assertEqual(result["unique_buyers_5m"], 0)
        self.assertEqual(result["status"], "no_verified_buy_transactions")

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
        self.assertEqual(amount_concentration["top1_share_pct"], 60.0)
        self.assertAlmostEqual(concentration["hhi"], 0.375)
        self.assertIn("不代表钱包属于同一人", result["windows"]["5m"]["concentration_note"])

    def test_empty_window_concentration_is_unknown_not_zero(self):
        result = analyze_early_wallet_flow([], 1000)
        concentration = result["windows"]["1m"]["buy_transaction_concentration"]
        self.assertIsNone(concentration["top1_share_pct"])
        self.assertIsNone(concentration["hhi"])


if __name__ == "__main__":
    unittest.main()
