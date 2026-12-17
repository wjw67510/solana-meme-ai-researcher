"""Free PumpPortal launch-event listener.

Only the provider's free new-token and migration streams are used. Trade/account
subscriptions are deliberately excluded because they require a funded API key.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import websockets

PUMPPORTAL_WS = "wss://pumpportal.fun/api/data"
MAX_EVENTS = 10000


def normalize_event(payload: Any, *, now: float | None = None) -> dict[str, Any] | None:
    """Normalize only identifiable Pump.fun create/migration messages."""
    if not isinstance(payload, dict):
        return None
    mint = str(payload.get("mint") or payload.get("tokenAddress") or "").strip()
    signature = str(payload.get("signature") or payload.get("txSignature") or "").strip()
    if not mint or not signature:
        return None

    current = time.time() if now is None else float(now)
    raw_timestamp = payload.get("timestamp")
    timestamp = None
    if isinstance(raw_timestamp, (int, float)) and not isinstance(raw_timestamp, bool):
        value = float(raw_timestamp)
        # Provider timestamps are Unix seconds. Reject milliseconds rather than
        # silently converting an undocumented format into a launch time.
        if 1_500_000_000 <= value <= current + 300:
            timestamp = int(value)

    is_migration = bool(
        payload.get("pool") or payload.get("raydiumPool")
        or payload.get("migration") is True
        or payload.get("event") in {"migration", "migrate"}
    )
    # A creation event carries token metadata and creator; migration messages
    # may only carry mint/signature/pool fields.
    if not is_migration and not (
        payload.get("name") or payload.get("symbol") or payload.get("traderPublicKey")
    ):
        return None

    launchpad = "Pump.fun migration" if is_migration else "Pump.fun (PumpPortal free launch feed)"
    discovered_at = int(current)
    return {
        "chain": "solana",
        "token_address": mint,
        "token_name": str(payload.get("name") or "Unknown")[:120],
        "token_symbol": str(payload.get("symbol") or "N/A")[:40],
        "launchpad": launchpad,
        "timestamp": timestamp,
        "discovered_at": discovered_at,
        "signature": signature,
        "creator_address": str(payload.get("traderPublicKey") or "").strip() or None,
        "source": "PumpPortal free subscribeNewToken/subscribeMigration",
        "verification_status": "awaiting_market_and_security_checks",
    }


def record_events(state: dict[str, Any], events: list[dict[str, Any]], *, max_rows: int = MAX_EVENTS) -> int:
    """Persist deduplicated launch leads; never treat them as BUY signals."""
    rows = state.setdefault("events", {})
    if not isinstance(rows, dict):
        rows = {}
        state["events"] = rows
    added = 0
    for event in events:
        mint = str(event.get("token_address") or "").strip()
        signature = str(event.get("signature") or "").strip()
        kind = str(event.get("launchpad") or "")
        if not mint or not signature:
            continue
        key = f"{signature}:{mint}:{kind}"
        if key in rows:
            continue
        rows[key] = dict(event)
        added += 1
    cap = max(1, min(int(max_rows), MAX_EVENTS))
    if len(rows) > cap:
        ordered = sorted(
            rows.items(),
            key=lambda item: int((item[1] or {}).get("discovered_at") or 0),
            reverse=True,
        )
        state["events"] = dict(ordered[:cap])
    if added:
        state["updated_at"] = int(time.time())
    return added



def summarize_events(events: list[dict[str, Any]]) -> dict[str, int]:
    """Expose whether the free feed is discovering creations or only migrations."""
    return {
        "new_token_events": sum(
            event.get("launchpad") == "Pump.fun (PumpPortal free launch feed)"
            for event in events
        ),
        "migration_events": sum(
            event.get("launchpad") == "Pump.fun migration"
            for event in events
        ),
        "events_with_provider_timestamp": sum(
            event.get("timestamp") is not None for event in events
        ),
        "events_without_creator": sum(
            not event.get("creator_address") for event in events
        ),
    }


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


async def run_listener(state_path: Path, seconds: int = 210) -> dict[str, Any]:
    """Listen on one free PumpPortal socket and reconnect until the bounded deadline."""
    state = _load(state_path)
    deadline = time.monotonic() + max(10, int(seconds))
    received = 0
    added = 0
    attempts = 0
    run_events: list[dict[str, Any]] = []
    errors: list[str] = []
    last_message_at = state.get("last_message_at")
    while time.monotonic() < deadline:
        attempts += 1
        try:
            async with websockets.connect(
                PUMPPORTAL_WS, open_timeout=12, close_timeout=4,
                ping_interval=20, ping_timeout=20, max_size=2**20,
            ) as socket:
                state["last_connected_at"] = int(time.time())
                await socket.send(json.dumps({"method": "subscribeNewToken"}))
                await socket.send(json.dumps({"method": "subscribeMigration"}))
                backoff = 1
                while time.monotonic() < deadline:
                    remaining = deadline - time.monotonic()
                    # websockets' ping_interval/ping_timeout checks connection health.
                    # Do not treat a quiet launch feed as a disconnect: wait for an
                    # event or the bounded listener deadline instead of reconnecting
                    # every 25 seconds during low-activity periods.
                    raw = await asyncio.wait_for(socket.recv(), timeout=max(1, remaining))
                    try:
                        payload = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    received += 1
                    last_message_at = int(time.time())
                    event = normalize_event(payload)
                    if event is not None:
                        newly_added = record_events(state, [event])
                        if newly_added:
                            added += newly_added
                            run_events.append(event)
                            _save(state_path, state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {str(exc)[:120]}")
            await asyncio.sleep(min(5, max(0.2, deadline - time.monotonic())))

    # Persist only durable launch-event changes. Writing a fresh last_run_at
    # heartbeat on every quiet 5-minute cycle would create a commit on every run,
    # trigger unrelated workflows, and amplify Actions queue pressure. Per-run
    # health details remain in the workflow log/result; the event ledger changes
    # only when a genuinely new launch event is observed.
    run_status = "completed_with_warnings" if errors else "completed"
    diagnostics = summarize_events(run_events)
    if added:
        state.update({
            "provider": "PumpPortal",
            "subscription_methods": ["subscribeNewToken", "subscribeMigration"],
            "trade_stream_enabled": False,
            "trade_stream_note": "subscribeTokenTrade/subscribeAccountTrade require a funded API key and are not used",
            "last_message_at": last_message_at,
            "last_run_at": int(time.time()),
            "connection_attempts": attempts,
            "last_run_received_messages": received,
            "last_run_new_events": added,
            "last_run_status": run_status,
            "last_run_errors": errors[-10:],
        })
        _save(state_path, state)
    return {
        "status": run_status,
        "provider": "PumpPortal",
        "free_subscriptions": ["subscribeNewToken", "subscribeMigration"],
        "trade_stream_enabled": False,
        "connection_attempts": attempts,
        "received_messages": received,
        "new_launch_events": added,
        **diagnostics,
        "stored_launch_events": len(state.get("events") or {}),
        "last_message_at": last_message_at,
        "errors": errors[-10:],
    }


def main() -> int:
    seconds = int(os.getenv("PUMPPORTAL_LISTENER_SECONDS", "210"))
    path = Path(os.getenv("PUMPPORTAL_LAUNCH_STATE", "data/pumpportal_launch_events.json"))
    result = asyncio.run(run_listener(path, seconds))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
