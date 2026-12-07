import os
import unittest
from unittest.mock import patch

from meme_researcher.ave import _strict_count, discover_market_tokens, discover_new_tokens, summarize_contract_risk
from meme_researcher.security_fallbacks import fetch_goplus_security
from meme_researcher.pipeline import _merge_ave_market_metrics
from meme_researcher.decision import _invalid_numeric_observations


class AveTests(unittest.TestCase):
    def test_strict_count_rejects_fractional_decimal_before_float_rounding(self):
        self.assertIsNone(_strict_count("99.99999999999999999"))
        self.assertEqual(_strict_count("100"), 100)
        self.assertEqual(_strict_count(0), 0)
        self.assertEqual(_strict_count("0"), 0)
        self.assertEqual(_strict_count("1e3"), 1000)
        self.assertIsNone(_strict_count("1e1000000000"))

    def test_goplus_invalid_boolean_holder_percent_makes_report_incomplete(self):
        address = "0xabc"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": True}] + [{"percent": "0.01"} for _ in range(9)],
        }
        def get_json(_url, timeout=15):
            return {"code": 1, "result": {address: row}}
        result = fetch_goplus_security("bsc", address, get_json)
        self.assertFalse(result["complete"])
        self.assertTrue(any("比例不完整" in field for field in result["missing_fields"]))

    def test_missing_key_skips_ave_without_network_call(self):
        with patch.dict(os.environ, {}, clear=True):
            rows, errors = discover_new_tokens()
        self.assertEqual(rows, [])
        self.assertTrue(any("AVE_API_KEY" in x or "未连接" in x for x in errors))

    def test_new_rank_rows_are_kept_separate_by_chain(self):
        payload = [
            {"chain": "solana", "token": "So111", "name": "Sol", "symbol": "SOL", "tvl": "30000", "tx_volume_u_24h": "12000", "created_at": 1700000000},
            {"chain": "bsc", "token": "0xabc", "name": "Bee", "symbol": "BEE", "tvl": "20000", "tx_volume_u_24h": "8000", "created_at": 1700000000},
            {"chain": "eth", "token": "0xdef", "name": "Other", "symbol": "OTH"},
            {"chain": "base", "token": "0xbase", "name": "Base token", "symbol": "BASE"},
        ]
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", side_effect=lambda path, params=None: payload if params and params.get("topic") == "new" else []):
                rows, errors = discover_new_tokens()
        self.assertEqual({x["chain"] for x in rows}, {"solana", "bsc", "ethereum", "base"})
        self.assertEqual({x["token_address"] for x in rows}, {"So111", "0xabc", "0xdef", "0xbase"})
        self.assertEqual(errors, [])

    def test_contract_risk_flags_honeypot_and_mint(self):
        result = summarize_contract_risk({"is_honeypot": 1, "has_mint_method": True, "buy_tax": 15, "err_code": "0"})
        self.assertTrue(result["ave_risk_checked"])
        self.assertTrue(any("honeypot" in x for x in result["ave_risk_flags"]))
        self.assertTrue(any("增发" in x for x in result["ave_risk_flags"]))
        self.assertTrue(any("买入税" in x for x in result["ave_risk_flags"]))

    def test_numeric_ave_risk_score_80_percent_is_a_hard_risk_flag(self):
        result = summarize_contract_risk({"risk_score": 80, "err_code": "0"})
        self.assertEqual(result["ave_risk_score_pct"], 80.0)
        self.assertEqual(result["ave_risk_score_block_threshold"], 70.0)
        self.assertTrue(any("高风险拦截线" in flag for flag in result["ave_risk_flags"]))

    def test_fractional_ave_risk_score_is_normalized_to_percent(self):
        result = summarize_contract_risk({"risk_score": 0.8, "err_code": "0"})
        self.assertEqual(result["ave_risk_score_pct"], 80.0)
        self.assertTrue(any("高风险拦截线" in flag for flag in result["ave_risk_flags"]))

    def test_numeric_ave_risk_score_below_threshold_is_not_hard_blocked_by_score_alone(self):
        result = summarize_contract_risk({"risk_score": 69, "err_code": "0"})
        self.assertEqual(result["ave_risk_score_pct"], 69.0)
        self.assertFalse(any("高风险拦截线" in flag for flag in result["ave_risk_flags"]))

    def test_contract_audit_marks_missing_permissions_and_holder_data_incomplete(self):
        result = summarize_contract_risk({
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2, "err_code": "0",
        })
        self.assertTrue(result["ave_risk_checked"])
        self.assertFalse(result["ave_security_complete"])
        self.assertIn("token_holders_rank", result["ave_security_missing_fields"])

    def test_contract_audit_complete_only_when_all_required_fields_present(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2,
            "token_holders_rank": [{"percent": 0.02, "is_lp": False} for _ in range(10)],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertTrue(result["ave_security_complete"])
        self.assertEqual(result["ave_security_missing_fields"], [])
        self.assertEqual(result["ave_holder_rows_checked"], 10)
        self.assertEqual(result["ave_top10_holder_percent"], 20.0)
        self.assertEqual(result["ave_creator_percent"], 1.2)


    def test_market_discovery_preserves_malformed_numeric_fields_as_unknown(self):
        payload = [{
            "chain": "solana", "token": "MintMalformed", "name": "Malformed", "symbol": "BAD",
            "price": "NaN", "tvl": "not-a-number", "tx_volume_u_24h": float("inf"),
            "buy_tx_count_24h": True, "sell_tx_count_24h": "-2",
            "price_change_24h": "unknown", "fdv": "-Infinity", "market_cap": "bad",
            "holders": "many",
        }]
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", side_effect=lambda path, params=None: payload if params and params.get("topic") == "new" else []):
                rows, errors = discover_market_tokens()
        self.assertEqual(errors, [])
        row = rows[0]
        for field in ("price_usd", "liquidity_usd", "volume_24h_usd", "buys_24h",
                      "sells_24h", "price_change_24h_pct", "fdv_usd", "market_cap_usd", "holders"):
            self.assertIsNone(row[field], field)
        self.assertTrue(row["ave_price_change_24h_invalid"])

    def test_contract_risk_malformed_creator_and_holder_percentages_are_incomplete(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": "NaN",
            "token_holders_rank": [{"percent": "not-a-number", "is_lp": False}] +
                                  [{"percent": 0.01, "is_lp": False} for _ in range(9)],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])
        self.assertIsNone(result["ave_creator_percent"])
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertTrue(any("creator_percent" in field for field in result["ave_security_missing_fields"]))
        self.assertTrue(any("token_holders_rank.percent" in field for field in result["ave_security_missing_fields"]))

    def test_zero_is_a_valid_explicit_market_value(self):
        payload = [{"chain": "solana", "token": "MintZero", "name": "Zero", "symbol": "ZERO",
                    "tvl": 0, "tx_volume_u_24h": 0, "buy_tx_count_24h": 0, "sell_tx_count_24h": 0}]
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", side_effect=lambda path, params=None: payload if params and params.get("topic") == "new" else []):
                rows, _ = discover_market_tokens()
        self.assertEqual(rows[0]["liquidity_usd"], 0.0)
        self.assertEqual(rows[0]["volume_24h_usd"], 0.0)
        self.assertEqual(rows[0]["buys_24h"], 0)
        self.assertEqual(rows[0]["sells_24h"], 0)

    def test_ave_merge_preserves_observed_zero_but_replaces_launchpad_placeholders(self):
        observed = {
            "dex": "raydium", "sources": ["DexScreener"],
            "liquidity_usd": 0, "volume_24h_usd": 0, "buys_24h": 0,
            "sells_24h": 0, "price_usd": None,
        }
        _merge_ave_market_metrics(observed, {
            "liquidity_usd": 50000, "volume_24h_usd": 12000,
            "buys_24h": 80, "sells_24h": 20, "price_usd": 0.01,
        })
        self.assertEqual(observed["liquidity_usd"], 0)
        self.assertEqual(observed["volume_24h_usd"], 0)
        self.assertEqual(observed["buys_24h"], 0)
        self.assertEqual(observed["sells_24h"], 0)
        self.assertEqual(observed["price_usd"], 0.01)

        placeholder = {
            "dex": "unindexed_launchpad", "liquidity_usd": 0,
            "volume_24h_usd": 0, "buys_24h": 0, "sells_24h": 0,
        }
        _merge_ave_market_metrics(placeholder, {
            "liquidity_usd": 50000, "volume_24h_usd": 12000,
            "buys_24h": 80, "sells_24h": 20,
        })
        self.assertEqual(placeholder["liquidity_usd"], 50000)
        self.assertEqual(placeholder["volume_24h_usd"], 12000)
        self.assertEqual(placeholder["buys_24h"], 80)
        self.assertEqual(placeholder["sells_24h"], 20)

    def test_invalid_ave_change_observation_remains_a_decision_blocker(self):
        from meme_researcher.decision import assess_token
        result = assess_token({
            "chain": "solana", "price_change_24h_pct": 8.0,
            "ave_price_change_24h_invalid": True,
        })
        self.assertTrue(any("AVE 曾返回格式无效" in item for item in result.get("objections", [])))

    def test_market_discovery_sweeps_and_deduplicates_topics(self):
        calls = []
        def fake_request(path, params=None):
            calls.append(params["topic"])
            if params["topic"] == "new":
                return [{"chain":"solana","token":"MintA","name":"Alpha","symbol":"A","price_change_24h":12}]
            if params["topic"] == "gainer":
                return [{"chain":"solana","token":"MintA","name":"Alpha","symbol":"A","price_change_24h":12},
                        {"chain":"bsc","token":"0xBee","name":"Bee","symbol":"B","price_change_24h":18}]
            return []
        with patch.dict(os.environ, {"AVE_API_KEY":"test-key"}):
            with patch("meme_researcher.ave._request", side_effect=fake_request):
                rows, errors = discover_market_tokens()
        self.assertEqual(set(calls), {"new","hot","meme","gainer","loser","solana","bsc"})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["ave_source_topics"], ["new","gainer"])
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
