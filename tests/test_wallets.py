import os
import unittest
from unittest.mock import patch

from meme_researcher.wallets import monitor_smart_wallets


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
        candidates = [{"chain": "solana", "token_address": "mintabc"}]
        with patch.dict(os.environ, {"PUMP_API_KEY": "test-key"}):
            with patch("meme_researcher.wallets._get_json", return_value=payload):
                result = monitor_smart_wallets(candidates)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["wallet_count"], 2)
        self.assertEqual(candidates[0]["smart_wallet_overlap_count"], 2)
        self.assertEqual(candidates[0]["smart_wallets"], ["WalletOne", "WalletTwo"])


if __name__ == "__main__":
    unittest.main()
