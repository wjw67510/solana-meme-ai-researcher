from __future__ import annotations

import asyncio
import json
import math
import os
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import websockets

from .pump_fun_decoder import decode_program_data_logs


SOLANA_RPC_HTTP = os.getenv("SOLANA_RPC_HTTP", "https://solana-rpc.publicnode.com")
SOLANA_RPC_WS = os.getenv("SOLANA_RPC_WS", "wss://solana-rpc.publicnode.com")
PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
RAYDIUM_LAUNCHLAB_PROGRAM = "LanMV9sAd7wArD4vJFi2qDdfnVhFxYSUg6eADduJ3uj"
METEORA_DBC_PROGRAM = "dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN"
HEAVEN_PROGRAM = "HEAVENoP2qxoeuF8Dj2oT1GHEnu49U5mJYkdeC8BAX2o"


def _rpc_http_endpoints() -> list[str]:
    configured = os.getenv("SOLANA_RPC_HTTP_FALLBACKS", "")
    candidates = [SOLANA_RPC_HTTP]
    candidates.extend(value.strip() for value in configured.split(",") if value.strip())
    candidates.extend([
        "https://api.mainnet-beta.solana.com",
        "https://solana-rpc.publicnode.com",
    ])
    return list(dict.fromkeys(value for value in candidates if value))


def _rpc_ws_endpoints() -> list[str]:
    configured = os.getenv("SOLANA_RPC_WS_FALLBACKS", "")
    candidates = [SOLANA_RPC_WS]
    candidates.extend(value.strip() for value in configured.split(",") if value.strip())
    candidates.append("wss://api.mainnet-beta.solana.com")
    return list(dict.fromkeys(value for value in candidates if value))


def _rpc(method: str, params: list[Any], timeout: int = 12, request_budget: dict[str, Any] | None = None) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    errors = []
    for endpoint in _rpc_http_endpoints():
        request_timeout = float(timeout)
        if request_budget is not None:
            remaining = request_budget.get("remaining")
            if isinstance(remaining, bool) or not isinstance(remaining, int) or remaining <= 0:
                break
            deadline = request_budget.get("deadline_monotonic")
            if deadline is not None:
                if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(float(deadline)):
                    request_budget["remaining"] = 0
                    break
                remaining_seconds = float(deadline) - time.monotonic()
                if not math.isfinite(remaining_seconds) or remaining_seconds <= 0:
                    request_budget["remaining"] = 0
                    break
                request_timeout = min(request_timeout, remaining_seconds)
            request_budget["remaining"] = remaining - 1
            used = request_budget.get("used", 0)
            request_budget["used"] = (used if isinstance(used, int) and not isinstance(used, bool) and used >= 0 else 0) + 1
        try:
            request = Request(endpoint, data=body, headers={"Content-Type": "application/json", "User-Agent": "meme-researcher/1.0"})
            with urlopen(request, timeout=request_timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise RuntimeError("RPC returned a non-object response")
            if payload.get("error"):
                raise RuntimeError(str(payload["error"])[:180])
            return payload.get("result")
        except Exception as exc:
            # Try the next public/configured endpoint on 429, timeout, DNS or RPC errors.
            errors.append(f"{type(exc).__name__}: {str(exc)[:100]}")
    raise RuntimeError("All Solana RPC HTTP endpoints failed: " + " | ".join(errors[:3]))


def extract_native_transfers(tx: dict[str, Any]) -> list[dict[str, Any]]:
    """Decode explicit System Program SOL transfers from a jsonParsed transaction."""
    meta = tx.get("meta") or {}
    message = ((tx.get("transaction") or {}).get("message") or {})
    instructions = list(message.get("instructions") or [])
    for group in meta.get("innerInstructions") or []:
        if isinstance(group, dict):
            instructions.extend(group.get("instructions") or [])
    transfers = []
    for instruction in instructions:
        if not isinstance(instruction, dict):
            continue
        parsed = instruction.get("parsed")
        if not isinstance(parsed, dict) or parsed.get("type") != "transfer":
            continue
        info = parsed.get("info") or {}
        source = str(info.get("source") or "").strip()
        destination = str(info.get("destination") or "").strip()
        try:
            lamports = int(info.get("lamports"))
        except (TypeError, ValueError):
            continue
        if not source or not destination or lamports <= 0:
            continue
        transfers.append({
            "source": source,
            "destination": destination,
            "lamports": lamports,
            "amount": lamports / 1_000_000_000,
            "asset": "SOL",
            "instruction_source": "solana_system_program",
        })
    return transfers


def fetch_direct_funding_edges(
    wallet_addresses: list[str],
    before_timestamp: int | float,
    rpc_call=_rpc,
    max_wallets: int = 5,
    max_signatures_per_wallet: int = 12,
    lookback_seconds: int = 86400,
    diagnostics: dict[str, Any] | None = None,
    rpc_request_budget: dict[str, Any] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Find explicit inbound SOL transfers; report bounded-sample gaps, never infer absence."""
    stats = diagnostics if diagnostics is not None else {}
    for key in (
        "wallets_requested", "wallets_checked", "signature_lookup_failures",
        "invalid_signature_responses", "invalid_signature_rows", "failed_signature_rows",
        "signatures_returned", "signature_rows_examined", "truncated_signature_pages",
        "transactions_requested", "transaction_lookup_failures",
        "invalid_transaction_responses", "failed_onchain_transactions",
        "inbound_transfer_edges", "errors",
    ):
        stats.setdefault(key, 0 if key != "errors" else [])
    stats["coverage_status"] = "bounded_recent_sample_not_complete"
    try:
        cutoff = float(before_timestamp)
    except (TypeError, ValueError, OverflowError):
        stats["invalid_cutoff_count"] = stats.get("invalid_cutoff_count", 0) + 1
        return {}
    if not (cutoff > 0):
        stats["invalid_cutoff_count"] = stats.get("invalid_cutoff_count", 0) + 1
        return {}
    try:
        wallet_cap = max(0, int(max_wallets))
        signature_cap = max(1, min(int(max_signatures_per_wallet), 1000))
        lookback = max(0, int(lookback_seconds))
    except (TypeError, ValueError, OverflowError):
        stats["invalid_lookup_limits"] = stats.get("invalid_lookup_limits", 0) + 1
        return {}
    wallets = list(dict.fromkeys(str(x).strip() for x in wallet_addresses if str(x).strip()))[:wallet_cap]
    stats["wallets_requested"] += len(wallets)
    result: dict[str, list[dict[str, Any]]] = {}
    for wallet in wallets:
        if rpc_request_budget is not None:
            remaining_requests = rpc_request_budget.get("remaining")
            if isinstance(remaining_requests, bool) or not isinstance(remaining_requests, int) or remaining_requests <= 0:
                stats["request_budget_exhausted"] = stats.get("request_budget_exhausted", 0) + 1
                break
        def call_rpc(method: str, params: list[Any]) -> Any:
            if rpc_request_budget is not None and rpc_call is _rpc:
                return _rpc(method, params, request_budget=rpc_request_budget)
            return rpc_call(method, params)
        try:
            signatures = call_rpc("getSignaturesForAddress", [
                wallet, {"limit": signature_cap, "before": None, "until": None, "commitment": "confirmed"},
            ])
        except Exception as exc:
            stats["signature_lookup_failures"] += 1
            stats["errors"].append(f"getSignaturesForAddress:{type(exc).__name__}")
            continue
        if not isinstance(signatures, list):
            stats["invalid_signature_responses"] += 1
            continue
        stats["wallets_checked"] += 1
        stats["signatures_returned"] += len(signatures)
        if len(signatures) >= signature_cap:
            stats["truncated_signature_pages"] += 1
        edges = []
        for signature_row in signatures:
            stats["signature_rows_examined"] += 1
            if not isinstance(signature_row, dict):
                stats["invalid_signature_rows"] += 1
                continue
            if signature_row.get("err") is not None:
                stats["failed_signature_rows"] += 1
                continue
            block_time = signature_row.get("blockTime")
            signature = signature_row.get("signature")
            if (
                isinstance(block_time, bool) or not isinstance(block_time, (int, float))
                or (isinstance(block_time, int) and block_time.bit_length() > 1024)
                or (isinstance(block_time, float) and not math.isfinite(block_time))
                or not isinstance(signature, str) or not signature.strip()
            ):
                stats["invalid_signature_rows"] += 1
                continue
            if not (cutoff - lookback <= block_time < cutoff):
                continue
            stats["transactions_requested"] += 1
            try:
                tx = call_rpc("getTransaction", [
                    signature,
                    {"encoding": "jsonParsed", "commitment": "confirmed", "maxSupportedTransactionVersion": 1},
                ])
            except Exception as exc:
                stats["transaction_lookup_failures"] += 1
                stats["errors"].append(f"getTransaction:{type(exc).__name__}")
                continue
            if not isinstance(tx, dict) or not isinstance(tx.get("meta"), dict):
                stats["invalid_transaction_responses"] += 1
                continue
            if tx["meta"].get("err") is not None:
                stats["failed_onchain_transactions"] += 1
                continue
            transaction = tx.get("transaction")
            message = transaction.get("message") if isinstance(transaction, dict) else None
            instructions = message.get("instructions") if isinstance(message, dict) else None
            if not isinstance(instructions, list):
                stats["invalid_transaction_responses"] += 1
                continue
            for transfer in extract_native_transfers(tx):
                if transfer["destination"] == wallet:
                    edges.append({
                        **transfer,
                        "timestamp": block_time,
                        "signature": signature,
                    })
                    stats["inbound_transfer_edges"] += 1
        if edges:
            result[wallet] = edges
    stats["status"] = (
        "partial" if stats["signature_lookup_failures"] or stats["invalid_signature_responses"]
        or stats["transaction_lookup_failures"] or stats["invalid_transaction_responses"]
        or stats["invalid_signature_rows"] or stats["failed_signature_rows"]
        or stats["failed_onchain_transactions"] or stats["truncated_signature_pages"]
        else "sampled_with_edges" if stats["inbound_transfer_edges"]
        else "sampled_no_transfer_observed" if stats["wallets_checked"]
        else "unavailable"
    )
    stats["note"] = (
        "仅检查每个钱包最近一页签名和限定时间窗；没有观察到转账不等于没有资金来源，"
        "页数触顶或 RPC 失败均不能解释为无关联。"
    )
    return result


def backfill_recent_signatures(
    program: str,
    last_signature: str | None,
    rpc_call=_rpc,
    limit: int = 100,
    before_signature: str | None = None,
) -> dict[str, Any]:
    """Fetch one bounded page of confirmed signatures for a resumable gap fill.

    Solana returns signatures newest-first. before_signature lets the caller
    page backward across runs; the saved cursor is never advanced until the
    old cursor is actually reached.
    """
    cap = max(1, min(int(limit), 1000))
    config = {"limit": cap, "commitment": "confirmed"}
    if before_signature:
        config["before"] = before_signature
    try:
        rows = rpc_call("getSignaturesForAddress", [program, config]) or []
    except Exception as exc:
        return {"signatures": [], "status": "rpc_error",
                "error": f"{type(exc).__name__}: {str(exc)[:140]}"}
    if not isinstance(rows, list):
        return {"signatures": [], "status": "invalid_response"}
    found_cursor = not last_signature
    collected = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        signature = row.get("signature")
        if not signature:
            continue
        if last_signature and signature == last_signature:
            found_cursor = True
            break
        if row.get("err") is None:
            collected.append(row)
    collected.reverse()
    latest = rows[0].get("signature") if rows and isinstance(rows[0], dict) else None
    oldest = rows[-1].get("signature") if rows and isinstance(rows[-1], dict) else None
    if found_cursor:
        status = "complete"
    elif len(rows) >= cap:
        status = "truncated"
    else:
        status = "cursor_unavailable"
    return {
        "signatures": collected, "status": status, "checked": len(rows),
        "cursor_found": found_cursor, "latest_signature": latest,
        "oldest_signature": oldest,
    }


def subscription_coverage(programs: tuple[str, ...], subscriptions: dict[str, Any]) -> dict[str, Any]:
    """Report confirmed logsSubscribe coverage; missing acknowledgements are not success."""
    missing = [program for program in programs if program not in subscriptions]
    expected = len(programs)
    confirmed = expected - len(missing)
    return {
        "expected": expected,
        "confirmed": confirmed,
        "missing_programs": missing,
        "status": "complete" if not missing else "partial" if confirmed else "unavailable",
    }


def subscription_receive_timeout(
    deadline: float,
    ack_deadline: float,
    confirmed: int,
    expected: int,
    now: float | None = None,
) -> float:
    """Bound the initial subscription wait, then use the remaining listener window."""
    current = time.monotonic() if now is None else float(now)
    receive_deadline = min(deadline, ack_deadline) if confirmed < expected else deadline
    return max(0.1, receive_deadline - current)


def _record_subscription_ack(
    message: dict[str, Any],
    programs: tuple[str, ...],
    subscriptions: dict[str, Any],
) -> bool:
    """Record a logsSubscribe acknowledgement or fail fast on provider rejection."""
    if "id" not in message or ("result" not in message and "error" not in message):
        return False
    try:
        index = int(message["id"])
    except (TypeError, ValueError):
        raise RuntimeError("Solana RPC returned an invalid subscription acknowledgement id")
    program = programs[index - 1] if 1 <= index <= len(programs) else None
    if program is None:
        raise RuntimeError(f"Solana RPC acknowledged an unknown subscription id: {index}")
    if message.get("error") is not None:
        raise RuntimeError(
            f"logsSubscribe rejected for {program}: {str(message['error'])[:180]}"
        )
    subscription_id = message.get("result")
    if subscription_id is None:
        raise RuntimeError(f"logsSubscribe returned an empty subscription id for {program}")
    subscriptions[program] = subscription_id
    return True


def _launch_kind(program: str, logs: list[str]) -> str | None:
    joined = " ".join(str(line) for line in logs).lower()
    if program == PUMP_PROGRAM and ("instruction: create" in joined or "instruction: create_v2" in joined):
        return "Pump.fun"
    if program == METEORA_DBC_PROGRAM and any(marker in joined for marker in ("initialize_virtual_pool_with_spl_token", "initialize_virtual_pool_with_token2022", "initializevirtualpoolwithspltoken", "initializevirtualpoolwithtoken2022")):
        return "Meteora DBC"
    if program == HEAVEN_PROGRAM and any(marker in joined for marker in ("create_standard_liquidity_pool", "createstandardliquiditypool")):
        return "Heaven"
    if program == RAYDIUM_LAUNCHLAB_PROGRAM and (
        "initialize" in joined or "create" in joined or "poolcreateevent" in joined
    ):
        return "Raydium LaunchLab"
    return None


def _token_mints(tx: dict[str, Any], program: str | None = None) -> list[str]:
    meta = tx.get("meta") or {}
    before = {
        str(row.get("mint"))
        for row in (meta.get("preTokenBalances") or [])
        if isinstance(row, dict) and row.get("mint")
    }
    after = {
        str(row.get("mint"))
        for row in (meta.get("postTokenBalances") or [])
        if isinstance(row, dict) and row.get("mint")
    }
    found = set(after - before)

    # Pump's published create instruction defines account 0 as the new mint.
    # Use only that documented account position as a fallback when no initial
    # token balance exists yet; never infer from unrelated transaction accounts.
    if program == PUMP_PROGRAM:
        message = ((tx.get("transaction") or {}).get("message") or {})
        keys = []
        for key in message.get("accountKeys") or []:
            keys.append(str(key.get("pubkey")) if isinstance(key, dict) else str(key))
        for instruction in message.get("instructions") or []:
            if not isinstance(instruction, dict):
                continue
            program_id = instruction.get("programId")
            if not program_id and instruction.get("programIdIndex") is not None:
                index = int(instruction["programIdIndex"])
                program_id = keys[index] if 0 <= index < len(keys) else None
            if program_id != PUMP_PROGRAM:
                continue
            accounts = instruction.get("accounts") or []
            if not accounts:
                continue
            first = accounts[0]
            if isinstance(first, int):
                first = keys[first] if 0 <= first < len(keys) else None
            if isinstance(first, str) and first:
                found.add(first)
    return sorted(mint for mint in found if mint)


def extract_launches(
    signature: str,
    program: str,
    rpc_call=_rpc,
    transaction: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    tx = transaction if transaction is not None else rpc_call("getTransaction", [
        signature,
        {"encoding": "json", "commitment": "confirmed", "maxSupportedTransactionVersion": 1},
    ])
    if not isinstance(tx, dict):
        raise RuntimeError("Solana transaction is unavailable or malformed; keep the replay cursor for retry")
    meta = tx.get("meta")
    if not isinstance(meta, dict):
        raise RuntimeError("Solana transaction metadata is unavailable; keep the replay cursor for retry")
    if meta.get("err") is not None:
        return []
    launchpad = _launch_kind(program, meta.get("logMessages") or [])
    if not launchpad:
        return []
    slot = tx.get("slot")
    block_time = tx.get("blockTime")
    return [{
        "chain": "solana",
        "launchpad": "Meteora DBC（具体发行品牌未确认）" if launchpad == "Meteora DBC" else launchpad,
        "token_address": mint,
        "signature": signature,
        "slot": slot,
        "timestamp": block_time,
        "discovered_at": int(time.time()),
        "verification_status": "awaiting_market_and_security_checks",
    } for mint in _token_mints(tx, program)]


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


def record_launches(state: dict[str, Any], launches: list[dict[str, Any]], max_rows: int = 5000) -> int:
    events = state.setdefault("events", {})
    added = 0
    for item in launches:
        key = f"{item.get('launchpad')}:{item.get('token_address')}"
        if not item.get("token_address") or key in events:
            continue
        events[key] = item
        added += 1
    if len(events) > max_rows:
        ordered = sorted(events.items(), key=lambda pair: int(pair[1].get("discovered_at") or 0), reverse=True)
        state["events"] = dict(ordered[:max_rows])
    state["updated_at"] = int(time.time())
    return added


def record_pump_fun_events(
    state: dict[str, Any],
    signature: str,
    slot: int | None,
    logs: list[str],
    *,
    max_rows: int = 20000,
) -> int:
    """Persist decoded Pump.fun core events in the existing launch-stream state."""
    rows = state.setdefault("pump_fun_events", [])
    if not isinstance(rows, list):
        rows = []
        state["pump_fun_events"] = rows
    existing = {
        f"{row.get('signature')}:{row.get('event_type')}:{row.get('mint')}"
        for row in rows if isinstance(row, dict)
    }
    added = 0
    received_at = int(time.time())
    for event in decode_program_data_logs(logs):
        row = {
            **event,
            "signature": signature,
            "slot": slot,
            "received_at": received_at,
            "source": "solana_logsSubscribe",
        }
        key = f"{signature}:{event.get('event_type')}:{event.get('mint')}"
        if key in existing:
            continue
        rows.append(row)
        existing.add(key)
        added += 1
    if len(rows) > max_rows:
        del rows[:-max_rows]
    if added:
        state["pump_fun_events_updated_at"] = received_at
    return added


def replay_program_gaps(state: dict[str, Any], programs: tuple[str, ...], rpc_call=_rpc, limit: int = 100) -> dict[str, Any]:
    """Page backward across runs; replay only after the saved cursor is reached."""
    cursors = state.setdefault("program_cursors", {})
    pending = state.setdefault("gap_backfill", {})
    summaries = {}
    added_total = 0
    pump_events_total = 0
    for program in programs:
        previous = cursors.get(program) if isinstance(cursors, dict) else None
        progress = pending.get(program) if isinstance(pending, dict) else None
        progress = progress if isinstance(progress, dict) else {}
        before = progress.get("before_signature")
        prior_rows = progress.get("signatures") or []
        if progress.get("ready_to_replay"):
            gap = {"status": "complete", "signatures": [], "latest_signature": progress.get("latest_signature")}
            combined = prior_rows
        else:
            gap = backfill_recent_signatures(
                program, previous, rpc_call=rpc_call, limit=limit,
                before_signature=before,
            )
            page_rows = gap.get("signatures") or []
            combined = page_rows + prior_rows
        added = 0
        replay_errors = []
        pump_events_added = 0
        if gap.get("status") == "complete":
            for row in combined:
                signature = row.get("signature") if isinstance(row, dict) else None
                if not signature:
                    continue
                try:
                    tx = rpc_call("getTransaction", [
                        signature,
                        {"encoding": "json", "commitment": "confirmed", "maxSupportedTransactionVersion": 1},
                    ])
                    if not isinstance(tx, dict) or not isinstance(tx.get("meta"), dict):
                        raise RuntimeError("Solana transaction is unavailable or malformed; keep the replay cursor for retry")
                    if tx["meta"].get("err") is None and program == PUMP_PROGRAM:
                        decoded = record_pump_fun_events(
                            state, signature, tx.get("slot"), tx["meta"].get("logMessages") or []
                        )
                        pump_events_added += decoded
                    launches = extract_launches(
                        signature, program, rpc_call=rpc_call, transaction=tx
                    )
                    added += record_launches(state, launches)
                except Exception as exc:
                    replay_errors.append(f"{signature}: {type(exc).__name__}: {str(exc)[:100]}")
            latest = progress.get("latest_signature") or gap.get("latest_signature")
            if replay_errors:
                # All signatures remain queued. Retry this exact completed page next run;
                # never advance the durable cursor while any transaction is unresolved.
                pending[program] = {
                    "before_signature": None,
                    "latest_signature": latest,
                    "signatures": combined,
                    "pages": int(progress.get("pages") or 0),
                    "ready_to_replay": True,
                    "last_errors": replay_errors[:10],
                }
            else:
                if latest and isinstance(cursors, dict):
                    cursors[program] = latest
                pending.pop(program, None)
        elif gap.get("status") in {"truncated", "cursor_unavailable"}:
            oldest = gap.get("oldest_signature")
            if oldest and isinstance(pending, dict):
                pending[program] = {
                    "before_signature": oldest,
                    "latest_signature": progress.get("latest_signature") or gap.get("latest_signature"),
                    "signatures": combined,
                    "pages": int(progress.get("pages") or 0) + 1,
                }
        active = pending.get(program) if isinstance(pending, dict) else None
        summaries[program] = {
            "status": gap.get("status", "unknown"),
            "checked": gap.get("checked", 0),
            "replayed": len(combined) if gap.get("status") == "complete" and not replay_errors else 0,
            "buffered": len(combined) if gap.get("status") != "complete" or replay_errors else 0,
            "pages": int(active.get("pages") or 0) if isinstance(active, dict) else 0,
            "new_launch_tokens": added,
            "pump_fun_events_replayed": pump_events_added,
            "cursor_found": gap.get("cursor_found"),
            "retry_errors": len(replay_errors),
            "retry_pending": bool(active.get("ready_to_replay")) if isinstance(active, dict) else False,
        }
        added_total += added
        pump_events_total += pump_events_added
    state["last_gap_replay_at"] = int(time.time())
    state["gap_replay"] = summaries
    return {"programs": summaries, "new_launch_tokens": added_total, "pump_fun_events_replayed": pump_events_total}


def queue_pending_launch_signature(
    state: dict[str, Any], program: str, signature: str, max_pending: int = 5000
) -> bool:
    """Persist a launch transaction lookup that failed so later notifications cannot skip it."""
    if not program or not signature:
        return False
    pending = state.setdefault("pending_launch_signatures", {})
    if not isinstance(pending, dict):
        pending = state["pending_launch_signatures"] = {}
    rows = pending.setdefault(program, [])
    if not isinstance(rows, list):
        rows = pending[program] = []
    if signature in rows:
        return False
    rows.append(signature)
    pending[program] = rows[-max(1, min(int(max_pending), 5000)):]
    return True


def replay_pending_launch_signatures(
    state: dict[str, Any], programs: tuple[str, ...], max_per_program: int = 50,
    extractor=None,
) -> dict[str, Any]:
    """Retry exact failed launch transaction lookups independently of moving stream cursors."""
    if extractor is None:
        extractor = extract_launches
    pending = state.setdefault("pending_launch_signatures", {})
    if not isinstance(pending, dict):
        pending = state["pending_launch_signatures"] = {}
    added = 0
    attempted = 0
    failed = 0
    queued_before = sum(len(rows) for rows in pending.values() if isinstance(rows, list))
    for program in programs:
        rows = pending.get(program, [])
        if not isinstance(rows, list):
            rows = []
        cap = max(1, min(int(max_per_program), 500))
        retry = rows[:cap]
        keep = rows[cap:]
        for signature in retry:
            attempted += 1
            try:
                launches = extractor(signature, program)
                added += record_launches(state, launches)
            except Exception:
                failed += 1
                keep.append(signature)
        if keep:
            pending[program] = list(dict.fromkeys(keep))[-5000:]
        else:
            pending.pop(program, None)
    remaining_by_program = {
        program: len(rows)
        for program, rows in pending.items()
        if isinstance(rows, list) and rows
    }
    remaining_total = sum(remaining_by_program.values())
    unrecognized_programs = sorted(set(remaining_by_program) - set(programs))
    state["pending_launch_retry"] = {
        "queued_before": queued_before,
        "attempted": attempted,
        "failed": failed,
        "remaining": remaining_total,
        "remaining_by_program": remaining_by_program,
        "unrecognized_programs": unrecognized_programs,
        "new_launch_tokens": added,
    }
    return state["pending_launch_retry"]


def refresh_pending_launch_retry_summary(state: dict[str, Any]) -> dict[str, Any]:
    """Refresh queue totals after the listener has had a chance to append failures."""
    pending = state.get("pending_launch_signatures")
    if not isinstance(pending, dict):
        pending = {}
    remaining_by_program = {
        str(program): len(rows)
        for program, rows in pending.items()
        if isinstance(rows, list) and rows
    }
    summary = state.get("pending_launch_retry")
    summary = dict(summary) if isinstance(summary, dict) else {}
    summary["remaining"] = sum(remaining_by_program.values())
    summary["remaining_by_program"] = remaining_by_program
    summary["unrecognized_programs"] = sorted(
        set(remaining_by_program) - set(
            (PUMP_PROGRAM, RAYDIUM_LAUNCHLAB_PROGRAM, METEORA_DBC_PROGRAM, HEAVEN_PROGRAM)
        )
    )
    state["pending_launch_retry"] = summary
    return summary


async def run_listener(state_path: Path, seconds: int = 210) -> dict[str, Any]:
    state = _load(state_path)
    subscriptions = {}
    received = 0
    added = 0
    decoded_pump_events = 0
    errors: list[str] = []
    deadline = time.monotonic() + max(20, seconds)
    ws_endpoints = _rpc_ws_endpoints()
    ws_endpoint_index = 0
    programs = (PUMP_PROGRAM, RAYDIUM_LAUNCHLAB_PROGRAM, METEORA_DBC_PROGRAM, HEAVEN_PROGRAM)
    pending_retry = await asyncio.to_thread(replay_pending_launch_signatures, state, programs)
    added += int(pending_retry.get("new_launch_tokens") or 0)
    gap_replay = await asyncio.to_thread(replay_program_gaps, state, programs)
    added += int(gap_replay.get("new_launch_tokens") or 0)
    decoded_pump_events += int(gap_replay.get("pump_fun_events_replayed") or 0)
    _save(state_path, state)

    while time.monotonic() < deadline:
        try:
            websocket_endpoint = ws_endpoints[ws_endpoint_index]
            async with websockets.connect(
                websocket_endpoint, open_timeout=12, close_timeout=4,
                ping_interval=20, ping_timeout=20, max_size=2**20,
            ) as socket:
                for index, program_id in enumerate(programs, 1):
                    await socket.send(json.dumps({
                        "jsonrpc": "2.0",
                        "id": index,
                        "method": "logsSubscribe",
                        "params": [{"mentions": [program_id]}, {"commitment": "confirmed"}],
                    }))
                subscriptions.clear()
                # A dead or incompatible public WS endpoint must not consume the
                # entire listening window before fallback endpoints are attempted.
                subscription_ack_deadline = min(deadline, time.monotonic() + 15)
                while time.monotonic() < deadline:
                    try:
                        raw = await asyncio.wait_for(
                            socket.recv(),
                            timeout=subscription_receive_timeout(
                                deadline, subscription_ack_deadline,
                                len(subscriptions), len(programs),
                            ),
                        )
                    except asyncio.TimeoutError:
                        if len(subscriptions) < len(programs):
                            coverage = subscription_coverage(programs, subscriptions)
                            raise RuntimeError(
                                "logsSubscribe acknowledgement timeout; coverage="
                                + coverage["status"]
                                + "; missing="
                                + ",".join(coverage["missing_programs"])
                            )
                        break
                    try:
                        message = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if _record_subscription_ack(message, programs, subscriptions):
                        continue
                    params = message.get("params") or {}
                    result = params.get("result") or {}
                    value = result.get("value") or {}
                    signature = value.get("signature")
                    if not signature or value.get("err") is not None:
                        continue
                    sub_id = params.get("subscription")
                    program_id = next((p for p, sid in subscriptions.items() if sid == sub_id), None)
                    if program_id is None:
                        continue
                    received += 1
                    logs = value.get("logs") or []
                    if program_id == PUMP_PROGRAM:
                        decoded_pump_events += record_pump_fun_events(
                            state, signature, (result.get("context") or {}).get("slot"), logs
                        )
                    launchpad = _launch_kind(program_id, logs)
                    if not launchpad:
                        state.setdefault("program_cursors", {})[program_id] = signature
                        _save(state_path, state)
                        continue
                    try:
                        launches = await asyncio.to_thread(extract_launches, signature, program_id)
                        for item in launches:
                            item["launchpad"] = "Meteora DBC（具体发行品牌未确认）" if launchpad == "Meteora DBC" else launchpad
                        newly_recorded = record_launches(state, launches)
                        added += newly_recorded
                        # Advance only after transaction lookup and ledger write complete.
                        state.setdefault("program_cursors", {})[program_id] = signature
                        _save(state_path, state)
                    except Exception as exc:
                        errors.append(f"{launchpad} transaction lookup: {type(exc).__name__}: {str(exc)[:140]}")
                        # Persist this exact signature: later non-launch notifications may advance
                        # the program cursor before the next gap replay starts.
                        queue_pending_launch_signature(state, program_id, signature)
                        _save(state_path, state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            errors.append(f"Solana websocket: {type(exc).__name__}: {str(exc)[:140]}")
            # Rotate endpoints after a rejected connection or dropped stream.
            ws_endpoint_index = (ws_endpoint_index + 1) % len(ws_endpoints)
            await asyncio.sleep(min(5, max(1, deadline - time.monotonic())))

    coverage = subscription_coverage(programs, subscriptions)
    if coverage["missing_programs"]:
        errors.append(
            "logsSubscribe acknowledgements missing for: "
            + ", ".join(coverage["missing_programs"])
        )
    pending_retry = refresh_pending_launch_retry_summary(state)
    _save(state_path, state)
    return {
        "status": "completed_with_warnings" if errors else "completed",
        "subscriptions": len(subscriptions),
        "subscription_coverage": coverage,
        "log_notifications": received,
        "new_launch_tokens": added,
        "stored_launch_tokens": len(state.get("events") or {}),
        "decoded_pump_fun_events": decoded_pump_events,
        "stored_pump_fun_events": len(state.get("pump_fun_events") or []),
        "gap_replay": gap_replay.get("programs", {}),
        "gap_replay_new_launch_tokens": gap_replay.get("new_launch_tokens", 0),
        "gap_replay_pump_fun_events": gap_replay.get("pump_fun_events_replayed", 0),
        "pending_launch_retry": pending_retry,
        "errors": errors[:20],
    }


def main() -> int:
    seconds = int(os.getenv("SOLANA_LAUNCH_STREAM_SECONDS", "270"))
    path = Path(os.getenv("SOLANA_LAUNCH_STATE", "data/solana_launch_events.json"))
    result = asyncio.run(run_listener(path, seconds))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
