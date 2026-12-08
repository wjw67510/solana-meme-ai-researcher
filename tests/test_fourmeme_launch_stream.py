import json
import tempfile
import unittest
from pathlib import Path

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
                raise RuntimeError("{'code': -32005, 'message': 'limit exceeded'}")
            return []
        with tempfile.TemporaryDirectory() as folder:
            result = scan_recent_events(
                Path(folder) / "fourmeme.json", rpc_call=fake_rpc, max_block_span=200
            )
        self.assertEqual(result["status"], "completed")
        self.assertGreater(len(calls), 2)


    def test_scanner_splits_bsc_max_block_range_10000_and_covers_all_blocks(self):
        attempts = []
        accepted = []

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(31000)
            if method == "eth_getLogs":
                query = params[0]
                start = int(query["fromBlock"], 16)
                end = int(query["toBlock"], 16)
                attempts.append((start, end))
                if end - start + 1 > 10000:
                    raise RuntimeError(
                        "{'code': -32602, 'message': 'query exceeds max block range 10000'}"
                    )
                accepted.append((start, end))
                return []
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fourmeme.json"
            _save(path, {"events": {}, "next_block": 1000})
            result = scan_recent_events(path, rpc_call=fake_rpc, max_block_span=30000)
            state = _load(path)

        ordered = sorted(accepted)
        self.assertGreater(len(attempts), len(accepted))
        self.assertTrue(all(end - start + 1 <= 10000 for start, end in accepted))
        self.assertEqual(ordered[0][0], 1000)
        self.assertEqual(ordered[-1][1], 30999)
        for previous, following in zip(ordered, ordered[1:]):
            self.assertEqual(previous[1] + 1, following[0])
        self.assertEqual(sum(end - start + 1 for start, end in ordered), 30000)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["from_block"], 1000)
        self.assertEqual(result["to_block"], 30999)
        self.assertEqual(result["next_block"], 31000)
        self.assertEqual(state["next_block"], 31000)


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
        self.assertEqual(log_queries, 2)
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

        self.assertEqual(calls, [(1000, 12999)])
        self.assertEqual(result["from_block"], 1000)
        self.assertEqual(result["to_block"], 12999)
        self.assertEqual(result["next_block"], 13000)



if __name__ == "__main__":
    unittest.main()
