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

    def test_missing_social_data_is_unknown_not_a_fake_zero(self):
        result = summarize_social_presence()
        self.assertEqual(result["social_links_count"], 0)
        self.assertIsNone(result["x_followers"])
        self.assertIsNone(result["creator_launch_history"])
        self.assertIn("未发现", result["social_status"])
        self.assertIn("无法核验", result["community_activity_status"])


if __name__ == "__main__":
    unittest.main()
