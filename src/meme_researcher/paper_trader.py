from __future__ import annotations

import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from meme_researcher.identity import normalize_chain_address, token_identity


def attach_paper_trades_to_candidates(
    candidates: list[dict[str, Any]],
    records: list[dict[str, Any]],
) -> int:
    """Attach simulated positions only to the exact chain/token/pool candidate.

    Token-only legacy rows are attached only when both sides are unambiguous.
    A missing pool must never borrow a position from another pool for the mint.
    """
    def pool_of(value: dict[str, Any]) -> str:
        return str(
            value.get("pool_address") or value.get("pair_address")
            or value.get("pair") or ""
        ).strip()

    records_by_token: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in records or []:
        if not isinstance(record, dict) or not isinstance(record.get("paper_trade"), dict):
            continue
        identity = token_identity(record.get("chain"), record.get("token_address"))
        if identity[0] and identity[1]:
            records_by_token.setdefault(identity, []).append(record)

    candidates_by_token: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for candidate in candidates or []:
        if not isinstance(candidate, dict):
            continue
        identity = token_identity(candidate.get("chain"), candidate.get("token_address"))
        if identity[0] and identity[1]:
            candidates_by_token.setdefault(identity, []).append(candidate)

    attached = 0
    for identity, token_candidates in candidates_by_token.items():
        token_records = records_by_token.get(identity, [])
        for candidate in token_candidates:
            candidate_pool = pool_of(candidate)
            if candidate_pool:
                normalized = normalize_chain_address(identity[0], candidate_pool)
                match = next((
                    record for record in token_records
                    if pool_of(record)
                    and normalize_chain_address(identity[0], pool_of(record)) == normalized
                ), None)
            else:
                # A pool-less candidate may inherit a position only if exactly
                # one candidate and one paper-trade record exist for this mint.
                match = token_records[0] if len(token_candidates) == 1 and len(token_records) == 1 else None
            if match is not None:
                candidate["paper_trade"] = match["paper_trade"]
                attached += 1
    return attached


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _settings() -> dict[str, float]:
    def setting(name: str, default: float, minimum: float, maximum: float) -> float:
        value = _finite(os.getenv(name, str(default)))
        if value is None or not minimum <= value <= maximum:
            return default
        return value
    return {
        "capital_usd": setting("PAPER_TRADING_CAPITAL_USD", 100.0, 1.0, 100_000.0),
        "profit_target_usd": setting("PAPER_TRADING_PROFIT_TARGET_USD", 1000.0, 1.0, 10_000_000.0),
        "stop_loss_pct": setting("PAPER_TRADING_STOP_LOSS_PCT", 20.0, 1.0, 90.0),
        "fee_bps": setting("PAPER_TRADING_FEE_BPS", 100.0, 0.0, 1000.0),
        "slippage_bps": setting("PAPER_TRADING_SLIPPAGE_BPS", 200.0, 0.0, 2000.0),
        "partial_take_profit_multiple": setting("PAPER_TRADING_PARTIAL_TP_MULTIPLE", 2.0, 1.1, 20.0),
        "partial_take_profit_fraction": setting("PAPER_TRADING_PARTIAL_TP_FRACTION", 25.0, 5.0, 90.0),
        "trailing_stop_pct": setting("PAPER_TRADING_TRAILING_STOP_PCT", 20.0, 5.0, 80.0),
        "max_hold_hours": setting("PAPER_TRADING_MAX_HOLD_HOURS", 6.0, 0.25, 168.0),
    }


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def _save(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _elapsed_seconds(start: Any, end: Any) -> float | None:
    try:
        left = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
        right = datetime.fromisoformat(str(end).replace("Z", "+00:00"))
        if left.tzinfo is None:
            left = left.replace(tzinfo=timezone.utc)
        if right.tzinfo is None:
            right = right.replace(tzinfo=timezone.utc)
        return max(0.0, (right - left).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def _strict_ready(candidate: dict[str, Any]) -> bool:
    gate = candidate.get("wallet_quality_gate")
    flow = candidate.get("wallet_flow")
    quality = flow.get("flow_quality") if isinstance(flow, dict) else None
    behavior = flow.get("wallet_behavior") if isinstance(flow, dict) else None
    return bool(
        candidate.get("buyer_decision") == "BUY_READY"
        and candidate.get("trade_action") == "可考虑买入"
        and candidate.get("gem_grade") == "STRONG_WATCH"
        and candidate.get("security_checked") is True
        and candidate.get("security_complete") is True
        and candidate.get("security_fresh") is True
        and isinstance(gate, dict) and gate.get("passed") is True
        and gate.get("evidence_complete") is True
        and gate.get("creator_wallet_known") is True
        and isinstance(quality, dict) and quality.get("evidence_complete") is True
        and isinstance(behavior, dict)
    )


def _make_plan(candidate: dict[str, Any], settings: dict[str, float], timestamp: str) -> dict[str, Any] | None:
    entry = _finite(candidate.get("price_usd"))
    liquidity = _finite(candidate.get("liquidity_usd"))
    if entry is None or entry <= 0 or liquidity is None or liquidity <= 0:
        return None
    capital = settings["capital_usd"]
    profit = settings["profit_target_usd"]
    fee = settings["fee_bps"] / 10_000
    slip = settings["slippage_bps"] / 10_000
    stop_fraction = settings["stop_loss_pct"] / 100
    if fee >= 1 or slip >= 1:
        return None
    # Simulated entry pays an estimated fee and suffers adverse slippage.
    token_quantity = capital * (1 - fee) / (entry * (1 + slip))
    net_exit_factor = (1 - slip) * (1 - fee)
    if token_quantity <= 0 or net_exit_factor <= 0:
        return None
    target_equity = capital + profit
    target_price = target_equity / (token_quantity * net_exit_factor)
    stop_equity = capital * (1 - stop_fraction)
    stop_price = stop_equity / (token_quantity * net_exit_factor)
    return {
        "status": "OPEN",
        "opened_at": timestamp,
        "entry_price_usd": entry,
        "capital_usd": capital,
        "profit_target_usd": profit,
        "target_equity_usd": target_equity,
        "target_price_usd": target_price,
        "stop_loss_pct": settings["stop_loss_pct"],
        "max_planned_loss_usd": capital * stop_fraction,
        "stop_price_usd": stop_price,
        "estimated_fee_bps_each_side": settings["fee_bps"],
        "estimated_slippage_bps_each_side": settings["slippage_bps"],
        "token_quantity_estimate": token_quantity,
        "remaining_token_quantity": token_quantity,
        "partial_take_profit_done": False,
        "partial_realized_proceeds_usd": 0.0,
        "high_watermark_price_usd": entry,
        "trailing_stop_price_usd": None,
        "trailing_stop_pct": settings["trailing_stop_pct"],
        "max_hold_hours": settings["max_hold_hours"],
        "trade_id": str(candidate.get("chain")) + ":" + str(candidate.get("token_address")) + ":" + str(candidate.get("pair_address") or candidate.get("pair") or "pool_unknown") + ":" + timestamp,
        "pool_address": candidate.get("pair_address") or candidate.get("pair"),
        "partial_take_profit_multiple": settings["partial_take_profit_multiple"],
        "partial_take_profit_fraction": settings["partial_take_profit_fraction"],
        "max_unrealized_pnl_usd": None,
        "min_unrealized_pnl_usd": None,
        "last_price_checked_at": timestamp,
        "current_price_usd": entry,
        "current_net_equity_usd": capital * (1 - fee) * (1 - fee) / (1 + slip) * (1 - slip),
        "unrealized_pnl_usd": None,
        "closed_at": None,
        "exit_price_usd": None,
        "realized_pnl_usd": None,
        "exit_reason": None,
        "closed_this_run": False,
        "assumption": "模拟成交；按配置估算双边手续费和滑点，不代表真实成交或收益",
    }


def apply_paper_trades(
    path: Path,
    candidates: list[dict[str, Any]],
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Maintain a virtual $100 position ledger; never submits an on-chain order."""
    timestamp = observed_at or datetime.now(timezone.utc).isoformat()
    settings = _settings()
    state = _load(path)
    rows = state.get("recommendations")
    if not isinstance(rows, list):
        rows = []
    candidates_by_token: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for candidate in candidates or []:
        if not isinstance(candidate, dict) or not candidate.get("chain") or not candidate.get("token_address"):
            continue
        identity = token_identity(candidate.get("chain"), candidate.get("token_address"))
        candidates_by_token.setdefault(identity, []).append(candidate)

    def _pool_address(value: dict[str, Any]) -> str:
        return str(value.get("pair_address") or value.get("pair") or value.get("pool_address") or "").strip()

    def _candidate_for_row(row: dict[str, Any], identity: tuple[str, str]) -> dict[str, Any] | None:
        matches = candidates_by_token.get(identity, [])
        if not matches:
            return None
        stored_pool = _pool_address(row)
        if stored_pool:
            normalized = normalize_chain_address(identity[0], stored_pool)
            return next(
                (item for item in matches
                 if _pool_address(item)
                 and normalize_chain_address(identity[0], _pool_address(item)) == normalized),
                None,
            )
        # Legacy tracker rows without a pool can be matched only when the
        # current scan has exactly one candidate for that token. Never guess
        # between multiple pools for the same mint.
        return matches[0] if len(matches) == 1 else None

    events: list[dict[str, Any]] = []
    opened = closed = active = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        identity = token_identity(row.get("chain"), row.get("token_address"))
        trade = row.get("paper_trade")
        candidate = _candidate_for_row(row, identity)
        if not isinstance(trade, dict):
            trade = None
        if trade is None and candidate and _strict_ready(candidate):
            trade = _make_plan(candidate, settings, timestamp)
            if trade is not None:
                row["paper_trade"] = trade
                if _pool_address(candidate):
                    row["pool_address"] = _pool_address(candidate)
                events.append({
                    "event": "OPEN",
                    "chain": row.get("chain"),
                    "token_symbol": row.get("token_symbol"),
                    "token_address": row.get("token_address"),
                    "paper_trade": dict(trade),
                })
                opened += 1
        if not isinstance(trade, dict) or trade.get("status") not in {"OPEN", "RISK_EXIT_PENDING"}:
            continue
        trade["closed_this_run"] = False
        candidate_price = _finite(candidate.get("price_usd")) if isinstance(candidate, dict) else None
        # A token-level fallback quote is unsafe once a position is bound to a
        # specific pool: another pool for the same mint may have a very different
        # price/liquidity. Require an exact pool match for pool-scoped positions.
        stored_pool = _pool_address(row) or _pool_address(trade)
        allow_legacy_row_quote = not stored_pool
        price = candidate_price if candidate_price is not None and candidate_price > 0 else (
            _finite(row.get("current_price_usd"))
            if allow_legacy_row_quote and row.get("price_checked_this_run") is True else None
        )
        if price is not None and price > 0:
            trade["current_price_usd"] = price
            fee = float(trade.get("estimated_fee_bps_each_side") or 0) / 10_000
            slip = float(trade.get("estimated_slippage_bps_each_side") or 0) / 10_000
            qty = _finite(trade.get("remaining_token_quantity")) or _finite(trade.get("token_quantity_estimate")) or 0
            equity = qty * price * (1 - slip) * (1 - fee) + float(trade.get("partial_realized_proceeds_usd") or 0)
            trade["current_net_equity_usd"] = round(equity, 4)
            trade["unrealized_pnl_usd"] = round(equity - float(trade["capital_usd"]), 4)
            current_pnl = trade["unrealized_pnl_usd"]
            prior_max_pnl = _finite(trade.get("max_unrealized_pnl_usd"))
            prior_min_pnl = _finite(trade.get("min_unrealized_pnl_usd"))
            trade["max_unrealized_pnl_usd"] = max(current_pnl, prior_max_pnl) if prior_max_pnl is not None else current_pnl
            trade["min_unrealized_pnl_usd"] = min(current_pnl, prior_min_pnl) if prior_min_pnl is not None else current_pnl
            trade["last_price_checked_at"] = timestamp
            peak = max(_finite(trade.get("high_watermark_price_usd")) or price, price)
            trade["high_watermark_price_usd"] = peak
            trailing = peak * (1 - float(trade.get("trailing_stop_pct") or settings["trailing_stop_pct"]) / 100)
            trade["trailing_stop_price_usd"] = trailing
            if not trade.get("partial_take_profit_done") and price >= float(trade["entry_price_usd"]) * float(trade.get("partial_take_profit_multiple") or settings["partial_take_profit_multiple"]):
                fraction = float(trade.get("partial_take_profit_fraction") or settings["partial_take_profit_fraction"]) / 100
                sell_qty = qty * fraction
                proceeds = sell_qty * price * (1 - slip) * (1 - fee)
                trade["partial_realized_proceeds_usd"] = round(float(trade.get("partial_realized_proceeds_usd") or 0) + proceeds, 8)
                trade["remaining_token_quantity"] = max(0.0, qty - sell_qty)
                trade["partial_take_profit_done"] = True
                trade["partial_take_profit_price_usd"] = price
                net_exit_factor = (1 - slip) * (1 - fee)
                remaining_qty = _finite(trade.get("remaining_token_quantity")) or 0
                if remaining_qty > 0 and net_exit_factor > 0:
                    trade["target_price_usd"] = max(
                        0.0,
                        (float(trade["target_equity_usd"]) - float(trade["partial_realized_proceeds_usd"]))
                        / (remaining_qty * net_exit_factor),
                    )
                events.append({"event": "PARTIAL_TAKE_PROFIT", "chain": row.get("chain"),
                               "token_symbol": row.get("token_symbol"), "token_address": row.get("token_address"),
                               "sold_fraction_pct": float(trade.get("partial_take_profit_fraction") or settings["partial_take_profit_fraction"]),
                               "proceeds_usd": round(proceeds, 4), "paper_trade": dict(trade)})
        # A pending risk exit is durable: Telegram acknowledgement or a later
        # clean scan must not silently cancel it before a fresh executable quote.
        risk_reason = (
            str(trade.get("risk_exit_reason") or trade.get("exit_reason") or "此前已触发风险退出")
            if trade.get("status") == "RISK_EXIT_PENDING" else None
        )
        if risk_reason is None and row.get("recommendation_revoked") is True:
            risk_reason = "系统已撤销该币推荐"
        elif risk_reason is None and (row.get("creator_sell_this_run") is True or row.get("creator_sell_detected") is True):
            risk_reason = "创建者/部署者出现卖出"
        elif risk_reason is None and (row.get("top_holder_exit_this_run") is True or row.get("whale_exit_alert_this_run") is True):
            risk_reason = "大户/前十大持仓出现集中退出"
        elif risk_reason is None and row.get("liquidity_alert_this_run") is True:
            risk_reason = "短时间流动性骤降"
        elif risk_reason is None and (row.get("security_alert_pending") is True or row.get("security_alert_this_run") is True):
            risk_reason = "合约/安全风险警报"
        elif risk_reason is None and row.get("status") == "疑似跑路/严重崩盘":
            risk_reason = "价格严重崩盘/疑似跑路"
        if risk_reason and (price is None or price <= 0):
            trade["status"] = "RISK_EXIT_PENDING"
            trade["risk_exit_reason"] = risk_reason
            trade["exit_reason"] = risk_reason + "；当前无有效价格，模拟退出待定"
            trade["closed_this_run"] = True
            events.append({"event": "RISK_EXIT_PENDING", "chain": row.get("chain"),
                           "token_symbol": row.get("token_symbol"), "token_address": row.get("token_address"),
                           "paper_trade": dict(trade)})
            continue
        target = _finite(trade.get("target_price_usd"))
        stop = _finite(trade.get("stop_price_usd"))
        exit_reason = risk_reason
        if not exit_reason and price is not None and target is not None and price >= target:
            exit_reason = "达到目标利润"
        trailing_stop = _finite(trade.get("trailing_stop_price_usd"))
        if not exit_reason and price is not None and trailing_stop is not None and price <= trailing_stop:
            exit_reason = "触发盈利保护移动止损"
        if not exit_reason and price is not None and stop is not None and price <= stop:
            exit_reason = "触发最大亏损止损"
        if not exit_reason and price is not None:
            try:
                opened_at = datetime.fromisoformat(str(trade.get("opened_at")).replace("Z", "+00:00"))
                now_at = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
                if opened_at.tzinfo is None:
                    opened_at = opened_at.replace(tzinfo=timezone.utc)
                if now_at.tzinfo is None:
                    now_at = now_at.replace(tzinfo=timezone.utc)
                if (now_at - opened_at).total_seconds() >= float(trade.get("max_hold_hours") or settings["max_hold_hours"]) * 3600:
                    exit_reason = "达到模拟最大持仓时限"
            except (TypeError, ValueError, OverflowError):
                pass
        if exit_reason and price is not None and price > 0:
            fee = float(trade.get("estimated_fee_bps_each_side") or 0) / 10_000
            slip = float(trade.get("estimated_slippage_bps_each_side") or 0) / 10_000
            qty = _finite(trade.get("token_quantity_estimate")) or 0
            remaining_qty = _finite(trade.get("remaining_token_quantity")) or qty
            proceeds = remaining_qty * price * (1 - slip) * (1 - fee) + float(trade.get("partial_realized_proceeds_usd") or 0)
            pnl = proceeds - float(trade.get("capital_usd") or 0)
            trade.update({
                "status": "CLOSED",
                "closed_at": timestamp,
                "exit_price_usd": price,
                "realized_pnl_usd": round(pnl, 4),
                "exit_reason": exit_reason,
                "risk_exit_reason": trade.get("risk_exit_reason"),
                "closed_this_run": True,
                "current_net_equity_usd": round(proceeds, 4),
                "total_net_proceeds_usd": round(proceeds, 4),
                "unrealized_pnl_usd": None,
                "holding_seconds": _elapsed_seconds(trade.get("opened_at"), timestamp),
            })
            closed += 1
            events.append({"event": "CLOSED", "chain": row.get("chain"),
                           "token_symbol": row.get("token_symbol"), "token_address": row.get("token_address"),
                           "paper_trade": dict(trade)})
        else:
            active += 1

    state["updated_at"] = timestamp
    state["recommendations"] = rows
    _save(path, state)
    return {
        "mode": "SIMULATION_ONLY",
        "opened_count": opened,
        "closed_count": closed,
        "active_count": active,
        "events": events,
        "records": rows,
        "settings": settings,
        "note": "全部为虚拟交易，不会连接钱包或发送链上买卖交易。",
    }
