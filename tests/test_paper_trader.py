import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.paper_trader import apply_paper_trades, attach_paper_trades_to_candidates


def ready_candidate():
    return {
        "chain": "solana",
        "token_address": "MintPaper",
        "token_symbol": "PAPER",
        "price_usd": 0.001,
        "liquidity_usd": 50000,
        "buyer_decision": "BUY_READY",
        "trade_action": "可考虑买入",
        "gem_grade": "STRONG_WATCH",
        "security_checked": True,
        "security_complete": True,
        "security_fresh": True,
        "wallet_quality_gate": {
            "passed": True, "evidence_complete": True, "creator_wallet_known": True,
        },
        "wallet_flow": {
            "flow_quality": {"evidence_complete": True},
            "wallet_behavior": {},
        },
    }


class PaperTraderTests(unittest.TestCase):
    def test_only_strict_buy_ready_candidate_opens_virtual_100_to_1000_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper",
                "token_symbol": "PAPER", "current_price_usd": 0.001,
                "current_liquidity_usd": 50000, "recommendation_revoked": False,
            }]}), encoding="utf-8")
            result = apply_paper_trades(
                path, [ready_candidate()], "2026-12-10T00:00:00+00:00"
            )
            trade = result["records"][0]["paper_trade"]
            self.assertEqual(result["mode"], "SIMULATION_ONLY")
            self.assertEqual(trade["status"], "OPEN")
            self.assertEqual(trade["capital_usd"], 100)
            self.assertEqual(trade["profit_target_usd"], 1000)
            self.assertEqual(trade["target_equity_usd"], 1100)
            self.assertGreater(trade["target_price_usd"], 0.001 * 11)
            self.assertEqual(trade["max_planned_loss_usd"], 20)
            self.assertEqual(result["opened_count"], 1)

    def test_watch_or_incomplete_candidate_never_opens_simulated_position(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper",
                "current_price_usd": 0.001, "current_liquidity_usd": 50000,
            }]}), encoding="utf-8")
            candidate = ready_candidate()
            candidate["buyer_decision"] = "WAIT"
            result = apply_paper_trades(path, [candidate])
            self.assertNotIn("paper_trade", result["records"][0])
            self.assertEqual(result["opened_count"], 0)

    def test_target_price_closes_virtual_position_and_records_net_profit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper",
                "token_symbol": "PAPER", "current_price_usd": 0.001,
                "current_liquidity_usd": 50000, "recommendation_revoked": False,
            }]}), encoding="utf-8")
            first = apply_paper_trades(path, [ready_candidate()])
            trade = first["records"][0]["paper_trade"]
            state = json.loads(path.read_text(encoding="utf-8"))
            state["recommendations"][0]["current_price_usd"] = trade["target_price_usd"] * 1.01
            state["recommendations"][0]["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            second = apply_paper_trades(path, [], "2026-12-10T00:05:00+00:00")
            closed = second["records"][0]["paper_trade"]
            self.assertEqual(closed["status"], "CLOSED")
            self.assertEqual(closed["exit_reason"], "达到目标利润")
            self.assertGreaterEqual(closed["realized_pnl_usd"], 1000)

    def test_stale_price_cannot_trigger_target_or_fake_virtual_profit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper",
                "token_symbol": "PAPER", "current_price_usd": 0.001,
                "current_liquidity_usd": 50000, "recommendation_revoked": False,
            }]}), encoding="utf-8")
            first = apply_paper_trades(path, [ready_candidate()])
            trade = first["records"][0]["paper_trade"]
            prior_pnl = trade["unrealized_pnl_usd"]
            state = json.loads(path.read_text(encoding="utf-8"))
            state["recommendations"][0]["current_price_usd"] = trade["target_price_usd"] * 2
            state["recommendations"][0]["price_checked_this_run"] = False
            path.write_text(json.dumps(state), encoding="utf-8")
            result = apply_paper_trades(path, [], "2026-12-10T00:05:00+00:00")
            row = result["records"][0]
            self.assertEqual(row["paper_trade"]["status"], "OPEN")
            self.assertEqual(row["paper_trade"]["unrealized_pnl_usd"], prior_pnl)

    def test_security_alert_forces_virtual_risk_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper",
                "token_symbol": "PAPER", "current_price_usd": 0.001,
                "current_liquidity_usd": 50000, "recommendation_revoked": False,
            }]}), encoding="utf-8")
            apply_paper_trades(path, [ready_candidate()])
            state = json.loads(path.read_text(encoding="utf-8"))
            state["recommendations"][0]["security_alert_pending"] = True
            state["recommendations"][0]["current_price_usd"] = 0.0009
            state["recommendations"][0]["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            result = apply_paper_trades(path, [], "2026-12-10T00:05:00+00:00")
            trade = result["records"][0]["paper_trade"]
            self.assertEqual(trade["status"], "CLOSED")
            self.assertEqual(trade["exit_reason"], "合约/安全风险警报")
            self.assertIsNotNone(trade["realized_pnl_usd"])

    def test_pending_risk_exit_waits_for_price_then_closes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper",
                "token_symbol": "PAPER", "current_price_usd": 0.001,
                "current_liquidity_usd": 50000, "recommendation_revoked": False,
            }]}), encoding="utf-8")
            apply_paper_trades(path, [ready_candidate()])
            state = json.loads(path.read_text(encoding="utf-8"))
            row = state["recommendations"][0]
            row["security_alert_pending"] = True
            row["current_price_usd"] = None
            path.write_text(json.dumps(state), encoding="utf-8")
            pending = apply_paper_trades(path, [], "2026-12-10T00:05:00+00:00")
            self.assertEqual(pending["records"][0]["paper_trade"]["status"], "RISK_EXIT_PENDING")
            state = json.loads(path.read_text(encoding="utf-8"))
            state["recommendations"][0]["current_price_usd"] = 0.0008
            state["recommendations"][0]["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            closed = apply_paper_trades(path, [], "2026-12-10T00:10:00+00:00")
            self.assertEqual(closed["records"][0]["paper_trade"]["status"], "CLOSED")


    def test_partial_take_profit_reduces_remaining_size_and_recalculates_target(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper", "token_symbol": "PAPER",
                "current_price_usd": 0.001, "current_liquidity_usd": 50000,
            }]}), encoding="utf-8")
            first = apply_paper_trades(path, [ready_candidate()])
            trade = first["records"][0]["paper_trade"]
            state = json.loads(path.read_text(encoding="utf-8"))
            row = state["recommendations"][0]
            row["current_price_usd"] = 0.0021
            row["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            second = apply_paper_trades(path, [], "2026-12-10T00:03:00+00:00")
            updated = second["records"][0]["paper_trade"]
            self.assertTrue(updated["partial_take_profit_done"])
            self.assertLess(updated["remaining_token_quantity"], updated["token_quantity_estimate"])
            self.assertGreater(updated["partial_realized_proceeds_usd"], 0)
            self.assertGreater(updated["target_price_usd"], trade["target_price_usd"])

    def test_creator_sell_triggers_risk_exit_only_on_fresh_price(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper", "token_symbol": "PAPER",
                "current_price_usd": 0.001, "current_liquidity_usd": 50000,
            }]}), encoding="utf-8")
            apply_paper_trades(path, [ready_candidate()])
            state = json.loads(path.read_text(encoding="utf-8"))
            row = state["recommendations"][0]
            row["creator_sell_this_run"] = True
            row["current_price_usd"] = 0.0009
            row["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            result = apply_paper_trades(path, [], "2026-12-10T00:05:00+00:00")
            trade = result["records"][0]["paper_trade"]
            self.assertEqual(trade["status"], "CLOSED")
            self.assertEqual(trade["exit_reason"], "创建者/部署者出现卖出")

    def test_trailing_stop_protects_open_position_after_new_high(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPaper", "token_symbol": "PAPER",
                "current_price_usd": 0.001, "current_liquidity_usd": 50000,
            }]}), encoding="utf-8")
            apply_paper_trades(path, [ready_candidate()])
            state = json.loads(path.read_text(encoding="utf-8"))
            row = state["recommendations"][0]
            row["current_price_usd"] = 0.003
            row["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            apply_paper_trades(path, [], "2026-12-10T00:03:00+00:00")
            state = json.loads(path.read_text(encoding="utf-8"))
            row = state["recommendations"][0]
            row["current_price_usd"] = 0.0023
            row["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            result = apply_paper_trades(path, [], "2026-12-10T00:04:00+00:00")
            trade = result["records"][0]["paper_trade"]
            self.assertEqual(trade["status"], "CLOSED")
            self.assertEqual(trade["exit_reason"], "触发盈利保护移动止损")


    def test_pending_risk_exit_cannot_be_cancelled_by_later_clean_scan(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintPendingDurable",
                "current_price_usd": 0.001, "current_liquidity_usd": 50000,
            }]}), encoding="utf-8")
            apply_paper_trades(path, [ready_candidate() | {"token_address": "MintPendingDurable"}],
                               "2026-12-10T00:00:00+00:00")
            state = json.loads(path.read_text(encoding="utf-8"))
            row = state["recommendations"][0]
            row["security_alert_pending"] = True
            row["current_price_usd"] = None
            row["price_checked_this_run"] = False
            path.write_text(json.dumps(state), encoding="utf-8")
            pending = apply_paper_trades(path, [], "2026-12-10T00:01:00+00:00")
            trade = pending["records"][0]["paper_trade"]
            self.assertEqual(trade["status"], "RISK_EXIT_PENDING")
            self.assertEqual(trade["risk_exit_reason"], "合约/安全风险警报")
            state = json.loads(path.read_text(encoding="utf-8"))
            row = state["recommendations"][0]
            row["security_alert_pending"] = False
            row["security_alert_this_run"] = False
            row["current_price_usd"] = 0.0008
            row["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            closed = apply_paper_trades(path, [], "2026-12-10T00:02:00+00:00")
            trade = closed["records"][0]["paper_trade"]
            self.assertEqual(trade["status"], "CLOSED")
            self.assertEqual(trade["exit_reason"], "合约/安全风险警报")

    def test_trade_records_pool_identity_and_favorable_adverse_excursions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintTelemetry",
                "current_price_usd": 0.001, "current_liquidity_usd": 50000,
            }]}), encoding="utf-8")
            candidate = ready_candidate() | {"token_address": "MintTelemetry", "pair_address": "PoolOne"}
            first = apply_paper_trades(path, [candidate], "2026-12-10T00:00:00+00:00")
            trade = first["records"][0]["paper_trade"]
            self.assertIn("PoolOne", trade["trade_id"])
            state = json.loads(path.read_text(encoding="utf-8"))
            state["recommendations"][0]["current_price_usd"] = 0.0012
            state["recommendations"][0]["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            second = apply_paper_trades(
                path, [candidate | {"price_usd": 0.0012}], "2026-12-10T00:01:00+00:00"
            )
            trade = second["records"][0]["paper_trade"]
            self.assertIsNotNone(trade["max_unrealized_pnl_usd"])
            self.assertIsNotNone(trade["min_unrealized_pnl_usd"])
            self.assertEqual(trade["last_price_checked_at"], "2026-12-10T00:01:00+00:00")


    def test_creator_sell_has_specific_simulated_exit_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintCreatorSpecific",
                "current_price_usd": 0.001, "current_liquidity_usd": 50000,
            }]}), encoding="utf-8")
            candidate = ready_candidate() | {"token_address": "MintCreatorSpecific"}
            apply_paper_trades(path, [candidate], "2026-12-10T00:00:00+00:00")
            state = json.loads(path.read_text(encoding="utf-8"))
            row = state["recommendations"][0]
            row["creator_sell_this_run"] = True
            row["security_alert_pending"] = True
            row["security_alert_pending_reasons"] = ["已确认创建者地址卖出"]
            row["current_price_usd"] = 0.0009
            row["price_checked_this_run"] = True
            path.write_text(json.dumps(state), encoding="utf-8")
            result = apply_paper_trades(path, [], "2026-12-10T00:05:00+00:00")
            trade = result["records"][0]["paper_trade"]
            self.assertEqual(trade["status"], "CLOSED")
            self.assertEqual(trade["exit_reason"], "创建者/部署者出现卖出")


    def test_same_token_multiple_pools_keep_independent_simulated_positions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [
                {"chain": "solana", "token_address": "MintShared", "pool_address": "PoolA"},
                {"chain": "solana", "token_address": "MintShared", "pool_address": "PoolB"},
            ]}), encoding="utf-8")
            pool_a = ready_candidate() | {
                "token_address": "MintShared", "pair_address": "PoolA", "price_usd": 0.001,
            }
            pool_b = ready_candidate() | {
                "token_address": "MintShared", "pair_address": "PoolB", "price_usd": 0.002,
            }
            result = apply_paper_trades(
                path, [pool_a, pool_b], "2026-12-10T00:00:00+00:00"
            )
            trades = {row["pool_address"]: row["paper_trade"]
                      for row in result["records"]}
            self.assertEqual(result["opened_count"], 2)
            self.assertEqual(trades["PoolA"]["entry_price_usd"], 0.001)
            self.assertEqual(trades["PoolB"]["entry_price_usd"], 0.002)
            self.assertIn("PoolA", trades["PoolA"]["trade_id"])
            self.assertIn("PoolB", trades["PoolB"]["trade_id"])

    def test_ambiguous_legacy_token_row_does_not_guess_between_pools(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tracker.json"
            path.write_text(json.dumps({"recommendations": [{
                "chain": "solana", "token_address": "MintAmbiguous",
            }]}), encoding="utf-8")
            pool_a = ready_candidate() | {
                "token_address": "MintAmbiguous", "pair_address": "PoolA",
            }
            pool_b = ready_candidate() | {
                "token_address": "MintAmbiguous", "pair_address": "PoolB",
            }
            result = apply_paper_trades(path, [pool_a, pool_b])
            self.assertEqual(result["opened_count"], 0)
            self.assertNotIn("paper_trade", result["records"][0])

    def test_pipeline_attaches_paper_trade_only_to_exact_pool(self):
        candidates = [
            {"chain": "solana", "token_address": "MintAttach", "pair_address": "PoolA"},
            {"chain": "solana", "token_address": "MintAttach", "pair_address": "PoolB"},
        ]
        records = [
            {"chain": "solana", "token_address": "MintAttach", "pool_address": "PoolA",
             "paper_trade": {"trade_id": "trade-pool-a"}},
            {"chain": "solana", "token_address": "MintAttach", "pool_address": "PoolB",
             "paper_trade": {"trade_id": "trade-pool-b"}},
        ]
        attached = attach_paper_trades_to_candidates(candidates, records)
        self.assertEqual(attached, 2)
        self.assertEqual(candidates[0]["paper_trade"]["trade_id"], "trade-pool-a")
        self.assertEqual(candidates[1]["paper_trade"]["trade_id"], "trade-pool-b")

    def test_pipeline_does_not_guess_pool_for_ambiguous_legacy_candidate(self):
        candidates = [{"chain": "solana", "token_address": "MintAttachLegacy"}]
        records = [
            {"chain": "solana", "token_address": "MintAttachLegacy", "pool_address": "PoolA",
             "paper_trade": {"trade_id": "trade-pool-a"}},
            {"chain": "solana", "token_address": "MintAttachLegacy", "pool_address": "PoolB",
             "paper_trade": {"trade_id": "trade-pool-b"}},
        ]
        attached = attach_paper_trades_to_candidates(candidates, records)
        self.assertEqual(attached, 0)
        self.assertNotIn("paper_trade", candidates[0])

if __name__ == "__main__":
    unittest.main()
