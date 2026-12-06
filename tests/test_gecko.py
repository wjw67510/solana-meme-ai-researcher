import unittest

from meme_researcher.gecko import discover_gecko_new_pools


class GeckoNewPoolTests(unittest.TestCase):
    def test_maps_new_pool_to_chain_isolated_candidate_with_short_windows(self):
        payload = {
            "data": [{
                "type": "pool",
                "attributes": {
                    "address": "pool123",
                    "base_token_price_usd": "0.002",
                    "reserve_in_usd": "12000",
                    "volume_usd": {"m5": "600", "m15": "1000", "h24": "9000"},
                    "transactions": {
                        "m5": {"buys": 8, "sells": 2, "buyers": 7, "sellers": 2},
                        "m15": {"buys": 20, "sells": 5, "buyers": 17, "sellers": 4},
                        "h1": {"buys": 55, "sells": 20},
                        "h24": {"buys": 150, "sells": 80, "buyers": 120, "sellers": 60}
                    },
                    "price_change_percentage": {"m5": "18", "m15": "25", "m30": "30", "h1": "40", "h6": "60", "h24": "90"},
                    "fdv_usd": "50000",
                    "market_cap_usd": "40000",
                    "pool_created_at": "2026-12-06T09:00:00Z"
                },
                "relationships": {"base_token": {"data": {"id": "solana_TOKEN123"}}}
            }],
            "included": [{"type": "token", "id": "solana_TOKEN123", "attributes": {"address": "TOKEN123", "name": "Test Token", "symbol": "TEST"}}]
        }
        seen = []
        def fake_get(url):
            seen.append(url)
            return payload
        rows = discover_gecko_new_pools(fake_get, "solana")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["token_address"], "TOKEN123")
        self.assertEqual(row["chain"], "solana")
        self.assertEqual(row["buyers_5m"], 7)
        self.assertEqual(row["price_change_5m_pct"], 18.0)
        self.assertEqual(row["volume_24h_usd"], 9000.0)
        self.assertEqual(row["volume_5m_usd"], 600.0)
        self.assertEqual(row["volume_15m_usd"], 1000.0)
        self.assertTrue(row["gecko_new_pool"])
        self.assertIn("/networks/solana/new_pools", seen[0])

    def test_unsupported_chain_is_empty_without_request(self):
        called = []
        rows = discover_gecko_new_pools(lambda url: called.append(url), "unknown")
        self.assertEqual(rows, [])
        self.assertEqual(called, [])

    def test_empty_or_malformed_payload_is_safe(self):
        self.assertEqual(discover_gecko_new_pools(lambda url: [], "bsc"), [])


if __name__ == "__main__":
    unittest.main()
