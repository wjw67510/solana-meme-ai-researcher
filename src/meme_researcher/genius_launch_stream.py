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
GENIUS_FACTORIES = {
    "0x78eae9537c0ef90dfe9b7ae964682fe8138afe31": 122266383,  # Genius.fun factory 4.1
    "0x37ee8aee29c5efd3c1a7eda6df3f510779928a37": 122874828,  # Genius.fun factory 4.2
}
GENIUS_FACTORY_CHECKSUMS = {
    "0x78eae9537c0ef90dfe9b7ae964682fe8138afe31": "0x78EAE9537C0ef90DFe9B7ae964682Fe8138afe31",
    "0x37ee8aee29c5efd3c1a7eda6df3f510779928a37": "0x37eE8AeE29C5efd3C1A7edA6dF3F510779928a37",
}
GENIUS_ECOSYSTEM_TOKEN = "0x1f12b85aac097e43aa1555b2881e98a51090e9a6"
TOKEN_LAUNCHED_TOPIC = "0x8d4aad4953d0ca700d468f3753aa14432d1b35b43ec6409f051fb6aa43a89607"


def _rpc(method: str, params: list[Any], timeout: int = 20) -> Any:
    """Fail over across independent free BSC RPC endpoints on provider errors."""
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


def _address_topic(value: Any) -> str:
    raw = bytes.fromhex(str(value).removeprefix("0x"))
    if len(raw) != 32:
        raise ValueError("invalid indexed address topic")
    return "0x" + raw[-20:].hex()


def _word(data: str, index: int) -> bytes:
    raw = bytes.fromhex(data.removeprefix("0x"))
    start = index * 32
    if start + 32 > len(raw):
        raise ValueError("ABI word outside event data")
    return raw[start:start + 32]


def _address_word(word: bytes) -> str:
    return "0x" + word[-20:].hex()


def decode_token_launched_log(log: dict[str, Any]) -> dict[str, Any] | None:
    """Decode the verified Genius.fun TokenLaunched event from either production factory."""
    factory = str(log.get("address") or "").lower()
    topics = log.get("topics") or []
    if factory not in GENIUS_FACTORIES or len(topics) != 4:
        return None
    if str(topics[0]).lower() != TOKEN_LAUNCHED_TOPIC:
        return None
    try:
        token = _address_topic(topics[1])
        curve = _address_topic(topics[2])
        deployer = _address_topic(topics[3])
        pair_token = _address_word(_word(str(log.get("data") or ""), 0))
        launch_config_id = int.from_bytes(_word(str(log.get("data") or ""), 1), "big")
        graduation_threshold = int.from_bytes(_word(str(log.get("data") or ""), 2), "big")
        if token == "0x" + "0" * 40 or pair_token.lower() == GENIUS_ECOSYSTEM_TOKEN:
            return None
        return {
            "chain": "bsc",
            "launchpad": "Genius.fun",
            "token_address": token,
            "curve_address": curve,
            "creator_address": deployer,
            "pair_token": pair_token,
            "launch_config_id": str(launch_config_id),
            "graduation_threshold_raw": str(graduation_threshold),
            "factory_address": factory,
            "block_number": int(str(log.get("blockNumber") or "0x0"), 16),
            "transaction_hash": log.get("transactionHash"),
            "log_index": int(str(log.get("logIndex") or "0x0"), 16),
            "discovered_at": int(time.time()),
            "verification_status": "awaiting_market_and_security_checks",
            "sources": ["Genius.fun TokenLaunched factory event"],
        }
    except (ValueError, TypeError, IndexError, OverflowError):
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


def _get_logs_adaptive(rpc_call, factory: str, start: int, end: int) -> list[dict[str, Any]]:
    """Split oversized public-RPC log queries instead of losing the factory scan."""
    query = {
        "address": [GENIUS_FACTORY_CHECKSUMS[factory]],
        "fromBlock": hex(start),
        "toBlock": hex(end),
        "topics": [TOKEN_LAUNCHED_TOPIC],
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
        return (
            _get_logs_adaptive(rpc_call, factory, start, middle)
            + _get_logs_adaptive(rpc_call, factory, middle + 1, end)
        )



def _get_logs_with_head_guard(
    rpc_call, factory: str, start: int, end: int
) -> tuple[list[dict[str, Any]], int, int | None]:
    """Clip a stale eth_blockNumber tip to the RPC backend's actual indexed head."""
    try:
        return _get_logs_adaptive(rpc_call, factory, start, end), end, None
    except RuntimeError as exc:
        message = str(exc).lower()
        head_race = "block range" in message and (
            "current head block" in message or "head block" in message
        )
        if not head_race:
            raise
        refreshed_hex = rpc_call("eth_blockNumber", [])
        refreshed_head = int(refreshed_hex, 16)
        clipped_end = min(end, refreshed_head)
        if clipped_end < start:
            return [], clipped_end, refreshed_head
        rows = _get_logs_adaptive(rpc_call, factory, start, clipped_end)
        return rows, clipped_end, refreshed_head


def scan_genius_launches(
    state_path: Path,
    rpc_call=_rpc,
    max_block_span: int = 1000,
    initial_lookback_blocks: int = 1000,
) -> dict[str, Any]:
    """Prioritize the chain tip while independently catching up each factory's old cursor."""
    state = _load(state_path)
    cursors = state.get("next_block_by_factory")
    if not isinstance(cursors, dict):
        cursors = {}
        state["next_block_by_factory"] = cursors
    events = state.get("events")
    if not isinstance(events, dict):
        events = {}
        state["events"] = events

    latest = int(rpc_call("eth_blockNumber", []), 16)
    logs_seen = 0
    added = 0
    scanned: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    span = max(1, min(int(max_block_span), 50000))
    lookback = max(1, min(int(initial_lookback_blocks), 50000))

    for factory, deployment_block in GENIUS_FACTORIES.items():
        raw_cursor = cursors.get(factory)
        try:
            cursor = int(raw_cursor) if raw_cursor is not None else None
        except (TypeError, ValueError, OverflowError):
            cursor = None

        recent_start = max(deployment_block, latest - lookback + 1)
        ranges: list[tuple[str, int, int]] = []
        next_cursor = cursor
        if cursor is None:
            ranges.append(("recent", recent_start, latest))
            next_cursor = latest + 1
        elif cursor < recent_start:
            # Historical backfill is bounded; the latest window is still scanned every cycle.
            backfill_end = min(latest, cursor + span - 1, recent_start - 1)
            if cursor <= backfill_end:
                ranges.append(("backfill", cursor, backfill_end))
                next_cursor = backfill_end + 1
            ranges.append(("recent", recent_start, latest))
        elif cursor <= latest:
            # Once the cursor reaches the recent window, catch it up directly to the tip.
            ranges.append(("incremental", cursor, latest))
            next_cursor = latest + 1

        range_summaries: list[dict[str, Any]] = []
        factory_added = 0
        factory_errors: list[str] = []
        for kind, start, end in ranges:
            try:
                logs, effective_end, refreshed_head = _get_logs_with_head_guard(
                    rpc_call, factory, start, end
                )
            except Exception as exc:
                error = f"{factory} {kind} blocks {start}-{end}: {type(exc).__name__}: {str(exc)[:140]}"
                errors.append(error)
                factory_errors.append(error)
                continue

            if refreshed_head is not None:
                # The RPC's blockNumber endpoint can briefly outrun eth_getLogs.
                # Advance only through the range actually accepted by the log backend.
                latest = min(latest, refreshed_head)
                if kind == "recent" or kind == "incremental":
                    next_cursor = effective_end + 1
            logs_seen += len(logs)
            range_added = 0
            for log in logs:
                if not isinstance(log, dict):
                    continue
                row = decode_token_launched_log(log)
                if not row:
                    continue
                key = f"{row['factory_address']}:{row['token_address'].lower()}:{row.get('transaction_hash')}:{row.get('log_index')}"
                if key in events:
                    continue
                events[key] = row
                added += 1
                factory_added += 1
                range_added += 1
            range_summaries.append({
                "kind": kind,
                "from_block": start,
                "to_block": effective_end,
                "logs_seen": len(logs),
                "new_tokens": range_added,
            })

        # Never advance a cursor past a failed range; the next run retries it.
        if ranges and not factory_errors and next_cursor is not None:
            cursors[factory] = next_cursor
        elif cursor is not None:
            cursors[factory] = cursor

        backfill_range = next((item for item in range_summaries if item["kind"] == "backfill"), None)
        recent_range = next((item for item in range_summaries if item["kind"] == "recent"), None)
        primary_range = backfill_range or (range_summaries[0] if range_summaries else None)
        current_cursor = cursors.get(factory)
        scanned[factory] = {
            "from_block": primary_range["from_block"] if primary_range else None,
            "to_block": primary_range["to_block"] if primary_range else None,
            "recent_from_block": recent_range["from_block"] if recent_range else None,
            "recent_to_block": recent_range["to_block"] if recent_range else None,
            "ranges": range_summaries,
            "new_tokens": factory_added,
            "backfill_pending": (
                current_cursor is not None
                and int(current_cursor) < recent_start
            ),
        }

    if len(events) > 5000:
        ordered = sorted(events.items(), key=lambda pair: int(pair[1].get("discovered_at") or 0), reverse=True)
        state["events"] = dict(ordered[:5000])
    state["last_scan_at"] = int(time.time())
    _save(state_path, state)

    return {
        "status": "completed" if not errors else "completed_with_warnings",
        "latest_block": latest,
        "factories_scanned": len(scanned),
        "scanned": scanned,
        "logs_seen": logs_seen,
        "new_tokens": added,
        "stored_tokens": len(state.get("events") or {}),
        "errors": errors[:10],
    }

def load_recent_genius_launches(state_path: Path, cutoff_timestamp: float) -> list[dict[str, Any]]:
    """Expose recent exact factory launches to the common BNB market/security pipeline."""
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
            "chain": "bsc",
            "token_address": address,
            "token_name": "Unknown",
            "token_symbol": "N/A",
            "launchpad": "Genius.fun",
            "launchpad_discovered": True,
            "creator_address": event.get("creator_address"),
            "launch_signature": event.get("transaction_hash"),
            "launch_slot": event.get("block_number"),
            "sources": ["Genius.fun TokenLaunched factory event"],
        })
    return rows


def main() -> int:
    path = Path(os.getenv("GENIUS_STATE_PATH", "data/genius_launch_events.json"))
    try:
        max_block_span = int(os.getenv("GENIUS_MAX_BLOCK_SPAN", "30000"))
    except (TypeError, ValueError):
        max_block_span = 30000
    try:
        recent_window = int(os.getenv("GENIUS_RECENT_WINDOW_BLOCKS", "20000"))
    except (TypeError, ValueError):
        recent_window = 20000
    result = scan_genius_launches(
        path,
        max_block_span=max_block_span,
        initial_lookback_blocks=recent_window,
    )
    print(json.dumps(result, ensure_ascii=False))
    # Pruned historical ranges are a known public-RPC limitation. The scanner
    # already keeps those cursors pending and continues the recent-tip scan.
    # Do not fail the whole scheduled job for backfill-only warnings; recent
    # scan failures remain fatal and visible.
    errors = result.get("errors") or []
    fatal_errors = [item for item in errors if " backfill blocks " not in item]
    return 1 if fatal_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
