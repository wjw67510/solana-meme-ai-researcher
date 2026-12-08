import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meme_researcher.recommendation_tracker import (
    _atomic_write_json,
    _risk_flag_identity,
    _risk_flag_severity,
    acknowledge_security_alerts,
    update_recommendation_tracker,
)


class DurableSecurityAlertStateTests(unittest.TestCase):
    @staticmethod
    def _market(flags, checked_at, invalid_fields=None, address="MintSecurityAlert"):
        return {
            "chain": "solana",
            "token_address": address,
            "price_usd": 1,
            "liquidity_usd": 10000,
            "security_checked_at": checked_at,
            "security_complete": True,
            "security_provider": "RugCheck + SolanaRPC",
            "contract_source_status": "verified_open_source",
            "ave_risk_flags": list(flags),
            "ave_security_invalid_fields": list(invalid_fields or []),
        }

    def test_dynamic_honeypot_measurements_share_one_stable_risk_identity(self):
        first = "Honeypot.is 卖出税偏高：12.5%"
        second = "Honeypot.is 卖出税偏高：28.0%"
        self.assertEqual(_risk_flag_identity(first), _risk_flag_identity(second))
        self.assertEqual(
            _risk_flag_identity("RugCheck 高风险：Mint Authority"),
            _risk_flag_identity("RugCheck 警告：Mint Authority")
        )
        self.assertGreater(
            _risk_flag_severity("RugCheck 高风险：danger"),
            _risk_flag_severity("RugCheck 警告：danger")
        )

    def test_acknowledgement_only_clears_the_exact_delivered_risk_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(
                path, [], [{
                    "chain": "solana", "token_address": "MintSecurityAlert",
                    "price_usd": 1, "liquidity_usd": 10000,
                    "security_checked_at": "2026-12-08T10:00:00+00:00",
                    "security_complete": True, "security_provider": "RugCheck + SolanaRPC",
                    "ave_risk_flags": [],
                }], observed_at="2026-12-08T10:00:00+00:00"
            )
            first = update_recommendation_tracker(
                path, [self._market(["Mint authority active"], "2026-12-08T10:05:00+00:00")], [],
                observed_at="2026-12-08T10:05:00+00:00",
            )["records"][0]
            self.assertTrue(first["security_alert_pending"])
            event_id = first["security_alert_pending_event_id"]
            first_event = {
                "chain": "solana",
                "token_address": "MintSecurityAlert",
                "event_id": event_id,
                "pending_reasons": list(first["security_alert_pending_reasons"]),
                "observed_risks": list(first["security_alert_pending_observed_risks"]),
            }

            second = update_recommendation_tracker(
                path, [self._market(
                    ["Mint authority active", "Honeypot.is 卖出税偏高：22%"],
                    "2026-12-08T10:10:00+00:00"
                )], [],
                observed_at="2026-12-08T10:10:00+00:00",
            )["records"][0]
            self.assertEqual(second["security_alert_pending_event_id"], event_id)
            self.assertTrue(any("22%" in reason for reason in second["security_alert_pending_reasons"]))

            self.assertEqual(acknowledge_security_alerts(path, [{
                **first_event, "event_id": "wrong-event-id"
            }]), 0)
            self.assertEqual(acknowledge_security_alerts(path, [first_event]), 1)
            state = json.loads(path.read_text(encoding="utf-8"))
            saved = next(row for row in state["recommendations"] if row["token_address"] == "MintSecurityAlert")
            self.assertTrue(saved["security_alert_pending"])
            self.assertEqual(saved["security_alert_pending_event_id"], event_id)
            self.assertTrue(any("22%" in reason for reason in saved["security_alert_pending_reasons"]))
            self.assertNotIn("Mint authority active", saved["security_alert_pending_observed_risks"])

    def test_resolved_and_recurring_risk_gets_a_new_event_id(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "solana", "token_address": "MintRecurring",
                "price_usd": 1, "security_checked_at": "2026-12-08T11:00:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
            }], observed_at="2026-12-08T11:00:00+00:00")
            first = update_recommendation_tracker(
                path, [self._market(["Mint authority active"], "2026-12-08T11:05:00+00:00", address="MintRecurring")], [],
                observed_at="2026-12-08T11:05:00+00:00",
            )["records"][0]
            first_event = {
                "chain": "solana", "token_address": "MintRecurring",
                "event_id": first["security_alert_pending_event_id"],
                "pending_reasons": first["security_alert_pending_reasons"],
                "observed_risks": first["security_alert_pending_observed_risks"],
            }
            acknowledge_security_alerts(path, [first_event])
            update_recommendation_tracker(
                path, [self._market([], "2026-12-08T11:10:00+00:00", address="MintRecurring")], [],
                observed_at="2026-12-08T11:10:00+00:00",
            )
            recurring = update_recommendation_tracker(
                path, [self._market(["Mint authority active"], "2026-12-08T11:15:00+00:00", address="MintRecurring")], [],
                observed_at="2026-12-08T11:15:00+00:00",
            )["records"][0]
            self.assertTrue(recurring["security_alert_pending"])
            self.assertNotEqual(recurring["security_alert_pending_event_id"], first_event["event_id"])

    def test_invalid_security_fields_become_explicit_pending_quality_alerts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            update_recommendation_tracker(path, [], [{
                "chain": "base", "token_address": "0xInvalidLp",
                "price_usd": 1, "security_checked_at": "2026-12-08T12:00:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
            }], observed_at="2026-12-08T12:00:00+00:00")
            result = update_recommendation_tracker(path, [{
                "chain": "base", "token_address": "0xInvalidLp", "price_usd": 1,
                "security_checked_at": "2026-12-08T12:05:00+00:00",
                "security_complete": True, "ave_risk_flags": [],
                "ave_security_invalid_fields": ["lp_holder_lock_state"],
            }], [], observed_at="2026-12-08T12:05:00+00:00")
            saved = result["records"][0]
            self.assertTrue(saved["security_alert_pending"])
            self.assertTrue(any("lp_holder_lock_state" in value for value in saved["security_alert_pending_reasons"]))

    def test_pending_alert_is_not_evicted_by_the_500_record_history_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            rows = [{
                "chain": "solana",
                "token_address": f"Mint{i}",
                "first_seen_at": "2026-12-08T12:00:00+00:00",
                "entry_price_usd": 1,
                "current_price_usd": 1,
                "max_price_usd": 1,
                "max_multiple": 1,
                "current_multiple": 1,
                "status": "持平",
                "recommendation_evidence": {},
                "security_alert_pending": i == 0,
                "security_alert_pending_reasons": ["待发送风险"] if i == 0 else [],
                "security_alert_pending_observed_risks": ["风险A"] if i == 0 else [],
                "security_alert_pending_event_id": "pending-old-event" if i == 0 else None,
            } for i in range(501)]
            path.write_text(json.dumps({
                "schema_version": 2, "recommendations": rows, "revoked_identities": []
            }), encoding="utf-8")
            update_recommendation_tracker(path, [], [], observed_at="2026-12-08T12:10:00+00:00")
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertGreater(len(saved["recommendations"]), 500)
            self.assertTrue(any(
                row.get("token_address") == "Mint0" and row.get("security_alert_pending")
                for row in saved["recommendations"]
            ))

    def test_atomic_state_write_does_not_destroy_previous_checkpoint_on_replace_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            path.write_text('{"status":"previous"}', encoding="utf-8")
            with patch("meme_researcher.recommendation_tracker.os.replace", side_effect=OSError("disk error")):
                with self.assertRaises(OSError):
                    _atomic_write_json(path, {"status": "new"})
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8")),
                {"status": "previous"},
            )


if __name__ == "__main__":
    unittest.main()
