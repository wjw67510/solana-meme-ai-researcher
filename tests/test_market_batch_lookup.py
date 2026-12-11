import unittest
from unittest.mock import patch

from meme_researcher.pipeline import (
    fetch_token_pairs_batch,
    prioritize_launchpad_enrichment,
)


class MarketBatchLookupTests(unittest.TestCase):
    @patch("meme_researcher.pipeline.get_json")
    def test_token_pair_batch_uses_supported_multi_address_endpoint(self, get_json):
        get_json.return_value = [
            {"chainId": "bsc", "baseToken": {"address": "0xA"}},
            {"chainId": "bsc", "baseToken": {"address": "0xB"}},
            {"chainId": "solana", "baseToken": {"address": "MintC"}},
            "invalid-row",
        ]
        rows = fetch_token_pairs_batch("bsc", ["0xA", "0xB"])
        get_json.assert_called_once_with(
            "https://api.dexscreener.com/tokens/v1/bsc/0xA,0xB"
        )
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["chainId"] == "bsc" for row in rows))

    @patch("meme_researcher.pipeline.get_json")
    def test_batch_lookup_deduplicates_addresses_before_request(self, get_json):
        get_json.return_value = []
        fetch_token_pairs_batch("solana", ["MintA", "MintA", "MintB"])
        get_json.assert_called_once_with(
            "https://api.dexscreener.com/tokens/v1/solana/MintA,MintB"
        )

    def test_batch_lookup_rejects_invalid_chain_and_oversized_batches(self):
        with self.assertRaises(ValueError):
            fetch_token_pairs_batch("unknown", ["MintA"])
        with self.assertRaises(ValueError):
            fetch_token_pairs_batch("solana", [f"Mint{i}" for i in range(31)])

    @patch("meme_researcher.pipeline.get_json")
    def test_batch_lookup_accepts_exactly_thirty_addresses_once(self, get_json):
        get_json.return_value = []
        addresses = [f"Mint{i}" for i in range(30)]
        self.assertEqual(fetch_token_pairs_batch("solana", addresses), [])
        get_json.assert_called_once_with(
            "https://api.dexscreener.com/tokens/v1/solana/" + ",".join(addresses)
        )

    @patch("meme_researcher.pipeline.get_json")
    def test_batch_lookup_rejects_empty_addresses_without_request(self, get_json):
        with self.assertRaises(ValueError):
            fetch_token_pairs_batch("solana", [])
        get_json.assert_not_called()

    def test_default_launchpad_budget_covers_fifty_candidates_per_chain(self):
        now = 1_796_000_000.0
        launches = [
            {
                "chain": "bsc",
                "token_address": f"0x{i:040x}",
                "launchpad": "Four.Meme",
                "launchpad_created_at": now - i,
            }
            for i in range(55)
        ]
        selected, stats = prioritize_launchpad_enrichment(
            launches, [], now_unix=now
        )
        self.assertEqual(len(selected), 50)
        self.assertEqual(stats["deferred_by_budget"], 5)
        self.assertEqual(stats["by_chain"]["bsc"]["selected_for_market_lookup"], 50)


if __name__ == "__main__":
    unittest.main()
