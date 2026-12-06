import unittest

from meme_researcher.socials import summarize_social_presence


class SocialPresenceTests(unittest.TestCase):
    def test_extracts_public_social_links_from_profile_and_pair(self):
        result = summarize_social_presence(
            [{"type": "twitter", "url": "https://x.com/example"},
             {"type": "telegram", "url": "https://t.me/example"}],
            {"websites": [{"url": "https://example.org"}],
             "socials": [{"platform": "discord", "handle": "https://discord.gg/example"}]},
        )
        self.assertEqual(result["social_links_count"], 4)
        self.assertEqual(result["x_url"], "https://x.com/example")
        self.assertEqual(result["telegram_url"], "https://t.me/example")
        self.assertEqual(result["discord_url"], "https://discord.gg/example")
        self.assertEqual(result["website_url"], "https://example.org")
        self.assertIsNone(result["x_followers"])
        self.assertIsNone(result["creator_launch_history"])

    def test_missing_social_data_is_unknown_not_a_fake_zero(self):
        result = summarize_social_presence()
        self.assertEqual(result["social_links_count"], 0)
        self.assertIsNone(result["x_followers"])
        self.assertIsNone(result["creator_launch_history"])
        self.assertIn("未发现", result["social_status"])


if __name__ == "__main__":
    unittest.main()
