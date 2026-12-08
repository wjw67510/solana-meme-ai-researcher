import unittest

from meme_researcher.pipeline import render_markdown
from meme_researcher.solana_launch_stream import fetch_direct_funding_edges


class FundingWalletCoverageTests(unittest.TestCase):
    def test_rpc_failure_is_partial_not_silent_no_transfer(self):
        stats = {}

        def fail(method, params):
            raise RuntimeError("sensitive provider detail")

        result = fetch_direct_funding_edges(["BUYER"], 2000, rpc_call=fail, diagnostics=stats)
        self.assertEqual(result, {})
        self.assertEqual(stats["wallets_requested"], 1)
        self.assertEqual(stats["signature_lookup_failures"], 1)
        self.assertEqual(stats["status"], "partial")
        self.assertEqual(stats["coverage_status"], "bounded_recent_sample_not_complete")
        self.assertIn("getSignaturesForAddress:RuntimeError", stats["errors"])
        self.assertNotIn("sensitive provider detail", " ".join(stats["errors"]))

    def test_malformed_signature_and_invalid_transaction_are_counted(self):
        stats = {}
        rows = [
            None,
            {"signature": " ", "blockTime": 1500, "err": None},
            {"signature": 123, "blockTime": 1500, "err": None},
            {"signature": "missing-time", "err": None},
            {"signature": "malformed-tx", "blockTime": 1500, "err": None},
        ]

        def rpc(method, params):
            if method == "getSignaturesForAddress":
                return rows
            return {"meta": None}

        fetch_direct_funding_edges(["BUYER"], 2000, rpc_call=rpc, diagnostics=stats)
        self.assertEqual(stats["invalid_signature_rows"], 4)
        self.assertEqual(stats["invalid_transaction_responses"], 1)
        self.assertEqual(stats["status"], "partial")

    def test_full_signature_page_is_marked_truncated_sample(self):
        stats = {}
        rows = [
            {"signature": "one", "blockTime": 1500, "err": None},
            {"signature": "two", "blockTime": 1400, "err": None},
        ]

        def rpc(method, params):
            if method == "getSignaturesForAddress":
                return rows
            return {"meta": {"err": None}, "transaction": {"message": {"instructions": []}}}

        fetch_direct_funding_edges(
            ["BUYER"], 2000, rpc_call=rpc, max_signatures_per_wallet=2, diagnostics=stats
        )
        self.assertEqual(stats["truncated_signature_pages"], 1)
        self.assertEqual(stats["transactions_requested"], 2)
        self.assertEqual(stats["status"], "partial")

    def test_explicit_inbound_sol_transfer_is_counted_as_an_edge(self):
        stats = {}

        def rpc(method, params):
            if method == "getSignaturesForAddress":
                return [{"signature": "sig", "blockTime": 1500, "err": None}]
            return {
                "meta": {"err": None},
                "transaction": {"message": {"instructions": [{
                    "parsed": {"type": "transfer", "info": {
                        "source": "FUNDER", "destination": "BUYER", "lamports": 250000000
                    }}
                }]}},
            }

        edges = fetch_direct_funding_edges(["BUYER"], 2000, rpc_call=rpc, diagnostics=stats)
        self.assertEqual(len(edges["BUYER"]), 1)
        self.assertEqual(edges["BUYER"][0]["source"], "FUNDER")
        self.assertEqual(stats["inbound_transfer_edges"], 1)
        self.assertEqual(stats["status"], "sampled_with_edges")
        self.assertEqual(stats["coverage_status"], "bounded_recent_sample_not_complete")

    def test_empty_valid_page_means_only_sampled_no_transfer_observed(self):
        stats = {}
        edges = fetch_direct_funding_edges(
            ["BUYER"], 2000,
            rpc_call=lambda method, params: [] if method == "getSignaturesForAddress" else None,
            diagnostics=stats,
        )
        self.assertEqual(edges, {})
        self.assertEqual(stats["status"], "sampled_no_transfer_observed")
        self.assertEqual(stats["coverage_status"], "bounded_recent_sample_not_complete")

    def test_report_displays_rpc_gaps_and_limited_coverage(self):
        report = {
            "generated_at": "2026-12-08T10:00:00+00:00",
            "source": "test", "discovered_profiles": 0, "analyzed_tokens": 0,
            "errors": [], "results": [],
            "wallet_flow_tracking": {
                "status": "checked", "eligible_pool_trade_feeds": 1,
                "pool_trade_feeds_requested": 1, "pool_trade_feeds_successful": 1,
                "pool_trade_feeds_failed": 0, "pool_trade_feeds_skipped_by_request_budget": 0,
                "pool_trade_feeds_skipped_after_rate_limit": 0, "provider_errors": 0,
                "pools_with_verified_buy_wallets": 1, "funding_wallets_checked": 1,
                "funding_wallet_lookup_cap": 10,
                "funding_wallet_diagnostics": {
                    "status": "partial", "truncated_signature_pages": 2,
                    "signature_lookup_failures": 1, "transaction_lookup_failures": 1,
                    "inbound_transfer_edges": 3, "transactions_requested": 7,
                    "invalid_signature_rows": 2, "invalid_transaction_responses": 1,
                    "coverage_status": "bounded_recent_sample_not_complete",
                },
                "coverage_attestation_status": "unattested_recent_trades_sample",
                "note": "test",
            },
        }
        output = render_markdown(report)
        self.assertIn("资金来源查询状态：partial", output)
        self.assertIn("签名页触顶：2", output)
        self.assertIn("RPC失败：2", output)
        self.assertIn("已核实直接转账边：3", output)
        self.assertIn("bounded_recent_sample_not_complete", output)


if __name__ == "__main__":
    unittest.main()
