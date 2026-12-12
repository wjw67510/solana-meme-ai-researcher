import unittest

from meme_researcher.pipeline import (
    homepage_whitelist_candidates,
    is_homepage_whitelist_candidate,
)


class HomepageWhitelistGateTests(unittest.TestCase):
    def test_ave_homepage_board_is_eligible(self):
        self.assertTrue(is_homepage_whitelist_candidate({"ave_source_topics": ["hot"]}))
        self.assertTrue(is_homepage_whitelist_candidate({"ave_discovery_boards": ["gainer"]}))

    def test_gmgn_homepage_exact_match_is_eligible(self):
        self.assertTrue(is_homepage_whitelist_candidate({"gmgn_trending": True}))

    def test_binance_web3_homepage_boards_are_eligible(self):
        self.assertTrue(is_homepage_whitelist_candidate({"binance_web3_boards": ["trending_5m"]}))
        self.assertTrue(is_homepage_whitelist_candidate({"binance_web3_trending": True}))

    def test_coinwings_requires_explicit_homepage_provenance(self):
        self.assertTrue(is_homepage_whitelist_candidate({"coinwings_homepage_listed": True}))
        self.assertTrue(is_homepage_whitelist_candidate({"coinwings_homepage_boards": ["trending"]}))
        self.assertFalse(is_homepage_whitelist_candidate({"sources": ["CoinWings"]}))

    def test_new_pool_and_generic_sources_cannot_qualify(self):
        rows = [
            {"chain": "solana", "token_address": "dex-only", "sources": ["DexScreener"]},
            {"chain": "solana", "token_address": "gecko-only", "gecko_new_pool": True},
            {"chain": "solana", "token_address": "launch-only", "sources": ["Launchpad"]},
            {"chain": "solana", "token_address": "gecko-trending", "gecko_trending_pool": True},
        ]
        self.assertEqual(homepage_whitelist_candidates(rows), [])

    def test_mixed_results_keep_only_homepage_listed_rows(self):
        ave = {"chain": "solana", "token_address": "ave", "ave_source_topics": ["meme"]}
        gmgn = {"chain": "solana", "token_address": "gmgn", "gmgn_trending": True}
        dex = {"chain": "solana", "token_address": "dex", "sources": ["DexScreener"]}
        self.assertEqual(homepage_whitelist_candidates([ave, gmgn, dex]), [ave, gmgn])

    def test_source_name_alone_is_not_homepage_evidence(self):
        self.assertFalse(is_homepage_whitelist_candidate({"sources": ["AVE", "GMGN"]}))
        self.assertFalse(is_homepage_whitelist_candidate({"ave_market_crosscheck_status": "matched_exact_token_pool"}))


if __name__ == "__main__":
    unittest.main()
