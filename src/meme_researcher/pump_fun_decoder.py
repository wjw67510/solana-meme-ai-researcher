"""Conservative decoder for Pump.fun Anchor CreateEvent and TradeEvent logs.

The wire-layout implementation is adapted from myron-dev/pump-indexer
(https://github.com/myron-dev/pump-indexer), MIT License.
Only stable core fields are decoded. Unverified CreateEvent trailer fields
are deliberately left unknown.
"""
from __future__ import annotations

import base64
import hashlib
import struct
from typing import Any


PUMP_FUN_PROGRAM_ID = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
TRADE_EVENT_DISCRIMINATOR = bytes((0xBD, 0xDB, 0x7F, 0xD3, 0x4E, 0xE6, 0x61, 0xEE))
CREATE_EVENT_DISCRIMINATOR = hashlib.sha256(b"event:CreateEvent").digest()[:8]
CORE_TRADE_EVENT_SIZE = 129
MAX_EVENT_BYTES = 64 * 1024


def _b58(data: bytes) -> str:
    """Encode a Solana public key using the Bitcoin/Solana base58 alphabet."""
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    zeroes = len(data) - len(data.lstrip(b"\\x00"))
    number = int.from_bytes(data, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded
    return "1" * zeroes + (encoded or ("" if zeroes else "1"))


def _decode_payload(value: str) -> bytes | None:
    if not isinstance(value, str) or not value or len(value) > MAX_EVENT_BYTES * 2:
        return None
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        return None
    return raw if len(raw) <= MAX_EVENT_BYTES else None


def decode_trade_event(payload: str) -> dict[str, Any] | None:
    """Decode stable TradeEvent fields; raw integer units are preserved."""
    raw = _decode_payload(payload)
    if raw is None or len(raw) < CORE_TRADE_EVENT_SIZE:
        return None
    if raw[:8] != TRADE_EVENT_DISCRIMINATOR:
        return None
    try:
        mint = _b58(raw[8:40])
        sol_amount, token_amount = struct.unpack_from("<QQ", raw, 40)
        is_buy = raw[56]
        if is_buy not in (0, 1):
            return None
        wallet = _b58(raw[57:89])
        timestamp, virtual_sol, virtual_token, real_sol, real_token = struct.unpack_from(
            "<qQQQQ", raw, 89
        )
        if sol_amount <= 0 or virtual_sol <= 0 or virtual_token <= 0:
            return None
        return {
            "event_type": "trade",
            "mint": mint,
            "wallet_address": wallet,
            "side": "buy" if bool(is_buy) else "sell",
            "sol_amount_lamports": sol_amount,
            "token_amount_raw": token_amount,
            "virtual_sol_reserves_lamports": virtual_sol,
            "virtual_token_reserves_raw": virtual_token,
            "real_sol_reserves_lamports": real_sol,
            "real_token_reserves_raw": real_token,
            "price_sol_fixed_1e12": virtual_sol * 1_000_000_000 // virtual_token,
            "is_bonding_curve_complete": real_token == 0,
            "block_time": timestamp,
            "decode_status": "stable_core_fields",
        }
    except (ValueError, struct.error, OverflowError):
        return None


def decode_create_event(payload: str) -> dict[str, Any] | None:
    """Decode stable CreateEvent fields; uncertain trailer fields remain None."""
    raw = _decode_payload(payload)
    if raw is None or len(raw) < 8 or raw[:8] != CREATE_EVENT_DISCRIMINATOR:
        return None
    offset = 8

    def read_string() -> str:
        nonlocal offset
        if offset + 4 > len(raw):
            raise struct.error("missing string length")
        length = struct.unpack_from("<I", raw, offset)[0]
        offset += 4
        if length > 4096 or offset + length > len(raw):
            raise struct.error("invalid string length")
        value = raw[offset : offset + length].decode("utf-8", errors="strict")
        offset += length
        return value

    try:
        name, symbol, _uri = read_string(), read_string(), read_string()
        if offset + 96 > len(raw):
            return None
        mint = _b58(raw[offset : offset + 32])
        user_wallet = _b58(raw[offset + 64 : offset + 96])
        return {
            "event_type": "create",
            "mint": mint,
            "name": name,
            "symbol": symbol,
            "wallet_address": user_wallet,
            "creator_wallet": user_wallet,
            "token_total_supply": None,
            "token_program": None,
            "is_mayhem_mode": None,
            "is_cashback_enabled": None,
            "decode_status": "stable_core_fields_trailer_unknown",
        }
    except (ValueError, UnicodeDecodeError, struct.error):
        return None


def decode_program_data_logs(logs: list[str] | None) -> list[dict[str, Any]]:
    """Decode recognized Pump.fun events from transaction log lines."""
    events: list[dict[str, Any]] = []
    for line in logs or []:
        if not isinstance(line, str) or not line.startswith("Program data: "):
            continue
        payload = line.partition(": ")[2].strip()
        event = decode_trade_event(payload) or decode_create_event(payload)
        if event is not None:
            events.append(event)
    return events
