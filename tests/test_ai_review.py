import os
import unittest
from unittest.mock import patch

from meme_researcher.ai_review import (
    _candidate_rows, _extract_json, _validate_reviews, _call_cloudflare,
    _sort_number, run_ai_adversarial_review,
)


class AIAdversarialReviewTests(unittest.TestCase):
    def test_no_api_keys_is_explicitly_not_configured(self):
        with patch.dict(os.environ, {}, clear=True):
            report = {"decision_summary": {"by_chain": {"bsc": {
                "near_misses": [{"chain": "bsc", "token_address": "0xabc", "gem_score": 75}]
            }}}}
            result = run_ai_adversarial_review(report)
        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(result["decision_influence"], "none")
        self.assertEqual(result["providers"]["Gemini"]["status"], "not_configured")
        self.assertEqual(result["providers"]["Groq"]["status"], "not_configured")
        self.assertEqual(result["providers"]["Cloudflare Workers AI"]["status"], "not_configured")

    def test_empty_candidate_list_skips_providers(self):
        self.assertEqual(
            run_ai_adversarial_review({"decision_summary": {"by_chain": {}}})["status"],
            "no_candidates_to_review",
        )

    def test_candidates_are_deduplicated_and_capped(self):
        rows = [
            {"chain": "solana", "token_address": f"Mint{i}", "gem_score": 70 + i}
            for i in range(12)
        ]
        report = {"decision_summary": {"by_chain": {"solana": {"near_misses": rows}}}}
        selected = _candidate_rows(report)
        self.assertEqual(len(selected), 5)
        self.assertEqual(len({row["token_address"] for row in selected}), 5)

    def test_candidate_payload_bounds_untrusted_nested_strings(self):
        from meme_researcher.ai_review import _compact_candidate
        row = {
            "chain": "solana",
            "token_address": "Mint",
            "token_name": "N" * 2000,
            "ave_permissions": {"permission": "P" * 2000},
            "wallet_flow": {"status": "observed", "wallet_behavior": {"creator_wallet": "W" * 2000}},
        }
        compact = _compact_candidate(row)
        self.assertLessEqual(len(compact["token_name"]), 500)
        self.assertLessEqual(len(compact["ave_permissions"]["permission"]), 500)
        self.assertLessEqual(len(compact["wallet_flow"]["wallet_behavior"]["creator_wallet"]), 500)

    def test_malformed_scores_do_not_crash_candidate_sorting(self):
        self.assertEqual(_sort_number("NaN"), 0.0)
        self.assertEqual(_sort_number("not-a-number"), 0.0)
        self.assertEqual(_sort_number(float("inf")), 0.0)

    def test_cloudflare_adapter_uses_account_model_and_extracts_response(self):
        from unittest.mock import patch
        with patch("meme_researcher.ai_review._post_json", return_value={"result": {"response": '{\"reviews\":[]}'}}) as mocked:
            result = _call_cloudflare("token", "account", "@cf/qwen/qwen3.8-27b", "prompt")
        self.assertEqual(result, '{\"reviews\":[]}')
        args = mocked.call_args.args
        self.assertIn("/accounts/account/ai/run/@cf/qwen/qwen3.8-27b", args[0])
        self.assertEqual(args[1]["Authorization"], "Bearer token")

    def test_response_parser_accepts_json_fence_and_rejects_invalid(self):
        self.assertEqual(_extract_json('```json\n{"reviews":[]}\n```'), {"reviews": []})
        self.assertIsNone(_extract_json("not json"))

    def test_review_must_match_exact_chain_and_address(self):
        candidates = [{"chain": "solana", "token_address": "AbC", "risk_flags": ["test"]}]
        payload = {"reviews": [
            {"chain": "solana", "token_address": "AbC", "verdict": "CAUTION",
             "evidence_fields": ["risk_flags", "made_up_field"], "concerns": ["risk"]},
            {"chain": "solana", "token_address": "abc", "verdict": "BLOCK"},
            {"chain": "bsc", "token_address": "AbC", "verdict": "BLOCK"},
            {"chain": "solana", "token_address": "AbC", "verdict": "BUY"},
        ]}
        result = _validate_reviews(payload, candidates)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["verdict"], "CAUTION")
        self.assertEqual(result[0]["evidence_fields"], ["risk_flags"])


if __name__ == "__main__":
    unittest.main()
