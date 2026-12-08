import tempfile
import unittest
from pathlib import Path

from meme_researcher.ave import _holder_distribution
from meme_researcher.recommendation_tracker import update_recommendation_tracker


class WhaleExitAlertTests(unittest.TestCase):
    def _holders(self, first_two=0.08):
        values = [first_two, first_two] + [0.03] * 8 + [0.01] * 10
        return [
            {"owner": f"Wallet{i:02d}", "percent": value}
            for i, value in enumerate(values)
        ]

    def _security_row(self, holders, at):
        distribution = _holder_distribution(holders)
        return {
            "chain": "solana",
            "token_address": "MintWhaleAlert",
            "price_usd": 0.02,
            "liquidity_usd": 100000,
            "security_checked_at": at,
            "security_complete": True,
            "security_provider": "AVE",
            "ave_top10_holder_percent": distribution["top10_holder_percent"],
            "ave_top_holders": distribution["top_holders"],
            "ave_holder_distribution_status": distribution["status"],
            "ave_risk_flags": [],
        }

    def test_holder_distribution_preserves_complete_address_level_economic_holders(self):
        rows = self._holders()
        rows.append({"owner": "PoolWallet", "percent": 0.10, "is_lp": True})
        result = _holder_distribution(rows)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(len(result["top_holders"]), 20)
        self.assertEqual(result["top10_holder_percent"], 40.0)
        self.assertNotIn("PoolWallet", {item["address"] for item in result["top_holders"]})

    def test_multiple_whale_position_drops_create_pending_alert(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            first = self._security_row(self._holders(), "2026-12-08T00:00:00+00:00")
            update_recommendation_tracker(path, [], [first], observed_at="2026-12-08T00:00:00+00:00")
            changed = self._security_row(self._holders(first_two=0.01), "2026-12-08T00:05:00+00:00")
            result = update_recommendation_tracker(path, [changed], [], observed_at="2026-12-08T00:05:00+00:00")
            row = result["records"][0]
            self.assertTrue(row["security_alert_pending"])
            self.assertTrue(any("疑似多名大户集中减仓" in reason for reason in row["security_alert_pending_reasons"]))

    def test_holder_falling_out_of_top20_is_not_misreported_as_selling(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            original = self._holders()
            first = self._security_row(original, "2026-12-08T00:00:00+00:00")
            update_recommendation_tracker(path, [], [first], observed_at="2026-12-08T00:00:00+00:00")
            # Same concentration, but two previous holders are no longer in the
            # provider's top-20 response and two new addresses occupy those ranks.
            reranked = self._holders()
            reranked[0] = {"owner": "NewWallet00", "percent": reranked[0]["percent"]}
            reranked[1] = {"owner": "NewWallet01", "percent": reranked[1]["percent"]}
            changed = self._security_row(reranked, "2026-12-08T00:05:00+00:00")
            result = update_recommendation_tracker(
                path, [changed], [], observed_at="2026-12-08T00:05:00+00:00"
            )
            reasons = result["records"][0]["security_alert_pending_reasons"]
            self.assertFalse(any("疑似多名大户集中减仓" in reason for reason in reasons))
            self.assertFalse(any("单一大户持仓占比显著下降" in reason for reason in reasons))

    def test_incomplete_holder_snapshots_do_not_create_whale_exit_alert(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recommendations.json"
            first = self._security_row(self._holders(), "2026-12-08T00:00:00+00:00")
            update_recommendation_tracker(path, [], [first], observed_at="2026-12-08T00:00:00+00:00")
            changed = self._security_row(self._holders()[:5], "2026-12-08T00:05:00+00:00")
            result = update_recommendation_tracker(path, [changed], [], observed_at="2026-12-08T00:05:00+00:00")
            reasons = result["records"][0]["security_alert_pending_reasons"]
            self.assertFalse(any("疑似多名大户集中减仓" in reason for reason in reasons))
