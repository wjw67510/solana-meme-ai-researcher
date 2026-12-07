from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from meme_researcher.identity import token_identity


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def load_recommendation_targets(path: Path, limit: int = 20) -> list[dict[str, Any]]:
    """Return most recently checked recommendation identities for bounded price refresh."""
    state = _load(path)
    rows = state.get("recommendations")
    if not isinstance(rows, list):
        return []
    valid = [
        row for row in rows
        if isinstance(row, dict) and row.get("chain") and row.get("token_address")
    ]
    def _epoch(value: Any) -> float:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            return 0.0

    # Always check the newest never-rechecked recommendation first. Once attempted,
    # rotate older attempts fairly so an unavailable pool cannot monopolize the queue.
    valid.sort(key=lambda row: (
        0 if not row.get("last_attempt_at") else 1,
        -_epoch(row.get("recommended_at")) if not row.get("last_attempt_at") else _epoch(row.get("last_attempt_at")),
    ))
    return valid[:max(0, min(int(limit), 50))]


def update_recommendation_tracker(
    path: Path,
    current_rows: list[dict[str, Any]],
    new_recommendations: list[dict[str, Any]],
    observed_at: str | None = None,
    attempted_identities: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Recheck prior recommendations before registering this scan's new recommendations.

    Multiples are anchored to the first recommendation-time price. Missing observations
    remain unknown; a missing pool response is never treated as zero liquidity or a rug.
    """
    timestamp = observed_at or datetime.now(timezone.utc).isoformat()
    state = _load(path)
    records = state.get("recommendations")
    if not isinstance(records, list):
        records = []

    market: dict[str, dict[str, Any]] = {}
    for row in current_rows or []:
        if not isinstance(row, dict):
            continue
        chain, address = row.get("chain"), row.get("token_address")
        if chain and address:
            market[token_identity(chain, address)] = row

    checked = 0
    attempted = set(attempted_identities or [])
    output: list[dict[str, Any]] = []
    for original in records:
        if not isinstance(original, dict):
            continue
        item = dict(original)
        item["checked_this_run"] = False
        identity = token_identity(item.get("chain"), item.get("token_address"))
        row = market.get(identity)
        item["attempted_this_run"] = row is not None or identity in attempted
        if item["attempted_this_run"]:
            item["last_attempt_at"] = timestamp
        if row is not None:
            price = _finite(row.get("price_usd"))
            liquidity = _finite(row.get("liquidity_usd"))
            if price is not None and price > 0:
                item["current_price_usd"] = price
                previous_peak = _finite(item.get("peak_price_usd"))
                previous_trough = _finite(item.get("trough_price_usd"))
                item["peak_price_usd"] = max(price, previous_peak) if previous_peak and previous_peak > 0 else price
                item["trough_price_usd"] = min(price, previous_trough) if previous_trough and previous_trough > 0 else price
                entry = _finite(item.get("entry_price_usd"))
                peak = _finite(item.get("peak_price_usd"))
                if entry is not None and entry > 0:
                    item["current_multiple"] = round(price / entry, 6)
                    item["max_multiple"] = round(peak / entry, 6) if peak else None
                    item["return_pct"] = round((price / entry - 1) * 100, 2)
                else:
                    item["current_multiple"] = None
                    item["max_multiple"] = None
                    item["return_pct"] = None
                item["max_drawdown_pct"] = (
                    round((price / peak - 1) * 100, 2) if peak and peak > 0 else None
                )
            if liquidity is not None and liquidity >= 0:
                item["current_liquidity_usd"] = liquidity
                baseline_liquidity = _finite(item.get("entry_liquidity_usd"))
                if baseline_liquidity is not None and baseline_liquidity > 0:
                    item["liquidity_change_pct"] = round((liquidity / baseline_liquidity - 1) * 100, 2)
                else:
                    item["liquidity_change_pct"] = None
            item["last_checked_at"] = timestamp
            item["checked_this_run"] = price is not None or liquidity is not None
            if item["checked_this_run"]:
                checked += 1
            ret = _finite(item.get("return_pct"))
            drawdown = _finite(item.get("max_drawdown_pct"))
            liquidity_change = _finite(item.get("liquidity_change_pct"))
            liquidity_now = _finite(item.get("current_liquidity_usd"))
            baseline_liquidity = _finite(item.get("entry_liquidity_usd"))
            drained = (
                liquidity_now is not None and baseline_liquidity is not None
                and baseline_liquidity > 0 and liquidity_now <= baseline_liquidity * 0.10
            )
            if drained or (ret is not None and ret <= -90) or (drawdown is not None and drawdown <= -90):
                item["status"] = "疑似跑路/严重崩盘"
            elif (ret is not None and ret <= -50) or (drawdown is not None and drawdown <= -60) or (liquidity_change is not None and liquidity_change <= -70):
                item["status"] = "严重回撤/风险升高"
            elif ret is not None and ret > 0:
                item["status"] = "上涨"
            elif ret is not None and ret < 0:
                item["status"] = "下跌"
            elif ret == 0:
                item["status"] = "持平"
            else:
                item["status"] = "数据不足"
        else:
            item["status"] = "本轮未取得数据"
        output.append(item)

    existing = {
        token_identity(item.get("chain"), item.get("token_address"))
        for item in output
    }
    newly_tracked = 0
    for candidate in new_recommendations or []:
        if not isinstance(candidate, dict):
            continue
        chain, address = candidate.get("chain"), candidate.get("token_address")
        if not chain or not address:
            continue
        identity = token_identity(chain, address)
        if identity in existing:
            continue
        price = _finite(candidate.get("price_usd"))
        liquidity = _finite(candidate.get("liquidity_usd"))
        output.append({
            "chain": str(chain).lower(),
            "token_address": str(address),
            "token_symbol": candidate.get("token_symbol"),
            "token_name": candidate.get("token_name"),
            "recommended_at": timestamp,
            "entry_price_usd": price if price is not None and price > 0 else None,
            "entry_liquidity_usd": liquidity if liquidity is not None and liquidity >= 0 else None,
            "current_price_usd": price if price is not None and price > 0 else None,
            "current_liquidity_usd": liquidity if liquidity is not None and liquidity >= 0 else None,
            "peak_price_usd": price if price is not None and price > 0 else None,
            "trough_price_usd": price if price is not None and price > 0 else None,
            "current_multiple": 1.0 if price is not None and price > 0 else None,
            "max_multiple": 1.0 if price is not None and price > 0 else None,
            "return_pct": 0.0 if price is not None and price > 0 else None,
            "max_drawdown_pct": 0.0 if price is not None and price > 0 else None,
            "liquidity_change_pct": 0.0 if liquidity is not None and liquidity > 0 else None,
            "status": "刚推荐/等待下轮回验",
            "checked_this_run": False,
            "attempted_this_run": False,
            "last_checked_at": None,
            "last_attempt_at": None,
        })
        existing.add(identity)
        newly_tracked += 1

    # Retain a bounded history while keeping newest recommendations.
    output = output[-500:]
    state = {"schema_version": 1, "updated_at": timestamp, "recommendations": output}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    records_for_report = []
    for item in reversed(output):
        entry = _finite(item.get("entry_price_usd"))
        current = _finite(item.get("current_price_usd"))
        peak = _finite(item.get("max_multiple"))
        records_for_report.append({
            **item,
            "entry_price_usd": round(entry, 12) if entry is not None else None,
            "current_price_usd": round(current, 12) if current is not None else None,
            "max_multiple": round(peak, 4) if peak is not None else None,
        })
    return {
        "active_count": len(output),
        "checked_count": checked,
        "newly_tracked_count": newly_tracked,
        "records": records_for_report,
        "note": "每轮先回验既有推荐，再登记本轮新推荐；倍数以推荐时首个有效价格为基准。缺失行情不视为归零，疑似跑路仅为风险预警。",
    }
