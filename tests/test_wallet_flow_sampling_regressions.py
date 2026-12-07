import unittest

from meme_researcher.wallet_flow import select_wallet_flow_targets


class WalletFlowSamplingIdentityRegressionTests(unittest.TestCase):
    def test_case_distinct_solana_targets_are_each_selected_exactly_once(self):
        rows = [
            {"chain": "solana", "token_address": "AbCd", "liquidity_usd": 100,
             "pool_age_hours": 1, "buyers_5m": 1},
            {"chain": "solana", "token_address": "aBcD", "liquidity_usd": 90,
             "pool_age_hours": 2, "buyers_5m": 2},
        ]

        selected = select_wallet_flow_targets(rows, limit=3)
        identities = [(row["chain"], row["token_address"]) for row in selected]

        self.assertEqual(len(selected), 2)
        self.assertEqual(len(identities), len(set(identities)))
        self.assertEqual(set(identities), {("solana", "AbCd"), ("solana", "aBcD")})

    def test_case_variant_evm_targets_are_deduplicated(self):
        rows = [
            {"chain": "ethereum", "token_address": "0xAbCd", "liquidity_usd": 100,
             "pool_age_hours": 1, "buyers_5m": 1},
            {"chain": "ethereum", "token_address": "0xabcd", "liquidity_usd": 90,
             "pool_age_hours": 2, "buyers_5m": 2},
        ]

        selected = select_wallet_flow_targets(rows, limit=3)

        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["token_address"], "0xAbCd")

    def test_boolean_metric_does_not_beat_a_valid_numeric_metric(self):
        rows = [
            {"chain": "solana", "token_address": "invalid-bool", "liquidity_usd": True,
             "pool_age_hours": 0.1, "buyers_5m": 100},
            {"chain": "solana", "token_address": "valid-number", "liquidity_usd": 0.5,
             "pool_age_hours": 0.2, "buyers_5m": 1},
        ]

        selected = select_wallet_flow_targets(rows, limit=1)

        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["token_address"], "valid-number")


if __name__ == "__main__":
    unittest.main()
