import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from meme_researcher.x_social import collect_x_mentions, load_x_watch_feeds, parse_x_rss_feed, update_x_post_performance, summarize_x_account_performance


MINT = "So11111111111111111111111111111111111111112"


class XSocialTests(unittest.TestCase):
    def test_parses_recent_exact_contract_mentions_and_disclosure(self):
        xml = f"""<rss><channel><item><title>Researching {MINT} today - sponsored</title>
        <link>https://x.com/example/status/1</link><pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate>
        </item></channel></rss>"""
        posts = parse_x_rss_feed(xml, "@Example", now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc))
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["contract_addresses"], [MINT])
        self.assertTrue(posts[0]["disclosure_flag"])
        self.assertEqual(posts[0]["handle"], "example")

    def test_rejects_stale_or_ticker_only_posts(self):
        xml = f"""<rss><channel>
        <item><title>{MINT} looks great</title><pubDate>Sat, 05 Dec 2026 10:00:00 GMT</pubDate></item>
        </channel></rss>"""
        posts = parse_x_rss_feed(xml, "example", now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc))
        self.assertEqual(posts, [])

    def test_feed_config_requires_https_and_deduplicates(self):
        rows = load_x_watch_feeds('[{"handle":"@ElonMusk","feed_url":"https://rss.example/feed"},{"handle":"elonmusk","feed_url":"https://rss.example/feed"},{"handle":"bad","feed_url":"http://rss.example/feed"}]')
        self.assertEqual(rows, [{"handle": "elonmusk", "feed_url": "https://rss.example/feed"}])

    def test_exact_address_match_is_observation_only(self):
        xml = f"""<rss><channel><item><title>Watch {MINT}</title>
        <link>https://x.com/example/status/2</link><pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate>
        </item></channel></rss>"""
        candidate = {"token_address": MINT, "research_score": 88}
        summary = collect_x_mentions(
            [candidate],
            feeds=[{"handle": "example", "feed_url": "https://rss.example/feed"}],
            fetcher=lambda _: xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(candidate["x_mention_count"], 1)
        self.assertEqual(candidate["research_score"], 88)
        self.assertEqual(summary["matched_mentions"], 1)
        self.assertEqual(summary["status"], "active")
        self.assertEqual(summary["feeds_succeeded"], 1)


    def test_solana_contract_address_matching_is_case_sensitive(self):
        xml = f"""<rss><channel><item><title>Watch {MINT.lower()}</title>
        <link>https://x.com/example/status/sol-case</link><pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate>
        </item></channel></rss>"""
        candidate = {"chain": "solana", "token_address": MINT}
        collect_x_mentions(
            [candidate],
            feeds=[{"handle": "example", "feed_url": "https://rss.example/feed"}],
            fetcher=lambda _: xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(candidate["x_mention_count"], 0)

    def test_keeps_newest_post_when_rss_entries_are_not_newest_first(self):
        xml = f"""<rss><channel>
        <item><title>Older {MINT}</title><link>https://x.com/example/status/old</link><pubDate>Sun, 06 Dec 2026 15:50:00 GMT</pubDate></item>
        <item><title>Newer {MINT}</title><link>https://x.com/example/status/new</link><pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item>
        </channel></rss>"""
        candidate = {"chain": "solana", "token_address": MINT}
        collect_x_mentions(
            [candidate],
            feeds=[{"handle": "example", "feed_url": "https://rss.example/feed"}],
            fetcher=lambda _: xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(candidate["x_mention_count"], 1)
        self.assertTrue(candidate["x_mention_posts"][0]["url"].endswith("/new"))

    def test_default_watchlist_includes_public_market_accounts(self):
        feeds = load_x_watch_feeds(None)
        handles = {item["handle"] for item in feeds}
        self.assertIn("elonmusk", handles)
        self.assertIn("cz_binance", handles)
        self.assertIn("vitalikbuterin", handles)
        self.assertTrue(all(item["feed_url"].startswith("https://") for item in feeds))
        self.assertTrue(all("/exclude_rts_replies" not in item["feed_url"] for item in feeds))

    def test_all_failed_x_feeds_are_reported_unavailable(self):
        candidate = {"chain": "solana", "token_address": MINT}
        summary = collect_x_mentions(
            [candidate],
            feeds=[{"handle": "one", "feed_url": "https://rss.example/one"}],
            fetcher=lambda _: (_ for _ in ()).throw(RuntimeError("feed unavailable")),
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(summary["status"], "unavailable")
        self.assertEqual(summary["feeds_succeeded"], 0)
        self.assertEqual(len(summary["errors"]), 1)

    def test_partial_x_feed_failure_is_not_reported_fully_active(self):
        candidate = {"chain": "solana", "token_address": MINT}
        feeds = [
            {"handle": "ok", "feed_url": "https://rss.example/ok"},
            {"handle": "bad", "feed_url": "https://rss.example/bad"},
        ]
        def fetch(url):
            if url.endswith("/bad"):
                raise RuntimeError("feed unavailable")
            return "<rss><channel></channel></rss>"
        summary = collect_x_mentions(
            [candidate], feeds=feeds, fetcher=fetch,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(summary["feeds_succeeded"], 1)

    def test_post_performance_uses_first_observation_not_post_time_price(self):
        post = {
            "handle": "example",
            "url": "https://x.com/example/status/3",
            "published_at": "2026-12-06T15:55:00+00:00",
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x_post_performance.json"
            first = [{"chain": "solana", "token_address": MINT, "price_usd": "1.0", "x_mention_posts": [post]}]
            summary1 = update_x_post_performance(first, path, now=datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc))
            self.assertEqual(summary1["tracked_posts_total"], 1)
            self.assertEqual(first[0]["x_post_performance"][0]["observation_delay_minutes"], 5.0)
            self.assertIn("not the price at post time", first[0]["x_post_performance"][0]["baseline_semantics"])

            second = [{"chain": "solana", "token_address": MINT, "price_usd": "1.1", "x_mention_posts": [post]}]
            update_x_post_performance(second, path, now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc))
            forward = second[0]["x_post_performance"][0]["forward_returns"]
            self.assertAlmostEqual(forward["5m"]["return_pct"], 10.0, places=3)
            self.assertEqual(forward["5m"]["observed_after_baseline_minutes"], 5.0)

    def test_post_performance_ignores_invalid_prices(self):
        post = {"handle": "example", "url": "https://x.com/example/status/4",
                "published_at": "2026-12-06T15:55:00+00:00"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            row = [{"chain": "solana", "token_address": MINT, "price_usd": "nan", "x_mention_posts": [post]}]
            update_x_post_performance(row, path, now=datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc))
            state = json.loads(path.read_text(encoding="utf-8"))
            record = next(iter(state["posts"].values()))
            self.assertIsNone(record["first_observed_price_usd"])
            self.assertEqual(record["observations"], [])


    def test_account_performance_requires_minimum_samples_before_observable_status(self):
        records = {}
        for index, value in enumerate((10.0, -5.0, 20.0, 0.0, 5.0)):
            records[str(index)] = {
                "handle": "goodsource",
                "forward_returns": {"60m": {"return_pct": value}},
            }
        records["few"] = {
            "handle": "newsource",
            "forward_returns": {"60m": {"return_pct": 99.0}},
        }
        rows = {row["handle"]: row for row in summarize_x_account_performance(records)}
        self.assertEqual(rows["goodsource"]["horizons"]["60m"]["sample_count"], 5)
        self.assertEqual(rows["goodsource"]["horizons"]["60m"]["positive_rate_pct"], 60.0)
        self.assertEqual(rows["goodsource"]["horizons"]["60m"]["median_return_pct"], 5.0)
        self.assertIn("至少5个", rows["goodsource"]["status"])
        self.assertIn("样本不足", rows["newsource"]["status"])


if __name__ == "__main__":
    unittest.main()
