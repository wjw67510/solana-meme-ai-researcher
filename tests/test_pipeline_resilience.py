import unittest
from urllib.error import HTTPError, URLError

from meme_researcher.pipeline import _is_http_429, merge_gecko_market_fields


class ProviderRateLimitTests(unittest.TestCase):
    def test_gecko_missing_metrics_do_not_erase_existing_dex_data(self):
        existing = {
            "chain": "solana", "token_address": "MintA", "pair_address": "PoolA",
            "pool_created_at_unix": 1790000000,
            "sources": ["DexScreener"],
            "buyers_5m": 12,
            "sells_5m": 2,
            "price_change_5m_pct": 18.5,
            "price_change_24h_pct": 44.0,
        }
        candidate = {
            "chain": "solana", "token_address": "MintA", "pair_address": "PoolA",
            "pool_created_at_unix": 1790000000, "gecko_observed_at_unix": 1790000100,
            "buyers_5m": None,
            "sells_5m": None,
            "price_change_5m_pct": None,
            "price_change_24h_pct": None,
            "pool_age_hours": 0.5,
        }
        merged = merge_gecko_market_fields(existing, candidate)
        self.assertEqual(merged["buyers_5m"], 12)
        self.assertEqual(merged["sells_5m"], 2)
        self.assertEqual(merged["price_change_5m_pct"], 18.5)
        self.assertEqual(merged["price_change_24h_pct"], 44.0)
        self.assertEqual(merged["pool_age_hours"], 0.5)
        self.assertEqual(set(merged["sources"]), {"DexScreener", "GeckoTerminal"})

    def test_gecko_explicit_metrics_can_update_existing_market_data(self):
        existing = {
            "chain": "base", "token_address": "0xMint", "pair_address": "0xPool",
            "pool_created_at_unix": 1790000000, "sources": ["DexScreener"], "buyers_5m": 4,
        }
        merged = merge_gecko_market_fields(existing, {
            "chain": "base", "token_address": "0xMint", "pair_address": "0xPool",
            "pool_created_at_unix": 1790000000, "gecko_observed_at_unix": 1790000100,
            "buyers_5m": 9,
        })
        self.assertEqual(merged["buyers_5m"], 9)

    def test_exact_pool_merge_returns_updated_existing_candidate(self):
        existing = {
            "chain": "solana", "token_address": "MintExact",
            "pair_address": "PoolExact", "pool_created_at_unix": 1790000000,
            "sources": ["DexScreener"], "liquidity_usd": 12000,
        }
        merged = merge_gecko_market_fields(existing, {
            "chain": "solana", "token_address": "MintExact",
            "pair_address": "PoolExact", "pool_created_at_unix": 1790000000,
            "gecko_observed_at_unix": 1790000100, "buyers_5m": 7,
        })
        self.assertIs(merged, existing)
        self.assertTrue(existing["gecko_pool_identity_verified"])
        self.assertEqual(existing["gecko_pool_address"], "PoolExact")
        self.assertEqual(existing["gecko_observed_at_unix"], 1790000100)
        self.assertEqual(existing["buyers_5m"], 7)

    def test_gecko_metrics_from_a_different_pool_are_rejected(self):
        existing = {
            "chain": "solana", "token_address": "MintSame",
            "pair_address": "PoolA", "pool_created_at_unix": 1790000000,
            "sources": ["DexScreener"], "liquidity_usd": 12000,
            "pool_age_hours": 0.5, "buyers_5m": 1,
        }
        candidate = {
            "chain": "solana", "token_address": "MintSame",
            "pair_address": "PoolB", "pool_created_at_unix": 1790001000,
            "gecko_observed_at_unix": 1790001100, "buyers_5m": 20,
            "buys_5m": 25, "sells_5m": 2,
        }
        self.assertFalse(merge_gecko_market_fields(existing, candidate))
        self.assertEqual(existing["pair_address"], "PoolA")
        self.assertEqual(existing["liquidity_usd"], 12000)
        self.assertEqual(existing["pool_age_hours"], 0.5)
        self.assertEqual(existing["buyers_5m"], 1)
        self.assertNotIn("gecko_new_pool", existing)

    def test_same_pool_address_but_different_token_identity_is_rejected(self):
        existing = {
            "chain": "solana", "token_address": "MintOne", "pair_address": "PoolShared",
            "pool_created_at_unix": 1790000000, "buyers_5m": 1,
        }
        candidate = {
            "chain": "solana", "token_address": "MintTwo", "pair_address": "PoolShared",
            "pool_created_at_unix": 1790000000, "buyers_5m": 99,
        }
        self.assertIsNone(merge_gecko_market_fields(existing, candidate))
        self.assertEqual(existing["buyers_5m"], 1)
        self.assertNotIn("gecko_new_pool", existing)

    def test_missing_pool_address_cannot_merge_market_evidence(self):
        existing = {
            "chain": "base", "token_address": "0xMint",
            "pool_created_at_unix": 1790000000, "liquidity_usd": 12000,
        }
        candidate = {
            "chain": "base", "token_address": "0xMint",
            "pool_created_at_unix": 1790000000, "buyers_5m": 20,
        }
        self.assertIsNone(merge_gecko_market_fields(existing, candidate))
        self.assertNotIn("buyers_5m", existing)
        self.assertNotIn("gecko_new_pool", existing)

    def test_same_pool_merge_rejects_conflicting_creation_timestamps(self):
        existing = {
            "chain": "base", "token_address": "0xMint", "pair_address": "0xPool",
            "pool_created_at_unix": 1790000000, "liquidity_usd": 10000,
        }
        candidate = {
            "chain": "base", "token_address": "0xMint", "pair_address": "0xPool",
            "pool_created_at_unix": 1790000300, "gecko_observed_at_unix": 1790000400,
            "buyers_5m": 10,
        }
        self.assertFalse(merge_gecko_market_fields(existing, candidate))
        self.assertNotIn("buyers_5m", existing)

    def test_only_explicit_http_429_opens_gecko_circuit(self):
        rate_limited = HTTPError("https://api.geckoterminal.com", 429, "Too Many Requests", {}, None)
        unavailable = HTTPError("https://api.geckoterminal.com", 503, "Unavailable", {}, None)
        network_error = URLError("temporary DNS failure")
        self.assertTrue(_is_http_429(rate_limited))
        self.assertFalse(_is_http_429(unavailable))
        self.assertFalse(_is_http_429(network_error))
        self.assertFalse(_is_http_429(RuntimeError("429 in message is not an HTTP status")) )


if __name__ == "__main__":
    unittest.main()
