"""Best-effort public Solana WebSocket listener for Pump.fun logs.

This uses the public, rate-limited Solana RPC endpoint by default. It is
not an SLA-backed production feed: reconnects can create coverage gaps.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections import deque
from typing import Any, Awaitable, Callable

import websockets

from .pump_fun_decoder import PUMP_FUN_PROGRAM_ID, decode_program_data_logs

DEFAULT_SOLANA_WS_URL = "wss://api.mainnet.solana.com"
DEFAULT_DEDUPE_SIZE = 20_000


class SignatureDeduper:
    """Bounded in-memory signature dedupe; persistence/backfill is a later layer."""

    def __init__(self, max_size: int = DEFAULT_DEDUPE_SIZE):
        if max_size < 1:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self._seen: set[str] = set()
        self._order: deque[str] = deque()

    def add(self, signature: str) -> bool:
        if not signature or signature in self._seen:
            return False
        self._seen.add(signature)
        self._order.append(signature)
        while len(self._order) > self.max_size:
            self._seen.discard(self._order.popleft())
        return True


def extract_logs_notification(message: str | dict[str, Any]) -> dict[str, Any] | None:
    """Return signature, slot and logs from a logsNotification payload."""
    try:
        data = json.loads(message) if isinstance(message, str) else message
        if not isinstance(data, dict) or data.get("method") != "logsNotification":
            return None
        result = data.get("params", {}).get("result", {})
        context = result.get("context", {})
        value = result.get("value", {})
        signature = value.get("signature")
        logs = value.get("logs")
        if not isinstance(signature, str) or not signature:
            return None
        if not isinstance(logs, list) or not all(isinstance(line, str) for line in logs):
            return None
        slot = context.get("slot")
        return {
            "signature": signature,
            "slot": slot if isinstance(slot, int) and slot >= 0 else None,
            "logs": logs,
            "err": value.get("err"),
        }
    except (TypeError, ValueError, AttributeError):
        return None


async def _call(callback: Callable[..., Any] | None, *args: Any) -> None:
    if callback is None:
        return
    result = callback(*args)
    if inspect.isawaitable(result):
        await result


async def run_pump_fun_stream(
    on_event: Callable[[dict[str, Any]], Any | Awaitable[Any]],
    *,
    rpc_ws_url: str = DEFAULT_SOLANA_WS_URL,
    stop_event: asyncio.Event | None = None,
    on_status: Callable[[dict[str, Any]], Any | Awaitable[Any]] | None = None,
    commitment: str = "confirmed",
    reconnect_min_seconds: float = 1.0,
    reconnect_max_seconds: float = 30.0,
    dedupe_size: int = DEFAULT_DEDUPE_SIZE,
) -> None:
    """Subscribe to Pump.fun logs and dispatch decoded core events.

    Reports connection/reconnect state. No historical backfill is performed;
    consumers must treat reconnect periods as data gaps until a cursor-backed
    reconciliation layer is integrated.
    """
    if commitment not in {"processed", "confirmed", "finalized"}:
        raise ValueError("unsupported commitment")
    if reconnect_min_seconds <= 0 or reconnect_max_seconds < reconnect_min_seconds:
        raise ValueError("invalid reconnect delay bounds")

    deduper = SignatureDeduper(dedupe_size)
    delay = reconnect_min_seconds
    reconnects = 0
    while stop_event is None or not stop_event.is_set():
        try:
            async with websockets.connect(
                rpc_ws_url,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=5,
                max_size=2**20,
            ) as websocket:
                await websocket.send(json.dumps({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "logsSubscribe",
                    "params": [
                        {"mentions": [PUMP_FUN_PROGRAM_ID]},
                        {"commitment": commitment},
                    ],
                }))
                response = json.loads(await asyncio.wait_for(websocket.recv(), timeout=15))
                if "error" in response:
                    raise RuntimeError(f"logsSubscribe rejected: {response['error']}")
                if "result" not in response:
                    raise RuntimeError("logsSubscribe returned no subscription id")
                delay = reconnect_min_seconds
                await _call(on_status, {
                    "status": "connected",
                    "subscription_id": response["result"],
                    "reconnect_count": reconnects,
                    "coverage": "live_logs_only_no_historical_backfill",
                })
                while stop_event is None or not stop_event.is_set():
                    raw_message = await asyncio.wait_for(websocket.recv(), timeout=60)
                    notification = extract_logs_notification(raw_message)
                    if notification is None:
                        continue
                    if not deduper.add(notification["signature"]):
                        continue
                    if notification["err"] is not None:
                        continue
                    for event in decode_program_data_logs(notification["logs"]):
                        await _call(on_event, {
                            **event,
                            "signature": notification["signature"],
                            "slot": notification["slot"],
                            "received_at": time.time(),
                            "source": "solana_public_rpc_logsSubscribe",
                            "coverage": "pump_fun_program_logs_only",
                        })
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            reconnects += 1
            await _call(on_status, {
                "status": "disconnected",
                "reason": str(exc)[:240],
                "reconnect_count": reconnects,
                "coverage": "gap_possible_no_backfill",
            })
            if stop_event is not None and stop_event.is_set():
                break
            if stop_event is not None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(delay)
            delay = min(reconnect_max_seconds, delay * 2)
