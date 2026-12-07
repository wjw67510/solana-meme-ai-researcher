import unittest

from meme_researcher.socials import summarize_social_presence


class SocialPresenceTests(unittest.TestCase):
    def test_extracts_public_social_links_from_profile_and_pair(self):
        result = summarize_social_presence(
            [{"type": "twitter", "url": "https://x.com/example"},
             {"type": "telegram", "url": "https://t.me/example"}],
            {"websites": [{"url": "https://example.org"}],
             "socials": [{"platform": "discord", "handle": "https://discord.gg/example"},
                         {"platform": "github", "url": "https://github.com/example/project"}]},
        )
        self.assertEqual(result["social_links_count"], 5)
        self.assertEqual(result["x_url"], "https://x.com/example")
        self.assertEqual(result["telegram_url"], "https://t.me/example")
        self.assertEqual(result["discord_url"], "https://discord.gg/example")
        self.assertEqual(result["website_url"], "https://example.org")
        self.assertEqual(result["github_url"], "https://github.com/example/project")
        self.assertFalse(result["community_activity_verified"])
        self.assertIn("尚未核验", result["community_activity_status"])
        self.assertIsNone(result["x_followers"])
        self.assertIsNone(result["creator_launch_history"])

    def test_reused_project_links_are_flagged_as_investigation_lead_not_proof(self):
        from meme_researcher.socials import annotate_reused_social_links
        rows = [
            {"chain": "solana", "token_address": "MintA", "x_url": "https://x.com/sharedteam",
             "telegram_url": "https://t.me/sharedgroup", "website_url": "https://alpha-project.org"},
            {"chain": "bsc", "token_address": "0xMintB", "x_url": "https://x.com/sharedteam",
             "telegram_url": "https://t.me/sharedgroup", "website_url": "https://beta-project.org"},
        ]
        result = annotate_reused_social_links(rows)
        self.assertEqual(result["cluster_count"], 2)
        self.assertTrue(rows[0]["community_link_reuse_risk"])
        self.assertEqual(rows[0]["reused_social_links"][0]["token_count"], 2)
        self.assertIn("不是共同控制人结论", result["clusters"][0]["note"])

    def test_common_social_host_is_not_misclassified_as_a_reused_project_identity(self):
        from meme_researcher.socials import annotate_reused_social_links
        rows = [
            {"chain": "solana", "token_address": "MintA", "website_url": "https://linktr.ee/projecta"},
            {"chain": "solana", "token_address": "MintB", "website_url": "https://linktr.ee/projectb"},
        ]
        result = annotate_reused_social_links(rows)
        self.assertEqual(result["cluster_count"], 0)

    def test_reused_links_are_detected_across_scans_and_expire_after_30_days(self):
        import json
        import tempfile
        from pathlib import Path
        from meme_researcher.socials import annotate_reused_social_links

        with tempfile.TemporaryDirectory() as directory:
            history = Path(directory) / "links.jsonl"
            history.write_text(json.dumps({
                "chain": "solana", "token_address": "MintOld", "platform": "x",
                "url": "https://x.com/sharedteam", "observed_at": 1_000_000,
            }) + "\\n", encoding="utf-8")
            current = [{"chain": "bsc", "token_address": "0xNew",
                        "x_url": "https://x.com/sharedteam"}]
            result = annotate_reused_social_links(current, history, now_timestamp=1_000_100)
            self.assertEqual(result["cluster_count"], 1)
            self.assertTrue(current[0]["community_link_reuse_risk"])
            self.assertEqual(result["history_rows_loaded"], 1)

            expired = [{"chain": "bsc", "token_address": "0xLater",
                        "x_url": "https://x.com/sharedteam"}]
            result = annotate_reused_social_links(
                expired, history, now_timestamp=1_000_000 + 31 * 86400
            )
            self.assertEqual(result["cluster_count"], 0)
            self.assertFalse(expired[0]["community_link_reuse_risk"])

    def test_malformed_historical_social_rows_are_ignored(self):
        import tempfile
        from pathlib import Path
        from meme_researcher.socials import annotate_reused_social_links

        with tempfile.TemporaryDirectory() as directory:
            history = Path(directory) / "links.jsonl"
            history.write_text("{bad json}\\nnull\\n", encoding="utf-8")
            rows = [{"chain": "solana", "token_address": "MintA",
                     "x_url": "https://x.com/team"}]
            result = annotate_reused_social_links(rows, history, now_timestamp=1_000_000)
            self.assertEqual(result["cluster_count"], 0)
            self.assertEqual(result["history_rows_loaded"], 0)

    def test_missing_social_data_is_unknown_not_a_fake_zero(self):
        result = summarize_social_presence()
        self.assertEqual(result["social_links_count"], 0)
        self.assertIsNone(result["x_followers"])
        self.assertIsNone(result["creator_launch_history"])
        self.assertIn("未发现", result["social_status"])
        self.assertIn("无法核验", result["community_activity_status"])


if __name__ == "__main__":
    unittest.main()
