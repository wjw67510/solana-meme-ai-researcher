import unittest

from meme_researcher.security_fallbacks import fetch_goplus_security


class GoPlusLpHolderCoverageTests(unittest.TestCase):
    @staticmethod
    def _row(lp_holders):
        return {
            "is_honeypot": "0",
            "cannot_buy": "0",
            "cannot_sell_all": "0",
            "is_blacklisted": "0",
            "is_mintable": "0",
            "hidden_owner": "0",
            "can_take_back_ownership": "0",
            "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": "0.01"} for _ in range(10)],
            "lp_holders": lp_holders,
        }

    @classmethod
    def _fetch(cls, lp_holders):
        address = "0xLP-holder-test"
        row = cls._row(lp_holders)
        return fetch_goplus_security(
            "base", address,
            lambda _url, timeout=15: {"code": 1, "result": {address: row}},
        )["normalized"]["lp_holder_analysis"]

    def test_complete_coverage_requires_every_percentage_and_lock_state(self):
        analysis = self._fetch([
            {"percent": "0.95", "is_locked": "1"},
            {"percent": "0.05", "is_locked": "0"},
        ])
        self.assertTrue(analysis["lock_coverage_complete"])
        self.assertEqual(analysis["lock_coverage_rows"], 2)
        self.assertEqual(analysis["invalid_percentage_rows"], 0)
        self.assertEqual(analysis["invalid_lock_state_rows"], 0)
        self.assertAlmostEqual(analysis["locked_lp_share_pct"], 95.0)

    def test_unknown_lock_state_does_not_count_as_unlocked_or_complete(self):
        analysis = self._fetch([
            {"percent": "0.95", "is_locked": "1"},
            {"percent": "0.05", "is_locked": "unknown"},
        ])
        self.assertFalse(analysis["lock_coverage_complete"])
        self.assertEqual(analysis["invalid_lock_state_rows"], 1)
        self.assertIsNone(analysis["locked_lp_share_pct"])

    def test_undocumented_lock_encodings_remain_unknown(self):
        for raw_lock in ("true", "yes", "1.0", "0.0", 1.0, 0.0):
            with self.subTest(raw_lock=raw_lock):
                analysis = self._fetch([
                    {"percent": "0.95", "is_locked": raw_lock},
                    {"percent": "0.05", "is_locked": "0"},
                ])
                self.assertFalse(analysis["lock_coverage_complete"])
                self.assertEqual(analysis["invalid_lock_state_rows"], 1)
                self.assertIsNone(analysis["locked_lp_share_pct"])

    def test_malformed_or_out_of_range_lp_percentages_invalidate_coverage(self):
        for raw_pct in ("unknown", True, "-0.01", "1.01", "NaN", "Infinity"):
            with self.subTest(raw_pct=raw_pct):
                analysis = self._fetch([
                    {"percent": "0.95", "is_locked": "1"},
                    {"percent": raw_pct, "is_locked": "0"},
                ])
                self.assertFalse(analysis["lock_coverage_complete"])
                self.assertEqual(analysis["invalid_percentage_rows"], 1)
                self.assertIsNone(analysis["locked_lp_share_pct"])

    def test_lp_holder_aggregate_above_total_supply_is_incomplete(self):
        analysis = self._fetch([
            {"percent": "0.75", "is_locked": "1"},
            {"percent": "0.35", "is_locked": "1"},
        ])
        self.assertTrue(analysis["invalid_aggregate_total"])
        self.assertFalse(analysis["lock_coverage_complete"])
        self.assertIsNone(analysis["locked_lp_share_pct"])


if __name__ == "__main__":
    unittest.main()
