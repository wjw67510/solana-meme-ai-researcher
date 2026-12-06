import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.wallets import monitor_smart_wallets, compare_wallet_history


class SmartWalletMonitorTests(unittest.TestCase):
    def test_missing_key_is_reported_without_failing_pipeline(self):
        with patch.dict(os.environ, {}, clear=True):
            result = monitor_smart_wallets([])
        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(result["wallet_count"], 0)

    def test_weekly_wallet_positions_are_matched_to_candidate_tokens(self):
        payload = {"entries": [
            {"walletAddress": "WalletOne", "username": "trader1", "rank": 1,
             "realizedPnl": 1200, "topPositions": [{"mint": "MintABC"}]},
            {"walletAddress": "WalletTwo", "rank": 2,
             "realizedPnl": 800, "topPositions": [{"mint": "MintABC"}]},
        ]}
        candidates = [{"chain": "solana", "token_address": "MintABC"}]
        with patch.dict(os.environ, {"PUMP_API_KEY": "test-key"}):
            with patch("meme_researcher.wallets._get_json", return_value=payload):
                result = monitor_smart_wallets(candidates)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["wallet_count"], 2)
        self.assertEqual(candidates[0]["smart_wallet_overlap_count"], 2)
        self.assertEqual(candidates[0]["smart_wallets"], ["WalletOne", "WalletTwo"])

    def test_wallet_history_tracks_repeat_wallet_and_rank_movement(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "wallets.jsonl"
            path.write_text(json.dumps({"wallets": [
                {"wallet": "WalletOne", "rank": 4, "pnl": 100}
            ]}) + chr(10), encoding="utf-8")
            current = {"wallets": [
                {"wallet": "WalletOne", "rank": 2, "pnl": 150},
                {"wallet": "WalletTwo", "rank": 1, "pnl": 300},
            ]}
            summary = compare_wallet_history(path, current)
            self.assertEqual(summary["repeated_wallets"], 1)
            self.assertEqual(current["wallets"][0]["rank_change"], 2)
            self.assertEqual(current["wallets"][0]["pnl_change"], 50.0)
            self.assertFalse(current["wallets"][1]["previously_seen"])


    def test_solana_mint_case_mismatch_does_not_create_smart_wallet_overlap(self):
        payload = {"entries": [
            {"walletAddress": "WalletOne", "rank": 1,
             "topPositions": [{"mint": "MintABC"}]},
        ]}
        candidates = [{"chain": "solana", "token_address": "mintabc"}]
        with patch.dict(os.environ, {"PUMP_API_KEY": "test-key"}):
            with patch("meme_researcher.wallets._get_json", return_value=payload):
                monitor_smart_wallets(candidates)
        self.assertEqual(candidates[0]["smart_wallet_overlap_count"], 0)
        self.assertEqual(candidates[0]["smart_wallets"], [])


if __name__ == "__main__":
    unittest.main()
