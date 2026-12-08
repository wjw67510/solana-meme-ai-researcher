import unittest

from meme_researcher.decision import _creator_funding_blockers, assess_token, build_decisions
from meme_researcher.wallet_flow import analyze_early_wallet_flow
from test_strict_golden_gate import strong_candidate


class CreatorFundingGateTests(unittest.TestCase):
    def test_multiple_creator_funded_early_buyers_block_strict_recommendation(self):
        candidate = strong_candidate()
        candidate["wallet_flow"] = {
            "status": "observed",
            "wallet_behavior": {
                "funding_link_status": "observed",
                "creator_funded_early_buyers": ["buyer-a", "buyer-b", "buyer-a"],
            },
        }
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("创建者资金关联拦截" in item for item in result["objections"]))
        self.assertEqual(build_decisions([candidate])["top_candidates"], [])

    def test_real_creator_funding_edges_flow_into_strict_decision_gate(self):
        rows = [
            {
                "timestamp": 1001, "slot": 11, "wallet_address": "buyer-a",
                "side": "buy", "token_delta": 10,
                "native_transfers": [{
                    "source": "CREATOR", "destination": "buyer-a", "amount": 0.2,
                    "timestamp": 1000, "signature": "creator-a",
                }],
            },
            {
                "timestamp": 1002, "slot": 12, "wallet_address": "buyer-b",
                "side": "buy", "token_delta": 10,
                "native_transfers": [{
                    "source": "CREATOR", "destination": "buyer-b", "amount": 0.2,
                    "timestamp": 1000, "signature": "creator-b",
                }],
            },
            {"timestamp": 1003, "slot": 13, "wallet_address": "buyer-c", "side": "buy", "token_delta": 10},
        ]
        flow = analyze_early_wallet_flow(rows, 1000, launch_slot=10, creator_wallet="CREATOR")
        self.assertEqual(flow["status"], "observed")
        self.assertEqual(flow["wallet_behavior"]["funding_link_status"], "observed")
        self.assertEqual(
            flow["wallet_behavior"]["creator_funded_early_buyers"], ["buyer-a", "buyer-b"]
        )
        candidate = strong_candidate()
        candidate["wallet_flow"] = flow
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("创建者资金关联拦截" in item for item in result["objections"]))

    def test_single_creator_funded_wallet_remains_observation_only(self):
        candidate = strong_candidate()
        candidate["wallet_flow"] = {
            "status": "observed",
            "wallet_behavior": {
                "funding_link_status": "observed",
                "creator_funded_early_buyers": ["buyer-a"],
            },
        }
        self.assertEqual(_creator_funding_blockers(candidate), [])
        self.assertEqual(assess_token(candidate)["trade_action"], "可考虑买入")

    def test_unavailable_or_unverified_wallet_flow_never_creates_creator_block(self):
        for flow in (
            {
                "status": "unavailable",
                "wallet_behavior": {
                    "funding_link_status": "observed",
                    "creator_funded_early_buyers": ["buyer-a", "buyer-b"],
                },
            },
            {
                "status": "observed",
                "wallet_behavior": {
                    "funding_link_status": "unknown_no_decoded_native_transfers",
                    "creator_funded_early_buyers": ["buyer-a", "buyer-b"],
                },
            },
        ):
            candidate = strong_candidate()
            candidate["wallet_flow"] = flow
            self.assertEqual(_creator_funding_blockers(candidate), [])
            self.assertEqual(assess_token(candidate)["trade_action"], "可考虑买入")


if __name__ == "__main__":
    unittest.main()
