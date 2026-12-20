import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import meme_researcher.fourmeme_launch_stream as fourmeme_module

from meme_researcher.fourmeme_launch_stream import (
    FOUR_MEME_TOKEN_MANAGER_V2,
    decode_token_create_log,
    record_events,
    scan_recent_events,
    _save,
    _load,
)


def _abi_word(value: int) -> bytes:
    return value.to_bytes(32, "big")


def _abi_address(value: str) -> bytes:
    return bytes.fromhex(value.removeprefix("0x").rjust(64, "0"))


def _abi_string(value: str) -> bytes:
    raw = value.encode()
    return _abi_word(len(raw)) + raw + bytes((32 - len(raw) % 32) % 32)


def _token_create_log():
    name, symbol = "Test Meme", "TEST"
    head_size = 8 * 32
    name_tail = _abi_string(name)
    symbol_tail = _abi_string(symbol)
    head = b"".join([
        _abi_address("0x1111111111111111111111111111111111111111"),
        _abi_address("0x2222222222222222222222222222222222222222"),
        _abi_word(77),
        _abi_word(head_size),
        _abi_word(head_size + len(name_tail)),
        _abi_word(1_000_000),
        _abi_word(1_790_000_000),
        _abi_word(123),
    ])
    return {
        "address": FOUR_MEME_TOKEN_MANAGER_V2,
        "data": "0x" + (head + name_tail + symbol_tail).hex(),
        "blockNumber": "0x1234",
        "transactionHash": "0xabc",
        "logIndex": "0x0",
    }


class FourMemeLaunchStreamTests(unittest.TestCase):
    def test_rpc_fails_over_when_primary_node_has_pruned_history(self):
        requested = []

        class Response:
            def __init__(self, payload):
                self.payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(self.payload).encode()

        def fake_urlopen(request, timeout):
            requested.append(request.full_url)
            if len(requested) == 1:
                return Response({"error": {"code": 4444, "message": "pruned history unavailable"}})
            return Response({"result": "0x123"})

        with patch.object(fourmeme_module, "BSC_RPC_HTTP", "https://primary.example"), patch.object(
            fourmeme_module, "BSC_RPC_FALLBACKS", ("https://fallback.example",)
        ), patch.object(fourmeme_module, "urlopen", side_effect=fake_urlopen), patch.object(
            fourmeme_module, "_RPC_LAST_GOOD_ENDPOINT", None
        ):
            result = fourmeme_module._rpc("eth_getLogs", [{"fromBlock": "0x1"}])

        self.assertEqual(result, "0x123")
        self.assertEqual(requested, ["https://primary.example", "https://fallback.example"])

    def test_rpc_reuses_the_last_successful_endpoint(self):
        requested = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"result": "0x123"}).encode()

        def fake_urlopen(request, timeout):
            requested.append(request.full_url)
            if request.full_url.endswith("primary.example"):
                return type("ErrorResponse", (), {
                    "__enter__": lambda self: self,
                    "__exit__": lambda self, *args: False,
                    "read": lambda self: json.dumps({"error": {"code": 4444, "message": "pruned"}}).encode(),
                })()
            return Response()

        with patch.object(fourmeme_module, "BSC_RPC_HTTP", "https://primary.example"), patch.object(
            fourmeme_module, "BSC_RPC_FALLBACKS", ("https://fallback.example",)
        ), patch.object(fourmeme_module, "urlopen", side_effect=fake_urlopen), patch.object(
            fourmeme_module, "_RPC_LAST_GOOD_ENDPOINT", None
        ):
            fourmeme_module._rpc("eth_getLogs", [{"fromBlock": "0x1"}])
            requested.clear()
            fourmeme_module._rpc("eth_blockNumber", [])

        self.assertEqual(requested, ["https://fallback.example"])

    def test_decodes_official_token_create_event(self):
        row = decode_token_create_log(_token_create_log())
        self.assertEqual(row["chain"], "bsc")
        self.assertEqual(row["launchpad"], "four.meme")
        self.assertEqual(row["token_address"], "0x2222222222222222222222222222222222222222")
        self.assertEqual(row["token_name"], "Test Meme")
        self.assertEqual(row["token_symbol"], "TEST")
        self.assertEqual(row["creator_address"], "0x1111111111111111111111111111111111111111")
        self.assertEqual(row["block_number"], 0x1234)

    def test_rejects_other_contract_and_non_tokencreate_logs(self):
        log = _token_create_log()
        log["address"] = "0x0000000000000000000000000000000000000001"
        self.assertIsNone(decode_token_create_log(log))
        self.assertIsNone(decode_token_create_log({"address": FOUR_MEME_TOKEN_MANAGER_V2, "data": "0x" + "00" * 256}))

    def test_scanner_splits_ranges_when_public_rpc_limit_is_exceeded(self):
        calls = []
        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(2000)
            query = params[0]
            start = int(query["fromBlock"], 16)
            end = int(query["toBlock"], 16)
            calls.append((start, end))
            if end - start + 1 > 50:
                raise RuntimeError("{'code': -32602, 'message': 'query exceeds max block range 10000'}")
            return []
        with tempfile.TemporaryDirectory() as folder:
            result = scan_recent_events(
                Path(folder) / "fourmeme.json", rpc_call=fake_rpc, max_block_span=200
            )
        self.assertEqual(result["status"], "completed")
        self.assertGreater(len(calls), 2)


    def test_recent_launch_window_covers_last_50000_blocks_while_backfill_runs(self):
        attempts = []
        accepted = []
        target = 99900
        log = _token_create_log()
        log["blockNumber"] = hex(target)
        raw = bytearray(bytes.fromhex(log["data"].removeprefix("0x")))
        # Keep TokenCreate's on-chain launchTime explicitly valid, so this test
        # isolates event discovery rather than block-timestamp backfill.
        raw[6 * 32:7 * 32] = _abi_word(1_790_000_000)
        log["data"] = "0x" + raw.hex()

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(100000)
            if method == "eth_getLogs":
                query = params[0]
                start = int(query["fromBlock"], 16)
                end = int(query["toBlock"], 16)
                attempts.append((start, end))
                if end - start + 1 > 10000:
                    raise RuntimeError("query exceeds max block range 10000")
                accepted.append((start, end))
                return [log] if start <= target <= end else []
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            _save(path, {"events": {}, "next_block": 100})
            result = scan_recent_events(
                path, rpc_call=fake_rpc, max_block_span=30000,
                recent_window_blocks=50000,
            )
            saved = _load(path)

        self.assertTrue(result["backfill_pending"])
        self.assertEqual(result["recent_from_block"], 50001)
        self.assertEqual(result["recent_to_block"], 100000)
        self.assertEqual(result["new_tokens"], 1)
        self.assertEqual(len(saved["events"]), 1)
        self.assertGreater(len(attempts), len(accepted))
        self.assertTrue(all(end - start + 1 <= 10000 for start, end in accepted if end >= start))
        self.assertTrue(any(start <= target <= end for start, end in accepted))

    def test_scanner_retries_when_rpc_head_moves_back_one_block(self):
        calls = []
        block_number_calls = 0

        def fake_rpc(method, params):
            nonlocal block_number_calls
            if method == "eth_blockNumber":
                block_number_calls += 1
                return hex(100 if block_number_calls == 1 else 99)
            if method == "eth_getLogs":
                query = params[0]
                start = int(query["fromBlock"], 16)
                end = int(query["toBlock"], 16)
                calls.append((start, end))
                if end > 99:
                    raise RuntimeError("{'code': -32602, 'message': 'block range extends beyond current head block: requested 100, head 99'}")
                return []
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            result = scan_recent_events(
                path, rpc_call=fake_rpc, max_block_span=100, recent_window_blocks=100
            )
            state = _load(path)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["to_block"], 99)
        self.assertEqual(result["next_block"], 100)
        self.assertEqual(state["next_block"], 100)
        self.assertEqual(calls, [(1, 100), (1, 99)])

    def test_recent_head_race_does_not_skip_backfill_cursor(self):
        block_number_calls = 0
        log_calls = []

        def fake_rpc(method, params):
            nonlocal block_number_calls
            if method == "eth_blockNumber":
                block_number_calls += 1
                return hex(100 if block_number_calls == 1 else 99)
            if method == "eth_getLogs":
                query = params[0]
                start = int(query["fromBlock"], 16)
                end = int(query["toBlock"], 16)
                log_calls.append((start, end))
                if start == 91 and end == 100:
                    raise RuntimeError("{'code': -32602, 'message': 'block range extends beyond current head block'}")
                return []
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            _save(path, {"next_block": 1, "events": {}})
            result = scan_recent_events(
                path, rpc_call=fake_rpc, max_block_span=90, recent_window_blocks=10
            )
            state = _load(path)

        self.assertEqual(log_calls, [(1, 90), (91, 100), (91, 99)])
        self.assertEqual(result["next_block"], 91)
        self.assertEqual(state["next_block"], 91)

    def test_scanner_persists_cursor_and_deduplicates(self):
        calls = []
        def fake_rpc(method, params):
            calls.append((method, params))
            if method == "eth_blockNumber":
                return hex(2000)
            if method == "eth_getLogs":
                return [_token_create_log()]
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            first = scan_recent_events(path, rpc_call=fake_rpc, max_block_span=1200)
            second = scan_recent_events(path, rpc_call=fake_rpc, max_block_span=500)
            state = _load(path)
            self.assertEqual(first["new_tokens"], 1)
            self.assertEqual(second["new_tokens"], 0)
            self.assertEqual(state["next_block"], 2001)
            self.assertEqual(len(state["events"]), 1)


    def test_scanner_uses_block_timestamp_when_token_create_time_is_zero(self):
        log = _token_create_log()
        raw = bytearray(bytes.fromhex(log["data"].removeprefix("0x")))
        raw[6 * 32:7 * 32] = _abi_word(0)
        log["data"] = "0x" + raw.hex()
        expected_timestamp = int("0x6a2c0000", 16)

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(2000)
            if method == "eth_getLogs":
                return [log]
            if method == "eth_getBlockByNumber":
                self.assertEqual(params, [hex(0x1234), False])
                return {"timestamp": hex(expected_timestamp)}
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            result = scan_recent_events(path, rpc_call=fake_rpc, max_block_span=1200)
            state = _load(path)

        saved = next(iter(state["events"].values()))
        self.assertEqual(result["new_tokens"], 1)
        self.assertEqual(saved["launch_time"], expected_timestamp)
        self.assertEqual(saved["launch_time_source"], "bsc_block_timestamp")

    def test_timestamp_backfill_prioritizes_newest_block_numbers(self):
        logs = []
        for index in range(30):
            log = _token_create_log()
            raw = bytearray(bytes.fromhex(log["data"].removeprefix("0x")))
            token_address = f"0x{(index + 1):040x}"
            raw[32:64] = _abi_address(token_address)
            raw[6 * 32:7 * 32] = _abi_word(0)
            log["data"] = "0x" + raw.hex()
            log["blockNumber"] = hex(19_970 + index)
            log["transactionHash"] = f"0x{index + 1:064x}"
            log["logIndex"] = hex(index)
            logs.append(log)

        lookups = []

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(20_000)
            if method == "eth_getLogs":
                return logs
            if method == "eth_getBlockByNumber":
                block_number = int(params[0], 16)
                lookups.append(block_number)
                return {"timestamp": hex(1_790_000_000 + block_number)}
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            with patch("meme_researcher.fourmeme_launch_stream.time.time", return_value=1_790_000_000):
                result = scan_recent_events(
                    path,
                    rpc_call=fake_rpc,
                    max_block_span=1200,
                    recent_window_blocks=1200,
                )
            state = _load(path)

        self.assertEqual(result["new_tokens"], 30)
        self.assertEqual(result["timestamps_resolved"], 25)
        self.assertEqual(result["timestamp_backfill_pending"], 5)
        self.assertEqual(lookups, list(range(19_999, 19_974, -1)))
        resolved_blocks = sorted(
            int(event["block_number"])
            for event in state["events"].values()
            if int(event.get("launch_time") or 0) > 0
        )
        self.assertEqual(resolved_blocks, list(range(19_975, 20_000)))

    def test_missing_launch_timestamp_is_retried_after_initial_rpc_failure(self):
        log = _token_create_log()
        raw = bytearray(bytes.fromhex(log["data"].removeprefix("0x")))
        raw[6 * 32:7 * 32] = _abi_word(0)
        log["data"] = "0x" + raw.hex()
        expected_timestamp = int("0x6a2c0000", 16)
        block_lookups = 0
        log_queries = 0

        def fake_rpc(method, params):
            nonlocal block_lookups, log_queries
            if method == "eth_blockNumber":
                return hex(2000)
            if method == "eth_getLogs":
                log_queries += 1
                return [log] if log_queries == 1 else []
            if method == "eth_getBlockByNumber":
                block_lookups += 1
                if block_lookups == 1:
                    raise RuntimeError("temporary BSC RPC timeout")
                return {"timestamp": hex(expected_timestamp)}
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            first = scan_recent_events(path, rpc_call=fake_rpc, max_block_span=1200)
            after_first = _load(path)
            self.assertEqual(first["new_tokens"], 1)
            self.assertEqual(first["timestamp_backfill_pending"], 1)
            self.assertEqual(next(iter(after_first["events"].values()))["launch_time"], 0)

            second = scan_recent_events(path, rpc_call=fake_rpc, max_block_span=1200)
            after_second = _load(path)

        saved = next(iter(after_second["events"].values()))
        self.assertEqual(second["new_tokens"], 0)
        self.assertEqual(second["timestamps_resolved"], 1)
        self.assertEqual(second["timestamp_backfill_pending"], 0)
        self.assertEqual(saved["launch_time"], expected_timestamp)
        self.assertEqual(saved["launch_time_source"], "bsc_block_timestamp")
        # The cursor is already at the tip, so the second scan only retries block time.
        self.assertEqual(log_queries, 1)
        self.assertEqual(block_lookups, 2)

    def test_up_to_date_cursor_still_retries_missing_launch_timestamp(self):
        expected_timestamp = int("0x6a2c0000", 16)
        event = {
            "token_address": "0x2222222222222222222222222222222222222222",
            "launch_time": 0,
            "block_number": 0x1234,
            "discovered_at": 1_790_000_000,
        }
        calls = []

        def fake_rpc(method, params):
            calls.append(method)
            if method == "eth_blockNumber":
                return hex(2000)
            if method == "eth_getBlockByNumber":
                return {"timestamp": hex(expected_timestamp)}
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            _save(path, {"events": {"event-1": event}, "next_block": 2001})
            result = scan_recent_events(path, rpc_call=fake_rpc, max_block_span=1200)
            state = _load(path)

        self.assertEqual(result["from_block"], None)
        self.assertEqual(result["logs_seen"], 0)
        self.assertEqual(result["timestamps_resolved"], 1)
        self.assertEqual(state["events"]["event-1"]["launch_time"], expected_timestamp)
        self.assertEqual(calls, ["eth_blockNumber", "eth_getBlockByNumber"])

    def test_scanner_can_catch_up_with_a_larger_bounded_window(self):
        calls = []

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(20000)
            if method == "eth_getLogs":
                query = params[0]
                calls.append((int(query["fromBlock"], 16), int(query["toBlock"], 16)))
                return []
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            _save(path, {"events": {}, "next_block": 1000})
            result = scan_recent_events(path, rpc_call=fake_rpc, max_block_span=12000)

        self.assertEqual(calls, [(1000, 12999), (18801, 20000)])
        self.assertEqual(result["from_block"], 1000)
        self.assertEqual(result["to_block"], 12999)
        self.assertEqual(result["recent_from_block"], 18801)
        self.assertEqual(result["recent_to_block"], 20000)
        self.assertTrue(result["backfill_pending"])
        self.assertEqual(result["next_block"], 13000)




    def test_pruned_backfill_is_recorded_while_recent_launches_are_scanned(self):
        calls = []
        log = _token_create_log()
        log["blockNumber"] = hex(950)

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(1000)
            if method == "eth_getLogs":
                query = params[0]
                start = int(query["fromBlock"], 16)
                end = int(query["toBlock"], 16)
                calls.append((start, end))
                if start == 100 and end == 199:
                    raise RuntimeError("pruned history unavailable")
                return [log] if start <= 950 <= end else []
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            _save(path, {"events": {}, "next_block": 100})
            result = scan_recent_events(
                path, rpc_call=fake_rpc, max_block_span=100,
                recent_window_blocks=100,
            )
            state = _load(path)

        self.assertEqual(calls, [(100, 199), (901, 1000)])
        self.assertEqual(result["status"], "completed_with_warnings")
        self.assertEqual(result["history_gaps"], [{
            "from_block": 100, "to_block": 199,
            "reason": "public_rpc_pruned_history",
        }])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["new_tokens"], 1)
        self.assertEqual(result["next_block"], 200)
        self.assertEqual(state["next_block"], 200)

    def test_recent_scan_failure_remains_fatal_and_does_not_hide_as_history_gap(self):
        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(1000)
            if method == "eth_getLogs":
                query = params[0]
                start = int(query["fromBlock"], 16)
                if start == 901:
                    raise RuntimeError("temporary recent RPC outage")
                raise RuntimeError("pruned history unavailable")
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            _save(path, {"events": {}, "next_block": 100})
            result = scan_recent_events(
                path, rpc_call=fake_rpc, max_block_span=100,
                recent_window_blocks=100,
            )

        self.assertEqual(len(result["history_gaps"]), 1)
        self.assertTrue(any("recent blocks 901-1000" in item for item in result["errors"]))

if __name__ == "__main__":
    unittest.main()
