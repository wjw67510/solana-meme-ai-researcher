from __future__ import annotations

import json
import math
from statistics import median
from pathlib import Path
from typing import Any

from meme_researcher.identity import EVM_CHAINS, normalize_chain_address


def _wallet_identity(chain: Any, address: Any) -> str:
    """Normalize EVM hex wallet casing while preserving exact non-EVM address strings."""
    chain_name = str(chain or "").strip().lower()
    value = str(address or "").strip()
    if chain_name in EVM_CHAINS and value.lower().startswith("0x"):
        return value.lower()
    return value


def load_cross_token_wallet_history(path: Path, *, history_limit: int | None = None) -> dict[str, Any]:
    """Load valid JSONL wallet observations while isolating malformed rows."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return {"status": "no_wallet_history", "rows": [], "malformed_rows": 0, "lines_read": 0}
    except (OSError, UnicodeError):
        return {"status": "history_unavailable", "rows": [], "malformed_rows": 0, "lines_read": 0}
    if history_limit is not None:
        lines = lines[-max(0, int(history_limit)):] if history_limit > 0 else []
    rows: list[dict[str, Any]] = []
    malformed = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            malformed += 1
            continue
        if isinstance(row, dict):
            rows.append(row)
        else:
            malformed += 1
    return {
        "status": "observed" if rows else ("malformed_only" if malformed else "no_wallet_history"),
        "rows": rows,
        "malformed_rows": malformed,
        "lines_read": len(lines),
    }


def record_cross_token_early_buyers(
    path: Path,
    observations: list[dict[str, Any]],
    *,
    history_limit: int = 20000,
    repeat_threshold: int = 2,
) -> dict[str, Any]:
    """Persist exact early-buyer wallet appearances across distinct chain/token launches.

    Only explicit wallet addresses from provider-classified buy swaps within the
    first five minutes are accepted. This is recurrence tracking, not a PnL or
    smart-money label.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    history = load_cross_token_wallet_history(path, history_limit=history_limit)
    prior: list[dict[str, Any]] = history["rows"]

    valid: list[dict[str, Any]] = []
    seen_current: set[tuple[str, str, str]] = set()
    def _ts(row: dict[str, Any]) -> float:
        try:
            return float(row.get("first_buy_timestamp"))
        except (TypeError, ValueError):
            return float("inf")

    for row in sorted(observations, key=_ts):
        chain = str(row.get("chain") or "").strip().lower()
        token = normalize_chain_address(chain, row.get("token_address"))
        wallet = str(row.get("wallet_address") or "").strip()
        scan = str(row.get("scan_id") or "").strip()
        try:
            timestamp = float(row.get("first_buy_timestamp"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not chain or not token or not wallet or not scan or not math.isfinite(timestamp) or timestamp <= 0:
            continue
        wallet = _wallet_identity(chain, wallet)
        key = (chain, token, wallet)
        if key in seen_current:
            continue
        seen_current.add(key)
        valid.append({
            "scan_id": scan, "chain": chain, "token_address": token,
            "wallet_address": wallet, "first_buy_timestamp": timestamp,
            "launchpad": str(row.get("launchpad") or "") or None,
            "price_observed_at": _finite_positive(row.get("price_observed_at")),
            "entry_price_usd": _finite_positive(row.get("entry_price_usd")),
            "direct_funders": sorted({
                normalize_chain_address(chain, str(x).strip())
                for x in (row.get("direct_funders") if isinstance(row.get("direct_funders"), list) else [])
                if str(x).strip()
            }),
        })

    # Deduplicate re-runs of the same scan/token/wallet; preserve prior observations.
    known = {
        (
            str(row.get("chain") or "").strip().lower(),
            normalize_chain_address(row.get("chain"), row.get("token_address")),
            _wallet_identity(row.get("chain"), row.get("wallet_address")),
        )
        for row in prior
        if row.get("chain") and row.get("token_address") and row.get("wallet_address")
    }
    new_rows = [
        row for row in valid
        if (row["chain"], row["token_address"], row["wallet_address"]) not in known
    ]
    if new_rows:
        prior.extend(new_rows)
        prior = prior[-history_limit:]
        with path.open("w", encoding="utf-8") as stream:
            for row in prior:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    # Wallet identity is chain-scoped: equal address strings on different
    # networks are not the same account (notably Solana base58 vs EVM hex).
    by_wallet: dict[tuple[str, str], set[str]] = {}
    for row in prior:
        chain = str(row.get("chain") or "").strip().lower()
        wallet = _wallet_identity(chain, row.get("wallet_address"))
        token = normalize_chain_address(chain, row.get("token_address"))
        if wallet and chain and token:
            by_wallet.setdefault((chain, wallet), set()).add(token)

    current_wallets = {(row["chain"], row["wallet_address"]) for row in valid}
    profiles = []
    for chain, wallet in current_wallets:
        launches = sorted(by_wallet.get((chain, wallet), set()))
        if len(launches) >= repeat_threshold:
            profiles.append({
                "chain": chain,
                "wallet_address": wallet,
                "distinct_launch_count": len(launches),
                "launches": [{"chain": chain, "token_address": token} for token in launches[-10:]],
            })
    profiles.sort(key=lambda item: (-item["distinct_launch_count"], item["chain"], item["wallet_address"]))
    return {
        "status": "observed" if valid else "no_early_buyer_observations",
        "current_early_buyer_wallets": len(current_wallets),
        "new_wallet_observations": len(new_rows),
        "repeat_wallet_count": len(profiles),
        "repeat_wallets": profiles[:50],
        "history_rows_retained": len(prior),
        "history_limit": history_limit,
        "history_malformed_rows_skipped": history["malformed_rows"],
        "note": "跨币重复出现仅代表同一公开地址在多个新币前5分钟买入记录中出现；不代表盈利、共同控制或未来表现。没有完整成交/持仓与固定期限价格数据，不计算胜率或收益率。",
    }




def _finite_number(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None



def _finite_positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0 or number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def update_wallet_forward_performance(
    path: Path,
    current_results: list[dict[str, Any]],
    *,
    observed_at: float,
    horizons: dict[str, int] | None = None,
    grace_seconds: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Attach fixed-horizon token-price observations to early-buyer appearances.

    Entry is the scanner's first available pool price, NOT the wallet's execution
    price. Outcomes are therefore token-price proxies, not wallet PnL.
    """
    horizons = horizons or {"5m": 300, "15m": 900, "1h": 3600, "6h": 21600}
    grace_seconds = grace_seconds or {"5m": 300, "15m": 900, "1h": 1800, "6h": 7200}
    history = load_cross_token_wallet_history(path)
    rows = history["rows"]
    if history["status"] == "history_unavailable":
        return {"status": "history_unavailable", "wallet_samples": {}, "matched_updates": 0,
                "malformed_history_rows": history["malformed_rows"]}
    if not rows:
        return {"status": history["status"], "wallet_samples": {}, "matched_updates": 0,
                "malformed_history_rows": history["malformed_rows"]}
    try:
        observed_timestamp = float(observed_at)
    except (TypeError, ValueError, OverflowError):
        observed_timestamp = float("nan")
    observation_time_valid = math.isfinite(observed_timestamp) and observed_timestamp > 0

    prices: dict[tuple[str, str], float] = {}
    for item in current_results:
        chain = str(item.get("chain") or "").lower()
        token = normalize_chain_address(chain, item.get("token_address"))
        price = _finite_positive(item.get("price_usd"))
        if chain and token and price is not None:
            prices[(chain, token)] = price

    updated = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        chain = str(row.get("chain") or "").lower()
        token = normalize_chain_address(chain, row.get("token_address"))
        entry_at = _finite_positive(row.get("price_observed_at"))
        entry_price = _finite_positive(row.get("entry_price_usd"))
        if not chain or not token or entry_at is None or entry_price is None:
            continue
        current_price = prices.get((chain, token))
        if current_price is None or not observation_time_valid:
            continue
        for label, seconds in horizons.items():
            forward = row.get("forward_returns")
            if isinstance(forward, dict) and forward.get(label) is not None:
                continue
            grace = int(grace_seconds.get(label, seconds))
            elapsed = observed_timestamp - entry_at
            if elapsed < seconds or elapsed > seconds + grace:
                continue
            value = (current_price / entry_price - 1.0) * 100.0
            if not math.isfinite(value):
                continue
            value = round(value, 4)
            if not isinstance(row.get("forward_returns"), dict):
                row["forward_returns"] = {}
            row["forward_returns"][label] = {
                "return_pct": value,
                "elapsed_seconds": round(elapsed, 1),
                "observed_at": observed_timestamp,
                "status": "observed",
            }
            updated += 1

    # Persist only when a horizon observation was actually matched.
    if updated:
        path.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
            encoding="utf-8",
        )

    by_wallet: dict[tuple[str, str], dict[str, list[float]]] = {}
    seen_performance: set[tuple[str, str, str, str]] = set()
    invalid_forward_observations = 0
    for row in rows:
        chain = str(row.get("chain") or "").strip().lower()
        wallet = _wallet_identity(chain, row.get("wallet_address"))
        if not wallet:
            continue
        token = normalize_chain_address(chain, row.get("token_address"))
        entry_at = _finite_positive(row.get("price_observed_at"))
        if not chain or not token or entry_at is None:
            continue
        for label, seconds in horizons.items():
            sample_key = (wallet, chain, token, label)
            result = (row.get("forward_returns") or {}).get(label)
            if not isinstance(result, dict) or result.get("status") != "observed" or sample_key in seen_performance:
                continue
            value = _finite_number(result.get("return_pct"))
            result_at = _finite_positive(result.get("observed_at"))
            elapsed = _finite_positive(result.get("elapsed_seconds"))
            try:
                grace = int(grace_seconds.get(label, seconds))
            except (TypeError, ValueError, OverflowError):
                grace = -1
            actual_elapsed = result_at - entry_at if result_at is not None else None
            valid_timing = (
                elapsed is not None
                and result_at is not None
                and grace >= 0
                and seconds <= elapsed <= seconds + grace
                and actual_elapsed is not None
                and seconds <= actual_elapsed <= seconds + grace
                and abs(actual_elapsed - elapsed) <= 2.0
            )
            if value is None or value < -100.0 or not valid_timing:
                invalid_forward_observations += 1
                continue
            seen_performance.add(sample_key)
            by_wallet.setdefault((chain, wallet), {}).setdefault(label, []).append(value)

    profiles: dict[str, Any] = {}
    for (chain, wallet), horizon_data in by_wallet.items():
        # Composite keys prevent same-text addresses on different chains from
        # being merged into one wallet's performance history.
        profile_key = f"{chain}:{wallet}"
        profiles[profile_key] = {"chain": chain, "wallet_address": wallet, "horizons": {}}
        for label, values in horizon_data.items():
            profiles[profile_key]["horizons"][label] = {
                "sample_count": len(values),
                "average_token_return_pct": round(sum(values) / len(values), 3),
                "median_token_return_pct": round(median(values), 3),
                "positive_sample_count": sum(value > 0 for value in values),
                "negative_sample_count": sum(value < 0 for value in values),
                "flat_sample_count": sum(value == 0 for value in values),
                "positive_rate_pct": round(sum(value > 0 for value in values) / len(values) * 100, 1),
                "best_observed_token_return_pct": round(max(values), 3),
                "worst_observed_token_return_pct": round(min(values), 3),
                "evidence_grade": "PRELIMINARY" if len(values) < 5 else "OBSERVED_5_PLUS",
            }
    # Backward-compatible address-only aliases are emitted only when the
    # address occurs on exactly one chain. If the same text exists on multiple
    # chains, no ambiguous legacy alias is created.
    wallets_by_address: dict[str, list[tuple[str, dict[str, list[float]]]]] = {}
    for (chain, wallet), horizon_data in by_wallet.items():
        wallets_by_address.setdefault(wallet, []).append((chain, horizon_data))
    for wallet, entries in wallets_by_address.items():
        if len(entries) == 1:
            _chain, horizon_data = entries[0]
            profiles[wallet] = {
                label: profiles[f"{_chain}:{wallet}"]["horizons"][label]
                for label in horizon_data
            }

    return {
        "status": "observed" if by_wallet else "awaiting_horizon_data",
        "wallets_with_horizon_data": len(by_wallet),
        "matched_updates": updated,
        "malformed_history_rows": history["malformed_rows"],
        "invalid_forward_observations": invalid_forward_observations,
        "wallet_samples": profiles,
        "note": "统计的是代币池价代理表现，不是钱包真实成交盈亏；中位数、正负样本数与极值用于展示分布，不代表可复制收益。只有固定期限窗口内取得有效价格才记样本；缺失价格不补零；不足5个样本标记为初步观察。",
    }




def attach_wallet_track_records(
    repeat_wallets: list[dict[str, Any]],
    wallet_samples: dict[str, Any],
) -> list[dict[str, Any]]:
    """Attach chain-scoped fixed-horizon token-price history to repeat early buyers.

    These are scanner-observed token price proxies, not wallet execution PnL,
    proof of skill, or a recommendation signal.
    """
    samples = wallet_samples if isinstance(wallet_samples, dict) else {}
    enriched: list[dict[str, Any]] = []
    for profile in repeat_wallets if isinstance(repeat_wallets, list) else []:
        if not isinstance(profile, dict):
            continue
        chain = str(profile.get("chain") or "").strip().lower()
        wallet = _wallet_identity(chain, profile.get("wallet_address"))
        if not chain or not wallet:
            continue
        history = samples.get(f"{chain}:{wallet}")
        if not isinstance(history, dict):
            history = {}
        horizons = history.get("horizons")
        if not isinstance(horizons, dict):
            horizons = {}
        valid_horizons: dict[str, dict[str, Any]] = {}
        for label, values in horizons.items():
            if not isinstance(values, dict):
                continue
            try:
                count = int(values.get("sample_count"))
                average = _finite_number(values.get("average_token_return_pct"))
                median_value = _finite_number(values.get("median_token_return_pct"))
                positive_rate = _finite_number(values.get("positive_rate_pct"))
            except (TypeError, ValueError, OverflowError):
                continue
            if isinstance(values.get("sample_count"), bool) or count < 1:
                continue
            if average is None or median_value is None or positive_rate is None or not 0 <= positive_rate <= 100:
                continue
            valid_horizons[str(label)] = {
                "sample_count": count,
                "average_token_return_pct": average,
                "median_token_return_pct": median_value,
                "positive_rate_pct": positive_rate,
                "evidence_grade": "PRELIMINARY" if count < 5 else "OBSERVED_5_PLUS",
            }
        enriched.append({
            **profile,
            "historical_price_track_record_status": "observed" if valid_horizons else "no_valid_horizon_history",
            "historical_price_track_record": valid_horizons,
            "interpretation": "跨币重复早期买家地址可用于调查线索；固定期限价格是扫描器观察到的池价代理，不是该钱包实际成交盈亏，也不证明其具备预测能力。",
        })
    return enriched


def _solana_base58_decoded_length(value: str) -> int | None:
    """Return the decoded byte length for a Base58 string, or None if malformed."""
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    if not value or any(char not in alphabet for char in value):
        return None
    number = 0
    for char in value:
        number = number * 58 + alphabet.index(char)
    leading_zero_bytes = len(value) - len(value.lstrip("1"))
    significant_bytes = (number.bit_length() + 7) // 8
    return leading_zero_bytes + significant_bytes


def _valid_association_address(chain: str, address: Any) -> bool:
    """Accept only valid-length public wallet/token addresses for supported chains."""
    value = str(address or "").strip()
    if chain in {"ethereum", "eth", "bsc", "base"}:
        return len(value) == 42 and value[:2].lower() == "0x" and all(ch in "0123456789abcdefABCDEF" for ch in value[2:])
    if chain == "solana":
        return 32 <= len(value) <= 44 and _solana_base58_decoded_length(value) == 32
    return False


def build_cross_token_association_graph(
    observations: list[dict[str, Any]],
    *,
    minimum_wallets_per_funder: int = 2,
    maximum_clusters: int = 50,
) -> dict[str, Any]:
    """Build conservative wallet links from explicit direct pre-buy funding edges.

    A funder-to-wallet edge is evidence of a transfer, not proof of common control.
    Clusters are scoped by exact chain and token to avoid cross-chain/address mixing.
    """
    if isinstance(minimum_wallets_per_funder, bool) or not isinstance(minimum_wallets_per_funder, int) or minimum_wallets_per_funder < 2:
        raise ValueError("minimum_wallets_per_funder must be an integer >= 2")
    if isinstance(maximum_clusters, bool) or not isinstance(maximum_clusters, int) or not 1 <= maximum_clusters <= 500:
        raise ValueError("maximum_clusters must be an integer between 1 and 500")

    valid_rows = []
    invalid_observation_rows = 0
    invalid_funder_addresses = 0
    by_funder: dict[tuple[str, str], set[str]] = {}
    token_funders: dict[tuple[str, str], dict[str, set[str]]] = {}

    for row in observations:
        if not isinstance(row, dict):
            invalid_observation_rows += 1
            continue
        chain = str(row.get("chain") or "").strip().lower()
        token = normalize_chain_address(chain, row.get("token_address"))
        wallet = _wallet_identity(chain, row.get("wallet_address"))
        if not _valid_association_address(chain, token) or not _valid_association_address(chain, wallet):
            invalid_observation_rows += 1
            continue
        valid_rows.append(row)
        direct_funders = row.get("direct_funders")
        if not isinstance(direct_funders, list):
            continue
        for raw_funder in direct_funders:
            funder = normalize_chain_address(chain, raw_funder)
            if not _valid_association_address(chain, funder):
                invalid_funder_addresses += 1
                continue
            if funder == wallet:
                continue
            by_funder.setdefault((chain, funder), set()).add(wallet)
            token_funders.setdefault((chain, token), {}).setdefault(funder, set()).add(wallet)

    clusters = []
    for (chain, funder), wallets in by_funder.items():
        if len(wallets) < minimum_wallets_per_funder:
            continue
        clusters.append({
            "chain": chain,
            "funder_wallet": funder,
            "recipient_wallet_count": len(wallets),
            "recipient_wallets": sorted(wallets)[:25],
            "evidence": "explicit_direct_native_transfer_to_early_buyer",
            "interpretation": "共同直接资金来源；不证明钱包由同一人控制，也不证明存在操纵",
        })
    clusters.sort(key=lambda x: (-x["recipient_wallet_count"], x["chain"], x["funder_wallet"]))

    repeated_co_buy_groups = []
    for (chain, token), funders in token_funders.items():
        for funder, recipients in funders.items():
            if len(recipients) < minimum_wallets_per_funder:
                continue
            repeated_co_buy_groups.append({
                "chain": chain,
                "token_address": token,
                "funder_wallet": funder,
                "wallets": sorted(recipients)[:25],
                "wallet_count": len(recipients),
                "evidence": "same_explicit_funder_and_same_token_early_buyer_cohort",
            })
    repeated_co_buy_groups.sort(key=lambda x: (-x["wallet_count"], x["chain"], x["token_address"], x["funder_wallet"]))
    return {
        "status": "observed" if clusters or repeated_co_buy_groups else "no_verified_shared_funding_links",
        "direct_funder_clusters": clusters[:maximum_clusters],
        "same_token_early_buyer_groups": repeated_co_buy_groups[:maximum_clusters],
        "cluster_count": len(clusters),
        "same_token_group_count": len(repeated_co_buy_groups),
        "invalid_observation_rows": invalid_observation_rows,
        "invalid_funder_addresses": invalid_funder_addresses,
        "note": "只使用明确解码的直接原生币转账作为资金边；未追踪多跳资金路径。共同资金来源仅是链上关联线索，不等于共同控制、团队身份或恶意协同行为。时间相近、金额相似不会自动建立关系。",
    }
