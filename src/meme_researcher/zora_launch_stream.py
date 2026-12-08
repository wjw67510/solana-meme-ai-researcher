from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

BASE_RPC = os.getenv("BASE_RPC_HTTP", "https://base-rpc.publicnode.com")
ZORA_FACTORY = "0x777777751622c0d3258f214f9df38e35bf45baf3"
ZORA_FACTORY_CHECKSUM = "0x777777751622c0d3258f214F9DF38E35BF45baF3"
COIN_CREATED_V4 = "0x2de436107c2096e039c98bbcc3c5a2560583738ce15c234557eecb4d3221aa81"
# Legacy CoinCreated event retained by the canonical factory implementation.
COIN_CREATED = "0x3d1462491f7fa8396808c230d95c3fa60fd09ef59506d0b9bd1cf072d2a03f56"


def rpc(method: str, params: list[Any], timeout: int = 20) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = Request(BASE_RPC, data=body, headers={"Content-Type": "application/json", "User-Agent": "meme-researcher/1.0"})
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


def _address(word: bytes) -> str:
    return "0x" + word[-20:].hex()


def decode_zora_coin_created(log: dict[str, Any]) -> dict[str, Any] | None:
    """Decode only canonical Zora factory CoinCreated/CoinCreatedV4 logs."""
    if str(log.get("address") or "").lower() != ZORA_FACTORY:
        return None
    topics = log.get("topics") or []
    if len(topics) < 4 or str(topics[0]).lower() not in {COIN_CREATED.lower(), COIN_CREATED_V4.lower()}:
        return None
    try:
        data = str(log.get("data") or "")
        coin = _address(_word(data, 4))
        if coin == "0x" + "0" * 40:
            return None
        caller = _address(bytes.fromhex(str(topics[1]).removeprefix("0x"))[-20:])
        payout = _address(bytes.fromhex(str(topics[2]).removeprefix("0x"))[-20:])
        return {
            "chain": "base",
            "launchpad": "Zora",
            "token_address": coin,
            "creator_address": caller,
            "payout_recipient": payout,
            "launch_signature": log.get("transactionHash"),
            "launch_block": int(str(log.get("blockNumber") or "0x0"), 16),
            "launch_log_index": int(str(log.get("logIndex") or "0x0"), 16),
            "discovered_at": int(time.time()),
            "verification_status": "awaiting_market_and_security_checks",
            "sources": ["ZoraFactory CoinCreated event"],
        }
    except (ValueError, TypeError, IndexError):
        return None


def _load(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _get_logs_adaptive(rpc_call, start: int, end: int) -> list[dict[str, Any]]:
    """Split oversized Base public-RPC log requests to stay within provider limits."""
    query = {
        "address": [ZORA_FACTORY_CHECKSUM],
        "fromBlock": hex(start),
        "toBlock": hex(end),
        "topics": [[COIN_CREATED, COIN_CREATED_V4]],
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


def scan_zora_events(state_path: Path, rpc_call=rpc, max_block_span: int = 1500) -> dict[str, Any]:
    state = _load(state_path)
    latest = int(rpc_call("eth_blockNumber", []), 16)
    start = int(state.get("next_block") or max(0, latest - max_block_span + 1))
    end = min(latest, start + max(1, min(int(max_block_span), 2000)) - 1)
    if start > latest:
        return {"status": "up_to_date", "new_tokens": 0, "next_block": start, "errors": []}
    logs = _get_logs_adaptive(rpc_call, start, end)
    events = state.setdefault("events", {})
    added = 0
    for log in logs:
        if not isinstance(log, dict):
            continue
        item = decode_zora_coin_created(log)
        if not item:
            continue
        key = f"{item['token_address'].lower()}:{item.get('launch_signature')}:{item.get('launch_log_index')}"
        if key in events:
            continue
        events[key] = item
        added += 1
    if len(events) > 5000:
        ordered = sorted(events.items(), key=lambda pair: int(pair[1].get("discovered_at") or 0), reverse=True)
        state["events"] = dict(ordered[:5000])
    state["next_block"] = end + 1
    state["last_scan_at"] = int(time.time())
    _save(state_path, state)
    if added > 0:
        from meme_researcher.event_dispatch import dispatch_research_signal
        dispatch_research_signal("zora_factory", f"{added} new token creation event(s)")
    return {
        "status": "completed",
        "from_block": start,
        "to_block": end,
        "logs_seen": len(logs),
        "new_tokens": added,
        "stored_tokens": len(state.get("events") or {}),
        "next_block": state["next_block"],
        "errors": [],
    }



def load_recent_zora_launches(state_path: Path, cutoff_timestamp: float) -> list[dict[str, Any]]:
    """Load recent exact factory events for the research pipeline; ignore stale/malformed rows."""
    state = _load(state_path)
    events = state.get("events") or {}
    if not isinstance(events, dict):
        return []
    rows = []
    for event in events.values():
        if not isinstance(event, dict):
            continue
        try:
            discovered = float(event.get("discovered_at") or 0)
        except (TypeError, ValueError):
            continue
        address = str(event.get("token_address") or "").strip()
        if discovered < cutoff_timestamp or not address:
            continue
        rows.append({
            "chain": "base",
            "token_address": address,
            "token_name": "Unknown",
            "token_symbol": "N/A",
            "launchpad": "Zora",
            "launchpad_discovered": True,
            "creator_address": event.get("creator_address"),
            "launch_signature": event.get("launch_signature"),
            "launch_slot": event.get("launch_block"),
            "sources": ["ZoraFactory CoinCreated event"],
        })
    return rows


def main() -> int:
    path = Path(os.getenv("ZORA_STATE_PATH", "data/zora_launch_events.json"))
    result = scan_zora_events(path)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
