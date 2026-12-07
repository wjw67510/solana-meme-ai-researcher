import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.cross_token_wallets import build_cross_token_association_graph, record_cross_token_early_buyers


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
            self.assertEqual(result["repeat_wallet_count"], 1)
            self.assertEqual({x["chain"] for x in result["repeat_wallets"][0]["launches"]},
                             {"solana", "bsc"})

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
                stream.write("{broken json\\n")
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
            {"chain": "ethereum", "token_address": "0xTOKEN", "wallet_address": "0xAa",
             "direct_funders": ["0xFf"]},
            {"chain": "ethereum", "token_address": "0xTOKEN", "wallet_address": "0xaa",
             "direct_funders": ["0xff"]},
        ])
        self.assertEqual(result["cluster_count"], 1)
        self.assertEqual(result["direct_funder_clusters"][0]["funder_wallet"], "0xff")
        self.assertEqual(result["direct_funder_clusters"][0]["recipient_wallet_count"], 1)


if __name__ == "__main__":
    unittest.main()
