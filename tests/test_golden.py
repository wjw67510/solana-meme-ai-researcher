import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.golden import update_golden_tracker


class GoldenTrackerTests(unittest.TestCase):
    def test_first_seen_and_peak_multiple_include_losers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            first = update_golden_tracker(
                path,
                [{"chain": "solana", "token_address": "A", "token_symbol": "AAA", "market_cap_usd": 10000}],
                "2026-12-06T00:00:00+00:00",
            )
            self.assertEqual(first["new_tokens"], 1)
            self.assertEqual(first["top_10_24h"], [])
            self.assertEqual(first["awaiting_followup_count_24h"], 1)

            second = update_golden_tracker(
                path,
                [
                    {"chain": "solana", "token_address": "A", "token_symbol": "AAA", "market_cap_usd": 50000},
                    {"chain": "bsc", "token_address": "B", "token_symbol": "BBB", "fdv_usd": 20000},
                ],
                "2026-12-06T00:30:00+00:00",
            )
            self.assertEqual(second["new_tokens"], 1)
            self.assertEqual(second["top_10_24h"][0]["peak_multiple"], 5.0)
            self.assertEqual(second["top_10_24h"][0]["current_multiple"], 5.0)
            self.assertEqual(second["top_10_24h"][0]["metric"], "market_cap")
            self.assertEqual(second["observed_count_24h"], 1)
            self.assertEqual(second["awaiting_followup_count_24h"], 1)

    def test_forward_checkpoints_capture_first_observation_after_horizon_and_losses(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            update_golden_tracker(
                path,
                [
                    {"chain": "solana", "token_address": "UP", "market_cap_usd": 100},
                    {"chain": "base", "token_address": "DOWN", "market_cap_usd": 200},
                ],
                "2026-12-06T00:00:00+00:00",
            )
            result = update_golden_tracker(
                path,
                [
                    {"chain": "solana", "token_address": "UP", "market_cap_usd": 150},
                    {"chain": "base", "token_address": "DOWN", "market_cap_usd": 100},
                ],
                "2026-12-06T01:10:00+00:00",
            )
            up = result["tokens"]["solana:up"]["forward_checkpoints"]["1h"]
            down = result["tokens"]["base:down"]["forward_checkpoints"]["1h"]
            self.assertEqual(up["multiple"], 1.5)
            self.assertEqual(up["elapsed_hours"], 1.17)
            self.assertEqual(down["return_pct"], -50.0)
            summary = result["forward_performance_24h_cohort"]["1h"]
            self.assertEqual(summary["sample_count"], 2)
            self.assertEqual(summary["positive_rate_pct"], 50.0)
            self.assertAlmostEqual(summary["average_return_pct"], 0.0)
            self.assertEqual(result["forward_performance_by_chain"]["solana"]["forward_performance"]["1h"]["sample_count"], 1)
            self.assertEqual(result["forward_performance_by_chain"]["base"]["forward_performance"]["1h"]["sample_count"], 1)
            self.assertEqual(result["forward_performance_by_chain"]["ethereum"]["cohort_count"], 0)

            # Later snapshots must not overwrite the first checkpoint.
            later = update_golden_tracker(
                path,
                [
                    {"chain": "solana", "token_address": "UP", "market_cap_usd": 300},
                    {"chain": "base", "token_address": "DOWN", "market_cap_usd": 50},
                ],
                "2026-12-06T02:00:00+00:00",
            )
            self.assertEqual(later["tokens"]["solana:up"]["forward_checkpoints"]["1h"]["multiple"], 1.5)
            self.assertEqual(later["tokens"]["base:down"]["forward_checkpoints"]["1h"]["return_pct"], -50.0)


    def test_solana_base58_case_variants_have_separate_golden_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            result = update_golden_tracker(path, [
                {"chain": "solana", "token_address": "A" * 32, "token_symbol": "UP", "market_cap_usd": 1000},
                {"chain": "solana", "token_address": "a" * 32, "token_symbol": "LO", "market_cap_usd": 2000},
            ], "2026-12-06T00:00:00+00:00")
            self.assertEqual(result["new_tokens"], 2)
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(stored["tokens"]), 2)


if __name__ == "__main__":
    unittest.main()
