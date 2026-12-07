import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.early_flow import track_early_flow


class EarlyFlowTests(unittest.TestCase):
    def test_second_scan_reports_buyer_and_liquidity_deltas(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "early.json"
            first = [{
                "chain": "solana", "token_address": "MintA",
                "liquidity_usd": 10000, "buyers_5m": 8,
                "buys_5m": 12, "sells_5m": 3,
            }]
            one = track_early_flow(first, path)
            self.assertEqual(one["tokens_compared_with_previous_scan"], 0)
            second = [{
                "chain": "solana", "token_address": "MintA",
                "liquidity_usd": 12500, "buyers_5m": 13,
                "buys_5m": 20, "sells_5m": 4,
            }]
            two = track_early_flow(second, path)
            self.assertEqual(two["tokens_compared_with_previous_scan"], 1)
            self.assertEqual(second[0]["early_flow"]["liquidity_delta_usd_since_previous_scan"], 2500)
            self.assertEqual(second[0]["early_flow"]["unique_buyers_5m_delta_since_previous_scan"], 5)
            self.assertAlmostEqual(second[0]["early_flow"]["buy_sell_ratio_5m"], 5.0)

    def test_non_finite_market_values_are_kept_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = {
                "chain": "solana", "token_address": "MintNonFinite",
                "liquidity_usd": float("nan"), "buyers_5m": float("inf"),
                "buys_5m": float("nan"), "sells_5m": 2,
            }
            track_early_flow([item], Path(tmp) / "early.json")
            self.assertIsNone(item["early_flow"]["buy_sell_ratio_5m"])
            saved = json.loads((Path(tmp) / "early.json").read_text(encoding="utf-8"))
            row = saved["tokens"]["solana:MintNonFinite"]
            self.assertIsNone(row["liquidity_usd"])
            self.assertIsNone(row["buyers_5m"])
            self.assertIsNone(row["buys_5m"])

    def test_creator_and_snipers_remain_unknown_when_provider_has_no_wallet_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            item = {"chain": "solana", "token_address": "MintB", "liquidity_usd": 100}
            track_early_flow([item], Path(tmp) / "early.json")
            self.assertEqual(item["early_flow"]["creator_wallet_linkage"], "unknown")
            self.assertEqual(item["early_flow"]["sniper_wallet_status"], "not_available")
            self.assertIsNone(item["early_flow"]["sniper_wallets"])


if __name__ == "__main__":
    unittest.main()
