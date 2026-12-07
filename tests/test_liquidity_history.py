import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.history import append_snapshot, load_liquidity_observations, load_price_observations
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
            solana = load_liquidity_observations(path, "SOLANA", "MintA")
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


    def test_solana_base58_case_variants_do_not_share_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            append_snapshot(path, {
                "generated_at": "2026-12-06T10:00:00+00:00",
                "results": [
                    {"chain": "solana", "token_address": "A" * 32, "price_usd": 1, "liquidity_usd": 100},
                    {"chain": "solana", "token_address": "a" * 32, "price_usd": 1, "liquidity_usd": 200},
                ],
            })
            upper = load_liquidity_observations(path, "solana", "A" * 32)
            lower = load_liquidity_observations(path, "solana", "a" * 32)
            self.assertEqual([row["liquidity_usd"] for row in upper], [100])
            self.assertEqual([row["liquidity_usd"] for row in lower], [200])



    def test_horizon_diagnostics_report_real_drawdown_and_peak_to_trough(self):
        result = analyze_early_wallet_flow([], 1000, liquidity_observations=[
            {"timestamp": 1010, "liquidity_usd": 1000},
            {"timestamp": 1150, "liquidity_usd": 1400},
            {"timestamp": 1320, "liquidity_usd": 700},
            {"timestamp": 1360, "liquidity_usd": 800},
        ])
        horizon = result["liquidity_horizon_diagnostics"]["5m"]
        self.assertEqual(horizon["status"], "observed")
        self.assertEqual(horizon["baseline_liquidity_usd"], 1000)
        self.assertEqual(horizon["observed_liquidity_usd"], 700)
        self.assertEqual(horizon["change_from_first_observation_pct"], -30.0)
        self.assertEqual(horizon["max_peak_to_trough_drawdown_pct"], -50.0)
        self.assertEqual(horizon["measure"], "observed_pool_liquidity_not_withdrawable_owner_balance")

    def test_horizon_diagnostics_keep_missing_windows_pending_or_missed(self):
        pending = analyze_early_wallet_flow([], 1000, liquidity_observations=[
            {"timestamp": 1010, "liquidity_usd": 1000},
            {"timestamp": 1100, "liquidity_usd": 900},
        ])
        missed = analyze_early_wallet_flow([], 1000, liquidity_observations=[
            {"timestamp": 1010, "liquidity_usd": 1000},
            {"timestamp": 1700, "liquidity_usd": 900},
        ])
        self.assertEqual(pending["liquidity_horizon_diagnostics"]["5m"]["status"], "pending")
        self.assertEqual(missed["liquidity_horizon_diagnostics"]["5m"]["status"], "missed_window")
        self.assertNotIn("change_from_first_observation_pct", missed["liquidity_horizon_diagnostics"]["5m"])

    def test_horizon_diagnostics_do_not_claim_launch_baseline_or_zero_liquidity(self):
        result = analyze_early_wallet_flow([], 1000, liquidity_observations=[
            {"timestamp": 1010, "liquidity_usd": 0},
            {"timestamp": 1320, "liquidity_usd": 500},
        ])
        horizon = result["liquidity_horizon_diagnostics"]["5m"]
        self.assertEqual(horizon["status"], "observed")
        self.assertIsNone(horizon["change_from_first_observation_pct"])
        self.assertIn("首次有效快照", horizon["note"])


    def test_load_price_observations_is_token_scoped_and_rejects_invalid_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshots.jsonl"
            path.write_text("\\n".join([
                json.dumps({"generated_at": "2026-12-06T10:00:00+00:00", "results": [
                    {"chain": "solana", "token_address": "A" * 32, "price_usd": 0.5},
                    {"chain": "solana", "token_address": "a" * 32, "price_usd": 1.5},
                    {"chain": "solana", "token_address": "B" * 32, "price_usd": "NaN"},
                ]}),
                json.dumps({"generated_at": "2026-12-06T10:01:00+00:00", "results": [
                    {"chain": "solana", "token_address": "A" * 32, "price_usd": 0},
                ]}),
            ]), encoding="utf-8")
            upper = load_price_observations(path, "solana", "A" * 32)
            lower = load_price_observations(path, "solana", "a" * 32)
            self.assertEqual([row["price_usd"] for row in upper], [0.5])
            self.assertEqual([row["price_usd"] for row in lower], [1.5])


if __name__ == "__main__":
    unittest.main()
