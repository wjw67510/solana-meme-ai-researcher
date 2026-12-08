import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from meme_researcher.history import append_snapshot, compare_candidate_rechecks


class BuyPressureBaselineTests(unittest.TestCase):
    def test_latest_comparable_pool_pair_survives_newer_price_only_rows(self):
        now = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "2026-12-08T08:00:00+00:00", "results": [{
                "chain": "solana", "token_address": "MintA", "pair_address": "PoolA",
                "dex": "raydium", "price_usd": 1, "liquidity_usd": 10000,
                "buys_1h": 10, "sells_1h": 5,
            }]})
            append_snapshot(path, {"generated_at": "2026-12-08T09:00:00+00:00", "results": [{
                "chain": "solana", "token_address": "MintA", "price_usd": 1.1, "liquidity_usd": 10500,
            }]})
            result = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MintA", "pair_address": "PoolA",
                "buys_1h": 0, "sells_1h": 10,
            }], now=now)
        observation = result["observations"][0]
        self.assertTrue(observation["buy_pressure_evaluated"])
        self.assertEqual(observation["buy_pressure_delta_pct"], -100.0)
        self.assertEqual(observation["buy_pressure_baseline_timestamp"], "2026-12-08T08:00:00+00:00")
        self.assertEqual(observation["buy_pressure_baseline_pair_address"], "PoolA")
        self.assertIn("买卖笔数关系由买方占优转为卖方占优", observation["signals"])

    def test_different_pool_or_missing_baseline_is_not_compared(self):
        now = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            path.write_text(json.dumps({
                "generated_at": "2026-12-08T09:00:00+00:00",
                "results": [{
                    "chain": "solana", "token_address": "MintA",
                    "pair_address": "PoolA", "buys_1h": 10, "sells_1h": 5,
                }],
            }) + "\n", encoding="utf-8")
            result = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MintA",
                "pair_address": "PoolB", "buys_1h": 1, "sells_1h": 10,
            }], now=now)
        observation = result["observations"][0]
        self.assertFalse(observation["buy_pressure_evaluated"])
        self.assertIsNone(observation["buy_pressure_delta_pct"])
        self.assertEqual(observation["buy_pressure_comparison_scope"],
                         "缺少同一交易池的有效历史或当前买卖笔数")

    def test_latest_valid_same_pool_baseline_wins_and_future_rows_are_ignored(self):
        now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-08T08:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintA", "pair_address": "PoolA", "buys_1h": 10, "sells_1h": 5}]},
            {"generated_at": "2026-12-08T09:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintA", "pair_address": "PoolA", "buys_1h": 30, "sells_1h": 10}]},
            {"generated_at": "2026-12-08T12:05:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintA", "pair_address": "PoolA", "buys_1h": 1000, "sells_1h": 1}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MintA", "pair_address": "PoolA",
                "buys_1h": 15, "sells_1h": 10,
            }], now=now)
        observation = result["observations"][0]
        self.assertTrue(observation["buy_pressure_evaluated"])
        self.assertEqual(observation["buy_pressure_delta_pct"], -50.0)
        self.assertEqual(observation["buy_pressure_baseline_timestamp"], "2026-12-08T09:00:00+00:00")

    def test_invalid_current_counts_are_not_compared_as_zero(self):
        now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            path.write_text(json.dumps({
                "generated_at": "2026-12-08T11:00:00+00:00",
                "results": [{
                    "chain": "solana", "token_address": "MintA",
                    "pair_address": "PoolA", "buys_1h": 10, "sells_1h": 5,
                }],
            }) + "\n", encoding="utf-8")
            for field, invalid in (("buys_1h", True), ("sells_1h", -1),
                                   ("buys_1h", "not-a-number"), ("sells_1h", float("inf"))):
                with self.subTest(field=field, invalid=repr(invalid)):
                    current = {
                        "chain": "solana", "token_address": "MintA", "pair_address": "PoolA",
                        "buys_1h": 15, "sells_1h": 10,
                    }
                    current[field] = invalid
                    result = compare_candidate_rechecks(path, [current], now=now)
                    observation = result["observations"][0]
                    self.assertFalse(observation["buy_pressure_evaluated"])
                    self.assertIsNone(observation["buy_pressure_delta_pct"])


if __name__ == "__main__":
    unittest.main()
