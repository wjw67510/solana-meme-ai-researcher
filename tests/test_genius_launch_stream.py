import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import meme_researcher.genius_launch_stream as genius_module

from meme_researcher.genius_launch_stream import (
    GENIUS_ECOSYSTEM_TOKEN, GENIUS_FACTORIES, TOKEN_LAUNCHED_TOPIC,
    decode_token_launched_log, load_recent_genius_launches, scan_genius_launches,
)


def word(value: int) -> bytes:
    return value.to_bytes(32, "big")


def address_word(value: str) -> bytes:
    return bytes.fromhex(value.removeprefix("0x").rjust(64, "0"))


def topic(value: str) -> str:
    return "0x" + value.removeprefix("0x").rjust(64, "0")


def launch_log(factory=None, pair_token="0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"):
    return {
        "address": factory or next(iter(GENIUS_FACTORIES)),
        "topics": [TOKEN_LAUNCHED_TOPIC, topic("0x1111111111111111111111111111111111111111"),
                   topic("0x2222222222222222222222222222222222222222"),
                   topic("0x3333333333333333333333333333333333333333")],
        "data": "0x" + b"".join([address_word(pair_token), word(7), word(15_000_000_000_000_000_000)]).hex(),
        "blockNumber": "0x12345", "transactionHash": "0xabc", "logIndex": "0x2",
    }


class GeniusLaunchStreamTests(unittest.TestCase):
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

        with patch.object(genius_module, "BSC_RPC_HTTP", "https://primary.example"), patch.object(
            genius_module, "BSC_RPC_FALLBACKS", ("https://fallback.example",)
        ), patch.object(genius_module, "urlopen", side_effect=fake_urlopen), patch.object(
            genius_module, "_RPC_LAST_GOOD_ENDPOINT", None
        ):
            result = genius_module._rpc("eth_getLogs", [{"fromBlock": "0x1"}])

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

        with patch.object(genius_module, "BSC_RPC_HTTP", "https://primary.example"), patch.object(
            genius_module, "BSC_RPC_FALLBACKS", ("https://fallback.example",)
        ), patch.object(genius_module, "urlopen", side_effect=fake_urlopen), patch.object(
            genius_module, "_RPC_LAST_GOOD_ENDPOINT", None
        ):
            genius_module._rpc("eth_getLogs", [{"fromBlock": "0x1"}])
            requested.clear()
            genius_module._rpc("eth_blockNumber", [])

        self.assertEqual(requested, ["https://fallback.example"])

    def test_decodes_launch_event_with_factory_provenance(self):
        row = decode_token_launched_log(launch_log())
        self.assertEqual(row["chain"], "bsc")
        self.assertEqual(row["launchpad"], "Genius.fun")
        self.assertEqual(row["token_address"], "0x" + "1" * 40)
        self.assertEqual(row["curve_address"], "0x" + "2" * 40)
        self.assertEqual(row["creator_address"], "0x" + "3" * 40)
        self.assertEqual(row["launch_config_id"], "7")
        self.assertEqual(row["block_number"], 0x12345)

    def test_rejects_wrong_factory_topic_and_genius_quote_asset(self):
        log = launch_log(factory="0x" + "9" * 40)
        self.assertIsNone(decode_token_launched_log(log))
        log = launch_log()
        log["topics"][0] = "0x" + "0" * 64
        self.assertIsNone(decode_token_launched_log(log))
        self.assertIsNone(decode_token_launched_log(launch_log(pair_token=GENIUS_ECOSYSTEM_TOKEN)))

    def test_scans_both_factories_with_independent_cursors_and_deduplicates(self):
        calls = []
        def fake_rpc(method, params):
            calls.append((method, params))
            if method == "eth_blockNumber":
                return hex(130000000)
            if method == "eth_getLogs":
                return [launch_log(factory=params[0]["address"][0])]
            raise AssertionError(method)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "genius.json"
            result = scan_genius_launches(path, rpc_call=fake_rpc, max_block_span=1000)
            state = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(result["factories_scanned"], 2)
            self.assertEqual(result["new_tokens"], 2)
            self.assertEqual(len(state["next_block_by_factory"]), 2)
            self.assertEqual(len(state["events"]), 2)
            second = scan_genius_launches(path, rpc_call=fake_rpc, max_block_span=1000)
            self.assertEqual(second["new_tokens"], 0)
            self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["events"]), 2)

    def test_splits_public_rpc_ranges_when_provider_limit_is_exceeded(self):
        calls = []
        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(130000000)
            query = params[0]
            start = int(query["fromBlock"], 16)
            end = int(query["toBlock"], 16)
            calls.append((start, end))
            if end - start + 1 > 50:
                raise RuntimeError("{'code': -32602, 'message': 'query exceeds max block range 10000'}")
            return []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "genius.json"
            result = scan_genius_launches(
                path, rpc_call=fake_rpc, max_block_span=200, initial_lookback_blocks=200
            )
        self.assertEqual(result["status"], "completed")
        self.assertGreater(len(calls), 4)
        self.assertEqual(result["scanned"][next(iter(GENIUS_FACTORIES))]["to_block"], 130000000)


    def test_stale_factory_cursors_still_scan_the_latest_launch_window(self):
        latest = 130_000_000
        recent_start = latest - 2_000 + 1
        old_cursor = recent_start - 10_000
        calls = []

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(latest)
            query = params[0]
            factory = query["address"][0].lower()
            start = int(query["fromBlock"], 16)
            end = int(query["toBlock"], 16)
            calls.append((factory, start, end))
            if start == recent_start and end == latest:
                row = launch_log(factory=factory)
                row["blockNumber"] = hex(latest)
                row["transactionHash"] = f"0x{factory[-4:]}"
                return [row]
            return []

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "genius.json"
            original_cursors = {factory: old_cursor for factory in GENIUS_FACTORIES}
            path.write_text(json.dumps({"events": {}, "next_block_by_factory": original_cursors}), encoding="utf-8")
            result = scan_genius_launches(
                path,
                rpc_call=fake_rpc,
                max_block_span=1_000,
                initial_lookback_blocks=2_000,
            )
            state = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(result["new_tokens"], 2)
        self.assertEqual(len(state["events"]), 2)
        for factory in GENIUS_FACTORIES:
            self.assertIn((factory, old_cursor, old_cursor + 999), calls)
            self.assertIn((factory, recent_start, latest), calls)
            self.assertEqual(state["next_block_by_factory"][factory], old_cursor + 1_000)
            self.assertTrue(result["scanned"][factory]["backfill_pending"])
            self.assertEqual(result["scanned"][factory]["recent_to_block"], latest)

    def test_recent_launches_keep_creator_and_block_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "genius.json"
            row = decode_token_launched_log(launch_log())
            row["discovered_at"] = 200
            path.write_text(json.dumps({"events": {"x": row}}), encoding="utf-8")
            recent = load_recent_genius_launches(path, 100)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["chain"], "bsc")
        self.assertEqual(recent[0]["creator_address"], "0x" + "3" * 40)
        self.assertEqual(recent[0]["launch_slot"], 0x12345)



    def test_pruned_backfill_warning_does_not_suppress_recent_factory_discovery(self):
        latest = 130_000_000
        lookback = 2_000
        recent_start = latest - lookback + 1
        old_cursor = recent_start - 1_000
        calls = []

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(latest)
            query = params[0]
            factory = query["address"][0].lower()
            start = int(query["fromBlock"], 16)
            end = int(query["toBlock"], 16)
            calls.append((factory, start, end))
            if start == old_cursor:
                raise RuntimeError("pruned history unavailable")
            if start == recent_start and end == latest:
                row = launch_log(factory=factory)
                row["blockNumber"] = hex(latest)
                row["transactionHash"] = f"0x{factory[-4:]}"
                return [row]
            return []

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "genius.json"
            path.write_text(json.dumps({
                "events": {},
                "next_block_by_factory": {
                    factory: old_cursor for factory in GENIUS_FACTORIES
                },
            }), encoding="utf-8")
            result = scan_genius_launches(
                path, rpc_call=fake_rpc, max_block_span=1_000,
                initial_lookback_blocks=lookback,
            )
            state = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(result["new_tokens"], 2)
        self.assertEqual(len(result["errors"]), 2)
        self.assertEqual(len(state["events"]), 2)
        for factory in GENIUS_FACTORIES:
            self.assertIn((factory, old_cursor, old_cursor + 999), calls)
            self.assertIn((factory, recent_start, latest), calls)
            self.assertEqual(state["next_block_by_factory"][factory], old_cursor)
            self.assertTrue(result["scanned"][factory]["backfill_pending"])


    def test_retries_recent_scan_when_rpc_block_number_outpaces_log_backend(self):
        latest = 130_000_000
        refreshed_head = latest - 10
        calls = {"heads": 0}

        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                calls["heads"] += 1
                return hex(latest if calls["heads"] == 1 else refreshed_head)
            if method == "eth_getLogs":
                query = params[0]
                start = int(query["fromBlock"], 16)
                end = int(query["toBlock"], 16)
                if end > refreshed_head:
                    raise RuntimeError(
                        "{'code': -32602, 'message': 'block range extends beyond current head block: requested 130000000, head 129999990'}"
                    )
                row = launch_log(factory=query["address"][0])
                row["blockNumber"] = hex(end)
                row["transactionHash"] = f"0x{query['address'][0][-4:]}"
                return [row]
            raise AssertionError(method)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "genius.json"
            result = scan_genius_launches(
                path, rpc_call=fake_rpc, initial_lookback_blocks=20
            )
            state = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["new_tokens"], 2)
        self.assertEqual(len(state["events"]), 2)
        self.assertEqual(calls["heads"], 2)
        for factory in GENIUS_FACTORIES:
            self.assertEqual(state["next_block_by_factory"][factory], refreshed_head + 1)
            self.assertEqual(result["scanned"][factory]["recent_to_block"], refreshed_head)

if __name__ == "__main__":
    unittest.main()
