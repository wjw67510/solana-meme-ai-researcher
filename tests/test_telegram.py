import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs
from unittest.mock import patch

from meme_researcher.telegram import send_candidate_alerts, send_test_message, _money, _token_links, send_golden_leaderboard, send_supply_scarcity_alerts


def _complete_wallet_evidence_candidate(**overrides):
    candidate = {
        # Telegram BUY-alert fixtures must carry a verified age; unknown age is blocked.
        "pool_age_hours": 1.0,
        "wallet_quality_gate": {
            "passed": True, "evidence_complete": True,
            "creator_wallet_known": True,
            "creator_sell_status": "no_creator_sell_in_observed_feed",
        },
        "wallet_flow": {
            "status": "observed",
            "flow_quality": {
                "evidence_complete": True,
                "feed_coverage_status": "provider_attested_complete",
                "status": "BUY_SIDE_BUILDING",
                "unique_buyers_5m": 6,
                "buy_sell_amount_ratio_5m": 1.8,
                "top_buyer_token_share_5m_pct": 25,
            },
            "wallet_behavior": {
                "creator_sell_status": "no_creator_sell_in_observed_feed",
            },
        },
    }
    candidate.update(overrides)
    return candidate


class TelegramTests(unittest.TestCase):
    def test_candidate_message_uses_plain_buy_or_no_buy_and_lists_community_links(self):
        from meme_researcher.telegram import _message
        message = _message({"generated_at": "2026-12-07T00:00:00Z"}, [{
            "chain": "solana", "token_name": "Example", "token_symbol": "EX",
            "token_address": "MintExample", "trade_action": "不买",
            "trade_action_reason": "LP锁仓比例未知",
            "community_activity_status": "仅发现联系方式；社区活跃度尚未核验",
            "x_url": "https://x.com/example", "telegram_url": "https://t.me/example",
            "github_url": "https://github.com/example/project",
        }])
        self.assertIn("🔴 不买", message)
        self.assertIn("LP锁仓比例未知", message)
        self.assertIn("社区活跃度尚未核验", message)
        self.assertIn("https://github.com/example/project", message)

    def test_grice_evidence_lines_distinguish_unknown_from_observed_pump_activity(self):
        from meme_researcher.telegram import _grice_evidence_lines
        unknown = "\\n".join(_grice_evidence_lines({"pump_fun_activity": {
            "status": "unknown", "event_count": 0,
            "coverage": "partial_decoded_events_only",
        }}))
        self.assertIn("缺失标未知", unknown)
        self.assertIn("数据未知", unknown)
        self.assertIn("非买入信号", unknown)
        self.assertIn("partial_decoded_events_only", unknown)

    def test_grice_evidence_lines_show_observed_pump_metrics_without_promoting_buy(self):
        from meme_researcher.telegram import _grice_evidence_lines
        message = "\\n".join(_grice_evidence_lines({"pump_fun_activity": {
            "status": "alert", "event_count": 12, "rolling_window_seconds": 60,
            "rolling_buy_sol": 18.5, "rolling_sell_sol": 4.0,
            "rolling_cvd_sol": 14.5, "rolling_independent_buyers": 7,
            "coverage": "partial decoded events only",
        }}))
        self.assertIn("观察到大额买入行为", message)
        self.assertIn("18.5 SOL", message)
        self.assertIn("14.5 SOL", message)
        self.assertIn("非买入信号", message)

    def test_low_supply_alert_sends_once_per_exact_contract(self):
        from datetime import datetime, timezone
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "supply_scarcity_watchlist": [
                {
                    "chain": "base", "token_symbol": "TSLAc",
                    "token_address": "0xb2000000000000000000001e800a7f5189430cd0",
                    "total_supply": 6564.29, "supply_source": "AVE",
                },
                {
                    "chain": "solana", "token_symbol": "SCARCE", "token_address": "MintScarce",
                    "total_supply": 2_100_000, "pool_age_hours": 3, "circulating_supply": 1_000_000,
                    "circulating_supply_pct": 47.619, "supply_mintable": False,
                    "supply_source": "AVE", "market_cap_usd": 100000, "fdv_usd": 210000,
                },
            ],
        }
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "supply.json"
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                    first = send_supply_scarcity_alerts(report, state)
                    second = send_supply_scarcity_alerts(report, state)
        self.assertEqual(first["status"], "sent")
        self.assertEqual(first["alerted_count"], 1)
        self.assertEqual(second["status"], "already_sent_or_no_supply_candidates")
        self.assertEqual(sender.call_count, 1)
        self.assertIn("不是买入信号", sender.call_args.args[2])
        self.assertIn("SCARCE", sender.call_args.args[2])
        self.assertIn("数据提供方报告/待链上核实", sender.call_args.args[2])
        self.assertNotIn("TSLAc", sender.call_args.args[2])


    def test_cross_source_alert_keeps_dead_pool_and_unmigrated_hard_blocks(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        base = {
            "chain": "solana", "token_symbol": "TEST", "ave_source_topics": ["new"],
            "pool_age_hours": 0.5, "token_age_hours": 0.5,
        }
        cases = [
            {**base, "token_address": "LowLiq", "liquidity_usd": 3400},
            {**base, "token_address": "Unmigrated", "liquidity_usd": 20000, "launchpad": "Pump.fun", "is_migrated": False},
        ]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as sender:
            for index, row in enumerate(cases):
                result = send_cross_source_candidate_alerts([row], Path(folder) / f"blocked-{index}.json")
                self.assertEqual(result["sent"], 0)
        sender.assert_not_called()

    def test_cross_source_alert_surfaces_sniper_and_bundler_hard_stops_as_high_risk_observation(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "RiskTagged", "token_symbol": "TAG",
            "ave_source_topics": ["new"], "pool_age_hours": 0.5, "token_age_hours": 0.5,
            "liquidity_usd": 25000, "tx_count_24h": 60, "holders": 120,
            "volume_5m_usd": 15000, "buyers_5m": 25,
            "sniper_count": 6, "bundler_count": 18,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            result = send_cross_source_candidate_alerts([row], Path(folder) / "risk-tags.json")
        self.assertEqual(result["sent"], 1)
        message = sender.call_args.args[2]
        self.assertIn("高风险观察", message)
        self.assertIn("6个狙击钱包", message)
        self.assertIn("18个捆绑地址", message)
        self.assertIn("禁止买入", message)

    def test_homepage_relisting_older_than_12_hours_is_not_sent_to_telegram(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintMooncat",
            "token_symbol": "MOONCAT", "token_name": "Mooncat",
            "ave_source_topics": ["gainer"], "ave_listing_age_hours": 17,
            "liquidity_usd": 164800, "volume_24h_usd": 1092346,
            "buys_5m": 15, "sells_5m": 17,
            "research_score": 0, "trade_action": "不买",
            "security_complete": False, "risk_flags": ["LP 锁仓未知"],
        }
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"}):
                with patch("meme_researcher.telegram._send_text") as sender:
                    result = send_cross_source_candidate_alerts([row], Path(folder) / "home.json")
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["eligible"], 0)
        self.assertEqual(result["status"], "no_new_candidates")
        sender.assert_not_called()

    def test_homepage_early_gate_accepts_verified_gmgn_five_minute_buyers(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintGmgn5m", "token_symbol": "GM5",
            "ave_source_topics": ["new"], "token_age_hours": 0.1, "pool_age_hours": 0.1,
            "holders": 12, "liquidity_usd": 15000,
            "gmgn_volume_5m": 12000, "gmgn_buyers_5m": 18,
            "security_complete": False, "security_checked": False,
            "risk_flags": ["安全核验仍在补全"],
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            result = send_cross_source_candidate_alerts([row], Path(folder) / "gmgn.json")
        self.assertEqual(result["sent"], 1)
        self.assertIn("GM5", sender.call_args.args[2])
        self.assertIn("5m", sender.call_args.args[2])
        self.assertIn("18", sender.call_args.args[2])
        self.assertIn("$12.0K", sender.call_args.args[2])
        self.assertIn("本提醒不代表买入", sender.call_args.args[2])

    def test_binance_web3_homepage_and_smart_money_inflow_are_visible_as_observation(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintBinanceWeb3",
            "token_symbol": "BNW", "token_name": "Binance Listed",
            "binance_web3_boards": ["trending_5m", "smart_money_inflow_5m"],
            "token_age_hours": 0.1, "pool_age_hours": 0.1,
            "holders": 25, "liquidity_usd": 18000,
            "volume_5m_usd": 12500, "buyers_5m": 21,
            "binance_web3_smart_money_inflow_usd": 4200,
            "binance_web3_smart_money_traders": 7,
            "binance_web3_smart_money_holders": 4,
            "binance_web3_dev_position": 2,
            "binance_web3_dev_sell_percent": 100,
            "binance_web3_sniper_percent": 12.5,
            "binance_web3_insider_percent": 3,
            "binance_web3_bundler_percent": 7.25,
            "binance_web3_dev_address": "DevWalletAddress123456789",
            "security_complete": False, "security_checked": False,
            "risk_flags": ["LP锁仓未知"],
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            result = send_cross_source_candidate_alerts([row], Path(folder) / "binance.json")
        self.assertEqual(result["sent"], 1)
        message = sender.call_args.args[2]
        self.assertIn("Binance Web3", message)
        self.assertIn("5m聪明钱净流入", message)
        self.assertIn("$4.2K", message)
        self.assertIn("参与钱包数：7", message)
        self.assertIn("聪明钱持币数：4", message)
        self.assertIn("开发者仓位：平台标记已清仓", message)
        self.assertIn("开发者卖出：100.0%", message)
        self.assertIn("狙击持仓：12.5%", message)
        self.assertIn("内幕持仓：3.0%", message)
        self.assertIn("捆绑持仓：7.2%", message)
        self.assertIn("DevWalletAddress123456789", message)
        self.assertIn("本提醒不代表买入", message)

    def test_homepage_observation_sends_unknown_security_as_observation(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintUnknown",
            "token_symbol": "UNKNOWN", "ave_source_topics": ["new"],
            "token_age_hours": 1, "pool_age_hours": 1,
            "tx_count_24h": 100, "holders": 20, "liquidity_usd": 12000,
            "volume_24h_usd": 20000, "volume_5m_usd": 6000,
            "creator_address": None, "security_complete": False,
            "risk_flags": ["creator=unknown", "sniper=unknown"],
        }
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                    result = send_cross_source_candidate_alerts([row], Path(folder) / "home.json")
        self.assertEqual(result["sent"], 1)
        self.assertIn("本提醒不代表买入", sender.call_args.args[2])
        self.assertIn("creator=unknown", sender.call_args.args[2])
        self.assertIn("\n", sender.call_args.args[2])
        self.assertNotIn("\\n", sender.call_args.args[2])

    def test_unknown_sell_count_does_not_become_zero_for_dead_pool_filter(self):
        from meme_researcher.telegram import _homepage_dead_pool_reason, _homepage_activity_gate
        row = {
            "chain": "solana", "token_address": "MintPartialCounts", "token_symbol": "PART",
            "ave_source_topics": ["new"], "token_age_hours": 1, "pool_age_hours": 1,
            "holders": 20, "buys_24h": 3, "sells_24h": None,
            "volume_24h_usd": 20000, "liquidity_usd": 12000, "volume_5m_usd": 6000,
        }
        self.assertIsNone(_homepage_dead_pool_reason(row))
        self.assertIn("交易笔数未知", _homepage_activity_gate(row, 1))

    def test_dead_pool_with_correlated_metrics_is_suppressed_even_when_multi_source(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintDead", "token_symbol": "CV13",
            "ave_source_topics": ["meme_rush_new"], "sources": ["Bags", "GeckoTerminal", "Binance Web3"],
            "holders": 2, "buys_24h": 1, "sells_24h": 0, "volume_24h_usd": 0.666,
            "liquidity_usd": 100,
        }
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                    result = send_cross_source_candidate_alerts([row], Path(folder) / "home.json")
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["blocked_dead_pool"], 1)
        sender.assert_not_called()

    def test_dead_pool_alias_metrics_are_suppressed_even_when_cross_listed(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintDeadAlias", "token_symbol": "CV13",
            "binance_web3_boards": ["meme_rush_new"], "sources": ["Bags", "GeckoTerminal"],
            "holder_count": 2, "tx_count": 1, "volume_usd_24h": 0.666,
            "liquidityUsd": 100,
        }
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                    result = send_cross_source_candidate_alerts([row], Path(folder) / "home.json")
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["blocked_dead_pool"], 1)
        sender.assert_not_called()

    def test_security_evidence_expiring_while_queued_does_not_consume_verified_stage(self):
        import json
        from datetime import datetime, timezone
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintStageExpiry", "token_symbol": "EXP",
            "ave_source_topics": ["new"], "token_age_hours": 1, "pool_age_hours": 1,
            "tx_count_24h": 80, "holders": 25, "volume_24h_usd": 30000,
            "volume_5m_usd": 6000, "price_usd": 0.01, "liquidity_usd": 15000,
            "security_checked": True, "security_complete": True,
            "security_checked_at": datetime.now(timezone.utc).isoformat(),
            "research_score": 10,
        }
        calls = {"n": 0}
        def expires_after_selection(candidate, now):
            calls["n"] += 1
            return calls["n"] == 1
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._homepage_security_fresh", side_effect=expires_after_selection), patch(
            "meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}
        ) as sender:
            state = Path(folder) / "home.json"
            first = send_cross_source_candidate_alerts([row], state)
            self.assertEqual(first["sent"], 1, first)
            self.assertTrue(state.exists(), first)
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(first["sent"], 1)
            self.assertEqual(saved["solana:MintStageExpiry:early_observation"]["alert_stage"], "market_enriched")
            self.assertIn("数据补全中", sender.call_args.args[2])
            with patch("meme_researcher.telegram._homepage_security_fresh", return_value=True):
                second = send_cross_source_candidate_alerts([row], state)
            second_saved = json.loads(state.read_text(encoding="utf-8"))
        self.assertEqual(second["sent"], 1)
        self.assertEqual(second_saved["solana:MintStageExpiry:early_observation"]["alert_stage"], "security_verified")

    def test_critical_audit_risk_suppresses_early_anomaly_and_old_coin_alerts(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts

        early = {
            "chain": "solana", "token_address": "MintCriticalEarly",
            "token_symbol": "BAD", "binance_web3_boards": ["meme_rush_new"],
            "token_age_hours": 1, "holders": 300, "volume_5m_usd": 20000,
            "binance_web3_audit_risk_num": 4,
        }
        old = {
            "chain": "solana", "token_address": "MintCriticalOld",
            "token_symbol": "BADOLD", "binance_web3_boards": ["meme_rush_new"],
            "token_age_hours": 48, "volume_24h_usd": 150000, "holders": 900,
            "binance_web3_audit_risk_num": 4,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as sender:
            result = send_cross_source_candidate_alerts(
                [early, old], Path(folder) / "critical-audit.json"
            )
        self.assertEqual(result["sent"], 0)
        sender.assert_not_called()

    def test_binance_board_labels_stay_attached_to_each_token_in_both_orders(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        rows = [
            {"chain": "solana", "token_address": "MintA", "token_symbol": "A",
             "binance_web3_boards": ["meme_rush_new"], "token_age_hours": 2, "pool_age_hours": 2, "volume_24h_usd": 120000, "holders": 800, "tx_count_24h": 100, "liquidity_usd": 12000, "volume_5m_usd": 6000},
            {"chain": "solana", "token_address": "MintB", "token_symbol": "B",
             "binance_web3_boards": ["volume_5m"], "token_age_hours": 2, "pool_age_hours": 2, "volume_24h_usd": 120000, "holders": 800, "tx_count_24h": 100, "liquidity_usd": 12000, "volume_5m_usd": 6000},
        ]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            for index, ordered in enumerate((rows, list(reversed(rows)))):
                sender.reset_mock()
                result = send_cross_source_candidate_alerts(ordered, Path(folder) / f"state-{index}.json")
                self.assertEqual(result["sent"], 2)
                messages = [call.args[2] for call in sender.call_args_list]
                by_address = {address: next(msg for msg in messages if f"<code>{address}</code>" in msg)
                              for address in ("MintA", "MintB")}
                self.assertIn("Binance Web3 meme_rush_new", by_address["MintA"])
                self.assertNotIn("Binance Web3 volume_5m", by_address["MintA"])
                self.assertIn("Binance Web3 volume_5m", by_address["MintB"])
                self.assertNotIn("Binance Web3 meme_rush_new", by_address["MintB"])

    def test_coinwings_homepage_candidate_with_unknown_age_is_not_silently_dropped(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintCoinWings",
            "token_symbol": "WINGS", "coinwings_homepage_listed": True,
            "coinwings_homepage_boards": ["trending"],
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            result = send_cross_source_candidate_alerts([row], Path(folder) / "state.json")
        self.assertEqual(result["sent"], 0)
        sender.assert_not_called()

    def test_binance_board_is_not_mislabelled_as_ave_homepage(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintBinanceOnly",
            "token_symbol": "BNBTEST", "binance_web3_boards": ["meme_rush_new"],
            "token_age_hours": 2, "pool_age_hours": 2, "volume_24h_usd": 120000, "holders": 800,
            "tx_count_24h": 100, "liquidity_usd": 12000, "volume_5m_usd": 6000,
        }
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                    result = send_cross_source_candidate_alerts([row], Path(folder) / "home.json")
        self.assertEqual(result["sent"], 1)
        self.assertIn("Binance Web3 meme_rush_new", sender.call_args.args[2])
        self.assertNotIn("AVE:Binance", sender.call_args.args[2])

    def test_security_stage_requires_fresh_timestamp(self):
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import _homepage_security_fresh
        now = datetime.now(timezone.utc)
        self.assertTrue(_homepage_security_fresh({
            "security_checked": True, "security_complete": True,
            "security_checked_at": (now - timedelta(seconds=899)).isoformat()}, now))
        self.assertFalse(_homepage_security_fresh({
            "security_checked": True, "security_complete": True,
            "security_checked_at": (now - timedelta(seconds=901)).isoformat()}, now))
        self.assertFalse(_homepage_security_fresh({
            "security_checked": True, "security_complete": True}, now))

    def test_security_stage_requires_fresh_timestamp(self):
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import _homepage_security_fresh
        now = datetime.now(timezone.utc)
        self.assertTrue(_homepage_security_fresh({
            "security_checked": True, "security_complete": True,
            "security_checked_at": (now - timedelta(seconds=899)).isoformat()}, now))
        self.assertFalse(_homepage_security_fresh({
            "security_checked": True, "security_complete": True,
            "security_checked_at": (now - timedelta(seconds=901)).isoformat()}, now))
        self.assertFalse(_homepage_security_fresh({
            "security_checked": True, "security_complete": True}, now))

    def test_homepage_observation_send_failure_is_retried_next_scan(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {"chain": "solana", "token_address": "MintRetry", "ave_source_topics": ["hot"],
               "token_age_hours": 1, "pool_age_hours": 1, "tx_count_24h": 100,
               "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000,
               "volume_5m_usd": 6000}
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "home.json"
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "send_failed", "sent": 0, "message": "429"}):
                    first = send_cross_source_candidate_alerts([row], state)
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}):
                    second = send_cross_source_candidate_alerts([row], state)
        self.assertEqual(first["sent"], 0)
        self.assertEqual(second["sent"], 1)

    def test_homepage_observation_allows_one_upgrade_when_market_data_arrives(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {"chain": "solana", "token_address": "MintUpgrade", "ave_source_topics": ["new"],
               "token_age_hours": 1, "pool_age_hours": 1, "tx_count_24h": 100,
               "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000,
               "volume_5m_usd": 6000}
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "home.json"
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"}):
                with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                    first = send_cross_source_candidate_alerts([row], state)
                    enriched = dict(row, price_usd=0.00001, liquidity_usd=12000)
                    second = send_cross_source_candidate_alerts([enriched], state)
                    third = send_cross_source_candidate_alerts([enriched], state)
        self.assertEqual(first["sent"], 1)
        self.assertEqual(second["sent"], 1)
        self.assertEqual(third["sent"], 0)
        self.assertIn("数据补全中", sender.call_args.args[2])

    def test_missing_secrets_does_not_send(self):
        report = {"decision_summary": {"top_candidates": [{"chain": "solana", "token_address": "abc"}]}}
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {}, clear=True):
                result = send_candidate_alerts(report, Path(folder) / "sent.json")
        self.assertEqual(result["status"], "not_configured")

    def test_wallet_evidence_gate_rejects_concentration_sell_pressure_and_unknown_creator(self):
        from copy import deepcopy
        from meme_researcher.telegram import _candidate_has_complete_wallet_evidence

        base = {
            "wallet_quality_gate": {
                "passed": True, "evidence_complete": True,
                "creator_wallet_known": True,
                "creator_sell_status": "no_creator_sell_in_observed_feed",
            },
            "wallet_flow": {
                "status": "observed",
                "flow_quality": {
                    "evidence_complete": True,
                    "feed_coverage_status": "provider_attested_complete",
                    "status": "BUY_SIDE_BUILDING",
                    "unique_buyers_5m": 5,
                    "buy_sell_amount_ratio_5m": 1.5,
                    "top_buyer_token_share_5m_pct": 25,
                },
                "wallet_behavior": {
                    "creator_sell_status": "no_creator_sell_in_observed_feed",
                },
            },
        }
        self.assertTrue(_candidate_has_complete_wallet_evidence(base))
        mutations = (
            ("top_buyer_token_share_5m_pct", 50),
            ("unique_buyers_5m", 2),
            ("buy_sell_amount_ratio_5m", 0.99),
            ("top_buyer_token_share_5m_pct", float("nan")),
        )
        for key, value in mutations:
            candidate = deepcopy(base)
            candidate["wallet_flow"]["flow_quality"][key] = value
            with self.subTest(key=key, value=value):
                self.assertFalse(_candidate_has_complete_wallet_evidence(candidate))

        creator_sell = deepcopy(base)
        creator_sell["wallet_flow"]["wallet_behavior"]["creator_sell_status"] = "observed"
        self.assertFalse(_candidate_has_complete_wallet_evidence(creator_sell))

    def test_candidate_alert_rejects_non_strict_or_missing_security_evidence(self):
        rejected = [
            {"chain": "bsc", "token_address": "0x111", "gem_grade": "WATCH",
             "trade_action": "不买", "security_checked": True, "security_complete": True, "security_fresh": True},
            {"chain": "bsc", "token_address": "0x222", "gem_grade": "STRONG_WATCH",
             "trade_action": "可考虑买入", "security_checked": True, "security_complete": False, "security_fresh": True},
            {"chain": "bsc", "token_address": "0x333", "gem_grade": "STRONG_WATCH",
             "trade_action": "可考虑买入", "security_checked": True, "security_complete": True, "security_fresh": False},
        ]
        wallet_gate_passed_but_coverage_unattested = {
            "chain": "solana", "token_address": "MintUnattested",
            "pool_age_hours": 1.0,
            "gem_grade": "STRONG_WATCH", "trade_action": "可考虑买入",
            "security_checked": True, "security_complete": True, "security_fresh": True,
            "wallet_quality_gate": {
                "passed": True, "evidence_complete": True,
                "creator_wallet_known": True,
                "creator_sell_status": "no_creator_sell_in_observed_feed",
            },
            "wallet_flow": {
                "status": "observed",
                "flow_quality": {
                    "evidence_complete": True,
                    "feed_coverage_status": "unknown_recent_feed_may_be_truncated",
                    "status": "BUY_SIDE_BUILDING", "unique_buyers_5m": 8,
                    "buy_sell_amount_ratio_5m": 2.0,
                    "top_buyer_token_share_5m_pct": 20,
                },
                "wallet_behavior": {"creator_sell_status": "no_creator_sell_in_observed_feed"},
            },
        }
        wallet_gate_missing = {
            "chain": "solana", "token_address": "MintMissingGate",
            "pool_age_hours": 1.0,
            "gem_grade": "STRONG_WATCH", "trade_action": "可考虑买入",
            "security_checked": True, "security_complete": True, "security_fresh": True,
            "wallet_flow": {
                "status": "observed",
                "flow_quality": {
                    "evidence_complete": True,
                    "feed_coverage_status": "provider_attested_complete",
                    "status": "BUY_SIDE_BUILDING", "unique_buyers_5m": 8,
                    "buy_sell_amount_ratio_5m": 2.0,
                    "top_buyer_token_share_5m_pct": 20,
                },
                "wallet_behavior": {"creator_sell_status": "no_creator_sell_in_observed_feed"},
            },
        }
        rejected.extend([wallet_gate_passed_but_coverage_unattested, wallet_gate_missing])
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as folder:
            env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
            report = {"generated_at": datetime.now(timezone.utc).isoformat(),
                      "decision_summary": {"top_candidates": rejected}}
            with patch.dict(os.environ, env):
                with patch("meme_researcher.telegram.urlopen") as mocked:
                    result = send_candidate_alerts(report, Path(folder) / "sent.json")
            self.assertEqual(result["status"], "no_strict_golden_candidates")
            self.assertEqual(result["rejected_non_strict_count"], 5)
            mocked.assert_not_called()

    def test_no_candidates_does_not_send(self):
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as folder:
            env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
            report = {"generated_at": datetime.now(timezone.utc).isoformat(),
                      "decision_summary": {"top_candidates": []}}
            with patch.dict(os.environ, env):
                result = send_candidate_alerts(report, Path(folder) / "sent.json")
        self.assertEqual(result["status"], "no_candidates")


    def test_test_message_sends_without_candidate_report(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"ok": true, "result": {"message_id": 2}}'
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with patch.dict(os.environ, env):
            with patch("meme_researcher.telegram.urlopen", return_value=Response()) as mocked:
                result = send_test_message()
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 1)

    def test_candidate_crossing_twelve_hour_limit_while_queued_is_not_sent(self):
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import send_candidate_alerts

        scanned_at = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)
        delivered_at = scanned_at + timedelta(minutes=2)
        candidate = _complete_wallet_evidence_candidate(
            chain="base", token_address="0xageexpires",
            gem_grade="STRONG_WATCH", trade_action="可考虑买入",
            pool_age_hours=11.99, ave_listing_age_hours=11.8,
            security_checked=True, security_complete=True, security_fresh=True,
        )
        report = {
            "generated_at": scanned_at.isoformat(),
            "decision_summary": {"top_candidates": [candidate]},
        }
        from meme_researcher.telegram import _candidate_within_recommendation_age
        self.assertTrue(_candidate_within_recommendation_age(candidate, report["generated_at"], scanned_at))
        self.assertFalse(_candidate_within_recommendation_age(candidate, report["generated_at"], delivered_at))
        clock_values = iter([scanned_at, delivered_at])
        clock_calls = []
        def frozen_clock():
            value = next(clock_values)
            clock_calls.append(value)
            return value
        from meme_researcher.telegram import _candidate_within_recommendation_age
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text") as sender, patch(
            "meme_researcher.telegram._candidate_within_recommendation_age",
            return_value=False,
        ) as age_check:
            result = send_candidate_alerts(
                report, Path(folder) / "sent.json",
                now_provider=frozen_clock,
            )
        self.assertEqual(clock_calls, [scanned_at, delivered_at])
        self.assertEqual(len(age_check.call_args_list), 1)
        self.assertEqual(age_check.call_args_list[0].args[2], delivered_at)
        self.assertEqual(result["status"], "age_limit_reached")
        sender.assert_not_called()

    def test_success_sends_and_deduplicates(self):
        from datetime import datetime, timezone
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "decision_summary": {"top_candidates": [{
                "chain": "base", "token_address": "0xabc", "token_name": "Test",
                "token_symbol": "TST", "decision": "重点观察", "liquidity_usd": 50000,
                "contract_source_verified": True, "ave_risk_score_pct": 32.0,
                "ave_risk_score_block_threshold": 70.0, "ave_risk_level": "low",
                "ave_risk_flags": [],
                "volume_24h_usd": 80000, "buys_24h": 20, "sells_24h": 10,
                "gem_score": 82, "gem_grade": "STRONG_WATCH",
                "trade_action": "可考虑买入", "pool_age_hours": 1.0, "security_checked": True,
                "security_complete": True, "security_fresh": True,
                "wallet_quality_gate": {
                    "passed": True, "evidence_complete": True,
                    "creator_wallet_known": True,
                    "creator_sell_status": "no_creator_sell_in_observed_feed",
                },
                "wallet_flow": {
                    "status": "observed",
                    "flow_quality": {
                        "evidence_complete": True,
                        "feed_coverage_status": "provider_attested_complete",
                        "status": "BUY_SIDE_BUILDING",
                        "unique_buyers_5m": 6,
                        "buy_sell_amount_ratio_5m": 1.8,
                        "top_buyer_token_share_5m_pct": 25,
                    },
                    "wallet_behavior": {
                        "creator_sell_status": "no_creator_sell_in_observed_feed",
                    },
                },
                "short_window_signal": {"window": "5分钟", "buys": 8, "sells": 2, "buyers": 6, "buy_pressure_pct": 80},
                "source_count": 2, "sources": ["DexScreener", "GeckoTerminal"],
                "reasons": ["5分钟买盘较强"], "objections": ["合约安全尚未验证"],
            }]},
        }
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"ok": true, "result": {"message_id": 1}}'
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "sent.json"
            env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
            with patch.dict(os.environ, env):
                with patch("meme_researcher.telegram.urlopen", return_value=Response()) as mocked:
                    result = send_candidate_alerts(report, state)
                self.assertEqual(result["status"], "sent")
                self.assertEqual(result["sent"], 1)
                self.assertEqual(result["messages_sent"], 2)
                self.assertTrue(state.exists())
                detail = parse_qs(mocked.call_args_list[0].args[0].data.decode())["text"][0]
                address = parse_qs(mocked.call_args_list[1].args[0].data.decode())["text"][0]
                self.assertIn("信号分：82/100", detail)
                self.assertIn("5分钟买盘较强", detail)
                self.assertIn("源码验证：已验证开源", detail)
                self.assertIn("AVE风险分数：32.0 /100", detail)
                self.assertEqual(address, "0xabc")
                second = send_candidate_alerts(report, state)
                self.assertEqual(second["status"], "already_sent")
        self.assertEqual(mocked.call_count, 2)

    def test_money_preserves_tiny_scientific_notation_prices(self):
        from meme_researcher.telegram import _money, _price, _display_count
        self.assertEqual(_money("1.23e-8"), "$0.0000000123")
        self.assertEqual(_price("1.23e-8"), "$0.0000000123")
        self.assertEqual(_price(0), "待核实")
        self.assertEqual(_display_count(7181.0), "7,181")
        self.assertEqual(_display_count(None), "获取中")

    def test_golden_message_sends_token_and_address_as_separate_messages(self):
        self.assertEqual(_money(42629), "$42.6K")
        chart, explorer = _token_links("solana", "So111111")
        self.assertIn("dexscreener.com/solana/So111111", chart)
        self.assertIn("solscan.io/token/So111111", explorer)
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"ok": true, "result": {"message_id": 9}}'
        tracker = {
            "cohort_count_24h": 1, "observed_count_24h": 1, "awaiting_followup_count_24h": 0, "updated_at": "2026-12-06T08:30:00+00:00",
            "top_10_24h": [{
                "chain": "solana", "symbol": "ZEPE", "address": "So111111",
                "first_seen_at": "2026-12-06T08:00:00+00:00", "peak_at": "2026-12-06T08:20:00+00:00", "last_seen_at": "2026-12-06T08:30:00+00:00",
                "metric": "market_cap", "initial_market_cap_usd": 42629,
                "peak_market_cap_usd": 67115, "current_market_cap_usd": 65200,
                "peak_multiple": 1.57, "current_multiple": 1.53, "drawdown_from_peak_pct": -2.7,
            }],
        }
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with patch.dict(os.environ, env):
            with patch("meme_researcher.telegram.urlopen", return_value=Response()) as mocked:
                result = send_golden_leaderboard(tracker)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["tokens_sent"], 1)
        self.assertEqual(mocked.call_count, 2)
        detail = parse_qs(mocked.call_args_list[0].args[0].data.decode())["text"][0]
        address_only = parse_qs(mocked.call_args_list[1].args[0].data.decode())["text"][0]
        self.assertIn("刚发现时市值", detail)
        self.assertIn("首次发现：2026-12-06 16:00:00", detail)
        self.assertIn("最高点时间：2026-12-06 16:20:00", detail)
        self.assertIn("最近更新：2026-12-06 16:30:00", detail)
        self.assertIn("dexscreener.com/solana/So111111", detail)
        self.assertEqual(address_only, "So111111")


    def test_golden_leaderboard_retries_only_failed_address_without_resending_detail(self):
        import json
        from meme_researcher.telegram import send_golden_leaderboard

        tracker = {"updated_at": "2026-12-06T08:30:00+00:00", "top_10_24h": [{
            "chain": "solana", "symbol": "AAA", "address": "SoRetry",
            "first_seen_at": "2026-12-06T08:00:00+00:00", "peak_at": "2026-12-06T08:20:00+00:00",
            "last_seen_at": "2026-12-06T08:30:00+00:00", "metric": "market_cap",
            "initial_market_cap_usd": 10000, "peak_market_cap_usd": 20000,
            "current_market_cap_usd": 18000, "peak_multiple": 2.0,
            "current_multiple": 1.8, "drawdown_from_peak_pct": -10,
        }]}
        calls = []
        def flaky_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            if len(calls) == 2:
                return {"status": "failed", "message": "temporary error"}
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "golden-state.json"
            with patch("meme_researcher.telegram._send_text", side_effect=flaky_send):
                first = send_golden_leaderboard(tracker, state)
            self.assertEqual(first["status"], "partial_or_failed")
            self.assertEqual(first["sent"], 1)
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertTrue(next(iter(saved["sent"].values()))["detail"])
            self.assertFalse(next(iter(saved["sent"].values()))["address"])

            with patch("meme_researcher.telegram._send_text", side_effect=flaky_send):
                second = send_golden_leaderboard(tracker, state)
            self.assertEqual(second["status"], "sent")
            self.assertEqual(second["tokens_sent"], 1)
        self.assertEqual(len(calls), 3)
        self.assertIn("观察榜", calls[0])
        self.assertIn("非买入推荐", calls[0])
        self.assertEqual(calls[2], "SoRetry")

    def test_golden_leaderboard_does_not_resend_completed_token_same_day(self):
        from meme_researcher.telegram import send_golden_leaderboard
        tracker = {"updated_at": "2026-12-06T08:30:00+00:00", "top_10_24h": [{
            "chain": "base", "symbol": "BBB", "address": "0xAlready",
            "initial_market_cap_usd": 100, "peak_market_cap_usd": 200,
            "current_market_cap_usd": 150, "peak_multiple": 2, "current_multiple": 1.5,
            "drawdown_from_peak_pct": -25,
        }]}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "golden-state.json"
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                self.assertEqual(send_golden_leaderboard(tracker, state)["status"], "sent")
                self.assertEqual(send_golden_leaderboard(tracker, state)["status"], "sent")
            self.assertEqual(mocked.call_count, 2)

class NoRecommendationDigestTests(unittest.TestCase):
    def test_sends_diagnostic_once_then_obeys_six_hour_cooldown(self):
        import json
        from meme_researcher.telegram import send_no_recommendation_digest
        report = {
            "generated_at": "2026-12-06T14:00:00+00:00",
            "analyzed_tokens": 12,
            "decision_summary": {
                "top_candidates": [],
                "diagnostics": {
                    "analyzed_count": 12, "security_checked_count": 0,
                    "security_complete_count": 0, "security_not_checked_count": 12,
                    "short_window_data_count": 8, "short_window_positive_count": 2,
                    "top_blockers": [{"reason": "未完成独立合约风险检查", "count": 12}],
                },
                "near_misses": [{
                    "chain": "solana", "token_symbol": "AAA", "gem_score": 68,
                    "liquidity_usd": 12000, "blockers": ["缺少合约安全数据"],
                    "token_address": "MintAAA",
                }],
            },
            "errors": ["AVE 未连接：缺少 AVE_API_KEY"],
        }
        calls = []
        def fake_send(token, chat_id, message):
            calls.append(message)
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "digest.json"
            with patch("meme_researcher.telegram._send_text", side_effect=fake_send):
                first = send_no_recommendation_digest(report, state)
                second = send_no_recommendation_digest(report, state)
            self.assertEqual(first["status"], "sent")
            self.assertEqual(second["status"], "cooldown")
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertIn("last_sent_at", saved)
        self.assertEqual(len(calls), 1)
        self.assertIn("未完成独立合约风险检查", calls[0])
        self.assertIn("MintAAA", calls[0])
        self.assertIn("仅雷达，不是推荐", calls[0])

    def test_digest_aggregates_per_chain_diagnostics_and_near_misses(self):
        from meme_researcher.telegram import send_no_recommendation_digest
        report = {
            "analyzed_tokens": 10,
            "decision_summary": {
                "top_candidates": [],
                "by_chain": {
                    "solana": {
                        "diagnostics": {
                            "analyzed_count": 7, "security_checked_count": 2,
                            "security_incomplete_count": 1, "security_not_checked_count": 5,
                            "short_window_data_count": 4, "short_window_positive_count": 1,
                            "top_blockers": [{"reason": "缺少安全审查", "count": 5}],
                        },
                        "near_misses": [{
                            "chain": "solana", "token_symbol": "AAA", "gem_score": 66,
                            "liquidity_usd": 12000, "blockers": ["安全字段不完整"],
                            "token_address": "MintAAA",
                        }],
                    },
                    "bsc": {
                        "diagnostics": {
                            "analyzed_count": 3, "security_checked_count": 1,
                            "security_incomplete_count": 0, "security_not_checked_count": 2,
                            "short_window_data_count": 2, "short_window_positive_count": 1,
                            "top_blockers": [{"reason": "缺少安全审查", "count": 2}],
                        },
                        "near_misses": [{
                            "chain": "bsc", "token_symbol": "BBB", "gem_score": 70,
                            "liquidity_usd": 15000, "blockers": ["池龄待核实"],
                            "token_address": "0xBBB",
                        }],
                    },
                },
            },
        }
        messages = []
        def fake_send(token, chat_id, message):
            messages.append(message)
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", side_effect=fake_send):
                result = send_no_recommendation_digest(report, Path(folder) / "digest.json")
        self.assertEqual(result["status"], "sent")
        self.assertIn("本轮分析：10 个代币", messages[0])
        self.assertIn("已检查 3｜完整 2｜未检查 7", messages[0])
        self.assertIn("缺少安全审查 ×7", messages[0])
        self.assertIn("BBB", messages[0])
        self.assertIn("0xBBB", messages[0])


    def test_digest_is_skipped_when_strong_candidates_exist(self):
        from meme_researcher.telegram import send_no_recommendation_digest
        env = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            result = send_no_recommendation_digest(
                {"decision_summary": {"top_candidates": [{"token_address": "Mint"}]}},
                Path(folder) / "digest.json",
            )
        self.assertEqual(result["status"], "not_needed")


    def test_candidate_alert_rejects_missing_or_malformed_scan_timestamp(self):
        candidate = _complete_wallet_evidence_candidate(
            chain="solana", token_address="MintFresh", gem_grade="STRONG_WATCH",
            trade_action="可考虑买入", security_checked=True,
            security_complete=True, security_fresh=True,
        )
        env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
        for report in (
            {"decision_summary": {"top_candidates": [candidate]}},
            {"generated_at": "not-a-date", "decision_summary": {"top_candidates": [candidate]}},
            {"generated_at": "2026-12-07T10:00:00", "decision_summary": {"top_candidates": [candidate]}},
        ):
            with self.subTest(report=report):
                with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
                    with patch("meme_researcher.telegram._send_text") as mocked:
                        result = send_candidate_alerts(report, Path(folder) / "sent.json")
                self.assertEqual(result["status"], "stale_data")
                mocked.assert_not_called()

    def test_candidate_alert_rejects_old_and_future_scan_timestamps(self):
        from datetime import datetime, timezone, timedelta
        candidate = _complete_wallet_evidence_candidate(
            chain="solana", token_address="MintFresh", gem_grade="STRONG_WATCH",
            trade_action="可考虑买入", security_checked=True,
            security_complete=True, security_fresh=True,
        )
        now = datetime.now(timezone.utc)
        env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
        for generated in (now - timedelta(minutes=16), now + timedelta(minutes=3)):
            report = {"generated_at": generated.isoformat(),
                      "decision_summary": {"top_candidates": [candidate]}}
            with self.subTest(generated=generated), tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
                with patch("meme_researcher.telegram._send_text") as mocked:
                    result = send_candidate_alerts(report, Path(folder) / "sent.json")
            self.assertEqual(result["status"], "stale_data")
            mocked.assert_not_called()

    def test_candidate_freshness_accepts_exact_age_and_future_skew_boundaries(self):
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import _candidate_report_is_fresh

        now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
        for age in (timedelta(seconds=900), timedelta(seconds=-120)):
            report = {"generated_at": (now - age).isoformat()}
            self.assertTrue(_candidate_report_is_fresh(report, now=now)[0], str(age))

        for age in (timedelta(seconds=900, microseconds=1),
                    timedelta(seconds=-120, microseconds=-1)):
            report = {"generated_at": (now - age).isoformat()}
            self.assertFalse(_candidate_report_is_fresh(report, now=now)[0], str(age))

    def test_candidate_alert_rechecks_freshness_before_each_candidate(self):
        import tempfile
        from pathlib import Path
        import json
        from datetime import datetime, timezone, timedelta
        from unittest.mock import patch
        from meme_researcher.telegram import send_candidate_alerts

        generated = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
        candidate = _complete_wallet_evidence_candidate(
            chain="solana", gem_grade="STRONG_WATCH",
            trade_action="可考虑买入", security_checked=True,
            security_complete=True, security_fresh=True,
        )
        report = {
            "generated_at": generated.isoformat(),
            "decision_summary": {"top_candidates": [
                {**candidate, "token_address": "MintOne"},
                {**candidate, "token_address": "MintTwo"},
            ]},
        }
        clock_values = iter((
            generated + timedelta(minutes=1),  # initial admission check
            generated + timedelta(minutes=2),  # before first candidate
            generated + timedelta(minutes=16), # before second candidate
        ))
        sent = []
        def fake_send(token, chat_id, message, parse_mode=None):
            sent.append(message)
            return {"status": "sent", "sent": 1}

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", side_effect=fake_send):
            state_path = Path(folder) / "sent.json"
            result = send_candidate_alerts(
                report, state_path,
                now_provider=lambda: next(clock_values),
            )
            state = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "stale_data")
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["messages_sent"], 2)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[1], "MintOne")
        self.assertIn("solana:MintOne", state)
        self.assertNotIn("solana:MintTwo", state)

    def test_candidate_alert_accepts_recent_timezone_aware_scan_timestamp(self):
        from datetime import datetime, timezone
        candidate = {
            "chain": "solana", "token_address": "MintFresh", "gem_grade": "STRONG_WATCH",
            "trade_action": "可考虑买入", "security_checked": True,
            "security_complete": True, "security_fresh": True,
        }
        report = {"generated_at": datetime.now(timezone.utc).isoformat(),
                  "decision_summary": {"top_candidates": [candidate]}}
        from meme_researcher.telegram import _candidate_report_is_fresh
        self.assertEqual(_candidate_report_is_fresh(report)[0], True)



    def test_followup_alert_delivery_state_is_separate_for_same_mint_pools(self):
        import json
        from meme_researcher.telegram import send_recommendation_followup_alerts

        rows = [
            {
                "chain": "solana", "token_address": "MintSharedAlerts",
                "pool_address": "PoolA", "token_symbol": "SAME",
                "security_alert_pending": True,
                "security_alert_pending_event_id": "event-pool-a",
                "security_alert_pending_reasons": ["PoolA creator sold"],
                "security_alert_pending_observed_risks": [],
            },
            {
                "chain": "solana", "token_address": "MintSharedAlerts",
                "pool_address": "PoolB", "token_symbol": "SAME",
                "security_alert_pending": True,
                "security_alert_pending_event_id": "event-pool-b",
                "security_alert_pending_reasons": ["PoolB creator sold"],
                "security_alert_pending_observed_risks": [],
            },
        ]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            path = Path(folder) / "followup.json"
            result = send_recommendation_followup_alerts({"records": rows}, path)
            state = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(result["sent"], 2)
        self.assertEqual(sender.call_count, 2)
        self.assertEqual(len(state), 2)
        self.assertTrue(any(key.endswith(":PoolA") for key in state))
        self.assertTrue(any(key.endswith(":PoolB") for key in state))


    def test_cross_source_candidate_is_alerted_without_strict_golden_grade(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintCross123",
            "token_symbol": "CROSS", "token_name": "Cross Match",
            "token_age_hours": 0.3, "pool_age_hours": 0.2,
            "tx_count_24h": 100, "holders": 100, "volume_5m_usd": 12000, "buyers_5m": 20,
            "source_count": 3, "sources": ["AVE", "DexScreener", "GeckoTerminal"],
            "ave_market_crosscheck_status": "matched_exact_token_pool",
            "gem_grade": "WATCH", "gem_score": 42, "research_score": 55,
            "liquidity_usd": 32000, "volume_24h_usd": 85000,
            "security_complete": False,
            "objections": ["LP 锁仓信息未知"],
        }
        calls = []
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text",
                  side_effect=lambda token, chat, message, parse_mode=None: calls.append(message) or {"status": "sent"}):
            result = send_cross_source_candidate_alerts([row], Path(folder) / "cross.json")
            second = send_cross_source_candidate_alerts([row], Path(folder) / "cross.json")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(second["status"], "no_new_candidates")
        self.assertEqual(len(calls), 1)
        self.assertIn("观察线索", calls[0])
        self.assertIn("AVE 已匹配到同一代币的真实交易池", calls[0])
        self.assertIn("不是买入指令", calls[0])
        self.assertIn("LP 锁仓信息未知", calls[0])

    def test_cross_source_candidate_cooldown_expires_after_48_hours(self):
        import json
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "RELISTED48H",
            "ave_source_topics": ["new"], "sources": ["AVE"],
            "token_age_hours": 1, "pool_age_hours": 1, "tx_count_24h": 100,
            "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000,
            "volume_5m_usd": 6000,
        }
        calls = []
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text",
                  side_effect=lambda token, chat, message, parse_mode=None: calls.append(message) or {"status": "sent"}):
            state_path = Path(folder) / "cross.json"
            old = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
            state_path.write_text(json.dumps({"solana:RELISTED48H": {"sent_at": old}}), encoding="utf-8")
            result = send_cross_source_candidate_alerts([row], state_path)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("专业平台首页/榜单发现", calls[0])
        self.assertIn("new", calls[0])

    def test_cross_source_candidate_does_not_repeat_within_48_hours(self):
        import json
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "COOLDOWN24H",
            "ave_source_topics": ["gainer"], "sources": ["AVE"],
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as sender:
            state_path = Path(folder) / "cross.json"
            recent = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
            state_path.write_text(json.dumps({"solana:COOLDOWN24H": {"sent_at": recent}}), encoding="utf-8")
            result = send_cross_source_candidate_alerts([row], state_path)
        self.assertEqual(result["status"], "no_new_candidates")
        self.assertEqual(result["sent"], 0)
        sender.assert_not_called()

    def test_cross_source_candidate_rejects_old_or_unmatched_single_source(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        rows = [
            {"chain": "solana", "token_address": "OLD", "token_age_hours": 13,
             "pool_age_hours": 13, "source_count": 3, "gem_grade": "WATCH"},
            {"chain": "base", "token_address": "SOLO", "token_age_hours": 0.5,
             "pool_age_hours": 0.4, "source_count": 1, "sources": ["DexScreener"],
             "gem_grade": "NO_RECOMMENDATION"},
        ]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_cross_source_candidate_alerts(rows, Path(folder) / "cross.json")
        self.assertEqual(result["status"], "no_new_candidates")
        self.assertEqual(result["eligible"], 0)
        mocked.assert_not_called()

    def test_cross_source_candidate_prioritizes_youngest_pool_before_score(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        rows = [
            {"chain": "solana", "token_address": "OLDER", "token_age_hours": 0.4, "pool_age_hours": 0.4,
             "source_count": 2, "sources": ["AVE", "DexScreener"], "tx_count_24h": 100,
             "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000, "volume_5m_usd": 12000,
             "buyers_5m": 20, "gem_score": 99},
            {"chain": "solana", "token_address": "YOUNGEST", "token_age_hours": 0.05, "pool_age_hours": 0.05,
             "source_count": 2, "sources": ["AVE", "DexScreener"], "tx_count_24h": 100,
             "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000, "volume_5m_usd": 12000,
             "buyers_5m": 20, "gem_score": 1},
            {"chain": "solana", "token_address": "MIDDLE", "token_age_hours": 0.2, "pool_age_hours": 0.2,
             "source_count": 2, "sources": ["AVE", "DexScreener"], "tx_count_24h": 100,
             "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000, "volume_5m_usd": 12000,
             "buyers_5m": 20, "gem_score": 50},
        ]
        sent = []
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text",
                  side_effect=lambda token, chat, message, parse_mode=None: sent.append(message) or {"status": "sent"}):
            result = send_cross_source_candidate_alerts(rows, Path(folder) / "state.json", limit=3)
        self.assertEqual(result["sent"], 3)
        self.assertIn("YOUNGEST", sent[0])
        self.assertIn("MIDDLE", sent[1])
        self.assertIn("OLDER", sent[2])

    def test_cross_source_candidate_prioritizes_exact_ave_match_and_caps_batch(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        rows = [
            {"chain": "solana", "token_address": f"MINT{i}", "token_age_hours": 0.5,
             "pool_age_hours": 0.5, "source_count": 2, "sources": ["AVE", "DexScreener"],
             "gem_grade": "WATCH", "gem_score": i, "tx_count_24h": 100,
             "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000,
             "volume_5m_usd": 6000}
            for i in range(12)
        ]
        rows[-1]["ave_market_crosscheck_status"] = "matched_exact_token_pool"
        calls = []
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text",
                  side_effect=lambda token, chat, message, parse_mode=None: calls.append(message) or {"status": "sent"}):
            state_path = Path(folder) / "cross.json"
            result = send_cross_source_candidate_alerts(rows, state_path, limit=10)
            second = send_cross_source_candidate_alerts(rows, state_path, limit=10)
        self.assertEqual(result["sent"], 10)
        self.assertEqual(result["eligible"], 12)
        self.assertEqual(result["deferred"], 2)
        self.assertIn("MINT11", calls[0])
        self.assertEqual(second["sent"], 2)
        self.assertEqual(second["deferred"], 0)


    def test_cross_source_candidate_allows_three_and_eleven_hours_but_rejects_over_twelve(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        rows = [
            {"chain": "solana", "token_address": "AGE3", "token_age_hours": 3, "pool_age_hours": 3, "source_count": 2, "sources": ["AVE", "DexScreener"], "tx_count_24h": 100, "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000, "volume_5m_usd": 6000},
            {"chain": "solana", "token_address": "AGE11", "token_age_hours": 11, "pool_age_hours": 11, "source_count": 2, "sources": ["AVE", "DexScreener"], "tx_count_24h": 100, "holders": 20, "liquidity_usd": 12000, "volume_24h_usd": 20000, "volume_5m_usd": 6000},
            {"chain": "solana", "token_address": "AGE13", "token_age_hours": 13, "pool_age_hours": 13, "source_count": 2, "sources": ["AVE", "DexScreener"]},
        ]
        calls = []
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}):
            with patch("meme_researcher.telegram._send_text", side_effect=lambda token, chat, message, parse_mode=None: calls.append(message) or {"status": "sent"}):
                result = send_cross_source_candidate_alerts(rows, Path(folder) / "cross.json")
        self.assertEqual(result["eligible"], 2)
        self.assertEqual(result["sent"], 2)
        self.assertTrue(any("AGE3" in message for message in calls))
        self.assertTrue(any("AGE11" in message for message in calls))
        self.assertFalse(any("AGE13" in message for message in calls))

    def test_cross_source_candidate_allows_unknown_age_for_exact_ave_or_multisource(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        rows = [
            {"chain": "solana", "token_address": "UNKNOWNAVE", "ave_market_crosscheck_status": "matched_exact_token_pool", "sources": ["AVE"]},
            {"chain": "solana", "token_address": "UNKNOWNMULTI", "source_count": 2, "sources": ["AVE", "DexScreener"]},
            {"chain": "solana", "token_address": "UNKNOWNSOLO", "source_count": 1, "sources": ["DexScreener"]},
        ]
        calls = []
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}):
            with patch("meme_researcher.telegram._send_text", side_effect=lambda token, chat, message, parse_mode=None: calls.append(message) or {"status": "sent"}):
                result = send_cross_source_candidate_alerts(rows, Path(folder) / "cross.json")
        self.assertEqual(result["eligible"], 0)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(calls, [])

if __name__ == "__main__":
    unittest.main()



class RadarActivityAlertTests(unittest.TestCase):
    def test_first_minutes_radar_uses_stronger_buy_side_threshold(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "gecko_new_pool": True, "chain": "base", "token_address": "0xearly",
            "token_symbol": "EARLY", "token_name": "Early pool",
            "pool_age_hours": 0.08, "token_age_hours": 0.08, "liquidity_usd": 12000,
            "buyers_5m": 11, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 8.5, "price_change_15m_pct": 12,
        }
        calls = []
        def fake_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            return {"status": "sent", "sent": 1}
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", side_effect=fake_send):
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "sent")
        self.assertIn("近5分钟·早期买盘", calls[0])
        self.assertIn("交易池年龄：4.8 分钟", calls[0])
        self.assertEqual(calls[1], "0xearly")

    def test_radar_requires_more_than_ten_buyers_unless_sol_buy_amount_is_at_least_five(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        base = {
            "chain": "base", "token_address": "0xthreshold", "token_symbol": "GATE",
            "pool_age_hours": 0.8, "token_age_hours": 0.8, "liquidity_usd": 12000,
            "buyers_5m": 10, "buys_5m": 12, "sells_5m": 3,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as sender:
                rejected = send_radar_activity_alerts([base], Path(folder) / "under.json")
            self.assertEqual(rejected["status"], "no_new_signal")
            sender.assert_not_called()
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                accepted = send_radar_activity_alerts([{**base, "token_address": "0xthreshold11", "buyers_5m": 11}], Path(folder) / "over.json")
            self.assertEqual(accepted["status"], "sent")
            self.assertEqual(sender.call_count, 2)

        solana_row = {
            "chain": "solana", "token_address": "MintFiveSol", "token_symbol": "FIVESOL",
            "pool_age_hours": 0.8, "token_age_hours": 0.8, "liquidity_usd": 12000,
            "wallet_flow": {"rolling_windows": {"5m": {
                "independent_buyers": 3, "buy_transactions": 4, "sell_transactions": 1,
                "buy_amount_sol": 5.0,
            }}},
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
                accepted_by_amount = send_radar_activity_alerts([solana_row], Path(folder) / "five-sol.json")
        self.assertEqual(accepted_by_amount["status"], "sent")
        self.assertEqual(sender.call_count, 2)

    def test_first_minutes_radar_rejects_weak_buy_side(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "gecko_new_pool": True, "chain": "solana", "token_address": "MintWeak",
            "token_symbol": "WEAK", "pool_age_hours": 0.0, "token_age_hours": 0.08, "token_age_hours": 0.08, "liquidity_usd": 12000,
            "buyers_5m": 4, "buys_5m": 5, "sells_5m": 4,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()


    def test_early_activity_alert_sends_detail_and_separate_contract(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "gecko_new_pool": True, "chain": "bsc", "token_address": "0xabc",
            "token_symbol": "ALM", "token_name": "Example",
            "pool_age_hours": 1.0, "token_age_hours": 1.0, "liquidity_usd": 12000, "buyers_5m": 11, "buys_5m": 2, "sells_5m": 1,
            "price_change_5m_pct": 12.5, "price_change_15m_pct": 20
        }
        calls = []
        def fake_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            return {"status": "sent", "sent": 1}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", side_effect=fake_send):
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
            self.assertEqual(result["status"], "sent")
            self.assertEqual(len(calls), 2)
            self.assertIn("新币初始买盘提醒", calls[0])
            self.assertEqual(calls[1], "0xabc")
            again = send_radar_activity_alerts([row], Path(folder) / "radar.json")
            self.assertEqual(again["status"], "no_new_signal")
            self.assertEqual(len(calls), 2)


    def test_radar_suppresses_activity_alert_after_extreme_5m_and_15m_crash(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        base = {
            "chain": "base", "token_address": "0xb0cfd5a47237772f4f72ec0e3645dd3ff8172d9c",
            "token_symbol": "XCHAT", "pool_age_hours": 17.7 / 60, "token_age_hours": 17.7 / 60, "liquidity_usd": 9900,
            "buyers_5m": 13, "buys_5m": 14, "sells_5m": 8,
            "price_change_5m_pct": -99.99, "price_change_15m_pct": -99.99,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text") as mocked:
                result = send_radar_activity_alerts([base], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_suppresses_each_observed_crash_horizon_independently(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        base = {
            "chain": "base", "token_address": "0xcrash", "token_symbol": "CRASH",
            "pool_age_hours": 0.8, "token_age_hours": 0.8, "liquidity_usd": 12000,
            "buyers_5m": 11, "buys_5m": 9, "sells_5m": 3,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        for field, value in (
            ("price_change_5m_pct", -35.0),
            ("price_change_15m_pct", -50.0),
            ("price_change_1h_pct", -60.0),
            ("price_change_24h_pct", -80.0),
        ):
            row = {**base, field: value}
            with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
                with patch("meme_researcher.telegram._send_text") as mocked:
                    result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
            self.assertEqual(result["status"], "no_new_signal", field)
            mocked.assert_not_called()

    def test_radar_does_not_mark_suppressed_crash_as_already_alerted(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        base = {
            "chain": "base", "token_address": "0xrecover-observation", "token_symbol": "REC",
            "pool_age_hours": 0.8, "token_age_hours": 0.8, "liquidity_usd": 12000,
            "buyers_5m": 11, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": -99.99,
        }
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            state = Path(folder) / "radar.json"
            with patch("meme_researcher.telegram._send_text") as mocked:
                blocked = send_radar_activity_alerts([base], state)
            self.assertEqual(blocked["status"], "no_new_signal")
            self.assertFalse(state.exists())
            healthy = {**base, "price_change_5m_pct": 4.5}
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent"}) as mocked:
                allowed = send_radar_activity_alerts([healthy], state)
            self.assertEqual(allowed["status"], "sent")
            self.assertEqual(mocked.call_count, 2)




    def test_radar_rejects_old_token_relisted_in_a_new_pool(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts
        row = {
            "chain": "ethereum", "token_address": "0xold-pei", "token_symbol": "PEI",
            "pool_age_hours": 33.2 / 60, "token_age_hours": 15 * 24 + 6,
            "liquidity_usd": 3800, "buyers_5m": 11, "buys_5m": 7, "sells_5m": 4,
            "price_change_5m_pct": 78.01, "price_change_15m_pct": 323.83,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_rejects_unknown_token_age_even_when_pool_is_young(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts
        row = {
            "chain": "base", "token_address": "0xunknown-age", "token_symbol": "UNKNOWN",
            "pool_age_hours": 0.2, "liquidity_usd": 12000,
            "buyers_5m": 11, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 8.0, "price_change_15m_pct": 12.0,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

class RadarWalletFlowFallbackTests(unittest.TestCase):
    def test_non_gecko_candidate_can_alert_from_verified_wallet_flow_windows(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "chain": "solana", "token_address": "MintFromLaunchpad",
            "token_symbol": "FLOW", "token_name": "Launchpad pool",
            "pool_age_hours": 0.8, "token_age_hours": 0.8, "liquidity_usd": 12000,
            "buyers_5m": 11, "buys_5m": 4, "sells_5m": 1,
            "wallet_flow": {"windows": {
                "5m": {"independent_buyers": 11, "buy_transactions": 4, "sell_transactions": 1},
                "15m": {"independent_buyers": 11, "buy_transactions": 8, "sell_transactions": 3},
            }},
        }
        calls = []
        def fake_send(token, chat_id, message, parse_mode=None):
            calls.append(message)
            return {"status": "sent", "sent": 1}

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", side_effect=fake_send):
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")

        self.assertEqual(result["status"], "sent")
        self.assertIn("新币初始买盘提醒", calls[0])
        self.assertIn("$FLOW", calls[0])
        self.assertEqual(calls[1], "MintFromLaunchpad")

    def test_wallet_flow_missing_sell_counts_do_not_create_positive_alert(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts

        row = {
            "chain": "base", "token_address": "0xunknown-sells",
            "pool_age_hours": 1.0, "token_age_hours": 1.0, "liquidity_usd": 12000,
            "wallet_flow": {"windows": {
                "5m": {"independent_buyers": 11, "buy_transactions": 9},
            }},
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_radar_activity_alerts([row], Path(folder) / "radar.json")

        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

class RadarDataQualityGateTests(unittest.TestCase):
    def _send(self, row):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        return result, mocked

    def _base(self):
        return {
            "chain": "base", "token_address": "0xquality", "token_symbol": "QUALITY",
            "pool_age_hours": 0.8, "token_age_hours": 0.8, "liquidity_usd": 12000,
            "buyers_5m": 11, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 3.0, "price_change_15m_pct": 5.0,
        }

    def test_radar_alerts_on_first_minute_wallet_signal_without_waiting_for_price(self):
        row = {
            "chain": "solana", "token_address": "MintFirstMinute",
            "token_symbol": "FIRST", "token_name": "First Minute",
            "pool_age_hours": 0.005, "token_age_hours": 0.005, "liquidity_usd": 12000,
            "wallet_flow": {
                "windows": {"1m": {
                    "independent_buyers": 11, "independent_sellers": 1,
                    "buy_transactions": 2, "sell_transactions": 1,
                    "buy_sell_amount_ratio": 2.0,
                    "token_amount_concentration": {"top1_share_pct": 40},
                }},
                "flow_quality": {"status": "INSUFFICIENT_EVIDENCE", "evidence_complete": False},
            },
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 2)
        message = mocked.call_args_list[0].args[2]
        self.assertIn("近1分钟", message)
        self.assertIn("成交覆盖尚未完整验证", message)

    def test_radar_rejects_non_finite_pool_age_and_liquidity(self):
        for field, value in (("pool_age_hours", float("nan")),
                             ("pool_age_hours", float("inf")),
                             ("liquidity_usd", float("nan")),
                             ("liquidity_usd", float("inf"))):
            with self.subTest(field=field, value=value):
                result, mocked = self._send({**self._base(), field: value})
                self.assertEqual(result["status"], "no_new_signal")
                mocked.assert_not_called()

    def test_rejected_early_wallet_window_cannot_fall_back_to_looser_aggregate(self):
        row = {**self._base(), "pool_age_hours": 0.08, "token_age_hours": 0.08}
        row["wallet_flow"] = {"windows": {"5m": {
            "independent_buyers": 11, "buy_transactions": 9, "sell_transactions": 3,
            "buy_sell_amount_ratio": 0.62,
        }}}
        # The row-level aggregate looks positive; the more specific verified
        # swap window is sell-dominated and must win.
        row.update({"buyers_5m": 110, "buys_5m": 30, "sells_5m": 2})
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_rejects_whale_dominated_buy_amount_concentration(self):
        row = {**self._base(), "pool_age_hours": 0.08, "token_age_hours": 0.08}
        row["wallet_flow"] = {"windows": {"5m": {
            "independent_buyers": 11, "buy_transactions": 9, "sell_transactions": 3,
            "token_amount_concentration": {"top1_share_pct": 76.0, "top3_share_pct": 94.0},
        }}}
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_rejects_materially_sell_dominated_token_flow(self):
        row = {**self._base(), "pool_age_hours": 0.08, "token_age_hours": 0.08}
        row["wallet_flow"] = {"windows": {"5m": {
            "independent_buyers": 11, "buy_transactions": 9, "sell_transactions": 3,
            "buy_sell_amount_ratio": 0.62,
        }}}
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_radar_keeps_unknown_concentration_as_unknown_not_zero(self):
        row = self._base()
        row["wallet_flow"] = {"windows": {"5m": {
            "independent_buyers": 11, "buy_transactions": 9, "sell_transactions": 3,
        }}}
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 2)

class RadarIntegratedFlowQualityTests(unittest.TestCase):
    def _send(self, row):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from meme_researcher.telegram import send_radar_activity_alerts
        env = {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "chat"}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, env):
            with patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
                result = send_radar_activity_alerts([row], Path(folder) / "radar.json")
        return result, mocked

    def _base(self):
        return {
            "chain": "base", "token_address": "0xquality-integrated", "token_symbol": "QUALITY",
            "pool_age_hours": 0.8, "token_age_hours": 0.8, "liquidity_usd": 12000,
            "buyers_5m": 11, "buys_5m": 9, "sells_5m": 3,
            "price_change_5m_pct": 3.0, "price_change_15m_pct": 5.0,
            "wallet_flow": {
                "windows": {"5m": {
                    "independent_buyers": 11, "buy_transactions": 9, "sell_transactions": 3,
                    "buy_sell_amount_ratio": 1.25,
                    "token_amount_concentration": {"top1_share_pct": 35.0, "top3_share_pct": 72.0},
                }},
                "rolling_windows": {"5m": {
                    "independent_buyers": 11, "buy_transactions": 9, "sell_transactions": 3,
                    "buy_sell_amount_ratio": 1.25,
                    "token_amount_concentration": {"top1_share_pct": 35.0, "top3_share_pct": 72.0},
                }},
            },
        }

    def test_incomplete_wallet_flow_can_still_send_early_observation_only(self):
        row = self._base()
        row["wallet_flow"]["flow_quality"] = {
            "status": "INSUFFICIENT_EVIDENCE", "evidence_complete": False,
            "top_buyer_token_share_5m_pct": None,
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 2)
        self.assertIn("卖压仍可能有遗漏", mocked.call_args_list[0].args[2])

    def test_sell_pressure_flow_quality_suppresses_activity_alert(self):
        row = self._base()
        row["wallet_flow"]["rolling_windows"]["5m"]["buy_sell_amount_ratio"] = 0.55
        row["wallet_flow"]["flow_quality"] = {
            "status": "SELL_PRESSURE", "evidence_complete": True,
            "top_buyer_token_share_5m_pct": 35.0,
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_concentrated_buy_flow_quality_suppresses_activity_alert(self):
        row = self._base()
        row["wallet_flow"]["rolling_windows"]["5m"]["token_amount_concentration"]["top1_share_pct"] = 55.0
        row["wallet_flow"]["flow_quality"] = {
            "status": "CONCENTRATED_BUYS", "evidence_complete": True,
            "top_buyer_token_share_5m_pct": 55.0,
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "no_new_signal")
        mocked.assert_not_called()

    def test_complete_balanced_buy_flow_can_still_trigger_observation_alert(self):
        row = self._base()
        row["wallet_flow"]["flow_quality"] = {
            "status": "BUY_SIDE_BUILDING", "evidence_complete": True,
            "top_buyer_token_share_5m_pct": 35.0,
        }
        result, mocked = self._send(row)
        self.assertEqual(result["status"], "sent")
        self.assertEqual(mocked.call_count, 2)


    def test_launchpad_discovery_alert_is_observation_only_and_deduplicated(self):
        from meme_researcher.telegram import send_launchpad_discovery_alerts
        row = {
            "chain": "bsc",
            "token_address": "0x6740a97e4a9e95d20bdb67f96c90dfe69dc9ffff",
            "token_name": "Asian Lives Matter",
            "token_symbol": "ALM",
            "launchpad": "four.meme",
            "launchpad_discovered": True,
            "token_age_hours": 0.1,
            "liquidity_usd": None,
            "volume_24h_usd": None,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
            state = Path(folder) / "launchpad.json"
            first = send_launchpad_discovery_alerts([row], state)
            second = send_launchpad_discovery_alerts([row], state)
        self.assertEqual(first["status"], "sent")
        self.assertEqual(first["tokens_sent"], 1)
        self.assertEqual(second["status"], "no_new_discoveries")
        self.assertEqual(mocked.call_count, 1)
        message = mocked.call_args.args[2]
        self.assertIn("先观察，不是买入推荐", message)
        self.assertIn("🟠 早期观察", message)
        self.assertIn("未知 USD", message)
        self.assertIn("一律不买", message)

    def test_launchpad_discovery_groups_same_name_contracts_without_merging_addresses(self):
        from meme_researcher.telegram import send_launchpad_discovery_alerts
        rows = [
            {
                "chain": "bsc", "token_address": f"0xduplicate{i}",
                "token_name": "Just A Revenge Dress", "token_symbol": "DRESS",
                "launchpad": "four.meme", "launchpad_discovered": True,
                "token_age_hours": 0.1, "creator_address": f"0xcreator{i}",
            }
            for i in range(3)
        ]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
            result = send_launchpad_discovery_alerts(rows, Path(folder) / "launchpad.json")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["tokens_sent"], 3)
        self.assertEqual(result["grouped_alerts"], 1)
        self.assertEqual(mocked.call_count, 1)
        message = mocked.call_args.args[2]
        self.assertIn("短时间出现 3 个同名同代号合约", message)
        self.assertIn("0xduplicate0", message)
        self.assertIn("0xduplicate1", message)
        self.assertIn("0xduplicate2", message)
        self.assertIn("谨防仿盘", message)

    def test_launchpad_discovery_alert_rejects_unknown_or_old_token_age(self):
        from meme_researcher.telegram import send_launchpad_discovery_alerts
        rows = [
            {"chain": "bsc", "token_address": "0xunknown", "launchpad_discovered": True, "token_age_hours": None},
            {"chain": "bsc", "token_address": "0xold", "launchpad_discovered": True, "token_age_hours": 3.0},
        ]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text") as mocked:
            result = send_launchpad_discovery_alerts(rows, Path(folder) / "launchpad.json")
        self.assertEqual(result["status"], "no_new_discoveries")
        mocked.assert_not_called()


    def test_launchpad_discovery_alert_derives_age_from_launchpad_created_at(self):
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import send_launchpad_discovery_alerts
        created = (datetime.now(timezone.utc) - timedelta(minutes=7)).isoformat()
        row = {
            "chain": "bsc",
            "token_address": "0x6740a97e4a9e95d20bdb67f96c90dfe69dc9ffff",
            "token_name": "ALM",
            "token_symbol": "ALM",
            "launchpad": "four.meme",
            "launchpad_discovered": True,
            "launchpad_created_at": created,
            "liquidity_usd": None,
            "volume_24h_usd": None,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as mocked:
            result = send_launchpad_discovery_alerts([row], Path(folder) / "launchpad.json")
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["tokens_sent"], 1)
        self.assertIn("发行约7分钟前", mocked.call_args.args[2])




class XPublicSignalAlertTests(unittest.TestCase):
    def test_public_signal_alert_is_plain_language_deduplicated_and_observation_only(self):
        from datetime import datetime, timezone, timedelta
        from meme_researcher.telegram import send_x_public_signal_alerts

        row = {
            "chain": "base",
            "token_address": "0x1111111111111111111111111111111111111111",
            "token_name": "Moon Launch",
            "token_symbol": "MOON",
            "x_public_signal_posts": [{
                "handle": "base",
                "source_group": "ecosystem_official",
                "source_role": "Base 生态官方账号",
                "signal_kind": "new_launch",
                "match_method": "unique_cashtag_plus_explicit_language",
                "match_confidence": "medium_cashtag_match",
                "published_at": (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
                "url": "https://x.com/base/status/123",
                "text_excerpt": "$MOON is a new token launch",
            }],
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            state = Path(folder) / "x-public-alerts.json"
            first = send_x_public_signal_alerts([row], state)
            second = send_x_public_signal_alerts([row], state)

        self.assertEqual(first["status"], "sent")
        self.assertEqual(first["signals_sent"], 1)
        self.assertEqual(second["status"], "no_new_signals")
        self.assertEqual(sender.call_count, 1)
        message = sender.call_args.args[2]
        self.assertIn("官方/公众人物动态雷达", message)
        self.assertIn("$MOON", message)
        self.assertIn("仅观察，不是买入推荐", message)
        self.assertIn("中等可信度", message)
        self.assertIn("不等于 X 实时认证", message)
        self.assertIn("仍须通过原有合约安全、流动性和真实买盘门槛", message)

    def test_public_signal_alert_ignores_plain_contract_mentions(self):
        from datetime import datetime, timezone
        from meme_researcher.telegram import send_x_public_signal_alerts

        row = {
            "chain": "solana", "token_address": "MintPlainMention",
            "x_public_signal_posts": [{
                "handle": "observer", "signal_kind": "contract_mention",
                "published_at": datetime.now(timezone.utc).isoformat(),
                "url": "https://x.com/observer/status/mention",
            }],
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text") as sender:
            result = send_x_public_signal_alerts([row], Path(folder) / "state.json")
        self.assertEqual(result["status"], "no_new_signals")
        sender.assert_not_called()


class EarlyAnomalyObservationTests(unittest.TestCase):
    def test_briefed_like_early_burst_with_unknown_liquidity_is_deferred_not_pushed(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana",
            "token_address": "9h3RGJuV4reMdpWmohhR3A2voNhCJjcQc6Qi9sTUpump",
            "token_name": "briefed", "token_symbol": "BRIEFED",
            "pool_age_hours": 37 / 60,
            "ave_listing_age_hours": 37 / 60,
            "holders": 2547,
            "volume_24h_usd": 2_177_200,
            "volume_5m_usd": None,
            "liquidity_usd": None,
            "sources": ["AVE"],
            "ave_source_topics": ["new"],
            "gem_grade": "NO_RECOMMENDATION",
            "trade_action": "不买",
            "research_score": 0,
            "rugcheck_lp_locked_pct": None,
            "security_checked": False,
            "security_complete": False,
            "objections": ["LP Locked 未知", "合约安全数据未知"],
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            result = send_cross_source_candidate_alerts([row], Path(folder) / "state.json")
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["eligible"], 0)
        sender.assert_not_called()


class CrossSourceActivityLaneRegressionTests(unittest.TestCase):
    def test_observation_lane_accepts_five_minute_volume_above_five_thousand(self):
        from meme_researcher.telegram import _homepage_activity_gate
        row = {
            "tx_count_24h": 80, "holders": 25, "liquidity_usd": 12000,
            "volume_24h_usd": 30000, "volume_5m_usd": 8000,
        }
        self.assertIsNone(_homepage_activity_gate(row, 2.0))

    def test_observation_lane_rejects_no_activity_signal(self):
        from meme_researcher.telegram import _homepage_activity_gate
        row = {
            "tx_count_24h": 80, "holders": 25, "liquidity_usd": 12000,
            "volume_24h_usd": 30000, "volume_5m_usd": 0,
        }
        self.assertIn("缺少活跃证据", _homepage_activity_gate(row, 2.0))

    def test_early_lane_defers_when_five_minute_volume_is_unknown(self):
        from meme_researcher.telegram import _homepage_activity_gate
        row = {
            "tx_count_24h": 80, "holders": 25, "liquidity_usd": 12000,
            "volume_24h_usd": 30000, "volume_5m_usd": None, "buyers_5m": 25,
        }
        self.assertIn("缺失", _homepage_activity_gate(row, 0.2))

    def test_early_launch_uses_verified_five_minute_activity_without_24h_history(self):
        from meme_researcher.telegram import _homepage_activity_gate
        row = {
            "holders": 25, "liquidity_usd": 12000,
            "volume_5m_usd": 12000, "buyers_5m": 20,
        }
        self.assertIsNone(_homepage_activity_gate(row, 0.2))

    def test_early_launch_still_rejects_a_known_zero_transaction_counter(self):
        from meme_researcher.telegram import _homepage_activity_gate
        row = {
            "tx_count_24h": 0, "holders": 25, "liquidity_usd": 12000,
            "volume_5m_usd": 12000, "buyers_5m": 20,
        }
        self.assertIn("交易笔数为0", _homepage_activity_gate(row, 0.2))

    def test_gmgn_real_field_names_are_normalized_for_observation_gate(self):
        from meme_researcher.telegram import _homepage_activity_gate
        row = {
            "tx_count_24h": 80, "gmgn_holder_count": 25, "gmgn_liquidity": 12000,
            "gmgn_volume_5m": 8000,
        }
        self.assertIsNone(_homepage_activity_gate(row, 2.0))

    def test_wallet_flow_five_minute_buyers_are_used_for_early_gate(self):
        from meme_researcher.telegram import _homepage_activity_gate
        row = {
            "tx_count_24h": 80, "holders": 25, "liquidity_usd": 12000,
            "volume_24h_usd": 30000, "volume_5m_usd": 12000,
            "wallet_flow": {"windows": {"5m": {"independent_buyers": 18}}},
        }
        self.assertIsNone(_homepage_activity_gate(row, 0.2))

    def test_fresh_cross_source_candidate_with_unknown_activity_is_deferred_not_sent(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintFreshUnknownActivity",
            "token_symbol": "EARLY", "token_name": "Early Candidate",
            "ave_source_topics": ["new"], "sources": ["AVE", "DexScreener"],
            "source_count": 2, "token_age_hours": 0.1, "pool_age_hours": 0.1,
            "price_usd": 0.000001, "liquidity_usd": 12000,
            # Holder count and verified 5m flow are intentionally unknown.
            "security_complete": False, "security_checked": False,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as sender:
            state_path = Path(folder) / "state.json"
            result = send_cross_source_candidate_alerts([row], state_path)
            state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["eligible"], 0)
        self.assertEqual(result["pending"], 1)
        self.assertEqual(state["pending:solana:MintFreshUnknownActivity"]["status"], "pending")
        sender.assert_not_called()

    def test_unknown_age_waits_three_scans_then_becomes_stale_unknown(self):
        import json
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "solana", "token_address": "MintAgeUnknown",
            "ave_market_crosscheck_status": "matched_exact_token_pool",
            "sources": ["AVE"], "tx_count_24h": 80, "holders": 25,
            "liquidity_usd": 12000, "volume_24h_usd": 30000,
            "volume_5m_usd": 8000,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text") as sender:
            state_path = Path(folder) / "state.json"
            first = send_cross_source_candidate_alerts([row], state_path)
            second = send_cross_source_candidate_alerts([row], state_path)
            third = send_cross_source_candidate_alerts([row], state_path)
            fourth = send_cross_source_candidate_alerts([row], state_path)
            state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(first["pending"], 1)
        self.assertEqual(second["pending"], 1)
        self.assertEqual(third["stale_unknown"], 1)
        self.assertEqual(fourth["stale_unknown"], 1)
        self.assertEqual(state["pending:solana:MintAgeUnknown"]["status"], "stale_unknown")
        self.assertEqual(state["pending:solana:MintAgeUnknown"]["attempts"], 3)
        sender.assert_not_called()

    def test_same_token_can_move_from_early_burst_to_observation_lane(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            state_path = Path(folder) / "state.json"
            early = {
                "chain": "solana", "token_address": "MintStageChange",
                "ave_source_topics": ["new"], "token_age_hours": 0.2,
                "pool_age_hours": 0.2, "tx_count_24h": 80, "holders": 25,
                "liquidity_usd": 12000, "volume_24h_usd": 30000,
                "volume_5m_usd": 12000, "buyers_5m": 20,
            }
            observation = dict(early, token_age_hours=1.0, pool_age_hours=1.0, volume_5m_usd=8000)
            first = send_cross_source_candidate_alerts([early], state_path)
            second = send_cross_source_candidate_alerts([observation], state_path)
        self.assertEqual(first["sent"], 1)
        self.assertEqual(second["sent"], 1)
        self.assertEqual(sender.call_count, 2)


class VerifiedPoolAgeAlertRegressionTests(unittest.TestCase):
    def test_token_age_alone_can_surface_as_observation_but_not_verified_pool_age(self):
        import json
        from meme_researcher.telegram import send_cross_source_candidate_alerts

        row = {
            "chain": "solana",
            "token_address": "MintTokenAgeOnly",
            "token_symbol": "AGEONLY",
            "token_name": "Token Age Only",
            "sources": ["Binance Web3", "DexScreener"],
            "source_count": 2,
            "binance_web3_boards": ["meme_rush_new"],
            "token_age_hours": 0.01,
            # Deliberately no pool_age_hours: token creation/listing time
            # must not be presented as verified liquidity-pool age.
            "holders": 25,
            "liquidity_usd": 30000,
            "volume_5m_usd": 15000,
            "buyers_5m": 20,
            "tx_count_24h": 80,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={"status": "sent", "sent": 1}) as sender:
            state_path = Path(folder) / "state.json"
            result = send_cross_source_candidate_alerts([row], state_path)
            state = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["eligible"], 0)
        sender.assert_not_called()

class TelegramMultiDestinationDeliveryTests(unittest.TestCase):
    def test_each_channel_has_independent_delivery_and_retry_state(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts

        row = {
            "chain": "solana",
            "token_address": "MintMultiChannelRetry",
            "token_symbol": "MULTI",
            "sources": ["Binance Web3", "DexScreener"],
            "source_count": 2,
            "binance_web3_boards": ["meme_rush_new"],
            "token_age_hours": 0.1,
            "pool_age_hours": 0.1,
            "holders": 25,
            "liquidity_usd": 30000,
            "volume_5m_usd": 15000,
            "buyers_5m": 20,
            "tx_count_24h": 80,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "main-chat",
            "TELEGRAM_CHAT_IDS": "main-chat,observation-chat",
        }), patch("meme_researcher.telegram._send_text", side_effect=[
            {"status": "sent", "sent": 1},
            {"status": "error"},
            {"status": "sent", "sent": 1},
        ]) as sender:
            state_path = Path(folder) / "multi-chat-state.json"
            first = send_cross_source_candidate_alerts([row], state_path)
            second = send_cross_source_candidate_alerts([row], state_path)

        self.assertEqual(first["sent"], 1)
        self.assertEqual(second["sent"], 1)
        self.assertEqual(
            [call.args[1] for call in sender.call_args_list],
            ["main-chat", "observation-chat", "observation-chat"],
        )



class CrossSourceVerifiedMarketGateTests(unittest.TestCase):
    def test_homepage_listing_without_real_pool_is_not_delivery_eligible(self):
        from meme_researcher.telegram import _homepage_verified_market_reason
        row = {
            "token_age_hours": 0.01,
            "binance_web3_trending": True,
            "liquidity_usd": 12000,
            "price_usd": 0.000001,
        }
        self.assertIn("未确认真实DEX交易池", _homepage_verified_market_reason(row))

    def test_real_pool_with_unknown_liquidity_is_deferred(self):
        from meme_researcher.telegram import _homepage_verified_market_reason
        row = {"pool_age_hours": 0.02, "liquidity_usd": None}
        self.assertIn("流动性未知", _homepage_verified_market_reason(row))

    def test_real_pool_with_verified_liquidity_passes_market_gate(self):
        from meme_researcher.telegram import _homepage_verified_market_reason
        row = {"pool_age_hours": 0.02, "liquidity_usd": 2500}
        self.assertIsNone(_homepage_verified_market_reason(row))

    def test_homepage_only_candidate_is_not_sent_to_telegram(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts
        row = {
            "chain": "bsc",
            "token_address": "0xhomepage-only-no-pair",
            "token_age_hours": 0.01,
            "binance_web3_trending": True,
            "binance_web3_boards": ["Meme Rush"],
            "source_count": 1,
            "sources": ["Binance Web3"],
            "holders": 50,
            "tx_count_24h": 30,
            "volume_5m_usd": 12000,
            "liquidity_usd": None,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_CHAT_ID": "123"
        }), patch("meme_researcher.telegram._send_text") as sender:
            result = send_cross_source_candidate_alerts([row], Path(folder) / "cross.json")
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["eligible"], 0)
        sender.assert_not_called()


class CrossSourceTelegramAuditRegressionTests(unittest.TestCase):
    def test_sent_event_returns_message_id_and_token_identity(self):
        from meme_researcher.telegram import send_cross_source_candidate_alerts

        row = {
            "chain": "solana",
            "token_address": "MintAuditEvent",
            "token_symbol": "AUDIT",
            "token_name": "Audit Token",
            "sources": ["Binance Web3", "DexScreener"],
            "source_count": 2,
            "binance_web3_boards": ["meme_rush_new"],
            "token_age_hours": 0.1,
            "pool_age_hours": 0.1,
            "holders": 25,
            "liquidity_usd": 30000,
            "volume_5m_usd": 15000,
            "buyers_5m": 20,
            "tx_count_24h": 80,
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "token", "TELEGRAM_CHAT_ID": "chat"
        }), patch("meme_researcher.telegram._send_text", return_value={
            "status": "sent", "sent": 1, "message_id": 12345
        }):
            result = send_cross_source_candidate_alerts(
                [row], Path(folder) / "cross-source.json"
            )

        self.assertEqual(result["sent"], 1)
        self.assertEqual(len(result["sent_events"]), 1)
        self.assertEqual(result["sent_events"][0]["message_id"], 12345)
        self.assertEqual(result["sent_events"][0]["token_address"], "MintAuditEvent")
        self.assertEqual(result["sent_events"][0]["delivery_status"], "sent")
