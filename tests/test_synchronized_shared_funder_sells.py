import unittest

from meme_researcher.decision import assess_token
from meme_researcher.wallet_flow import analyze_early_wallet_flow
from test_strict_golden_gate import strong_candidate


class SynchronizedSharedFunderSellTests(unittest.TestCase):
    def _rows(self, spread):
        return [
            {"timestamp": 1001, "wallet_address": "BUYER_A", "side": "buy", "token_delta": 100,
             "native_transfers": [{
                 "source": "PROJECT_FUNDER", "destination": "BUYER_A", "amount": 0.5,
                 "timestamp": 1000, "signature": "fund-a",
             }]},
            {"timestamp": 1002, "wallet_address": "BUYER_B", "side": "buy", "token_delta": 100,
             "native_transfers": [{
                 "source": "PROJECT_FUNDER", "destination": "BUYER_B", "amount": 0.5,
                 "timestamp": 1000, "signature": "fund-b",
             }]},
            {"timestamp": 1300, "wallet_address": "BUYER_A", "side": "sell", "token_delta": 30},
            {"timestamp": 1300 + spread, "wallet_address": "BUYER_B", "side": "sell", "token_delta": 40},
        ]

    def test_same_funder_early_buyers_selling_within_120_seconds_are_flagged(self):
        result = analyze_early_wallet_flow(self._rows(70), 1000)
        behavior = result["wallet_behavior"]
        clusters = behavior["shared_funder_early_seller_sync_clusters"]
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["funder_wallet"], "PROJECT_FUNDER")
        self.assertEqual(clusters[0]["seller_wallets"], ["BUYER_A", "BUYER_B"])
        self.assertEqual(clusters[0]["first_to_last_sell_spread_seconds"], 70.0)
        self.assertIn("不证明同一控制人", clusters[0]["interpretation"])

    def test_sell_spread_above_120_seconds_is_not_flagged(self):
        result = analyze_early_wallet_flow(self._rows(121), 1000)
        self.assertEqual(result["wallet_behavior"]["shared_funder_early_seller_sync_clusters"], [])

    def test_synchronized_cluster_reduces_score_but_is_not_a_control_identity_claim(self):
        baseline = assess_token(strong_candidate())
        candidate = strong_candidate()
        behavior = candidate["wallet_flow"]["wallet_behavior"]
        behavior["shared_funder_early_seller_sync_clusters"] = [{
            "funder_wallet": "PROJECT_FUNDER",
            "seller_wallets": ["BUYER_A", "BUYER_B"],
            "seller_count": 2,
            "first_sell_timestamps": [1300, 1370],
            "first_to_last_sell_spread_seconds": 70.0,
            "window_seconds": 120,
            "interpretation": "仅为关联线索，不证明同一控制人",
        }]
        result = assess_token(candidate)
        self.assertEqual(result["gem_score"], baseline["gem_score"] - 8)
        self.assertEqual(len(result["wallet_risk"]["synchronized_shared_funder_sell_clusters"]), 1)
        self.assertTrue(any(
            "集中卖出" in item and "不证明同一控制人" in item
            for item in result["objections"]
        ))


if __name__ == "__main__":
    unittest.main()
