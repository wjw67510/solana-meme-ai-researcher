from __future__ import annotations

import math
from typing import Any


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _dedupe_swaps(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate one wallet/side/signature; never count split instructions as separate buys."""
    selected: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in trades or []:
        if not isinstance(row, dict):
            continue
        side = str(row.get("side") or "").strip().lower()
        wallet = str(row.get("wallet_address") or "").strip()
        signature = str(
            row.get("signature") or row.get("tx_hash") or row.get("tx_signature") or ""
        ).strip()
        if side not in {"buy", "sell"} or not wallet or not signature:
            continue
        timestamp = _finite(row.get("timestamp"))
        native_sol = _finite(row.get("native_amount_sol"))
        if timestamp is None or native_sol is None or native_sol <= 0:
            continue
        key = (signature, wallet, side)
        previous = selected.get(key)
        # If provider duplicated the same signature row, keep the largest decoded
        # aggregate amount rather than summing duplicate representations.
        if previous is None or native_sol > float(previous["native_amount_sol"]):
            selected[key] = {**row, "timestamp": timestamp, "native_amount_sol": native_sol,
                             "side": side, "wallet_address": wallet, "signature": signature}
    return sorted(selected.values(), key=lambda row: (row["timestamp"], row["signature"]))


def evaluate_large_buy_burst(
    trades: list[dict[str, Any]],
    *,
    pool_created_at: Any,
    now: Any,
    wallet_threshold_sol: float = 10.0,
    rolling_seconds: int = 60,
    per_trade_threshold_sol: float = 2.0,
    burst_trade_count: int = 10,
    launch_window_seconds: int = 180,
) -> dict[str, Any]:
    """Detect observable large-buy behavior without requiring wallet reputation."""
    created = _finite(pool_created_at)
    current = _finite(now)
    if created is None or current is None or created <= 0 or current < created:
        return {"status": "unknown", "alert": False, "reason": "invalid_pool_or_clock_evidence"}
    rows = _dedupe_swaps(trades)
    recent = [row for row in rows if current - rolling_seconds <= row["timestamp"] <= current]
    buys = [row for row in recent if row["side"] == "buy"]
    sells = [row for row in recent if row["side"] == "sell"]
    buy_sol = sum(row["native_amount_sol"] for row in buys)
    sell_sol = sum(row["native_amount_sol"] for row in sells)
    wallet_buy_totals: dict[str, float] = {}
    for row in buys:
        wallet = row["wallet_address"]
        wallet_buy_totals[wallet] = wallet_buy_totals.get(wallet, 0.0) + row["native_amount_sol"]
    qualifying_wallets = sorted(
        wallet for wallet, amount in wallet_buy_totals.items() if amount >= wallet_threshold_sol
    )
    early_buys = [
        row for row in rows
        if row["side"] == "buy"
        and created <= row["timestamp"] <= created + launch_window_seconds
        and row["native_amount_sol"] >= per_trade_threshold_sol
    ]
    early_signatures = {row["signature"] for row in early_buys}
    cvd_sol = buy_sol - sell_sol
    buy_usd = sum(_finite(row.get("volume_usd")) or 0.0 for row in buys)
    sell_usd = sum(_finite(row.get("volume_usd")) or 0.0 for row in sells)
    wallet_trigger = bool(qualifying_wallets)
    early_burst_trigger = len(early_signatures) >= burst_trade_count
    return {
        "status": "alert" if wallet_trigger or early_burst_trigger else "observed",
        "alert": wallet_trigger or early_burst_trigger,
        "alert_type": "暴力建仓观察" if wallet_trigger or early_burst_trigger else None,
        "wallet_threshold_triggered": wallet_trigger,
        "qualifying_wallets": qualifying_wallets,
        "rolling_window_seconds": rolling_seconds,
        "rolling_buy_transactions": len({row["signature"] for row in buys}),
        "rolling_independent_buyers": len({row["wallet_address"] for row in buys}),
        "rolling_buy_sol": round(buy_sol, 6),
        "rolling_sell_sol": round(sell_sol, 6),
        "rolling_cvd_sol": round(cvd_sol, 6),
        "rolling_buy_usd": round(buy_usd, 2),
        "rolling_sell_usd": round(sell_usd, 2),
        "early_large_buy_transactions": len(early_signatures),
        "early_large_buy_wallets": len({row["wallet_address"] for row in early_buys}),
        "early_burst_triggered": early_burst_trigger,
        "evidence_signatures": sorted({row["signature"] for row in buys + early_buys}),
        "wallet_history_required": False,
        "coverage": "decoded_swaps_only; unknown_or_undecoded_events_are_not_counted",
    }


def evaluate_liquidity_defense(
    price_snapshots: list[dict[str, Any]],
    reserve_snapshots: list[dict[str, Any]],
    *,
    lp_add_confirmed: bool = False,
    drawdown_threshold_pct: float = 20.0,
    reserve_increase_threshold_pct: float = 5.0,
    recovery_fraction: float = 0.5,
    window_seconds: int = 60,
) -> dict[str, Any]:
    """Require price recovery plus verified LP-add or both-sided reserve growth."""
    prices = sorted(
        [(t, p) for row in price_snapshots or []
         if isinstance(row, dict)
         and (t := _finite(row.get("timestamp"))) is not None
         and (p := _finite(row.get("price_usd"))) is not None and p > 0],
        key=lambda item: item[0],
    )
    reserves = sorted(
        [(t, a, b) for row in reserve_snapshots or []
         if isinstance(row, dict)
         and (t := _finite(row.get("timestamp"))) is not None
         and (a := _finite(row.get("token_reserve"))) is not None and a > 0
         and (b := _finite(row.get("quote_reserve"))) is not None and b > 0],
        key=lambda item: item[0],
    )
    if len(prices) < 3 or len(reserves) < 2:
        return {"status": "unknown", "alert": False, "reason": "insufficient_price_or_reserve_snapshots"}
    latest_ts, latest_price = prices[-1]
    window_prices = [(t, p) for t, p in prices if latest_ts - window_seconds <= t <= latest_ts]
    if len(window_prices) < 3:
        return {"status": "unknown", "alert": False, "reason": "insufficient_one_minute_price_history"}
    start_price = window_prices[0][1]
    trough = min(p for _, p in window_prices)
    drawdown_pct = (start_price - trough) / start_price * 100
    recovery_needed = start_price - (start_price - trough) * (1.0 - recovery_fraction)
    recovered = latest_price >= recovery_needed and latest_price > trough
    before = next((row for row in reversed(reserves) if row[0] <= latest_ts - 1), None)
    after = reserves[-1]
    reserve_growth = None
    both_reserves_up = False
    if before and after[0] > before[0]:
        token_growth = (after[1] / before[1] - 1.0) * 100
        quote_growth = (after[2] / before[2] - 1.0) * 100
        reserve_growth = {"token_pct": round(token_growth, 2), "quote_pct": round(quote_growth, 2)}
        both_reserves_up = token_growth >= reserve_increase_threshold_pct and quote_growth >= reserve_increase_threshold_pct
    dump_confirmed = drawdown_pct >= drawdown_threshold_pct
    reserve_or_lp_proof = bool(lp_add_confirmed or both_reserves_up)
    alert = dump_confirmed and recovered and reserve_or_lp_proof
    return {
        "status": "confirmed_possible_defense" if alert else "drawdown_without_confirmed_defense" if dump_confirmed else "no_trigger",
        "alert": alert,
        "alert_type": "强庄护盘观察" if alert else None,
        "drawdown_pct": round(drawdown_pct, 2),
        "recovered": recovered,
        "reserve_growth_pct": reserve_growth,
        "lp_add_confirmed": bool(lp_add_confirmed),
        "both_pool_reserves_increased": both_reserves_up,
        "reason": None if alert else "price_drop_or_recovery_or_independent_liquidity_evidence_not_confirmed",
        "identity_claim": "unverified; no market-maker identity inferred",
    }


def evaluate_emergency_exit(
    reserve_snapshots: list[dict[str, Any]],
    *,
    top_holder_sells: list[dict[str, Any]] | None = None,
    lp_removal_confirmed: bool = False,
    reserve_drop_threshold_pct: float = 30.0,
    window_seconds: int = 10,
    material_holder_sell_pct: float = 5.0,
) -> dict[str, Any]:
    """Detect fast reserve drawdown, confirmed LP removal, or material top-holder sells."""
    rows = sorted(
        [(t, v) for row in reserve_snapshots or []
         if isinstance(row, dict)
         and (t := _finite(row.get("timestamp"))) is not None
         and (v := _finite(row.get("native_reserve_sol"))) is not None and v > 0],
        key=lambda item: item[0],
    )
    drop_pct = None
    if len(rows) >= 2:
        latest_ts, latest_reserve = rows[-1]
        prior = next((row for row in reversed(rows[:-1]) if 0 < latest_ts - row[0] <= window_seconds), None)
        if prior:
            drop_pct = max(0.0, (prior[1] - latest_reserve) / prior[1] * 100.0)
    holder_evidence = []
    for row in top_holder_sells or []:
        if not isinstance(row, dict):
            continue
        sold_pct = _finite(row.get("sold_pct_of_holding"))
        if sold_pct is not None and sold_pct >= material_holder_sell_pct:
            holder_evidence.append({
                "wallet": str(row.get("wallet_address") or ""),
                "signature": str(row.get("signature") or row.get("tx_hash") or ""),
                "sold_pct_of_holding": round(sold_pct, 2),
                "native_amount_sol": _finite(row.get("native_amount_sol")),
            })
    reserve_trigger = drop_pct is not None and drop_pct >= reserve_drop_threshold_pct
    alert = reserve_trigger or bool(holder_evidence) or bool(lp_removal_confirmed)
    reasons = []
    if reserve_trigger:
        reasons.append(f"池子原生资产储备在{window_seconds}秒内下降{drop_pct:.1f}%")
    if holder_evidence:
        reasons.append(f"前十大持有人中{len(holder_evidence)}个地址出现达到阈值的实际卖出")
    if lp_removal_confirmed:
        reasons.append("已解码确认LP移除事件")
    return {
        "status": "emergency" if alert else "clear" if rows else "unknown",
        "alert": alert,
        "alert_type": "紧急逃顶" if alert else None,
        "reserve_drop_pct": round(drop_pct, 2) if drop_pct is not None else None,
        "top_holder_sell_evidence": holder_evidence,
        "lp_removal_confirmed": bool(lp_removal_confirmed),
        "reasons": reasons,
        "coverage": "only_verified_reserve_and_decoded_swap_or_lp_events",
    }
