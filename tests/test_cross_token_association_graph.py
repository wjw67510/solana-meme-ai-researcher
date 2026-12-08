import unittest

from meme_researcher.cross_token_wallets import build_cross_token_association_graph


def key(char):
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    raw = bytes([ord(char)]) * 32
    number = int.from_bytes(raw, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded
    leading = len(raw) - len(raw.lstrip(b"\\x00"))
    address = "1" * leading + encoded
    decoded = 0
    for item in address:
        decoded = decoded * 58 + alphabet.index(item)
    decoded_bytes = (decoded.bit_length() + 7) // 8 + leading
    assert decoded_bytes == 32
    return address


class CrossTokenAssociationGraphTests(unittest.TestCase):
    def test_only_explicit_shared_funder_creates_cluster(self):
        rows = [
            {"chain": "solana", "token_address": key("2"), "wallet_address": key("3"),
             "direct_funders": [key("4")]},
            {"chain": "solana", "token_address": key("5"), "wallet_address": key("6"),
             "direct_funders": [key("4")]},
            {"chain": "solana", "token_address": key("7"), "wallet_address": key("8"),
             "direct_funders": []},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["cluster_count"], 1)
        self.assertEqual(result["direct_funder_clusters"][0]["recipient_wallet_count"], 2)
        self.assertEqual(result["direct_funder_clusters"][0]["evidence"],
                         "explicit_direct_native_transfer_to_early_buyer")

    def test_same_token_co_buy_group_requires_same_explicit_funder(self):
        rows = [
            {"chain": "solana", "token_address": key("2"), "wallet_address": key("3"),
             "direct_funders": [key("4")]},
            {"chain": "solana", "token_address": key("2"), "wallet_address": key("5"),
             "direct_funders": [key("4")]},
            {"chain": "solana", "token_address": key("2"), "wallet_address": key("6"),
             "direct_funders": [key("7")]},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["same_token_group_count"], 1)
        self.assertEqual(result["same_token_early_buyer_groups"][0]["wallet_count"], 2)

    def test_chain_isolation_prevents_cross_chain_funder_link(self):
        shared_funder = "0x" + "a1" * 20
        rows = [
            {"chain": "ethereum", "token_address": "0x" + "1" * 40,
             "wallet_address": "0x" + "2" * 40, "direct_funders": [shared_funder]},
            {"chain": "base", "token_address": "0x" + "4" * 40,
             "wallet_address": "0x" + "5" * 40, "direct_funders": [shared_funder]},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["cluster_count"], 0)

    def test_no_timing_or_amount_similarity_inferred_as_link(self):
        rows = [
            {"chain": "solana", "token_address": key("2"), "wallet_address": key("3"),
             "first_buy_timestamp": 100, "buy_amount": 10, "direct_funders": []},
            {"chain": "solana", "token_address": key("4"), "wallet_address": key("5"),
             "first_buy_timestamp": 101, "buy_amount": 10, "direct_funders": []},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["cluster_count"], 0)
        self.assertEqual(result["same_token_group_count"], 0)

    def test_malformed_wallet_token_and_funder_addresses_are_ignored(self):
        rows = [
            {"chain": "solana", "token_address": "MINT-A", "wallet_address": key("3"),
             "direct_funders": [key("4")]},
            {"chain": "solana", "token_address": key("2"), "wallet_address": "BUYER-2",
             "direct_funders": [key("4")]},
            {"chain": "solana", "token_address": key("5"), "wallet_address": key("6"),
             "direct_funders": ["not-a-public-key"]},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["cluster_count"], 0)
        self.assertEqual(result["same_token_group_count"], 0)
        self.assertEqual(result["invalid_observation_rows"], 2)
        self.assertEqual(result["invalid_funder_addresses"], 1)


    def test_solana_addresses_must_decode_to_exactly_32_bytes_for_each_field(self):
        valid_token = key("2")
        valid_wallet = key("3")
        valid_funder = key("4")
        short_address = "2" * 32
        long_address = "z" * 44
        rows = [
            {"chain": "solana", "token_address": short_address, "wallet_address": valid_wallet,
             "direct_funders": [valid_funder]},
            {"chain": "solana", "token_address": valid_token, "wallet_address": long_address,
             "direct_funders": [valid_funder]},
            {"chain": "solana", "token_address": valid_token, "wallet_address": valid_wallet,
             "direct_funders": [short_address, long_address]},
            {"chain": "solana", "token_address": valid_token, "wallet_address": valid_wallet,
             "direct_funders": [valid_funder]},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["invalid_observation_rows"], 2)
        self.assertEqual(result["invalid_funder_addresses"], 2)
        self.assertEqual(result["cluster_count"], 0)
        self.assertEqual(result["same_token_group_count"], 0)

    def test_evm_addresses_require_42_character_hex_format(self):
        rows = [
            {"chain": "base", "token_address": "0x" + "1" * 40,
             "wallet_address": "0x" + "2" * 40, "direct_funders": ["0x" + "3" * 40]},
            {"chain": "base", "token_address": "0x" + "4" * 40,
             "wallet_address": "0xBAD", "direct_funders": ["0x" + "3" * 40]},
        ]
        result = build_cross_token_association_graph(rows)
        self.assertEqual(result["cluster_count"], 0)
        self.assertEqual(result["invalid_observation_rows"], 1)


if __name__ == "__main__":
    unittest.main()
