import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.public_wallets import load_watchlist, monitor_public_wallets


class PublicWalletTests(unittest.TestCase):
    def test_watchlist_ignores_unknown_chains_and_empty_addresses(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "watchlist.json"
            path.write_text(json.dumps({"wallets": [
                {"chain": "solana", "address": "So111", "label": "Sol"},
                {"chain": "polygon", "address": "0xabc"},
                {"chain": "base", "address": ""},
            ]}), encoding="utf-8")
            self.assertEqual(load_watchlist(path), [{"chain": "solana", "address": "So111", "label": "Sol"}])


    def test_watchlist_preserves_entity_role_and_attribution_source(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "watchlist.json"
            path.write_text(json.dumps({"wallets": [{
                "chain": "solana", "address": "WalletFund",
                "label": "Example Fund", "entity_type": "fund",
                "wallet_role": "venture_investment",
                "attribution_confidence": "verified",
                "source_name": "official portfolio disclosure",
                "source_url": "https://example.org/wallets",
            }]}), encoding="utf-8")
            item = load_watchlist(path)[0]
            self.assertEqual(item["entity_type"], "fund")
            self.assertEqual(item["wallet_role"], "venture_investment")
            self.assertEqual(item["attribution_confidence"], "verified")
            self.assertEqual(item["source_name"], "official portfolio disclosure")

    def test_solana_entity_wallet_candidate_overlap_is_holdings_only(self):
        mint = "TokenMint111"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "watchlist.json"
            path.write_text(json.dumps({"wallets": [{
                "chain": "solana", "address": "WalletFund",
                "label": "Example Fund", "entity_type": "fund",
                "wallet_role": "venture_investment",
                "attribution_confidence": "verified",
                "source_name": "official disclosure",
            }]}), encoding="utf-8")
            rpc_results = [
                {"value": 1_000_000_000},
                [{"signature": "sig1", "blockTime": 123}],
                {"value": [{
                    "account": {"data": {"parsed": {"info": {
                        "mint": mint,
                        "tokenAmount": {"uiAmountString": "1250"},
                    }}}}
                }]},
            ]
            candidates = [{"chain": "solana", "token_address": mint, "token_symbol": "TEST"}]
            with patch("meme_researcher.public_wallets._rpc", side_effect=rpc_results):
                report = monitor_public_wallets(path, candidates)
            self.assertEqual(report["candidate_overlap_count"], 1)
            self.assertEqual(candidates[0]["entity_wallet_overlap_count"], 1)
            match = report["candidate_token_holding_overlaps"][0]
            self.assertEqual(match["entity_type"], "fund")
            self.assertEqual(match["wallet_role"], "venture_investment")
            self.assertIn("不能证明本轮新买入", match["interpretation"])

    def test_empty_watchlist_is_explicitly_not_configured(self):
        with tempfile.TemporaryDirectory() as folder:
            result = monitor_public_wallets(Path(folder) / "missing.json")
            self.assertEqual(result["status"], "not_configured")
            self.assertEqual(result["wallet_count"], 0)

    def test_malformed_watchlist_returns_status_instead_of_crashing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "watchlist.json"
            path.write_text("{not valid json", encoding="utf-8")
            result = monitor_public_wallets(path)
            self.assertEqual(result["status"], "invalid_configuration")
            self.assertTrue(result["errors"])

    def test_public_wallet_snapshot_is_appendable_jsonl(self):
        import json
        from meme_researcher.public_wallets import append_public_wallet_snapshot
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.jsonl"
            report = {"generated_at": "2026-12-06T00:00:00+00:00", "observations": [
                {"chain": "solana", "address": "WalletA", "status": "ok", "native_balance": 1.5}
            ]}
            append_public_wallet_snapshot(path, report)
            append_public_wallet_snapshot(path, report)
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[0])["observations"][0]["address"], "WalletA")

    def test_solana_public_rpc_balance_and_recent_activity(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "watchlist.json"
            path.write_text(json.dumps({"wallets": [{"chain": "solana", "address": "WalletA"}]}), encoding="utf-8")
            with patch("meme_researcher.public_wallets._rpc", side_effect=[
                {"value": 2500000000},
                [{"signature": "sig1", "blockTime": 123}],
            ]):
                result = monitor_public_wallets(path)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["observations"][0]["native_balance"], 2.5)
            self.assertEqual(result["observations"][0]["latest_signature"], "sig1")

    def test_evm_public_rpc_balance_and_nonce(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "watchlist.json"
            path.write_text(json.dumps({"wallets": [{"chain": "base", "address": "0xabc"}]}), encoding="utf-8")
            with patch("meme_researcher.public_wallets._rpc", side_effect=["0xde0b6b3a7640000", "0x2", "0x100"]):
                result = monitor_public_wallets(path)
            self.assertEqual(result["observations"][0]["native_balance"], 1.0)
            self.assertEqual(result["observations"][0]["transaction_count"], 2)


if __name__ == "__main__":
    unittest.main()
