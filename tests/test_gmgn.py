import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from meme_researcher.gmgn import (
    _nodes, enrich_with_gmgn, fetch_token_diligence, fetch_trending,
)


class GmgnTests(unittest.TestCase):
    def test_missing_key_does_not_call_cli(self):
        with patch.dict(os.environ, {}, clear=True):
            rows, error = fetch_trending(chain="solana", runner=lambda *a, **k: self.fail("must not run"))
        self.assertEqual(rows, [])
        self.assertIn("GMGN_API_KEY", error)

    def test_trending_command_and_nested_tokens_are_normalized(self):
        payload = {"data": [{"chain": "sol", "tokens": [
            {"address": "Mint1", "symbol": "ABC", "rank": 3,
             "smart_degen_count": 4, "top_10_holder_rate": 0.21}
        ]}]}
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch.dict(os.environ, {"GMGN_API_KEY": "test-key", "GMGN_PRIVATE_KEY": "must-not-pass"}):
            rows, error = fetch_trending(chain="solana", runner=runner)
        self.assertIsNone(error)
        self.assertEqual(rows[0]["token_address"], "Mint1")
        self.assertEqual(rows[0]["gmgn_smart_degen_count"], 4)
        self.assertIn("5m", calls[0])
        self.assertIn("--raw", calls[0])
        self.assertNotIn("GMGN_PRIVATE_KEY", calls[0])
        self.assertNotIn("GMGN_PRIVATE_KEY", calls[0])

    def test_trending_normalizes_5m_aliases_and_preserves_unknown_metrics(self):
        payload = {"data": [{"tokens": [{
            "address": "Mint5m", "symbol": "EARLY",
            "volume_5m_usd": "1234.50",
            "independent_buyers_5m": "19",
            "unique_sellers_5m": 4,
            "buy_tx_count_5m": "23",
            "sell_count_5m": 7,
            "holder_count": "88",
        }]}]}
        def runner(command, **kwargs):
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch.dict(os.environ, {"GMGN_API_KEY": "test-key"}):
            rows, error = fetch_trending(chain="solana", runner=runner)
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["gmgn_volume_5m"], 1234.5)
        self.assertEqual(rows[0]["gmgn_buyers_5m"], 19)
        self.assertEqual(rows[0]["gmgn_sellers_5m"], 4)
        self.assertEqual(rows[0]["gmgn_buys_5m"], 23)
        self.assertEqual(rows[0]["gmgn_sells_5m"], 7)
        self.assertEqual(rows[0]["gmgn_holder_count"], 88)

    def test_trending_reads_nested_5m_metrics_without_using_24h_counts(self):
        payload = {"data": [{"tokens": [{
            "address": "MintNested",
            "transactions": {"m5": {"buyers": 11, "sellers": 3, "buys": 14, "sells": 4}},
            "volume": {"m5": "987.6", "h24": "999999"},
        }]}]}
        def runner(command, **kwargs):
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch.dict(os.environ, {"GMGN_API_KEY": "test-key"}):
            rows, error = fetch_trending(chain="solana", runner=runner)
        self.assertIsNone(error)
        self.assertEqual(rows[0]["gmgn_volume_5m"], 987.6)
        self.assertEqual(rows[0]["gmgn_buyers_5m"], 11)
        self.assertEqual(rows[0]["gmgn_sellers_5m"], 3)
        self.assertEqual(rows[0]["gmgn_buys_5m"], 14)
        self.assertEqual(rows[0]["gmgn_sells_5m"], 4)

    def test_token_diligence_uses_only_info_and_security(self):
        payload = {"data": {"dev": {"creator_address": "Creator1", "creator_token_status": "hold"},
                            "stat": {"top_10_holder_rate": 0.31, "dev_team_hold_rate": 0.12,
                                     "creator_hold_rate": 0.04},
                            "rug_ratio": 0.41, "is_honeypot": False}}
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch.dict(os.environ, {"GMGN_API_KEY": "test-key"}):
            details, errors = fetch_token_diligence(chain="solana", address="Mint1", runner=runner)
        self.assertEqual(errors, [])
        self.assertEqual(details["gmgn_creator_address"], "Creator1")
        self.assertEqual(details["gmgn_top10_holder_rate"], 0.31)
        self.assertEqual(details["gmgn_rug_ratio"], 0.41)
        self.assertEqual(len(calls), 2)
        self.assertIn("token", calls[0])
        self.assertIn("security", calls[1])
        self.assertTrue(all("swap" not in call for call in calls))

    def test_token_diligence_normalizes_migration_sniper_and_bundler_fields(self):
        payload = {"data": {"security": {
            "is_migrated": True, "bonding_curve_progress": 100,
            "sniper_count": 1, "bundler_count": 2,
            "risk_info": ["sniper_count=1", "bundler_count=2"],
        }}}
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch.dict(os.environ, {"GMGN_API_KEY": "test-key"}):
            details, errors = fetch_token_diligence(chain="solana", address="Mint1", runner=runner)
        self.assertEqual(errors, [])
        self.assertIs(details["is_migrated"], True)
        self.assertEqual(details["bonding_curve_progress"], 100)
        self.assertEqual(details["sniper_count"], 1)
        self.assertEqual(details["bundler_count"], 2)

    def test_enrichment_matches_chain_and_address_and_caps_diligence(self):
        candidates = [
            {"chain": "solana", "token_address": "Mint1", "research_score": 90},
            {"chain": "solana", "token_address": "Mint2", "research_score": 80},
            {"chain": "bsc", "token_address": "Mint1", "research_score": 70},
        ]
        def fetcher(*, chain, limit, interval):
            if chain == "solana":
                return ([{"chain": chain, "token_address": "Mint1", "gmgn_rank": 2}], None)
            if chain == "bsc":
                return ([{"chain": chain, "token_address": "Mint1", "gmgn_rank": 1}], None)
            return ([], None)
        checked = []
        def diligence_fetcher(*, chain, address):
            checked.append((chain, address))
            return ({"gmgn_diligence_status": "complete_fields", "gmgn_rug_ratio": 0.1}, [])
        with patch.dict(os.environ, {"GMGN_API_KEY": "test-key"}):
            summary = enrich_with_gmgn(candidates, fetcher=fetcher, diligence_fetcher=diligence_fetcher)
        self.assertEqual(summary["matched_tokens"], 2)
        self.assertEqual(summary["diligence_checked"], 2)
        self.assertEqual(set(checked), {("solana", "Mint1"), ("bsc", "Mint1")})
        self.assertNotIn("gmgn_trending", candidates[1])
        self.assertNotIn("ave_security_complete", candidates[0])

    def test_nested_data_objects_are_found(self):
        rows = _nodes({"data": {"new_creation": [{"address": "A"}], "completed": [{"address": "B"}]}})
        self.assertEqual({row["address"] for row in rows}, {"A", "B"})


if __name__ == "__main__":
    unittest.main()
