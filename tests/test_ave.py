import os
import unittest
from unittest.mock import patch

from meme_researcher.ave import discover_market_tokens, discover_new_tokens, summarize_contract_risk


class AveTests(unittest.TestCase):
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

    def test_ave_listing_timestamp_is_not_mislabeled_as_pool_age(self):
        payload = [{
            "chain": "solana", "token": "MintAge", "name": "Age", "symbol": "AGE",
            "created_at": 1700000000,
        }]
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", side_effect=lambda path, params=None: payload if params and params.get("topic") == "new" else []):
                rows, errors = discover_market_tokens()
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["pool_age_hours"])
        self.assertIsNotNone(rows[0]["ave_listing_age_hours"])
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


    def test_holder_concentration_skips_pool_and_burn_rows_before_selecting_top_ten(self):
        rows = [
            {"percent": 0.80, "is_lp": True},
            {"percent": 0.50, "holder_type": "burn"},
            *[{"percent": 0.02, "address": f"wallet-{i}"} for i in range(10)],
        ]
        result = summarize_contract_risk({
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2, "token_holders_rank": rows, "err_code": "0",
        })
        self.assertEqual(result["ave_top10_holder_percent"], 20.0)
        self.assertEqual(result["ave_holder_rows_checked"], 10)
        self.assertEqual(result["ave_holder_rows_excluded"], 2)
        self.assertEqual(result["ave_holder_distribution_status"], "complete")
        self.assertTrue(result["ave_security_complete"])

    def test_holder_concentration_is_unknown_when_only_nine_economic_holders_remain(self):
        rows = [
            {"percent": 0.70, "is_lp": True},
            *[{"percent": 0.01, "address": f"wallet-{i}"} for i in range(9)],
        ]
        result = summarize_contract_risk({"token_holders_rank": rows, "err_code": "0"})
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertEqual(result["ave_holder_rows_checked"], 9)
        self.assertEqual(result["ave_holder_distribution_status"], "insufficient_economic_holders")
        self.assertFalse(result["ave_security_complete"])

    def test_invalid_holder_percentages_do_not_become_zero_or_safe(self):
        rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        rows[3] = {"percent": "not-a-number", "address": "wallet-3"}
        result = summarize_contract_risk({"token_holders_rank": rows, "err_code": "0"})
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertEqual(result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertFalse(result["ave_security_complete"])

    def test_known_pool_and_burn_addresses_are_excluded(self):
        rows = [
            {"percent": 0.75, "address": "0x000000000000000000000000000000000000dead"},
            *[{"percent": 0.015, "address": f"wallet-{i}"} for i in range(10)],
        ]
        result = summarize_contract_risk({"token_holders_rank": rows, "err_code": "0"})
        self.assertEqual(result["ave_top10_holder_percent"], 15.0)
        self.assertEqual(result["ave_holder_rows_excluded"], 1)


    def test_string_lp_flag_is_excluded_and_not_counted_as_economic_holder(self):
        rows = [
            {"percent": 0.80, "is_lp": "true"},
            *[{"percent": 0.01, "address": f"wallet-{i}"} for i in range(9)],
        ]
        result = summarize_contract_risk({"token_holders_rank": rows, "err_code": "0"})
        self.assertEqual(result["ave_holder_rows_excluded"], 1)
        self.assertEqual(result["ave_holder_rows_checked"], 9)
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertFalse(result["ave_security_complete"])


    def test_boolean_or_impossible_aggregate_holder_percentages_fail_closed(self):
        boolean_rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        boolean_rows[0]["percent"] = True
        boolean_result = summarize_contract_risk({"token_holders_rank": boolean_rows, "err_code": "0"})
        self.assertEqual(boolean_result["ave_holder_rows_invalid"], 1)
        self.assertFalse(boolean_result["ave_security_complete"])

        oversized_rows = [{"percent": 0.20, "address": f"wallet-{i}"} for i in range(10)]
        oversized_result = summarize_contract_risk({"token_holders_rank": oversized_rows, "err_code": "0"})
        self.assertIsNone(oversized_result["ave_top10_holder_percent"])
        self.assertEqual(oversized_result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertFalse(oversized_result["ave_security_complete"])


if __name__ == "__main__":
    unittest.main()
