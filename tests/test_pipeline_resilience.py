import unittest
from http.client import RemoteDisconnected
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from meme_researcher.pipeline import _is_http_429, get_json, merge_gecko_market_fields


class ProviderRateLimitTests(unittest.TestCase):
    def test_gecko_missing_metrics_do_not_erase_existing_pool_data(self):
        existing = {
            "chain": "base",
            "token_address": "0x" + "1" * 40,
            "pair_address": "0x" + "2" * 40,
            "pool_created_at_unix": 1_790_000_000,
            "sources": ["DexScreener"],
            "buyers_5m": 12,
            "sells_5m": 2,
            "price_change_5m_pct": 18.5,
            "price_change_24h_pct": 44.0,
        }
        candidate = {
            "chain": "base",
            "token_address": "0x" + "1" * 40,
            "pair_address": "0x" + "2" * 40,
            "pool_created_at_unix": 1_790_000_030,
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
        self.assertTrue(merged["gecko_pool_identity_verified"])

    def test_gecko_explicit_metrics_merge_only_for_same_chain_token_pool(self):
        token = "0x" + "1" * 40
        pair = "0x" + "2" * 40
        existing = {
            "chain": "base", "token_address": token, "pair_address": pair,
            "pool_created_at_unix": 1_790_000_000,
            "sources": ["DexScreener"], "buyers_5m": 4,
        }
        matching = {
            "chain": "base", "token_address": token.upper(), "pair_address": pair.upper(),
            "pool_created_at_unix": 1_790_000_010, "buyers_5m": 9,
        }
        merged = merge_gecko_market_fields(existing.copy(), matching)
        self.assertEqual(merged["buyers_5m"], 9)
        self.assertEqual(merged["gecko_pool_match_status"], "matched_with_creation_time")

        mismatches = [
            {**matching, "chain": "ethereum"},
            {**matching, "token_address": "0x" + "3" * 40},
            {**matching, "pair_address": "0x" + "4" * 40},
        ]
        for candidate in mismatches:
            with self.subTest(candidate=candidate):
                result = merge_gecko_market_fields(existing.copy(), candidate)
                self.assertEqual(result["buyers_5m"], 4)
                self.assertEqual(result["sources"], ["DexScreener"])
                self.assertNotIn("gecko_new_pool", result)
                self.assertFalse(result.get("gecko_pool_identity_verified", False))

    def test_gecko_pool_creation_timestamp_mismatch_blocks_metrics_merge(self):
        token = "0x" + "1" * 40
        pair = "0x" + "2" * 40
        existing = {
            "chain": "base", "token_address": token, "pair_address": pair,
            "pool_created_at_unix": 1_790_000_000, "buyers_5m": 4,
            "sources": ["DexScreener"],
        }
        candidate = {
            "chain": "base", "token_address": token, "pair_address": pair,
            "pool_created_at_unix": 1_790_001_000, "buyers_5m": 99,
            "pool_age_hours": 0.5,
        }
        result = merge_gecko_market_fields(existing, candidate)
        self.assertEqual(result["buyers_5m"], 4)
        self.assertIsNone(result.get("pool_age_hours"))
        self.assertEqual(result["sources"], ["DexScreener"])
        self.assertEqual(result["gecko_pool_match_status"], "pool_creation_time_mismatch")

    def test_gecko_missing_identity_never_overwrites_pool_metrics(self):
        existing = {
            "chain": "base", "token_address": "0x" + "1" * 40,
            "pair_address": "0x" + "2" * 40, "buyers_5m": 4,
            "sources": ["DexScreener"],
        }
        candidate = {"chain": "base", "token_address": existing["token_address"],
                     "buyers_5m": 99, "pool_age_hours": 0.5}
        result = merge_gecko_market_fields(existing, candidate)
        self.assertEqual(result["buyers_5m"], 4)
        self.assertIsNone(result.get("pool_age_hours"))
        self.assertEqual(result["sources"], ["DexScreener"])
        self.assertEqual(result["gecko_pool_match_status"],
                         "pool_identity_unavailable_or_mismatched")


    def test_get_json_normalizes_transport_disconnect_for_source_isolation(self):
        with patch("meme_researcher.pipeline.urlopen", side_effect=RemoteDisconnected("peer closed")):
            with self.assertRaisesRegex(RuntimeError, "RemoteDisconnected"):
                get_json("https://provider.example/api")

    def test_get_json_preserves_http_429_for_provider_rate_limit_handling(self):
        rate_limited = HTTPError("https://provider.example/api", 429, "Too Many Requests", {}, None)
        with patch("meme_researcher.pipeline.urlopen", side_effect=rate_limited):
            with self.assertRaises(HTTPError) as raised:
                get_json("https://provider.example/api")
        self.assertEqual(raised.exception.code, 429)

    def test_only_explicit_http_429_opens_gecko_circuit(self):
        rate_limited = HTTPError("https://api.geckoterminal.com", 429, "Too Many Requests", {}, None)
        unavailable = HTTPError("https://api.geckoterminal.com", 503, "Unavailable", {}, None)
        network_error = URLError("temporary DNS failure")
        self.assertTrue(_is_http_429(rate_limited))
        self.assertFalse(_is_http_429(unavailable))
        self.assertFalse(_is_http_429(network_error))
        self.assertFalse(_is_http_429(RuntimeError("429 in message is not an HTTP status")))


if __name__ == "__main__":
    unittest.main()
