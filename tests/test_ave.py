import os
import unittest
from unittest.mock import patch

from meme_researcher.ave import discover_market_tokens, discover_new_tokens, fetch_pair_swap_transactions, summarize_contract_risk


class AveTests(unittest.TestCase):
    @staticmethod
    def _complete_security_payload(holder_rows):
        return {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2, "token_holders_rank": holder_rows, "err_code": "0",
        }

    def test_ave_pair_swap_feed_normalizes_buys_and_sells_and_attests_complete_window(self):
        from_time, to_time = 1_700_000_000, 1_700_000_900
        payload = {
            "txs": [
                {
                    "from_token_address": "0xquote", "to_token_address": "0xToken",
                    "to_token_amount": "1250", "amount_usd": "25.5",
                    "tx_time": to_time - 10, "wallet_address": "0xBuyer",
                    "tx_hash": "buy-hash", "block_number": 123,
                },
                {
                    "from_token_address": "0xToken", "to_token_address": "0xquote",
                    "from_token_amount": "400", "amount_usd": "8.2",
                    "tx_time": to_time - 5, "sender_address": "0xSeller",
                    "tx_hash": "sell-hash", "block_number": 124,
                },
            ],
            "total_count": 2,
        }
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", return_value=payload) as request:
                rows, coverage = fetch_pair_swap_transactions(
                    "0xPair", "ethereum", "0xToken",
                    from_time=from_time, to_time=to_time, limit=300,
                )
        request.assert_called_once_with(
            "/txs/0xPair-eth",
            {"limit": 300, "from_time": from_time, "to_time": to_time, "sort": "desc"},
        )
        self.assertEqual([row["side"] for row in rows], ["buy", "sell"])
        self.assertEqual([row["wallet_address"] for row in rows], ["0xBuyer", "0xSeller"])
        self.assertEqual([row["token_delta"] for row in rows], [1250.0, 400.0])
        self.assertTrue(coverage["complete"])
        self.assertEqual(coverage["accepted_rows"], 2)

    def test_ave_pair_swap_feed_does_not_attest_truncated_or_malformed_rows(self):
        from_time, to_time = 1_700_000_000, 1_700_000_900
        payload = {
            "txs": [{
                "from_token_address": "0xquote", "to_token_address": "0xToken",
                "to_token_amount": "1", "amount_usd": "1",
                "tx_time": to_time - 1, "wallet_address": "0xBuyer",
            }],
            "total_count": 301,
        }
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", return_value=payload):
                rows, coverage = fetch_pair_swap_transactions(
                    "0xPair", "ethereum", "0xToken",
                    from_time=from_time, to_time=to_time, limit=300,
                )
        self.assertFalse(coverage["complete"])
        self.assertEqual(coverage["status"], "partial_or_unattested")

    def test_missing_key_skips_ave_without_network_call(self):
        with patch.dict(os.environ, {}, clear=True):
            rows, errors = discover_new_tokens()
        self.assertEqual(rows, [])
        self.assertTrue(any("AVE_API_KEY" in x or "未连接" in x for x in errors))

    def test_ave_supply_fields_capture_total_circulating_and_mintability(self):
        from meme_researcher.ave import _token_supply_observations
        observed = _token_supply_observations({
            "total": "21000000", "current_price_usd": "2", "market_cap": "12000000",
            "decimal": 9, "is_mintable": "0",
        })
        self.assertEqual(observed["total_supply"], 21_000_000)
        self.assertEqual(observed["circulating_supply"], 6_000_000)
        self.assertEqual(observed["circulating_supply_pct"], round(6_000_000 / 21_000_000 * 100, 4))
        self.assertEqual(observed["circulating_supply_basis"], "estimated_from_ave_market_cap_div_price")
        self.assertFalse(observed["supply_mintable"])
        self.assertEqual(observed["supply_scarcity_band"], "under_21m_reference")

    def test_ave_supply_missing_or_inconsistent_values_remain_unknown(self):
        from meme_researcher.ave import _token_supply_observations
        missing = _token_supply_observations({"total": "0", "is_mintable": "unknown"})
        self.assertIsNone(missing["total_supply"])
        self.assertIsNone(missing["circulating_supply"])
        self.assertIsNone(missing["supply_mintable"])
        inconsistent = _token_supply_observations({"total": "100", "circulating_supply": "200"})
        self.assertIsNone(inconsistent["circulating_supply"])
        self.assertIsNone(inconsistent["circulating_supply_pct"])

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
        self.assertEqual(result["ave_risk_score_block_threshold"], 65.0)
        self.assertTrue(any("高风险拦截线" in flag for flag in result["ave_risk_flags"]))

    def test_fractional_ave_risk_score_is_normalized_to_percent(self):
        result = summarize_contract_risk({"risk_score": 0.8, "err_code": "0"})
        self.assertEqual(result["ave_risk_score_pct"], 80.0)
        self.assertTrue(any("高风险拦截线" in flag for flag in result["ave_risk_flags"]))

    def test_numeric_ave_risk_score_64_is_below_hard_block_threshold(self):
        result = summarize_contract_risk({"risk_score": 64, "err_code": "0"})
        self.assertEqual(result["ave_risk_score_pct"], 64.0)
        self.assertEqual(result["ave_risk_score_block_threshold"], 65.0)
        self.assertFalse(any("高风险拦截线" in flag for flag in result["ave_risk_flags"]))

    def test_numeric_ave_risk_score_65_reaches_hard_block_threshold(self):
        result = summarize_contract_risk({"risk_score": 65, "err_code": "0"})
        self.assertEqual(result["ave_risk_score_pct"], 65.0)
        self.assertTrue(any("高风险拦截线" in flag for flag in result["ave_risk_flags"]))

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


    def test_malformed_creator_percentage_keeps_ave_security_incomplete(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": "not-a-number",
            "token_holders_rank": [{"percent": 0.02, "is_lp": False} for _ in range(10)],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])
        self.assertIsNone(result["ave_creator_percent"])
        self.assertTrue(any("creator_percent" in field for field in result["ave_security_missing_fields"]))

    def test_malformed_holder_percentage_keeps_ave_security_incomplete(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2,
            "token_holders_rank": [{"percent": 0.02, "is_lp": False} for _ in range(9)]
                + [{"percent": "NaN", "is_lp": False}],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])
        self.assertTrue(any("token_holders_rank.percent" in field for field in result["ave_security_missing_fields"]))

    def test_out_of_range_holder_percentage_keeps_ave_security_incomplete(self):
        payload = {
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2,
            "token_holders_rank": [{"percent": 0.02, "is_lp": False} for _ in range(9)]
                + [{"percent": 1.5, "is_lp": False}],
            "err_code": "0",
        }
        result = summarize_contract_risk(payload)
        self.assertFalse(result["ave_security_complete"])

    def test_ave_rate_limit_stops_remaining_board_requests_for_this_scan(self):
        from urllib.error import HTTPError
        calls = []
        def rate_limited(path, params=None):
            calls.append((path, params))
            raise HTTPError("https://prod.ave-api.com/v2/ranks", 429, "Too Many Requests", {}, None)
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", side_effect=rate_limited):
                rows, errors = discover_market_tokens()
        self.assertEqual(rows, [])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["topic"], "hot")
        self.assertTrue(any("429" in error for error in errors))

    def test_market_discovery_sweeps_and_deduplicates_topics(self):
        calls = []
        def fake_request(path, params=None):
            if path == "/tokens/trending":
                return []
            calls.append(params["topic"])
            if params["topic"] == "new":
                return [{"chain":"solana","token":"MintA","name":"Alpha","symbol":"A","price_change_24h":12,"created_at":1700000000}]
            if params["topic"] == "gainer":
                return [{"chain":"solana","token":"MintA","name":"Alpha","symbol":"A","price_change_24h":12},
                        {"chain":"bsc","token":"0xBee","name":"Bee","symbol":"B","price_change_24h":18}]
            return []
        with patch.dict(os.environ, {"AVE_API_KEY":"test-key"}):
            with patch("meme_researcher.ave._request", side_effect=fake_request):
                rows, errors = discover_market_tokens()
        self.assertEqual(set(calls), {"hot", "meme", "new", "gainer", "solana", "bsc", "base", "eth"})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["ave_source_topics"], ["new", "gainer"])
        self.assertIsNone(rows[0]["pool_age_hours"])
        self.assertIsNotNone(rows[0]["ave_listing_age_hours"])
        self.assertEqual(errors, [])



    def test_chain_specific_rank_board_uses_documented_chain_when_row_omits_it(self):
        def fake_request(path, params=None):
            if path == "/tokens/trending":
                return []
            if params and params.get("topic") == "solana":
                return [{"token": "SolOnlyMint", "name": "Solana row", "symbol": "SOLR"}]
            return []
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", side_effect=fake_request):
                rows, errors = discover_market_tokens()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["chain"], "solana")
        self.assertEqual(rows[0]["token_address"], "SolOnlyMint")
        self.assertIn("solana", rows[0]["ave_source_topics"])
        self.assertEqual(errors, [])

    def test_holder_concentration_skips_pool_and_burn_rows_before_selecting_top_ten(self):
        rows = [
            {"percent": 0.30, "is_lp": True},
            {"percent": 0.20, "holder_type": "burn"},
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
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertEqual(result["ave_holder_rows_checked"], 9)
        self.assertEqual(result["ave_holder_distribution_status"], "insufficient_economic_holders")
        self.assertFalse(result["ave_security_complete"])

    def test_holder_total_above_supply_is_incomplete_before_top_ten_truncation(self):
        rows = [{"percent": 0.03, "address": f"wallet-{i}"} for i in range(40)]
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_checked"], 40)
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertEqual(result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertFalse(result["ave_security_complete"])

    def test_holder_total_exactly_one_hundred_percent_remains_valid(self):
        rows = [{"percent": 0.1, "address": f"wallet-{i}"} for i in range(10)]
        result = summarize_contract_risk({
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2, "token_holders_rank": rows, "err_code": "0",
        })
        self.assertEqual(result["ave_holder_rows_invalid"], 0)
        self.assertEqual(result["ave_top10_holder_percent"], 100.0)
        self.assertTrue(result["ave_security_complete"])

    def test_small_holder_total_excess_is_not_hidden_by_rounding(self):
        rows = [{"percent": 0.100001, "address": f"wallet-{i}"} for i in range(10)]
        result = summarize_contract_risk({
            "is_honeypot": False, "cannot_buy": False, "cannot_sell_all": False,
            "has_black_method": False, "has_mint_method": False,
            "hidden_owner": False, "can_take_back_ownership": False,
            "creator_percent": 1.2, "token_holders_rank": rows, "err_code": "0",
        })
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertFalse(result["ave_security_complete"])

    def test_invalid_holder_percentages_do_not_become_zero_or_safe(self):
        rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        rows[3] = {"percent": "not-a-number", "address": "wallet-3"}
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertEqual(result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertFalse(result["ave_security_complete"])

    def test_holder_boolean_percentage_and_string_lp_flag_fail_complete_security(self):
        boolean_rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        boolean_rows[0] = {"percent": True, "address": "wallet-0"}
        boolean_result = summarize_contract_risk(self._complete_security_payload(boolean_rows))
        self.assertFalse(boolean_result["ave_security_complete"])
        self.assertEqual(boolean_result["ave_holder_distribution_status"], "partial_invalid_rows")

        string_lp_rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        string_lp_rows[0] = {"percent": 0.01, "address": "wallet-0", "is_lp": "false"}
        string_lp_result = summarize_contract_risk(self._complete_security_payload(string_lp_rows))
        self.assertFalse(string_lp_result["ave_security_complete"])
        self.assertEqual(string_lp_result["ave_holder_distribution_status"], "partial_invalid_rows")

    def test_duplicate_holder_addresses_do_not_inflate_concentration(self):
        rows = [{"percent": 0.03, "address": f"wallet-{i}"} for i in range(9)]
        rows.append({"percent": 0.30, "address": "wallet-0"})
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_checked"], 9)
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertEqual(result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertFalse(result["ave_security_complete"])

    def test_evm_holder_address_case_variants_are_deduplicated(self):
        rows = [{"percent": 0.02, "address": f"0x{i:040x}"} for i in range(1, 10)]
        rows.append({"percent": 0.20, "address": "0x" + "0".zfill(39) + "1"})
        # The final row duplicates the first EVM address using a case variant.
        rows[-1]["address"] = rows[0]["address"].upper()
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_checked"], 9)
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertFalse(result["ave_security_complete"])

    def test_excluded_lp_row_does_not_poison_same_economic_holder_address(self):
        rows = [{"percent": 0.70, "address": "wallet-shared", "is_lp": True}]
        rows.extend(
            {"percent": 0.01, "address": f"wallet-{i}"}
            for i in range(9)
        )
        rows.append({"percent": 0.01, "address": "wallet-shared"})
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_checked"], 10)
        self.assertEqual(result["ave_holder_rows_excluded"], 1)
        self.assertEqual(result["ave_holder_rows_invalid"], 0)
        self.assertEqual(result["ave_top10_holder_percent"], 10.0)
        self.assertEqual(result["ave_holder_distribution_status"], "complete")

    def test_excluded_holder_rows_still_require_valid_percentages(self):
        rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        rows.append({"is_lp": True, "address": "pool-with-missing-percent"})
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertEqual(result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertFalse(result["ave_security_complete"])

    def test_total_holder_percentages_are_validated_before_top_ten_truncation(self):
        rows = [{"percent": 0.10, "address": f"wallet-{i}"} for i in range(11)]
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertEqual(result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertIsNone(result["ave_top10_holder_percent"])

    def test_burn_holder_is_excluded_from_concentration_warning(self):
        rows = [
            {"percent": 0.50, "address": "0x000000000000000000000000000000000000dead"},
            *[{"percent": 0.02, "address": f"wallet-{i}"} for i in range(10)],
        ]
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_top10_holder_percent"], 20.0)
        self.assertFalse(any("集中度偏高" in flag for flag in result["ave_risk_flags"]))

    def test_economic_holder_concentration_above_40_percent_is_warned(self):
        rows = [{"percent": 0.05, "address": f"wallet-{i}"} for i in range(10)]
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_top10_holder_percent"], 50.0)
        self.assertTrue(any("集中度偏高" in flag for flag in result["ave_risk_flags"]))

    def test_solana_base58_holder_address_case_is_preserved(self):
        rows = [{"percent": 0.01, "address": f"Wallet{i}"} for i in range(8)]
        rows.extend([
            {"percent": 0.01, "address": "AbcWallet"},
            {"percent": 0.01, "address": "abcWallet"},
        ])
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_checked"], 10)
        self.assertEqual(result["ave_holder_rows_invalid"], 0)
        self.assertEqual(result["ave_top10_holder_percent"], 10.0)
        self.assertEqual(result["ave_holder_distribution_status"], "complete")

    def test_unknown_holder_types_are_retained_not_silently_excluded(self):
        rows = [
            {"percent": 0.01, "address": f"wallet-{i}", "holder_type": "unclassified"}
            for i in range(10)
        ]
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_checked"], 10)
        self.assertEqual(result["ave_holder_rows_excluded"], 0)
        self.assertEqual(result["ave_holder_distribution_status"], "complete")
        self.assertEqual(result["ave_top10_holder_percent"], 10.0)

    def test_invalid_extra_row_hides_even_ten_otherwise_valid_holders(self):
        rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        rows.append({"percent": "bad", "address": "wallet-invalid"})
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_checked"], 10)
        self.assertEqual(result["ave_holder_rows_invalid"], 1)
        self.assertEqual(result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertIsNone(result["ave_top10_holder_percent"])

    def test_explicit_exchange_holder_is_excluded_from_economic_concentration(self):
        rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        rows.append({"percent": 0.60, "address": "exchange-wallet", "is_exchange": "true"})
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_checked"], 10)
        self.assertEqual(result["ave_holder_rows_excluded"], 1)
        self.assertEqual(result["ave_holder_distribution_status"], "complete")
        self.assertEqual(result["ave_top10_holder_percent"], 10.0)

    def test_known_pool_and_burn_addresses_are_excluded(self):
        rows = [
            {"percent": 0.75, "address": "0x000000000000000000000000000000000000dead"},
            *[{"percent": 0.015, "address": f"wallet-{i}"} for i in range(10)],
        ]
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_top10_holder_percent"], 15.0)
        self.assertEqual(result["ave_holder_rows_excluded"], 1)


    def test_string_lp_flag_is_excluded_and_not_counted_as_economic_holder(self):
        rows = [
            {"percent": 0.80, "is_lp": "true"},
            *[{"percent": 0.01, "address": f"wallet-{i}"} for i in range(9)],
        ]
        result = summarize_contract_risk(self._complete_security_payload(rows))
        self.assertEqual(result["ave_holder_rows_excluded"], 1)
        self.assertEqual(result["ave_holder_rows_checked"], 9)
        self.assertIsNone(result["ave_top10_holder_percent"])
        self.assertFalse(result["ave_security_complete"])


    def test_boolean_or_impossible_aggregate_holder_percentages_fail_closed(self):
        boolean_rows = [{"percent": 0.01, "address": f"wallet-{i}"} for i in range(10)]
        boolean_rows[0]["percent"] = True
        boolean_result = summarize_contract_risk(self._complete_security_payload(boolean_rows))
        self.assertEqual(boolean_result["ave_holder_rows_invalid"], 1)
        self.assertFalse(boolean_result["ave_security_complete"])

        oversized_rows = [{"percent": 0.20, "address": f"wallet-{i}"} for i in range(10)]
        oversized_result = summarize_contract_risk(self._complete_security_payload(oversized_rows))
        self.assertIsNone(oversized_result["ave_top10_holder_percent"])
        self.assertEqual(oversized_result["ave_holder_distribution_status"], "partial_invalid_rows")
        self.assertFalse(oversized_result["ave_security_complete"])


    def test_ave_homepage_hot_meme_and_trending_boards_are_swept(self):
        payload = [{"chain": "solana", "token": "MintHot", "name": "Hot", "symbol": "HOT"}]
        def fake_request(path, params=None):
            if path == "/ranks" and params and params.get("topic") in {"hot", "meme", "new", "gainer"}:
                return payload if params["topic"] == "hot" else []
            if path == "/tokens/trending" and params and params.get("chain") == "solana":
                return [{"token_address": "MintTrend", "token_symbol": "TREND"}]
            return []
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", side_effect=fake_request) as request:
                rows, errors = discover_market_tokens(limit_per_chain=20)
        self.assertEqual({row["token_address"] for row in rows}, {"MintHot", "MintTrend"})
        hot = next(row for row in rows if row["token_address"] == "MintHot")
        trend = next(row for row in rows if row["token_address"] == "MintTrend")
        self.assertIn("hot", hot["ave_source_topics"])
        self.assertIn("trending:solana", trend["ave_source_topics"])
        self.assertTrue(any(call.args[0] == "/tokens/trending" for call in request.call_args_list))
        self.assertEqual(errors, [])

if __name__ == "__main__":
    unittest.main()
