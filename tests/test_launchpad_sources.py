import unittest

from meme_researcher.launchpad_sources import (
    discover_clanker,
    discover_bags_launches,
    discover_moonshot_new,
    discover_raydium_launchlab,
    discover_letsbonk_launches,
    discover_launchpad_tokens,
)


class LaunchpadSourceTests(unittest.TestCase):
    def test_clanker_uses_public_base_and_ethereum_launch_ledger(self):
        calls = []

        def fake_get_json(url):
            calls.append(url)
            return {"data": [
                {"contract_address": "0xABC", "name": "Alpha", "symbol": "ALP", "deployed_at": 1790000000},
                {"contract_address": "0xDEF", "name": "Beta", "symbol": "BET"},
            ]}

        base = discover_clanker(fake_get_json, "base", limit=10)
        eth = discover_clanker(fake_get_json, "ethereum", limit=10)

        self.assertEqual([x["token_address"] for x in base], ["0xABC", "0xDEF"])
        self.assertTrue(all(x["chain"] == "base" for x in base))
        self.assertTrue(all(x["launchpad"] == "Clanker" for x in base))
        self.assertTrue(any("chainId=8453" in url for url in calls))
        self.assertTrue(any("chainId=1" in url for url in calls))
        self.assertEqual(len(eth), 2)

    def test_raydium_launchlab_normalizes_nested_new_mints(self):
        def fake_get_json(url):
            self.assertEqual(url, "https://launch-mint-v1.raydium.io/get/list?sort=new")
            return {"success": True, "data": {"rows": [
                {"mint": "MintOne", "name": "One", "symbol": "ONE", "createTime": 1790000000},
                {"mint": "MintTwo", "name": "Two", "symbol": "TWO"},
            ]}}

        rows = discover_raydium_launchlab(fake_get_json, limit=10)
        self.assertEqual([x["token_address"] for x in rows], ["MintOne", "MintTwo"])
        self.assertTrue(all(x["chain"] == "solana" for x in rows))
        self.assertTrue(all(x["launchpad"] == "Raydium LaunchLab" for x in rows))

    def test_letsbonk_uses_dedicated_bonk_index_not_generic_launchlab_feed(self):
        def fake_get_json(url):
            self.assertTrue(url.startswith("https://launch-mint-v1.raydium.io/get/list-bonk-custom?"))
            return {"success": True, "data": {"rows": [
                {"mint": "BonkMint", "name": "Bonk launch", "symbol": "BONK", "creator": "CreatorWallet", "launchWallet": "LaunchWallet"},
            ]}}

        rows = discover_letsbonk_launches(fake_get_json, limit=10)
        self.assertEqual([x["token_address"] for x in rows], ["BonkMint"])
        self.assertEqual(rows[0]["launchpad"], "LetsBonk")
        self.assertEqual(rows[0]["creator_address"], "CreatorWallet")
        self.assertEqual(rows[0]["launch_wallet"], "LaunchWallet")

    def test_moonshot_new_view_is_direct_sol_source(self):
        calls = []

        def fake_get_json(url):
            calls.append(url)
            return {"data": [
                {"tokenAddress": "MoonMint1", "name": "Moon One", "symbol": "MOON"},
                {"tokenAddress": "MoonMint2", "name": "Moon Two", "symbol": "M2"},
            ]}

        rows = discover_moonshot_new(fake_get_json, limit=10)
        self.assertEqual([x["token_address"] for x in rows], ["MoonMint1", "MoonMint2"])
        self.assertTrue(all(x["chain"] == "solana" for x in rows))
        self.assertTrue(all(x["launchpad"] == "Moonshot" for x in rows))
        self.assertEqual(calls, ["https://api.moonshot.cc/tokens/v1/new/solana"])

    def test_bags_public_launch_feed_normalizes_solana_mints(self):
        def fake_get_json(url):
            self.assertTrue(url.startswith('https://data-api.bags.fm/v2/launches?'))
            return {'launches': [{'mint': 'BagsMint', 'name': 'Bags Coin', 'symbol': 'BAGS'}]}

        rows = discover_bags_launches(fake_get_json, limit=10)
        self.assertEqual([row['token_address'] for row in rows], ['BagsMint'])
        self.assertEqual(rows[0]['chain'], 'solana')
        self.assertEqual(rows[0]['launchpad'], 'Bags')
    def test_source_failures_are_reported_without_fabricating_rows(self):
        rows, counts, errors = discover_launchpad_tokens(
            lambda url: (_ for _ in ()).throw(RuntimeError("offline")),
            limit=10,
        )
        self.assertEqual(rows, [])
        self.assertEqual(counts["raydium_launchlab"], 0)
        self.assertEqual(counts["letsbonk_solana"], 0)
        self.assertEqual(counts["clanker_base"], 0)
        self.assertEqual(counts["clanker_ethereum"], 0)
        self.assertEqual(counts["moonshot_solana"], 0)
        self.assertEqual(counts["flaunch_base"], 0)
        self.assertEqual(counts["bags_solana"], 0)
        self.assertEqual(len(errors), 7)


if __name__ == "__main__":
    unittest.main()
