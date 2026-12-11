from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any

from meme_researcher.identity import normalize_chain_address

FORWARD_HORIZONS = (1, 6, 24)
# Exclude placeholder/near-zero FDV values that create meaningless multi-million-x results.
MIN_TRACKABLE_VALUATION_USD = 100.0


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _observed_metric(value: Any) -> float | None:
    """Accept explicit zero for an existing series so pool drains remain measurable."""
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) and number >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _finite_return(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) and number >= -100 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _forward_summary(
    cohort: list[dict[str, Any]], as_of: datetime | None = None
) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for hours in FORWARD_HORIZONS:
        key = f"{hours}h"
        rows = []
        for token in cohort:
            checkpoints = token.get("forward_checkpoints")
            checkpoint = checkpoints.get(key) if isinstance(checkpoints, dict) else None
            if not isinstance(checkpoint, dict):
                continue
            if as_of is not None:
                observed_at = _dt(checkpoint.get("observed_at"))
                # An earlier report must not consume performance recorded afterward.
                if observed_at is None or observed_at > as_of:
                    continue
            rows.append(checkpoint)
        returns = [
            value for row in rows
            if (value := _finite_return(row.get("return_pct"))) is not None
        ]
        summary[key] = {
            "sample_count": len(returns),
            "average_return_pct": round(sum(returns) / len(returns), 2) if returns else None,
            "median_return_pct": round(median(returns), 2) if returns else None,
            "positive_rate_pct": round(sum(value > 0 for value in returns) / len(returns) * 100, 1) if returns else None,
            "note": "首次观测后达到该时长时记录的首个后续快照；包含下跌样本，不代表可成交收益。" if returns else "尚无达到该观察时长的完整样本。",
        }
    return summary


def _pool_timing(item: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Capture pool age/creation only from explicit provider evidence."""
    created = None
    source = None
    raw_created = item.get("pool_created_at_unix")
    if raw_created is not None and not isinstance(raw_created, bool):
        try:
            seconds = float(raw_created)
            if math.isfinite(seconds) and seconds > 0:
                candidate = datetime.fromtimestamp(seconds, timezone.utc)
                if candidate <= now:
                    created, source = candidate, "provider_pool_created_at"
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    if created is None:
        age = item.get("pool_age_hours")
        if age is not None and not isinstance(age, bool):
            try:
                hours = float(age)
                if math.isfinite(hours) and 0 <= hours <= 24 * 365:
                    created, source = now - timedelta(hours=hours), "derived_from_provider_pool_age"
            except (TypeError, ValueError, OverflowError):
                pass
    if created is None:
        return {
            "pool_created_at": None,
            "pool_age_hours_at_first_observation": None,
            "discovery_lag_seconds": None,
            "discovery_lag_source": "unknown",
        }
    lag = max(0.0, (now - created).total_seconds())
    return {
        "pool_created_at": created.isoformat(),
        "pool_age_hours_at_first_observation": round(lag / 3600, 4),
        "discovery_lag_seconds": round(lag, 1),
        "discovery_lag_source": source,
    }


def update_golden_tracker(
    path: Path,
    results: list[dict[str, Any]],
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Track every observed token and first-at-or-after 1h/6h/24h outcomes without look-ahead."""
    now = datetime.now(timezone.utc) if generated_at is None else _dt(generated_at)
    if now is None:
        return {"status": "invalid_generated_at", "tracked_tokens": 0, "new_tokens": 0,
                "cohort_count_24h": 0, "top_10_24h": [], "tokens": {},
                "note": "生成时间无效，本轮未修改历史追踪文件。"}
    if now > datetime.now(timezone.utc) + timedelta(minutes=5):
        return {"status": "future_generated_at", "tracked_tokens": 0, "new_tokens": 0,
                "cohort_count_24h": 0, "top_10_24h": [], "tokens": {},
                "note": "生成时间超前于当前时间，本轮未修改历史追踪文件。"}
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        data = {}
    tokens = data.get("tokens", {}) if isinstance(data, dict) else {}
    if not isinstance(tokens, dict):
        tokens = {}
    tokens = {key: value for key, value in tokens.items() if isinstance(key, str) and isinstance(value, dict)}

    # Keep legacy placeholder records for auditability, but quarantine them
    # from performance rankings. A later valid baseline starts a new epoch.
    for saved_row in tokens.values():
        saved_initial = _num(saved_row.get("initial_market_cap_usd"))
        if saved_initial is None or saved_initial < MIN_TRACKABLE_VALUATION_USD:
            saved_row["baseline_status"] = "quarantined_placeholder_baseline"
            saved_row["eligible_for_golden_ranking"] = False

    # Reconcile stored timing against immutable first_seen_at. A pool discovered
    # later than the first observation cannot be presented as that token's
    # original pool or used to claim an impossible negative discovery lag.
    for saved_row in tokens.values():
        first_seen_saved = _dt(saved_row.get("first_seen_at"))
        pool_created_saved = _dt(saved_row.get("pool_created_at"))
        if first_seen_saved is None or pool_created_saved is None:
            saved_row["pool_created_at"] = None
            saved_row["pool_age_hours_at_first_observation"] = None
            saved_row["discovery_lag_seconds"] = None
            saved_row["discovery_lag_source"] = "unknown"
            continue
        first_seen_lag = (first_seen_saved - pool_created_saved).total_seconds()
        if first_seen_lag < 0:
            saved_row["pool_created_at"] = None
            saved_row["pool_age_hours_at_first_observation"] = None
            saved_row["discovery_lag_seconds"] = None
            saved_row["discovery_lag_source"] = "unknown_pool_created_after_first_observation"
        else:
            saved_row["pool_age_hours_at_first_observation"] = round(first_seen_lag / 3600, 4)
            saved_row["discovery_lag_seconds"] = round(first_seen_lag, 1)
            source = saved_row.get("discovery_lag_source")
            if not isinstance(source, str) or source not in {
                "provider_pool_created_at", "derived_from_provider_pool_age"
            }:
                saved_row["discovery_lag_source"] = "unknown_pool_creation_source"

    new_count = 0
    processed: set[str] = set()
    for item in results if isinstance(results, list) else []:
        if not isinstance(item, dict):
            continue
        chain = str(item.get("chain") or "").lower()
        address = str(item.get("token_address") or "").strip()
        if chain not in ("solana", "bsc", "base", "ethereum") or not address:
            continue

        key = f"{chain}:{normalize_chain_address(chain, address)}"
        if key in processed:
            continue
        processed.add(key)
        row = tokens.get(key)
        archived_epochs = []

        if row is not None:
            first_seen_existing = _dt(row.get("first_seen_at"))
            last_seen_existing = _dt(row.get("last_seen_at")) if row.get("last_seen_at") else first_seen_existing
            initial_existing = _num(row.get("initial_market_cap_usd"))
            observations_existing = row.get("observations", 0)
            valid_existing = (
                first_seen_existing is not None and last_seen_existing is not None
                and initial_existing is not None
                and isinstance(observations_existing, int)
                and not isinstance(observations_existing, bool)
                and observations_existing >= 0
                and row.get("metric") in {"market_cap", "fdv_proxy"}
            )
            if valid_existing and now < last_seen_existing:
                continue
            if not valid_existing or initial_existing < MIN_TRACKABLE_VALUATION_USD:
                # Preserve the prior epoch instead of deleting historical evidence.
                prior = row.get("previous_epochs")
                if isinstance(prior, list):
                    archived_epochs.extend(x for x in prior if isinstance(x, dict))
                archived = dict(row)
                archived.pop("previous_epochs", None)
                archived_epochs.append(archived)
                row = None

        if row is None:
            market_cap = _num(item.get("market_cap_usd"))
            fdv_proxy = _num(item.get("fdv_usd"))
            if market_cap is not None and market_cap >= MIN_TRACKABLE_VALUATION_USD:
                metric, metric_name = market_cap, "market_cap"
            elif fdv_proxy is not None and fdv_proxy >= MIN_TRACKABLE_VALUATION_USD:
                metric, metric_name = fdv_proxy, "fdv_proxy"
            else:
                # Retain quarantined legacy history until a trustworthy new
                # baseline is available; never invent a replacement denominator.
                continue
            row = {
                "chain": chain,
                "address": address,
                "symbol": item.get("token_symbol", "N/A"),
                "name": item.get("token_name", "Unknown"),
                "first_seen_at": now.isoformat(),
                **_pool_timing(item, now),
                "initial_market_cap_usd": metric,
                "peak_market_cap_usd": metric,
                "peak_at": now.isoformat(),
                "metric": metric_name,
                "baseline_status": "valid",
                "eligible_for_golden_ranking": True,
                "observations": 0,
                "forward_checkpoints": {},
            }
            if archived_epochs:
                row["previous_epochs"] = archived_epochs
            tokens[key] = row
            new_count += 1
        else:
            # Once a series is established, keep its valuation basis fixed.
            # Include explicit zero/low observations so crashes and pool drains
            # are not hidden by a stale prior price or a switch to FDV.
            metric_name = row.get("metric")
            metric_field = "market_cap_usd" if metric_name == "market_cap" else "fdv_usd"
            metric = _observed_metric(item.get(metric_field))
            if metric is None:
                continue

        # Enrich old records only when the source proves the pool existed
        # by the immutable first_seen_at timestamp.
        if row.get("pool_created_at") is None:
            timing = _pool_timing(item, now)
            candidate_created = _dt(timing.get("pool_created_at"))
            first_seen_for_pool = _dt(row.get("first_seen_at"))
            if candidate_created is not None and first_seen_for_pool is not None:
                first_seen_lag = (first_seen_for_pool - candidate_created).total_seconds()
                if first_seen_lag >= 0:
                    row["pool_created_at"] = candidate_created.isoformat()
                    row["pool_age_hours_at_first_observation"] = round(first_seen_lag / 3600, 4)
                    row["discovery_lag_seconds"] = round(first_seen_lag, 1)
                    row["discovery_lag_source"] = timing.get("discovery_lag_source") or "unknown"
                else:
                    row["pool_created_at"] = None
                    row["pool_age_hours_at_first_observation"] = None
                    row["discovery_lag_seconds"] = None
                    row["discovery_lag_source"] = "unknown_pool_created_after_first_observation"

        # Never mix market-cap observations with FDV proxies for the same token.
        if row.get("metric") != metric_name:
            continue

        initial = _num(row.get("initial_market_cap_usd"))
        if initial is None:
            continue
        peak = _num(row.get("peak_market_cap_usd")) or initial
        if metric > peak:
            peak = metric
            row["peak_at"] = now.isoformat()

        first_seen = _dt(row.get("first_seen_at"))
        if first_seen is None:
            continue
        elapsed_hours = (now - first_seen).total_seconds() / 3600
        if elapsed_hours < 0:
            continue
        checkpoints = row.get("forward_checkpoints")
        if not isinstance(checkpoints, dict):
            checkpoints = {}
            row["forward_checkpoints"] = checkpoints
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
    cohort = [
        row for row in tokens.values()
        if row.get("eligible_for_golden_ranking") is not False
        and (first_seen := _dt(row.get("first_seen_at"))) is not None and first_seen <= now and first_seen >= cutoff
    ]
    observed = [
        row for row in cohort
        if isinstance(row.get("observations"), int) and not isinstance(row.get("observations"), bool)
        and row.get("observations", 0) >= 2
    ]
    observed.sort(key=lambda row: _num(row.get("peak_multiple")) or 0, reverse=True)
    by_chain: dict[str, dict[str, Any]] = {}
    for chain in ("solana", "bsc", "base", "ethereum"):
        chain_rows = [row for row in cohort if row.get("chain") == chain]
        by_chain[chain] = {
            "cohort_count": len(chain_rows),
            "observed_count": sum(
                isinstance(row.get("observations"), int) and not isinstance(row.get("observations"), bool)
                and row.get("observations", 0) >= 2 for row in chain_rows
            ),
            "forward_performance": _forward_summary(chain_rows, now),
        }

    keep = now - timedelta(days=7)
    tokens = {
        key: row for key, row in tokens.items()
        if (
            (first_seen := _dt(row.get("first_seen_at"))) is not None
            and (
                first_seen > now
                or first_seen >= keep
                or (
                    (last_seen := _dt(row.get("last_seen_at"))) is not None
                    and (last_seen > now or last_seen >= keep)
                )
            )
        )
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"updated_at": now.isoformat(), "tokens": tokens}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {
        "status": "ok",
        "updated_at": now.isoformat(),
        "tracked_tokens": len(tokens),
        "new_tokens": new_count,
        "cohort_count_24h": len(cohort),
        "top_10_24h": observed[:10],
        "tokens": tokens,
        "observed_count_24h": len(observed),
        "awaiting_followup_count_24h": len(cohort) - len(observed),
        "forward_performance_24h_cohort": _forward_summary(cohort, now),
        "forward_performance_by_chain": by_chain,
        "note": (
            f"仅以不低于USD {MIN_TRACKABLE_VALUATION_USD:,.0f}的初始市值/FDV代理建立基准；"
            "已建立序列继续记录同口径低价/零值快照，旧占位基准保留但不进入排名。"
            "1h/6h/24h表现取达到对应时长后的首个快照，不回填未来数据、不删除下跌样本。"
        ),
    }
