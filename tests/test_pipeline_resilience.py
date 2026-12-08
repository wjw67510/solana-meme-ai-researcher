import unittest
from urllib.error import HTTPError, URLError

from meme_researcher.pipeline import _is_http_429, merge_gecko_market_fields


class ProviderRateLimitTests(unittest.TestCase):
    def test_gecko_missing_metrics_do_not_erase_existing_dex_data(self):
        existing = {
            "chain": "base",
            "pair_address": "0x" + "2" * 40,
            "sources": ["DexScreener"],
            "buyers_5m": 12,
            "sells_5m": 2,
            "price_change_5m_pct": 18.5,
            "price_change_24h_pct": 44.0,
        }
        candidate = {
            "chain": "base",
            "pair_address": "0x" + "2" * 40,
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

    def test_gecko_explicit_metrics_require_exact_pair_identity(self):
        existing = {"chain": "base", "pair_address": "0x" + "2" * 40,
                    "sources": ["DexScreener"], "buyers_5m": 4}
        mismatched = merge_gecko_market_fields(existing.copy(), {"chain": "base",
            "pair_address": "0x" + "3" * 40, "buyers_5m": 9})
        self.assertEqual(mismatched["buyers_5m"], 4)
        matched = merge_gecko_market_fields(existing.copy(), {"chain": "base",
            "pair_address": ("0x" + "2" * 40).upper(), "buyers_5m": 9})
        self.assertEqual(matched["buyers_5m"], 9)

    def test_gecko_metrics_are_not_merged_when_pool_identity_is_missing_or_blank(self):
        valid_pair = "0x" + "2" * 40
        cases = [
            ("missing_existing", None, valid_pair),
            ("missing_candidate", valid_pair, None),
            ("both_missing", None, None),
            ("blank_addresses", "   ", " "),
        ]
        for name, existing_pair, candidate_pair in cases:
            with self.subTest(case=name):
                existing = {
                    "chain": "base", "pair_address": existing_pair,
                    "sources": ["DexScreener"], "buyers_5m": 4,
                    "pool_age_hours": None, "pool_created_at_unix": None,
                }
                candidate = {
                    "chain": "base", "pair_address": candidate_pair,
                    "buyers_5m": 9, "pool_age_hours": 0.5,
                    "pool_created_at_unix": 1790000000,
                }
                merged = merge_gecko_market_fields(existing, candidate)
                self.assertEqual(merged["buyers_5m"], 4)
                self.assertIsNone(merged["pool_age_hours"])
                self.assertIsNone(merged["pool_created_at_unix"])
                self.assertEqual(
                    merged["gecko_pool_match_status"],
                    "pool_identity_unavailable_not_merged",
                )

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
