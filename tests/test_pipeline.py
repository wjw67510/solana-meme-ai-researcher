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


class DataHardeningTests(unittest.TestCase):
    def test_malformed_nested_market_fields_do_not_crash(self):
        result = analyze_pair({
            "baseToken": "not-an-object",
            "liquidity": "bad-data",
            "volume": None,
            "txns": {"h1": "bad-data", "h24": []},
            "priceChange": "bad-data",
            "fdv": "not-a-number",
        })
        self.assertEqual(result["liquidity_usd"], 0.0)
        self.assertEqual(result["volume_24h_usd"], 0.0)
        self.assertEqual(result["token_address"], "")
        self.assertIn("缺少代币地址", result["risk_flags"])

    def test_empty_or_failed_collection_is_not_appended_as_history(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.history import append_snapshot, review_history

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            appended = append_snapshot(path, {
                "generated_at": "t1",
                "results": [{"token_address": "A", "price_usd": None}],
            })
            self.assertFalse(appended)
            self.assertFalse(path.exists())
            self.assertEqual(review_history(path)["sample_count"], 0)

    def test_malformed_history_lines_and_values_are_ignored(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.history import review_history

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshots.jsonl"
            path.write_text(
                "not-json\\n"
                '{"results": "bad-shape"}\\n'
                '{"results": [{"token_address": "A", "price_usd": "2"}]}\\n'
                '{"results": [{"token_address": "A", "price_usd": "3"}]}\\n',
                encoding="utf-8",
            )
            result = review_history(path)
            self.assertEqual(result["sample_count"], 1)
            self.assertEqual(result["average_forward_return_pct"], 50.0)
