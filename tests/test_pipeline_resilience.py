import unittest
from urllib.error import HTTPError, URLError

from meme_researcher.pipeline import _is_http_429


class ProviderRateLimitTests(unittest.TestCase):
    def test_only_explicit_http_429_opens_gecko_circuit(self):
        rate_limited = HTTPError("https://api.geckoterminal.com", 429, "Too Many Requests", {}, None)
        unavailable = HTTPError("https://api.geckoterminal.com", 503, "Unavailable", {}, None)
        network_error = URLError("temporary DNS failure")
        self.assertTrue(_is_http_429(rate_limited))
        self.assertFalse(_is_http_429(unavailable))
        self.assertFalse(_is_http_429(network_error))
        self.assertFalse(_is_http_429(RuntimeError("429 in message is not an HTTP status")) )


if __name__ == "__main__":
    unittest.main()
