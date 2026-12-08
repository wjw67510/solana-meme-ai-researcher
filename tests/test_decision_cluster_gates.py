import unittest

from meme_researcher.decision import _early_wallet_cluster_blockers, assess_token, build_decisions
from meme_researcher.wallet_flow import analyze_early_wallet_flow
from test_strict_golden_gate import strong_candidate


class EarlyWalletClusterGateTests(unittest.TestCase):
    def test_creator_funding_cluster_blocks_an_otherwise_buy_eligible_candidate(self):
        candidate = strong_candidate()
        self.assertEqual(assess_token(candidate)["trade_action"], "可考虑买入")
        candidate["wallet_flow"] = {
            "wallet_behavior": {
                "creator_funded_early_buyers": ["buyer-a", "buyer-b", "buyer-a"],
                "early_buyer_wallets_in_first_5m": 8,
            }
        }
        blockers = _early_wallet_cluster_blockers(candidate)
        self.assertEqual(len(blockers), 1)
        self.assertIn("创建者资金关联拦截", blockers[0])
        result = assess_token(candidate)
        self.assertTrue(any("创建者资金关联拦截" in item for item in result["objections"]))
        self.assertEqual(result["trade_action"], "不买")
        summary = build_decisions([candidate])
        self.assertEqual(summary["top_candidates"], [])

    def test_shared_funder_cluster_blocks_an_otherwise_buy_eligible_candidate(self):
        candidate = strong_candidate()
        candidate["wallet_flow"] = {
            "known_funder_labels": {"project-funder": "project"},
            "wallet_behavior": {
                "early_buyer_wallets_in_first_5m": 10,
                "shared_funder_early_buyer_clusters": {
                    "project-funder": ["buyer-a", "buyer-b", "buyer-c"],
                },
            }
        }
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("共同资金来源拦截" in item for item in result["objections"]))

    def test_real_wallet_flow_creator_funding_reaches_buy_decision_gate(self):
        rows = [
            {"timestamp": 1001, "slot": 11, "wallet_address": "buyer-a", "side": "buy", "token_delta": 10,
             "native_transfers": [{"source": "CREATOR", "destination": "buyer-a", "amount": 0.2, "timestamp": 1000, "signature": "creator-a"}]},
            {"timestamp": 1002, "slot": 12, "wallet_address": "buyer-b", "side": "buy", "token_delta": 10,
             "native_transfers": [{"source": "CREATOR", "destination": "buyer-b", "amount": 0.2, "timestamp": 1000, "signature": "creator-b"}]},
            {"timestamp": 1003, "slot": 13, "wallet_address": "buyer-c", "side": "buy", "token_delta": 10},
        ]
        flow = analyze_early_wallet_flow(rows, 1000, launch_slot=10, creator_wallet="CREATOR")
        self.assertEqual(flow["wallet_behavior"]["creator_funded_early_buyers"], ["buyer-a", "buyer-b"])
        candidate = strong_candidate()
        candidate["wallet_flow"] = flow
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("创建者资金关联拦截" in item for item in result["objections"]))
        self.assertEqual(build_decisions([candidate])["top_candidates"], [])

    def test_real_wallet_flow_shared_project_funder_reaches_decision_gate(self):
        rows = []
        for i, wallet in enumerate(("buyer-a", "buyer-b", "buyer-c"), start=1):
            rows.append({
                "timestamp": 1000 + i, "slot": 10 + i, "wallet_address": wallet,
                "side": "buy", "token_delta": 10,
                "native_transfers": [{
                    "source": "PROJECT_FUNDER", "destination": wallet, "amount": 0.1,
                    "timestamp": 1000, "signature": f"funder-{wallet}",
                }],
            })
        flow = analyze_early_wallet_flow(rows, 1000, launch_slot=10)
        self.assertEqual(
            flow["wallet_behavior"]["shared_funder_early_buyer_clusters"],
            {"PROJECT_FUNDER": ["buyer-a", "buyer-b", "buyer-c"]},
        )
        candidate = strong_candidate()
        candidate["wallet_flow"] = {**flow, "known_funder_labels": {"PROJECT_FUNDER": "project"}}
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "不买")
        self.assertTrue(any("共同资金来源拦截" in item for item in result["objections"]))

    def test_real_wallet_flow_sniper_ratio_uses_all_first_five_minute_buyers(self):
        def make_flow(buyers):
            rows = [
                {"timestamp": 1001 + i, "slot": 10 + i, "wallet_address": wallet,
                 "side": "buy", "token_delta": 1}
                for i, wallet in enumerate(buyers)
            ]
            return analyze_early_wallet_flow(rows, 1000, launch_slot=10)

        # A tiny or incomplete observed cohort must not become a 100% hard veto.
        for buyers in (["a", "b", "c"], ["a", "b", "c", "d", "e"], ["a", "b", "c", "d", "e", "f", "g"]):
            candidate = strong_candidate()
            candidate["wallet_flow"] = make_flow(buyers)
            self.assertEqual(assess_token(candidate)["trade_action"], "可考虑买入")

        dispersed = strong_candidate()
        dispersed["wallet_flow"] = make_flow(["a", "b", "c", "d", "e", "f", "g", "h"])
        self.assertEqual(
            dispersed["wallet_flow"]["sniper_wallets_first_3_slots"], ["a", "b", "c"]
        )
        self.assertEqual(assess_token(dispersed)["trade_action"], "可考虑买入")

        # Four distinct buyers packed into the first three actual launch slots
        # out of eight observed first-five-minute buyers still exceeds 40%.
        concentrated_rows = [
            {"timestamp": 1001, "slot": 10, "wallet_address": "a", "side": "buy", "token_delta": 1},
            {"timestamp": 1002, "slot": 10, "wallet_address": "b", "side": "buy", "token_delta": 1},
            {"timestamp": 1003, "slot": 11, "wallet_address": "c", "side": "buy", "token_delta": 1},
            {"timestamp": 1004, "slot": 12, "wallet_address": "d", "side": "buy", "token_delta": 1},
            *[
                {"timestamp": 1005 + i, "slot": 13 + i, "wallet_address": wallet, "side": "buy", "token_delta": 1}
                for i, wallet in enumerate(("e", "f", "g", "h"))
            ],
        ]
        concentrated = strong_candidate()
        concentrated["wallet_flow"] = analyze_early_wallet_flow(
            concentrated_rows, 1000, launch_slot=10
        )
        self.assertEqual(
            concentrated["wallet_flow"]["sniper_wallets_first_3_slots"],
            ["a", "b", "c", "d"],
        )
        self.assertEqual(assess_token(concentrated)["trade_action"], "不买")

        missing_launch_slot = strong_candidate()
        rows = [
            {"timestamp": 1001 + i, "slot": 10 + i, "wallet_address": wallet,
             "side": "buy", "token_delta": 1}
            for i, wallet in enumerate(["a", "b", "c"])
        ]
        missing_launch_slot["wallet_flow"] = analyze_early_wallet_flow(
            rows, 1000, launch_slot=None
        )
        self.assertEqual(
            missing_launch_slot["wallet_flow"]["first_three_slot_basis"],
            "first_observed_buy_slot",
        )
        self.assertEqual(assess_token(missing_launch_slot)["trade_action"], "可考虑买入")

    def test_unclassified_shared_funder_does_not_false_block_an_otherwise_buy_eligible_candidate(self):
        candidate = strong_candidate()
        candidate["wallet_flow"] = {
            "wallet_behavior": {
                "early_buyer_wallets_in_first_5m": 10,
                "shared_funder_early_buyer_clusters": {
                    "unclassified-funder": ["buyer-a", "buyer-b", "buyer-c"],
                },
            }
        }
        result = assess_token(candidate)
        self.assertEqual(result["trade_action"], "可考虑买入")
        self.assertFalse(any("共同资金来源拦截" in item for item in result["objections"]))

    def test_known_exchange_funder_does_not_block_an_otherwise_buy_eligible_candidate(self):
        candidate = strong_candidate()
        candidate["wallet_flow"] = {
            "known_funder_labels": {"exchange-hot-wallet": "exchange"},
            "wallet_behavior": {
                "early_buyer_wallets_in_first_5m": 10,
                "shared_funder_early_buyer_clusters": {
                    "exchange-hot-wallet": ["buyer-a", "buyer-b", "buyer-c"],
                },
            },
        }
        self.assertEqual(assess_token(candidate)["trade_action"], "可考虑买入")

    def test_single_creator_funded_wallet_is_observation_only(self):
        candidate = {
            "wallet_flow": {
                "wallet_behavior": {
                    "creator_funded_early_buyers": ["buyer-a"],
                    "early_buyer_wallets_in_first_5m": 8,
                }
            }
        }
        self.assertEqual(_early_wallet_cluster_blockers(candidate), [])

    def test_shared_funder_cluster_of_three_early_buyers_is_blocked(self):
        candidate = {
            "wallet_flow": {
                "known_funder_labels": {"funder": "project"},
                "wallet_behavior": {
                    "early_buyer_wallets_in_first_5m": 10,
                    "shared_funder_early_buyer_clusters": {
                        "funder": ["buyer-a", "buyer-b", "buyer-c", "buyer-a"]
                    },
                }
            }
        }
        blockers = _early_wallet_cluster_blockers(candidate)
        self.assertEqual(len(blockers), 1)
        self.assertIn("共同资金来源拦截", blockers[0])
        self.assertIn("30%", blockers[0])

    def test_two_wallet_cluster_blocks_only_when_it_is_half_of_early_buyers(self):
        blocked = {
            "wallet_flow": {
                "known_funder_labels": {"funder": "project"},
                "wallet_behavior": {
                    "early_buyer_wallets_in_first_5m": 4,
                    "shared_funder_early_buyer_clusters": {"funder": ["a", "b"]},
                }
            }
        }
        not_blocked = {
            "wallet_flow": {
                "wallet_behavior": {
                    "early_buyer_wallets_in_first_5m": 8,
                    "shared_funder_early_buyer_clusters": {"funder": ["a", "b"]},
                }
            }
        }
        self.assertEqual(len(_early_wallet_cluster_blockers(blocked)), 1)
        self.assertEqual(_early_wallet_cluster_blockers(not_blocked), [])

    def test_known_exchange_or_bridge_funder_is_not_treated_as_bundle(self):
        candidate = {
            "wallet_flow": {
                "known_funder_labels": {"funder": "exchange"},
                "wallet_behavior": {
                    "early_buyer_wallets_in_first_5m": 10,
                    "shared_funder_early_buyer_clusters": {"funder": ["a", "b", "c"]},
                },
            }
        }
        self.assertEqual(_early_wallet_cluster_blockers(candidate), [])

    def test_first_observed_slot_is_not_mislabeled_as_launch_sniper_evidence(self):
        candidate = {
            "wallet_flow": {
                "first_three_slot_basis": "first_observed_buy_slot",
                "sniper_wallets_first_3_slots": ["a", "b", "c"],
                "early_buyers_first_3_observed_slots": ["a", "b", "c"],
            }
        }
        self.assertEqual(_early_wallet_cluster_blockers(candidate), [])

    def test_actual_launch_slot_concentration_uses_independent_five_minute_cohort(self):
        # A 3-wallet observation is too small to prove concentration; 4 of 8
        # distinct first-five-minute buyers in the first three actual slots is 50%.
        candidate = {
            "wallet_flow": {
                "first_three_slot_basis": "actual_launch_slot",
                "sniper_wallets_first_3_slots": ["a", "b", "c", "d"],
                "early_buyers_first_3_observed_slots": ["a", "b", "c", "d"],
                "wallet_behavior": {"early_buyer_wallets_in_first_5m": 8},
            }
        }
        blockers = _early_wallet_cluster_blockers(candidate)
        self.assertEqual(len(blockers), 1)
        self.assertIn("首发狙击集中拦截", blockers[0])
        self.assertIn("前5分钟已观察买家50%", blockers[0])
        candidate = strong_candidate()
        candidate["wallet_flow"] = {
            "first_three_slot_basis": "actual_launch_slot",
            "sniper_wallets_first_3_slots": ["a", "b", "c", "d"],
            "wallet_behavior": {"early_buyer_wallets_in_first_5m": 8},
        }
        self.assertEqual(assess_token(candidate)["trade_action"], "不买")

    def test_normal_early_launch_activity_is_not_blocked_by_self_denominator(self):
        candidate = {
            "wallet_flow": {
                "first_three_slot_basis": "actual_launch_slot",
                "sniper_wallets_first_3_slots": ["a", "b", "c"],
                "early_buyers_first_3_observed_slots": ["a", "b", "c"],
                "wallet_behavior": {"early_buyer_wallets_in_first_5m": 8},
            }
        }
        self.assertEqual(_early_wallet_cluster_blockers(candidate), [])

    def test_missing_funding_and_launch_slot_evidence_does_not_invent_a_cluster(self):
        self.assertEqual(_early_wallet_cluster_blockers({}), [])


if __name__ == "__main__":
    unittest.main()
