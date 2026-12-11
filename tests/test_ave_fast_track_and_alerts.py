import unittest
from unittest.mock import patch

from meme_researcher.pipeline import build_ave_only_radar_candidate, enrich_ave_only_candidates


class AveFastTrackTests(unittest.TestCase):
    def candidate(self):
        return build_ave_only_radar_candidate({
            "chain": "solana",
            "token_address": "Mint111111111111111111111111111111111111",
            "token_symbol": "AVELEAD",
            "price_usd": 0.0008,
            "liquidity_usd": 12000,
            "volume_24h_usd": 25000,
            "buys_24h": 200,
            "sells_24h": 80,
            "price_change_24h_pct": 30,
            "ave_source_topics": ["new"],
            "sources": ["AVE"],
            "risk_flags": ["仅由 AVE 新币榜发现；尚无 DexScreener 交易池交叉数据"],
        })

    def pair(self, base_address):
        return {
            "chainId": "solana",
            "baseToken": {"address": base_address, "name": "AVE lead", "symbol": "AVELEAD"},
            "quoteToken": {"address": "So11111111111111111111111111111111111111112"},
            "pairAddress": "Pool111111111111111111111111111111111111",
            "pairCreatedAt": 1_790_000_000_000,
            "priceUsd": "0.001",
            "liquidity": {"usd": 18000},
            "volume": {"h24": 45000},
            "txns": {"h1": {"buys": 90, "sells": 30}, "h24": {"buys": 500, "sells": 150}},
            "priceChange": {"h1": 22, "h24": 80},
            "fdv": 500000,
        }

    @patch("meme_researcher.pipeline.fetch_token_pairs")
    def test_ave_only_candidate_is_enriched_only_from_exact_base_token_pool(self, fetch_pairs):
        candidate = self.candidate()
        fetch_pairs.return_value = [self.pair(candidate["token_address"])]
        result = enrich_ave_only_candidates([candidate], per_chain_limit=1)
        self.assertEqual(result["attempted"], 1)
        self.assertEqual(result["matched"], 1)
        self.assertEqual(candidate["ave_market_crosscheck_status"], "matched_exact_token_pool")
        self.assertEqual(candidate["liquidity_usd"], 18000)
        self.assertEqual(candidate["pair_address"], "Pool111111111111111111111111111111111111")
        self.assertEqual(candidate["ave_liquidity_usd"], 12000)
        self.assertIn("DexScreener", candidate["sources"])
        self.assertNotIn("仅由 AVE 新币榜发现；尚无 DexScreener 交易池交叉数据", candidate["risk_flags"])

    @patch("meme_researcher.pipeline.fetch_token_pairs")
    def test_matching_pool_with_missing_liquidity_does_not_reuse_ave_estimate(self, fetch_pairs):
        candidate = self.candidate()
        pair = self.pair(candidate["token_address"])
        pair["liquidity"] = {}
        fetch_pairs.return_value = [pair]
        result = enrich_ave_only_candidates([candidate], per_chain_limit=1)
        self.assertEqual(result["matched"], 1)
        self.assertEqual(candidate["ave_market_crosscheck_status"], "matched_exact_token_pool")
        self.assertEqual(candidate["ave_liquidity_usd"], 12000)
        self.assertIsNone(candidate["liquidity_usd"])
        self.assertEqual(candidate["volume_24h_usd"], 45000)

    @patch("meme_researcher.pipeline.fetch_token_pairs")
    def test_quote_side_only_match_is_rejected(self, fetch_pairs):
        candidate = self.candidate()
        wrong = self.pair("OtherMint111111111111111111111111111111111")
        wrong["quoteToken"]["address"] = candidate["token_address"]
        fetch_pairs.return_value = [wrong]
        result = enrich_ave_only_candidates([candidate], per_chain_limit=1)
        self.assertEqual(result["matched"], 0)
        self.assertEqual(result["unmatched"], 1)
        self.assertEqual(candidate["ave_market_crosscheck_status"], "no_matching_live_pool")
        self.assertIsNone(candidate["liquidity_usd"])
        self.assertIsNone(candidate["pair_address"])

    @patch("meme_researcher.pipeline.fetch_token_pairs")
    def test_existing_live_pool_is_not_requeried(self, fetch_pairs):
        candidate = self.candidate()
        candidate["pair_address"] = "already-known"
        result = enrich_ave_only_candidates([candidate])
        fetch_pairs.assert_not_called()
        self.assertEqual(result["attempted"], 0)

    def test_per_chain_limit_rejects_boolean_and_out_of_range_values(self):
        for value in (True, 0, 11, 1.5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    enrich_ave_only_candidates([], per_chain_limit=value)

    @patch("meme_researcher.pipeline.fetch_token_pairs")
    def test_ave_new_listing_backlog_rotates_between_scans(self, fetch_pairs):
        rows = []
        for index in range(6):
            rows.append({
                "chain": "solana",
                "token_address": f"Mint{index:036d}",
                "token_symbol": f"NEW{index}",
                "sources": ["AVE"],
                "ave_source_topics": ["new"],
                "ave_listing_age_hours": 0.01 + index / 100,
                "ave_volume_24h_usd": 1000 + index,
                "ave_liquidity_usd": 500 + index,
                "risk_flags": [],
            })
        fetch_pairs.return_value = []

        first = enrich_ave_only_candidates(
            [dict(row) for row in rows], per_chain_limit=2, scan_slot=0
        )
        first_addresses = [call.args[0] for call in fetch_pairs.call_args_list]
        fetch_pairs.reset_mock()
        second = enrich_ave_only_candidates(
            [dict(row) for row in rows], per_chain_limit=2, scan_slot=1
        )
        second_addresses = [call.args[0] for call in fetch_pairs.call_args_list]

        self.assertEqual(first["attempted"], 2)
        self.assertEqual(second["attempted"], 2)
        self.assertEqual(len(set(first_addresses) & set(second_addresses)), 0)


if __name__ == "__main__":
    unittest.main()
