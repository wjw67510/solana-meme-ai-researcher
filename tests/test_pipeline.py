import unittest

from meme_researcher.pipeline import analyze_pair, render_markdown


class PipelineTests(unittest.TestCase):
    def test_liquidity_and_volume_raise_observation_score(self):
        pair = {
            "baseToken": {"address": "So111", "name": "Example", "symbol": "EX"},
            "liquidity": {"usd": 150000},
            "volume": {"h24": 120000},
            "txns": {"h24": {"buys": 300, "sells": 250}},
            "priceChange": {"h1": 2, "h24": 8},
            "fdv": 1000000,
            "pairCreatedAt": 0,
        }
        result = analyze_pair(pair)
        self.assertGreaterEqual(result["research_score"], 50)
        self.assertEqual(result["token_symbol"], "EX")
        self.assertEqual(result["risk_flags"], [])

    def test_thin_liquidity_is_flagged(self):
        result = analyze_pair({
            "baseToken": {"address": "So111", "name": "Thin", "symbol": "THIN"},
            "liquidity": {"usd": 100},
            "volume": {"h24": 0},
            "txns": {},
            "priceChange": {"h24": 180},
        })
        self.assertIn("流动性极低或缺失", result["risk_flags"])
        self.assertIn("24小时价格波动超过100%", result["risk_flags"])
        self.assertLessEqual(result["research_score"], 70)

    def test_markdown_handles_empty_results(self):
        text = render_markdown({
            "generated_at": "2026-01-01T00:00:00+00:00",
            "source": "test",
            "discovered_profiles": 0,
            "analyzed_tokens": 0,
            "errors": [],
            "results": [],
        })
        self.assertIn("暂无可用数据", text)
        self.assertIn("Important limitations", text)


if __name__ == "__main__":
    unittest.main()
