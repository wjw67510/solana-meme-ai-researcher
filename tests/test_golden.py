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
            self.assertEqual(first["updated_at"], "2026-12-06T00:00:00+00:00")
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
            up = result["tokens"]["solana:UP"]["forward_checkpoints"]["1h"]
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
            self.assertEqual(later["tokens"]["solana:UP"]["forward_checkpoints"]["1h"]["multiple"], 1.5)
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


    def test_invalid_or_future_generated_time_does_not_mutate_tracker(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            original = '{"tokens": {"keep": {"chain": "solana"}}}'
            path.write_text(original, encoding="utf-8")
            invalid = update_golden_tracker(path, [], "not-a-timestamp")
            self.assertEqual(invalid["status"], "invalid_generated_at")
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            future = update_golden_tracker(path, [], "2999-01-01T00:00:00Z")
            self.assertEqual(future["status"], "future_generated_at")
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_out_of_order_and_duplicate_snapshots_do_not_inflate_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            update_golden_tracker(path, [
                {"chain": "solana", "token_address": "A", "market_cap_usd": 100}
            ], "2026-12-06T02:00:00Z")
            stale = update_golden_tracker(path, [
                {"chain": "solana", "token_address": "A", "market_cap_usd": 900}
            ], "2026-12-06T01:00:00Z")
            row = stale["tokens"]["solana:A"]
            self.assertEqual(row["current_market_cap_usd"], 100)
            self.assertEqual(row["observations"], 1)

            same_run = update_golden_tracker(path, [
                {"chain": "solana", "token_address": "A", "market_cap_usd": 110},
                {"chain": "solana", "token_address": "A", "market_cap_usd": 120},
            ], "2026-12-06T03:00:00Z")
            row = same_run["tokens"]["solana:A"]
            self.assertEqual(row["observations"], 2)
            self.assertEqual(row["current_market_cap_usd"], 110)

    def test_malformed_persisted_rows_and_boolean_metrics_are_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            path.write_text(json.dumps({"tokens": {
                "broken": {"chain": "solana", "first_seen_at": "bad-date"},
                "not-an-object": "bad-row"
            }}), encoding="utf-8")
            result = update_golden_tracker(path, [
                {"chain": "solana", "token_address": "BOOL", "market_cap_usd": True},
                {"chain": "solana", "token_address": "GOOD", "market_cap_usd": 100}
            ], "2026-12-06T00:00:00Z")
            self.assertNotIn("solana:BOOL", result["tokens"])
            self.assertIn("solana:GOOD", result["tokens"])
            self.assertNotIn("broken", result["tokens"])


    def test_malformed_checkpoint_returns_are_excluded_from_performance_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            path.write_text(json.dumps({"tokens": {
                "solana:A": {
                    "chain": "solana",
                    "first_seen_at": "2026-12-06T00:00:00Z",
                    "last_seen_at": "2026-12-06T02:00:00Z",
                    "initial_market_cap_usd": 100,
                    "peak_market_cap_usd": 100,
                    "metric": "market_cap",
                    "observations": 2,
                    "forward_checkpoints": {
                        "1h": {"observed_at": "2026-12-06T02:00:00Z", "return_pct": True},
                        "6h": {"observed_at": "2026-12-06T02:00:00Z", "return_pct": "nan"},
                        "24h": {"observed_at": "2026-12-06T02:00:00Z", "return_pct": -100}
                    }
                }
            }}), encoding="utf-8")
            result = update_golden_tracker(path, [], "2026-12-06T03:00:00Z")
            one_hour = result["forward_performance_24h_cohort"]["1h"]
            six_hour = result["forward_performance_24h_cohort"]["6h"]
            twenty_four = result["forward_performance_24h_cohort"]["24h"]
            self.assertEqual(one_hour["sample_count"], 0)
            self.assertEqual(six_hour["sample_count"], 0)
            self.assertEqual(twenty_four["sample_count"], 1)
            self.assertEqual(twenty_four["average_return_pct"], -100)

    def test_malformed_observation_count_and_checkpoint_container_are_rejected_safely(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            path.write_text(json.dumps({"tokens": {
                "solana:A": {
                    "chain": "solana",
                    "first_seen_at": "2026-12-06T00:00:00Z",
                    "last_seen_at": "2026-12-06T00:00:00Z",
                    "initial_market_cap_usd": 100,
                    "peak_market_cap_usd": 100,
                    "metric": "market_cap",
                    "observations": "bad",
                    "forward_checkpoints": []
                }
            }}), encoding="utf-8")
            result = update_golden_tracker(path, [
                {"chain": "solana", "token_address": "A", "market_cap_usd": 200}
            ], "2026-12-06T01:00:00Z")
            self.assertEqual(result["tokens"]["solana:A"]["observations"], 1)
            self.assertIsInstance(result["tokens"]["solana:A"]["forward_checkpoints"], dict)

    def test_pool_creation_time_and_discovery_lag_are_recorded_separately_from_first_seen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            result = update_golden_tracker(path, [{
                "chain": "bsc", "token_address": "0xLag", "market_cap_usd": 1000,
                "pool_created_at_unix": 1796515200,
            }], "2026-12-06T02:00:00+00:00")
            row = result["tokens"]["bsc:0xlag"]
            self.assertEqual(row["first_seen_at"], "2026-12-06T02:00:00+00:00")
            self.assertIsNotNone(row["pool_created_at"])
            self.assertEqual(row["discovery_lag_source"], "provider_pool_created_at")
            self.assertGreater(row["discovery_lag_seconds"], 0)
            self.assertGreater(row["pool_age_hours_at_first_observation"], 0)

    def test_invalid_or_future_pool_creation_time_remains_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            result = update_golden_tracker(path, [{
                "chain": "bsc", "token_address": "0xFuture", "market_cap_usd": 1000,
                "pool_created_at_unix": 9999999999,
            }], "2026-12-06T02:00:00+00:00")
            row = result["tokens"]["bsc:0xfuture"]
            self.assertIsNone(row["pool_created_at"])
            self.assertIsNone(row["discovery_lag_seconds"])
            self.assertEqual(row["discovery_lag_source"], "unknown")

    def test_pool_age_fallback_is_explicitly_marked_as_derived(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            result = update_golden_tracker(path, [{
                "chain": "bsc", "token_address": "0xAge", "market_cap_usd": 1000,
                "pool_age_hours": 2.5,
            }], "2026-12-06T02:00:00+00:00")
            row = result["tokens"]["bsc:0xage"]
            self.assertAlmostEqual(row["pool_age_hours_at_first_observation"], 2.5)
            self.assertEqual(row["discovery_lag_source"], "derived_from_provider_pool_age")

    def test_placeholder_fdv_is_not_counted_as_a_golden_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            result = update_golden_tracker(path, [{
                "chain": "base",
                "token_address": "0xPlaceholder",
                "fdv_usd": 0.01,
            }], "2026-12-06T00:00:00Z")
            self.assertEqual(result["new_tokens"], 0)
            self.assertNotIn("base:0xplaceholder", result["tokens"])

    def test_legacy_placeholder_row_is_purged_before_valid_reobservation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            path.write_text(json.dumps({"tokens": {
                "base:0xplaceholder": {
                    "chain": "base",
                    "address": "0xPlaceholder",
                    "first_seen_at": "2026-12-06T00:00:00Z",
                    "last_seen_at": "2026-12-06T00:10:00Z",
                    "initial_market_cap_usd": 0.01,
                    "peak_market_cap_usd": 50000,
                    "current_market_cap_usd": 50000,
                    "peak_multiple": 5000000,
                    "current_multiple": 5000000,
                    "metric": "fdv_proxy",
                    "observations": 2,
                    "forward_checkpoints": {},
                }
            }}), encoding="utf-8")
            result = update_golden_tracker(path, [{
                "chain": "base",
                "token_address": "0xPlaceholder",
                "fdv_usd": 25000,
            }], "2026-12-06T00:20:00Z")
            row = result["tokens"]["base:0xplaceholder"]
            self.assertEqual(result["new_tokens"], 1)
            self.assertEqual(row["initial_market_cap_usd"], 25000)
            self.assertEqual(row["observations"], 1)
            self.assertEqual(row["peak_multiple"], 1.0)
            self.assertEqual(len(row["previous_epochs"]), 1)
            self.assertEqual(
                row["previous_epochs"][0]["baseline_status"],
                "quarantined_placeholder_baseline",
            )

    def test_existing_fdv_proxy_keeps_same_basis_when_market_cap_recovers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            update_golden_tracker(path, [{
                "chain": "base", "token_address": "0xBasis",
                "market_cap_usd": 0.01, "fdv_usd": 25000,
            }], "2026-12-06T00:00:00Z")
            result = update_golden_tracker(path, [{
                "chain": "base", "token_address": "0xBasis",
                "market_cap_usd": 500, "fdv_usd": 50000,
            }], "2026-12-06T01:00:00Z")
            row = result["tokens"]["base:0xbasis"]
            self.assertEqual(row["metric"], "fdv_proxy")
            self.assertEqual(row["observations"], 2)
            self.assertEqual(row["forward_checkpoints"]["1h"]["multiple"], 2.0)

    def test_existing_market_cap_series_records_drawdown_below_threshold(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            update_golden_tracker(path, [{
                "chain": "base", "token_address": "0xDrawdown",
                "market_cap_usd": 200,
            }], "2026-12-06T00:00:00Z")
            dropped = update_golden_tracker(path, [{
                "chain": "base", "token_address": "0xDrawdown",
                "market_cap_usd": 50,
            }], "2026-12-06T01:00:00Z")
            row = dropped["tokens"]["base:0xdrawdown"]
            self.assertEqual(row["observations"], 2)
            self.assertEqual(row["forward_checkpoints"]["1h"]["return_pct"], -75.0)
            recovered = update_golden_tracker(path, [{
                "chain": "base", "token_address": "0xDrawdown",
                "market_cap_usd": 200,
            }], "2026-12-06T02:00:00Z")
            self.assertEqual(recovered["tokens"]["base:0xdrawdown"]["observations"], 3)
            self.assertEqual(
                recovered["tokens"]["base:0xdrawdown"]["forward_checkpoints"]["1h"]["return_pct"],
                -75.0,
            )

    def test_low_market_cap_falls_back_to_valid_fdv_proxy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            result = update_golden_tracker(path, [{
                "chain": "base",
                "token_address": "0xFdVFallback",
                "market_cap_usd": 0.01,
                "fdv_usd": 25000,
            }], "2026-12-06T00:00:00Z")
            row = result["tokens"]["base:0xfdvfallback"]
            self.assertEqual(row["metric"], "fdv_proxy")
            self.assertEqual(row["initial_market_cap_usd"], 25000)

if __name__ == "__main__":
    unittest.main()


    def test_later_pool_timestamp_cannot_rewrite_original_first_observation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            update_golden_tracker(path, [{
                "chain": "bsc",
                "token_address": "0xLatePool",
                "market_cap_usd": 1000,
            }], "2026-12-06T02:00:00+00:00")

            result = update_golden_tracker(path, [{
                "chain": "bsc",
                "token_address": "0xLatePool",
                "market_cap_usd": 1200,
                "pool_created_at_unix": 1796522700,
            }], "2026-12-06T02:10:00+00:00")
            row = result["tokens"]["bsc:0xlatepool"]

            self.assertEqual(row["first_seen_at"], "2026-12-06T02:00:00+00:00")
            self.assertIsNone(row["pool_created_at"])
            self.assertIsNone(row["pool_age_hours_at_first_observation"])
            self.assertIsNone(row["discovery_lag_seconds"])
            self.assertEqual(
                row["discovery_lag_source"],
                "unknown_pool_created_after_first_observation",
            )

    def test_persisted_pool_created_after_first_seen_is_reset_to_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            path.write_text(json.dumps({"tokens": {
                "bsc:0xlatepool": {
                    "chain": "bsc",
                    "address": "0xLatePool",
                    "first_seen_at": "2026-12-06T02:00:00+00:00",
                    "last_seen_at": "2026-12-06T02:10:00+00:00",
                    "pool_created_at": "2026-12-06T02:05:00+00:00",
                    "pool_age_hours_at_first_observation": 0.08,
                    "discovery_lag_seconds": 300,
                    "discovery_lag_source": "provider_pool_created_at",
                    "initial_market_cap_usd": 1000,
                    "peak_market_cap_usd": 1200,
                    "current_market_cap_usd": 1200,
                    "current_multiple": 1.2,
                    "peak_multiple": 1.2,
                    "metric": "market_cap",
                    "observations": 2,
                    "forward_checkpoints": {},
                }
            }}), encoding="utf-8")

            result = update_golden_tracker(path, [], "2026-12-06T02:20:00+00:00")
            row = result["tokens"]["bsc:0xlatepool"]
            self.assertIsNone(row["pool_created_at"])
            self.assertIsNone(row["discovery_lag_seconds"])
            self.assertEqual(
                row["discovery_lag_source"],
                "unknown_pool_created_after_first_observation",
            )

    def test_forward_performance_ignores_checkpoints_after_report_cutoff(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "golden.json"
            path.write_text(json.dumps({"tokens": {
                "solana:MintFutureCheckpoint": {
                    "chain": "solana",
                    "address": "MintFutureCheckpoint",
                    "first_seen_at": "2026-12-06T00:00:00+00:00",
                    "last_seen_at": "2026-12-06T02:00:00+00:00",
                    "initial_market_cap_usd": 1000,
                    "peak_market_cap_usd": 10000,
                    "current_market_cap_usd": 10000,
                    "current_multiple": 10,
                    "peak_multiple": 10,
                    "metric": "market_cap",
                    "observations": 2,
                    "forward_checkpoints": {
                        "1h": {
                            "observed_at": "2026-12-06T04:00:00+00:00",
                            "elapsed_hours": 4,
                            "multiple": 10,
                            "return_pct": 900,
                            "metric": "market_cap",
                        }
                    },
                }
            }}), encoding="utf-8")

            result = update_golden_tracker(path, [], "2026-12-06T03:00:00+00:00")
            self.assertEqual(
                result["forward_performance_24h_cohort"]["1h"]["sample_count"], 0
            )
            self.assertEqual(
                result["forward_performance_by_chain"]["solana"]["forward_performance"]["1h"]["sample_count"],
                0,
            )
