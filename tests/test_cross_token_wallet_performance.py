import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.cross_token_wallets import update_wallet_forward_performance


class CrossTokenWalletPerformanceTests(unittest.TestCase):
    def _ledger(self, folder, entry_price=1.0):
        path = Path(folder) / "wallets.jsonl"
        row = {
            "scan_id": "s1", "chain": "solana", "token_address": "MINT",
            "wallet_address": "WALLET", "first_buy_timestamp": 100,
            "price_observed_at": 100, "entry_price_usd": entry_price,
        }
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        return path

    def test_records_only_fixed_horizon_inside_grace_window(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            early = update_wallet_forward_performance(
                path, [{"chain": "solana", "token_address": "MINT", "price_usd": 2}],
                observed_at=999,
            )
            self.assertEqual(early["matched_updates"], 0)
            result = update_wallet_forward_performance(
                path, [{"chain": "solana", "token_address": "MINT", "price_usd": 1.5}],
                observed_at=1000,
            )
            self.assertEqual(result["matched_updates"], 1)
            self.assertEqual(result["wallet_samples"]["WALLET"]["15m"]["average_token_return_pct"], 50)
            stored = json.loads(path.read_text().strip())
            self.assertEqual(stored["forward_returns"]["15m"]["elapsed_seconds"], 900)

    def test_chain_and_token_must_match_exactly(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            result = update_wallet_forward_performance(
                path, [{"chain": "bsc", "token_address": "MINT", "price_usd": 2}],
                observed_at=1000,
            )
            self.assertEqual(result["matched_updates"], 0)

    def test_missing_price_does_not_create_zero_return(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            result = update_wallet_forward_performance(
                path, [{"chain": "solana", "token_address": "MINT", "price_usd": None}],
                observed_at=1000,
            )
            self.assertEqual(result["matched_updates"], 0)
            self.assertNotIn("forward_returns", json.loads(path.read_text().strip()))

    def test_full_loss_is_kept_as_minus_100_percent(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            result = update_wallet_forward_performance(
                path, [{"chain": "solana", "token_address": "MINT", "price_usd": 0.000001}],
                observed_at=1000,
            )
            self.assertEqual(result["matched_updates"], 1)
            # Price ratio is positive, so a near-total loss remains a valid negative return.
            self.assertLess(result["wallet_samples"]["WALLET"]["15m"]["average_token_return_pct"], -99)

    def test_small_samples_are_marked_preliminary(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            result = update_wallet_forward_performance(
                path, [{"chain": "solana", "token_address": "MINT", "price_usd": 1.1}],
                observed_at=1000,
            )
            self.assertEqual(result["wallet_samples"]["WALLET"]["15m"]["evidence_grade"], "PRELIMINARY")


    def test_invalid_nan_return_is_excluded_from_wallet_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            row = json.loads(path.read_text().strip())
            row["forward_returns"] = {
                "15m": {"status": "observed", "return_pct": float("nan"),
                        "elapsed_seconds": 900, "observed_at": 1000}
            }
            path.write_text(json.dumps(row) + "\\n", encoding="utf-8")
            result = update_wallet_forward_performance(path, [], observed_at=1200)
            self.assertEqual(result["wallets_with_horizon_data"], 0)
            self.assertEqual(result["invalid_forward_observations"], 1)

    def test_impossible_below_minus_100_return_is_excluded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            row = json.loads(path.read_text().strip())
            row["forward_returns"] = {
                "15m": {"status": "observed", "return_pct": -101,
                        "elapsed_seconds": 900, "observed_at": 1000}
            }
            path.write_text(json.dumps(row) + "\\n", encoding="utf-8")
            result = update_wallet_forward_performance(path, [], observed_at=1200)
            self.assertEqual(result["wallets_with_horizon_data"], 0)
            self.assertEqual(result["invalid_forward_observations"], 1)

    def test_wrong_horizon_timestamp_is_excluded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            row = json.loads(path.read_text().strip())
            row["forward_returns"] = {
                "15m": {"status": "observed", "return_pct": 50,
                        "elapsed_seconds": 900, "observed_at": 500}
            }
            path.write_text(json.dumps(row) + "\\n", encoding="utf-8")
            result = update_wallet_forward_performance(path, [], observed_at=1200)
            self.assertEqual(result["wallets_with_horizon_data"], 0)
            self.assertEqual(result["invalid_forward_observations"], 1)

    def test_duplicate_invalid_sample_does_not_hide_later_valid_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._ledger(folder)
            row = json.loads(path.read_text().strip())
            row["forward_returns"] = {
                "15m": {"status": "observed", "return_pct": "bad",
                        "elapsed_seconds": 900, "observed_at": 1000}
            }
            valid = dict(row)
            valid["forward_returns"] = {
                "15m": {"status": "observed", "return_pct": 25,
                        "elapsed_seconds": 900, "observed_at": 1000}
            }
            path.write_text(
                json.dumps(row) + "\\n" + json.dumps(valid) + "\\n",
                encoding="utf-8",
            )
            result = update_wallet_forward_performance(path, [], observed_at=1200)
            self.assertEqual(result["wallet_samples"]["WALLET"]["15m"]["sample_count"], 1)
            self.assertEqual(result["wallet_samples"]["WALLET"]["15m"]["average_token_return_pct"], 25)
            self.assertEqual(result["invalid_forward_observations"], 1)


if __name__ == "__main__":
    unittest.main()
