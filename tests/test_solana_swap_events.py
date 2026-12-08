import base64
import unittest

from meme_researcher.solana_swap_events import (
    ANCHOR_EVENT_CPI_TAG,
    RAYDIUM_CLMM_PROGRAM_ID,
    RAYDIUM_CLMM_SWAP_EVENT_DISCRIMINATOR,
    _base58_encode,
    _raydium_events_from_logs,
    attach_raydium_clmm_event_ids,
    decode_raydium_clmm_swap_event,
)


def make_swap_event(pool_bytes, sender_bytes, zero_for_one=1, cpi=False, extended=False):
    raw = (
        RAYDIUM_CLMM_SWAP_EVENT_DISCRIMINATOR
        + pool_bytes
        + sender_bytes
        + (b"\x01" * 64)
        + (123).to_bytes(8, "little")
        + (0).to_bytes(8, "little")
        + (456).to_bytes(8, "little")
        + (0).to_bytes(8, "little")
        + bytes([zero_for_one])
        + (789).to_bytes(16, "little")
        + (999).to_bytes(16, "little")
        + (12).to_bytes(4, "little", signed=True)
    )
    if extended:
        raw += (3).to_bytes(8, "little") + (4).to_bytes(8, "little")
    if cpi:
        raw = ANCHOR_EVENT_CPI_TAG + raw
    return base64.b64encode(raw).decode("ascii")


def rpc_result(signature, block_time, log_messages, slot=999):
    return {
        "result": {
            "slot": slot,
            "blockTime": block_time,
            "transaction": {"signatures": [signature], "message": {}},
            "meta": {"err": None, "logMessages": log_messages, "innerInstructions": []},
        }
    }


def logs_for(*encoded_events):
    logs = [f"Program {RAYDIUM_CLMM_PROGRAM_ID} invoke [1]"]
    logs.extend(f"Program data: {encoded}" for encoded in encoded_events)
    logs.append(f"Program {RAYDIUM_CLMM_PROGRAM_ID} success")
    return logs


class RaydiumClmmSwapEventTests(unittest.TestCase):
    def setUp(self):
        self.pool_bytes = bytes(range(1, 33))
        self.sender_bytes = bytes(range(33, 65))
        self.pool = _base58_encode(self.pool_bytes)
        self.sender = _base58_encode(self.sender_bytes)

    def test_decodes_swap_event_identity_and_direction(self):
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes, zero_for_one=1)
        event = decode_raydium_clmm_swap_event(encoded)
        self.assertEqual(event, {
            "pool_state": self.pool,
            "sender": self.sender,
            "zero_for_one": True,
        })

    def test_decodes_current_extended_idl_and_anchor_cpi_event_layouts(self):
        for encoded in (
            make_swap_event(self.pool_bytes, self.sender_bytes, extended=True),
            make_swap_event(self.pool_bytes, self.sender_bytes, cpi=True),
        ):
            with self.subTest(encoded=encoded[:20]):
                self.assertEqual(
                    decode_raydium_clmm_swap_event(encoded)["pool_state"], self.pool
                )

    def test_rejects_malformed_discriminator_length_and_boolean(self):
        valid = base64.b64decode(make_swap_event(self.pool_bytes, self.sender_bytes))
        self.assertIsNone(decode_raydium_clmm_swap_event("not-base64!"))
        self.assertIsNone(decode_raydium_clmm_swap_event(base64.b64encode(b"bad").decode()))
        self.assertIsNone(decode_raydium_clmm_swap_event(base64.b64encode(valid[:-1]).decode()))
        invalid_bool = valid[:168] + b"\x02" + valid[169:]
        self.assertIsNone(decode_raydium_clmm_swap_event(base64.b64encode(invalid_bool).decode()))

    def test_only_program_data_emitted_by_raydium_is_decoded(self):
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        logs = [
            "Program 11111111111111111111111111111111 invoke [1]",
            f"Program data: {encoded}",
            f"Program {RAYDIUM_CLMM_PROGRAM_ID} invoke [2]",
            f"Program data: {encoded}",
            f"Program {RAYDIUM_CLMM_PROGRAM_ID} success",
            "Program 11111111111111111111111111111111 success",
        ]
        events = _raydium_events_from_logs(logs)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_ordinal"], 0)

    def test_unique_gecko_row_gets_rpc_verified_event_id(self):
        signature = "transaction-signature-1"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        result = rpc_result(signature, 1001, logs_for(encoded))
        calls = []

        def fake_post(url, payload, timeout=15):
            calls.append((url, payload, timeout))
            return result

        rows = [{
            "timestamp": 1001, "wallet_address": self.sender, "side": "buy",
            "token_delta": 12.5, "tx_hash": signature,
        }]
        attached = attach_raydium_clmm_event_ids(
            rows, self.pool, fake_post, rpc_urls=["https://rpc.example"]
        )
        self.assertEqual(attached[0]["signature"], signature)
        self.assertEqual(attached[0]["event_id"], f"{signature}:raydium-clmm:0")
        self.assertEqual(attached[0]["event_index"], 0)
        self.assertEqual(attached[0]["slot"], 999)
        self.assertEqual(attached[0]["swap_event_source"], "solana_rpc_raydium_clmm_anchor_swap_event")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["method"], "getTransaction")

    def test_multiple_senders_in_one_transaction_get_distinct_event_ids(self):
        other_sender_bytes = bytes(range(65, 97))
        other_sender = _base58_encode(other_sender_bytes)
        signature = "transaction-signature-2"
        encoded_a = make_swap_event(self.pool_bytes, self.sender_bytes)
        encoded_b = make_swap_event(self.pool_bytes, other_sender_bytes, zero_for_one=0)
        result = rpc_result(signature, 1001, logs_for(encoded_a, encoded_b))
        rows = [
            {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
             "side": "buy", "token_delta": 10},
            {"timestamp": 1001, "wallet_address": other_sender, "tx_hash": signature,
             "side": "sell", "token_delta": 20},
        ]
        attached = attach_raydium_clmm_event_ids(
            rows, self.pool, lambda *_args, **_kwargs: result,
            rpc_urls=["https://rpc.example"],
        )
        self.assertEqual(attached[0]["event_index"], 0)
        self.assertEqual(attached[1]["event_index"], 1)
        self.assertNotEqual(attached[0]["event_id"], attached[1]["event_id"])

    def test_verified_block_time_controls_window_boundary_and_preserves_provider_time(self):
        from meme_researcher.wallet_flow import analyze_early_wallet_flow
        signature_outside = "transaction-signature-blocktime-outside"
        signature_boundary = "transaction-signature-blocktime-boundary"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        payloads = {
            signature_outside: rpc_result(signature_outside, 1301, logs_for(encoded)),
            signature_boundary: rpc_result(signature_boundary, 1300, logs_for(encoded)),
        }
        rows = [
            {"timestamp": 1299, "wallet_address": self.sender, "tx_hash": signature_outside,
             "side": "buy", "token_delta": 10},
            {"timestamp": 1299, "wallet_address": self.sender, "tx_hash": signature_boundary,
             "side": "buy", "token_delta": 10},
        ]

        attached = attach_raydium_clmm_event_ids(
            rows, self.pool,
            lambda _url, payload, **_kwargs: payloads[payload["params"][0]],
            rpc_urls=["https://rpc.example"],
        )
        self.assertEqual([row["source_timestamp"] for row in attached], [1299, 1299])
        self.assertEqual([row["timestamp"] for row in attached], [1301, 1300])
        flow = analyze_early_wallet_flow(attached, 1000)
        self.assertEqual(flow["windows"]["5m"]["buy_transactions"], 1)

    def test_same_wallet_multiple_rows_or_events_remain_unkeyed(self):
        signature = "transaction-signature-3"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        result = rpc_result(signature, 1001, logs_for(encoded))
        duplicate_rows = [
            {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
             "side": "buy", "token_delta": 10},
            {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
             "side": "buy", "token_delta": 11},
        ]
        attached_rows = attach_raydium_clmm_event_ids(
            duplicate_rows, self.pool, lambda *_args, **_kwargs: result,
            rpc_urls=["https://rpc.example"],
        )
        self.assertTrue(all("event_id" not in row for row in attached_rows))

        two_events = logs_for(encoded, encoded)
        result_two = rpc_result(signature, 1001, two_events)
        single_row = [{"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
                       "side": "buy", "token_delta": 10}]
        attached_events = attach_raydium_clmm_event_ids(
            single_row, self.pool, lambda *_args, **_kwargs: result_two,
            rpc_urls=["https://rpc.example"],
        )
        self.assertNotIn("event_id", attached_events[0])

    def test_same_wallet_row_outside_timestamp_tolerance_keeps_both_rows_unkeyed(self):
        signature = "transaction-signature-time-ambiguity"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        result = rpc_result(signature, 1001, logs_for(encoded))
        rows = [
            {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
             "side": "buy", "token_delta": 10},
            {"timestamp": 1020, "wallet_address": self.sender, "tx_hash": signature,
             "side": "buy", "token_delta": 11},
        ]
        attached = attach_raydium_clmm_event_ids(
            rows, self.pool, lambda *_args, **_kwargs: result,
            rpc_urls=["https://rpc.example"],
        )
        self.assertTrue(all("event_id" not in row for row in attached))

    def test_mismatched_signature_pool_sender_or_timestamp_remains_unkeyed(self):
        signature = "transaction-signature-4"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        base_result = rpc_result(signature, 1001, logs_for(encoded))
        cases = [
            rpc_result("different-signature", 1001, logs_for(encoded)),
            rpc_result(signature, 1001, logs_for(make_swap_event(bytes(range(2, 34)), self.sender_bytes))),
            rpc_result(signature, 1001, logs_for(make_swap_event(self.pool_bytes, bytes(range(65, 97))))),
            rpc_result(signature, 2000, logs_for(encoded)),
        ]
        for result in cases:
            with self.subTest(result=result["result"]["blockTime"]):
                row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
                       "side": "buy", "token_delta": 10}
                attached = attach_raydium_clmm_event_ids(
                    [row], self.pool, lambda *_args, _result=result, **_kwargs: _result,
                    rpc_urls=["https://rpc.example"],
                )
                self.assertNotIn("event_id", attached[0])

    def test_failed_or_unavailable_rpc_is_not_replaced_with_transaction_hash_identity(self):
        signature = "transaction-signature-5"
        row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
               "side": "buy", "token_delta": 10}
        attached = attach_raydium_clmm_event_ids(
            [row], self.pool, lambda *_args, **_kwargs: {"error": {"code": -1}},
            rpc_urls=["https://rpc.example"],
        )
        self.assertNotIn("event_id", attached[0])
        self.assertNotIn("signature", attached[0])

    def test_rpc_falls_back_after_endpoint_failure(self):
        signature = "transaction-signature-fallback"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        result = rpc_result(signature, 1001, logs_for(encoded))
        calls = []

        def fake_post(url, payload, timeout=15):
            calls.append(url)
            if url == "https://rpc-one.example":
                raise RuntimeError("endpoint unavailable")
            return result

        row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
               "side": "buy", "token_delta": 10}
        attached = attach_raydium_clmm_event_ids(
            [row], self.pool, fake_post,
            rpc_urls=["https://rpc-one.example", "https://rpc-two.example"],
        )
        self.assertEqual(attached[0]["event_index"], 0)
        self.assertEqual(calls, ["https://rpc-one.example", "https://rpc-two.example"])

    def test_transaction_with_missing_or_failed_meta_error_marker_is_rejected(self):
        signature = "transaction-signature-meta"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        for meta in (
            {"logMessages": logs_for(encoded)},
            {"err": {"InstructionError": [0, "Custom"]}, "logMessages": logs_for(encoded)},
        ):
            row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
                   "side": "buy", "token_delta": 10}
            payload = {"result": {
                "slot": 1, "blockTime": 1001,
                "transaction": {"signatures": [signature]},
                "meta": meta,
            }}
            attached = attach_raydium_clmm_event_ids(
                [row], self.pool, lambda *_args, _payload=payload, **_kwargs: _payload,
                rpc_urls=["https://rpc.example"],
            )
            self.assertNotIn("event_id", attached[0])

    def test_decodes_real_anchor_event_cpi_instruction_from_inner_instructions(self):
        import base64
        from meme_researcher.solana_swap_events import (
            ANCHOR_EVENT_CPI_TAG, _raydium_events_from_inner_instructions,
        )
        raw_event = base64.b64decode(make_swap_event(self.pool_bytes, self.sender_bytes))
        cpi_data = ANCHOR_EVENT_CPI_TAG + raw_event
        meta = {"innerInstructions": [{
            "index": 2,
            "instructions": [{
                "programIdIndex": 0,
                "data": _base58_encode(cpi_data),
            }],
        }]}
        transaction = {"transaction": {"message": {"accountKeys": [RAYDIUM_CLMM_PROGRAM_ID]}}}
        events = _raydium_events_from_inner_instructions(meta, transaction)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["pool_state"], self.pool)
        self.assertEqual(events[0]["sender"], self.sender)
        self.assertEqual(events[0]["outer_instruction_index"], 2)
        self.assertEqual(events[0]["inner_instruction_index"], 0)

    def test_inner_instruction_program_id_index_resolves_loaded_address(self):
        import base64
        from meme_researcher.solana_swap_events import (
            ANCHOR_EVENT_CPI_TAG, _raydium_events_from_inner_instructions,
        )
        raw_event = base64.b64decode(make_swap_event(self.pool_bytes, self.sender_bytes))
        meta = {
            "loadedAddresses": {"writable": [RAYDIUM_CLMM_PROGRAM_ID], "readonly": []},
            "innerInstructions": [{
                "index": 1,
                "instructions": [{
                    "programIdIndex": 1,
                    "data": _base58_encode(ANCHOR_EVENT_CPI_TAG + raw_event),
                }],
            }],
        }
        transaction = {"transaction": {"message": {"accountKeys": ["11111111111111111111111111111111"]}}}
        events = _raydium_events_from_inner_instructions(meta, transaction)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["pool_state"], self.pool)

    def test_missing_null_or_malformed_event_channel_keeps_trade_unkeyed(self):
        signature = "transaction-signature-missing-channel"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        cases = [
            {"err": None, "logMessages": logs_for(encoded), "innerInstructions": None},
            {"err": None, "logMessages": logs_for(encoded)},
            {"err": None, "logMessages": "not-a-list", "innerInstructions": []},
            {"err": None, "logMessages": [], "innerInstructions": "not-a-list"},
        ]
        for meta in cases:
            row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
                   "side": "buy", "token_delta": 10}
            payload = {"result": {
                "slot": 1, "blockTime": 1001,
                "transaction": {
                    "signatures": [signature],
                    "message": {"accountKeys": [RAYDIUM_CLMM_PROGRAM_ID]},
                },
                "meta": meta,
            }}
            attached = attach_raydium_clmm_event_ids(
                [row], self.pool, lambda *_args, _payload=payload, **_kwargs: _payload,
                rpc_urls=["https://rpc.example"],
            )
            self.assertNotIn("event_id", attached[0])

    def test_explicit_empty_event_channels_allow_log_event_matching(self):
        signature = "transaction-signature-explicit-empty-inner"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        result = rpc_result(signature, 1001, logs_for(encoded))
        self.assertEqual(result["result"]["meta"]["innerInstructions"], [])
        row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
               "side": "buy", "token_delta": 10}
        attached = attach_raydium_clmm_event_ids(
            [row], self.pool, lambda *_args, **_kwargs: result,
            rpc_urls=["https://rpc.example"],
        )
        self.assertIn("event_id", attached[0])

    def test_truncated_logs_or_mixed_log_and_cpi_channels_never_assign_event_id(self):
        import base64
        signature = "transaction-signature-truncated"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        truncated = rpc_result(signature, 1001, logs_for(encoded) + ["Log truncated"])
        row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
               "side": "buy", "token_delta": 10}
        attached = attach_raydium_clmm_event_ids(
            [row], self.pool, lambda *_args, **_kwargs: truncated,
            rpc_urls=["https://rpc.example"],
        )
        self.assertNotIn("event_id", attached[0])

        raw_event = base64.b64decode(encoded)
        cpi_result = rpc_result(signature, 1001, logs_for(encoded))
        cpi_result["result"]["meta"]["innerInstructions"] = [{
            "index": 0,
            "instructions": [{
                "programId": RAYDIUM_CLMM_PROGRAM_ID,
                "data": _base58_encode(ANCHOR_EVENT_CPI_TAG + raw_event),
            }],
        }]
        second_row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
                      "side": "buy", "token_delta": 10}
        attached_mixed = attach_raydium_clmm_event_ids(
            [second_row], self.pool, lambda *_args, **_kwargs: cpi_result,
            rpc_urls=["https://rpc.example"],
        )
        self.assertNotIn("event_id", attached_mixed[0])

    def test_overflowing_rpc_or_trade_timestamp_is_rejected_without_crashing(self):
        signature = "transaction-signature-overflow"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        cases = [
            (rpc_result(signature, 10 ** 400, logs_for(encoded)), 1001),
            (rpc_result(signature, 1001, logs_for(encoded)), 10 ** 400),
        ]
        for result, timestamp in cases:
            row = {"timestamp": timestamp, "wallet_address": self.sender, "tx_hash": signature,
                   "side": "buy", "token_delta": 10}
            attached = attach_raydium_clmm_event_ids(
                [row], self.pool, lambda *_args, _result=result, **_kwargs: _result,
                rpc_urls=["https://rpc.example"],
            )
            self.assertNotIn("event_id", attached[0])

    def test_rpc_request_budget_caps_endpoint_fallback_http_attempts(self):
        signature = "transaction-signature-http-budget"
        calls = []
        budget = {"remaining": 1, "used": 0}
        def fake_post(url, payload, timeout=15):
            calls.append(url)
            raise RuntimeError("endpoint unavailable")
        row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
               "side": "buy", "token_delta": 10}
        attached = attach_raydium_clmm_event_ids(
            [row], self.pool, fake_post,
            rpc_urls=["https://rpc-one.example", "https://rpc-two.example"],
            request_budget=budget,
        )
        self.assertNotIn("event_id", attached[0])
        self.assertEqual(calls, ["https://rpc-one.example"])
        self.assertEqual(budget, {"remaining": 0, "used": 1, "signatures_attempted": 1})

    def test_shared_deadline_caps_each_rpc_timeout_and_stops_endpoint_fallback(self):
        signature = "transaction-signature-deadline"
        calls = []
        clock = [100.0]
        budget = {
            "remaining": 5, "used": 0, "signatures_attempted": 0,
            "deadline_monotonic": 104.0,
            "monotonic": lambda: clock[0],
        }

        def slow_post(url, payload, timeout=15):
            calls.append((url, timeout))
            clock[0] = 104.0
            raise TimeoutError("request consumed remaining deadline")

        row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
               "side": "buy", "token_delta": 10}
        attached = attach_raydium_clmm_event_ids(
            [row], self.pool, slow_post,
            rpc_urls=["https://rpc-one.example", "https://rpc-two.example"],
            request_budget=budget,
        )
        self.assertNotIn("event_id", attached[0])
        self.assertEqual(calls, [("https://rpc-one.example", 4.0)])
        self.assertEqual(budget["remaining"], 0)

    def test_expired_shared_deadline_prevents_any_rpc_request(self):
        signature = "transaction-signature-deadline-expired"
        calls = []
        budget = {
            "remaining": 5, "used": 0, "signatures_attempted": 0,
            "deadline_monotonic": 99.0,
            "monotonic": lambda: 100.0,
        }
        row = {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature,
               "side": "buy", "token_delta": 10}
        attached = attach_raydium_clmm_event_ids(
            [row], self.pool, lambda *args, **kwargs: calls.append(args),
            rpc_urls=["https://rpc-one.example"],
            request_budget=budget,
        )
        self.assertNotIn("event_id", attached[0])
        self.assertEqual(calls, [])
        self.assertEqual(budget["remaining"], 0)

    def test_signature_lookup_budget_leaves_unqueried_rows_unkeyed(self):
        signature_a = "transaction-signature-budget-a"
        signature_b = "transaction-signature-budget-b"
        encoded = make_swap_event(self.pool_bytes, self.sender_bytes)
        payloads = {
            signature_a: rpc_result(signature_a, 1001, logs_for(encoded)),
            signature_b: rpc_result(signature_b, 1001, logs_for(encoded)),
        }
        calls = []

        def fake_post(url, payload, timeout=15):
            signature = payload["params"][0]
            calls.append(signature)
            return payloads[signature]

        rows = [
            {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature_a,
             "side": "buy", "token_delta": 10},
            {"timestamp": 1001, "wallet_address": self.sender, "tx_hash": signature_b,
             "side": "buy", "token_delta": 10},
        ]
        attached = attach_raydium_clmm_event_ids(
            rows, self.pool, fake_post, rpc_urls=["https://rpc.example"], max_signatures=1,
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("event_id", attached[0])
        self.assertNotIn("event_id", attached[1])

    def test_signature_budget_is_bounded(self):
        with self.assertRaises(ValueError):
            attach_raydium_clmm_event_ids([], self.pool, lambda *_args: {}, max_signatures=True)
