import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from meme_researcher.gmgn import enrich_with_gmgn, fetch_trending


class GmgnTests(unittest.TestCase):
    def test_missing_key_does_not_call_cli(self):
        with patch.dict(os.environ, {}, clear=True):
            rows, error = fetch_trending(chain="solana", runner=lambda *a, **k: self.fail("must not run"))
        self.assertEqual(rows, [])
        self.assertIn("GMGN_API_KEY", error)

    def test_trending_cli_rows_are_normalized(self):
        payload = {"data": {"list": [{"address": "Mint1", "symbol": "ABC", "rank": 3,
                                      "smart_degen_count": 4, "top10_holder_rate": 0.21}]}}
        calls = []
        def runner(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch.dict(os.environ, {"GMGN_API_KEY": "test-key"}):
            rows, error = fetch_trending(chain="solana", runner=runner)
        self.assertIsNone(error)
        self.assertEqual(rows[0]["token_address"], "Mint1")
        self.assertEqual(rows[0]["gmgn_smart_degen_count"], 4)
        self.assertIn("--raw", calls[0])

    def test_gmgn_match_adds_radar_context_but_not_security_pass(self):
        candidate = {"chain": "solana", "token_address": "Mint1", "research_notes": []}
        def fetcher(*, chain, limit):
            if chain == "solana":
                return ([{"chain": chain, "token_address": "Mint1", "gmgn_rank": 2,
                          "gmgn_smart_degen_count": 5}], None)
            return ([], None)
        with patch.dict(os.environ, {"GMGN_API_KEY": "test-key"}):
            summary = enrich_with_gmgn([candidate], fetcher=fetcher)
        self.assertEqual(summary["matched_tokens"], 1)
        self.assertTrue(candidate["gmgn_trending"])
        self.assertNotIn("ave_security_complete", candidate)
        self.assertNotIn("GMGN", candidate.get("sources", []))


if __name__ == "__main__":
    unittest.main()
