import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timezone

from meme_researcher.x_social import collect_x_mentions, load_x_watch_feeds, parse_x_rss_feed, update_x_post_performance, summarize_x_account_performance, load_x_followup_targets, extract_post_token_refs, load_recent_x_launch_leads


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
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["handle"], "elonmusk")
        self.assertEqual(rows[0]["feed_url"], "https://rss.example/feed")
        self.assertEqual(rows[0]["source_group"], "custom_watchlist")
        self.assertEqual(rows[0]["identity_status"], "watchlist_only_not_verified")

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


    def test_disclosed_and_unmarked_mentions_are_separated_without_claiming_community_activity(self):
        paid_xml = f"""<rss><channel><item><title>Sponsored coverage of {MINT}</title>
        <link>https://x.com/paidsource/status/1</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item></channel></rss>"""
        unmarked_xml = f"""<rss><channel><item><title>Research note mentions {MINT}</title>
        <link>https://x.com/observer/status/2</link>
        <pubDate>Sun, 06 Dec 2026 16:01:00 GMT</pubDate></item></channel></rss>"""
        candidate = {"chain": "solana", "token_address": MINT, "research_score": 88}
        collect_x_mentions(
            [candidate],
            feeds=[
                {"handle": "paidsource", "feed_url": "https://rss.example/paid"},
                {"handle": "observer", "feed_url": "https://rss.example/observer"},
            ],
            fetcher=lambda url: paid_xml if url.endswith("/paid") else unmarked_xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        quality = candidate["x_mention_quality"]
        self.assertEqual(quality["matched_watchlist_accounts"], 2)
        self.assertEqual(quality["disclosure_flagged_accounts"], 1)
        self.assertEqual(quality["accounts_without_detected_disclosure_marker"], 1)
        self.assertFalse(quality["community_activity_verified"])
        self.assertIn("不等于自然推荐", quality["note"])
        self.assertEqual(candidate["research_score"], 88)

    def test_default_watchlist_includes_public_market_accounts(self):
        feeds = load_x_watch_feeds(None)
        handles = {item["handle"] for item in feeds}
        self.assertIn("elonmusk", handles)
        self.assertIn("cz_binance", handles)
        self.assertIn("vitalikbuterin", handles)
        self.assertTrue(all(item["feed_url"].startswith("https://") for item in feeds))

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


    def test_tracked_token_is_rechecked_after_it_leaves_current_candidates(self):
        post = {
            "handle": "example",
            "url": "https://x.com/example/status/5",
            "published_at": "2026-12-06T15:55:00+00:00",
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x_post_performance.json"
            first_now = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)
            first = [{"chain": "solana", "token_address": MINT, "price_usd": "1.0", "x_mention_posts": [post]}]
            update_x_post_performance(first, path, now=first_now)
            targets = load_x_followup_targets(path, now=first_now)
            self.assertEqual(targets, [{"chain": "solana", "token_address": MINT}])

            later = datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc)
            summary = update_x_post_performance(
                [], path, now=later,
                price_updates=[{"chain": "solana", "token_address": MINT, "price_usd": "1.2"}],
            )
            self.assertEqual(summary["followup_price_updates_applied"], 1)
            state = json.loads(path.read_text(encoding="utf-8"))
            record = next(iter(state["posts"].values()))
            self.assertAlmostEqual(record["forward_returns"]["5m"]["return_pct"], 20.0, places=3)


    def test_solana_base58_contract_matching_is_case_sensitive(self):
        post_mint = "A" * 32
        candidate_mint = "a" * 32
        xml = f"""<rss><channel><item><title>Watching {post_mint}</title>
        <link>https://x.com/example/status/6</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate>
        </item></channel></rss>"""
        candidate = {"chain": "solana", "token_address": candidate_mint}
        collect_x_mentions(
            [candidate],
            feeds=[{"handle": "example", "feed_url": "https://rss.example/feed"}],
            fetcher=lambda _: xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(candidate["x_mention_count"], 0)


    def test_default_watchlist_has_multiple_public_rss_mirrors(self):
        feeds = load_x_watch_feeds(None)
        self.assertEqual(len(feeds), 15)
        for feed in feeds:
            self.assertIn("hub.slarker.me", feed["feed_url"])
            self.assertEqual(len(feed["fallback_urls"]), 2)
            self.assertTrue(all(url.startswith("https://") for url in feed["fallback_urls"]))
        self.assertTrue(all(feed["identity_status"] == "watchlist_only_not_verified" for feed in feeds))
        groups = {feed["source_group"] for feed in feeds}
        self.assertIn("ecosystem_official", groups)
        self.assertIn("public_figure", groups)
        self.assertIn("onchain_research", groups)
        handles = {feed["handle"] for feed in feeds}
        self.assertTrue({"base", "bnbchain", "solanafndn", "raydium", "four_meme_", "toly", "a1lon9"}.issubset(handles))

    def test_x_feed_falls_back_when_primary_mirror_returns_404(self):
        xml = f"""<rss><channel><item><title>New token {MINT}</title>
        <link>https://x.com/example/status/7</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate>
        </item></channel></rss>"""
        calls = []
        def fetch(url):
            calls.append(url)
            if "primary.example" in url:
                raise RuntimeError("HTTP 404")
            return xml
        candidate = {"chain": "solana", "token_address": MINT}
        summary = collect_x_mentions(
            [candidate],
            feeds=[{
                "handle": "example",
                "feed_url": "https://primary.example/twitter/user/example",
                "fallback_urls": ["https://backup.example/twitter/user/example"],
            }],
            fetcher=fetch,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(summary["status"], "connected_with_fallbacks")
        self.assertEqual(summary["feeds_successful"], 1)
        self.assertEqual(summary["fallbacks_used"], 1)
        self.assertEqual(candidate["x_mention_count"], 1)
        self.assertEqual(len(calls), 2)

    def test_all_x_feed_mirrors_failed_is_reported_unavailable(self):
        summary = collect_x_mentions(
            [],
            feeds=[{
                "handle": "example",
                "feed_url": "https://primary.example/feed",
                "fallback_urls": ["https://backup.example/feed"],
            }],
            fetcher=lambda _: (_ for _ in ()).throw(RuntimeError("HTTP 404")),
        )
        self.assertEqual(summary["status"], "unavailable")
        self.assertEqual(summary["feeds_successful"], 0)
        self.assertEqual(len(summary["errors"]), 1)


    def test_rss_link_text_is_parsed_when_href_is_absent(self):
        xml = f"""<rss><channel><item><title>Watching {MINT}</title>
        <link>https://x.com/example/status/rss-text</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item></channel></rss>"""
        posts = parse_x_rss_feed(xml, "example", now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc))
        self.assertEqual(posts[0]["url"], "https://x.com/example/status/rss-text")

    def test_newest_post_is_selected_per_account_not_feed_order(self):
        xml = f"""<rss><channel>
        <item><title>Older {MINT}</title><link>https://x.com/example/status/old</link><pubDate>Sun, 06 Dec 2026 15:50:00 GMT</pubDate></item>
        <item><title>Newer {MINT}</title><link>https://x.com/example/status/new</link><pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item>
        </channel></rss>"""
        candidate = {"chain": "solana", "token_address": MINT}
        collect_x_mentions([candidate], feeds=[{"handle": "example", "feed_url": "https://rss.example/feed"}], fetcher=lambda _: xml, now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc))
        self.assertTrue(candidate["x_mention_posts"][0]["url"].endswith("/new"))

    def test_all_rss_mirrors_failed_is_not_reported_as_active(self):
        summary = collect_x_mentions([], feeds=[{"handle": "example", "feed_url": "https://rss.example/feed"}], fetcher=lambda _: (_ for _ in ()).throw(RuntimeError("HTTP 404")), now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc))
        self.assertEqual(summary["status"], "unavailable")
        self.assertEqual(summary["feeds_succeeded"], 0)

    def test_disclosure_is_aggregated_across_older_posts_for_same_account(self):
        xml = f"""<rss><channel>
        <item><title>Sponsored research about {MINT}</title>
        <link>https://x.com/example/status/paid</link>
        <pubDate>Sun, 06 Dec 2026 15:55:00 GMT</pubDate></item>
        <item><title>Unmarked later post about {MINT}</title>
        <link>https://x.com/example/status/latest</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item>
        </channel></rss>"""
        candidate = {"chain": "solana", "token_address": MINT}
        collect_x_mentions(
            [candidate],
            feeds=[{"handle": "example", "feed_url": "https://rss.example/feed"}],
            fetcher=lambda _: xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        quality = candidate["x_mention_quality"]
        self.assertEqual(candidate["x_mention_posts"][0]["url"], "https://x.com/example/status/latest")
        self.assertEqual(quality["disclosure_flagged_handles"], ["example"])
        self.assertEqual(quality["unmarked_handles"], [])
        self.assertEqual(quality["latest_post_unmarked_handles"], ["example"])
        self.assertEqual(quality["disclosure_scope"], "all_matching_posts_in_current_monitoring_window")


    def test_all_feed_failures_are_unknown_not_zero_and_differ_from_empty_success(self):
        feeds = [{"handle": "example", "feed_url": "https://rss.example/feed"}]
        failed_candidate = {"chain": "solana", "token_address": MINT}
        failed = collect_x_mentions(
            [failed_candidate], feeds=feeds,
            fetcher=lambda _: (_ for _ in ()).throw(RuntimeError("HTTP 503")),
        )
        self.assertEqual(failed_candidate["x_mention_quality"]["status"], "source_unavailable")
        self.assertEqual(failed_candidate["x_mention_quality"]["source_status"], "unavailable")
        self.assertIsNone(failed_candidate["x_mention_count"])
        self.assertIsNone(failed_candidate["x_mention_quality"]["matched_watchlist_accounts"])

        empty_candidate = {"chain": "solana", "token_address": MINT}
        empty = collect_x_mentions([empty_candidate], feeds=feeds, fetcher=lambda _: "<rss><channel /></rss>")
        self.assertEqual(empty_candidate["x_mention_quality"]["status"], "no_exact_contract_mention")
        self.assertEqual(empty_candidate["x_mention_quality"]["source_status"], "active")
        self.assertEqual(empty_candidate["x_mention_count"], 0)
        self.assertNotEqual(failed_candidate["x_mention_quality"]["status"], empty_candidate["x_mention_quality"]["status"])


    def test_text_signal_parser_requires_cashtag_and_explicit_intent(self):
        xml = """<rss><channel>
        <item><title>$MOON just launched a new token</title><link>https://x.com/example/status/launch</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item>
        <item><title>$MOON looks interesting</title><link>https://x.com/example/status/vague</link>
        <pubDate>Sun, 06 Dec 2026 16:01:00 GMT</pubDate></item>
        </channel></rss>"""
        default = parse_x_rss_feed(
            xml, "example",
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        expanded = parse_x_rss_feed(
            xml, "example",
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
            include_text_signals=True,
        )
        self.assertEqual(default, [])
        self.assertEqual(len(expanded), 1)
        self.assertEqual(expanded[0]["cashtags"], ["MOON"])
        self.assertEqual(expanded[0]["signal_kind"], "new_launch")

    def test_unique_cashtag_signal_is_separate_from_exact_address_mentions(self):
        xml = """<rss><channel><item><title>$MOON is a new token launch I am watching</title>
        <link>https://x.com/founder/status/moon</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item></channel></rss>"""
        candidate = {
            "chain": "solana", "token_address": MINT, "token_symbol": "MOON",
            "research_score": 91,
        }
        summary = collect_x_mentions(
            [candidate],
            feeds=[{
                "handle": "founder", "feed_url": "https://rss.example/founder",
                "source_group": "public_figure", "source_role": "项目创始人",
            }],
            fetcher=lambda _: xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(candidate["x_mention_count"], 0)
        self.assertEqual(candidate["x_mention_posts"], [])
        self.assertEqual(candidate["x_public_signal_count"], 1)
        signal = candidate["x_public_signal_posts"][0]
        self.assertEqual(signal["match_method"], "unique_cashtag_plus_explicit_language")
        self.assertEqual(signal["match_confidence"], "medium_cashtag_match")
        self.assertEqual(signal["source_role"], "项目创始人")
        self.assertEqual(signal["identity_status"], "watchlist_only_not_verified")
        self.assertEqual(summary["cashtag_signal_matches"], 1)
        self.assertEqual(summary["signal_counts"]["new_launch"], 1)
        self.assertEqual(candidate["research_score"], 91)

    def test_ambiguous_cashtag_across_candidates_is_not_assigned(self):
        xml = """<rss><channel><item><title>$MOON is bullish and I am buying</title>
        <link>https://x.com/observer/status/moon</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item></channel></rss>"""
        candidates = [
            {"chain": "solana", "token_address": MINT, "token_symbol": "MOON"},
            {"chain": "base", "token_address": "0x1111111111111111111111111111111111111111", "token_symbol": "MOON"},
        ]
        collect_x_mentions(
            candidates,
            feeds=[{"handle": "observer", "feed_url": "https://rss.example/observer"}],
            fetcher=lambda _: xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(candidates[0]["x_public_signal_count"], 0)
        self.assertEqual(candidates[1]["x_public_signal_count"], 0)

    def test_exact_contract_launch_post_is_classified_as_a_public_signal(self):
        xml = f"""<rss><channel><item><title>New token launch {MINT}</title>
        <link>https://x.com/official/status/exact-launch</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item></channel></rss>"""
        candidate = {"chain": "solana", "token_address": MINT, "token_symbol": "EXACT"}
        collect_x_mentions(
            [candidate],
            feeds=[{"handle": "official", "feed_url": "https://rss.example/official", "source_group": "ecosystem_official"}],
            fetcher=lambda _: xml,
            now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
        )
        self.assertEqual(candidate["x_mention_count"], 1)
        self.assertEqual(candidate["x_public_signal_count"], 1)
        self.assertEqual(candidate["x_public_signal_posts"][0]["match_method"], "exact_contract_address")
        self.assertEqual(candidate["x_public_signal_posts"][0]["signal_kind"], "new_launch")


    def test_extracts_solana_launch_mint_from_post_link(self):
        refs = extract_post_token_refs(
            "New token launch just went live",
            f"https://pump.fun/coin/{MINT}",
        )
        self.assertEqual(refs, [{"chain": "solana", "token_address": MINT}])

    def test_evm_public_post_requires_one_unambiguous_chain(self):
        address = "0x1111111111111111111111111111111111111111"
        base = extract_post_token_refs("New token launch on Base chain", f"https://example.com/token/{address}")
        unknown = extract_post_token_refs("New token launch now live", f"https://example.com/token/{address}")
        ambiguous = extract_post_token_refs("New token on Base and BNB Chain", f"https://example.com/token/{address}")
        self.assertEqual(base, [{"chain": "base", "token_address": address}])
        self.assertEqual(unknown, [])
        self.assertEqual(ambiguous, [])

    def test_public_launch_post_is_queued_for_next_market_enrichment_cycle(self):
        xml = f"""<rss><channel><item>
        <title>New token launch on Solana {MINT}</title>
        <link>https://x.com/founder/status/new-token</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate>
        </item></channel></rss>"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x_public_launch_leads.json"
            candidate = {"chain": "solana", "token_address": MINT, "token_symbol": "MOON"}
            summary = collect_x_mentions(
                [candidate],
                feeds=[{
                    "handle": "founder", "feed_url": "https://rss.example/founder",
                    "source_group": "public_figure", "source_role": "项目创始人",
                }],
                fetcher=lambda _: xml,
                now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
                launch_leads_path=path,
            )
            leads = load_recent_x_launch_leads(
                path, now=datetime(2026, 12, 6, 16, 6, tzinfo=timezone.utc),
                max_age_hours=2,
            )
        self.assertEqual(summary["launch_lead_queue"]["new_post_leads"], 1)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["chain"], "solana")
        self.assertEqual(leads[0]["token_address"], MINT)
        self.assertEqual(leads[0]["social_signal_handle"], "founder")
        self.assertEqual(leads[0]["social_signal_kind"], "new_launch")
        self.assertIsNone(leads[0]["launchpad_created_at"])
        self.assertIn("不是代币创建时间", leads[0]["social_signal_creation_time_note"])

    def test_old_or_non_launch_social_posts_do_not_enter_early_launch_queue(self):
        xml = f"""<rss><channel>
        <item><title>We are bullish on {MINT}</title>
        <link>https://x.com/founder/status/bullish</link>
        <pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate></item>
        </channel></rss>"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x_public_launch_leads.json"
            candidate = {"chain": "solana", "token_address": MINT}
            collect_x_mentions(
                [candidate],
                feeds=[{"handle": "founder", "feed_url": "https://rss.example/founder"}],
                fetcher=lambda _: xml,
                now=datetime(2026, 12, 6, 16, 5, tzinfo=timezone.utc),
                launch_leads_path=path,
            )
            leads = load_recent_x_launch_leads(
                path, now=datetime(2026, 12, 6, 19, 0, tzinfo=timezone.utc),
                max_age_hours=2,
            )
        self.assertEqual(leads, [])


    def test_environment_watchlist_extends_defaults_instead_of_replacing_them(self):
        custom = json.dumps([{
            "handle": "customfounder",
            "feed_url": "https://rss.example/customfounder",
            "source_group": "public_figure",
            "source_role": "自定义项目创始人",
        }])
        with patch.dict("os.environ", {"X_WATCH_FEEDS_JSON": custom}):
            feeds = load_x_watch_feeds(None)
        handles = {row["handle"] for row in feeds}
        self.assertIn("elonmusk", handles)
        self.assertIn("solana", handles)
        self.assertIn("customfounder", handles)
        self.assertLessEqual(len(feeds), 30)


if __name__ == "__main__":
    unittest.main()
