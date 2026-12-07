from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import math

from meme_researcher.identity import token_identity


def _aware_timestamp(value: Any, now: datetime | None = None) -> float | None:
    """Parse an ISO timestamp only when timezone-aware, finite, positive and not future-dated."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        timestamp = parsed.timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    if not math.isfinite(timestamp) or timestamp <= 0:
        return None
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return None
    if timestamp > reference.timestamp() + 300:
        return None
    return timestamp


def append_snapshot(path: Path, report: dict[str, Any]) -> None:
    """Append one timestamped observation. Never rewrites or fabricates prior data."""
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "generated_at": report.get("generated_at"),
        "results": [
            {
                "chain": item.get("chain", "solana"),
                "token_address": item.get("token_address"),
                "creator_address": item.get("creator_address"),
                "launchpad": item.get("launchpad"),
                "price_usd": item.get("price_usd"),
                "research_score": item.get("research_score"),
                "liquidity_usd": item.get("liquidity_usd"),
                "price_change_1h_pct": item.get("price_change_1h_pct"),
                "buys_1h": item.get("buys_1h"),
                "sells_1h": item.get("sells_1h"),
                "gem_grade": item.get("gem_grade"),
                "decision": item.get("decision"),
                "wallet_risk_level": (item.get("wallet_risk") or {}).get("level"),
            }
            for item in report.get("results", [])
            if item.get("token_address") and (_positive(item.get("price_usd")) or _positive(item.get("liquidity_usd")))
        ],
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_liquidity_observations(
    path: Path,
    chain: str,
    token_address: str,
    limit: int = 20,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Read only persisted, timestamped liquidity snapshots for this chain/token."""

    if not path.exists() or not chain or not token_address or limit <= 0:
        return []
    observations: list[dict[str, Any]] = []
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return []
    reference_timestamp = reference.timestamp()
    target = token_identity(chain, token_address)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            snapshot = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(snapshot, dict):
            continue
        generated_at = snapshot.get("generated_at")
        timestamp = _aware_timestamp(generated_at, now=reference)
        if timestamp is None or timestamp > reference_timestamp:
            continue
        for item in snapshot.get("results", []):
            if not isinstance(item, dict):
                continue
            identity = token_identity(item.get("chain") or "solana", item.get("token_address"))
            if identity != target:
                continue
            raw_liquidity = item.get("liquidity_usd")
            if isinstance(raw_liquidity, bool) or raw_liquidity in (None, ""):
                continue
            try:
                liquidity = float(raw_liquidity)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(liquidity) or liquidity < 0:
                continue
            observations.append({
                "timestamp": timestamp,
                "liquidity_usd": round(liquidity, 2),
            })
    observations.sort(key=lambda row: row["timestamp"])
    # Collapse repeated timestamps; latest row wins without inventing an observation.
    deduplicated: dict[float, dict[str, Any]] = {}
    for observation in observations:
        deduplicated[observation["timestamp"]] = observation
    return list(deduplicated.values())[-limit:]



def load_price_observations(
    path: Path,
    chain: str,
    token_address: str,
    limit: int = 20,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Read only persisted, timestamped positive-price snapshots for this token."""

    if not path.exists() or not chain or not token_address or limit <= 0:
        return []
    observations: list[dict[str, Any]] = []
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return []
    reference_timestamp = reference.timestamp()
    target = token_identity(chain, token_address)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            snapshot = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(snapshot, dict):
            continue
        generated_at = snapshot.get("generated_at")
        timestamp = _aware_timestamp(generated_at, now=reference)
        if timestamp is None or timestamp > reference_timestamp:
            continue
        for item in snapshot.get("results", []):
            if not isinstance(item, dict):
                continue
            identity = token_identity(item.get("chain") or "solana", item.get("token_address"))
            if identity != target:
                continue
            raw_price = item.get("price_usd")
            if isinstance(raw_price, bool) or raw_price in (None, ""):
                continue
            try:
                price = float(raw_price)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(price) or price <= 0:
                continue
            observations.append({"timestamp": timestamp, "price_usd": price})
    observations.sort(key=lambda row: row["timestamp"])
    deduplicated: dict[float, dict[str, Any]] = {}
    for observation in observations:
        deduplicated[observation["timestamp"]] = observation
    return list(deduplicated.values())[-limit:]

def _positive(value: Any) -> bool:
    if isinstance(value, bool) or value in (None, ""):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0



def compare_candidate_rechecks(
    path: Path,
    current_results: list[dict[str, Any]],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compare current candidates with their latest prior persisted observation."""
    previous_by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return {"checked_count": 0, "first_observation_count": 0, "risk_escalation_count": 0,
                "risk_escalations": [], "observations": [],
                "note": "参考时间无效，拒绝使用历史基线"}
    reference_timestamp = reference.timestamp()
    if path.exists():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                snapshot = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(snapshot, dict):
                continue
            snapshot_timestamp = _aware_timestamp(snapshot.get("generated_at"), now=reference)
            if snapshot_timestamp is None or snapshot_timestamp > reference_timestamp:
                continue
            for item in snapshot.get("results", []):
                if not isinstance(item, dict) or not item.get("token_address"):
                    continue
                key = (
                    str(item.get("chain") or "solana").lower(),
                    token_identity(item.get("chain") or "solana", item.get("token_address"))[1],
                )
                prior = previous_by_identity.get(key)
                if prior is None or snapshot_timestamp >= prior["_snapshot_timestamp"]:
                    previous_by_identity[key] = {**item, "_snapshot_timestamp": snapshot_timestamp}

    checked: list[dict[str, Any]] = []
    for item in current_results:
        chain = str(item.get("chain") or "solana").lower()
        address = str(item.get("token_address") or "").strip()
        if not address:
            continue
        previous = previous_by_identity.get(token_identity(chain, address))
        if not previous:
            checked.append({
                "chain": chain, "token_address": address,
                "status": "FIRST_OBSERVATION", "signals": [],
                "note": "首次记录，没有历史基线",
            })
            continue

        signals: list[str] = []
        old_liq = _finite_number(previous.get("liquidity_usd"))
        new_liq = _finite_number(item.get("liquidity_usd"))
        liquidity_delta_pct = None
        if old_liq is not None and old_liq > 0 and new_liq is not None:
            liquidity_delta_pct = round((new_liq / old_liq - 1) * 100, 2)
            if liquidity_delta_pct <= -30:
                signals.append("流动性较上次观察下降至少30%")

        old_buys = _finite_number(previous.get("buys_1h"))
        old_sells = _finite_number(previous.get("sells_1h"))
        new_buys = _finite_number(item.get("buys_1h"))
        new_sells = _finite_number(item.get("sells_1h"))
        buy_pressure_delta_pct = None
        if all(value is not None for value in (old_buys, old_sells, new_buys, new_sells)):
            old_ratio = old_buys / max(old_sells, 1)
            new_ratio = new_buys / max(new_sells, 1)
            if old_ratio > 0:
                buy_pressure_delta_pct = round((new_ratio / old_ratio - 1) * 100, 2)
                if old_ratio >= 1 and new_ratio < 1:
                    signals.append("买卖笔数关系由买方占优转为卖方占优")
                elif old_ratio >= 1 and buy_pressure_delta_pct <= -50:
                    signals.append("买卖笔数比较上次观察下降至少50%")

        old_risk = str(previous.get("wallet_risk_level") or "").upper()
        new_risk = str((item.get("wallet_risk") or {}).get("level") or "").upper()
        if new_risk == "HIGH" and old_risk != "HIGH":
            signals.append("钱包卖压风险升至HIGH")

        status = "RISK_ESCALATION" if signals else "STABLE_OR_INSUFFICIENT_CHANGE"
        checked.append({
            "chain": chain, "token_address": address,
            "status": status, "signals": signals,
            "liquidity_delta_pct": liquidity_delta_pct,
            "buy_pressure_delta_pct": buy_pressure_delta_pct,
            "previous_wallet_risk": old_risk or None,
            "current_wallet_risk": new_risk or None,
            "note": "仅比较相邻采集快照；缺失字段不推断为零，变化不等于未来走势",
        })

    escalated = [row for row in checked if row["status"] == "RISK_ESCALATION"]
    return {
        "checked_count": len(checked),
        "first_observation_count": sum(row["status"] == "FIRST_OBSERVATION" for row in checked),
        "risk_escalation_count": len(escalated),
        "risk_escalations": escalated,
        "observations": checked,
        "note": "只比较同链同合约的上次已保存快照；没有基线或字段缺失时不制造风险结论",
    }


def _finite_number(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def review_history(path: Path, now: datetime | None = None) -> dict[str, Any]:
    """Compare only adjacent snapshots: earlier score vs later observed price."""
    if not path.exists():
        return {"sample_count": 0, "average_forward_return_pct": None, "positive_rate_pct": None, "note": "尚无历史快照"}
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return {"sample_count": 0, "average_forward_return_pct": None,
                "positive_rate_pct": None, "note": "参考时间无效，拒绝计算历史表现"}
    reference_timestamp = reference.timestamp()
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        timestamp = _aware_timestamp(row.get("generated_at"), now=reference)
        if timestamp is None or timestamp > reference_timestamp:
            continue
        rows.append((timestamp, row))
    rows.sort(key=lambda entry: entry[0])
    returns: list[float] = []
    for (previous_timestamp, previous), (current_timestamp, current) in zip(rows, rows[1:]):
        if current_timestamp <= previous_timestamp:
            continue
        current_prices = {
            token_identity(item.get("chain") or "solana", item.get("token_address")): float(item["price_usd"])
            for item in current.get("results", [])
            if item.get("token_address") and _positive(item.get("price_usd"))
        }
        for item in previous.get("results", []):
            identity = token_identity(item.get("chain") or "solana", item.get("token_address"))
            old_price = item.get("price_usd")
            if identity in current_prices and _positive(old_price):
                returns.append((current_prices[identity] / float(old_price) - 1.0) * 100.0)
    if not returns:
        return {"sample_count": 0, "average_forward_return_pct": None, "positive_rate_pct": None, "note": "连续快照尚未匹配到相同代币；继续积累数据"}
    return {
        "sample_count": len(returns),
        "average_forward_return_pct": round(sum(returns) / len(returns), 4),
        "positive_rate_pct": round(sum(1 for value in returns if value > 0) / len(returns) * 100, 2),
        "note": "仅为相邻采集时点的观察结果，不代表可交易收益；样本可能存在幸存者偏差",
    }
