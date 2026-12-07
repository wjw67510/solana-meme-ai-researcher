import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from meme_researcher.history import (
    _aware_timestamp,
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

    def test_liquidity_history_rejects_naive_future_boolean_and_nonfinite_rows(self):
        now = datetime.now(timezone.utc)
        valid_time = now.replace(microsecond=0).isoformat()
        future_time = "2999-01-01T00:00:00+00:00"
        rows = [
            {"generated_at": "2026-12-07T10:00:00", "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 100}]},
            {"generated_at": future_time, "results": [{"chain": "solana", "token_address": "Mint", "liquidity_usd": 1}]},
            {"generated_at": valid_time, "results": [
                {"chain": "solana", "token_address": "Mint", "liquidity_usd": True},
                {"chain": "solana", "token_address": "Mint", "liquidity_usd": float("inf")},
                {"chain": "solana", "token_address": "Mint", "liquidity_usd": 0},
            ]},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            observations = load_liquidity_observations(path, "solana", "Mint")
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["liquidity_usd"], 0)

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
            path.write_text("".join(json.dumps(row) + "\\n" for row in rows), encoding="utf-8")
            result = review_history(path, now=now)
        self.assertEqual(result["sample_count"], 1)
        self.assertEqual(result["average_forward_return_pct"], 100.0)

    def test_invalid_numeric_evidence_is_not_coerced_to_zero(self):
        for value in (True, False, "unknown", float("nan"), float("inf"), 10**10000):
            self.assertIsNone(_finite_number(value))


if __name__ == "__main__":
    unittest.main()
