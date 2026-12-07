import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from meme_researcher.history import (
    _aware_timestamp,
    append_snapshot,
    _finite_number,
    compare_candidate_rechecks,
    load_liquidity_observations,
    load_price_observations,
)


class HistoryEvidenceValidationTests(unittest.TestCase):
    def test_timestamp_requires_timezone_and_rejects_far_future(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        self.assertIsNone(_aware_timestamp("2026-12-07T11:00:00", now=now))
        self.assertIsNone(_aware_timestamp("2026-12-08T12:00:00+00:00", now=now))
        self.assertIsNone(_aware_timestamp(True, now=now))
        self.assertIsNone(_aware_timestamp("not-a-date", now=now))
        self.assertIsNotNone(_aware_timestamp("2026-12-07T11:00:00+00:00", now=now))

    def test_liquidity_history_rejects_naive_and_far_future_timestamps(self):
        now = datetime.now(timezone.utc)
        valid_time = now.replace(microsecond=0).isoformat()
        rows = [
            {"generated_at": "2026-12-07T10:00:00", "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 100}]},
            {"generated_at": "2999-01-01T00:00:00+00:00", "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 1}]},
            {"generated_at": valid_time, "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 0}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            observations = load_liquidity_observations(path, "solana", "Mint")
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["liquidity_usd"], 0)

    def test_liquidity_history_rejects_each_invalid_value_independently(self):
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        for invalid in (True, float("inf"), float("nan"), -1, "not-a-number"):
            with self.subTest(invalid=repr(invalid)), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "history.jsonl"
                row = {"generated_at": now, "results": [
                    {"chain": "solana", "token_address": "Mint", "liquidity_usd": invalid}
                ]}
                path.write_text(json.dumps(row) + "\n", encoding="utf-8")
                self.assertEqual(load_liquidity_observations(path, "solana", "Mint"), [])

    def test_price_history_rejects_naive_and_future_timestamps(self):
        rows = [
            {"generated_at": "2026-12-07T10:00:00", "results": [{"chain": "solana", "token_address": "Mint", "price_usd": 1}]},
            {"generated_at": "2999-01-01T00:00:00+00:00", "results": [{"chain": "solana", "token_address": "Mint", "price_usd": 99}]},
            {"generated_at": datetime.now(timezone.utc).isoformat(), "results": [{"chain": "solana", "token_address": "Mint", "price_usd": 2}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            observations = load_price_observations(path, "solana", "Mint")
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["price_usd"], 2)

    def test_price_history_rejects_each_invalid_value_independently(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        for invalid in (True, False, float("inf"), float("nan"), 0, -1, "not-a-number"):
            with self.subTest(invalid=repr(invalid)), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "history.jsonl"
                row = {"generated_at": now.isoformat(), "results": [
                    {"chain": "solana", "token_address": "Mint", "price_usd": invalid}
                ]}
                path.write_text(json.dumps(row) + "\n", encoding="utf-8")
                self.assertEqual(
                    load_price_observations(path, "solana", "Mint", now=now), []
                )

    def test_recheck_uses_latest_timestamp_not_last_file_line(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        newer = {
            "generated_at": "2026-12-07T11:00:00+00:00",
            "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 100,
                         "buys_1h": 10, "sells_1h": 5}],
        }
        older = {
            "generated_at": "2026-12-07T10:00:00+00:00",
            "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 200,
                         "buys_1h": 10, "sells_1h": 5}],
        }
        future = {
            "generated_at": "2026-12-08T10:00:00+00:00",
            "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 1,
                         "buys_1h": 1, "sells_1h": 10}],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in (newer, future, older)), encoding="utf-8")
            result = compare_candidate_rechecks(
                path, [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 60}],
                now=now,
            )
        observation = result["observations"][0]
        self.assertEqual(observation["liquidity_delta_pct"], -40.0)
        self.assertIn("流动性较上次观察下降至少30%", observation["signals"])

    def test_recheck_skips_tolerated_future_timestamp_and_keeps_last_equal_timestamp(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-07T11:59:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "liquidity_usd": 100}]},
            {"generated_at": "2026-12-07T11:59:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "liquidity_usd": 150}]},
            {"generated_at": "2026-12-07T12:04:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "liquidity_usd": 60}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = compare_candidate_rechecks(
                path, [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 60}],
                now=now,
            )
        self.assertEqual(result["observations"][0]["liquidity_delta_pct"], -60.0)
        self.assertIn("流动性较上次观察下降至少30%", result["observations"][0]["signals"])

    def test_performance_review_ignores_invalid_times_and_sorts_by_timestamp(self):
        from meme_researcher.history import review_history
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 20}]},
            {"generated_at": "2026-12-07T10:00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 5}]},
            {"generated_at": "2999-01-01T00:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 1000}]},
            {"generated_at": "2026-12-07T10:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 10}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = review_history(path, now=now)
        self.assertEqual(result["sample_count"], 1)
        self.assertEqual(result["average_forward_return_pct"], 100.0)

    def test_performance_review_does_not_create_samples_from_equal_timestamps(self):
        from meme_researcher.history import review_history
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-07T10:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 10}]},
            {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Other", "price_usd": 1}]},
            {"generated_at": "2026-12-07T10:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 20}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = review_history(path, now=now)
        self.assertEqual(result["sample_count"], 0)

    def test_consumers_reject_future_timestamps_inside_parser_tolerance(self):
        from datetime import timedelta
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        timestamps = [
            (now + timedelta(seconds=1)).isoformat(),
            (now + timedelta(seconds=300)).isoformat(),
            now.isoformat(),
        ]
        with tempfile.TemporaryDirectory() as folder:
            liquidity_path = Path(folder) / "liquidity.jsonl"
            price_path = Path(folder) / "price.jsonl"
            liquidity_rows = []
            price_rows = []
            for index, timestamp in enumerate(timestamps, start=1):
                liquidity_rows.append({
                    "generated_at": timestamp,
                    "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": index * 100}],
                })
                price_rows.append({
                    "generated_at": timestamp,
                    "results": [{"chain": "solana", "token_address": "Mint", "price_usd": index}],
                })
            liquidity_path.write_text("".join(json.dumps(row) + "\n" for row in liquidity_rows), encoding="utf-8")
            price_path.write_text("".join(json.dumps(row) + "\n" for row in price_rows), encoding="utf-8")
            liquidity = load_liquidity_observations(liquidity_path, "solana", "Mint", now=now)
            prices = load_price_observations(price_path, "solana", "Mint", now=now)
        self.assertEqual([row["liquidity_usd"] for row in liquidity], [300])
        self.assertEqual([row["price_usd"] for row in prices], [3])

    def test_parser_tolerance_and_history_review_consumer_boundary_are_distinct(self):
        from datetime import timedelta
        from meme_researcher.history import review_history
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        self.assertIsNotNone(_aware_timestamp((now + timedelta(seconds=300)).isoformat(), now=now))
        self.assertIsNone(_aware_timestamp((now + timedelta(seconds=301)).isoformat(), now=now))
        rows = [
            {"generated_at": (now - timedelta(seconds=60)).isoformat(), "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 10}]},
            {"generated_at": (now + timedelta(seconds=1)).isoformat(), "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 100}]},
            {"generated_at": (now + timedelta(seconds=300)).isoformat(), "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 1000}]},
            {"generated_at": now.isoformat(), "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 20}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = review_history(path, now=now)
        self.assertEqual(result["sample_count"], 1)
        self.assertEqual(result["average_forward_return_pct"], 100.0)

    def test_invalid_numeric_evidence_is_not_coerced_to_zero(self):
        for value in (True, False, "unknown", float("nan"), float("inf"), 10**10000):
            self.assertIsNone(_finite_number(value))


    def test_recheck_uses_latest_usable_liquidity_when_newer_row_is_price_only(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-07T10:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "liquidity_usd": 100}]},
            {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 2}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = compare_candidate_rechecks(
                path, [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 60}],
                now=now,
            )
        observation = result["observations"][0]
        self.assertEqual(observation["liquidity_delta_pct"], -40.0)
        self.assertIn("流动性较上次观察下降至少30%", observation["signals"])

    def test_performance_review_merges_same_timestamp_rows_before_pairing(self):
        from meme_researcher.history import review_history
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-07T10:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 10}]},
            {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Other", "price_usd": 1}]},
            {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 20}]},
            {"generated_at": "2026-12-07T12:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "Mint", "price_usd": 30}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = review_history(path, now=now)
        self.assertEqual(result["sample_count"], 2)
        self.assertEqual(result["average_forward_return_pct"], 75.0)


    def test_history_readers_ignore_malformed_results_containers(self):
        from meme_researcher.history import review_history
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        for malformed in (None, "not-a-list", {"token_address": "Mint"}):
            with self.subTest(results=repr(malformed)), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "history.jsonl"
                row = {"generated_at": now.isoformat(), "results": malformed}
                path.write_text(json.dumps(row) + "\n", encoding="utf-8")
                self.assertEqual(load_liquidity_observations(path, "solana", "Mint", now=now), [])
                self.assertEqual(load_price_observations(path, "solana", "Mint", now=now), [])
                recheck = compare_candidate_rechecks(
                    path, [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 10}],
                    now=now,
                )
                self.assertEqual(recheck["first_observation_count"], 1)
                self.assertEqual(review_history(path, now=now)["sample_count"], 0)


    def test_recheck_uses_latest_comparable_buy_pressure_pair(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-07T10:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintPressure", "pair_address": "PoolPressure", "buys_1h": 10, "sells_1h": 5}]},
            {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintPressure", "price_usd": 2}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MintPressure", "pair_address": "PoolPressure", "buys_1h": 0, "sells_1h": 10
            }], now=now)
        observation = result["observations"][0]
        self.assertTrue(observation["buy_pressure_evaluated"])
        self.assertEqual(observation["buy_pressure_delta_pct"], -100.0)
        self.assertEqual(observation["buy_pressure_baseline_timestamp"], "2026-12-07T10:00:00+00:00")
        self.assertEqual(observation["buy_pressure_baseline_pair_address"], "PoolPressure")
        self.assertIn("买卖笔数关系由买方占优转为卖方占优", observation["signals"])

    def test_recheck_marks_buy_pressure_unevaluated_without_comparable_baseline(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintNoPressure", "buys_1h": 10}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MintNoPressure", "buys_1h": 1, "sells_1h": 10
            }], now=now)
        observation = result["observations"][0]
        self.assertFalse(observation["buy_pressure_evaluated"])
        self.assertIsNone(observation["buy_pressure_delta_pct"])


    def test_buy_pressure_uses_latest_same_chain_valid_pair_across_ties_and_out_of_order_rows(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        rows = [
            {"generated_at": "2026-12-07T10:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintMultiBase", "pair_address": "PoolSolana", "buys_1h": 10, "sells_1h": 5}]},
            {"generated_at": "2026-12-07T09:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintMultiBase", "pair_address": "PoolSolana", "buys_1h": 100, "sells_1h": 10}]},
            {"generated_at": "2026-12-07T10:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintMultiBase", "pair_address": "PoolSolana", "buys_1h": 30, "sells_1h": 10}]},
            {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintMultiBase", "price_usd": 2}]},
            {"generated_at": "2026-12-07T12:05:00+00:00", "results": [
                {"chain": "solana", "token_address": "MintMultiBase", "buys_1h": 1000, "sells_1h": 1}]},
            {"generated_at": "2026-12-07T11:30:00+00:00", "results": [
                {"chain": "bsc", "token_address": "MintMultiBase", "pair_address": "PoolBsc", "buys_1h": 100, "sells_1h": 1}]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MintMultiBase", "pair_address": "PoolSolana", "buys_1h": 15, "sells_1h": 10
            }], now=now)
        observation = result["observations"][0]
        self.assertTrue(observation["buy_pressure_evaluated"])
        self.assertEqual(observation["buy_pressure_delta_pct"], -50.0)
        self.assertIn("买卖笔数比较上次观察下降至少50%", observation["signals"])

    def test_buy_pressure_rejects_each_invalid_current_count_independently(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        baseline = {"generated_at": "2026-12-07T11:00:00+00:00", "results": [
            {"chain": "solana", "token_address": "MintInvalidCurrent", "pair_address": "PoolInvalid", "buys_1h": 10, "sells_1h": 5}
        ]}
        invalid_values = [None, True, -1, "not-a-number", float("nan"), float("inf")]
        for field in ("buys_1h", "sells_1h"):
            for invalid in invalid_values:
                with self.subTest(field=field, value=repr(invalid)), tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "history.jsonl"
                    path.write_text(json.dumps(baseline) + "\n", encoding="utf-8")
                    current = {"chain": "solana", "token_address": "MintInvalidCurrent", "pair_address": "PoolInvalid",
                               "buys_1h": 15, "sells_1h": 10}
                    current[field] = invalid
                    result = compare_candidate_rechecks(path, [current], now=now)
                    observation = result["observations"][0]
                    self.assertFalse(observation["buy_pressure_evaluated"])
                    self.assertIsNone(observation["buy_pressure_delta_pct"])
                    self.assertFalse(any("买卖笔数" in signal for signal in observation["signals"]))

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text(json.dumps(baseline) + "\n", encoding="utf-8")
            valid_zero = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MintInvalidCurrent", "pair_address": "PoolInvalid",
                "buys_1h": 0, "sells_1h": 10,
            }], now=now)["observations"][0]
        self.assertTrue(valid_zero["buy_pressure_evaluated"])
        self.assertEqual(valid_zero["buy_pressure_delta_pct"], -100.0)


    def test_buy_pressure_is_not_compared_across_different_pools(self):
        now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        row = {"generated_at": "2026-12-07T11:00:00+00:00", "results": [{
            "chain": "solana", "token_address": "MintPoolSwitch",
            "pair_address": "OldPool", "buys_1h": 30, "sells_1h": 10,
        }]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text(json.dumps(row) + "\n", encoding="utf-8")
            observation = compare_candidate_rechecks(path, [{
                "chain": "solana", "token_address": "MintPoolSwitch",
                "pair_address": "NewPool", "buys_1h": 0, "sells_1h": 10,
            }], now=now)["observations"][0]
        self.assertFalse(observation["buy_pressure_evaluated"])
        self.assertIsNone(observation["buy_pressure_delta_pct"])
        self.assertIsNone(observation["buy_pressure_baseline_timestamp"])
        self.assertIn("同一交易池", observation["buy_pressure_comparison_scope"])



    def test_snapshot_persists_pool_identity_and_buy_pressure_source(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            append_snapshot(path, {
                "generated_at": "2026-12-07T11:00:00+00:00",
                "results": [{
                    "chain": "solana", "token_address": "MintPoolIdentity",
                    "pair_address": "PoolIdentity", "dex": "raydium",
                    "buys_1h": 12, "sells_1h": 4, "price_usd": 1,
                }],
            })
            saved = json.loads(path.read_text(encoding="utf-8"))
        item = saved["results"][0]
        self.assertEqual(item["pair_address"], "PoolIdentity")
        self.assertEqual(item["dex"], "raydium")
        self.assertEqual(item["buy_pressure_source"], "DexScreener pair h1")


if __name__ == "__main__":
    unittest.main()
