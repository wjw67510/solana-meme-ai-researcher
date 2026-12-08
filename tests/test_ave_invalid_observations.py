import os
import unittest
from unittest.mock import patch

from meme_researcher.ave import _strict_count, _strict_num, discover_market_tokens
from meme_researcher.decision import assess_token
from meme_researcher.pipeline import merge_ave_market_fields
from meme_researcher.security_fallbacks import fetch_goplus_security
from test_strict_golden_gate import strong_candidate


class AveInvalidObservationTests(unittest.TestCase):
    def test_strict_numeric_parsers_preserve_zero_and_reject_invalid_values(self):
        for value in (True, False, "NaN", "Infinity", "-Infinity", "not-a-number"):
            with self.subTest(value=value):
                self.assertIsNone(_strict_num(value))
        self.assertEqual(_strict_num(0), 0.0)
        self.assertEqual(_strict_num("0"), 0.0)
        self.assertEqual(_strict_num("1.25"), 1.25)

        self.assertIsNone(_strict_count(True))
        self.assertIsNone(_strict_count("99.99999999999999999"))
        self.assertIsNone(_strict_count("-1"))
        self.assertIsNone(_strict_count("1e1000000000"))
        self.assertIsNone(_strict_count(1_000_000_000_000_001))
        self.assertEqual(_strict_count("100"), 100)
        self.assertEqual(_strict_count("1e3"), 1000)
        self.assertEqual(_strict_count("0"), 0)

    def test_ave_discovery_keeps_malformed_provider_values_unknown(self):
        payload = [{
            "chain": "solana", "token": "MintMalformed", "name": "Malformed", "symbol": "BAD",
            "price": "NaN", "tvl": "not-a-number", "tx_volume_u_24h": float("inf"),
            "buy_tx_count_24h": True, "sell_tx_count_24h": "-2",
            "price_change_24h": "NaN", "fdv": "-Infinity", "market_cap": "bad",
            "holders": "many",
        }]
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request",
                       side_effect=lambda path, params=None: payload if params and params.get("topic") == "new" else []):
                rows, errors = discover_market_tokens()
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 1)
        row = rows[0]
        for field in (
            "price_usd", "liquidity_usd", "volume_24h_usd", "buys_24h",
            "sells_24h", "price_change_24h_pct", "fdv_usd", "market_cap_usd", "holders",
        ):
            self.assertIsNone(row[field], field)
        self.assertTrue(row["ave_price_change_24h_invalid"])

    def test_valid_zero_price_change_is_not_marked_invalid(self):
        payload = [{
            "chain": "solana", "token": "MintZeroChange", "name": "Zero", "symbol": "ZERO",
            "price_change_24h": 0,
        }]
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request",
                       side_effect=lambda path, params=None: payload if params and params.get("topic") == "new" else []):
                rows, errors = discover_market_tokens()
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["price_change_24h_pct"], 0.0)
        self.assertFalse(rows[0]["ave_price_change_24h_invalid"])

    def test_invalid_ave_price_change_survives_merge_and_hard_blocks_candidate(self):
        existing = {
            "sources": ["DexScreener"],
            "liquidity_usd": 12500,
            "volume_24h_usd": 22000,
            "price_change_24h_pct": 4,
        }
        ave = {
            "price_usd": 0.02,
            "liquidity_usd": 999999,
            "volume_24h_usd": 999999,
            "price_change_24h_pct": None,
            "ave_price_change_24h_invalid": True,
        }
        merge_ave_market_fields(existing, ave)
        self.assertTrue(existing["ave_price_change_24h_invalid"])
        self.assertEqual(existing["liquidity_usd"], 12500)
        self.assertEqual(existing["volume_24h_usd"], 22000)
        candidate = strong_candidate()
        candidate.update(existing)
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("AVE 曾返回格式无效" in item for item in result["objections"]))

    def test_goplus_invalid_creator_and_holder_percentages_make_report_incomplete(self):
        address = "0xabc"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "NaN",
            "holders": [{"percent": True}] + [{"percent": "0.01"} for _ in range(9)],
        }

        def get_json(_url, timeout=15):
            return {"code": 1, "result": {address: row}}

        result = fetch_goplus_security("bsc", address, get_json)
        self.assertFalse(result["complete"])
        self.assertIsNone(result["normalized"]["creator_percent"])
        self.assertTrue(any("creator_percent" in item for item in result["missing_fields"]))
        self.assertTrue(any("比例不完整" in item for item in result["missing_fields"]))


if __name__ == "__main__":
    unittest.main()
