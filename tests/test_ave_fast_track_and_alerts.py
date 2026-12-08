import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.pipeline import (
    enrich_ave_only_candidates,
    send_research_alert_channels,
)


class AveFastTrackTests(unittest.TestCase):
    def candidate(self):
        return {
            "chain": "solana",
            "token_address": "Mint111111111111111111111111111111111111",
            "token_symbol": "AVELEAD",
            "sources": ["AVE"],
            "ave_source_topics": ["new"],
            "liquidity_usd": 12000,
            "volume_24h_usd": 25000,
            "risk_flags": ["仅由 AVE 新币榜发现；尚无 DexScreener 交易池交叉数据"],
        }

    def pair(self, base_address):
        return {
            "chainId": "solana",
            "baseToken": {"address": base_address, "name": "AVE lead", "symbol": "AVELEAD"},
            "quoteToken": {"address": "So11111111111111111111111111111111111111112"},
            "pairAddress": "Pool111111111111111111111111111111111111",
            "pairCreatedAt": 2000000000000,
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
        self.assertIn("DexScreener", candidate["sources"])
        self.assertNotIn("仅由 AVE 新币榜发现；尚无 DexScreener 交易池交叉数据", candidate["risk_flags"])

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
        self.assertNotIn("pair_address", candidate)

    @patch("meme_researcher.pipeline.fetch_token_pairs")
    def test_existing_live_pool_is_not_requeried(self, fetch_pairs):
        candidate = self.candidate()
        candidate["pair_address"] = "already-known"
        result = enrich_ave_only_candidates([candidate])
        fetch_pairs.assert_not_called()
        self.assertEqual(result["attempted"], 0)


class ResearchAlertChannelTests(unittest.TestCase):
    @patch("meme_researcher.pipeline.send_no_recommendation_digest")
    @patch("meme_researcher.pipeline.send_radar_activity_alerts")
    @patch("meme_researcher.pipeline.send_growth_alerts")
    @patch("meme_researcher.pipeline.send_golden_leaderboard")
    def test_all_research_alert_channels_are_reenabled(
        self, golden, growth, radar, digest
    ):
        report = {"golden_tracker": {"tokens": {}}, "results": []}
        send_research_alert_channels(report, Path("data"), test_mode=False)
        golden.assert_called_once()
        growth.assert_called_once()
        radar.assert_called_once()
        digest.assert_called_once()
        self.assertEqual(report["golden_telegram"]["status"], golden.return_value.get("status"))
        self.assertEqual(report["growth_alerts"]["status"], growth.return_value.get("status"))
        self.assertEqual(report["radar_activity_alerts"]["status"], radar.return_value.get("status"))
        self.assertEqual(report["no_recommendation_digest"]["status"], digest.return_value.get("status"))

    @patch("meme_researcher.pipeline.send_no_recommendation_digest")
    @patch("meme_researcher.pipeline.send_radar_activity_alerts")
    @patch("meme_researcher.pipeline.send_growth_alerts")
    @patch("meme_researcher.pipeline.send_golden_leaderboard")
    def test_telegram_test_mode_does_not_send_research_alerts(
        self, golden, growth, radar, digest
    ):
        report = {"golden_tracker": {}, "results": []}
        send_research_alert_channels(report, Path("data"), test_mode=True)
        golden.assert_not_called()
        growth.assert_not_called()
        radar.assert_not_called()
        digest.assert_not_called()
        self.assertEqual(report["radar_activity_alerts"]["status"], "test_mode")
        self.assertEqual(report["no_recommendation_digest"]["status"], "test_mode")


if __name__ == "__main__":
    unittest.main()
