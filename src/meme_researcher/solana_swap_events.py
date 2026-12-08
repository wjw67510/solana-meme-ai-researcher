from __future__ import annotations

import base64
import math
import os
import time
from collections import defaultdict
from typing import Any, Callable

RAYDIUM_CLMM_PROGRAM_ID = "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK"
RAYDIUM_CLMM_SWAP_EVENT_DISCRIMINATOR = bytes.fromhex("40c6cde8260871e2")
ANCHOR_EVENT_CPI_TAG = bytes.fromhex("e445a52e51cb9a1d")
_BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _positive_finite_timestamp(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    return number


def _base58_encode(raw: bytes) -> str:
    zeroes = len(raw) - len(raw.lstrip(b"\x00"))
    number = int.from_bytes(raw, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = _BASE58_ALPHABET[remainder] + encoded
    return ("1" * zeroes) + encoded


def _base58_decode(value: str) -> bytes | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        number = 0
        for character in value:
            number = number * 58 + _BASE58_ALPHABET.index(character)
    except ValueError:
        return None
    zeroes = len(value) - len(value.lstrip("1"))
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    return (b"\x00" * zeroes) + body


def _decode_raydium_clmm_swap_event_bytes(raw: bytes) -> dict[str, Any] | None:
    if raw.startswith(ANCHOR_EVENT_CPI_TAG):
        raw = raw[len(ANCHOR_EVENT_CPI_TAG):]
    if not raw.startswith(RAYDIUM_CLMM_SWAP_EVENT_DISCRIMINATOR):
        return None
    # Current IDL layouts are 205 or 221 bytes (the latter adds two fee fields).
    # The identity/direction prefix through zero_for_one is stable in both.
    if len(raw) not in (205, 221):
        return None
    zero_for_one = raw[168]
    if zero_for_one not in (0, 1):
        return None
    return {
        "pool_state": _base58_encode(raw[8:40]),
        "sender": _base58_encode(raw[40:72]),
        "zero_for_one": bool(zero_for_one),
    }


def decode_raydium_clmm_swap_event(encoded: str) -> dict[str, Any] | None:
    """Decode the stable identity fields from a Raydium CLMM Anchor SwapEvent."""
    if not isinstance(encoded, str) or not encoded:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return None
    return _decode_raydium_clmm_swap_event_bytes(raw)


def _rpc_account_keys(transaction: Any, meta: Any) -> list[str]:
    message = (
        ((transaction.get("transaction") or {}).get("message") or {})
        if isinstance(transaction, dict) else {}
    )
    static_keys = message.get("accountKeys") if isinstance(message, dict) else []
    account_keys: list[str] = []
    if isinstance(static_keys, list):
        for key in static_keys:
            if isinstance(key, str):
                account_keys.append(key)
            elif isinstance(key, dict) and isinstance(key.get("pubkey"), str):
                account_keys.append(key["pubkey"])
            else:
                account_keys.append("")
    loaded = meta.get("loadedAddresses") if isinstance(meta, dict) else None
    if isinstance(loaded, dict):
        for section in ("writable", "readonly"):
            values = loaded.get(section)
            if isinstance(values, list):
                account_keys.extend(value if isinstance(value, str) else "" for value in values)
    return account_keys


def _event_channels_available(meta: Any, transaction: Any) -> bool:
    """Both RPC channels must be explicitly present and structurally complete."""
    if not isinstance(meta, dict):
        return False
    logs = meta.get("logMessages")
    if not isinstance(logs, list) or any(not isinstance(line, str) for line in logs):
        return False
    groups = meta.get("innerInstructions")
    if not isinstance(groups, list):
        return False
    account_keys = _rpc_account_keys(transaction, meta)
    for group in groups:
        if not isinstance(group, dict):
            return False
        outer_index = group.get("index")
        instructions = group.get("instructions")
        if (isinstance(outer_index, bool) or not isinstance(outer_index, int)
                or outer_index < 0 or not isinstance(instructions, list)):
            return False
        for instruction in instructions:
            if not isinstance(instruction, dict) or not isinstance(instruction.get("data"), str):
                return False
            program_id = instruction.get("programId")
            if isinstance(program_id, str) and program_id:
                continue
            program_index = instruction.get("programIdIndex")
            if (isinstance(program_index, bool) or not isinstance(program_index, int)
                    or program_index < 0 or program_index >= len(account_keys)
                    or not account_keys[program_index]):
                return False
    return True


def _raydium_events_from_logs(log_messages: Any) -> list[dict[str, Any]]:
    if not isinstance(log_messages, list):
        return []
    stack: list[tuple[str, int]] = []
    events: list[dict[str, Any]] = []
    for raw_line in log_messages:
        if not isinstance(raw_line, str):
            continue
        line = raw_line.strip()
        if line.startswith("Program ") and " invoke [" in line:
            parts = line.split()
            if len(parts) >= 4:
                program_id = parts[1]
                try:
                    depth = int(parts[-1].strip("[]"))
                except ValueError:
                    depth = len(stack) + 1
                while stack and stack[-1][1] >= depth:
                    stack.pop()
                stack.append((program_id, depth))
            continue
        if line.startswith("Program data:"):
            if stack and stack[-1][0] == RAYDIUM_CLMM_PROGRAM_ID:
                encoded = line.partition(":")[2].strip()
                event = decode_raydium_clmm_swap_event(encoded)
                if event is not None:
                    event["event_ordinal"] = len(events)
                    events.append(event)
            continue
        if line.startswith("Program ") and (line.endswith(" success") or " failed:" in line):
            parts = line.split()
            if len(parts) >= 2:
                program_id = parts[1]
                for index in range(len(stack) - 1, -1, -1):
                    if stack[index][0] == program_id:
                        del stack[index:]
                        break
    return events


def _raydium_events_from_inner_instructions(
    meta: Any, transaction: Any = None
) -> list[dict[str, Any]]:
    """Decode Anchor event-CPI payloads using RPC programId or programIdIndex."""
    if not isinstance(meta, dict):
        return []
    groups = meta.get("innerInstructions")
    if not isinstance(groups, list):
        return []
    account_keys = _rpc_account_keys(transaction, meta)
    events: list[dict[str, Any]] = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("instructions"), list):
            continue
        outer_index = group.get("index")
        if isinstance(outer_index, bool) or not isinstance(outer_index, int) or outer_index < 0:
            continue
        for inner_index, instruction in enumerate(group["instructions"]):
            if not isinstance(instruction, dict):
                continue
            program_id = instruction.get("programId")
            if not isinstance(program_id, str):
                program_index = instruction.get("programIdIndex")
                if (isinstance(program_index, bool) or not isinstance(program_index, int)
                        or program_index < 0 or program_index >= len(account_keys)):
                    continue
                program_id = account_keys[program_index]
            if program_id != RAYDIUM_CLMM_PROGRAM_ID:
                continue
            raw = _base58_decode(instruction.get("data"))
            if raw is None or not raw.startswith(ANCHOR_EVENT_CPI_TAG):
                continue
            event = _decode_raydium_clmm_swap_event_bytes(raw)
            if event is None:
                continue
            event["event_ordinal"] = len(events)
            event["outer_instruction_index"] = outer_index
            event["inner_instruction_index"] = inner_index
            events.append(event)
    return events


def _fetch_transaction(
    signature: str,
    post_json: Callable[..., Any],
    rpc_urls: list[str] | None = None,
    request_budget: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    endpoints = rpc_urls or [
        os.getenv("SOLANA_RPC_URL", "").strip(),
        "https://api.mainnet-beta.solana.com",
        "https://solana-rpc.publicnode.com",
    ]
    for endpoint in dict.fromkeys(url for url in endpoints if isinstance(url, str) and url.startswith("https://")):
        if request_budget is not None:
            remaining = request_budget.get("remaining")
            if isinstance(remaining, bool) or not isinstance(remaining, int) or remaining <= 0:
                break
            request_budget["remaining"] = remaining - 1
            used = request_budget.get("used", 0)
            request_budget["used"] = (used if isinstance(used, int) and not isinstance(used, bool) and used >= 0 else 0) + 1
        timeout = 15.0
        if request_budget is not None:
            deadline = request_budget.get("deadline_monotonic")
            clock = request_budget.get("monotonic")
            current_time = clock() if callable(clock) else time.monotonic()
            if deadline is not None:
                if (isinstance(deadline, bool) or not isinstance(deadline, (int, float))
                        or not math.isfinite(float(deadline))):
                    request_budget["remaining"] = 0
                    break
                remaining_seconds = float(deadline) - current_time
                if not math.isfinite(remaining_seconds) or remaining_seconds <= 0:
                    request_budget["remaining"] = 0
                    break
                timeout = min(timeout, remaining_seconds)
        try:
            payload = post_json(endpoint, {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "getTransaction",
                "params": [
                    signature,
                    {
                        "encoding": "json",
                        "commitment": "confirmed",
                        "maxSupportedTransactionVersion": 0,
                    },
                ],
            }, timeout=timeout)
        except Exception:
            continue
        if not isinstance(payload, dict) or payload.get("error"):
            continue
        result = payload.get("result")
        if not isinstance(result, dict):
            continue
        meta = result.get("meta")
        transaction = result.get("transaction")
        signatures = transaction.get("signatures") if isinstance(transaction, dict) else None
        if not isinstance(meta, dict) or "err" not in meta or meta.get("err") is not None:
            continue
        if not isinstance(signatures, list) or not signatures or signatures[0] != signature:
            continue
        return result
    return None


def attach_raydium_clmm_event_ids(
    trades: list[dict[str, Any]],
    pool_address: str,
    post_json: Callable[..., Any],
    rpc_urls: list[str] | None = None,
    max_signatures: int = 20,
    request_budget: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Attach IDs only when one Gecko row maps unambiguously to one on-chain CLMM event."""
    if isinstance(max_signatures, bool) or not isinstance(max_signatures, int) or not 1 <= max_signatures <= 100:
        raise ValueError("max_signatures must be an integer between 1 and 100")
    if not isinstance(trades, list) or not isinstance(pool_address, str) or not pool_address:
        return trades if isinstance(trades, list) else []
    by_signature: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(trades):
        if not isinstance(row, dict):
            continue
        signature = row.get("tx_hash") or row.get("signature")
        if isinstance(signature, str) and signature.strip():
            by_signature[signature.strip()].append(index)

    for signature, row_indexes in list(by_signature.items())[:max_signatures]:
        if request_budget is not None:
            remaining = request_budget.get("remaining")
            if isinstance(remaining, bool) or not isinstance(remaining, int) or remaining <= 0:
                break
            attempted = request_budget.get("signatures_attempted", 0)
            request_budget["signatures_attempted"] = (
                attempted if isinstance(attempted, int) and not isinstance(attempted, bool) and attempted >= 0 else 0
            ) + 1
        transaction = _fetch_transaction(
            signature, post_json, rpc_urls=rpc_urls, request_budget=request_budget
        )
        if transaction is None:
            continue
        block_time = transaction.get("blockTime")
        block_time_value = _positive_finite_timestamp(block_time)
        if block_time_value is None:
            continue
        meta = transaction.get("meta")
        log_messages = meta.get("logMessages") if isinstance(meta, dict) else None
        truncated_logs = (
            isinstance(log_messages, list)
            and any(isinstance(line, str) and "log truncated" in line.lower() for line in log_messages)
        )
        if not _event_channels_available(meta, transaction) or truncated_logs:
            continue
        log_events = _raydium_events_from_logs(log_messages)
        cpi_events = _raydium_events_from_inner_instructions(meta, transaction)
        # If both event channels contain data, we cannot prove they are a
        # duplicate view of the same swaps. Treat the transaction as ambiguous.
        events = [] if log_events and cpi_events else (log_events or cpi_events)
        pool_events = [
            event for event in events
            if event.get("pool_state") == pool_address and isinstance(event.get("sender"), str)
        ]
        if not pool_events:
            continue

        # Group every source row by wallet before applying timestamp matching.
        # Otherwise a second same-wallet row outside the tolerance could be
        # silently discarded and make the remaining row look uniquely mappable.
        rows_by_wallet: dict[str, list[int]] = defaultdict(list)
        for row_index in row_indexes:
            row = trades[row_index]
            wallet = row.get("wallet_address")
            if isinstance(wallet, str) and wallet:
                rows_by_wallet[wallet].append(row_index)

        events_by_wallet: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for event in pool_events:
            events_by_wallet[event["sender"]].append(event)

        for wallet, row_group in rows_by_wallet.items():
            event_group = events_by_wallet.get(wallet, [])
            # If either side has multiple same-wallet swaps, ordering/amount
            # correlation is not proven. Leave every row unkeyed rather than guess.
            if len(row_group) != 1 or len(event_group) != 1:
                continue
            row = trades[row_group[0]]
            timestamp = row.get("timestamp")
            timestamp_value = _positive_finite_timestamp(timestamp)
            if timestamp_value is None or abs(timestamp_value - block_time_value) > 10:
                continue
            event = event_group[0]
            row["signature"] = signature
            row["event_id"] = (
                f"{signature}:raydium-clmm:{event['event_ordinal']}"
            )
            # Keep the provider timestamp for diagnostics, but use the
            # signature-verified on-chain blockTime for all window accounting.
            row["source_timestamp"] = row.get("source_timestamp", row.get("timestamp"))
            row["timestamp"] = block_time_value
            row["event_index"] = event["event_ordinal"]
            row["swap_event_source"] = "solana_rpc_raydium_clmm_anchor_swap_event"
            row["swap_event_program_id"] = RAYDIUM_CLMM_PROGRAM_ID
            row["swap_event_zero_for_one"] = event["zero_for_one"]
            slot = transaction.get("slot")
            if isinstance(slot, int) and not isinstance(slot, bool) and slot >= 0:
                row["slot"] = slot
    return trades
