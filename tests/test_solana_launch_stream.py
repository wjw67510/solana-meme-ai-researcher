import tempfile
import unittest
import os
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import meme_researcher.solana_launch_stream as solana_stream

from meme_researcher.solana_launch_stream import (
    PUMP_PROGRAM,
    METEORA_DBC_PROGRAM,
    HEAVEN_PROGRAM,
    RAYDIUM_LAUNCHLAB_PROGRAM,
    _launch_kind,
    _token_mints,
    extract_launches,
    record_launches,
    _load,
    _save,
    extract_native_transfers,
    fetch_direct_funding_edges,
)


class SolanaLaunchStreamTests(unittest.TestCase):
    def test_http_rpc_fails_over_after_rate_limit(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return b'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}'

        calls = []
        def fake_urlopen(request, timeout):
            calls.append(request.full_url)
            if request.full_url == "https://primary.example":
                raise HTTPError(request.full_url, 429, "Too Many Requests", {}, None)
            return Response()

        with patch.object(solana_stream, "SOLANA_RPC_HTTP", "https://primary.example"), \
             patch.dict(os.environ, {"SOLANA_RPC_HTTP_FALLBACKS": "https://secondary.example"}), \
             patch.object(solana_stream, "urlopen", side_effect=fake_urlopen):
            result = solana_stream._rpc("getHealth", [])

        self.assertEqual(result, {"ok": True})
        self.assertEqual(calls, ["https://primary.example", "https://secondary.example"])

    def test_rpc_endpoint_lists_deduplicate_configured_fallbacks(self):
        with patch.object(solana_stream, "SOLANA_RPC_HTTP", "https://primary.example"), \
             patch.object(solana_stream, "SOLANA_RPC_WS", "wss://primary.example"), \
             patch.dict(os.environ, {
                 "SOLANA_RPC_HTTP_FALLBACKS": "https://backup.example,https://primary.example",
                 "SOLANA_RPC_WS_FALLBACKS": "wss://backup.example,wss://primary.example",
             }):
            self.assertEqual(solana_stream._rpc_http_endpoints()[:2], [
                "https://primary.example", "https://backup.example"
            ])
            self.assertEqual(solana_stream._rpc_ws_endpoints()[:2], [
                "wss://primary.example", "wss://backup.example"
            ])

    def test_websocket_subscription_ack_records_valid_subscription(self):
        from meme_researcher.solana_launch_stream import _record_subscription_ack
        subscriptions = {}
        handled = _record_subscription_ack({"id": 1, "result": 12345}, (PUMP_PROGRAM,), subscriptions)
        self.assertTrue(handled)
        self.assertEqual(subscriptions[PUMP_PROGRAM], 12345)

    def test_websocket_subscription_rejection_is_not_silently_ignored(self):
        from meme_researcher.solana_launch_stream import _record_subscription_ack
        with self.assertRaisesRegex(RuntimeError, "logsSubscribe rejected"):
            _record_subscription_ack(
                {"id": 1, "error": {"code": -32005, "message": "Too many subscriptions"}},
                (PUMP_PROGRAM,), {},
            )

    def test_websocket_subscription_empty_ack_is_an_error(self):
        from meme_researcher.solana_launch_stream import _record_subscription_ack
        with self.assertRaisesRegex(RuntimeError, "empty subscription id"):
            _record_subscription_ack({"id": 1, "result": None}, (PUMP_PROGRAM,), {})

    def test_detects_pump_create_and_raydium_initialize_logs(self):
        self.assertEqual(_launch_kind(PUMP_PROGRAM, ["Program log: Instruction: CreateV2"]), "Pump.fun")
        self.assertEqual(_launch_kind(RAYDIUM_LAUNCHLAB_PROGRAM, ["Program log: Instruction: Initialize"]), "Raydium LaunchLab")
        self.assertEqual(_launch_kind(METEORA_DBC_PROGRAM, ["Program log: Instruction: initialize_virtual_pool_with_token2022"]), "Meteora DBC")
        self.assertEqual(_launch_kind(HEAVEN_PROGRAM, ["Program log: Instruction: create_standard_liquidity_pool"]), "Heaven")
        self.assertEqual(_launch_kind(HEAVEN_PROGRAM, ["Program log: Instruction: CreateStandardLiquidityPool"]), "Heaven")
        self.assertIsNone(_launch_kind(PUMP_PROGRAM, ["Program log: Instruction: Buy"]))

    def test_only_new_token_mints_from_post_balances_are_extracted(self):
        tx = {"meta": {
            "preTokenBalances": [{"mint": "ExistingMint"}],
            "postTokenBalances": [{"mint": "ExistingMint"}, {"mint": "NewMint"}],
        }}
        self.assertEqual(_token_mints(tx), ["NewMint"])

    def test_pump_create_uses_documented_first_instruction_account_when_no_balance(self):
        from meme_researcher.solana_launch_stream import _token_mints
        tx = {"transaction": {"message": {
            "accountKeys": ["MintFromCreate", PUMP_PROGRAM],
            "instructions": [{"programIdIndex": 1, "accounts": [0, 1]}],
        }}, "meta": {"preTokenBalances": [], "postTokenBalances": []}}
        self.assertEqual(_token_mints(tx, PUMP_PROGRAM), ["MintFromCreate"])

    def test_extract_launches_reads_transaction_and_marks_pending_verification(self):
        def fake_rpc(method, params):
            self.assertEqual(method, "getTransaction")
            return {"slot": 123, "blockTime": 1790000000, "meta": {
                "err": None,
                "logMessages": ["Program log: Instruction: CreateV2"],
                "preTokenBalances": [],
                "postTokenBalances": [{"mint": "MintABC"}],
            }}

        rows = extract_launches("sig123", PUMP_PROGRAM, rpc_call=fake_rpc)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["token_address"], "MintABC")
        self.assertEqual(rows[0]["launchpad"], "Pump.fun")
        self.assertEqual(rows[0]["verification_status"], "awaiting_market_and_security_checks")

    def test_dbc_mint_suffix_does_not_guess_jupiter_studio_brand(self):
        def fake_rpc(method, params):
            return {"slot": 321, "blockTime": 1790000000, "meta": {
                "err": None,
                "logMessages": ["Program log: Instruction: initialize_virtual_pool_with_spl_token"],
                "preTokenBalances": [],
                "postTokenBalances": [{"mint": "MintWithSuffixjups"}],
            }}
        rows = extract_launches("sigjups", METEORA_DBC_PROGRAM, rpc_call=fake_rpc)
        self.assertEqual(rows[0]["launchpad"], "Meteora DBC（具体发行品牌未确认）")

    def test_extract_native_transfers_reads_only_explicit_parsed_system_transfers(self):
        tx = {
            "transaction": {"message": {"instructions": [
                {"program": "system", "parsed": {
                    "type": "transfer",
                    "info": {"source": "FUNDER", "destination": "BUYER", "lamports": 250000000},
                }},
                {"program": "spl-token", "parsed": {
                    "type": "transfer",
                    "info": {"source": "TOKEN_A", "destination": "TOKEN_B", "amount": "999"},
                }},
            ]}},
            "meta": {"innerInstructions": [{"instructions": [
                {"program": "system", "parsed": {
                    "type": "transfer",
                    "info": {"source": "FUNDER2", "destination": "BUYER", "lamports": 500000000},
                }},
            ]}]},
        }
        transfers = extract_native_transfers(tx)
        self.assertEqual(len(transfers), 2)
        self.assertEqual(transfers[0]["source"], "FUNDER")
        self.assertEqual(transfers[0]["destination"], "BUYER")
        self.assertEqual(transfers[0]["amount"], 0.25)
        self.assertEqual(transfers[1]["amount"], 0.5)

    def test_fetch_direct_funding_edges_requires_pre_buy_time_and_exact_destination(self):
        calls = []
        def fake_rpc(method, params):
            calls.append(method)
            if method == "getSignaturesForAddress":
                return [
                    {"signature": "sig-before", "blockTime": 1500, "err": None},
                    {"signature": "sig-after", "blockTime": 2100, "err": None},
                ]
            if params[0] == "sig-before":
                return {"meta": {"err": None, "innerInstructions": []},
                        "transaction": {"message": {"instructions": [
                            {"parsed": {"type": "transfer", "info": {
                                "source": "FUNDER", "destination": "BUYER", "lamports": 1000000000}}}
                        ]}}}
            return {"meta": {"err": None}, "transaction": {"message": {"instructions": []}}}
        edges = fetch_direct_funding_edges(
            ["BUYER"], before_timestamp=2000, rpc_call=fake_rpc,
            max_wallets=1, max_signatures_per_wallet=10, lookback_seconds=86400,
        )
        self.assertEqual(len(edges["BUYER"]), 1)
        self.assertEqual(edges["BUYER"][0]["source"], "FUNDER")
        self.assertEqual(edges["BUYER"][0]["destination"], "BUYER")
        self.assertEqual(edges["BUYER"][0]["timestamp"], 1500)
        self.assertEqual(calls.count("getTransaction"), 1)

    def test_fetch_direct_funding_edges_returns_empty_when_no_prior_transfer_exists(self):
        def fake_rpc(method, params):
            if method == "getSignaturesForAddress":
                return [{"signature": "sig", "blockTime": 1500, "err": None}]
            return {"meta": {"err": None}, "transaction": {"message": {"instructions": []}}}
        edges = fetch_direct_funding_edges(["BUYER"], 2000, rpc_call=fake_rpc)
        self.assertEqual(edges, {})

    def test_event_ledger_deduplicates_and_persists(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events.json"
            state = {}
            row = {"launchpad": "Pump.fun", "token_address": "MintABC", "discovered_at": 1790000000}
            self.assertEqual(record_launches(state, [row, row]), 1)
            _save(path, state)
            loaded = _load(path)
            self.assertEqual(len(loaded["events"]), 1)
            self.assertEqual(record_launches(loaded, [row]), 0)


class PendingLaunchSummaryRefreshTests(unittest.TestCase):
    def test_final_summary_includes_signatures_queued_during_listener(self):
        from meme_researcher.solana_launch_stream import refresh_pending_launch_retry_summary
        state = {
            "pending_launch_retry": {
                "queued_before": 0, "attempted": 0, "failed": 0,
                "remaining": 0, "remaining_by_program": {},
                "unrecognized_programs": [], "new_launch_tokens": 0,
            },
            "pending_launch_signatures": {
                RAYDIUM_LAUNCHLAB_PROGRAM: [f"sig-{i}" for i in range(80)],
            },
        }
        result = refresh_pending_launch_retry_summary(state)
        self.assertEqual(result["remaining"], 80)
        self.assertEqual(result["remaining_by_program"], {RAYDIUM_LAUNCHLAB_PROGRAM: 80})
        self.assertEqual(result["queued_before"], 0)
        self.assertEqual(result["attempted"], 0)
        self.assertEqual(result["unrecognized_programs"], [])



    def test_funding_lookup_stops_when_shared_rpc_budget_is_exhausted(self):
        diagnostics = {}
        calls = []

        def rpc(method, params):
            calls.append((method, params))
            return []

        edges = fetch_direct_funding_edges(
            ["BUYER"],
            before_timestamp=2000,
            rpc_call=rpc,
            max_wallets=1,
            diagnostics=diagnostics,
            rpc_request_budget={"remaining": 0, "used": 40},
        )
        self.assertEqual(edges, {})
        self.assertEqual(calls, [])
        self.assertEqual(diagnostics.get("request_budget_exhausted"), 1)

if __name__ == "__main__":
    unittest.main()


class SolanaSignatureGapBackfillTests(unittest.TestCase):
    def test_backfill_stops_at_saved_cursor_and_returns_chronological_order(self):
        from meme_researcher.solana_launch_stream import backfill_recent_signatures

        def fake_rpc(method, params):
            self.assertEqual(method, "getSignaturesForAddress")
            return [
                {"signature": "newest", "err": None},
                {"signature": "middle", "err": None},
                {"signature": "saved-cursor", "err": None},
                {"signature": "older", "err": None},
            ]

        result = backfill_recent_signatures("Program", "saved-cursor", rpc_call=fake_rpc)
        self.assertEqual(result["status"], "complete")
        self.assertEqual([row["signature"] for row in result["signatures"]], ["middle", "newest"])
        self.assertTrue(result["cursor_found"])

    def test_backfill_marks_cursor_outside_page_as_truncated(self):
        from meme_researcher.solana_launch_stream import backfill_recent_signatures

        def fake_rpc(method, params):
            return [{"signature": f"sig-{i}", "err": None} for i in range(5)]

        result = backfill_recent_signatures("Program", "not-in-window", rpc_call=fake_rpc, limit=5)
        self.assertEqual(result["status"], "truncated")
        self.assertFalse(result["cursor_found"])
        self.assertEqual(len(result["signatures"]), 5)
        self.assertEqual(result["oldest_signature"], "sig-4")

    def test_backfill_excludes_failed_transactions_and_caps_limit(self):
        from meme_researcher.solana_launch_stream import backfill_recent_signatures

        calls = []
        def fake_rpc(method, params):
            calls.append(params[1]["limit"])
            return [
                {"signature": "good", "err": None},
                {"signature": "bad", "err": {"InstructionError": [0, "failed"]}},
            ]

        result = backfill_recent_signatures("Program", None, rpc_call=fake_rpc, limit=5000)
        self.assertEqual(calls, [1000])
        self.assertEqual([row["signature"] for row in result["signatures"]], ["good"])
        self.assertEqual(result["status"], "complete")

    def test_replay_paginates_across_runs_and_advances_cursor_only_when_recovered(self):
        from meme_researcher.solana_launch_stream import replay_program_gaps

        calls = []
        pages = [
            [{"signature": "newest", "err": None}, {"signature": "older-1", "err": None}],
            [{"signature": "older-2", "err": None}, {"signature": "old-cursor", "err": None}],
        ]

        def fake_rpc(method, params):
            if method == "getSignaturesForAddress":
                config = params[1]
                calls.append(config.copy())
                return pages.pop(0)
            if method == "getTransaction":
                return {"meta": {"err": None, "logMessages": ["Program log: Instruction: Buy"],
                                 "preTokenBalances": [], "postTokenBalances": []}}
            raise AssertionError(method)

        state = {"program_cursors": {"Program": "old-cursor"}}
        first = replay_program_gaps(state, ("Program",), rpc_call=fake_rpc, limit=2)
        self.assertEqual(first["programs"]["Program"]["status"], "truncated")
        self.assertEqual(state["program_cursors"]["Program"], "old-cursor")
        self.assertEqual(state["gap_backfill"]["Program"]["before_signature"], "older-1")
        self.assertEqual(first["programs"]["Program"]["buffered"], 2)

        second = replay_program_gaps(state, ("Program",), rpc_call=fake_rpc, limit=2)
        self.assertEqual(second["programs"]["Program"]["status"], "complete")
        self.assertEqual(second["programs"]["Program"]["replayed"], 3)
        self.assertEqual(state["program_cursors"]["Program"], "newest")
        self.assertNotIn("Program", state["gap_backfill"])
        self.assertEqual(calls[1]["before"], "older-1")

    def test_extract_launches_raises_when_transaction_is_unavailable(self):
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            extract_launches("missing-signature", PUMP_PROGRAM, rpc_call=lambda method, params: None)

    def test_replay_keeps_cursor_and_retries_exact_signatures_after_temporary_transaction_failure(self):
        from meme_researcher.solana_launch_stream import replay_program_gaps

        tx_available = {"value": False}
        def fake_rpc(method, params):
            if method == "getSignaturesForAddress":
                return [
                    {"signature": "newest", "err": None},
                    {"signature": "old-cursor", "err": None},
                ]
            if method == "getTransaction":
                if not tx_available["value"]:
                    return None
                return {"meta": {"err": None, "logMessages": ["Program log: Instruction: Buy"],
                                 "preTokenBalances": [], "postTokenBalances": []}}
            raise AssertionError(method)

        state = {"program_cursors": {"Program": "old-cursor"}}
        first = replay_program_gaps(state, ("Program",), rpc_call=fake_rpc, limit=10)
        self.assertEqual(state["program_cursors"]["Program"], "old-cursor")
        self.assertTrue(state["gap_backfill"]["Program"]["ready_to_replay"])
        self.assertEqual(state["gap_backfill"]["Program"]["signatures"][0]["signature"], "newest")
        self.assertEqual(first["programs"]["Program"]["retry_errors"], 1)
        self.assertEqual(first["programs"]["Program"]["replayed"], 0)
        self.assertEqual(first["programs"]["Program"]["buffered"], 1)

        tx_available["value"] = True
        second = replay_program_gaps(state, ("Program",), rpc_call=fake_rpc, limit=10)
        self.assertEqual(state["program_cursors"]["Program"], "newest")
        self.assertNotIn("Program", state["gap_backfill"])
        self.assertFalse(second["programs"]["Program"]["retry_pending"])

    def test_replay_does_not_advance_cursor_when_rpc_history_is_short(self):
        from meme_researcher.solana_launch_stream import replay_program_gaps

        def fake_rpc(method, params):
            if method == "getSignaturesForAddress":
                return [{"signature": "only-visible", "err": None}]
            raise AssertionError(method)

        state = {"program_cursors": {"Program": "pruned-cursor"}}
        result = replay_program_gaps(state, ("Program",), rpc_call=fake_rpc, limit=10)
        self.assertEqual(result["programs"]["Program"]["status"], "cursor_unavailable")
        self.assertEqual(state["program_cursors"]["Program"], "pruned-cursor")
        self.assertEqual(len(state["gap_backfill"]["Program"]["signatures"]), 1)


class PendingLaunchSignatureRetryTests(unittest.TestCase):
    def test_failed_launch_signature_is_persisted_and_retried_after_cursor_moves(self):
        from unittest.mock import patch
        from meme_researcher.solana_launch_stream import (
            queue_pending_launch_signature, replay_pending_launch_signatures
        )
        state = {"program_cursors": {PUMP_PROGRAM: "later-non-launch-signature"}}
        self.assertTrue(queue_pending_launch_signature(state, PUMP_PROGRAM, "launch-signature"))
        self.assertFalse(queue_pending_launch_signature(state, PUMP_PROGRAM, "launch-signature"))
        with patch("meme_researcher.solana_launch_stream.extract_launches",
                   side_effect=[RuntimeError("temporary RPC failure"), [{
                       "launchpad": "Pump.fun", "token_address": "MintRetry",
                       "discovered_at": 1790000000
                   }]]):
            first = replay_pending_launch_signatures(state, (PUMP_PROGRAM,))
            self.assertEqual(first["failed"], 1)
            self.assertEqual(state["pending_launch_signatures"][PUMP_PROGRAM], ["launch-signature"])
            second = replay_pending_launch_signatures(state, (PUMP_PROGRAM,))
        self.assertEqual(second["failed"], 0)
        self.assertEqual(second["new_launch_tokens"], 1)
        self.assertNotIn(PUMP_PROGRAM, state["pending_launch_signatures"])
        self.assertEqual(state["program_cursors"][PUMP_PROGRAM], "later-non-launch-signature")
        self.assertEqual(len(state["events"]), 1)

    def test_pending_launch_retry_is_bounded_and_preserves_unattempted_signatures(self):
        from meme_researcher.solana_launch_stream import replay_pending_launch_signatures
        state = {"pending_launch_signatures": {PUMP_PROGRAM: ["s1", "s2", "s3"]}}
        seen = []
        def extractor(signature, program):
            seen.append(signature)
            return []
        result = replay_pending_launch_signatures(state, (PUMP_PROGRAM,), max_per_program=2, extractor=extractor)
        self.assertEqual(seen, ["s1", "s2"])
        self.assertEqual(result["remaining"], 1)
        self.assertEqual(state["pending_launch_signatures"][PUMP_PROGRAM], ["s3"])

    def test_pending_retry_summary_counts_unrecognized_persisted_queue_entries(self):
        from meme_researcher.solana_launch_stream import replay_pending_launch_signatures
        state = {"pending_launch_signatures": {
            PUMP_PROGRAM: ["known-1"],
            "retired-program-id": ["legacy-1", "legacy-2"],
        }}
        attempted = []
        def extractor(signature, program):
            attempted.append((signature, program))
            return []
        result = replay_pending_launch_signatures(
            state, (PUMP_PROGRAM,), extractor=extractor
        )
        self.assertEqual(attempted, [("known-1", PUMP_PROGRAM)])
        self.assertEqual(result["queued_before"], 3)
        self.assertEqual(result["attempted"], 1)
        self.assertEqual(result["remaining"], 2)
        self.assertEqual(result["remaining_by_program"], {
            "retired-program-id": 2,
        })
        self.assertEqual(result["unrecognized_programs"], ["retired-program-id"])
        self.assertEqual(state["pending_launch_signatures"]["retired-program-id"],
                         ["legacy-1", "legacy-2"])


    def test_pending_launch_queue_rejects_empty_and_caps_duplicates(self):
        from meme_researcher.solana_launch_stream import queue_pending_launch_signature
        state = {}
        self.assertFalse(queue_pending_launch_signature(state, PUMP_PROGRAM, ""))
        self.assertFalse(queue_pending_launch_signature(state, "", "sig"))
        self.assertTrue(queue_pending_launch_signature(state, PUMP_PROGRAM, "sig"))
        self.assertFalse(queue_pending_launch_signature(state, PUMP_PROGRAM, "sig"))
        self.assertEqual(state["pending_launch_signatures"][PUMP_PROGRAM], ["sig"])

class SolanaV1TransactionCompatibilityTests(unittest.TestCase):
    def test_launch_and_funding_readers_request_v1_transactions(self):
        launch_configs = []

        def launch_rpc(method, params):
            self.assertEqual(method, "getTransaction")
            launch_configs.append(params[1])
            return {
                "slot": 456,
                "blockTime": 1790000000,
                "version": 1,
                "transaction": {"message": {"transactionConfig": {
                    "computeUnitLimit": 30000, "priorityFee": None
                }, "instructions": []}},
                "meta": {
                    "err": None,
                    "logMessages": ["Program log: Instruction: CreateV2"],
                    "preTokenBalances": [],
                    "postTokenBalances": [{"mint": "MintV1"}],
                },
            }

        rows = extract_launches("sig-v1", PUMP_PROGRAM, rpc_call=launch_rpc)
        self.assertEqual(rows[0]["token_address"], "MintV1")
        self.assertEqual(launch_configs[0]["maxSupportedTransactionVersion"], 1)

        funding_configs = []

        def funding_rpc(method, params):
            if method == "getSignaturesForAddress":
                return [{"signature": "funding-v1", "blockTime": 1500, "err": None}]
            self.assertEqual(method, "getTransaction")
            funding_configs.append(params[1])
            return {
                "version": 1,
                "transaction": {"message": {"transactionConfig": {
                    "computeUnitLimit": 30000, "priorityFee": None
                }, "instructions": [{
                    "parsed": {"type": "transfer", "info": {
                        "source": "FUNDER", "destination": "BUYER", "lamports": 1000000000
                    }}
                }]}},
                "meta": {"err": None, "innerInstructions": []},
            }

        edges = fetch_direct_funding_edges(
            ["BUYER"], before_timestamp=2000, rpc_call=funding_rpc,
            max_wallets=1, max_signatures_per_wallet=10, lookback_seconds=86400,
        )
        self.assertEqual(edges["BUYER"][0]["source"], "FUNDER")
        self.assertEqual(funding_configs[0]["maxSupportedTransactionVersion"], 1)


class PumpFunGapTradeReplayTests(unittest.TestCase):
    def test_gap_replay_decodes_pump_fun_trade_logs_and_keeps_cursor_semantics(self):
        from meme_researcher.solana_launch_stream import replay_program_gaps
        from meme_researcher.pump_fun_decoder import TRADE_EVENT_DISCRIMINATOR
        import base64
        import struct

        mint = bytes(range(1, 33))
        wallet = bytes(range(33, 65))
        raw = (
            TRADE_EVENT_DISCRIMINATOR + mint
            + struct.pack("<QQB", 2_000_000_000, 12345, 1)
            + wallet
            + struct.pack("<qQQQQ", 1790000000, 5_000_000_000, 10_000_000, 4_000_000_000, 8_000_000)
        )
        payload = base64.b64encode(raw).decode("ascii")
        calls = []

        def fake_rpc(method, params):
            calls.append((method, params))
            if method == "getSignaturesForAddress":
                return [
                    {"signature": "newest", "err": None},
                    {"signature": "saved-cursor", "err": None},
                ]
            if method == "getTransaction":
                return {
                    "slot": 987,
                    "meta": {"err": None, "logMessages": [f"Program data: {payload}", "Program log: Instruction: Buy"]},
                    "transaction": {"message": {"instructions": []}},
                }
            raise AssertionError(method)

        state = {"program_cursors": {PUMP_PROGRAM: "saved-cursor"}}
        result = replay_program_gaps(state, (PUMP_PROGRAM,), rpc_call=fake_rpc, limit=10)

        self.assertEqual(result["programs"][PUMP_PROGRAM]["status"], "complete")
        self.assertEqual(result["pump_fun_events_replayed"], 1)
        self.assertEqual(result["programs"][PUMP_PROGRAM]["pump_fun_events_replayed"], 1)
        self.assertEqual(len(state["pump_fun_events"]), 1)
        event = state["pump_fun_events"][0]
        self.assertEqual(event["signature"], "newest")
        self.assertEqual(event["slot"], 987)
        self.assertEqual(event["event_type"], "trade")
        self.assertEqual(event["side"], "buy")
        self.assertEqual(event["sol_amount_lamports"], 2_000_000_000)
        self.assertEqual(state["program_cursors"][PUMP_PROGRAM], "newest")
        self.assertEqual(len([x for x in calls if x[0] == "getTransaction"]), 1)

    def test_gap_replay_retries_unavailable_transaction_without_advancing_cursor(self):
        from meme_researcher.solana_launch_stream import replay_program_gaps

        def fake_rpc(method, params):
            if method == "getSignaturesForAddress":
                return [
                    {"signature": "newest", "err": None},
                    {"signature": "saved-cursor", "err": None},
                ]
            if method == "getTransaction":
                return None
            raise AssertionError(method)

        state = {"program_cursors": {PUMP_PROGRAM: "saved-cursor"}}
        result = replay_program_gaps(state, (PUMP_PROGRAM,), rpc_call=fake_rpc, limit=10)
        self.assertEqual(result["programs"][PUMP_PROGRAM]["retry_errors"], 1)
        self.assertEqual(state["program_cursors"][PUMP_PROGRAM], "saved-cursor")
        self.assertEqual(state["gap_backfill"][PUMP_PROGRAM]["signatures"][0]["signature"], "newest")


class SubscriptionCoverageTests(unittest.TestCase):
    def test_missing_subscription_ack_is_reported_as_partial_or_unavailable(self):
        from meme_researcher.solana_launch_stream import subscription_coverage
        programs = (PUMP_PROGRAM, RAYDIUM_LAUNCHLAB_PROGRAM, METEORA_DBC_PROGRAM, HEAVEN_PROGRAM)

        partial = subscription_coverage(programs, {PUMP_PROGRAM: 123})
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["confirmed"], 1)
        self.assertEqual(partial["missing_programs"], list(programs[1:]))

        unavailable = subscription_coverage(programs, {})
        self.assertEqual(unavailable["status"], "unavailable")
        self.assertEqual(unavailable["confirmed"], 0)

    def test_all_program_subscription_acks_are_reported_complete(self):
        from meme_researcher.solana_launch_stream import subscription_coverage
        programs = (PUMP_PROGRAM, RAYDIUM_LAUNCHLAB_PROGRAM)
        result = subscription_coverage(programs, {PUMP_PROGRAM: 1, RAYDIUM_LAUNCHLAB_PROGRAM: 2})
        self.assertEqual(result, {
            "expected": 2, "confirmed": 2, "missing_programs": [], "status": "complete"
        })


class SubscriptionAckTimeoutTests(unittest.TestCase):
    def test_unconfirmed_subscriptions_use_short_ack_deadline(self):
        from meme_researcher.solana_launch_stream import subscription_receive_timeout
        self.assertEqual(subscription_receive_timeout(300.0, 15.0, 1, 4, now=0.0), 15.0)

    def test_fully_confirmed_subscriptions_use_remaining_listener_window(self):
        from meme_researcher.solana_launch_stream import subscription_receive_timeout
        self.assertEqual(subscription_receive_timeout(300.0, 15.0, 4, 4, now=10.0), 290.0)

    def test_expired_ack_deadline_uses_small_positive_timeout_for_prompt_failure(self):
        from meme_researcher.solana_launch_stream import subscription_receive_timeout
        self.assertEqual(subscription_receive_timeout(300.0, 15.0, 0, 4, now=20.0), 0.1)
