import unittest

from meme_researcher.ave import _normalize_lock_percent, summarize_contract_risk
from meme_researcher.decision import (
    _critical_security_blockers,
    _invalid_numeric_observations,
    _liquidity_exit_control_blockers,
)


class MultiChainLpRiskGuardTests(unittest.TestCase):
    def test_ave_zero_lock_is_preserved_as_zero_not_unknown(self):
        summary = summarize_contract_risk({
            "locked_percent": "0",
            "is_lp_not_locked": True,
            "risk_score": "55",
            "err_code": "0",
        })
        self.assertEqual(summary["ave_lp_locked_pct"], 0.0)
        self.assertEqual(summary["ave_lp_lock_source"], "locked_percent")
        self.assertEqual(summary["ave_risk_score_pct"], 55.0)

    def test_ave_lock_fraction_and_percent_are_normalized(self):
        self.assertEqual(_normalize_lock_percent("0.8"), 80.0)
        self.assertEqual(_normalize_lock_percent("80"), 80.0)
        self.assertEqual(_normalize_lock_percent("0"), 0.0)
        self.assertIsNone(_normalize_lock_percent("unknown"))

    def test_ave_zero_lp_lock_blocks_evm_even_when_other_provider_reports_locked(self):
        blockers = _liquidity_exit_control_blockers({
            "chain": "bsc",
            "ave_lp_locked_pct": 0,
            "goplus_lp_holder_analysis": {
                "locked_lp_share_pct": 100,
                "lock_coverage_complete": True,
            },
        })
        self.assertTrue(any("AVE LP锁仓比例仅 0.0%" in item for item in blockers))

    def test_ave_zero_lp_lock_blocks_solana_too(self):
        blockers = _liquidity_exit_control_blockers({
            "chain": "solana",
            "ave_lp_locked_pct": 0,
            "rugcheck_lp_locked_pct": 100,
        })
        self.assertTrue(any("AVE LP锁仓比例仅 0.0%" in item for item in blockers))

    def test_ave_risk_score_50_or_higher_is_a_hard_block(self):
        blockers = _critical_security_blockers({"ave_risk_score_pct": 55})
        self.assertTrue(any("硬阈值50" in item for item in blockers))

    def test_top_ten_concentration_above_50_percent_is_a_hard_block(self):
        blockers = _liquidity_exit_control_blockers({
            "chain": "bsc",
            "goplus_lp_holder_analysis": {
                "locked_lp_share_pct": 100,
                "lock_coverage_complete": True,
            },
            "ave_top10_holder_percent": 51,
        })
        self.assertTrue(any("前10持有人合计达到 51.0%" in item for item in blockers))

    def test_extreme_price_change_with_thin_liquidity_is_rejected(self):
        blockers = _invalid_numeric_observations({
            "price_change_24h_pct": 696652611.47,
            "liquidity_usd": 126,
        })
        self.assertTrue(any("疑似异常报价/刷量数据" in item for item in blockers))


if __name__ == "__main__":
    unittest.main()
