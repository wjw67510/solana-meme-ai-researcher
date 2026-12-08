import unittest

from meme_researcher.decision import (
    _shared_project_funder_cluster_blockers,
    assess_token,
    build_decisions,
)
from meme_researcher.wallet_flow import analyze_early_wallet_flow
from test_strict_golden_gate import strong_candidate


class SharedProjectFunderClusterGateTests(unittest.TestCase):
    def candidate(self, wallets, denominator=10, label="project"):
        item = strong_candidate()
        item["wallet_flow"]["wallet_behavior"].update({
            "early_buyer_wallets_in_first_5m": denominator,
            "shared_funder_early_buyer_clusters": {"PROJECT_FUNDER": wallets},
        })
        item["known_funder_labels"] = {"PROJECT_FUNDER": label}
        return item

    def test_three_early_buyers_from_project_labelled_funder_block_recommendation(self):
        candidate = self.candidate(["buyer-a", "buyer-b", "buyer-c"])
        blockers = _shared_project_funder_cluster_blockers(candidate)
        self.assertEqual(len(blockers), 1)
        self.assertIn("共同资金来源拦截", blockers[0])
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("共同资金来源拦截" in value for value in result["objections"]))
        self.assertEqual(build_decisions([candidate])["top_candidates"], [])

    def test_two_buyers_block_only_when_they_are_at_least_half_of_observed_cohort(self):
        candidate = self.candidate(["buyer-a", "buyer-b"], denominator=3)
        self.assertEqual(len(_shared_project_funder_cluster_blockers(candidate)), 1)
        candidate = self.candidate(["buyer-a", "buyer-b"], denominator=8)
        self.assertEqual(_shared_project_funder_cluster_blockers(candidate), [])

    def test_exchange_bridge_and_unknown_funders_do_not_false_block(self):
        for label in ("exchange", "cex", "bridge", "market_maker", "router", ""):
            with self.subTest(label=label):
                candidate = self.candidate(["buyer-a", "buyer-b", "buyer-c"], label=label)
                self.assertEqual(_shared_project_funder_cluster_blockers(candidate), [])
                self.assertEqual(assess_token(candidate)["trade_action"], "可考虑买入")

    def test_unobserved_flow_does_not_turn_wallet_cluster_into_hard_evidence(self):
        candidate = self.candidate(["buyer-a", "buyer-b", "buyer-c"])
        candidate["wallet_flow"]["status"] = "unavailable"
        self.assertEqual(_shared_project_funder_cluster_blockers(candidate), [])
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertFalse(any("共同资金来源拦截" in value for value in result["objections"]))

    def test_actual_decoded_shared_funder_edges_reach_recommendation_gate(self):
        rows = [
            {
                "timestamp": 1001 + index,
                "slot": 11 + index,
                "buyer_wallet": wallet,
                "token_delta": 1,
                "native_transfers": [{
                    "source": "PROJECT_FUNDER",
                    "destination": wallet,
                    "amount": 0.1,
                    "timestamp": 1000,
                    "signature": f"fund-{wallet}",
                }],
            }
            for index, wallet in enumerate(("buyer-a", "buyer-b", "buyer-c"))
        ]
        flow = analyze_early_wallet_flow(rows, 1000, launch_slot=10)
        self.assertEqual(
            flow["wallet_behavior"]["shared_funder_early_buyer_clusters"],
            {"PROJECT_FUNDER": ["buyer-a", "buyer-b", "buyer-c"]},
        )
        candidate = strong_candidate()
        candidate["wallet_flow"] = flow
        candidate["known_funder_labels"] = {"PROJECT_FUNDER": "project"}
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("共同资金来源拦截" in value for value in result["objections"]))


if __name__ == "__main__":
    unittest.main()
