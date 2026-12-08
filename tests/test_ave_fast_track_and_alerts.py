import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.ave import fetch_contract_risk
from meme_researcher.pipeline import (
    enrich_ave_only_candidates,
    merge_gecko_market_fields,
    send_research_alert_channels,
    select_security_targets,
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
        self.assertNotIn("pair_address", candidate)

    @patch("meme_researcher.pipeline.fetch_token_pairs")
    def test_existing_live_pool_is_not_requeried(self, fetch_pairs):
        candidate = self.candidate()
        candidate["pair_address"] = "already-known"
        result = enrich_ave_only_candidates([candidate])
        fetch_pairs.assert_not_called()
        self.assertEqual(result["attempted"], 0)


class GeckoPoolIdentityAlertTests(unittest.TestCase):
    def test_cross_pool_metrics_cannot_trigger_alert_but_same_pool_control_can(self):
        from datetime import datetime, timezone
        from meme_researcher.telegram import send_radar_activity_alerts

        now = datetime.now(timezone.utc).timestamp()
        dex_pool = {
            "chain": "solana", "token_address": "MintTwoPools",
            "pair_address": "PoolA", "pool_created_at_unix": now - 60,
            "pool_age_hours": 1 / 60, "liquidity_usd": 12000,
            "token_age_hours": None, "buyers_5m": None, "buys_5m": None, "sells_5m": None,
        }
        gecko_other_pool = {
            "chain": "solana", "token_address": "MintTwoPools",
            "pair_address": "PoolB", "pool_created_at_unix": now - 60,
            "pool_age_hours": 1 / 60, "gecko_observed_at_unix": now,
            "gecko_new_pool": True, "token_age_hours": None,
            "liquidity_usd": 100, "buyers_5m": 5, "buys_5m": 7, "sells_5m": 2,
        }
        self.assertIsNone(merge_gecko_market_fields(dict(dex_pool), gecko_other_pool))

        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        same_pool_gecko = dict(gecko_other_pool, pair_address="PoolA")
        merged = merge_gecko_market_fields(dict(dex_pool), same_pool_gecko)
        self.assertIsNotNone(merged)
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict("os.environ", env), patch("meme_researcher.telegram._send_text") as mocked:
                blocked = send_radar_activity_alerts(
                    [dict(dex_pool), dict(gecko_other_pool)], Path(folder) / "cross-pool.json"
                )
            self.assertEqual(blocked["status"], "no_new_signal")
            mocked.assert_not_called()
            with patch.dict("os.environ", env), patch(
                "meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}
            ) as mocked:
                allowed = send_radar_activity_alerts([merged], Path(folder) / "same-pool.json")
            self.assertEqual(allowed["status"], "sent")
            self.assertEqual(mocked.call_count, 2)


class WorkflowStateOwnershipTests(unittest.TestCase):
    def test_main_research_job_is_pinned_to_the_triggering_revision(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("ref: ${{ github.sha }}", workflow)
        self.assertNotIn("ref: ${{ github.ref == 'refs/heads/main' && 'main' || github.sha }}", workflow)

    def test_main_research_job_does_not_commit_flap_stream_owned_state(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertNotIn("git add data/flap_launch_seen.json", workflow)

    def test_main_saves_local_checkpoints_even_when_research_step_fails(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        save_step = workflow.split("- name: Save long-term history", 1)[1].split("- name: Upload research report", 1)[0]
        self.assertIn("if: always() && github.ref == 'refs/heads/main'", save_step)
        self.assertNotIn("if: success() && github.ref == 'refs/heads/main'", save_step)
        self.assertIn('if [ -f "$state_file" ]; then git add "$state_file"; fi', save_step)
        self.assertIn("data/radar_activity_alert_state.json", save_step)
        self.assertIn("data/growth_alert_state.json", save_step)
        self.assertIn("data/snapshots.jsonl", save_step)
        self.assertIn("if ! git diff --cached --quiet; then", save_step)


class AveChainAliasTests(unittest.TestCase):
    @patch("meme_researcher.ave._request")
    def test_ethereum_contract_lookup_uses_ave_eth_chain_slug(self, request):
        request.return_value = {"risk_score": 1}
        address = "0x" + "a" * 40
        fetch_contract_risk(address, "ethereum")
        request.assert_called_once_with(f"/contracts/{address}-eth")


class SecurityTargetPriorityTests(unittest.TestCase):
    def test_fresh_active_tokens_beat_old_high_volume_tokens(self):
        old = {
            "chain": "solana", "token_address": "OldMint",
            "pool_age_hours": 48, "liquidity_usd": 9000000,
            "volume_24h_usd": 90000000,
        }
        fresh_active = {
            "chain": "solana", "token_address": "FreshMint",
            "pool_age_hours": 0.8, "liquidity_usd": 12000,
            "volume_24h_usd": 18000,
            "buys_5m": 12, "sells_5m": 3, "buyers_5m": 9,
        }
        selected = select_security_targets([old, fresh_active], per_chain_limit=1)
        self.assertEqual([row["token_address"] for row in selected], ["FreshMint"])

    def test_confirmed_short_window_buying_beats_fresh_but_inactive_pool(self):
        inactive_fresh = {
            "chain": "base", "token_address": "0x" + "1" * 40,
            "pool_age_hours": 0.2, "liquidity_usd": 500000,
            "volume_24h_usd": 5000000,
        }
        active_pool = {
            "chain": "base", "token_address": "0x" + "2" * 40,
            "pool_age_hours": 4, "liquidity_usd": 30000,
            "volume_24h_usd": 50000,
            "buys_5m": 10, "sells_5m": 2, "buyers_5m": 8,
        }
        selected = select_security_targets([inactive_fresh, active_pool], per_chain_limit=1)
        self.assertEqual([row["token_address"] for row in selected], [active_pool["token_address"]])


    def test_security_target_selection_deduplicates_token_pools_by_chain_identity(self):
        older_pool = {
            "chain": "base", "token_address": "0x" + "a" * 40,
            "pool_age_hours": 5, "liquidity_usd": 1000000,
            "volume_24h_usd": 2000000,
        }
        fresh_pool = {
            "chain": "base", "token_address": ("0x" + "A" * 40),
            "pool_age_hours": 0.5, "liquidity_usd": 25000,
            "volume_24h_usd": 50000,
            "buys_15m": 12, "sells_15m": 5, "buyers_15m": 8,
        }
        selected = select_security_targets([older_pool, fresh_pool], per_chain_limit=5)
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0], fresh_pool)

    def test_security_target_limits_are_validated(self):
        with self.assertRaises(ValueError):
            select_security_targets([], per_chain_limit=0)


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
        self.assertIs(report["golden_telegram"], golden.return_value)
        self.assertIs(report["growth_alerts"], growth.return_value)
        self.assertIs(report["radar_activity_alerts"], radar.return_value)
        self.assertIs(report["no_recommendation_digest"], digest.return_value)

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


    @patch("meme_researcher.pipeline.send_no_recommendation_digest")
    @patch("meme_researcher.pipeline.send_radar_activity_alerts", side_effect=OSError("radar checkpoint failed"))
    @patch("meme_researcher.pipeline.send_growth_alerts")
    @patch("meme_researcher.pipeline.send_golden_leaderboard", side_effect=OSError("leaderboard checkpoint failed"))
    def test_one_channel_checkpoint_failure_does_not_suppress_later_channels(
        self, golden, growth, radar, digest
    ):
        report = {"golden_tracker": {}, "results": []}
        send_research_alert_channels(report, Path("data"), test_mode=False)
        self.assertEqual(report["golden_telegram"]["status"], "channel_error")
        self.assertIs(report["growth_alerts"], growth.return_value)
        self.assertEqual(report["radar_activity_alerts"]["status"], "channel_error")
        self.assertIs(report["no_recommendation_digest"], digest.return_value)
        golden.assert_called_once()
        growth.assert_called_once()
        radar.assert_called_once()
        digest.assert_called_once()


if __name__ == "__main__":
    unittest.main()
