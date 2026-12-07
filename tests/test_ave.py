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



    def test_invalid_top_holder_row_is_not_summed_as_zero_or_marked_complete(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2,
            "token_holders_rank": [{"percent": "unknown"}] + [{"percent": 0.01} for _ in range(9)],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertTrue(any("token_holders_rank.percent" in item for item in result["ave_security_missing_fields"]))
        self.assertIn("token_holders_rank.percent", result["ave_security_invalid_fields"])

    def test_short_valid_holder_list_is_incomplete_not_malformed(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2,
            "token_holders_rank": [{"percent": 0.01} for _ in range(5)],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])
        self.assertTrue(any("不足10条" in item for item in result["ave_security_missing_fields"]))
        self.assertNotIn("token_holders_rank.percent", result["ave_security_invalid_fields"])

    def test_invalid_creator_percent_is_preserved_as_invalid_evidence(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 101,
            "token_holders_rank": [{"percent": 0.01} for _ in range(10)],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertIn("creator_percent", result["ave_security_invalid_fields"])
        self.assertFalse(result["ave_security_complete"])

    def test_boolean_creator_percent_is_not_normalized_to_zero(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": False,
            "token_holders_rank": [{"percent": 0.01} for _ in range(10)],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])
        self.assertIsNone(result["ave_creator_percent"])
        self.assertTrue(any("creator_percent" in item for item in result["ave_security_missing_fields"]))
        self.assertIn("creator_percent", result["ave_security_invalid_fields"])


    def test_short_valid_holder_list_preserves_observed_concentration_warning(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2,
            "token_holders_rank": [
                {"percent": 0.25, "is_lp": False},
                {"percent": 0.20, "is_lp": False},
                {"percent": 0.01, "is_lp": False},
                {"percent": 0.01, "is_lp": False},
                {"percent": 0.01, "is_lp": False},
            ],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertTrue(any(
            "已观测持有人集中度下限偏高" in flag and "至少约48.0%" in flag
            for flag in result["ave_risk_flags"]
        ))

    def test_short_holder_list_below_concentration_threshold_has_no_false_warning(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2,
            "token_holders_rank": [{"percent": 0.05, "is_lp": False} for _ in range(5)],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])
        self.assertFalse(any("集中度偏高" in flag for flag in result["ave_risk_flags"]))


if __name__ == "__main__":
    unittest.main()