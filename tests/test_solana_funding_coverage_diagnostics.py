import unittest

from meme_researcher.solana_launch_stream import fetch_direct_funding_edges


class SolanaFundingCoverageDiagnosticsTests(unittest.TestCase):
    def test_rpc_failure_is_partial_not_an_empty_success(self):
        diagnostics = {}

        def unavailable(method, params):
            raise RuntimeError("private provider detail")

        edges = fetch_direct_funding_edges(
            ["WALLET"], 2_000, rpc_call=unavailable, diagnostics=diagnostics
        )
        self.assertEqual(edges, {})
        self.assertEqual(diagnostics["wallets_requested"], 1)
        self.assertEqual(diagnostics["signature_lookup_failures"], 1)
        self.assertEqual(diagnostics["status"], "partial")
        self.assertEqual(diagnostics["coverage_status"], "bounded_recent_sample_not_complete")
        self.assertNotIn("private provider detail", " ".join(diagnostics["errors"]))

    def test_empty_signature_page_is_sampled_no_transfer_not_proven_absence(self):
        diagnostics = {}
        edges = fetch_direct_funding_edges(
            ["WALLET"], 2_000,
            rpc_call=lambda method, params: [],
            diagnostics=diagnostics,
        )
        self.assertEqual(edges, {})
        self.assertEqual(diagnostics["status"], "sampled_no_transfer_observed")
        self.assertEqual(diagnostics["coverage_status"], "bounded_recent_sample_not_complete")

    def test_truncated_signature_page_is_partial_even_without_transfer(self):
        diagnostics = {}

        def rpc(method, params):
            if method == "getSignaturesForAddress":
                return [
                    {"signature": "sig-1", "blockTime": 1_500, "err": None},
                    {"signature": "sig-2", "blockTime": 1_400, "err": None},
                ]
            return {"meta": {"err": None}, "transaction": {"message": {"instructions": []}}}

        edges = fetch_direct_funding_edges(
            ["WALLET"], 2_000, rpc_call=rpc,
            max_signatures_per_wallet=2, diagnostics=diagnostics,
        )
        self.assertEqual(edges, {})
        self.assertEqual(diagnostics["truncated_signature_pages"], 1)
        self.assertEqual(diagnostics["transactions_requested"], 2)
        self.assertEqual(diagnostics["status"], "partial")

    def test_invalid_signature_and_transaction_responses_are_counted(self):
        diagnostics = {}

        def rpc(method, params):
            if method == "getSignaturesForAddress":
                return [
                    None,
                    {"signature": " ", "blockTime": 1_500, "err": None},
                    {"signature": "malformed", "blockTime": 1_500, "err": None},
                    {"signature": "failed", "blockTime": 1_501, "err": None},
                ]
            if params[0] == "malformed":
                return {"meta": None}
            return {"meta": {"err": {"InstructionError": [0, "Custom"]}}}

        fetch_direct_funding_edges(["WALLET"], 2_000, rpc_call=rpc, diagnostics=diagnostics)
        self.assertEqual(diagnostics["invalid_signature_rows"], 2)
        self.assertEqual(diagnostics["invalid_transaction_responses"], 1)
        self.assertEqual(diagnostics["failed_onchain_transactions"], 1)
        self.assertEqual(diagnostics["status"], "partial")

    def test_extremely_large_timestamp_does_not_abort_following_valid_rows(self):
        diagnostics = {}

        def rpc(method, params):
            if method == "getSignaturesForAddress":
                return [
                    {"signature": "huge", "blockTime": 10**10000, "err": None},
                    {"signature": "valid", "blockTime": 1_500, "err": None},
                ]
            return {"meta": {"err": None}, "transaction": {"message": {"instructions": []}}}

        fetch_direct_funding_edges(["WALLET"], 2_000, rpc_call=rpc, diagnostics=diagnostics)
        self.assertEqual(diagnostics["invalid_signature_rows"], 1)
        self.assertEqual(diagnostics["transactions_requested"], 1)
        self.assertEqual(diagnostics["status"], "partial")


if __name__ == "__main__":
    unittest.main()
