from __future__ import annotations

import base64
import hashlib
import struct

from meme_researcher.pump_fun_decoder import (
    CREATE_EVENT_DISCRIMINATOR,
    TRADE_EVENT_DISCRIMINATOR,
    decode_create_event,
    decode_program_data_logs,
    decode_trade_event,
)


def _pubkey(byte: int) -> bytes:
    return bytes([byte]) * 32


def _string(value: str) -> bytes:
    encoded = value.encode()
    return struct.pack("<I", len(encoded)) + encoded


def test_decode_trade_event_stable_core_fields():
    raw = (
        TRADE_EVENT_DISCRIMINATOR
        + _pubkey(1)
        + struct.pack("<QQB", 2_000_000_000, 500_000, 1)
        + _pubkey(2)
        + struct.pack("<qQQQQ", 1_700_000_000, 10_000_000_000, 20_000_000, 8_000_000, 0)
    )
    event = decode_trade_event(base64.b64encode(raw).decode())
    assert event is not None
    assert event["event_type"] == "trade"
    assert event["side"] == "buy"
    assert event["sol_amount_lamports"] == 2_000_000_000
    assert event["is_bonding_curve_complete"] is True
    assert event["block_time"] == 1_700_000_000


def test_decode_create_event_leaves_unverified_trailer_unknown():
    raw = (
        CREATE_EVENT_DISCRIMINATOR
        + _string("Example")
        + _string("EX")
        + _string("https://example.invalid")
        + _pubkey(3)
        + _pubkey(4)
        + _pubkey(5)
    )
    event = decode_create_event(base64.b64encode(raw).decode())
    assert event is not None
    assert event["name"] == "Example"
    assert event["symbol"] == "EX"
    assert event["token_total_supply"] is None
    assert event["token_program"] is None


def test_unknown_or_malformed_logs_are_ignored():
    unknown = base64.b64encode(b"not a pump event").decode()
    assert decode_trade_event(unknown) is None
    assert decode_program_data_logs(["Program data: !!!", f"Program data: {unknown}"]) == []


def test_program_data_logs_decode_known_events_only():
    raw = (
        TRADE_EVENT_DISCRIMINATOR
        + _pubkey(1)
        + struct.pack("<QQB", 2_000_000_000, 500_000, 0)
        + _pubkey(2)
        + struct.pack("<qQQQQ", 1_700_000_000, 10_000_000_000, 20_000_000, 8_000_000, 1)
    )
    payload = base64.b64encode(raw).decode()
    events = decode_program_data_logs([f"Program data: {payload}", "Program log: ignored"])
    assert len(events) == 1
    assert events[0]["side"] == "sell"
