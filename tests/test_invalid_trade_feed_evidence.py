import unittest

from meme_researcher.wallet_flow import analyze_early_wallet_flow


class InvalidTradeFeedEvidenceTests(unittest.TestCase):
    def test_malformed_provider_rows_prevent_a_positive_coverage_attestation(self):
        rows = [
            {"timestamp": 1001, "slot": 11, "wallet_address": "BuyerA",
             "side": "buy", "token_delta": 10, "signature": "sig-a", "log_index": 0},
            {"timestamp": 1002, "slot": 12, "wallet_address": "SellerA",
             "side": "sell", "token_delta": 8, "signature": "sig-b", "log_index": 0},
            {"_invalid_trade_rows": 2, "source": "GeckoTerminal"},
        ]
        result = analyze_early_wallet_flow(rows, 1000, feed_coverage_complete=True)
        coverage = result["observation_coverage"]
        quality = result["flow_quality"]
        self.assertEqual(coverage["invalid_trade_rows_rejected"], 2)
        self.assertEqual(coverage["evidence_status"], "INCOMPLETE")
        self.assertFalse(quality["evidence_complete"])
        self.assertEqual(quality["feed_coverage_status"], "invalid_source_rows_rejected")
        self.assertEqual(quality["status"], "INSUFFICIENT_EVIDENCE")
        self.assertTrue(any("畸形/无效记录" in flag for flag in quality["flags"]))

    def test_malformed_feed_marker_does_not_create_fake_buys_or_sells(self):
        result = analyze_early_wallet_flow([
            {"_invalid_trade_rows": 3, "source": "GeckoTerminal"},
        ], 1000, feed_coverage_complete=True)
        five = result["windows"]["5m"]
        self.assertEqual(five["buy_transactions"], 0)
        self.assertEqual(five["sell_transactions"], 0)
        self.assertEqual(result["observation_coverage"]["invalid_trade_rows_rejected"], 3)
        self.assertFalse(result["flow_quality"]["evidence_complete"])
        self.assertEqual(result["status"], "no_verified_pool_swaps")


if __name__ == "__main__":
    unittest.main()
