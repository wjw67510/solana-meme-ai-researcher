import unittest

from meme_researcher.market_action_monitor import (
    evaluate_emergency_exit,
    evaluate_large_buy_burst,
    evaluate_liquidity_defense,
)


class MarketActionMonitorTests(unittest.TestCase):
    def test_new_wallet_crosses_ten_sol_rolling_minute_threshold(self):
        trades = [
            {"side": "buy", "wallet_address": "brand-new-wallet", "signature": f"sig-{i}",
             "timestamp": 950 + i * 2, "native_amount_sol": 2.1, "volume_usd": 420}
            for i in range(5)
        ]
        result = evaluate_large_buy_burst(trades, pool_created_at=900, now=1000)
        self.assertTrue(result["alert"])
        self.assertEqual(result["alert_type"], "暴力建仓观察")
        self.assertEqual(result["qualifying_wallets"], ["brand-new-wallet"])
        self.assertFalse(result["wallet_history_required"])
        self.assertAlmostEqual(result["rolling_buy_sol"], 10.5)

    def test_ten_early_large_buys_are_deduped_by_signature(self):
        trades = []
        for i in range(10):
            trades.append({
                "side": "buy", "wallet_address": f"wallet-{i % 2}",
                "signature": f"sig-{i}", "timestamp": 910 + i,
                "native_amount_sol": 2.2,
            })
        # Duplicate provider rows for the same transaction do not make an 11th buy.
        trades.append({**trades[0], "native_amount_sol": 2.4})
        result = evaluate_large_buy_burst(trades, pool_created_at=900, now=1000)
        self.assertTrue(result["early_burst_triggered"])
        self.assertEqual(result["early_large_buy_transactions"], 10)
        self.assertEqual(result["early_large_buy_wallets"], 2)

    def test_one_split_transaction_is_not_ten_independent_buys(self):
        trades = [
            {"side": "buy", "wallet_address": "wallet-a", "signature": "same-signature",
             "timestamp": 910, "native_amount_sol": 2.1}
            for _ in range(10)
        ]
        result = evaluate_large_buy_burst(trades, pool_created_at=900, now=1000)
        self.assertFalse(result["alert"])
        self.assertEqual(result["early_large_buy_transactions"], 1)

    def test_cvd_reports_net_native_flow(self):
        trades = [
            {"side": "buy", "wallet_address": "a", "signature": "b1", "timestamp": 990, "native_amount_sol": 12},
            {"side": "sell", "wallet_address": "b", "signature": "s1", "timestamp": 991, "native_amount_sol": 3},
        ]
        result = evaluate_large_buy_burst(trades, pool_created_at=900, now=1000)
        self.assertEqual(result["rolling_cvd_sol"], 9)

    def test_liquidity_defense_requires_drop_recovery_and_reserve_or_lp_proof(self):
        prices = [
            {"timestamp": 100, "price_usd": 1.0},
            {"timestamp": 120, "price_usd": 0.78},
            {"timestamp": 150, "price_usd": 0.92},
        ]
        reserves = [
            {"timestamp": 100, "token_reserve": 1_000_000, "quote_reserve": 100},
            {"timestamp": 150, "token_reserve": 1_100_000, "quote_reserve": 110},
        ]
        result = evaluate_liquidity_defense(prices, reserves)
        self.assertTrue(result["alert"])
        self.assertEqual(result["alert_type"], "强庄护盘观察")

    def test_price_drop_and_usd_reserve_value_without_both_sided_growth_is_not_defense(self):
        prices = [
            {"timestamp": 100, "price_usd": 1.0},
            {"timestamp": 120, "price_usd": 0.78},
            {"timestamp": 150, "price_usd": 0.92},
        ]
        reserves = [
            {"timestamp": 100, "token_reserve": 1_000_000, "quote_reserve": 100},
            {"timestamp": 150, "token_reserve": 1_020_000, "quote_reserve": 99},
        ]
        result = evaluate_liquidity_defense(prices, reserves)
        self.assertFalse(result["alert"])
        self.assertEqual(result["status"], "drawdown_without_confirmed_defense")

    def test_confirmed_lp_add_can_support_defense_label(self):
        prices = [
            {"timestamp": 100, "price_usd": 1.0},
            {"timestamp": 120, "price_usd": 0.78},
            {"timestamp": 150, "price_usd": 0.92},
        ]
        reserves = [
            {"timestamp": 100, "token_reserve": 1_000_000, "quote_reserve": 100},
            {"timestamp": 150, "token_reserve": 1_000_000, "quote_reserve": 100},
        ]
        result = evaluate_liquidity_defense(prices, reserves, lp_add_confirmed=True)
        self.assertTrue(result["alert"])
        self.assertTrue(result["lp_add_confirmed"])

    def test_emergency_exit_detects_thirty_percent_native_reserve_drop_in_ten_seconds(self):
        result = evaluate_emergency_exit([
            {"timestamp": 100, "native_reserve_sol": 100},
            {"timestamp": 109, "native_reserve_sol": 69},
        ])
        self.assertTrue(result["alert"])
        self.assertEqual(result["alert_type"], "紧急逃顶")
        self.assertEqual(result["reserve_drop_pct"], 31)

    def test_emergency_exit_matches_material_top_holder_sell(self):
        result = evaluate_emergency_exit(
            [{"timestamp": 100, "native_reserve_sol": 100}],
            top_holder_sells=[{
                "wallet_address": "top-wallet", "signature": "sell-signature",
                "sold_pct_of_holding": 12, "native_amount_sol": 4,
            }],
        )
        self.assertTrue(result["alert"])
        self.assertEqual(result["top_holder_sell_evidence"][0]["wallet"], "top-wallet")

    def test_unknown_reserve_history_does_not_claim_clear_or_emergency(self):
        result = evaluate_emergency_exit([])
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(result["alert"])


if __name__ == "__main__":
    unittest.main()
