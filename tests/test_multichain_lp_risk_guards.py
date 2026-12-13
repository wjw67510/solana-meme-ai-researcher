import os
import unittest
from unittest.mock import patch

from meme_researcher.ave import _normalize_lock_percent, discover_market_tokens, summarize_contract_risk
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

    def test_ave_discovery_maps_zero_lock_risk_score_and_rejects_evm_address_on_solana(self):
        row = {
            "chain": "solana", "token": "0x1234567890123456789012345678901234567890",
            "name": "Wrong Chain", "symbol": "WRONG", "locked_percent": "0",
            "risk_score": "55", "created_at": 1_700_000_000,
        }
        def fake_request(path, params=None):
            if path == "/ranks" and params and params.get("topic") == "new":
                return [row]
            return []
        with patch.dict(os.environ, {"AVE_API_KEY": "test-key"}):
            with patch("meme_researcher.ave._request", side_effect=fake_request):
                rows, errors = discover_market_tokens()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ave_lp_locked_pct"], 0.0)
        self.assertEqual(rows[0]["ave_risk_score_pct"], 55.0)
        self.assertFalse(rows[0]["chain_identity_verified"])
        self.assertEqual(errors, [])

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

    def test_ave_risk_score_65_or_higher_is_a_hard_block(self):
        blockers = _critical_security_blockers({"ave_risk_score_pct": 65})
        self.assertTrue(any("硬阈值65" in item for item in blockers))

    def test_ave_risk_score_64_is_not_blocked_by_score_alone(self):
        blockers = _critical_security_blockers({"ave_risk_score_pct": 64})
        self.assertFalse(any("AVE风险评分" in item for item in blockers))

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
