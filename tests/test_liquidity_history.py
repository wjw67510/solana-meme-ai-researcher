import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from meme_researcher.history import append_snapshot, load_liquidity_observations
from meme_researcher.wallet_flow import analyze_early_wallet_flow


class LiquidityHistoryTests(unittest.TestCase):
    def test_snapshots_persist_and_load_liquidity_by_chain_and_token(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {
                "generated_at": "2026-12-06T10:00:00+00:00",
                "results": [
                    {"chain": "solana", "token_address": "MintA", "price_usd": 0.1, "liquidity_usd": 1000},
                    {"chain": "bsc", "token_address": "MintA", "price_usd": 0.2, "liquidity_usd": 500},
                ],
            })
            append_snapshot(path, {
                "generated_at": "2026-12-06T10:10:00+00:00",
                "results": [
                    {"chain": "solana", "token_address": "MintA", "price_usd": 0.08, "liquidity_usd": 650},
                ],
            })
            solana = load_liquidity_observations(path, "SOLANA", "minta")
            bsc = load_liquidity_observations(path, "bsc", "minta")
            self.assertEqual([x["liquidity_usd"] for x in solana], [1000, 650])
            self.assertEqual(len(bsc), 1)
            self.assertEqual(bsc[0]["liquidity_usd"], 500)

    def test_liquidity_loader_ignores_bad_rows_and_unknown_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            path.write_text(
                json.dumps({"generated_at": "bad", "results": [
                    {"chain": "solana", "token_address": "MintA", "liquidity_usd": 100}
                ]}) + "\\n" +
                json.dumps({"generated_at": "2026-12-06T10:00:00+00:00", "results": [
                    {"chain": "solana", "token_address": "MintA", "liquidity_usd": "unknown"}
                ]}) + "\\n",
                encoding="utf-8",
            )
            self.assertEqual(load_liquidity_observations(path, "solana", "MintA"), [])

    def test_rapid_drop_requires_two_real_observations_within_15_minutes(self):
        result = analyze_early_wallet_flow([], 900, liquidity_observations=[
            {"timestamp": 1000, "liquidity_usd": 1000},
            {"timestamp": 1600, "liquidity_usd": 650},
        ])
        self.assertEqual(result["liquidity_change_pct"], -35.0)
        self.assertEqual(result["liquidity_last_interval_change_pct"], -35.0)
        self.assertEqual(result["liquidity_last_interval_minutes"], 10.0)
        self.assertTrue(result["rapid_liquidity_drop"])

    def test_rapid_drop_not_triggered_for_stale_or_single_observation(self):
        stale = analyze_early_wallet_flow([], 900, liquidity_observations=[
            {"timestamp": 1000, "liquidity_usd": 1000},
            {"timestamp": 2200, "liquidity_usd": 500},
        ])
        single = analyze_early_wallet_flow([], 900, liquidity_observations=[
            {"timestamp": 1000, "liquidity_usd": 1000},
        ])
        self.assertFalse(stale["rapid_liquidity_drop"])
        self.assertFalse(single["rapid_liquidity_drop"])
        self.assertIsNone(single["liquidity_last_interval_change_pct"])


if __name__ == "__main__":
    unittest.main()
