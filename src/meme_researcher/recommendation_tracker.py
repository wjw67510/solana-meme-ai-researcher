from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from meme_researcher.identity import normalize_chain_address, token_identity


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    """Atomically replace a JSON state file; a failed write leaves the old file intact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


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


def _enabled(value: Any) -> bool:
    if value is True or value == 1:
        return True
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "enabled", "active", "危险", "开启"}
    return False


def _risk_flag_identity(value: str) -> str:
    """Map wording/value variants of the same provider risk to a stable identity."""
    normalized = " ".join(str(value).strip().lower().split())

    # Provider-specific named risks must be parsed before generic authority
    # keywords; otherwise distinct RugCheck names containing "mint authority"
    # collapse into the same generic identity.
    rugcheck_named_prefixes = (
        "rugcheck 高风险：", "rugcheck 警告：",
        "rugcheck high risk:", "rugcheck warning:",
    )
    for prefix in rugcheck_named_prefixes:
        if normalized.startswith(prefix):
            risk_name = normalized[len(prefix):].strip()
            if risk_name:
                return f"rugcheck:{risk_name}"

    # RugCheck's generic authority summary describes the same on-chain
    # permission state as the Solana RPC mirror. Share that identity across
    # providers to avoid a duplicate alert when RugCheck recovers.
    rugcheck_generic_prefixes = ("rugcheck：", "rugcheck:")
    for prefix in rugcheck_generic_prefixes:
        if normalized.startswith(prefix):
            risk_name = normalized[len(prefix):].strip()
            if "mint authority" in risk_name:
                return "mint_authority_risk"
            if "freeze authority" in risk_name:
                return "freeze_authority_risk"
            if risk_name:
                return f"rugcheck:{risk_name}"

    # These Honeypot.is alerts include dynamic measurements in their display
    # text. Identity follows the risk category, not a changing numeric value.
    honeypot_stable_prefixes = (
        ("honeypot.is 综合风险等级偏高：", "honeypot_is:overall_risk_high"),
        ("honeypot.is 持有人卖出测试失败：", "honeypot_is:holder_sell_test_failure"),
        ("honeypot.is 买入税偏高：", "honeypot_is:buy_tax_high"),
        ("honeypot.is 卖出税偏高：", "honeypot_is:sell_tax_high"),
        ("honeypot.is 模拟失败：", "honeypot_is:simulation_failed"),
    )
    for prefix, identity in honeypot_stable_prefixes:
        if normalized.startswith(prefix):
            return identity
    if normalized.startswith("honeypot.is 模拟/分析检测为 honeypot"):
        return "honeypot_is:honeypot_detected"

    if (("持有人集中度" in normalized or "持仓集中度" in normalized)
            and "偏高" in normalized):
        return "holder_concentration_high"
    if ("创建者" in normalized
            and ("持仓比例" in normalized or "集中度" in normalized)
            and "偏高" in normalized):
        return "creator_concentration_high"
    if "mint authority" in normalized:
        return "mint_authority_risk"
    if "freeze authority" in normalized:
        return "freeze_authority_risk"

    # GoPlus emits one flag per permission field. Keep the field name in the
    # identity so a newly enabled permission is not hidden by an earlier flag.
    goplus_prefixes = ("goplus solana 风险信号：", "goplus solana 风险信号:")
    for prefix in goplus_prefixes:
        if normalized.startswith(prefix):
            field = normalized[len(prefix):].split("=", 1)[0].strip()
            if field:
                return f"goplus_solana:{field}"

    # Unknown flags retain their full normalized text. Collapsing them to a
    # provider prefix would make unrelated risks share one identity.
    return normalized


def _risk_flag_severity(value: str) -> int:
    """Return an ordered severity for named RugCheck risks; wording is not severity."""
    normalized = " ".join(str(value).strip().lower().split())
    if normalized.startswith(("rugcheck 高风险：", "rugcheck high risk:")):
        return 2
    if normalized.startswith(("rugcheck 警告：", "rugcheck warning:")):
        return 1
    return 0


def _security_snapshot(row: dict[str, Any], observed_at: str) -> dict[str, Any] | None:
    """Capture only timestamped, fresh security evidence; never infer safety from missing fields."""
    checked_at = row.get("security_checked_at")
    if not isinstance(checked_at, str) or not checked_at.strip():
        return None
    try:
        checked = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        now = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        age = (now.astimezone(timezone.utc) - checked.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return None
    if age < -60 or age > 900:
        return None

    flags = set()
    values = row.get("ave_risk_flags")
    if isinstance(values, list):
        flags.update(str(value).strip() for value in values if str(value).strip())
    invalid_values = row.get("ave_security_invalid_fields")
    invalid_fields = sorted({
        value.strip() for value in invalid_values
        if isinstance(value, str) and value.strip()
    }) if isinstance(invalid_values, (list, tuple, set)) else []
    permissions = {
        key: row.get(key)
        for key in (
            "ave_permissions", "rugcheck_mint_authority", "rugcheck_freeze_authority",
            "rugcheck_mint_authority_revoked", "rugcheck_freeze_authority_revoked",
            "rugcheck_metadata_mutable", "unknown_token_2022_extension_types",
            "token_2022_extensions", "evm_proxy_detected", "honeypot_is_result",
            "rugcheck_risk_score_normalised", "ave_risk_score_pct",
            "ave_top10_holder_percent", "ave_top_holders", "ave_holder_distribution_status",
        )
        if row.get(key) is not None
    }
    complete = row.get("security_complete")
    if complete is None:
        complete = row.get("ave_security_complete")
    return {
        "checked_at": checked_at,
        "provider": row.get("security_provider"),
        "complete": _provider_bool(complete),
        "status": row.get("security_status") or row.get("ave_security_status"),
        "contract_source_status": row.get("contract_source_status"),
        "ave_risk_score_pct": row.get("ave_risk_score_pct"),
        "ave_risk_level": row.get("ave_risk_level"),
        "risk_flags": sorted(flags),
        "risk_flag_ids": sorted({_risk_flag_identity(value) for value in flags}),
        "invalid_fields": invalid_fields,
        "permissions": permissions,
    }



def _provider_bool(value: Any) -> bool:
    """Accept only explicit affirmative provider values; never use Python truthiness."""
    if value is True:
        return True
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return math.isfinite(float(value)) and float(value) == 1.0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return False


def _parse_utc(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _update_forward_horizons(item: dict[str, Any], price: float | None, observed_at: str) -> None:
    """Record one price-proxy outcome inside each fixed post-recommendation window."""
    recommended_at = _parse_utc(item.get("recommended_at"))
    observed_time = _parse_utc(observed_at)
    entry = _finite(item.get("entry_price_usd"))
    if recommended_at is None or observed_time is None:
        return
    elapsed = (observed_time - recommended_at).total_seconds()
    if elapsed < 0:
        return
    horizons = item.get("forward_horizons")
    if not isinstance(horizons, dict):
        horizons = {}
    windows = {
        "5m": (300, 300),
        "15m": (900, 900),
        "1h": (3600, 1800),
        "6h": (21600, 7200),
    }
    for label, (seconds, grace) in windows.items():
        existing = horizons.get(label)
        if isinstance(existing, dict) and existing.get("status") in {"observed", "missed_window"}:
            continue
        if elapsed > seconds + grace:
            horizons[label] = {
                "status": "missed_window",
                "target_seconds": seconds,
                "grace_seconds": grace,
                "elapsed_seconds": round(elapsed, 1),
                "note": "未在固定观察窗口内取得有效价格；不补零、不补造结果",
            }
            continue
        if elapsed >= seconds and price is not None and price > 0 and entry is not None and entry > 0:
            return_pct = (price / entry - 1.0) * 100.0
            if math.isfinite(return_pct):
                horizons[label] = {
                    "status": "observed",
                    "target_seconds": seconds,
                    "elapsed_seconds": round(elapsed, 1),
                    "observed_at": observed_at,
                    "price_usd": price,
                    "multiple": round(price / entry, 6),
                    "return_pct": round(return_pct, 4),
                    "measure": "pool_price_proxy_not_wallet_pnl",
                }
        elif label not in horizons:
            horizons[label] = {
                "status": "pending",
                "target_seconds": seconds,
                "grace_seconds": grace,
            }
    item["forward_horizons"] = horizons


def _forward_horizon_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate only actually observed fixed-window outcomes."""
    summary: dict[str, Any] = {}
    for label in ("5m", "15m", "1h", "6h"):
        values: list[float] = []
        missed = pending = 0
        for item in records:
            horizons = item.get("forward_horizons")
            outcome = horizons.get(label) if isinstance(horizons, dict) else None
            if not isinstance(outcome, dict):
                continue
            if outcome.get("status") == "observed":
                value = _finite(outcome.get("return_pct"))
                if value is not None:
                    values.append(value)
            elif outcome.get("status") == "missed_window":
                missed += 1
            elif outcome.get("status") == "pending":
                pending += 1
        summary[label] = {
            "observed_count": len(values),
            "positive_count": sum(value > 0 for value in values),
            "negative_count": sum(value < 0 for value in values),
            "flat_count": sum(value == 0 for value in values),
            "positive_rate_pct": round(sum(value > 0 for value in values) / len(values) * 100, 2) if values else None,
            "average_return_pct": round(sum(values) / len(values), 4) if values else None,
            "missed_window_count": missed,
            "pending_count": pending,
            "measure": "pool_price_proxy_not_wallet_pnl",
        }
    return summary

def _critical_security_revocation_reasons(snapshot: dict[str, Any] | None) -> list[str]:
    """Return only explicit, high-confidence sellability/contract danger evidence."""
    if not isinstance(snapshot, dict):
        return []
    permissions = snapshot.get("permissions")
    if not isinstance(permissions, dict):
        return []
    reasons: list[str] = []
    ave = permissions.get("ave_permissions")
    if isinstance(ave, dict):
        for key, label in (
            ("cannot_sell_all", "检测到无法正常全部卖出"),
            ("cannot_buy", "检测到无法正常买入"),
            ("has_black_method", "检测到合约黑名单/限制方法"),
            ("can_take_back_ownership", "检测到可重新夺回合约所有权"),
            ("selfdestruct", "检测到合约自毁能力"),
        ):
            if _enabled(ave.get(key)):
                reasons.append(label)
    honeypot = permissions.get("honeypot_is_result")
    if isinstance(honeypot, dict) and _enabled(honeypot.get("is_honeypot")):
        reasons.append("Honeypot 检测明确返回是")
    return reasons


def filter_revoked_candidates(
    candidates: list[dict[str, Any]],
    revoked_identities: set[tuple[str, str]],
    default_chain: str | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Remove permanently revoked chain-scoped token identities from a candidate list."""
    kept: list[dict[str, Any]] = []
    excluded = 0
    for candidate in candidates or []:
        if not isinstance(candidate, dict):
            continue
        chain = candidate.get("chain") or default_chain
        address = candidate.get("token_address")
        if chain and address and token_identity(chain, address) in revoked_identities:
            excluded += 1
            continue
        kept.append(candidate)
    return kept, excluded


def exclude_revoked_from_decision_summary(
    summary: dict[str, Any],
    revoked_identities: set[tuple[str, str]],
) -> int:
    """Apply the durable revocation ledger to global and per-chain alert shortlists."""
    original_top = summary.get("top_candidates") or []
    summary["top_candidates"], excluded = filter_revoked_candidates(original_top, revoked_identities)
    summary["revoked_excluded_count"] = excluded
    summary["status"] = "STRONG_CANDIDATES_AVAILABLE" if summary["top_candidates"] else "NO_STRONG_CANDIDATES"
    for chain, chain_decision in (summary.get("by_chain") or {}).items():
        candidates = chain_decision.get("top_candidates") or []
        chain_decision["top_candidates"], chain_excluded = filter_revoked_candidates(
            candidates, revoked_identities, default_chain=chain
        )
        if "shortlist_count" in chain_decision:
            chain_decision["shortlist_count"] = max(
                0, int(chain_decision.get("shortlist_count") or 0) - chain_excluded
            )
    return excluded



def _recommendation_evidence(
    candidate: dict[str, Any],
    security: dict[str, Any] | None,
    liquidity: float | None,
    captured_at: str,
) -> dict[str, Any]:
    """Freeze a small, explicit set of recommendation-time evidence for later review."""
    creator = candidate.get("creator_history")
    creator = creator if isinstance(creator, dict) else {}
    prior_count = _finite(creator.get("prior_observed_token_count"))
    creator_status = candidate.get("creator_history_status") or creator.get("status") or "unknown"
    if creator_status == "history_unavailable":
        creator_group = "history_unavailable"
    elif creator_status == "history_conflicted":
        creator_group = "history_conflicted"
    elif candidate.get("creator_history_hard_block") is True or creator.get("creator_rug_pattern_hard_block") is True:
        creator_group = "prior_rug_pattern"
    elif prior_count is not None and prior_count > 0:
        creator_group = "prior_history_no_hard_block"
    elif creator.get("status") == "no_prior_observed_tokens":
        creator_group = "no_prior_history"
    else:
        creator_group = "unknown"

    source = candidate.get("contract_source_status")
    if source not in {"verified_open_source", "unverified_or_closed", "unknown"}:
        source = (security or {}).get("contract_source_status")
    if source not in {"verified_open_source", "unverified_or_closed", "unknown"}:
        source = "unknown"

    complete = (security or {}).get("complete")
    audit_group = "complete" if complete is True else "incomplete" if complete is False else "unknown"
    risk_flags = (security or {}).get("risk_flags")
    return {
        "creator_history_group": creator_group,
        "creator_history_status": str(creator_status),
        "contract_source_group": source,
        "security_audit_group": audit_group,
        "security_risk_flag_count": len(risk_flags) if isinstance(risk_flags, list) else None,
        "entry_liquidity_usd": liquidity if liquidity is not None and liquidity >= 0 else None,
        "entry_liquidity_group": (
            "under_10k" if liquidity is not None and liquidity < 10_000 else
            "10k_to_50k" if liquidity is not None and liquidity < 50_000 else
            "50k_to_250k" if liquidity is not None and liquidity < 250_000 else
            "250k_plus" if liquidity is not None else "unknown"
        ),
        "captured_at": captured_at,
        "note": "仅保存推荐当时可见证据；未知字段保持未知，不用后续数据回填。",
    }


def _outcome_attribution(records: list[dict[str, Any]], min_sample: int = 5) -> dict[str, Any]:
    """Describe historical price-proxy outcomes by frozen evidence cohorts; never rank tokens."""
    axes = {
        "creator_history_group": "创建者历史",
        "contract_source_group": "合约源码状态",
        "security_audit_group": "安全审计完整性",
        "entry_liquidity_group": "推荐时流动性区间",
    }
    result: dict[str, Any] = {"minimum_sample_for_pattern": min_sample, "axes": {}}
    for axis, label in axes.items():
        groups: dict[str, dict[str, list[float]]] = {}
        for record in records:
            evidence = record.get("recommendation_evidence")
            group = evidence.get(axis) if isinstance(evidence, dict) else None
            group = group if isinstance(group, str) and group else "unknown"
            horizons = record.get("forward_horizons")
            if not isinstance(horizons, dict):
                continue
            for horizon in ("5m", "15m", "1h", "6h"):
                outcome = horizons.get(horizon)
                if not isinstance(outcome, dict) or outcome.get("status") != "observed":
                    continue
                value = _finite(outcome.get("return_pct"))
                if value is None:
                    continue
                groups.setdefault(group, {}).setdefault(horizon, []).append(value)

        axis_result: dict[str, Any] = {"label": label, "groups": {}}
        for group, by_horizon in sorted(groups.items()):
            horizon_result = {}
            for horizon, values in sorted(by_horizon.items()):
                count = len(values)
                horizon_result[horizon] = {
                    "observed_count": count,
                    "positive_count": sum(value > 0 for value in values),
                    "negative_count": sum(value < 0 for value in values),
                    "flat_count": sum(value == 0 for value in values),
                    "positive_rate_pct": round(sum(value > 0 for value in values) / count * 100, 2),
                    "average_return_pct": round(sum(values) / count, 4),
                    "sample_status": "样本达到最低观察数" if count >= min_sample else "样本不足，仅作记录",
                }
            axis_result["groups"][group] = horizon_result
        result["axes"][axis] = axis_result
    result["note"] = (
        "这是历史推荐的池价代理结果分组，不是因果证明、买入信号或钱包真实盈亏；"
        "只统计已观测固定期限结果，未观测、错过窗口和缺失价格均不补零。"
    )
    return result




def _adverse_outcome_diagnostics(records: list[dict[str, Any]], min_sample: int = 5) -> dict[str, Any]:
    """Bucket fixed-horizon price-proxy returns to expose failure frequency without ranking tokens."""
    report: dict[str, Any] = {
        "minimum_sample_for_pattern": min_sample,
        "horizons": {},
        "note": "仅为推荐后池价代理表现分布；跌幅不等于已证实跑路，未观测数据不补零，也不构成买入信号。",
    }
    buckets = (
        ("severe_loss_le_minus_50", lambda value: value <= -50.0),
        ("loss_minus_50_to_minus_20", lambda value: -50.0 < value <= -20.0),
        ("loss_minus_20_to_zero", lambda value: -20.0 < value < 0.0),
        ("flat", lambda value: value == 0.0),
        ("gain_zero_to_100", lambda value: 0.0 < value < 100.0),
        ("gain_at_least_100", lambda value: value >= 100.0),
    )
    for horizon in ("5m", "15m", "1h", "6h"):
        values: list[float] = []
        pending = missed = invalid = 0
        for record in records:
            horizons = record.get("forward_horizons")
            outcome = horizons.get(horizon) if isinstance(horizons, dict) else None
            if not isinstance(outcome, dict):
                pending += 1
                continue
            status = outcome.get("status")
            if status == "pending":
                pending += 1
            elif status == "missed_window":
                missed += 1
            elif status == "observed":
                value = _finite(outcome.get("return_pct"))
                if value is None:
                    invalid += 1
                else:
                    values.append(value)
            else:
                invalid += 1
        count = len(values)
        distribution = {}
        for name, predicate in buckets:
            matched = sum(predicate(value) for value in values)
            distribution[name] = {
                "count": matched,
                "rate_pct": round(matched / count * 100, 2) if count else None,
            }
        report["horizons"][horizon] = {
            "observed_count": count,
            "pending_count": pending,
            "missed_window_count": missed,
            "invalid_count": invalid,
            "distribution": distribution,
            "sample_status": "达到最低观察数" if count >= min_sample else "样本不足，仅作记录",
        }
    return report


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
    attempted_identities: list[tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """Recheck prior recommendations before registering this scan's new recommendations.

    Multiples are anchored to the first recommendation-time price. Fresh security
    evidence is also snapshotted and compared with the prior review. Missing or stale
    security evidence is never interpreted as safe.
    """
    timestamp = observed_at or datetime.now(timezone.utc).isoformat()
    state = _load(path)
    records = state.get("recommendations")
    if not isinstance(records, list):
        records = []

    # Keep revoked identities independently of the bounded 500-record display history.
    # A later clean scan must never silently restore recommendation eligibility.
    revoked_identities: set[tuple[str, str]] = set()
    stored_revocations = state.get("revoked_identities")
    if isinstance(stored_revocations, list):
        for saved in stored_revocations:
            if isinstance(saved, dict) and saved.get("chain") and saved.get("token_address"):
                revoked_identities.add(token_identity(saved.get("chain"), saved.get("token_address")))
    for saved in records:
        if isinstance(saved, dict) and saved.get("recommendation_revoked") is True:
            revoked_identities.add(token_identity(saved.get("chain"), saved.get("token_address")))

    def _pool_identity(item: dict[str, Any]) -> tuple[str, str, str]:
        base = token_identity(item.get("chain"), item.get("token_address"))
        raw_pool = str(item.get("pool_address") or item.get("pair_address") or "").strip()
        pool = normalize_chain_address(base[0], raw_pool) if raw_pool else ""
        return base[0], base[1], pool

    market: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in current_rows or []:
        if not isinstance(row, dict):
            continue
        chain, address = row.get("chain"), row.get("token_address")
        if chain and address:
            market.setdefault(token_identity(chain, address), []).append(row)

    checked = 0
    attempted = set(attempted_identities or [])
    output: list[dict[str, Any]] = []
    for original in records:
        if not isinstance(original, dict):
            continue
        item = dict(original)
        was_security_alert_pending = item.get("security_alert_pending") is True
        prior_security_alert_event_id = item.get("security_alert_pending_event_id")
        item["checked_this_run"] = False
        item["price_checked_this_run"] = False
        identity = token_identity(item.get("chain"), item.get("token_address"))
        pool_rows = market.get(identity, [])
        stored_pool = str(item.get("pool_address") or item.get("pair_address") or "").strip()
        if stored_pool:
            normalized_pool = normalize_chain_address(identity[0], stored_pool)
            row = next((
                candidate for candidate in pool_rows
                if str(candidate.get("pair_address") or candidate.get("pair") or candidate.get("pool_address") or "").strip()
                and normalize_chain_address(
                    identity[0],
                    candidate.get("pair_address") or candidate.get("pair") or candidate.get("pool_address"),
                ) == normalized_pool
            ), None)
        else:
            # Legacy token-only records are safe to refresh only when this scan
            # has exactly one pool for the mint. Ambiguous pools must not lend
            # each other's price, security, creator-sell or whale evidence.
            row = pool_rows[0] if len(pool_rows) == 1 else None
        pool_identity = _pool_identity(item)
        # Live callers provide exact chain+mint+pool attempts. Legacy two-part
        # tuples remain supported for compatibility with older integrations.
        item["attempted_this_run"] = (
            row is not None or pool_identity in attempted or identity in attempted
        )
        if item["attempted_this_run"]:
            item["last_attempt_at"] = timestamp
        item["security_alert_this_run"] = False
        item["security_alert_reasons"] = []
        item.setdefault("security_alert_pending", False)
        item.setdefault("security_alert_pending_reasons", [])
        item.setdefault("security_alert_pending_observed_risks", [])
        item["recommendation_revoked_this_run"] = False
        item["security_new_risk_flags"] = []
        item["liquidity_alert_this_run"] = False
        item["liquidity_alert_reason"] = None
        item["creator_sell_this_run"] = False
        item["creator_sell_alert_reasons"] = []
        item["top_holder_exit_this_run"] = False
        item["liquidity_interval_change_pct"] = None
        item["liquidity_interval_minutes"] = None
        item["security_review_checked_this_run"] = False
        if row is None:
            item["security_review_status"] = (
                "本轮未取得行情/安全复核；仅保留历史记录，不代表当前安全"
                if isinstance(item.get("security_review"), dict) else "尚无有效安全基线"
            )
        if row is not None:
            if row.get("creator_address"):
                item["creator_address"] = row.get("creator_address")
            if row.get("pair_address") or row.get("pair"):
                item["pool_address"] = row.get("pair_address") or row.get("pair")
            creator_reasons = [
                str(value) for value in (row.get("creator_sell_alert_reasons") or [])
                if isinstance(value, str) and value.strip()
            ]
            if creator_reasons:
                item["creator_sell_this_run"] = True
                item["creator_sell_alert_reasons"] = creator_reasons
                item["security_alert_this_run"] = True
                item["security_alert_reasons"] = list(dict.fromkeys(
                    list(item.get("security_alert_reasons") or []) + creator_reasons
                ))
                pending_reasons = {
                    value for value in (item.get("security_alert_pending_reasons") or [])
                    if isinstance(value, str) and value
                }
                pending_reasons.update(creator_reasons)
                item["security_alert_pending_reasons"] = sorted(pending_reasons)
                item["security_alert_pending"] = True
            whale_reasons = [
                str(value) for value in (row.get("ave_whale_sell_alert_reasons") or [])
                if isinstance(value, str) and value.strip()
            ]
            if whale_reasons:
                item["top_holder_exit_this_run"] = True
                item["security_alert_this_run"] = True
                item["security_alert_reasons"] = list(dict.fromkeys(
                    list(item.get("security_alert_reasons") or []) + whale_reasons
                ))
                pending_reasons = {
                    value for value in (item.get("security_alert_pending_reasons") or [])
                    if isinstance(value, str) and value
                }
                pending_reasons.update(whale_reasons)
                item["security_alert_pending_reasons"] = sorted(pending_reasons)
                item["security_alert_pending"] = True
            previous_security = item.get("security_review")
            if not isinstance(previous_security, dict):
                previous_security = None
            current_security = _security_snapshot(row, timestamp)
            item["security_review_checked_this_run"] = current_security is not None
            item["security_alert_this_run"] = False
            item["security_alert_reasons"] = []
            item["security_new_risk_flags"] = []
            if current_security is not None:
                critical_reasons = _critical_security_revocation_reasons(current_security)
                if critical_reasons:
                    was_revoked = item.get("recommendation_revoked") is True
                    prior_reasons = {
                        value.strip()
                        for value in str(item.get("recommendation_revoked_reason") or "").split("；")
                        if value.strip()
                    }
                    newly_revoked_reasons = [reason for reason in critical_reasons if reason not in prior_reasons]
                    item["recommendation_revoked"] = True
                    revoked_identities.add(identity)
                    item["recommendation_revoked_reason"] = "；".join(critical_reasons)
                    item.setdefault("recommendation_revoked_at", timestamp)
                    item["recommendation_revoked_this_run"] = not was_revoked or bool(newly_revoked_reasons)
                    if item["recommendation_revoked_this_run"]:
                        item["security_alert_reasons"].extend(
                            "推荐资格撤销：" + reason for reason in newly_revoked_reasons or critical_reasons
                        )
                        item["security_alert_this_run"] = True
                previous_flags = set(previous_security.get("risk_flags") or []) if previous_security else set()
                current_flags = set(current_security.get("risk_flags") or [])
                current_flag_ids = {
                    _risk_flag_identity(value) for value in current_flags
                }
                legacy_risk_identity_rebased = False
                if previous_security and isinstance(previous_security.get("risk_flags"), list):
                    # Recompute from source labels so legacy generic IDs migrate
                    # without replaying every unchanged risk as a new alert.
                    previous_flag_ids = {
                        _risk_flag_identity(value) for value in previous_flags
                    }
                elif previous_security:
                    # Without the old raw labels, old IDs may be provider-generic
                    # or absent. Re-baseline once and explicitly report the
                    # comparison gap instead of guessing which risks are new.
                    previous_flag_ids = set(current_flag_ids)
                    legacy_risk_identity_rebased = True
                else:
                    previous_flag_ids = set()
                new_flag_ids = current_flag_ids - previous_flag_ids if previous_security else set()
                previous_severity_by_id: dict[str, int] = {}
                current_severity_by_id: dict[str, int] = {}
                severity_comparable = bool(
                    previous_security
                    and isinstance(previous_security.get("risk_flags"), list)
                )
                if severity_comparable:
                    for value in previous_flags:
                        risk_id = _risk_flag_identity(value)
                        previous_severity_by_id[risk_id] = max(
                            previous_severity_by_id.get(risk_id, 0), _risk_flag_severity(value)
                        )
                    for value in current_flags:
                        risk_id = _risk_flag_identity(value)
                        current_severity_by_id[risk_id] = max(
                            current_severity_by_id.get(risk_id, 0), _risk_flag_severity(value)
                        )
                severity_upgrades = {
                    risk_id for risk_id, severity in current_severity_by_id.items()
                    if severity > previous_severity_by_id.get(risk_id, 0)
                }
                alert_flag_ids = new_flag_ids | severity_upgrades
                new_flags = sorted(
                    value for value in current_flags
                    if _risk_flag_identity(value) in alert_flag_ids
                )
                alert_reasons = list(item.get("security_alert_reasons") or [])
                if legacy_risk_identity_rebased:
                    alert_reasons.append(
                        "历史安全快照缺少原始风险标记，无法准确比较新增风险；本轮已重建风险身份基线"
                    )
                if new_flags:
                    alert_reasons.append("新增安全风险标记：" + "；".join(new_flags[:6]))
                previous_invalid = set(previous_security.get("invalid_fields") or []) if previous_security else set()
                current_invalid = set(current_security.get("invalid_fields") or [])
                new_invalid = sorted(current_invalid - previous_invalid) if previous_security else []
                if new_invalid:
                    alert_reasons.append(
                        "安全数据质量异常（不是已确认的持仓比例/集中度测量）：" + "、".join(new_invalid[:8])
                    )
                if previous_security:
                    old_permissions = previous_security.get("permissions") or {}
                    new_permissions = current_security.get("permissions") or {}
                    old_ave = old_permissions.get("ave_permissions") or {}
                    new_ave = new_permissions.get("ave_permissions") or {}
                    dangerous_methods = (
                        "cannot_buy", "cannot_sell_all", "has_black_method", "has_mint_method",
                        "hidden_owner", "can_take_back_ownership", "external_call", "selfdestruct",
                    )
                    newly_enabled = [
                        key for key in dangerous_methods
                        if isinstance(new_ave, dict) and _enabled(new_ave.get(key))
                        and not (isinstance(old_ave, dict) and _enabled(old_ave.get(key)))
                    ]
                    if newly_enabled:
                        alert_reasons.append("合约危险权限新增/启用：" + "、".join(newly_enabled))
                    for key, label in (
                        ("rugcheck_mint_authority_revoked", "Mint Authority"),
                        ("rugcheck_freeze_authority_revoked", "Freeze Authority"),
                    ):
                        if old_permissions.get(key) is True and new_permissions.get(key) is False:
                            alert_reasons.append(f"{label} 从已撤销变为仍存在/未知")
                    if old_permissions.get("rugcheck_metadata_mutable") is False and _enabled(new_permissions.get("rugcheck_metadata_mutable")):
                        alert_reasons.append("代币元数据从不可变变为可变")
                    old_honeypot = old_permissions.get("honeypot_is_result") or {}
                    new_honeypot = new_permissions.get("honeypot_is_result") or {}
                    if isinstance(old_honeypot, dict) and isinstance(new_honeypot, dict):
                        if old_honeypot.get("is_honeypot") is False and new_honeypot.get("is_honeypot") is True:
                            alert_reasons.append("Honeypot 检测由否变为是")
                    old_score = _finite(previous_security.get("ave_risk_score_pct"))
                    new_score = _finite(current_security.get("ave_risk_score_pct"))
                    if old_score is not None and new_score is not None:
                        if old_score < 70 <= new_score:
                            alert_reasons.append(f"AVE 风险评分跨过项目警戒线：{old_score:.1f}→{new_score:.1f}/100")
                        elif new_score - old_score >= 20:
                            alert_reasons.append(f"AVE 风险评分明显上升：{old_score:.1f}→{new_score:.1f}/100")
                if previous_security and previous_security.get("complete") and not current_security.get("complete"):
                    alert_reasons.append("安全复核完整性下降：上一轮完整，本轮关键字段不完整")
                old_source = previous_security.get("contract_source_status") if previous_security else None
                new_source = current_security.get("contract_source_status")
                if old_source == "verified_open_source" and new_source in {"unverified_or_closed", "unknown"}:
                    alert_reasons.append("合约源码状态不再维持已验证开源")
                # Compare address-level AVE holder snapshots only with complete coverage.
                # A rank change alone is not proof of a sale; require material position drops.
                old_permissions = (previous_security or {}).get("permissions") or {}
                new_permissions = current_security.get("permissions") or {}
                old_holders = old_permissions.get("ave_top_holders")
                new_holders = new_permissions.get("ave_top_holders")
                old_status = old_permissions.get("ave_holder_distribution_status")
                new_status = new_permissions.get("ave_holder_distribution_status")
                old_top10 = _finite(old_permissions.get("ave_top10_holder_percent"))
                new_top10 = _finite(new_permissions.get("ave_top10_holder_percent"))
                if (old_status == "complete" and new_status == "complete"
                        and isinstance(old_holders, list) and isinstance(new_holders, list)
                        and len(old_holders) >= 10 and len(new_holders) >= 10):
                    old_by_address = {
                        str(holder.get("address") or "").strip().lower(): _finite(holder.get("percent"))
                        for holder in old_holders if isinstance(holder, dict) and holder.get("address")
                    }
                    new_by_address = {
                        str(holder.get("address") or "").strip().lower(): _finite(holder.get("percent"))
                        for holder in new_holders if isinstance(holder, dict) and holder.get("address")
                    }
                    material_exits = []
                    for address, old_pct in old_by_address.items():
                        if old_pct is None or old_pct < 1.0:
                            continue
                        new_pct = new_by_address.get(address)
                        # A holder missing from the provider's top-20 list may
                        # simply have fallen in rank; that is not proof of selling.
                        # Only compare the same address when it is present in both snapshots.
                        if new_pct is not None and old_pct - new_pct >= max(1.0, old_pct * 0.50):
                            material_exits.append((address, old_pct, new_pct))
                    exit_weight = sum(old_pct - new_pct for _, old_pct, new_pct in material_exits)
                    if len(material_exits) >= 2 and exit_weight >= 5.0:
                        alert_reasons.append(
                            f"⚠️ 疑似多名大户集中减仓/退出前20：{len(material_exits)}个地址，"
                            f"可见持仓占比合计减少约{exit_weight:.1f}个百分点；需结合链上卖出交易复核"
                        )
                    elif len(material_exits) == 1 and exit_weight >= 8.0:
                        alert_reasons.append(
                            f"⚠️ 单一大户持仓占比显著下降约{exit_weight:.1f}个百分点；疑似减仓，需链上交易复核"
                        )
                    if old_top10 is not None and new_top10 is not None:
                        concentration_drop = old_top10 - new_top10
                        if concentration_drop >= 8.0:
                            alert_reasons.append(
                                f"⚠️ 前十经济持有人集中度下降{concentration_drop:.1f}个百分点；"
                                "可能是大户减仓/筹码分散，需核实交易与持有人口径"
                            )
                item["security_review"] = current_security
                item["security_review_status"] = "本轮已取得新安全复核"
                item["security_new_risk_flags"] = new_flags
                item["security_alert_reasons"] = alert_reasons
                item["top_holder_exit_this_run"] = item.get("top_holder_exit_this_run") is True or any(
                    "大户" in reason or "前十经济持有人集中度" in reason for reason in alert_reasons
                )
                item["security_alert_this_run"] = bool(alert_reasons) or item.get("creator_sell_this_run") is True
                pending_reasons = set(item.get("security_alert_pending_reasons") or [])
                pending_reasons.update(alert_reasons)
                pending_observed_risks = set(item.get("security_alert_pending_observed_risks") or [])
                if legacy_risk_identity_rebased:
                    pending_observed_risks.update(current_flags)
                else:
                    pending_observed_risks.update(new_flags)
                item["security_alert_pending_reasons"] = sorted(pending_reasons)
                item["security_alert_pending_observed_risks"] = sorted(pending_observed_risks)
                item["security_alert_pending"] = bool(pending_reasons or pending_observed_risks)
                if item["security_alert_pending"]:
                    if not was_security_alert_pending or not prior_security_alert_event_id:
                        event_material = json.dumps(
                            [identity[0], identity[1], _pool_identity(item)[2], timestamp,
                             sorted(pending_reasons), sorted(pending_observed_risks)],
                            ensure_ascii=False, separators=(",", ":"),
                        )
                        item["security_alert_pending_event_id"] = hashlib.sha256(
                            event_material.encode("utf-8")
                        ).hexdigest()
                    else:
                        item["security_alert_pending_event_id"] = prior_security_alert_event_id
                else:
                    item.pop("security_alert_pending_event_id", None)
            else:
                item["security_review_checked_this_run"] = False
                item["security_review_status"] = (
                    "本轮未取得新安全复核；仅保留历史记录，不代表当前安全"
                    if previous_security else "尚无有效安全基线"
                )
            price = _finite(row.get("price_usd"))
            item["price_checked_this_run"] = price is not None and price > 0
            _update_forward_horizons(item, price if price is not None and price > 0 else None, timestamp)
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
                previous_liquidity = _finite(item.get("current_liquidity_usd"))
                previous_checked_at = item.get("last_checked_at")
                item["current_liquidity_usd"] = liquidity
                baseline_liquidity = _finite(item.get("entry_liquidity_usd"))
                if baseline_liquidity is not None and baseline_liquidity > 0:
                    item["liquidity_change_pct"] = round((liquidity / baseline_liquidity - 1) * 100, 2)
                else:
                    item["liquidity_change_pct"] = None
                if previous_liquidity is not None and previous_liquidity > 0 and isinstance(previous_checked_at, str):
                    try:
                        previous_time = datetime.fromisoformat(previous_checked_at.replace("Z", "+00:00"))
                        current_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                        if previous_time.tzinfo is None:
                            previous_time = previous_time.replace(tzinfo=timezone.utc)
                        if current_time.tzinfo is None:
                            current_time = current_time.replace(tzinfo=timezone.utc)
                        interval_minutes = (current_time - previous_time).total_seconds() / 60
                        if 0 < interval_minutes <= 15:
                            interval_change = (liquidity / previous_liquidity - 1) * 100
                            item["liquidity_interval_minutes"] = round(interval_minutes, 2)
                            item["liquidity_interval_change_pct"] = round(interval_change, 2)
                            if interval_change <= -30:
                                item["liquidity_alert_this_run"] = True
                                item["liquidity_alert_reason"] = f"短时间流动性下降{abs(interval_change):.1f}%（{interval_minutes:.1f}分钟内）"
                                liquidity_pending_reason = "流动性警报：" + item["liquidity_alert_reason"]
                                pending_reasons = {
                                    value for value in (item.get("security_alert_pending_reasons") or [])
                                    if isinstance(value, str) and value
                                }
                                pending_reasons.add(liquidity_pending_reason)
                                item["security_alert_pending_reasons"] = sorted(pending_reasons)
                                item["security_alert_pending"] = True
                                if not was_security_alert_pending or not prior_security_alert_event_id:
                                    event_material = json.dumps(
                                        [identity[0], identity[1], timestamp,
                                         sorted(pending_reasons),
                                         sorted(item.get("security_alert_pending_observed_risks") or [])],
                                        ensure_ascii=False, separators=(",", ":"),
                                    )
                                    item["security_alert_pending_event_id"] = hashlib.sha256(
                                        event_material.encode("utf-8")
                                    ).hexdigest()
                                else:
                                    item["security_alert_pending_event_id"] = prior_security_alert_event_id
                                # A rapid-liquidity event is a new append-only
                                # follow-up message. Keep it pending even if an
                                # earlier frozen security message is still retrying.
                                pending_reasons = set(item.get("security_alert_pending_reasons") or [])
                                pending_reasons.add("独立流动性事件：" + item["liquidity_alert_reason"])
                                item["security_alert_pending_reasons"] = sorted(pending_reasons)
                                item["security_alert_pending"] = True
                    except (TypeError, ValueError, OverflowError):
                        pass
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
            elif item.get("liquidity_alert_this_run"):
                item["status"] = "流动性快速撤出预警"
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
        if item.get("recommendation_revoked"):
            item["status_before_revocation"] = item.get("status")
            item["status"] = "已撤销推荐资格"
        # Migrate legacy pending alerts that predate event IDs. The identity
        # excludes the scan timestamp so a failed retry keeps the same event.
        if item.get("security_alert_pending") is True and not (
            isinstance(item.get("security_alert_pending_event_id"), str)
            and item.get("security_alert_pending_event_id")
        ):
            event_material = json.dumps(
                [
                    identity[0], identity[1], _pool_identity(item)[2],
                    sorted({value for value in (item.get("security_alert_pending_reasons") or []) if isinstance(value, str) and value}),
                    sorted({value for value in (item.get("security_alert_pending_observed_risks") or []) if isinstance(value, str) and value}),
                ],
                ensure_ascii=False, separators=(",", ":"),
            )
            item["security_alert_pending_event_id"] = hashlib.sha256(
                event_material.encode("utf-8")
            ).hexdigest()
        output.append(item)

    existing_pool_identities = {_pool_identity(item) for item in output}
    legacy_token_identities = {
        token_identity(item.get("chain"), item.get("token_address"))
        for item in output if not _pool_identity(item)[2]
    }
    newly_tracked = 0
    for candidate in new_recommendations or []:
        if not isinstance(candidate, dict):
            continue
        chain, address = candidate.get("chain"), candidate.get("token_address")
        if not chain or not address:
            continue
        identity = token_identity(chain, address)
        raw_pool = str(candidate.get("pair_address") or candidate.get("pair") or candidate.get("pool_address") or "").strip()
        pool_identity = (
            identity[0], identity[1],
            normalize_chain_address(identity[0], raw_pool) if raw_pool else "",
        )
        # Contract-level revocations remain global to the mint. Tracking,
        # however, is pool-specific. An ambiguous legacy token-only row blocks
        # new pool rows until it can be safely migrated on a single-pool scan.
        if identity in revoked_identities or identity in legacy_token_identities:
            continue
        if pool_identity in existing_pool_identities:
            continue
        if not raw_pool and any(key[:2] == identity for key in existing_pool_identities):
            continue
        price = _finite(candidate.get("price_usd"))
        liquidity = _finite(candidate.get("liquidity_usd"))
        security_baseline = _security_snapshot(candidate, timestamp)
        evidence_snapshot = _recommendation_evidence(candidate, security_baseline, liquidity, timestamp)
        output.append({
            "chain": str(chain).lower(),
            "token_address": str(address),
            "token_symbol": candidate.get("token_symbol"),
            "token_name": candidate.get("token_name"),
            "creator_address": candidate.get("creator_address"),
            "pool_address": raw_pool or None,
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
            "forward_horizons": {},
            "recommendation_evidence": evidence_snapshot,
            "security_review": security_baseline,
            "security_review_checked_this_run": security_baseline is not None,
            "security_review_status": (
                "已取得首次安全基线" if security_baseline
                else "尚无有效安全基线"
            ),
            "security_alert_this_run": False,
            "security_alert_reasons": [],
            "recommendation_revoked": False,
            "recommendation_revoked_this_run": False,
            "recommendation_revoked_reason": None,
            "recommendation_revoked_at": None,
            "security_new_risk_flags": [],
            "liquidity_alert_this_run": False,
            "liquidity_alert_reason": None,
            "liquidity_interval_change_pct": None,
            "liquidity_interval_minutes": None,
            "checked_this_run": False,
            "price_checked_this_run": price is not None and price > 0,
            "attempted_this_run": False,
            "last_checked_at": None,
            "last_attempt_at": None,
        })
        existing_pool_identities.add(pool_identity)
        if not raw_pool:
            legacy_token_identities.add(identity)
        newly_tracked += 1

    # Keep recent history bounded, but never evict an undelivered security alert.
    # Pending rows may temporarily take the total above 500; they are removed only
    # after Telegram confirms delivery and the acknowledgement is persisted.
    recent = output[-500:]
    recent_ids = {
        _pool_identity(item)
        for item in recent if isinstance(item, dict)
    }
    older_pending = [
        item for item in output[:-500]
        if isinstance(item, dict)
        and item.get("security_alert_pending")
        and _pool_identity(item) not in recent_ids
    ]
    output = older_pending + recent
    state = {
        "schema_version": 2,
        "updated_at": timestamp,
        "recommendations": output,
        "revoked_identities": [
            {"chain": chain, "token_address": address}
            for chain, address in sorted(revoked_identities)
        ],
    }
    _atomic_write_json(path, state)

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
        "revoked_count": sum(1 for item in output if item.get("recommendation_revoked")),
        "revoked_this_run_count": sum(1 for item in output if item.get("recommendation_revoked_this_run")),
        "revoked_identities": [
            {"chain": chain, "token_address": address}
            for chain, address in sorted(revoked_identities)
        ],
        "records": records_for_report,
        "forward_performance": _forward_horizon_summary(output),
        "outcome_attribution": _outcome_attribution(output),
        "adverse_outcome_diagnostics": _adverse_outcome_diagnostics(output),
        "note": "固定期限结果只统计窗口内真实取得的池价代理；错过窗口单独计数，缺失不补零。它不是钱包真实成交盈亏，也不代表可复制收益。",
    }

def acknowledge_security_alerts(path: Path, sent_events: list[Any] | set[Any]) -> int:
    """Acknowledge only the exact event snapshot Telegram confirmed as delivered."""
    events_by_identity: dict[tuple[str, str], list[dict[str, Any]]] = {}
    legacy_identities: set[tuple[str, str]] = set()
    for value in sent_events:
        if isinstance(value, dict):
            identity = token_identity(value.get("chain"), value.get("token_address"))
            event_id = value.get("event_id")
            if identity[0] and identity[1] and isinstance(event_id, str) and event_id:
                events_by_identity.setdefault(identity, []).append({
                    "event_id": event_id,
                    "pending_reasons": {
                        item for item in value.get("pending_reasons", []) if isinstance(item, str)
                    } if isinstance(value.get("pending_reasons"), (list, tuple, set)) else set(),
                    "observed_risks": {
                        item for item in value.get("observed_risks", []) if isinstance(item, str)
                    } if isinstance(value.get("observed_risks"), (list, tuple, set)) else set(),
                })
        elif isinstance(value, tuple) and len(value) == 2 and all(
            isinstance(part, str) and part for part in value
        ):
            legacy_identities.add((value[0].strip().lower(), value[1].strip()))
        elif isinstance(value, str) and value:
            chain, separator, address = value.partition(":")
            if separator and chain.strip() and address.strip():
                legacy_identities.add(token_identity(chain, address))
    if not events_by_identity and not legacy_identities:
        return 0

    state = _load(path)
    recommendations = state.get("recommendations")
    if not isinstance(recommendations, list):
        return 0
    acknowledged = 0
    sent_at = datetime.now(timezone.utc).isoformat()
    for item in recommendations:
        if not isinstance(item, dict) or not item.get("security_alert_pending"):
            continue
        identity = token_identity(item.get("chain"), item.get("token_address"))
        current_event_id = item.get("security_alert_pending_event_id")
        if identity in events_by_identity:
            matching = [
                event for event in events_by_identity[identity]
                if event["event_id"] == current_event_id
            ]
            if not matching:
                continue
            sent_reasons = set().union(*(event["pending_reasons"] for event in matching))
            sent_risks = set().union(*(event["observed_risks"] for event in matching))
            current_reasons = {
                value for value in (item.get("security_alert_pending_reasons") or [])
                if isinstance(value, str)
            }
            current_risks = {
                value for value in (item.get("security_alert_pending_observed_risks") or [])
                if isinstance(value, str)
            }
            remaining_reasons = current_reasons - sent_reasons
            remaining_risks = current_risks - sent_risks
            item["security_alert_pending_reasons"] = sorted(remaining_reasons)
            item["security_alert_pending_observed_risks"] = sorted(remaining_risks)
            item["security_alert_pending"] = bool(remaining_reasons or remaining_risks)
            if not item["security_alert_pending"]:
                item.pop("security_alert_pending_event_id", None)
            item["security_alert_last_sent_at"] = sent_at
            acknowledged += 1
        elif identity in legacy_identities and not current_event_id:
            # Legacy identity-only acknowledgements are safe only for rows without
            # event-scoped snapshots. They must not clear a newer event.
            item["security_alert_pending"] = False
            item["security_alert_pending_reasons"] = []
            item["security_alert_pending_observed_risks"] = []
            item["security_alert_last_sent_at"] = sent_at
            acknowledged += 1
    if acknowledged:
        state["updated_at"] = sent_at
        _atomic_write_json(path, state)
    return acknowledged
