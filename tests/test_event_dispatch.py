import os
import unittest
from unittest.mock import patch

from meme_researcher.event_dispatch import dispatch_research_signal


class EventDispatchTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_missing_credentials_does_not_dispatch(self):
        with patch("meme_researcher.event_dispatch.urlopen") as mocked:
            self.assertFalse(dispatch_research_signal("test", "new launch"))
            mocked.assert_not_called()

    @patch.dict(os.environ, {"GITHUB_TOKEN": "token", "GITHUB_REPOSITORY": "owner/repo"}, clear=True)
    def test_dispatches_repository_event(self):
        class Response:
            status = 204
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        with patch("meme_researcher.event_dispatch.urlopen", return_value=Response()) as mocked:
            self.assertTrue(dispatch_research_signal("solana", "new pool"))
            request = mocked.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.github.com/repos/owner/repo/dispatches")
            self.assertEqual(request.get_method(), "POST")

    @patch.dict(os.environ, {"GITHUB_TOKEN": "token", "GITHUB_REPOSITORY": "owner/repo"}, clear=True)
    def test_dispatch_failure_is_non_fatal(self):
        from urllib.error import HTTPError
        with patch("meme_researcher.event_dispatch.urlopen", side_effect=HTTPError("https://api.github.com", 403, "forbidden", {}, None)):
            self.assertFalse(dispatch_research_signal("solana", "new pool"))


if __name__ == "__main__":
    unittest.main()
