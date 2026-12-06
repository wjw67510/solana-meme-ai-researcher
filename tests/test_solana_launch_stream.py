import tempfile
import unittest
from pathlib import Path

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

    def test_jupiter_studio_suffix_is_attributed_without_guessing_other_dbc_tokens(self):
        def fake_rpc(method, params):
            return {"slot": 321, "blockTime": 1790000000, "meta": {
                "err": None,
                "logMessages": ["Program log: Instruction: initialize_virtual_pool_with_spl_token"],
                "preTokenBalances": [],
                "postTokenBalances": [{"mint": "MintWithSuffixjups"}],
            }}
        rows = extract_launches("sigjups", METEORA_DBC_PROGRAM, rpc_call=fake_rpc)
        self.assertEqual(rows[0]["launchpad"], "Jupiter Studio")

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
