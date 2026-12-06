import unittest
from datetime import datetime, timezone

from meme_researcher.x_social import collect_x_mentions, load_x_watch_feeds, parse_x_rss_feed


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
        self.assertEqual(summary["status"], "configured")


if __name__ == "__main__":
    unittest.main()
