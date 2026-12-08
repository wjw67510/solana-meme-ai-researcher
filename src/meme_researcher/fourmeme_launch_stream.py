from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


BSC_RPC_HTTP = os.getenv("BSC_RPC_HTTP", "https://bsc-dataseed.binance.org")
FOUR_MEME_TOKEN_MANAGER_V2 = "0x5c952063c7fc8610ffdb798152d69f0b9550762b"


def _rpc(method: str, params: list[Any], timeout: int = 20) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = Request(BSC_RPC_HTTP, data=body, headers={"Content-Type": "application/json", "User-Agent": "meme-researcher/1.0"})
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("error"):
        raise RuntimeError(str(payload["error"])[:180])
    return payload.get("result")


def _word(data: str, index: int) -> bytes:
    raw = bytes.fromhex(data.removeprefix("0x"))
    start = index * 32
    if start + 32 > len(raw):
        raise ValueError("ABI word outside event data")
    return raw[start:start + 32]


def _uint(word: bytes) -> int:
    return int.from_bytes(word, "big")


def _address(word: bytes) -> str:
    return "0x" + word[-20:].hex()


def _dynamic_string(data: str, offset_word: bytes) -> str:
    raw = bytes.fromhex(data.removeprefix("0x"))
    offset = _uint(offset_word)
    if offset < 0 or offset + 32 > len(raw) or offset % 32:
        raise ValueError("invalid ABI dynamic string offset")
    length = int.from_bytes(raw[offset:offset + 32], "big")
    start = offset + 32
    end = start + length
    if end > len(raw) or length > 512:
        raise ValueError("invalid ABI dynamic string length")
    return raw[start:end].decode("utf-8", errors="replace")


def decode_token_create_log(log: dict[str, Any]) -> dict[str, Any] | None:
    """Decode the official all-non-indexed TokenCreate event layout."""
    if str(log.get("address") or "").lower() != FOUR_MEME_TOKEN_MANAGER_V2:
        return None
    data = str(log.get("data") or "")
    try:
        raw = bytes.fromhex(data.removeprefix("0x"))
        if len(raw) < 8 * 32 + 64:
            return None
        creator = _address(_word(data, 0))
        token = _address(_word(data, 1))
        request_id = _uint(_word(data, 2))
        name = _dynamic_string(data, _word(data, 3))
        symbol = _dynamic_string(data, _word(data, 4))
        total_supply = _uint(_word(data, 5))
        launch_time = _uint(_word(data, 6))
        launch_fee = _uint(_word(data, 7))
        if not token or token == "0x" + "0" * 40 or not name or not symbol:
            return None
        return {
            "chain": "bsc",
            "launchpad": "four.meme",
            "token_address": token,
            "token_name": name,
            "token_symbol": symbol,
            "creator_address": creator,
            "request_id": str(request_id),
            "total_supply_raw": str(total_supply),
            "launch_time": launch_time,
            "launch_fee_raw": str(launch_fee),
            "block_number": int(log.get("blockNumber", "0x0"), 16),
            "transaction_hash": log.get("transactionHash"),
            "log_index": int(log.get("logIndex", "0x0"), 16),
            "discovered_at": int(time.time()),
            "verification_status": "awaiting_market_and_security_checks",
            "sources": ["four.meme TokenCreate event"],
        }
    except (ValueError, TypeError, OverflowError):
        return None


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def record_events(state: dict[str, Any], rows: list[dict[str, Any]], max_rows: int = 5000) -> int:
    events = state.setdefault("events", {})
    added = 0
    for row in rows:
        key = f"{row.get('token_address')}:{row.get('transaction_hash')}:{row.get('log_index')}"
        if row.get("token_address") and key not in events:
            events[key] = row
            added += 1
    if len(events) > max_rows:
        ordered = sorted(events.items(), key=lambda pair: int(pair[1].get("discovered_at") or 0), reverse=True)
        state["events"] = dict(ordered[:max_rows])
    return added


def _get_logs_adaptive(rpc_call, start: int, end: int) -> list[dict[str, Any]]:
    """Split oversized public BSC log queries while preserving a contiguous scan range."""
    query = {
        "address": [FOUR_MEME_TOKEN_MANAGER_V2],
        "fromBlock": hex(start),
        "toBlock": hex(end),
    }
    try:
        rows = rpc_call("eth_getLogs", [query]) or []
        return [row for row in rows if isinstance(row, dict)]
    except RuntimeError as exc:
        message = str(exc).lower()
        retryable_limit = any(term in message for term in ("limit exceeded", "too many results", "query returned more than", "query exceeds max block range", "maximum block range", "block range limit"))
        if not retryable_limit or start >= end:
            raise
        middle = (start + end) // 2
        return _get_logs_adaptive(rpc_call, start, middle) + _get_logs_adaptive(rpc_call, middle + 1, end)


def scan_recent_events(state_path: Path, rpc_call=_rpc, max_block_span: int = 1200) -> dict[str, Any]:
    state = _load(state_path)
    latest_hex = rpc_call("eth_blockNumber", [])
    latest = int(latest_hex, 16)
    # First run starts at a short recent window; later runs continue from the last completed block.
    from_block = int(state.get("next_block") or max(0, latest - 1200))
    to_block = min(latest, from_block + max(1, max_block_span) - 1)

    # Do not return early when the block cursor is current: stored TokenCreate
    # records with a temporarily unavailable block timestamp still need retries.
    logs: list[dict[str, Any]] = []
    scanned_range = from_block <= latest
    if scanned_range:
        logs = _get_logs_adaptive(rpc_call, from_block, to_block)
        rows = [row for log in logs if isinstance(log, dict) and (row := decode_token_create_log(log))]
    else:
        rows = []

    added = record_events(state, rows)
    events = state.get("events")
    if not isinstance(events, dict):
        events = {}
        state["events"] = events

    # Resolve launchTime from its exact BNB block. Retry the newest missing
    # timestamps on later scans, including runs with no new logs, so a single
    # temporary RPC failure cannot permanently hide a token's true age.
    pending = []
    for event in events.values():
        if not isinstance(event, dict):
            continue
        try:
            launch_time = int(event.get("launch_time") or 0)
            block_number = int(event.get("block_number") or 0)
        except (TypeError, ValueError, OverflowError):
            launch_time, block_number = 0, 0
        if launch_time <= 0 and block_number > 0:
            pending.append((int(event.get("discovered_at") or 0), event, block_number))

    pending.sort(key=lambda item: item[0], reverse=True)
    timestamps_resolved = 0
    timestamp_lookup_errors: list[str] = []
    block_timestamps: dict[int, int | None] = {}
    for _, event, block_number in pending[:25]:
        if block_number not in block_timestamps:
            try:
                block = rpc_call("eth_getBlockByNumber", [hex(block_number), False])
                raw_timestamp = block.get("timestamp") if isinstance(block, dict) else None
                if isinstance(raw_timestamp, str):
                    timestamp = int(raw_timestamp, 16) if raw_timestamp.lower().startswith("0x") else int(raw_timestamp)
                elif isinstance(raw_timestamp, (int, float)) and not isinstance(raw_timestamp, bool):
                    timestamp = int(raw_timestamp)
                else:
                    timestamp = 0
                block_timestamps[block_number] = timestamp if timestamp > 0 else None
                if timestamp <= 0:
                    timestamp_lookup_errors.append(f"block {block_number}: empty or invalid timestamp")
            except (RuntimeError, ValueError, TypeError, OverflowError, TimeoutError, OSError) as exc:
                block_timestamps[block_number] = None
                timestamp_lookup_errors.append(
                    f"block {block_number}: {type(exc).__name__}: {str(exc)[:100]}"
                )
        timestamp = block_timestamps[block_number]
        if timestamp is not None:
            event["launch_time"] = timestamp
            event["launch_time_source"] = "bsc_block_timestamp"
            timestamps_resolved += 1

    pending_count = 0
    for event in events.values():
        if not isinstance(event, dict):
            continue
        try:
            remaining_launch_time = int(event.get("launch_time") or 0)
        except (TypeError, ValueError, OverflowError):
            remaining_launch_time = 0
        if remaining_launch_time <= 0:
            pending_count += 1
    if scanned_range:
        state["next_block"] = to_block + 1
    state["last_scan_at"] = int(time.time())
    _save(state_path, state)
    return {
        "status": "completed" if not timestamp_lookup_errors and pending_count == 0 else "completed_with_warnings",
        "from_block": from_block if scanned_range else None,
        "to_block": to_block if scanned_range else None,
        "logs_seen": len(logs),
        "new_tokens": added,
        "timestamps_resolved": timestamps_resolved,
        "timestamp_backfill_pending": pending_count,
        "timestamp_lookup_errors": timestamp_lookup_errors[:10],
        "stored_tokens": len(events),
        "next_block": state.get("next_block", from_block),
        "errors": [],
    }

def main() -> int:
    path = Path(os.getenv("FOUR_MEME_STATE_PATH", "data/fourmeme_launch_events.json"))
    try:
        # A larger bounded window lets the next scheduled run recover several
        # missed five-minute scans instead of replaying only the last 1,200 blocks.
        max_block_span = int(os.getenv("FOUR_MEME_MAX_BLOCK_SPAN", "30000"))
    except (TypeError, ValueError):
        max_block_span = 30000
    max_block_span = min(max(max_block_span, 1200), 50000)
    result = scan_recent_events(path, max_block_span=max_block_span)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
