import unittest

from meme_researcher.team import ROLE_NAMES, run_team_review


class TeamReviewTests(unittest.TestCase):
    def test_every_role_runs_for_each_candidate(self):
        candidate = {
            "chain": "solana",
            "token_address": "MintABC",
            "token_symbol": "ABC",
            "decision": "SHORTLIST",
            "decision_label": "重点观察候选（非买入指令）",
            "liquidity_usd": 30000,
            "volume_24h_usd": 20000,
            "buys_24h": 80,
            "sells_24h": 60,
            "social_links_count": 2,
            "x_followers": None,
            "x_followers_status": "未查询",
            "creator_launch_history": None,
            "creator_history_status": "未知",
            "smart_wallets": [],
            "risk_flags": [],
            "ave_security_status": None,
            "objections": ["合约安全尚未验证"],
        }
        report = run_team_review(
            [candidate],
            {"shortlist_count": 1},
            {"sample_count": 0},
            {"status": "not_configured"},
        )
        self.assertEqual(report["roles_total"], len(ROLE_NAMES))
        self.assertEqual(report["candidates_reviewed"], 1)
        self.assertEqual(len(report["candidate_reviews"][0]["role_reviews"]), 9)
        self.assertEqual(len(report["role_execution"]), 9)
        self.assertTrue(all(x["status"] == "已执行" for x in report["role_execution"]))
        self.assertEqual(report["historical_sample_count"], 0)
        self.assertTrue(any("未知" in x["evidence"] for x in report["candidate_reviews"][0]["role_reviews"]))

    def test_empty_scan_still_reports_team_execution(self):
        report = run_team_review([], {"shortlist_count": 0})
        self.assertEqual(report["roles_run"], list(ROLE_NAMES))
        self.assertEqual(report["candidates_reviewed"], 0)


if __name__ == "__main__":
    unittest.main()
