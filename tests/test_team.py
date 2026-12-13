import unittest

from meme_researcher.team import ROLE_NAMES, run_team_review


class TeamReviewTests(unittest.TestCase):
    def test_every_role_runs_for_each_candidate(self):
        candidate = {
            "chain": "solana", "token_address": "MintABC", "token_symbol": "ABC",
            "decision": "SHORTLIST", "decision_label": "重点观察候选（非买入指令）",
            "liquidity_usd": 30000, "volume_24h_usd": 20000,
            "buys_24h": 80, "sells_24h": 60, "social_links_count": 2,
            "x_followers": None, "x_followers_status": "未查询",
            "creator_launch_history": None, "creator_history_status": "未知",
            "smart_wallets": [], "risk_flags": [], "ave_security_status": None,
            "objections": ["合约安全尚未验证"],
        }
        report = run_team_review(
            [candidate], {"shortlist_count": 1}, {"sample_count": 0},
            {"status": "not_configured"},
        )
        self.assertEqual(report["roles_total"], len(ROLE_NAMES))
        self.assertEqual(report["candidates_reviewed"], 1)
        self.assertEqual(len(report["candidate_reviews"][0]["role_reviews"]), 9)
        self.assertEqual(len(report["role_execution"]), 9)
        self.assertEqual(report["role_execution"][2]["status"], "有公开社交证据")
        self.assertEqual(report["role_execution"][3]["status"], "数据源未完整接入")
        self.assertEqual(report["role_execution"][5]["status"], "部分或缺失")
        self.assertEqual(report["role_execution"][6]["status"], "样本不足")
        self.assertEqual(report["historical_sample_count"], 0)
        self.assertTrue(any("未知" in x["evidence"] for x in report["candidate_reviews"][0]["role_reviews"]))

    def test_grice_policy_is_exposed_in_team_report(self):
        report = run_team_review([], {"shortlist_count": 0})
        policy = report["communication_policy"]
        self.assertEqual(report["communication_policy_name"], "Grice cooperative principle")
        self.assertIn("可追溯", policy["quality"])
        self.assertIn("关键数据", policy["quantity"])
        self.assertIn("早期交易", policy["relevance"])
        self.assertIn("已核实", policy["manner"])

    def test_empty_scan_still_reports_team_execution(self):
        report = run_team_review([], {"shortlist_count": 0})
        self.assertEqual(report["roles_run"], list(ROLE_NAMES))
        self.assertEqual(report["candidates_reviewed"], 0)

    def test_role_execution_does_not_claim_missing_sources_are_active(self):
        report = run_team_review(
            [{"chain": "base", "token_address": "0x1", "risk_flags": [],
              "ave_risk_checked": False, "creator_launch_history": None,
              "wallet_flow": {"status": "unavailable"}}],
            {"shortlist_count": 0}, {"sample_count": 0},
            {"status": "not_configured"},
        )
        by_role = {row["role"]: row for row in report["role_execution"]}
        self.assertEqual(by_role[ROLE_NAMES[2]]["status"], "数据不足")
        self.assertEqual(by_role[ROLE_NAMES[3]]["status"], "数据源未完整接入")
        self.assertEqual(by_role[ROLE_NAMES[4]]["status"], "观察源受限")
        self.assertEqual(by_role[ROLE_NAMES[5]]["status"], "部分或缺失")
        self.assertEqual(by_role[ROLE_NAMES[6]]["status"], "样本不足")


if __name__ == "__main__":
    unittest.main()
