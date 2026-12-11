import unittest

from meme_researcher.pipeline import build_supply_scarcity_watchlist


class SupplyScarcityWatchlistTests(unittest.TestCase):
    def test_ranks_low_human_unit_supply_and_preserves_risk_context(self):
        rows = [
            {
                "chain": "solana", "token_symbol": "HIGH", "token_address": "H",
                "total_supply": 50_000_000, "supply_decimals": 6,
            },
            {
                "chain": "solana", "token_symbol": "LOW", "token_address": "L",
                "pool_age_hours": 2, "market_cap_usd": 700_000,
                "ave_total_supply": 1_000_000, "ave_supply_decimals": 9,
                "ave_circulating_supply": 700_000,
                "ave_circulating_supply_pct": 70,
                "ave_supply_mintable": True, "ave_supply_source": "AVE",
            },
            {
                "chain": "base", "token_symbol": "MID", "token_address": "M",
                "pool_age_hours": 12, "market_cap_usd": 800_000,
                "total_supply": 21_000_000, "supply_decimals": 18,
                "supply_mintable": False,
            },
            {"chain": "base", "token_symbol": "UNKNOWN", "token_address": "U"},
        ]

        result = build_supply_scarcity_watchlist(rows)

        self.assertEqual([item["token_symbol"] for item in result], ["LOW", "MID"])
        self.assertEqual(result[0]["supply_unit_basis"], "provider_human_units")
        self.assertEqual(result[0]["supply_decimals"], 9)
        self.assertTrue(result[0]["supply_mintable"])
        self.assertIn("继续增发", result[0]["watch_status"])
        self.assertEqual(result[1]["supply_mintable"], False)

    def test_limit_is_bounded_and_invalid_supply_is_ignored(self):
        rows = [
            {"chain": "solana", "token_address": "ZERO", "total_supply": 0},
            {"chain": "solana", "token_address": "NEG", "total_supply": -1},
            {"chain": "solana", "token_address": "BAD", "total_supply": "unknown"},
            {"chain": "solana", "token_address": "OK", "total_supply": 1, "pool_age_hours": 1, "market_cap_usd": 50_000},
        ]
        self.assertEqual(len(build_supply_scarcity_watchlist(rows, limit=0)), 0)
        self.assertEqual(len(build_supply_scarcity_watchlist(rows, limit=500)), 1)

    def test_keeps_low_supply_candidates_even_when_old_age_or_high_market_cap(self):
        rows = [
            {"chain": "solana", "token_address": "OLD", "total_supply": 100,
             "pool_age_hours": 48, "market_cap_usd": 50_000},
            {"chain": "solana", "token_address": "UNKNOWN", "total_supply": 100,
             "market_cap_usd": 50_000},
            {"chain": "base", "token_address": "BIG", "total_supply": 100,
             "pool_age_hours": 1, "market_cap_usd": 2_000_000},
            {"chain": "base", "token_address": "NO_CAP", "total_supply": 100,
             "pool_age_hours": 1},
        ]
        result = build_supply_scarcity_watchlist(rows)
        self.assertEqual({item['token_address'] for item in result}, {'OLD', 'UNKNOWN', 'BIG', 'NO_CAP'})
        self.assertTrue(all(not item['early_pool_qualified'] for item in result))

    def test_supply_alone_is_explicitly_only_an_observation(self):
        result = build_supply_scarcity_watchlist([
            {"chain": "solana", "token_symbol": "SCARCE", "token_address": "S", "total_supply": 100, "pool_age_hours": 1, "market_cap_usd": 50_000}
        ])
        self.assertEqual(len(result), 1)
        self.assertIn("不是买入信号", result[0]["watch_status"])
        self.assertFalse(result[0]["supply_verified"])
        self.assertEqual(result[0]["supply_verification_status"], "provider_reported_unverified")
        verified = build_supply_scarcity_watchlist([{
            "chain": "solana", "token_address": "VERIFIED", "total_supply": 100,
            "supply_onchain_verified": True,
        }])
        self.assertTrue(verified[0]["supply_verified"])


if __name__ == "__main__":
    unittest.main()
