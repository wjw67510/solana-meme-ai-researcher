import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.cross_token_wallets import (build_cross_token_association_graph, record_cross_token_early_buyers, load_cross_token_wallet_history, update_wallet_forward_performance, attach_wallet_track_records)


class CrossTokenWalletTests(unittest.TestCase):
    def test_repeat_wallet_across_distinct_tokens_is_detected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            first = record_cross_token_early_buyers(path, [{
                "scan_id": "scan-1", "chain": "solana", "token_address": "MINT-A",
                "wallet_address": "WALLET-1", "first_buy_timestamp": 100,
            }])
            self.assertEqual(first["repeat_wallet_count"], 0)
            second = record_cross_token_early_buyers(path, [{
                "scan_id": "scan-2", "chain": "solana", "token_address": "MINT-B",
                "wallet_address": "WALLET-1", "first_buy_timestamp": 200,
            }])
            self.assertEqual(second["repeat_wallet_count"], 1)
            self.assertEqual(second["repeat_wallets"][0]["distinct_launch_count"], 2)

    def test_same_token_on_another_chain_is_distinct_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            record_cross_token_early_buyers(path, [{
                "scan_id": "scan-1", "chain": "solana", "token_address": "SAME",
                "wallet_address": "W", "first_buy_timestamp": 100,
            }])
            result = record_cross_token_early_buyers(path, [{
                "scan_id": "scan-2", "chain": "bsc", "token_address": "SAME",
                "wallet_address": "W", "first_buy_timestamp": 200,
            }])
            # Identical address text on different chains is not one wallet identity.
            self.assertEqual(result["repeat_wallet_count"], 0)

    def test_duplicate_scan_rows_do_not_inflate_launch_count(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            rows = [
                {"scan_id": "same", "chain": "solana", "token_address": "A",
                 "wallet_address": "W", "first_buy_timestamp": 110},
                {"scan_id": "same", "chain": "solana", "token_address": "A",
                 "wallet_address": "W", "first_buy_timestamp": 100},
            ]
            result = record_cross_token_early_buyers(path, rows)
            self.assertEqual(result["new_wallet_observations"], 1)
            stored = json.loads(path.read_text().strip())
            self.assertEqual(stored["first_buy_timestamp"], 100)

    def test_repeated_scans_of_same_token_do_not_create_new_launch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            record_cross_token_early_buyers(path, [{
                "scan_id": "scan-1", "chain": "solana", "token_address": "TOKEN",
                "wallet_address": "W", "first_buy_timestamp": 100,
            }])
            result = record_cross_token_early_buyers(path, [{
                "scan_id": "scan-2", "chain": "solana", "token_address": "TOKEN",
                "wallet_address": "W", "first_buy_timestamp": 110,
            }])
            self.assertEqual(result["new_wallet_observations"], 0)
            self.assertEqual(len(path.read_text().splitlines()), 1)

    def test_missing_identity_or_timestamp_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            result = record_cross_token_early_buyers(path, [
                {"scan_id": "s", "chain": "solana", "token_address": "A",
                 "wallet_address": "W", "first_buy_timestamp": None},
                {"scan_id": "s", "chain": "solana", "token_address": "A",
                 "first_buy_timestamp": 100},
            ])
            self.assertEqual(result["current_early_buyer_wallets"], 0)
            self.assertFalse(path.exists())

    def test_history_is_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            for i in range(4):
                record_cross_token_early_buyers(path, [{
                    "scan_id": f"s{i}", "chain": "solana", "token_address": f"T{i}",
                    "wallet_address": "W", "first_buy_timestamp": 100 + i,
                }], history_limit=2)
            self.assertEqual(len(path.read_text().splitlines()), 2)


    def test_solana_base58_case_variants_remain_distinct_tokens(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            record_cross_token_early_buyers(path, [{
                "scan_id": "scan-1", "chain": "solana", "token_address": "A" * 32,
                "wallet_address": "WALLET", "first_buy_timestamp": 100,
            }])
            result = record_cross_token_early_buyers(path, [{
                "scan_id": "scan-2", "chain": "solana", "token_address": "a" * 32,
                "wallet_address": "WALLET", "first_buy_timestamp": 200,
            }])
            self.assertEqual(result["repeat_wallet_count"], 1)
            self.assertEqual(result["repeat_wallets"][0]["distinct_launch_count"], 2)


    def test_evm_wallet_case_variants_are_one_repeat_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            record_cross_token_early_buyers(path, [{
                "scan_id": "scan-1", "chain": "ethereum", "token_address": "0xAAA",
                "wallet_address": "0xAbCd", "first_buy_timestamp": 100,
            }])
            result = record_cross_token_early_buyers(path, [{
                "scan_id": "scan-2", "chain": "ethereum", "token_address": "0xBBB",
                "wallet_address": "0xaBcD", "first_buy_timestamp": 200,
            }])
            self.assertEqual(result["repeat_wallet_count"], 1)
            self.assertEqual(result["repeat_wallets"][0]["wallet_address"], "0xabcd")

    def test_solana_wallet_case_remains_distinct(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            record_cross_token_early_buyers(path, [{
                "scan_id": "scan-1", "chain": "solana", "token_address": "TOKEN-A",
                "wallet_address": "WalletCase", "first_buy_timestamp": 100,
            }])
            result = record_cross_token_early_buyers(path, [{
                "scan_id": "scan-2", "chain": "solana", "token_address": "TOKEN-B",
                "wallet_address": "walletcase", "first_buy_timestamp": 200,
            }])
            self.assertEqual(result["repeat_wallet_count"], 0)

    def test_malformed_history_line_does_not_discard_valid_history(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            record_cross_token_early_buyers(path, [{
                "scan_id": "scan-1", "chain": "solana", "token_address": "TOKEN-A",
                "wallet_address": "WALLET", "first_buy_timestamp": 100,
            }])
            with path.open("a", encoding="utf-8") as stream:
                stream.write("{broken json\n")
            result = record_cross_token_early_buyers(path, [{
                "scan_id": "scan-2", "chain": "solana", "token_address": "TOKEN-B",
                "wallet_address": "WALLET", "first_buy_timestamp": 200,
            }])
            self.assertEqual(result["repeat_wallet_count"], 1)
            self.assertEqual(result["new_wallet_observations"], 1)

    def test_non_finite_timestamps_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            result = record_cross_token_early_buyers(path, [
                {"scan_id": "s1", "chain": "solana", "token_address": "A",
                 "wallet_address": "W", "first_buy_timestamp": float("nan")},
                {"scan_id": "s2", "chain": "solana", "token_address": "B",
                 "wallet_address": "W", "first_buy_timestamp": float("inf")},
            ])
            self.assertEqual(result["current_early_buyer_wallets"], 0)
            self.assertFalse(path.exists())

    def test_funding_graph_normalizes_evm_wallet_and_funder_addresses(self):
        result = build_cross_token_association_graph([
            {"chain": "ethereum", "token_address": "0x1111111111111111111111111111111111111111", "wallet_address": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
             "direct_funders": ["0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"]},
            {"chain": "ethereum", "token_address": "0x1111111111111111111111111111111111111111", "wallet_address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
             "direct_funders": ["0xffffffffffffffffffffffffffffffffffffffff"]},
        ])
        self.assertEqual(result["cluster_count"], 1)
        self.assertEqual(result["direct_funder_clusters"][0]["funder_wallet"], "0xffffffffffffffffffffffffffffffffffffffff")
        self.assertEqual(result["direct_funder_clusters"][0]["recipient_wallet_count"], 2)


    def test_wallet_history_loader_skips_bad_rows_without_losing_valid_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            path.write_text(
                json.dumps({"chain": "solana", "token_address": "A", "wallet_address": "W"}) +
                "\n{bad json\n" + json.dumps(["not", "an", "object"]) + "\n" +
                json.dumps({"chain": "solana", "token_address": "B", "wallet_address": "W"}) + "\n",
                encoding="utf-8",
            )
            result = load_cross_token_wallet_history(path)
            self.assertEqual(result["status"], "observed")
            self.assertEqual(len(result["rows"]), 2)
            self.assertEqual(result["malformed_rows"], 2)

    def test_forward_performance_survives_corrupt_history_line_and_reports_distribution(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            rows = [
                {"chain": "solana", "token_address": "TOKEN-A", "wallet_address": "W",
                 "price_observed_at": 100, "entry_price_usd": 1.0},
                {"chain": "solana", "token_address": "TOKEN-B", "wallet_address": "W",
                 "price_observed_at": 100, "entry_price_usd": 1.0},
            ]
            path.write_text(
                "".join(json.dumps(row) + "\n" for row in rows) + "{broken json\n",
                encoding="utf-8",
            )
            result = update_wallet_forward_performance(
                path,
                [
                    {"chain": "solana", "token_address": "TOKEN-A", "price_usd": 2.0},
                    {"chain": "solana", "token_address": "TOKEN-B", "price_usd": 0.5},
                ],
                observed_at=1000,
                horizons={"15m": 900},
                grace_seconds={"15m": 300},
            )
            profile = result["wallet_samples"]["solana:W"]["horizons"]["15m"]
            self.assertEqual(result["matched_updates"], 2)
            self.assertEqual(result["malformed_history_rows"], 1)
            self.assertEqual(profile["sample_count"], 2)
            self.assertEqual(profile["positive_sample_count"], 1)
            self.assertEqual(profile["negative_sample_count"], 1)
            self.assertEqual(profile["median_token_return_pct"], 25.0)
            self.assertEqual(profile["best_observed_token_return_pct"], 100.0)
            self.assertEqual(profile["worst_observed_token_return_pct"], -50.0)
            self.assertEqual(profile["evidence_grade"], "PRELIMINARY")

    def test_non_finite_observation_time_never_creates_forward_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            path.write_text(json.dumps({
                "chain": "solana", "token_address": "TOKEN", "wallet_address": "W",
                "price_observed_at": 100, "entry_price_usd": 1.0,
            }) + "\n", encoding="utf-8")
            result = update_wallet_forward_performance(
                path,
                [{"chain": "solana", "token_address": "TOKEN", "price_usd": 2.0}],
                observed_at=float("nan"),
                horizons={"15m": 900},
            )
            self.assertEqual(result["matched_updates"], 0)
            self.assertEqual(result["status"], "awaiting_horizon_data")
            self.assertNotIn("forward_returns", json.loads(path.read_text().strip()))


    def test_default_forward_performance_includes_five_minute_horizon_only_after_due_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            path.write_text(json.dumps({
                "chain": "solana", "token_address": "TOKEN", "wallet_address": "W",
                "price_observed_at": 100, "entry_price_usd": 2.0,
            }) + "\n", encoding="utf-8")
            early = update_wallet_forward_performance(
                path, [{"chain": "solana", "token_address": "TOKEN", "price_usd": 3.0}],
                observed_at=399,
            )
            self.assertEqual(early["matched_updates"], 0)
            self.assertNotIn("forward_returns", json.loads(path.read_text().strip()))

            due = update_wallet_forward_performance(
                path, [{"chain": "solana", "token_address": "TOKEN", "price_usd": 3.0}],
                observed_at=400,
            )
            row = json.loads(path.read_text().strip())
            self.assertEqual(due["matched_updates"], 1)
            self.assertEqual(row["forward_returns"]["5m"]["return_pct"], 50.0)
            self.assertEqual(row["forward_returns"]["5m"]["elapsed_seconds"], 300.0)
            self.assertEqual(due["wallet_samples"]["solana:W"]["horizons"]["5m"]["sample_count"], 1)


    def test_same_wallet_text_on_different_chains_keeps_performance_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wallets.jsonl"
            rows = [
                {"chain": "solana", "token_address": "TOKEN-S", "wallet_address": "W",
                 "price_observed_at": 100, "entry_price_usd": 1.0},
                {"chain": "bsc", "token_address": "TOKEN-B", "wallet_address": "W",
                 "price_observed_at": 100, "entry_price_usd": 1.0},
            ]
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            result = update_wallet_forward_performance(
                path,
                [
                    {"chain": "solana", "token_address": "TOKEN-S", "price_usd": 2.0},
                    {"chain": "bsc", "token_address": "TOKEN-B", "price_usd": 0.5},
                ],
                observed_at=1000, horizons={"15m": 900}, grace_seconds={"15m": 300},
            )
            self.assertEqual(result["wallet_samples"]["solana:W"]["horizons"]["15m"]["sample_count"], 1)
            self.assertEqual(result["wallet_samples"]["bsc:W"]["horizons"]["15m"]["sample_count"], 1)
            self.assertEqual(result["wallet_samples"]["solana:W"]["horizons"]["15m"]["average_token_return_pct"], 100.0)
            self.assertEqual(result["wallet_samples"]["bsc:W"]["horizons"]["15m"]["average_token_return_pct"], -50.0)





    def test_funding_graph_excludes_self_funding_edges(self):
        result = build_cross_token_association_graph([
            {"chain": "ethereum", "token_address": "0x1111111111111111111111111111111111111111", "wallet_address": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
             "direct_funders": ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"]},
            {"chain": "ethereum", "token_address": "0x1111111111111111111111111111111111111111", "wallet_address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
             "direct_funders": ["0xffffffffffffffffffffffffffffffffffffffff"]},
        ])
        self.assertEqual(result["cluster_count"], 1)
        self.assertEqual(result["same_token_group_count"], 1)
        group = result["same_token_early_buyer_groups"][0]
        self.assertEqual(group["wallet_count"], 2)
        self.assertEqual(group["funder_wallet"], "0xffffffffffffffffffffffffffffffffffffffff")
        self.assertEqual(group["wallets"], ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "0xbb"])
        self.assertEqual(result["direct_funder_clusters"][0]["funder_wallet"], "0xffffffffffffffffffffffffffffffffffffffff")

    def test_funding_graph_skips_non_object_observations(self):
        result = build_cross_token_association_graph([
            None,
            "not-a-row",
            {"chain": "ethereum", "token_address": "0x1111111111111111111111111111111111111111", "wallet_address": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
             "direct_funders": ["0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"]},
            {"chain": "ethereum", "token_address": "0x1111111111111111111111111111111111111111", "wallet_address": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
             "direct_funders": ["0xffffffffffffffffffffffffffffffffffffffff"]},
        ])
        self.assertEqual(result["cluster_count"], 1)
        self.assertEqual(result["invalid_observation_rows"], 2)

    def test_funding_graph_rejects_unsafe_threshold_arguments(self):
        for value in (True, 1, 0, -1, 2.5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    build_cross_token_association_graph([], minimum_wallets_per_funder=value)
        for value in (True, 0, -1, 501, 2.5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    build_cross_token_association_graph([], maximum_clusters=value)

    def test_repeat_early_buyer_profiles_include_chain_scoped_historical_price_track_record(self):
        repeat = [
            {"chain": "solana", "wallet_address": "WalletA", "distinct_launch_count": 3,
             "launches": [{"chain": "solana", "token_address": "A"}]},
            {"chain": "bsc", "wallet_address": "WalletA", "distinct_launch_count": 2,
             "launches": [{"chain": "bsc", "token_address": "B"}]},
        ]
        samples = {
            "solana:WalletA": {"horizons": {"5m": {
                "sample_count": 6, "average_token_return_pct": 18.5,
                "median_token_return_pct": 4.0, "positive_rate_pct": 66.7
            }}},
            "bsc:WalletA": {"horizons": {"5m": {
                "sample_count": 2, "average_token_return_pct": -22.0,
                "median_token_return_pct": -20.0, "positive_rate_pct": 0.0
            }}},
        }
        result = attach_wallet_track_records(repeat, samples)
        self.assertEqual(result[0]["historical_price_track_record"]["5m"]["evidence_grade"], "OBSERVED_5_PLUS")
        self.assertEqual(result[1]["historical_price_track_record"]["5m"]["average_token_return_pct"], -22.0)
        self.assertEqual(result[1]["historical_price_track_record"]["5m"]["evidence_grade"], "PRELIMINARY")

    def test_repeat_wallet_without_valid_history_is_not_assigned_zero_performance(self):
        result = attach_wallet_track_records([
            {"chain": "solana", "wallet_address": "WalletB", "distinct_launch_count": 2, "launches": []}
        ], {"solana:WalletB": {"horizons": {"5m": {
            "sample_count": 0, "average_token_return_pct": 0,
            "median_token_return_pct": 0, "positive_rate_pct": 0
        }}}})
        self.assertEqual(result[0]["historical_price_track_record_status"], "no_valid_horizon_history")
        self.assertEqual(result[0]["historical_price_track_record"], {})


if __name__ == "__main__":
    unittest.main()
