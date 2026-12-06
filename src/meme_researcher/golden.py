from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any

from meme_researcher.identity import normalize_chain_address

FORWARD_HORIZONS = (1, 6, 24)


def _num(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    except (TypeError, ValueError):
        return None


def _dt(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def _forward_summary(cohort: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for hours in FORWARD_HORIZONS:
        key = f"{hours}h"
        rows = [
            token["forward_checkpoints"][key]
            for token in cohort
            if isinstance(token.get("forward_checkpoints"), dict)
            and isinstance(token["forward_checkpoints"].get(key), dict)
        ]
        returns = [float(row["return_pct"]) for row in rows]
        summary[key] = {
            "sample_count": len(returns),
            "average_return_pct": round(sum(returns) / len(returns), 2) if returns else None,
            "median_return_pct": round(median(returns), 2) if returns else None,
            "positive_rate_pct": round(sum(value > 0 for value in returns) / len(returns) * 100, 1) if returns else None,
            "note": "首次观测后达到该时长时记录的首个后续快照；包含下跌样本，不代表可成交收益。" if returns else "尚无达到该观察时长的完整样本。",
        }
    return summary


def update_golden_tracker(
    path: Path,
    results: list[dict[str, Any]],
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Track every observed token and first-at-or-after 1h/6h/24h outcomes without look-ahead."""
    now = _dt(generated_at)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        data = {}
    tokens = data.get("tokens", {}) if isinstance(data, dict) else {}
    if not isinstance(tokens, dict):
        tokens = {}

    new_count = 0
    for item in results:
        chain = str(item.get("chain") or "").lower()
        address = str(item.get("token_address") or "").strip()
        if chain not in ("solana", "bsc", "base", "ethereum") or not address:
            continue

        metric = _num(item.get("market_cap_usd"))
        metric_name = "market_cap"
        if metric is None:
            metric = _num(item.get("fdv_usd"))
            metric_name = "fdv_proxy"
        if metric is None:
            continue

        key = f"{chain}:{normalize_chain_address(chain, address)}"
        row = tokens.get(key)
        if row is None:
            row = {
                "chain": chain,
                "address": address,
                "symbol": item.get("token_symbol", "N/A"),
                "name": item.get("token_name", "Unknown"),
                "first_seen_at": now.isoformat(),
                "initial_market_cap_usd": metric,
                "peak_market_cap_usd": metric,
                "peak_at": now.isoformat(),
                "metric": metric_name,
                "observations": 0,
                "forward_checkpoints": {},
            }
            tokens[key] = row
            new_count += 1

        # Never mix market-cap observations with FDV proxies for the same token.
        if row.get("metric") != metric_name:
            continue

        initial = float(row["initial_market_cap_usd"])
        peak = float(row.get("peak_market_cap_usd") or initial)
        if metric > peak:
            peak = metric
            row["peak_at"] = now.isoformat()

        first_seen = _dt(row.get("first_seen_at"))
        elapsed_hours = max(0.0, (now - first_seen).total_seconds() / 3600)
        checkpoints = row.setdefault("forward_checkpoints", {})
        for horizon in FORWARD_HORIZONS:
            checkpoint_key = f"{horizon}h"
            if elapsed_hours >= horizon and checkpoint_key not in checkpoints:
                checkpoints[checkpoint_key] = {
                    "observed_at": now.isoformat(),
                    "elapsed_hours": round(elapsed_hours, 2),
                    "multiple": round(metric / initial, 4),
                    "return_pct": round((metric / initial - 1) * 100, 2),
                    "metric": metric_name,
                }

        row.update({
            "current_market_cap_usd": metric,
            "last_seen_at": now.isoformat(),
            "observations": int(row.get("observations", 0)) + 1,
            "peak_market_cap_usd": peak,
            "current_multiple": round(metric / initial, 4),
            "peak_multiple": round(peak / initial, 4),
            "drawdown_from_peak_pct": round((metric / peak - 1) * 100, 2),
            "price_change_1h_pct": item.get("price_change_1h_pct"),
            "price_change_24h_pct": item.get("price_change_24h_pct"),
            "liquidity_usd": item.get("liquidity_usd"),
            "volume_24h_usd": item.get("volume_24h_usd"),
        })

    cutoff = now - timedelta(hours=24)
    cohort = [row for row in tokens.values() if _dt(row.get("first_seen_at")) >= cutoff]
    observed = [row for row in cohort if int(row.get("observations", 0)) >= 2]
    observed.sort(key=lambda row: float(row.get("peak_multiple") or 0), reverse=True)
    by_chain: dict[str, dict[str, Any]] = {}
    for chain in ("solana", "bsc", "base", "ethereum"):
        chain_rows = [row for row in cohort if row.get("chain") == chain]
        by_chain[chain] = {
            "cohort_count": len(chain_rows),
            "observed_count": sum(int(row.get("observations", 0)) >= 2 for row in chain_rows),
            "forward_performance": _forward_summary(chain_rows),
        }

    keep = now - timedelta(days=7)
    tokens = {
        key: row for key, row in tokens.items()
        if _dt(row.get("first_seen_at")) >= keep or _dt(row.get("last_seen_at")) >= keep
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"updated_at": now.isoformat(), "tokens": tokens}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {
        "tracked_tokens": len(tokens),
        "new_tokens": new_count,
        "cohort_count_24h": len(cohort),
        "top_10_24h": observed[:10],
        "tokens": tokens,
        "observed_count_24h": len(observed),
        "awaiting_followup_count_24h": len(cohort) - len(observed),
        "forward_performance_24h_cohort": _forward_summary(cohort),
        "forward_performance_by_chain": by_chain,
        "note": (
            "按首次观测后的市值倍数排序；无市值时使用FDV代理并单独标记；包含失败样本。"
            "1h/6h/24h表现取达到对应时长后的首个快照，不回填未来数据、不删除下跌样本。"
        ),
    }
