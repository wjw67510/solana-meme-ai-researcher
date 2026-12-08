import unittest

from meme_researcher.decision import _early_wallet_cluster_blockers, assess_token, build_decisions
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
        candidate = {
            "wallet_flow": {
                "first_three_slot_basis": "actual_launch_slot",
                "sniper_wallets_first_3_slots": ["a", "b", "c"],
                "early_buyers_first_3_observed_slots": ["a", "b", "c"],
                "wallet_behavior": {"early_buyer_wallets_in_first_5m": 5},
            }
        }
        blockers = _early_wallet_cluster_blockers(candidate)
        self.assertEqual(len(blockers), 1)
        self.assertIn("首发狙击集中拦截", blockers[0])
        self.assertIn("前5分钟已观察买家60%", blockers[0])
        candidate = strong_candidate()
        candidate["wallet_flow"] = {
            "first_three_slot_basis": "actual_launch_slot",
            "sniper_wallets_first_3_slots": ["a", "b", "c"],
            "wallet_behavior": {"early_buyer_wallets_in_first_5m": 5},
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
