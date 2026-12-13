import base64
import struct

from meme_researcher.pump_fun_decoder import TRADE_EVENT_DISCRIMINATOR
from meme_researcher.solana_launch_stream import record_pump_fun_events


def _trade_log(wallet_byte=2):
    raw = (
        TRADE_EVENT_DISCRIMINATOR
        + bytes([1]) * 32
        + struct.pack("<QQB", 1_000_000_000, 500_000, 1)
        + bytes([wallet_byte]) * 32
        + struct.pack("<qQQQQ", 1_700_000_000, 10_000_000_000, 20_000_000, 8_000_000, 1)
    )
    return "Program data: " + base64.b64encode(raw).decode()


def test_existing_launch_stream_persists_decoded_pump_fun_trades():
    state = {}
    added = record_pump_fun_events(state, "sig-1", 123, [_trade_log()])
    assert added == 1
    assert len(state["pump_fun_events"]) == 1
    event = state["pump_fun_events"][0]
    assert event["event_type"] == "trade"
    assert event["side"] == "buy"
    assert event["signature"] == "sig-1"
    assert event["slot"] == 123
    assert event["source"] == "solana_logsSubscribe"


def test_existing_launch_stream_deduplicates_same_signature_event():
    state = {}
    logs = [_trade_log()]
    assert record_pump_fun_events(state, "sig-1", 123, logs) == 1
    assert record_pump_fun_events(state, "sig-1", 123, logs) == 0
    assert len(state["pump_fun_events"]) == 1


def test_existing_launch_stream_ignores_unrecognized_logs():
    state = {}
    assert record_pump_fun_events(state, "sig-unknown", 123, ["Program log: instruction"]) == 0
    assert state.get("pump_fun_events", []) == []
