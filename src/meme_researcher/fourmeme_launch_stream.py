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
        retryable_limit = any(term in message for term in ("limit exceeded", "too many results", "query returned more than"))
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
    if from_block > latest:
        return {"status": "up_to_date", "new_tokens": 0, "next_block": from_block, "errors": []}
    logs = _get_logs_adaptive(rpc_call, from_block, to_block)
    rows = [row for log in logs if isinstance(log, dict) and (row := decode_token_create_log(log))]
    added = record_events(state, rows)
    state["next_block"] = to_block + 1
    state["last_scan_at"] = int(time.time())
    _save(state_path, state)
    return {
        "status": "completed",
        "from_block": from_block,
        "to_block": to_block,
        "logs_seen": len(logs),
        "new_tokens": added,
        "stored_tokens": len(state.get("events") or {}),
        "next_block": state["next_block"],
        "errors": [],
    }


def main() -> int:
    path = Path(os.getenv("FOUR_MEME_STATE_PATH", "data/fourmeme_launch_events.json"))
    result = scan_recent_events(path)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
