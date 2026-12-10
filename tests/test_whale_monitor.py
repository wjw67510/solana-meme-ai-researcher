import tempfile
import unittest
from pathlib import Path

from meme_researcher.recommendation_tracker import update_recommendation_tracker
from meme_researcher.whale_monitor import evaluate_whale_sell_pressure, holder_snapshot_is_fresh


class WhaleSellMonitorTests(unittest.TestCase):
    def setUp(self):
        self.holders = [
            {"address": f"Wallet{i}", "percent": 5.0 - i * 0.1}
            for i in range(10)
        ]

    def test_top_three_holder_sell_triggers_alert_only_above_liquidity_threshold(self):
        trades = [{
            "side": "sell", "wallet_address": "Wallet0",
            "volume_usd": 2500, "tx_hash": "tx-1",
        }]
        result = evaluate_whale_sell_pressure(
            trades, self.holders, chain="solana", liquidity_usd=100000,
            feed_complete=True, holder_snapshot_complete=True,
        )
        self.assertTrue(result["alert"])
        self.assertEqual(result["matched_seller_count"], 1)
        self.assertTrue(any("前3大持有人" in reason for reason in result["reasons"]))

    def test_two_top_ten_holders_selling_triggers_combined_alert(self):
        trades = [
            {"side": "sell", "wallet_address": "Wallet4", "volume_usd": 1600, "tx_hash": "tx-1"},
            {"side": "sell", "wallet_address": "Wallet5", "volume_usd": 1600, "tx_hash": "tx-2"},
        ]
        result = evaluate_whale_sell_pressure(
            trades, self.holders, chain="solana", liquidity_usd=100000,
            feed_complete=True, holder_snapshot_complete=True,
        )
        self.assertTrue(result["alert"])
        self.assertEqual(result["matched_seller_count"], 2)

    def test_unattested_trade_feed_never_creates_alert(self):
        trades = [{
            "side": "sell", "wallet_address": "Wallet0",
            "volume_usd": 100000, "tx_hash": "tx-1",
        }]
        result = evaluate_whale_sell_pressure(
            trades, self.holders, chain="solana", liquidity_usd=100000,
            feed_complete=False, holder_snapshot_complete=True,
        )
        self.assertFalse(result["alert"])
        self.assertEqual(result["status"], "unattested_or_incomplete")

    def test_unrelated_wallet_and_buy_trades_are_ignored(self):
        trades = [
            {"side": "sell", "wallet_address": "Unknown", "volume_usd": 100000, "tx_hash": "tx-1"},
            {"side": "buy", "wallet_address": "Wallet0", "volume_usd": 100000, "tx_hash": "tx-2"},
        ]
        result = evaluate_whale_sell_pressure(
            trades, self.holders, chain="solana", liquidity_usd=100000,
            feed_complete=True, holder_snapshot_complete=True,
        )
        self.assertFalse(result["alert"])
        self.assertEqual(result["matched_seller_count"], 0)

    def test_evm_wallet_matching_is_case_insensitive_and_deduplicates_transactions(self):
        holders = [
            {"address": f"0x{i:040x}", "percent": 5.0 - i * 0.1}
            for i in range(10)
        ]
        trades = [
            {"side": "sell", "wallet_address": "0x" + "0"*39 + "0", "volume_usd": 1400, "tx_hash": "same"},
            {"side": "sell", "wallet_address": "0X" + "0"*39 + "0", "volume_usd": 1400, "tx_hash": "same"},
        ]
        result = evaluate_whale_sell_pressure(
            trades, holders, chain="base", liquidity_usd=50000,
            feed_complete=True, holder_snapshot_complete=True,
        )
        self.assertEqual(result["sell_volume_usd"], 1400)

    def test_verified_whale_sell_reason_enters_durable_recommendation_alert_queue(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintTracked",
                "price_usd": 0.01, "liquidity_usd": 100000,
            }], observed_at="2026-12-08T00:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "solana", "token_address": "MintTracked",
                "price_usd": 0.02, "liquidity_usd": 100000,
                "ave_whale_sell_alert_reasons": ["前3大持有人出现链上卖出，已识别卖出额约$2,500"],
            }], [], observed_at="2026-12-08T00:05:00+00:00")
            row = result["records"][0]
            self.assertTrue(row["security_alert_pending"])
            self.assertTrue(any("前3大持有人出现链上卖出" in reason for reason in row["security_alert_pending_reasons"]))

    def test_holder_snapshot_freshness_rejects_stale_missing_and_future_data(self):
        now = 1796860800
        self.assertTrue(holder_snapshot_is_fresh("2026-12-09T23:55:00+00:00", now))
        self.assertFalse(holder_snapshot_is_fresh("2026-12-09T23:40:00+00:00", now))
        self.assertFalse(holder_snapshot_is_fresh(None, now))
        self.assertFalse(holder_snapshot_is_fresh("not-a-date", now))
        self.assertFalse(holder_snapshot_is_fresh("2026-12-10T01:00:00+00:00", now))

    def test_creator_sell_requires_complete_feed_and_exact_wallet_match(self):
        from meme_researcher.whale_monitor import evaluate_creator_sell
        trades = [
            {"side": "sell", "wallet_address": "0x" + "a" * 40, "volume_usd": 1200, "tx_hash": "tx-a"},
            {"side": "sell", "wallet_address": "0X" + "A" * 40, "volume_usd": 1200, "tx_hash": "tx-a"},
            {"side": "buy", "wallet_address": "0x" + "a" * 40, "volume_usd": 900, "tx_hash": "tx-b"},
            {"side": "sell", "wallet_address": "0x" + "b" * 40, "volume_usd": 5000, "tx_hash": "tx-c"},
        ]
        result = evaluate_creator_sell(
            trades, "0x" + "A" * 40, chain="base", feed_complete=True,
        )
        self.assertTrue(result["alert"])
        self.assertEqual(result["sell_transactions"], 1)
        self.assertEqual(result["sell_volume_usd"], 1200)
        incomplete = evaluate_creator_sell(
            trades, "0x" + "a" * 40, chain="base", feed_complete=False,
        )
        self.assertFalse(incomplete["alert"])
        unknown = evaluate_creator_sell(
            trades, None, chain="base", feed_complete=True,
        )
        self.assertEqual(unknown["status"], "creator_wallet_unknown")

    def test_material_top_holder_sell_is_detected_on_small_launch_pool(self):
        trades = [{
            "side": "sell", "wallet_address": "Wallet0",
            "volume_usd": 250, "tx_hash": "small-pool-sell",
        }]
        result = evaluate_whale_sell_pressure(
            trades, self.holders, chain="solana", liquidity_usd=5000,
            feed_complete=True, holder_snapshot_complete=True,
        )
        self.assertTrue(result["alert"])
        self.assertTrue(any("前3大持有人" in reason for reason in result["reasons"]))
