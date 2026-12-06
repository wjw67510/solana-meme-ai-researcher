import unittest

from meme_researcher.flap_stream import format_launch_event


class FlapStreamEventTests(unittest.TestCase):
    def test_formats_new_launch_with_tax_and_full_contract(self):
        event = {
            "type": "new_launch", "protocol": "FLAP",
            "token": "0x1234567890abcdef", "name": "Example", "symbol": "EX",
            "timestamp": 1796550000, "tokenType": "tax_v3",
            "quoteToken": "BNB", "buyTaxBps": 500, "sellTaxBps": 1200,
            "creator": "0xcreator"
        }
        detail, address = format_launch_event(event)
        self.assertEqual(address, "0x1234567890abcdef")
        self.assertIn("$EX", detail)
        self.assertIn("买税 5.00% / 卖税 12.00%", detail)
        self.assertIn("dexscreener.com/bsc/0x1234567890abcdef", detail)
        self.assertIn("不代表已有买盘", detail)

    def test_ignores_unknown_event_and_missing_contract(self):
        self.assertIsNone(format_launch_event({"type": "buy", "protocol": "FLAP", "token": "0xabc"}))
        self.assertIsNone(format_launch_event({"type": "new_launch", "protocol": "FLAP"}))

    def test_formats_graduation(self):
        detail, address = format_launch_event({
            "type": "graduated", "protocol": "PANCAKESWAP",
            "launchpad": "FOURMEME", "token": "0xdef", "symbol": "MIG",
            "pool": "0xpool"
        })
        self.assertEqual(address, "0xdef")
        self.assertIn("已迁移到 PancakeSwap", detail)
        self.assertIn("来源 FOURMEME", detail)


if __name__ == "__main__":
    unittest.main()
