import unittest

from meme_researcher.wallet_flow import _number, assess_turnover_quality


class TurnoverQualitySafetyTests(unittest.TestCase):
    def test_broad_participation_requires_consistent_counts_and_net_inflow(self):
        result = assess_turnover_quality({
            "transactions": 18, "buy_transactions": 12, "sell_transactions": 6,
            "independent_buyers": 9, "independent_sellers": 4,
            "wallets": [f"wallet-{i}" for i in range(10)],
            "repeat_buyer_rate_pct": 11,
            "token_amount_concentration": {"top1_share_pct": 18},
            "net_buy_token_amount": 125, "buy_sell_amount_ratio": 1.8,
        })
        self.assertEqual(result["status"], "BROAD_PARTICIPATION")
        self.assertEqual(result["flags"], [])

    def test_high_turnover_with_few_wallets_and_concentration_is_low_quality(self):
        result = assess_turnover_quality({
            "transactions": 48, "buy_transactions": 30, "sell_transactions": 18,
            "independent_buyers": 2, "independent_sellers": 2,
            "wallets": ["wallet-a", "wallet-b"], "repeat_buyer_rate_pct": 100,
            "token_amount_concentration": {"top1_share_pct": 72},
            "net_buy_token_amount": 10, "buy_sell_amount_ratio": 1.1,
        })
        self.assertEqual(result["status"], "LOW_QUALITY_TURNOVER")
        self.assertTrue(any("循环交易" in flag for flag in result["flags"]))

    def test_count_and_net_flow_contradictions_remain_unknown(self):
        cases = [
            {
                "transactions": 99, "buy_transactions": 12, "sell_transactions": 6,
                "independent_buyers": 9, "independent_sellers": 4,
                "wallets": [f"wallet-{i}" for i in range(10)],
                "repeat_buyer_rate_pct": 11,
                "token_amount_concentration": {"top1_share_pct": 18},
                "net_buy_token_amount": 125, "buy_sell_amount_ratio": 1.8,
            },
            {
                "transactions": 18, "buy_transactions": 12, "sell_transactions": 6,
                "independent_buyers": 9, "independent_sellers": 4,
                "wallets": [f"wallet-{i}" for i in range(10)],
                "repeat_buyer_rate_pct": 11,
                "token_amount_concentration": {"top1_share_pct": 18},
                "net_buy_token_amount": -125, "buy_sell_amount_ratio": 1.8,
            },
        ]
        for window in cases:
            with self.subTest(window=window):
                self.assertEqual(assess_turnover_quality(window)["status"], "UNKNOWN")

    def test_missing_malformed_nested_metrics_never_become_positive(self):
        cases = [
            {"transactions": True, "buy_transactions": 12, "sell_transactions": 6,
             "independent_buyers": 9, "independent_sellers": 4},
            {"transactions": 18, "buy_transactions": 12, "sell_transactions": 6,
             "independent_buyers": 9, "independent_sellers": 4,
             "wallets": [f"wallet-{i}" for i in range(10)],
             "repeat_buyer_rate_pct": "not-a-number",
             "token_amount_concentration": {"top1_share_pct": 18},
             "net_buy_token_amount": 125, "buy_sell_amount_ratio": 1.8},
            {"transactions": 18, "buy_transactions": 12, "sell_transactions": 6,
             "independent_buyers": 9, "independent_sellers": 4,
             "wallets": [f"wallet-{i}" for i in range(10)],
             "repeat_buyer_rate_pct": 11, "token_amount_concentration": "malformed",
             "net_buy_token_amount": 125, "buy_sell_amount_ratio": 1.8},
        ]
        for window in cases:
            with self.subTest(window=window):
                self.assertEqual(assess_turnover_quality(window)["status"], "UNKNOWN")

    def test_base58_wallet_case_is_preserved_and_overflow_is_unknown(self):
        result = assess_turnover_quality({
            "transactions": 8, "buy_transactions": 5, "sell_transactions": 3,
            "independent_buyers": 2, "independent_sellers": 2,
            "wallets": ["AbC", "abc", "Seller1", "Seller2"],
            "repeat_buyer_rate_pct": 10,
            "token_amount_concentration": {"top1_share_pct": 20},
            "net_buy_token_amount": 4, "buy_sell_amount_ratio": 1.2,
        })
        self.assertEqual(result["unique_wallets"], 4)
        self.assertIsNone(_number(10 ** 10000))
        self.assertIsNone(_number("9" * 10000))

    def test_turnover_quality_is_attached_to_real_wallet_flow_as_diagnostic_only(self):
        from meme_researcher.wallet_flow import analyze_early_wallet_flow
        trades = []
        for index, wallet in enumerate(("A", "B", "C", "D", "E", "F")):
            trades.append({
                "timestamp": 1001 + index, "wallet_address": wallet,
                "side": "buy", "token_delta": 10, "volume_usd": 10,
            })
        trades.extend([
            {"timestamp": 1020, "wallet_address": "S1", "side": "sell", "token_delta": 5, "volume_usd": 5},
            {"timestamp": 1021, "wallet_address": "S2", "side": "sell", "token_delta": 5, "volume_usd": 5},
        ])
        result = analyze_early_wallet_flow(trades, 1000, feed_coverage_complete=False)
        self.assertIn(result["flow_quality"]["turnover_quality"]["status"],
                      {"BROAD_PARTICIPATION", "MIXED", "LOW_QUALITY_TURNOVER", "INCOMPLETE"})
        self.assertFalse(result["flow_quality"]["evidence_complete"])
        self.assertIn("note", result["flow_quality"]["turnover_quality"])


if __name__ == "__main__":
    unittest.main()
