import unittest

from meme_researcher.decision import assess_token
from meme_researcher.telegram import _candidate_within_recommendation_age


class RecommendationAgeLimitTests(unittest.TestCase):
    def test_exactly_twelve_hours_is_inside_age_ceiling(self):
        result = assess_token({
            "chain": "solana",
            "pool_age_hours": 12.0,
            "ave_listing_age_hours": 11.5,
        })
        self.assertFalse(any("超过12小时硬性推荐上限" in item for item in result["objections"]))

    def test_pool_older_than_twelve_hours_is_blocked(self):
        result = assess_token({
            "chain": "solana",
            "pool_age_hours": 12.01,
            "ave_listing_age_hours": 1.0,
        })
        self.assertTrue(any("超过12小时硬性推荐上限" in item for item in result["objections"]))

    def test_older_token_listing_age_wins_over_newer_pool_age(self):
        result = assess_token({
            "chain": "solana",
            "pool_age_hours": 0.1,
            "ave_listing_age_hours": 12.5,
        })
        self.assertTrue(any("超过12小时硬性推荐上限" in item for item in result["objections"]))

    def test_strict_candidate_projection_preserves_ave_listing_age(self):
        from meme_researcher.decision import build_decision_summary
        candidate = {
            "chain": "solana",
            "token_name": "New Pool",
            "token_symbol": "NEW",
            "token_address": "MintAgeProjection",
            "pool_age_hours": 0.1,
            "ave_listing_age_hours": 12.5,
            "gem_grade": "STRONG_WATCH",
            "trade_action": "可考虑买入",
            "security_checked": True,
            "security_complete": True,
            "security_fresh": True,
            "wallet_quality_gate": {"passed": True, "evidence_complete": True},
        }
        summary = build_decision_summary([candidate])
        self.assertEqual(summary["top_candidates"][0]["ave_listing_age_hours"], 12.5)

    def test_unknown_age_remains_blocked(self):
        result = assess_token({"chain": "solana"})
        self.assertTrue(any("缺少真实交易池创建时间" in item for item in result["objections"]))

    def test_invalid_listing_age_is_a_data_quality_blocker(self):
        result = assess_token({
            "chain": "solana",
            "pool_age_hours": 0.1,
            "ave_listing_age_hours": "not-a-number",
        })
        self.assertTrue(any("AVE代币上架年龄数值无效" in item for item in result["objections"]))

    def test_telegram_rejects_tokens_older_than_twelve_hours(self):
        self.assertFalse(_candidate_within_recommendation_age({
            "pool_age_hours": 12.1,
            "ave_listing_age_hours": 1.0,
        }))

    def test_telegram_rejects_unknown_age(self):
        self.assertFalse(_candidate_within_recommendation_age({}))

    def test_new_pool_precheck_uses_pool_age_not_older_listing_age(self):
        result = assess_token({
            "chain": "solana",
            "pool_age_hours": 0.01,
            "ave_listing_age_hours": 1.0,
        })
        self.assertTrue(any("交易池不足1分钟" in item for item in result["reasons"]))
        self.assertFalse(any("1至15分钟极速早期筛选" in item for item in result["reasons"]))

    def test_telegram_rechecks_age_at_delivery_time(self):
        from datetime import datetime, timezone, timedelta
        scanned_at = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)
        candidate = {"pool_age_hours": 11.99, "ave_listing_age_hours": 11.8}
        self.assertTrue(_candidate_within_recommendation_age(
            candidate, scanned_at.isoformat(), scanned_at
        ))
        self.assertFalse(_candidate_within_recommendation_age(
            candidate, scanned_at.isoformat(), scanned_at + timedelta(minutes=2)
        ))


if __name__ == "__main__":
    unittest.main()
