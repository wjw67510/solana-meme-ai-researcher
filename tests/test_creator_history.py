import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.creator_history import analyze_creator_history
from meme_researcher.history import append_snapshot


class CreatorHistoryTests(unittest.TestCase):
    def test_only_prior_creator_tokens_are_counted_and_current_token_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "t1", "results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": 1.0}
            ]})
            append_snapshot(path, {"generated_at": "t2", "results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": 2.0}
            ]})
            rows = [
                {"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"},
                {"chain": "solana", "token_address": "OTHER", "creator_address": "NO_HISTORY"},
                {"chain": "solana", "token_address": "UNKNOWN"},
            ]
            summary = analyze_creator_history(rows, path)
            self.assertEqual(rows[0]["creator_history"]["prior_observed_token_count"], 1)
            self.assertEqual(rows[0]["creator_history"]["prior_tokens_with_multiple_price_observations"], 1)
            self.assertEqual(rows[0]["creator_history"]["observed_return_avg_pct"], 100.0)
            self.assertEqual(rows[1]["creator_history_status"], "no_prior_observed_tokens")
            self.assertEqual(rows[2]["creator_history_status"], "unknown_no_creator_address")
            self.assertEqual(summary["creators_checked"], 2)

    def test_same_creator_address_is_isolated_between_chains(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"results": [
                {"chain": "bsc", "token_address": "OLD-BSC", "creator_address": "SAME-WALLET", "price_usd": 1.0}
            ]})
            append_snapshot(path, {"results": [
                {"chain": "bsc", "token_address": "OLD-BSC", "creator_address": "SAME-WALLET", "price_usd": 2.0}
            ]})
            rows = [
                {"chain": "bsc", "token_address": "NEW-BSC", "creator_address": "SAME-WALLET"},
                {"chain": "solana", "token_address": "NEW-SOL", "creator_address": "SAME-WALLET"},
            ]
            result = analyze_creator_history(rows, path)
            self.assertEqual(rows[0]["creator_history"]["prior_observed_token_count"], 1)
            self.assertEqual(rows[1]["creator_history"]["prior_observed_token_count"], 0)
            self.assertEqual(result["creators_checked"], 2)

    def test_creator_history_requires_chain_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            result = analyze_creator_history(
                [{"token_address": "NEW", "creator_address": "WALLET"}], path
            )
            self.assertEqual(result["creators_checked"], 0)
            self.assertEqual(result["creator_summaries"], {})

    def test_non_finite_prices_are_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "W", "price_usd": float("inf")}
            ]})
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "W"}]
            analyze_creator_history(rows, path)
            self.assertEqual(rows[0]["creator_history"]["prior_observed_token_count"], 0)

    def test_duplicate_publication_of_same_snapshot_does_not_inflate_observation_count(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            snapshot = {"generated_at": "2026-12-07T12:00:00Z", "results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": 1.0}
            ]}
            append_snapshot(path, snapshot)
            append_snapshot(path, snapshot)
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            summary = analyze_creator_history(rows, path)
            history = rows[0]["creator_history"]
            self.assertEqual(history["prior_observed_token_count"], 1)
            self.assertEqual(history["prior_tokens_with_multiple_price_observations"], 0)
            self.assertEqual(summary["deduplicated_snapshot_observations"], 1)

    def test_same_snapshot_duplicate_rows_do_not_create_multiple_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "2026-12-07T12:00:00Z", "results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": 1.0},
                {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": 0.1},
            ]})
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            summary = analyze_creator_history(rows, path)
            self.assertEqual(rows[0]["creator_history"]["prior_observed_token_count"], 0)
            self.assertEqual(rows[0]["creator_history"]["prior_tokens_with_multiple_price_observations"], 0)
            self.assertEqual(summary["conflicting_snapshot_observations"], 1)
            self.assertEqual(summary["deduplicated_snapshot_observations"], 1)
            self.assertEqual(rows[0]["creator_history_status"], "history_conflicted")
            self.assertTrue(rows[0]["creator_history"]["history_conflicted"])


    def test_conflicting_same_snapshot_prices_are_order_independent(self):
        summaries = []
        for prices in ((1.0, 10.0), (10.0, 1.0)):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "snapshots.jsonl"
                append_snapshot(path, {"generated_at": "t1", "results": [
                    {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": prices[0]},
                    {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": prices[1]},
                ]})
                append_snapshot(path, {"generated_at": "t2", "results": [
                    {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": 1.0},
                ]})
                rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
                summary = analyze_creator_history(rows, path)
                summaries.append((
                    rows[0]["creator_history"]["prior_observed_token_count"],
                    rows[0]["creator_history"]["prior_tokens_with_multiple_price_observations"],
                    summary["conflicting_snapshot_observations"],
                    rows[0]["creator_history_status"],
                ))
        self.assertEqual(summaries[0], summaries[1])
        self.assertEqual(summaries[0], (1, 0, 1, "history_conflicted"))

    def test_distinct_generated_snapshots_preserve_creator_drawdown_evidence_when_republished(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            snapshots = [
                {"generated_at": "t1", "results": [
                    {"chain": "solana", "token_address": "OLD1", "creator_address": "CREATOR", "price_usd": 10.0},
                    {"chain": "solana", "token_address": "OLD2", "creator_address": "CREATOR", "price_usd": 20.0},
                    {"chain": "solana", "token_address": "OLD3", "creator_address": "CREATOR", "price_usd": 5.0},
                ]},
                {"generated_at": "t2", "results": [
                    {"chain": "solana", "token_address": "OLD1", "creator_address": "CREATOR", "price_usd": 1.0},
                    {"chain": "solana", "token_address": "OLD2", "creator_address": "CREATOR", "price_usd": 2.0},
                    {"chain": "solana", "token_address": "OLD3", "creator_address": "CREATOR", "price_usd": 6.0},
                ]},
            ]
            for snapshot in snapshots:
                append_snapshot(path, snapshot)
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            analyze_creator_history(rows, path)
            before = rows[0]["creator_history"]
            self.assertTrue(rows[0]["creator_history_hard_block"])
            append_snapshot(path, snapshots[0])
            append_snapshot(path, snapshots[1])
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            summary = analyze_creator_history(rows, path)
            after = rows[0]["creator_history"]
            self.assertTrue(rows[0]["creator_history_hard_block"])
            self.assertEqual(after["drawdown_sample_count"], before["drawdown_sample_count"])
            self.assertEqual(after["prior_tokens_with_80pct_observed_drawdown"], 2)
            self.assertEqual(summary["deduplicated_snapshot_observations"], 6)

    def test_creator_conflict_count_reports_each_distinct_conflicting_observation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "t1", "results": [
                {"chain": "solana", "token_address": "OLD1", "creator_address": "CREATOR", "price_usd": 1.0},
                {"chain": "solana", "token_address": "OLD1", "creator_address": "CREATOR", "price_usd": 2.0},
                {"chain": "solana", "token_address": "OLD2", "creator_address": "CREATOR", "price_usd": 3.0},
                {"chain": "solana", "token_address": "OLD2", "creator_address": "CREATOR", "price_usd": 4.0},
            ]})
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            summary = analyze_creator_history(rows, path)
            self.assertEqual(summary["conflicting_snapshot_observations"], 2)
            self.assertEqual(rows[0]["creator_history"]["conflicting_snapshot_observations"], 2)
            self.assertEqual(rows[0]["creator_history_status"], "history_conflicted")

    def test_unreadable_snapshot_history_is_reported_as_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "not-a-file"
            path.mkdir()
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            summary = analyze_creator_history(rows, path)
            self.assertEqual(summary["history_source_status"], "unavailable")
            self.assertEqual(rows[0]["creator_history_status"], "history_unavailable")
            self.assertFalse(rows[0]["creator_history_hard_block"])

    def test_malformed_snapshot_lines_are_counted_without_discarding_valid_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "2026-12-07T12:00:00Z", "results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": 1.0}
            ]})
            with path.open("a", encoding="utf-8") as stream:
                stream.write("{broken json\\n")
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            summary = analyze_creator_history(rows, path)
            self.assertEqual(rows[0]["creator_history"]["prior_observed_token_count"], 1)
            self.assertEqual(summary["malformed_snapshot_rows_skipped"], 1)

    def test_snapshot_persists_explicit_creator_address(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"results": [
                {"chain": "solana", "token_address": "A", "creator_address": "WALLET", "price_usd": 1}
            ]})
            stored = json.loads(path.read_text().strip())
            self.assertEqual(stored["results"][0]["creator_address"], "WALLET")


    def test_solana_creator_base58_case_is_not_collapsed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "A" * 32, "price_usd": 1.0}
            ]})
            append_snapshot(path, {"results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "A" * 32, "price_usd": 2.0}
            ]})
            rows = [{
                "chain": "solana", "token_address": "NEW", "creator_address": "a" * 32,
            }]
            analyze_creator_history(rows, path)
            self.assertEqual(rows[0]["creator_history"]["prior_observed_token_count"], 0)


    def test_creator_history_reports_observed_peak_to_trough_drawdown(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            for price in (10.0, 20.0, 5.0, 15.0):
                append_snapshot(path, {"results": [
                    {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": price}
                ]})
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            analyze_creator_history(rows, path)
            history = rows[0]["creator_history"]
            self.assertEqual(history["prior_tokens_with_multiple_price_observations"], 1)
            self.assertEqual(history["observed_return_avg_pct"], 50.0)
            self.assertEqual(history["observed_max_drawdown_avg_pct"], -75.0)
            self.assertEqual(history["prior_tokens_with_50pct_observed_drawdown"], 1)
            self.assertEqual(history["prior_tokens_with_80pct_observed_drawdown"], 0)
            self.assertEqual(history["drawdown_sample_count"], 1)

    def test_creator_drawdown_requires_multiple_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {"results": [
                {"chain": "solana", "token_address": "OLD", "creator_address": "CREATOR", "price_usd": 1.0}
            ]})
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            analyze_creator_history(rows, path)
            history = rows[0]["creator_history"]
            self.assertIsNone(history["observed_max_drawdown_avg_pct"])
            self.assertIsNone(history["prior_tokens_with_50pct_observed_drawdown"])
            self.assertEqual(history["drawdown_sample_count"], 0)


    def test_repeated_severe_prior_creator_drawdowns_trigger_hard_block(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            for token, prices in (("OLD1", (10.0, 1.0)), ("OLD2", (20.0, 2.0)), ("OLD3", (5.0, 6.0))):
                for price in prices:
                    append_snapshot(path, {"results": [
                        {"chain": "solana", "token_address": token, "creator_address": "REPEAT_RUG_CREATOR", "price_usd": price}
                    ]})
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "REPEAT_RUG_CREATOR"}]
            summary = analyze_creator_history(rows, path)
            self.assertTrue(rows[0]["creator_history_hard_block"])
            self.assertEqual(rows[0]["creator_history"]["drawdown_sample_count"], 3)
            self.assertEqual(rows[0]["creator_history"]["prior_tokens_with_80pct_observed_drawdown"], 2)
            self.assertEqual(summary["creators_hard_blocked"], 1)

    def test_small_creator_history_sample_does_not_hard_block(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            for price in (10.0, 1.0):
                append_snapshot(path, {"results": [
                    {"chain": "solana", "token_address": "OLD1", "creator_address": "CREATOR", "price_usd": price}
                ]})
            rows = [{"chain": "solana", "token_address": "NEW", "creator_address": "CREATOR"}]
            analyze_creator_history(rows, path)
            self.assertFalse(rows[0]["creator_history_hard_block"])


if __name__ == "__main__":
    unittest.main()
