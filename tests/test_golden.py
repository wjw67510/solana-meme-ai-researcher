import tempfile
import unittest
from pathlib import Path
from meme_researcher.golden import update_golden_tracker

class GoldenTrackerTests(unittest.TestCase):
    def test_first_seen_and_peak_multiple_include_losers(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"golden.json"
            first=update_golden_tracker(path,[{"chain":"solana","token_address":"A","token_symbol":"AAA","market_cap_usd":10000}], "2026-12-06T00:00:00+00:00")
            self.assertEqual(first["new_tokens"],1)
            self.assertEqual(first["top_10_24h"],[])
            self.assertEqual(first["awaiting_followup_count_24h"],1)
            second=update_golden_tracker(path,[{"chain":"solana","token_address":"A","token_symbol":"AAA","market_cap_usd":50000},{"chain":"bsc","token_address":"B","token_symbol":"BBB","fdv_usd":20000}], "2026-12-06T00:30:00+00:00")
            self.assertEqual(second["new_tokens"],1)
            self.assertEqual(second["top_10_24h"][0]["peak_multiple"],5.0)
            self.assertEqual(second["top_10_24h"][0]["current_multiple"],5.0)
            self.assertEqual(second["top_10_24h"][0]["metric"],"market_cap")
            self.assertEqual(second["observed_count_24h"],1)
            self.assertEqual(second["awaiting_followup_count_24h"],1)
            third=update_golden_tracker(path,[{"chain":"base","token_address":"0xBase","token_symbol":"BASE","market_cap_usd":30000,"risk_flags":["流动性偏低"]}], "2026-12-06T01:00:00+00:00")
            self.assertEqual(third["tracked_tokens"],3)
            stored=__import__("json").loads(path.read_text(encoding="utf-8"))["tokens"]["base:0xbase"]
            self.assertEqual(stored["risk_flags"],["流动性偏低"])

if __name__ == "__main__":
    unittest.main()
