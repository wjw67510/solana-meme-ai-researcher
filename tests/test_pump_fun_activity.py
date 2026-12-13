from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.pump_fun_activity import (
    annotate_pump_fun_activity,
    load_recent_pump_fun_events,
)


class PumpFunActivityTests(unittest.TestCase):
    def _state(self, root: Path, rows):
        path = root / "solana_launch_events.json"
        path.write_text(json.dumps({"pump_fun_events": rows}), encoding="utf-8")
        return path

    def test_maps_decoded_trades_to_exact_solana_mint_and_preserves_observation_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = 1_000_000
            path = self._state(Path(tmp), [
                {"event_type": "trade", "mint": "mint-a", "wallet_address": "wallet-a",
                 "signature": "sig-a", "side": "buy", "sol_amount_lamports": 3_000_000_000,
                 "block_time": now - 10},
                {"event_type": "trade", "mint": "mint-a", "wallet_address": "wallet-b",
                 "signature": "sig-b", "side": "buy", "sol_amount_lamports": 3_000_000_000,
                 "block_time": now - 9},
                {"event_type": "trade", "mint": "mint-b", "wallet_address": "wallet-c",
                 "signature": "sig-c", "side": "sell", "sol_amount_lamports": 1_000_000_000,
                 "block_time": now - 8},
            ])
            candidates = [
                {"chain": "solana", "token_address": "mint-a", "launchpad_created_at": now - 60},
                {"chain": "bsc", "token_address": "mint-a"},
                {"chain": "solana", "token_address": "mint-z"},
            ]
            summary = annotate_pump_fun_activity(candidates, path, now=now)
            self.assertEqual(summary["persisted_trade_events_loaded"], 3)
            self.assertEqual(summary["candidates_annotated"], 1)
            self.assertTrue(candidates[0]["pump_fun_activity_observed"])
            self.assertEqual(candidates[0]["pump_fun_activity"]["rolling_buy_sol"], 6.0)
            self.assertFalse(candidates[0]["pump_fun_activity"]["buy_signal"])
            self.assertEqual(candidates[0]["pump_fun_activity"]["decision_effect"],
                             "observation_only; does_not_override_security_or_homepage_gates")
            self.assertNotIn("pump_fun_activity", candidates[1])
            self.assertEqual(candidates[2]["pump_fun_activity"]["status"], "not_observed")

    def test_stale_and_malformed_rows_are_not_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = 1_000_000
            path = self._state(Path(tmp), [
                {"event_type": "trade", "mint": "old", "wallet_address": "w", "signature": "s",
                 "side": "buy", "sol_amount_lamports": 1_000_000_000, "block_time": now - 50000},
                {"event_type": "trade", "mint": "bad", "wallet_address": "w", "signature": "s2",
                 "side": "buy", "sol_amount_lamports": "100", "block_time": now - 2},
            ])
            rows, status = load_recent_pump_fun_events(path, now=now)
            self.assertEqual(rows, [])
            self.assertEqual(status, "empty")

    def test_missing_state_is_unknown_not_zero_activity(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows, status = load_recent_pump_fun_events(Path(tmp) / "missing.json", now=1000)
            self.assertEqual(rows, [])
            self.assertEqual(status, "not_available")


if __name__ == "__main__":
    unittest.main()
