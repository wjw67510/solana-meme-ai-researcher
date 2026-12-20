from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from meme_researcher.identity import token_identity

MAX_SNAPSHOT_SHARD_BYTES = 32 * 1024 * 1024


def snapshot_history_files(path: Path) -> list[Path]:
    """Return legacy and sharded snapshot files in their persisted order."""
    files: list[Path] = []
    if path.is_file():
        files.append(path)
    shard_dir = path.with_suffix("")
    if shard_dir.is_dir():
        files.extend(sorted(item for item in shard_dir.glob("*.jsonl") if item.is_file()))
    return files


def iter_snapshot_lines(path: Path):
    """Stream snapshot rows from the legacy file and any numbered shards."""
    for source in snapshot_history_files(path):
        with source.open("r", encoding="utf-8") as stream:
            yield from stream


def migrate_snapshot_history(
    path: Path, max_shard_bytes: int = MAX_SNAPSHOT_SHARD_BYTES
) -> list[Path]:
    """Atomically split a legacy JSONL history file into bounded, lossless shards."""
    if isinstance(max_shard_bytes, bool) or not isinstance(max_shard_bytes, int) or max_shard_bytes <= 0:
        raise ValueError("max_shard_bytes must be a positive integer")
    if not path.is_file():
        return snapshot_history_files(path)

    shard_dir = path.with_suffix("")
    if shard_dir.exists() and (not shard_dir.is_dir() or any(shard_dir.iterdir())):
        raise RuntimeError(f"Refusing to mix legacy history with existing shard directory: {shard_dir}")

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_dir = Path(tempfile.mkdtemp(prefix=f".{shard_dir.name}-migration-", dir=path.parent))
    try:
        shard_index = 1
        current_size = 0
        output = None
        try:
            with path.open("rb") as source:
                for raw_line in source:
                    line = raw_line if raw_line.endswith(b"\n") else raw_line + b"\n"
                    if len(line) > max_shard_bytes:
                        raise ValueError(
                            f"A snapshot row ({len(line)} bytes) exceeds the shard limit ({max_shard_bytes})"
                        )
                    if output is None or (current_size and current_size + len(line) > max_shard_bytes):
                        if output is not None:
                            output.close()
                        output_path = temporary_dir / f"{shard_index:06d}.jsonl"
                        output = output_path.open("wb")
                        shard_index += 1
                        current_size = 0
                    output.write(line)
                    current_size += len(line)
        finally:
            if output is not None:
                output.close()

        if shard_dir.exists():
            shard_dir.rmdir()
        os.replace(temporary_dir, shard_dir)
        path.unlink()
        return snapshot_history_files(path)
    finally:
        if temporary_dir.exists():
            shutil.rmtree(temporary_dir)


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
    source_results = report.get("results")
    if not isinstance(source_results, list):
        source_results = []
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
                "pair_address": item.get("pair_address"),
                "dex": item.get("dex"),
                "buy_pressure_source": (
                    "DexScreener pair h1"
                    if item.get("pair_address") and item.get("buys_1h") is not None
                    and item.get("sells_1h") is not None else None
                ),
                "buys_1h": item.get("buys_1h"),
                "sells_1h": item.get("sells_1h"),
                "gem_grade": item.get("gem_grade"),
                "decision": item.get("decision"),
                "wallet_risk_level": (item.get("wallet_risk") or {}).get("level"),
            }
            for item in source_results
            if item.get("token_address") and (_positive(item.get("price_usd")) or _positive(item.get("liquidity_usd")))
        ],
    }
    serialized = json.dumps(row, ensure_ascii=False) + "\n"
    serialized_size = len(serialized.encode("utf-8"))
    if serialized_size > MAX_SNAPSHOT_SHARD_BYTES:
        raise ValueError("A snapshot row exceeds the configured shard size limit")
    shard_dir = path.with_suffix("")
    if shard_dir.is_dir():
        shards = sorted(item for item in shard_dir.glob("*.jsonl") if item.is_file())
        if shards and shards[-1].stat().st_size + serialized_size <= MAX_SNAPSHOT_SHARD_BYTES:
            target = shards[-1]
        else:
            highest = max((int(item.stem) for item in shards if item.stem.isdigit()), default=0)
            target = shard_dir / f"{highest + 1:06d}.jsonl"
        with target.open("a", encoding="utf-8") as stream:
            stream.write(serialized)
    else:
        with path.open("a", encoding="utf-8") as stream:
            stream.write(serialized)


def load_liquidity_observations(
    path: Path,
    chain: str,
    token_address: str,
    limit: int = 20,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Read only persisted, timestamped liquidity snapshots for this chain/token."""

    if not snapshot_history_files(path) or not chain or not token_address or limit <= 0:
        return []
    observations: list[dict[str, Any]] = []
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return []
    reference_timestamp = reference.timestamp()
    target = token_identity(chain, token_address)
    try:
        lines = list(iter_snapshot_lines(path))
    except OSError:
        return []
    for line in lines:
        try:
            snapshot = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(snapshot, dict):
            continue
        results = snapshot.get("results")
        if not isinstance(results, list):
            continue
        generated_at = snapshot.get("generated_at")
        timestamp = _aware_timestamp(generated_at, now=reference)
        if timestamp is None or timestamp > reference_timestamp:
            continue
        for item in results:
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

    if not snapshot_history_files(path) or not chain or not token_address or limit <= 0:
        return []
    observations: list[dict[str, Any]] = []
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return []
    reference_timestamp = reference.timestamp()
    target = token_identity(chain, token_address)
    try:
        lines = list(iter_snapshot_lines(path))
    except OSError:
        return []
    for line in lines:
        try:
            snapshot = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(snapshot, dict):
            continue
        results = snapshot.get("results")
        if not isinstance(results, list):
            continue
        generated_at = snapshot.get("generated_at")
        timestamp = _aware_timestamp(generated_at, now=reference)
        if timestamp is None or timestamp > reference_timestamp:
            continue
        for item in results:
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
    previous_liquidity_by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    previous_buy_pressure_by_identity: dict[tuple[tuple[str, str], tuple[str, str]], dict[str, Any]] = {}
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return {"checked_count": 0, "first_observation_count": 0, "risk_escalation_count": 0,
                "risk_escalations": [], "observations": [],
                "note": "参考时间无效，拒绝使用历史基线"}
    reference_timestamp = reference.timestamp()
    if snapshot_history_files(path):
        try:
            lines = list(iter_snapshot_lines(path))
        except OSError:
            lines = []
        for line in lines:
            try:
                snapshot = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(snapshot, dict):
                continue
            results = snapshot.get("results")
            if not isinstance(results, list):
                continue
            snapshot_timestamp = _aware_timestamp(snapshot.get("generated_at"), now=reference)
            if snapshot_timestamp is None or snapshot_timestamp > reference_timestamp:
                continue
            for item in results:
                if not isinstance(item, dict) or not item.get("token_address"):
                    continue
                chain = str(item.get("chain") or "solana").lower()
                key = (
                    chain,
                    token_identity(chain, item.get("token_address"))[1],
                )
                prior = previous_by_identity.get(key)
                if prior is None or snapshot_timestamp >= prior["_snapshot_timestamp"]:
                    previous_by_identity[key] = {**item, "_snapshot_timestamp": snapshot_timestamp}

                # Keep the latest usable liquidity baseline independently from
                # the latest general row: a newer price-only row must not erase
                # an earlier valid liquidity observation.
                liquidity_value = _finite_number(item.get("liquidity_usd"))
                if liquidity_value is not None and liquidity_value >= 0:
                    liquidity_prior = previous_liquidity_by_identity.get(key)
                    if liquidity_prior is None or snapshot_timestamp >= liquidity_prior["_snapshot_timestamp"]:
                        previous_liquidity_by_identity[key] = {
                            **item, "_snapshot_timestamp": snapshot_timestamp
                        }

                # Price/liquidity-only rows must not erase the latest snapshot
                # that contains a comparable buy+sell count pair.
                buys_value = _finite_number(item.get("buys_1h"))
                sells_value = _finite_number(item.get("sells_1h"))
                pair_address = item.get("pair_address")
                if (
                    isinstance(pair_address, str) and pair_address.strip()
                    and buys_value is not None and sells_value is not None
                    and buys_value >= 0 and sells_value >= 0
                ):
                    pressure_key = (key, token_identity(chain, pair_address.strip()))
                    pressure_prior = previous_buy_pressure_by_identity.get(pressure_key)
                    if pressure_prior is None or snapshot_timestamp >= pressure_prior["_snapshot_timestamp"]:
                        previous_buy_pressure_by_identity[pressure_key] = {
                            **item, "_snapshot_timestamp": snapshot_timestamp
                        }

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
                "buy_pressure_delta_pct": None, "buy_pressure_evaluated": False,
                "note": "首次记录，没有历史基线；买卖压力尚无可比较基线",
            })
            continue

        signals: list[str] = []
        liquidity_previous = previous_liquidity_by_identity.get(token_identity(chain, address))
        old_liq = _finite_number((liquidity_previous or {}).get("liquidity_usd"))
        new_liq = _finite_number(item.get("liquidity_usd"))
        liquidity_delta_pct = None
        if old_liq is not None and old_liq > 0 and new_liq is not None:
            liquidity_delta_pct = round((new_liq / old_liq - 1) * 100, 2)
            if liquidity_delta_pct <= -30:
                signals.append("流动性较上次观察下降至少30%")

        current_pair_address = item.get("pair_address")
        pressure_previous = None
        if isinstance(current_pair_address, str) and current_pair_address.strip():
            pressure_key = (
                token_identity(chain, address),
                token_identity(chain, current_pair_address.strip()),
            )
            pressure_previous = previous_buy_pressure_by_identity.get(pressure_key)
        old_buys = _finite_number((pressure_previous or {}).get("buys_1h"))
        old_sells = _finite_number((pressure_previous or {}).get("sells_1h"))
        new_buys = _finite_number(item.get("buys_1h"))
        new_sells = _finite_number(item.get("sells_1h"))
        buy_pressure_evaluated = (
            pressure_previous is not None
            and isinstance(current_pair_address, str) and bool(current_pair_address.strip())
            and all(value is not None and value >= 0
                    for value in (old_buys, old_sells, new_buys, new_sells))
        )
        buy_pressure_delta_pct = None
        baseline_timestamp = None
        if pressure_previous is not None:
            baseline_timestamp = datetime.fromtimestamp(
                pressure_previous["_snapshot_timestamp"], timezone.utc
            ).isoformat()
        if buy_pressure_evaluated:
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
            "buy_pressure_evaluated": buy_pressure_evaluated,
            "buy_pressure_baseline_timestamp": baseline_timestamp,
            "buy_pressure_baseline_pair_address": (
                pressure_previous.get("pair_address") if pressure_previous else None
            ),
            "buy_pressure_comparison_scope": (
                "同一交易池的最近有效买卖笔数记录"
                if buy_pressure_evaluated else "缺少同一交易池的有效历史或当前买卖笔数"
            ),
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
    """Compare adjacent distinct-time snapshot groups without losing token rows to ties."""
    if not snapshot_history_files(path):
        return {"sample_count": 0, "average_forward_return_pct": None, "positive_rate_pct": None, "note": "尚无历史快照"}
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None or reference.utcoffset() is None:
        return {"sample_count": 0, "average_forward_return_pct": None,
                "positive_rate_pct": None, "note": "参考时间无效，拒绝计算历史表现"}
    reference_timestamp = reference.timestamp()

    # Merge all rows sharing a timestamp into one snapshot group. A later
    # persisted row wins only for the same token at the same timestamp.
    grouped: dict[float, dict[tuple[str, str], float]] = {}
    try:
        lines = list(iter_snapshot_lines(path))
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        timestamp = _aware_timestamp(row.get("generated_at"), now=reference)
        if timestamp is None or timestamp > reference_timestamp:
            continue
        results = row.get("results")
        if not isinstance(results, list):
            continue
        group = grouped.setdefault(timestamp, {})
        for item in results:
            if not isinstance(item, dict) or not item.get("token_address"):
                continue
            price = item.get("price_usd")
            if not _positive(price):
                continue
            identity = token_identity(item.get("chain") or "solana", item.get("token_address"))
            group[identity] = float(price)

    ordered_groups = sorted(grouped.items(), key=lambda entry: entry[0])
    returns: list[float] = []
    for (_, previous_prices), (_, current_prices) in zip(ordered_groups, ordered_groups[1:]):
        for identity, old_price in previous_prices.items():
            new_price = current_prices.get(identity)
            if new_price is not None and old_price > 0:
                returns.append((new_price / old_price - 1.0) * 100.0)

    # Extreme positive jumps often come from pair/price discontinuities or
    # decimal/provider mismatches. Keep their count visible, but exclude them
    # from summary averages so one bad quote cannot create absurd returns.
    extreme_threshold_pct = 10_000.0
    filtered_returns = [value for value in returns if math.isfinite(value) and value <= extreme_threshold_pct]
    excluded_extreme_count = len(returns) - len(filtered_returns)
    if not filtered_returns:
        return {
            "sample_count": 0,
            "raw_sample_count": len(returns),
            "excluded_extreme_count": excluded_extreme_count,
            "average_forward_return_pct": None,
            "median_forward_return_pct": None,
            "positive_rate_pct": None,
            "note": "所有匹配样本均超过异常涨幅阈值，暂不计算收益汇总；需核验价格/交易池连续性",
        }
    ordered_returns = sorted(filtered_returns)
    middle = len(ordered_returns) // 2
    median_return = (
        ordered_returns[middle] if len(ordered_returns) % 2
        else (ordered_returns[middle - 1] + ordered_returns[middle]) / 2
    )
    return {
        "sample_count": len(filtered_returns),
        "raw_sample_count": len(returns),
        "excluded_extreme_count": excluded_extreme_count,
        "average_forward_return_pct": round(sum(filtered_returns) / len(filtered_returns), 4),
        "median_forward_return_pct": round(median_return, 4),
        "positive_rate_pct": round(sum(1 for value in filtered_returns if value > 0) / len(filtered_returns) * 100, 2),
        "note": "仅为相邻不同采集时点的池价代理观察；超过+10000%的极端跳变从均值/中位数/正收益率汇总中排除并单独计数，以减少价格源/交易池断层污染；不代表可交易收益，仍可能存在幸存者偏差",
    }

