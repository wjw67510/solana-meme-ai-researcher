import unittest

from meme_researcher.decision import assess_token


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

    def test_unknown_age_remains_blocked(self):
        result = assess_token({"chain": "solana"})
        self.assertTrue(any("缺少真实交易池创建时间" in item for item in result["objections"]))


if __name__ == "__main__":
    unittest.main()
