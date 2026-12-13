import unittest
from datetime import datetime, timezone

from meme_researcher.decision import (
    assess_token,
    build_decisions,
    launch_safety_hard_blockers,
    launch_wallet_risk_observations,
)


def strong_candidate():
    return {
        "chain": "solana",
        "token_name": "Wallet Cluster Example",
        "token_symbol": "WCE",
        "token_address": "WalletClusterMint111",
        "pool_age_hours": 0.5,
        "liquidity_usd": 120000,
        "volume_24h_usd": 150000,
        "buys_24h": 220,
        "sells_24h": 130,
        "price_change_24h_pct": 12,
        "price_change_1h_pct": 8,
        "buys_5m": 12,
        "sells_5m": 4,
        "buyers_5m": 10,
        "sellers_5m": 3,
        "price_change_5m_pct": 4,
        "volume_5m_usd": 8000,
        "volume_15m_usd": 12000,
        "sources": ["DexScreener", "GeckoTerminal"],
        "risk_flags": [],
        "ave_risk_checked": True,
        "security_checked_at": datetime.now(timezone.utc).isoformat(),
        "ave_security_complete": True,
        "ave_security_missing_fields": [],
        "ave_risk_flags": [],
        "rugcheck_lp_locked_pct": 100,
        "wallet_flow": {
            "status": "observed",
            "flow_quality": {
                "status": "BUY_SIDE_BUILDING",
                "evidence_complete": True,
                "feed_coverage_status": "provider_attested_complete",
                "unique_buyers_5m": 8,
                "buy_sell_amount_ratio_5m": 2.5,
                "top_buyer_token_share_5m_pct": 20,
            },
            "windows": {
                "1m": {"buy_transactions": 2, "sell_transactions": 1, "independent_buyers": 2,
                       "independent_sellers": 1, "buy_sell_amount_ratio": 2.0,
                       "token_amount_concentration": {"top1_share_pct": 40}},
                "3m": {"buy_transactions": 3, "sell_transactions": 1, "independent_buyers": 2,
                       "independent_sellers": 1, "buy_sell_amount_ratio": 2.0,
                       "token_amount_concentration": {"top1_share_pct": 40}},
                "5m": {"buy_transactions": 4, "sell_transactions": 2, "independent_buyers": 3,
                       "independent_sellers": 2, "buy_sell_amount_ratio": 2.0,
                       "token_amount_concentration": {"top1_share_pct": 40}},
            },
            "rolling_windows": {
                "1m": {"buy_transactions": 2, "sell_transactions": 1, "independent_buyers": 2,
                       "independent_sellers": 1, "buy_sell_amount_ratio": 2.0,
                       "token_amount_concentration": {"top1_share_pct": 40}},
                "3m": {"buy_transactions": 3, "sell_transactions": 1, "independent_buyers": 2,
                       "independent_sellers": 1, "buy_sell_amount_ratio": 2.0,
                       "token_amount_concentration": {"top1_share_pct": 40}},
                "5m": {"buy_transactions": 4, "sell_transactions": 2, "independent_buyers": 3,
                       "independent_sellers": 2, "buy_sell_amount_ratio": 2.0,
                       "token_amount_concentration": {"top1_share_pct": 40}},
            },
            "latest_observed_trade_timestamp": datetime.now(timezone.utc).timestamp(),
            "wallet_behavior": {
                "creator_wallet": "VerifiedCreatorWallet",
                "creator_sell_status": "no_creator_sell_in_observed_feed",
            },
        },
    }


class SniperBundlerObservationLaneTests(unittest.TestCase):
    def test_sniper_and_bundler_counts_are_observations_not_hard_blockers(self):
        candidate = strong_candidate()
        candidate.update({"sniper_count": 8, "bundler_count": 12})
        self.assertEqual(launch_safety_hard_blockers(candidate), [])
        observations = launch_wallet_risk_observations(candidate)
        self.assertTrue(any("8个狙击钱包" in item for item in observations))
        self.assertTrue(any("12个捆绑地址" in item for item in observations))

    def test_high_gmgn_and_binance_bundler_rates_are_not_hard_blockers(self):
        candidate = strong_candidate()
        candidate.update({"gmgn_bundler_rate": 0.62, "binance_web3_bundler_percent": 48})
        self.assertEqual(launch_safety_hard_blockers(candidate), [])
        observations = launch_wallet_risk_observations(candidate)
        self.assertTrue(any("GMGN Bundler占比62.0%" in item for item in observations))
        self.assertTrue(any("Binance Web3 Bundler占比48.0%" in item for item in observations))

    def test_wallet_cluster_risk_does_not_silently_suppress_otherwise_strong_candidate(self):
        candidate = strong_candidate()
        candidate.update({
            "sniper_count": 8,
            "bundler_count": 12,
            "gmgn_bundler_rate": 0.62,
            "binance_web3_bundler_percent": 48,
        })
        result = assess_token(candidate)
        self.assertEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertEqual(result["trade_action"], "可考虑买入")
        self.assertEqual(len(result["risk_observations"]), 4)
        summary = build_decisions([candidate])
        self.assertEqual(summary["shortlist_count"], 1)
        self.assertEqual(len(summary["top_candidates"][0]["risk_observations"]), 4)

    def test_critical_honeypot_still_blocks_despite_smart_wallet_or_momentum_signals(self):
        candidate = strong_candidate()
        candidate.update({"sniper_count": 8, "bundler_count": 12})
        candidate["honeypot_is_result"] = {"is_honeypot": True}
        result = assess_token(candidate)
        self.assertNotEqual(result["gem_grade"], "STRONG_WATCH")
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("Honeypot" in item for item in result["objections"]))


    def test_telegram_buy_lane_does_not_send_clustered_wallet_candidate_as_buy(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_candidate_alerts

        candidate = strong_candidate()
        candidate.update(assess_token(candidate))
        candidate["risk_observations"] = ["资金行为观察：检测到8个狙击钱包"]
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "decision_summary": {"top_candidates": [candidate]},
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_candidate_alerts(report, Path(folder) / "buy-state.json")
        self.assertEqual(result["sent"], 0)
        mocked.assert_not_called()

    def test_telegram_routes_clustered_wallet_candidate_to_high_risk_observation(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_cross_source_candidate_alerts

        row = {
            "chain": "solana",
            "token_address": "WalletClusterMint111",
            "token_name": "Wallet Cluster Example",
            "token_symbol": "WCE",
            "pool_age_hours": 0.2,
            "liquidity_usd": 50000,
            "volume_5m_usd": 15000,
            "buyers_5m": 18,
            "holders": 80,
            "sources": ["AVE", "GMGN"],
            "source_count": 2,
            "gem_grade": "STRONG_WATCH",
            "trade_action": "可考虑买入",
            "risk_observations": ["资金行为观察：检测到8个狙击钱包；单独不否决候选"],
            "sniper_count": 8,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as mocked:
            result = send_cross_source_candidate_alerts([row], Path(folder) / "observe-state.json")
        self.assertEqual(result["sent"], 1)
        message = mocked.call_args.args[2]
        self.assertIn("高风险观察", message)
        self.assertIn("禁止买入", message)
        self.assertIn("8个狙击钱包", message)


if __name__ == "__main__":
    unittest.main()
