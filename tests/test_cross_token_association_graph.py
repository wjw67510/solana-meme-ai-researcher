import unittest

from meme_researcher.cross_token_wallets import build_cross_token_association_graph


class CrossTokenAssociationGraphTests(unittest.TestCase):
    def test_only_explicit_shared_funder_creates_cluster(self):
        rows = [
            {"chain": "solana", "token_address": "MINT-A", "wallet_address": "BUYER-1",
             "direct_funders": ["FUNDER-1"]},
            {"chain": "solana", "token_address": "MINT-B", "wallet_address": "BUYER-2",
             "direct_funders": ["FUNDER-1"]},
            {"chain": "solana", "token_address": "MINT-C", "wallet_address": "BUYER-3",
             "direct_funders": []},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["cluster_count"], 1)
        self.assertEqual(result["direct_funder_clusters"][0]["recipient_wallet_count"], 2)
        self.assertEqual(result["direct_funder_clusters"][0]["evidence"],
                         "explicit_direct_native_transfer_to_early_buyer")

    def test_same_token_co_buy_group_requires_same_explicit_funder(self):
        rows = [
            {"chain": "solana", "token_address": "MINT", "wallet_address": "A",
             "direct_funders": ["FUNDER"]},
            {"chain": "solana", "token_address": "MINT", "wallet_address": "B",
             "direct_funders": ["FUNDER"]},
            {"chain": "solana", "token_address": "MINT", "wallet_address": "C",
             "direct_funders": ["OTHER"]},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["same_token_group_count"], 1)
        self.assertEqual(result["same_token_early_buyer_groups"][0]["wallet_count"], 2)

    def test_chain_isolation_prevents_cross_chain_funder_link(self):
        rows = [
            {"chain": "solana", "token_address": "A", "wallet_address": "W1",
             "direct_funders": ["FUNDER"]},
            {"chain": "bsc", "token_address": "B", "wallet_address": "W2",
             "direct_funders": ["FUNDER"]},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["cluster_count"], 0)

    def test_no_timing_or_amount_similarity_inferred_as_link(self):
        rows = [
            {"chain": "solana", "token_address": "A", "wallet_address": "W1",
             "first_buy_timestamp": 100, "buy_amount": 10, "direct_funders": []},
            {"chain": "solana", "token_address": "B", "wallet_address": "W2",
             "first_buy_timestamp": 101, "buy_amount": 10, "direct_funders": []},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["cluster_count"], 0)
        self.assertEqual(result["same_token_group_count"], 0)


if __name__ == "__main__":
    unittest.main()
