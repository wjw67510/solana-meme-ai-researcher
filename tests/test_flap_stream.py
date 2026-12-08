import unittest
from pathlib import Path

from meme_researcher.flap_stream import (
    format_launch_event,
    record_trade_event,
    prune_state,
    mark_trade_alert_delivered,
)


class FlapStreamEventTests(unittest.TestCase):
    def test_formats_new_launch_with_tax_and_full_contract(self):
        event = {
            "type": "create", "protocol": "FLAP",
            "token": "0x1234567890abcdef", "name": "Example", "symbol": "EX",
            "timestamp": 1796550000, "tokenType": "tax_v3",
            "quoteToken": "BNB", "buyTaxBps": 500, "sellTaxBps": 1200,
            "creator": "0xcreator"
        }
        detail, address = format_launch_event(event)
        self.assertEqual(address, "0x1234567890abcdef")
        self.assertIn("$EX", detail)
        self.assertIn("买税 5.00% / 卖税 12.00%", detail)
        self.assertIn("dexscreener.com/bsc/0x1234567890abcdef", detail)
        self.assertIn("不代表已有买盘", detail)

    def test_ignores_unknown_event_and_missing_contract(self):
        self.assertIsNone(format_launch_event({"type": "buy", "protocol": "FLAP", "token": "0xabc"}))
        self.assertIsNone(format_launch_event({"type": "new_launch", "protocol": "FLAP"}))

    def test_formats_graduation(self):
        detail, address = format_launch_event({
            "type": "migrate", "protocol": "PANCAKESWAP",
            "launchpad": "FOURMEME", "token": "0xdef", "symbol": "MIG",
            "pool": "0xpool"
        })
        self.assertEqual(address, "0xdef")
        self.assertIn("已迁移到 PancakeSwap", detail)
        self.assertIn("来源 FOURMEME", detail)


class FlapTradeResonanceTests(unittest.TestCase):
    def test_alerts_after_three_buys_from_two_distinct_wallets(self):
        state = {}
        base = {
            "type": "buy", "protocol": "FLAP", "launchpad": "FLAP",
            "token": "0xabc", "symbol": "EARLY", "name": "Early Token",
            "timestamp": 1000
        }
        self.assertIsNone(record_trade_event(state, {**base, "trader": "0xwallet-a", "txHash": "tx1"}, now=1000))
        self.assertIsNone(record_trade_event(state, {**base, "trader": "0xwallet-a", "txHash": "tx2"}, now=1001))
        result = record_trade_event(state, {**base, "trader": "0xwallet-b", "txHash": "tx3"}, now=1002)
        self.assertIsNotNone(result)
        detail, address = result
        self.assertEqual(address, "0xabc")
        self.assertIn("至少3笔买入", detail)
        self.assertIn("独立买家：2", detail)

    def test_ignores_old_trade_and_deduplicates_trade_id(self):
        state = {}
        base = {
            "type": "buy", "protocol": "FOURMEME", "launchpad": "FOURMEME",
            "token": "0xdef", "trader": "0xwallet-a", "timestamp": 100,
            "txHash": "same-tx", "logIndex": 1
        }
        self.assertIsNone(record_trade_event(state, base, now=1000))
        fresh = {**base, "timestamp": 1000}
        self.assertIsNone(record_trade_event(state, fresh, now=1000))
        self.assertIsNone(record_trade_event(state, fresh, now=1000))
        self.assertEqual(len(state["_trade_windows"]["0xdef"]["events"]), 1)


class FlapStatePruningTests(unittest.TestCase):
    def test_prunes_expired_windows_but_keeps_recent_activity(self):
        state = {
            "_trade_windows": {
                "old": {"events": [], "seen": [], "last_activity": 1},
                "fresh": {
                    "events": [{"time": 699990, "type": "buy", "trader": "a"}],
                    "seen": ["tx"], "last_activity": 699990
                }
            },
            "old_alert": {"recorded_at": 1},
            "fresh_alert": {"recorded_at": 699990}
        }
        prune_state(state, now=700000)
        self.assertNotIn("old", state["_trade_windows"])
        self.assertIn("fresh", state["_trade_windows"])
        self.assertNotIn("old_alert", state)
        self.assertIn("fresh_alert", state)



    def test_activity_cooldown_starts_only_after_delivery_is_confirmed(self):
        state = {}
        base = {
            "type": "buy", "protocol": "FLAP", "launchpad": "FLAP",
            "token": "0xabc", "symbol": "EARLY", "name": "Early Token",
            "timestamp": 1000
        }
        record_trade_event(state, {**base, "trader": "0xwallet-a", "txHash": "tx1"}, now=1000)
        record_trade_event(state, {**base, "trader": "0xwallet-a", "txHash": "tx2"}, now=1001)
        result = record_trade_event(state, {**base, "trader": "0xwallet-b", "txHash": "tx3"}, now=1002)
        self.assertIsNotNone(result)
        token_state = state["_trade_windows"]["0xabc"]
        self.assertEqual(token_state["last_alert"], 0)
        # A timeout or failed second Telegram message leaves the alert retryable.
        retry = record_trade_event(state, {**base, "trader": "0xwallet-c", "txHash": "tx4"}, now=1003)
        self.assertIsNotNone(retry)
        self.assertEqual(token_state["last_alert"], 0)
        self.assertTrue(mark_trade_alert_delivered(state, "0xabc", now=1004))
        self.assertEqual(token_state["last_alert"], 1004)
        # Once both messages were delivered, the cooldown suppresses repeats.
        self.assertIsNone(record_trade_event(state, {**base, "trader": "0xwallet-d", "txHash": "tx5"}, now=1005))

    def test_delivery_marker_requires_existing_token_state(self):
        self.assertFalse(mark_trade_alert_delivered({}, "0xmissing", now=1000))


class FlapWorkflowPersistenceTests(unittest.TestCase):
    def test_state_is_committed_before_rebase_and_push(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "flap-stream.yml").read_text(encoding="utf-8")
        persist = workflow.split("      - name: Persist deduplication and rolling buy-flow state", 1)[1]
        self.assertIn("if: always()", persist)
        self.assertLess(persist.index("git add data/flap_launch_seen.json"), persist.index("git commit -m"))
        self.assertLess(persist.index("git commit -m"), persist.index("git fetch origin main"))
        self.assertLess(persist.index("git fetch origin main"), persist.index("git rebase origin/main"))
        self.assertLess(persist.index("git rebase origin/main"), persist.index("git push origin HEAD:main"))
        self.assertIn("for attempt in 1 2 3", persist)
        self.assertIn("if ! git fetch origin main", persist)
        self.assertIn("if ! git rebase origin/main", persist)
        self.assertIn("git rebase --abort || true", persist)
        self.assertIn("Failed to push workflow state after three rebase attempts", persist)

if __name__ == "__main__":
    unittest.main()
