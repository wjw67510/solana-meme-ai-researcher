from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


BSC_RPC_HTTP = os.getenv("BSC_RPC_HTTP", "https://bnb.api.onfinality.io/public")
BSC_RPC_FALLBACKS = tuple(
    endpoint.strip()
    for endpoint in os.getenv(
        "BSC_RPC_FALLBACKS",
        "https://bnb.api.onfinality.io/public,https://bsc.drpc.org,https://binance.llamarpc.com,https://bnb-mainnet.g.alchemy.com/public,https://rpc.ankr.com/bsc,https://bsc-rpc.publicnode.com,https://bsc-dataseed1.binance.org",
    ).split(",")
    if endpoint.strip().startswith("https://")
)
_RPC_LAST_GOOD_ENDPOINT: str | None = None
FOUR_MEME_TOKEN_MANAGER_V2 = "0x5c952063c7fc8610ffdb798152d69f0b9550762b"


def _rpc(method: str, params: list[Any], timeout: int = 20) -> Any:
    """Try independent free BSC RPC endpoints so one pruned node cannot stop live discovery."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    global _RPC_LAST_GOOD_ENDPOINT
    endpoints = tuple(dict.fromkeys((BSC_RPC_HTTP, *BSC_RPC_FALLBACKS)))
    if _RPC_LAST_GOOD_ENDPOINT in endpoints:
        endpoints = (_RPC_LAST_GOOD_ENDPOINT, *(item for item in endpoints if item != _RPC_LAST_GOOD_ENDPOINT))
    failures: list[str] = []
    for endpoint in endpoints:
        request = Request(endpoint, data=body, headers={"Content-Type": "application/json", "User-Agent": "meme-researcher/1.0"})
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("error"):
                raise RuntimeError(str(payload["error"])[:180])
            _RPC_LAST_GOOD_ENDPOINT = endpoint
            return payload.get("result")
        except Exception as exc:
            failures.append(f"{endpoint}: {type(exc).__name__}: {str(exc)[:120]}")
    raise RuntimeError("all configured BSC RPC endpoints failed: " + " | ".join(failures))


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
        retryable_limit = any(term in message for term in ("limit exceeded", "too many results", "query returned more than", "exceeds max block range", "max block range exceeded")) or ("block range" in message and ("exceed" in message or "maximum" in message))
        if not retryable_limit or start >= end:
            raise
        middle = (start + end) // 2
        return _get_logs_adaptive(rpc_call, start, middle) + _get_logs_adaptive(rpc_call, middle + 1, end)


def _get_logs_with_head_guard(rpc_call, start: int, end: int) -> tuple[list[dict[str, Any]], int, int | None]:
    """Retry a tip query when a public RPC node lags the previously reported head."""
    try:
        return _get_logs_adaptive(rpc_call, start, end), end, None
    except RuntimeError as exc:
        message = str(exc).lower()
        head_race = "block range" in message and ("current head block" in message or "head block" in message)
        if not head_race:
            raise
        refreshed_hex = rpc_call("eth_blockNumber", [])
        refreshed_head = int(refreshed_hex, 16)
        clipped_end = min(end, refreshed_head)
        if clipped_end < start:
            return [], clipped_end, refreshed_head
        rows = _get_logs_adaptive(rpc_call, start, clipped_end)
        return rows, clipped_end, refreshed_head


def scan_recent_events(
    state_path: Path,
    rpc_call=_rpc,
    max_block_span: int = 1200,
    recent_window_blocks: int = 1200,
) -> dict[str, Any]:
    """Scan the recent tip even while an older persisted cursor is catching up."""
    state = _load(state_path)
    latest_hex = rpc_call("eth_blockNumber", [])
    latest = int(latest_hex, 16)

    raw_cursor = state.get("next_block")
    try:
        cursor = int(raw_cursor) if raw_cursor is not None else None
    except (TypeError, ValueError, OverflowError):
        cursor = None

    span = min(max(int(max_block_span), 1), 50000)
    recent_window = min(max(int(recent_window_blocks), 1), 50000)
    recent_start = max(0, latest - recent_window + 1)
    ranges: list[tuple[str, int, int]] = []
    next_cursor = cursor
    backfill_mode = cursor is not None and cursor < recent_start

    if cursor is None:
        # Fresh state: start close to the chain tip, not at the factory deployment block.
        ranges.append(("recent", recent_start, latest))
        next_cursor = latest + 1
    elif cursor < recent_start:
        # Keep old history moving forward, but never let that backlog hide fresh launches.
        backfill_end = min(latest, cursor + span - 1, recent_start - 1)
        if cursor <= backfill_end:
            ranges.append(("backfill", cursor, backfill_end))
            next_cursor = backfill_end + 1
        ranges.append(("recent", recent_start, latest))
    elif cursor <= latest:
        # A cursor inside the recent window can safely catch up directly to the tip.
        ranges.append(("incremental", cursor, latest))
        next_cursor = latest + 1

    logs: list[dict[str, Any]] = []
    range_summaries: list[dict[str, Any]] = []
    history_gaps: list[dict[str, Any]] = []
    scan_errors: list[str] = []
    for kind, start, end in ranges:
        try:
            range_logs, effective_end, refreshed_head = _get_logs_with_head_guard(rpc_call, start, end)
        except Exception as exc:
            message = str(exc)[:180]
            if kind == "backfill" and "pruned history unavailable" in message.lower():
                # This public RPC cannot serve this old range. Record the gap,
                # advance only the historical cursor, and still scan the live tip.
                history_gaps.append({
                    "from_block": start,
                    "to_block": end,
                    "reason": "public_rpc_pruned_history",
                })
                continue
            scan_errors.append(
                f"{kind} blocks {start}-{end}: {type(exc).__name__}: {message}"
            )
            continue
        if refreshed_head is not None:
            # The RPC's blockNumber response raced ahead of its eth_getLogs backend.
            # Keep the cursor at the actually scanned head so no launch block is skipped.
            latest = min(latest, refreshed_head)
            recent_start = max(0, latest - recent_window + 1)
            # A recent-tip pass must not advance a still-pending historical backfill cursor.
            if kind == "backfill" or not backfill_mode:
                next_cursor = effective_end + 1
        range_logs = [row for row in range_logs if isinstance(row, dict)]
        logs.extend(range_logs)
        range_summaries.append({
            "kind": kind,
            "from_block": start,
            "to_block": effective_end,
            "logs_seen": len(range_logs),
        })

    rows = [
        row for log in logs
        if isinstance(log, dict) and (row := decode_token_create_log(log))
    ]
    added = record_events(state, rows)
    events = state.get("events")
    if not isinstance(events, dict):
        events = {}
        state["events"] = events

    # Resolve launchTime from its exact BNB block. Retry unresolved timestamps on later scans.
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

    pending.sort(key=lambda item: (item[2], item[0]), reverse=True)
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

    if next_cursor is not None:
        state["next_block"] = next_cursor
    state["last_scan_at"] = int(time.time())
    _save(state_path, state)

    primary_range = next((item for item in range_summaries if item["kind"] == "backfill"), None)
    if primary_range is None and range_summaries:
        primary_range = range_summaries[0]
    recent_range = next((item for item in range_summaries if item["kind"] == "recent"), None)
    backfill_pending = next_cursor is not None and next_cursor < recent_start

    return {
        "status": "completed" if not timestamp_lookup_errors and pending_count == 0 and not history_gaps else "completed_with_warnings",
        "from_block": primary_range["from_block"] if primary_range else None,
        "to_block": primary_range["to_block"] if primary_range else None,
        "recent_from_block": recent_range["from_block"] if recent_range else None,
        "recent_to_block": recent_range["to_block"] if recent_range else None,
        "scanned_ranges": range_summaries,
        "backfill_pending": backfill_pending,
        "logs_seen": len(logs),
        "new_tokens": added,
        "timestamps_resolved": timestamps_resolved,
        "timestamp_backfill_pending": pending_count,
        "timestamp_lookup_errors": timestamp_lookup_errors[:10],
        "stored_tokens": len(events),
        "next_block": state.get("next_block", next_cursor),
        "history_gaps": history_gaps,
        "errors": scan_errors,
    }

def main() -> int:
    path = Path(os.getenv("FOUR_MEME_STATE_PATH", "data/fourmeme_launch_events.json"))
    try:
        max_block_span = int(os.getenv("FOUR_MEME_MAX_BLOCK_SPAN", "30000"))
    except (TypeError, ValueError):
        max_block_span = 30000
    try:
        recent_window = int(os.getenv("FOUR_MEME_RECENT_WINDOW_BLOCKS", "20000"))
    except (TypeError, ValueError):
        recent_window = 20000
    try:
        result = scan_recent_events(
            path,
            max_block_span=max_block_span,
            recent_window_blocks=recent_window,
        )
    except Exception as exc:
        print(json.dumps({
            "status": "failed",
            "errors": [f"{type(exc).__name__}: {str(exc)[:180]}"],
        }, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    # A pruned historical backfill is recorded as a gap, not treated as a
    # live-tip outage. Recent/incremental scan errors still fail the job.
    return 1 if result.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
