"""Bridge persisted Pump.fun decoded events into candidate-level research annotations.

This is observation-only: it never changes deterministic BUY eligibility or sends alerts.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

from .market_action_monitor import evaluate_large_buy_burst


def _epoch(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.timestamp()
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def load_recent_pump_fun_events(path: Path, *, now: float, max_age_seconds: int = 12 * 3600) -> tuple[list[dict[str, Any]], str]:
    """Load bounded persisted event rows; missing/corrupt state is explicitly unknown."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], "not_available"
    except (OSError, ValueError, TypeError):
        return [], "invalid_state"
    if not isinstance(payload, dict):
        return [], "invalid_state"
    rows = payload.get("pump_fun_events")
    if not isinstance(rows, list):
        return [], "not_available"
    cutoff = now - max(60, int(max_age_seconds))
    valid = []
    for row in rows:
        if not isinstance(row, dict) or row.get("event_type") != "trade":
            continue
        timestamp = _epoch(row.get("block_time")) or _epoch(row.get("received_at"))
        lamports = row.get("sol_amount_lamports")
        if (
            timestamp is None or timestamp < cutoff or timestamp > now + 60
            or isinstance(lamports, bool) or not isinstance(lamports, int) or lamports <= 0
            or not str(row.get("mint") or "").strip()
            or not str(row.get("wallet_address") or "").strip()
            or not str(row.get("signature") or "").strip()
            or str(row.get("side") or "").lower() not in {"buy", "sell"}
        ):
            continue
        valid.append({**row, "_event_timestamp": timestamp})
    return valid, "available" if valid else "empty"


def annotate_pump_fun_activity(
    candidates: list[dict[str, Any]],
    state_path: Path,
    *,
    now: float,
    max_age_seconds: int = 12 * 3600,
) -> dict[str, Any]:
    """Attach decoded Pump.fun flow observations to matching Solana mints."""
    events, state_status = load_recent_pump_fun_events(
        state_path, now=now, max_age_seconds=max_age_seconds
    )
    by_mint: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        mint = str(event.get("mint") or "").strip()
        wallet = str(event.get("wallet_address") or "").strip()
        signature = str(event.get("signature") or "").strip()
        side = str(event.get("side") or "").lower()
        lamports = event.get("sol_amount_lamports")
        if not mint or not wallet or not signature or side not in {"buy", "sell"}:
            continue
        if isinstance(lamports, bool) or not isinstance(lamports, int) or lamports <= 0:
            continue
        by_mint.setdefault(mint, []).append({
            "side": side,
            "wallet_address": wallet,
            "signature": signature,
            "timestamp": event["_event_timestamp"],
            "native_amount_sol": lamports / 1_000_000_000,
            "source": "Pump.fun decoded on-chain event",
        })

    annotated = 0
    alert_observations = 0
    for candidate in candidates or []:
        if not isinstance(candidate, dict) or str(candidate.get("chain") or "").lower() != "solana":
            continue
        mint = str(candidate.get("token_address") or "").strip()
        trades = by_mint.get(mint, [])
        if not trades:
            candidate["pump_fun_activity"] = {
                "status": "unknown" if state_status in {"not_available", "invalid_state"} else "not_observed",
                "event_count": 0,
                "coverage": "persisted_decoded_events_only; no complete swap-feed attestation",
                "buy_signal": False,
            }
            continue
        created = _epoch(candidate.get("launchpad_created_at"))
        if created is None:
            create_times = [
                _epoch(row.get("block_time")) for row in events
                if row.get("mint") == mint and row.get("event_type") == "create"
            ]
            created = next((value for value in create_times if value is not None), None)
        if created is None:
            created = min(row["timestamp"] for row in trades)
        monitor = evaluate_large_buy_burst(
            trades, pool_created_at=created, now=now
        )
        candidate["pump_fun_activity"] = {
            **monitor,
            "status": monitor.get("status", "unknown"),
            "event_count": len(trades),
            "source": "Pump.fun Anchor TradeEvent decoded from public Solana logs",
            "coverage": "partial_decoded_events_only; websocket gaps, undecoded layouts and RPC limits may omit trades",
            "buy_signal": False,
            "decision_effect": "observation_only; does_not_override_security_or_homepage_gates",
        }
        candidate["pump_fun_activity_observed"] = True
        annotated += 1
        alert_observations += int(bool(monitor.get("alert")))
    return {
        "status": state_status,
        "persisted_trade_events_loaded": len(events),
        "mints_with_decoded_trades": len(by_mint),
        "candidates_annotated": annotated,
        "large_buy_observations": alert_observations,
        "coverage": "partial_decoded_events_only; not a complete market feed",
        "max_event_age_seconds": max_age_seconds,
    }
