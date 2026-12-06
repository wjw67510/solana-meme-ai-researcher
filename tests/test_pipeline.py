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

    def test_extreme_price_move_never_enters_shortlist(self):
        from meme_researcher.decision import assess_token
        x={"pool_age_hours":1,"liquidity_usd":50000,"volume_24h_usd":50000,
           "buys_24h":300,"sells_24h":200,"price_change_24h_pct":11131.59,"risk_flags":[]}
        result=assess_token(x)
        self.assertNotEqual(result["decision"],"SHORTLIST")
        self.assertTrue(any("价格波动过大" in item for item in result["objections"]))


if __name__ == "__main__":
    unittest.main()


class HistoryTests(unittest.TestCase):
    def test_adjacent_snapshots_measure_forward_change(self):
        import json
        import tempfile
        from pathlib import Path
        from meme_researcher.history import append_snapshot, review_history

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            append_snapshot(path, {"generated_at": "t1", "results": [
                {"token_address": "A", "price_usd": "2", "research_score": 70}
            ]})
            append_snapshot(path, {"generated_at": "t2", "results": [
                {"token_address": "A", "price_usd": "3", "research_score": 80}
            ]})
            result = review_history(path)
            self.assertEqual(result["sample_count"], 1)
            self.assertEqual(result["average_forward_return_pct"], 50.0)
            self.assertEqual(result["positive_rate_pct"], 100.0)

    def test_no_history_is_not_reported_as_zero_return(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.history import review_history

        with tempfile.TemporaryDirectory() as folder:
            result = review_history(Path(folder) / "missing.jsonl")
            self.assertIsNone(result["average_forward_return_pct"])
            self.assertEqual(result["sample_count"], 0)


if __name__ == "__main__":
    unittest.main()


class EarlyTokenDecisionTests(unittest.TestCase):
    def test_new_active_token_is_watch_candidate_not_buy(self):
        from meme_researcher.decision import assess_token
        x={"pool_age_hours":8,"liquidity_usd":25000,"volume_24h_usd":18000,"buys_24h":80,"sells_24h":65,"price_change_24h_pct":12,"risk_flags":[]}
        result=assess_token(x)
        self.assertEqual(result["decision"],"SHORTLIST")
        self.assertIn("非买入指令",result["decision_label"])
        self.assertIn("未验证",result["security_status"])

    def test_old_or_risky_token_is_rejected(self):
        from meme_researcher.decision import assess_token
        x={"pool_age_hours":72,"liquidity_usd":100,"volume_24h_usd":0,"buys_24h":0,"sells_24h":0,"risk_flags":["流动性极低或缺失"]}
        self.assertNotEqual(assess_token(x)["decision"],"SHORTLIST")

    def test_empty_results_means_no_recommendation(self):
        from meme_researcher.decision import build_decisions
        self.assertEqual(build_decisions([])["status"],"NO_RECOMMENDATION")


class EarlyRadarTests(unittest.TestCase):
    def test_very_new_token_is_kept_on_radar_not_rejected(self):
        from meme_researcher.decision import classify_radar
        result = classify_radar({"pool_age_hours": 0.2, "liquidity_usd": 900, "volume_24h_usd": 100})
        self.assertEqual(result["radar_stage"], "NEW_TOKEN_RADAR")
        self.assertIn("不代表推荐", result["radar_reasons"][0])

    def test_early_active_requires_multiple_market_signals(self):
        from meme_researcher.decision import classify_radar
        active = classify_radar({"pool_age_hours": 2, "liquidity_usd": 8000, "volume_24h_usd": 2500, "buys_24h": 20, "sells_24h": 18})
        weak = classify_radar({"pool_age_hours": 2, "liquidity_usd": 8000, "volume_24h_usd": 2500, "buys_24h": 20, "sells_24h": 0})
        self.assertEqual(active["radar_stage"], "EARLY_ACTIVE")
        self.assertEqual(weak["radar_stage"], "WATCH_NEEDS_DATA")

    def test_missing_age_is_data_pending_not_silent_drop(self):
        from meme_researcher.decision import classify_radar
        self.assertEqual(classify_radar({})["radar_stage"], "DATA_PENDING")

    def test_radar_summary_counts_each_stage_and_chain(self):
        from meme_researcher.decision import classify_radar, build_radar_summary
        rows = [
            {"chain": "solana", **classify_radar({"pool_age_hours": 0.5})},
            {"chain": "bsc", **classify_radar({"pool_age_hours": 3, "liquidity_usd": 9000, "volume_24h_usd": 3000, "buys_24h": 15, "sells_24h": 14})},
        ]
        summary = build_radar_summary(rows)
        self.assertEqual(summary["discovered_total"], 2)
        self.assertEqual(summary["by_stage"]["NEW_TOKEN_RADAR"], 1)
        self.assertEqual(summary["by_stage"]["EARLY_ACTIVE"], 1)
        self.assertEqual(summary["by_chain"]["solana"]["NEW_TOKEN_RADAR"], 1)
