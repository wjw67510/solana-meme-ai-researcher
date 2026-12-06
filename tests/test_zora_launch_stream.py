import json
import tempfile
import unittest
from pathlib import Path

from meme_researcher.zora_launch_stream import (
    COIN_CREATED_V4, ZORA_FACTORY, decode_zora_coin_created, scan_zora_events, load_recent_zora_launches,
)


def word(value: int) -> str:
    return value.to_bytes(32, "big").hex()


def addr(value: str) -> str:
    return "0" * 24 + value.lower().removeprefix("0x")


class ZoraLaunchStreamTests(unittest.TestCase):
    def test_decodes_only_canonical_coin_created_v4(self):
        coin = "1234567890abcdef1234567890abcdef12345678"
        log = {
            "address": ZORA_FACTORY,
            "topics": [COIN_CREATED_V4, "0x" + addr("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
                       "0x" + addr("bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"),
                       "0x" + addr("cccccccccccccccccccccccccccccccccccccccc")],
            "data": "0x" + "".join([word(0), word(320), word(384), word(448),
                                     addr(coin), word(0), word(0), word(0), word(0),
                                     word(0), word(0)]),
            "transactionHash": "0xabc", "blockNumber": "0x10", "logIndex": "0x2",
        }
        row = decode_zora_coin_created(log)
        self.assertEqual(row["token_address"], "0x" + coin)
        self.assertEqual(row["creator_address"], "0x" + "a" * 40)
        self.assertEqual(row["chain"], "base")
        self.assertEqual(row["launchpad"], "Zora")

    def test_rejects_wrong_factory_or_topic(self):
        base = {"address": ZORA_FACTORY, "topics": ["0x" + "0" * 64] * 4, "data": "0x" + "00" * 352}
        self.assertIsNone(decode_zora_coin_created(base))
        base["topics"][0] = COIN_CREATED_V4
        base["address"] = "0x" + "1" * 40
        self.assertIsNone(decode_zora_coin_created(base))

    def test_scanner_splits_ranges_when_public_rpc_limits_logs(self):
        calls = []
        def fake_rpc(method, params):
            if method == "eth_blockNumber":
                return hex(5000)
            query = params[0]
            start = int(query["fromBlock"], 16)
            end = int(query["toBlock"], 16)
            calls.append((start, end))
            if end - start + 1 > 50:
                raise RuntimeError("{'code': -32005, 'message': 'limit exceeded'}")
            return []
        with tempfile.TemporaryDirectory() as tmp:
            result = scan_zora_events(
                Path(tmp) / "zora.json", rpc_call=fake_rpc,
                max_block_span=200,
            )
        self.assertEqual(result["status"], "completed")
        self.assertGreater(len(calls), 2)


    def test_recent_events_are_exposed_to_pipeline_with_exact_creator(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "zora.json"
            path.write_text(json.dumps({"events": {
                "fresh": {"token_address": "0xToken", "creator_address": "0xCreator",
                          "discovered_at": 200, "launch_signature": "0xSig", "launch_block": 99},
                "stale": {"token_address": "0xOld", "discovered_at": 10},
                "bad": {"token_address": "", "discovered_at": 300},
            }}), encoding="utf-8")
            rows = load_recent_zora_launches(path, cutoff_timestamp=100)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["chain"], "base")
        self.assertEqual(rows[0]["launchpad"], "Zora")
        self.assertEqual(rows[0]["creator_address"], "0xCreator")
        self.assertEqual(rows[0]["launch_slot"], 99)

    def test_scanner_persists_and_advances_block_cursor(self):
        calls = []
        coin = "1234567890abcdef1234567890abcdef12345678"
        log = {
            "address": ZORA_FACTORY,
            "topics": [COIN_CREATED_V4, "0x" + addr("a" * 40),
                       "0x" + addr("b" * 40), "0x" + addr("c" * 40)],
            "data": "0x" + "".join([word(0), word(320), word(384), word(448),
                                     addr(coin), word(0), word(0), word(0), word(0), word(0), word(0)]),
            "transactionHash": "0xabc", "blockNumber": "0x3e8", "logIndex": "0x0",
        }
        def fake_rpc(method, params):
            calls.append((method, params))
            if method == "eth_blockNumber":
                return "0x500"
            return [log]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "zora.json"
            result = scan_zora_events(path, rpc_call=fake_rpc, max_block_span=100)
            self.assertEqual(result["new_tokens"], 1)
            self.assertEqual(result["next_block"], 1281)
            again = scan_zora_events(path, rpc_call=lambda method, params: "0x500", max_block_span=100)
            self.assertEqual(again["status"], "up_to_date")


if __name__ == "__main__":
    unittest.main()
