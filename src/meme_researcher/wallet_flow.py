from __future__ import annotations

from collections import defaultdict
from typing import Any

from .identity import normalize_chain_address


def _is_fast_discovery_target(row: dict[str, Any]) -> bool:
    """Prioritize genuinely fresh launch and professional-board discoveries for swap sampling.

    This is a queue priority only, not a recommendation signal. Known stale ages
    (>2h) are kept in the ordinary rotating backlog; unknown ages are not inferred.
    """
    ages = []
    for key in ("pool_age_hours", "token_age_hours", "ave_listing_age_hours"):
        value = row.get(key)
        if value is None or value == "" or isinstance(value, bool):
            continue
        try:
            age = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if age >= 0 and age < float("inf"):
            ages.append(age)
    if ages and min(ages) > 2:
        return False

    if any(row.get(key) is True for key in (
        "gecko_new_pool", "gmgn_trending", "launchpad_discovered",
        "binance_web3_trending", "coinwings_homepage_listed",
    )):
        return True
    topics = row.get("ave_source_topics")
    if isinstance(topics, list) and {str(topic).strip().lower() for topic in topics} & {"new", "gainer"}:
        return True
    boards = row.get("binance_web3_boards")
    if isinstance(boards, list) and any(
        str(board).strip().lower() in {
            "newest_5m", "trending_5m", "smart_money_inflow_5m",
            "new", "newest", "trending", "smart_money_inflow",
        }
        for board in boards
    ):
        return True
    return False


def _number(value: Any) -> float | None:
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError, OverflowError):
        return None


def select_wallet_flow_targets(
    candidates: list[dict[str, Any]],
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Diversify expensive wallet-flow sampling across liquidity, freshness and activity.

    This selects evidence-collection targets only; it never changes recommendation scores.
    Missing/invalid metrics rank below observed values and booleans are not numbers.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")

    def metric(row: dict[str, Any], key: str) -> float | None:
        value = row.get(key)
        if value is None or value == "" or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if number != number or abs(number) == float("inf") or number < 0:
            return None
        return number

    rows = []
    seen = set()
    for row in candidates:
        if not isinstance(row, dict):
            continue
        chain = str(row.get("chain") or "").strip().lower()
        address = str(row.get("token_address") or "").strip()
        if not chain or not address:
            continue
        # Pool swaps and liquidity are pool-scoped. A single token mint may
        # trade on several independent pools; never let one pool suppress another.
        raw_pool = str(row.get("pair_address") or row.get("pool_address") or "").strip()
        pool_identity = (
            normalize_chain_address(chain, raw_pool)
            if raw_pool
            else f"unscoped:{normalize_chain_address(chain, address)}"
        )
        identity = (chain, normalize_chain_address(chain, address), pool_identity)
        if identity in seen:
            continue
        seen.add(identity)
        rows.append(row)

    def ranked(key: str, lower_is_better: bool = False, secondary: str | None = None):
        def sort_key(row: dict[str, Any]):
            primary = metric(row, key)
            secondary_value = metric(row, secondary) if secondary else None
            primary_rank = (-primary if lower_is_better else primary) if primary is not None else float("-inf")
            secondary_rank = secondary_value if secondary_value is not None else float("-inf")
            return (int(_is_fast_discovery_target(row)), primary_rank, secondary_rank, str(row.get("token_address") or "").lower(), str(row.get("pair_address") or row.get("pool_address") or "").lower())
        return sorted(rows, key=sort_key, reverse=True)

    # Reserve one slot for each independent discovery lens before filling the rest.
    ranked_sets = [
        ranked("liquidity_usd", secondary="volume_24h_usd"),
        ranked("pool_age_hours", lower_is_better=True, secondary="liquidity_usd"),
        ranked("buyers_5m", secondary="buys_5m"),
    ]
    selected = []
    selected_ids = set()
    for group in ranked_sets:
        for row in group:
            chain = str(row.get("chain") or "").strip().lower()
            raw_pool = str(row.get("pair_address") or row.get("pool_address") or "").strip()
            identity = (
                chain,
                normalize_chain_address(chain, row.get("token_address")),
                normalize_chain_address(chain, raw_pool) if raw_pool
                else f"unscoped:{normalize_chain_address(chain, row.get('token_address'))}",
            )
            if identity not in selected_ids:
                selected.append(row)
                selected_ids.add(identity)
                break
        if len(selected) >= limit:
            return selected[:limit]

    for row in ranked("buyers_5m", secondary="volume_5m_usd"):
        chain = str(row.get("chain") or "").strip().lower()
        raw_pool = str(row.get("pair_address") or row.get("pool_address") or "").strip()
        identity = (
            chain,
            normalize_chain_address(chain, row.get("token_address")),
            normalize_chain_address(chain, raw_pool) if raw_pool
            else f"unscoped:{normalize_chain_address(chain, row.get('token_address'))}",
        )
        if identity not in selected_ids:
            selected.append(row)
            selected_ids.add(identity)
        if len(selected) >= limit:
            break
    return selected[:limit]


def _same_wallet_address(left: Any, right: Any) -> bool:
    """Compare EVM addresses case-insensitively while preserving Solana base58 case."""
    a, b = str(left or "").strip(), str(right or "").strip()
    if not a or not b:
        return False
    is_evm_a = len(a) == 42 and a[:2].lower() == "0x" and all(ch in "0123456789abcdefABCDEF" for ch in a[2:])
    is_evm_b = len(b) == 42 and b[:2].lower() == "0x" and all(ch in "0123456789abcdefABCDEF" for ch in b[2:])
    return a.lower() == b.lower() if is_evm_a and is_evm_b else a == b


def _liquidity_horizon_diagnostics(
    observations: list[dict[str, float]], launch_ts: float
) -> dict[str, Any]:
    """Summarize observed liquidity drawdown at fixed post-launch horizons.

    The baseline is the first valid post-launch snapshot, not a claimed launch-time
    reserve. A horizon is observed only when a real snapshot falls inside its grace
    window; missing windows are never filled with zero.
    """
    windows = {"5m": (300, 300), "15m": (900, 600), "1h": (3600, 1800), "6h": (21600, 3600)}
    if not observations:
        return {
            label: {
                "status": "pending",
                "target_seconds": target,
                "grace_seconds": grace,
                "baseline_status": "missing",
                "note": "缺少有效流动性快照；不补零、不推断流动性安全",
            }
            for label, (target, grace) in windows.items()
        }
    baseline_amount = observations[0]["liquidity_usd"]
    diagnostics: dict[str, Any] = {}
    for label, (target, grace) in windows.items():
        deadline = launch_ts + target + grace
        candidate = next(
            (row for row in observations if launch_ts + target <= row["timestamp"] <= deadline),
            None,
        )
        if candidate is None:
            latest = observations[-1]["timestamp"]
            diagnostics[label] = {
                "status": "missed_window" if latest > deadline else "pending",
                "target_seconds": target,
                "grace_seconds": grace,
                "observed_through_seconds": round(latest - launch_ts, 1),
                "baseline_liquidity_usd": baseline_amount,
                "note": "未取得该固定窗口内的有效快照；不补零、不将缺失解释为安全",
            }
            continue
        elapsed_rows = [row for row in observations if launch_ts <= row["timestamp"] <= candidate["timestamp"]]
        peak = max(row["liquidity_usd"] for row in elapsed_rows)
        trough = min(row["liquidity_usd"] for row in elapsed_rows)
        current = candidate["liquidity_usd"]
        diagnostics[label] = {
            "status": "observed",
            "target_seconds": target,
            "grace_seconds": grace,
            "elapsed_seconds": round(candidate["timestamp"] - launch_ts, 1),
            "observed_at_timestamp": candidate["timestamp"],
            "baseline_liquidity_usd": baseline_amount,
            "observed_liquidity_usd": current,
            "change_from_first_observation_pct": round((current / baseline_amount - 1) * 100, 2) if baseline_amount > 0 else None,
            "max_peak_to_trough_drawdown_pct": round((trough / peak - 1) * 100, 2) if peak > 0 else None,
            "peak_liquidity_usd": peak,
            "trough_liquidity_usd": trough,
            "measure": "observed_pool_liquidity_not_withdrawable_owner_balance",
            "note": "基准为首次有效快照而非真实开盘储备；池流动性变化不单独证明撤池或恶意行为",
        }
    return diagnostics



def _build_risk_timeline(
    swaps: list[dict[str, Any]],
    liquidity: list[dict[str, float]],
    price_observations: list[dict[str, Any]],
    launch_ts: float,
    creator_wallet: str | None,
    early_buyer_wallets: set[str],
) -> dict[str, Any]:
    """Align timestamped price, liquidity and verified sell observations.

    Coincidence windows are descriptive only; they do not establish causation,
    owner control, or complete market coverage.
    """
    events: list[dict[str, Any]] = []
    for source, rows, value_key in (
        ("liquidity", liquidity, "liquidity_usd"),
        ("price", price_observations, "price_usd"),
    ):
        previous: dict[str, float] | None = None
        for row in sorted(rows, key=lambda item: _number(item.get("timestamp")) or 0):
            timestamp = _number(row.get("timestamp"))
            value = _number(row.get(value_key))
            if timestamp is None or value is None or timestamp < launch_ts:
                continue
            if source == "price" and value <= 0:
                continue
            if source == "liquidity" and value < 0:
                continue
            change_pct = None
            interval_seconds = None
            if previous is not None:
                interval_seconds = timestamp - previous["timestamp"]
                if previous["value"] > 0 and 0 <= interval_seconds <= 900:
                    change_pct = round((value / previous["value"] - 1) * 100, 2)
            is_drop = change_pct is not None and change_pct <= -30
            events.append({
                "timestamp": timestamp,
                "seconds_since_launch": round(timestamp - launch_ts, 1),
                "source": source,
                "event_type": f"{source}_drop" if is_drop else f"{source}_snapshot",
                value_key: value,
                "change_pct_from_previous_snapshot": change_pct,
                "interval_seconds": round(interval_seconds, 1) if interval_seconds is not None else None,
            })
            previous = {"timestamp": timestamp, "value": value}

    creator = str(creator_wallet or "").strip()
    for row in swaps:
        if row.get("_side") != "sell":
            continue
        wallet = str(row.get("_wallet") or "").strip()
        is_creator = bool(creator and wallet == creator)
        is_early_buyer = wallet in early_buyer_wallets
        if not is_creator and not is_early_buyer:
            continue
        timestamp = row.get("_ts")
        if not isinstance(timestamp, (int, float)):
            continue
        roles = []
        if is_creator:
            roles.append("creator")
        if is_early_buyer:
            roles.append("early_buyer")
        events.append({
            "timestamp": timestamp,
            "seconds_since_launch": round(timestamp - launch_ts, 1),
            "source": "verified_pool_swap",
            "event_type": "creator_sell" if is_creator else "early_buyer_sell",
            "wallet_address": wallet,
            "token_amount": row.get("_delta"),
            "roles": roles,
        })

    events.sort(key=lambda item: (item["timestamp"], item["source"], item["event_type"]))
    drop_events = [event for event in events if event["event_type"] in {"liquidity_drop", "price_drop"}]
    associations = []
    for drop in drop_events:
        nearby = [
            event for event in events
            if event is not drop and abs(event["timestamp"] - drop["timestamp"]) <= 300
            and event["event_type"] in {"creator_sell", "early_buyer_sell", "liquidity_drop", "price_drop"}
        ]
        associations.append({
            "drop_event_type": drop["event_type"],
            "drop_timestamp": drop["timestamp"],
            "window_seconds": 300,
            "nearby_events": [
                {"event_type": event["event_type"], "timestamp": event["timestamp"],
                 "seconds_from_drop": round(event["timestamp"] - drop["timestamp"], 1)}
                for event in nearby
            ],
        })
    return {
        "status": "observed" if events else "no_timestamped_events",
        "events": events[-100:],
        "coincidence_checks": associations[-50:],
        "counts": {
            "price_snapshots": sum(event["source"] == "price" for event in events),
            "liquidity_snapshots": sum(event["source"] == "liquidity" for event in events),
            "verified_early_buyer_sells": sum(event["event_type"] == "early_buyer_sell" for event in events),
            "verified_creator_sells": sum(event["event_type"] == "creator_sell" for event in events),
            "price_drop_events": sum(event["event_type"] == "price_drop" for event in events),
            "liquidity_drop_events": sum(event["event_type"] == "liquidity_drop" for event in events),
        },
        "note": "仅对带时间戳的价格/流动性快照和明确分类的池内卖出做时间邻近检查；5分钟内同时出现不证明因果。缺失数据不代表没有风险或没有卖出。",
    }


def _wash_trade_diagnostics(valid: list[dict[str, Any]]) -> dict[str, Any]:
    """Conservatively flag same-wallet round trips; never label them proven wash trading."""
    by_wallet: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_signature_wallet: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in valid:
        by_wallet[row["_wallet"]].append(row)
        signature = str(row.get("signature") or row.get("tx_signature") or row.get("transaction_signature") or "").strip()
        if signature:
            by_signature_wallet[(signature, row["_wallet"])].add(row["_side"])

    atomic_round_trips = sum(
        1 for sides in by_signature_wallet.values() if {"buy", "sell"}.issubset(sides)
    )
    rapid_round_trips = []
    for wallet, rows in by_wallet.items():
        buys = [row for row in rows if row["_side"] == "buy"]
        sells = [row for row in rows if row["_side"] == "sell"]
        for buy in buys:
            candidates = [
                sell for sell in sells
                if 0 <= sell["_ts"] - buy["_ts"] <= 30
                and 0.90 <= sell["_delta"] / buy["_delta"] <= 1.10
                and str(sell.get("signature") or sell.get("tx_signature") or sell.get("transaction_signature") or "")
                    != str(buy.get("signature") or buy.get("tx_signature") or buy.get("transaction_signature") or "")
            ]
            if candidates:
                sell = min(candidates, key=lambda row: row["_ts"])
                rapid_round_trips.append({
                    "wallet": wallet,
                    "buy_timestamp": buy["_ts"],
                    "sell_timestamp": sell["_ts"],
                    "latency_seconds": round(sell["_ts"] - buy["_ts"], 2),
                    "buy_token_amount": round(buy["_delta"], 12),
                    "sell_token_amount": round(sell["_delta"], 12),
                    "token_amount_match_pct": round(min(buy["_delta"], sell["_delta"]) / max(buy["_delta"], sell["_delta"]) * 100, 2),
                })
                break

    unique_wallets = len(by_wallet)
    suspicious_wallets = len({item["wallet"] for item in rapid_round_trips})
    flags = []
    if atomic_round_trips:
        flags.append("发现同一钱包在同一交易签名内同时出现买卖事件，需核验是否为原子往返")
    if rapid_round_trips:
        flags.append("发现同一钱包30秒内近似数量买入后卖出，可能是快速往返或套利，不足以单独证明刷量")
    if not valid:
        status = "UNKNOWN"
    elif not any(row["_side"] == "sell" for row in valid):
        status = "INSUFFICIENT_SELL_EVIDENCE"
    elif atomic_round_trips or suspicious_wallets >= 2:
        status = "SUSPICIOUS_SELF_ROUND_TRIPS"
    elif suspicious_wallets == 1:
        status = "LIMITED_SELF_ROUND_TRIP_PATTERN"
    else:
        status = "NO_PATTERN_OBSERVED"

    return {
        "status": status,
        "atomic_same_wallet_buy_sell_signatures": atomic_round_trips,
        "rapid_same_wallet_round_trips_30s": len(rapid_round_trips),
        "wallets_with_rapid_round_trips": suspicious_wallets,
        "wallets_observed": unique_wallets,
        "rapid_round_trip_examples": rapid_round_trips[:10],
        "matched_wallet_pair_patterns": "unavailable_without_decoded_counterparty_or_token_transfer_edges",
        "circular_flow_patterns": "unavailable_without_decoded_token_transfer_graph",
        "flags": flags,
        "note": "这是保守的同钱包往返线索，不等于已证实洗量；正常套利或快速止损也可能产生类似模式。未观察到模式不代表没有刷量。",
    }


def assess_turnover_quality(window: dict[str, Any]) -> dict[str, Any]:
    """Classify turnover conservatively; inconsistent or malformed evidence stays unknown."""
    unknown = {
        "status": "UNKNOWN", "transactions": None, "unique_wallets": None,
        "transactions_per_wallet": None,
        "flags": ["交易窗口数据缺失、矛盾或格式异常，无法判断换手质量"],
        "note": "缺失或矛盾数据不得视为安全，也不得作为真实买盘证据。",
    }
    if not isinstance(window, dict):
        return unknown

    def finite(value: Any) -> float | None:
        if value is None or value == "" or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if number == number and abs(number) != float("inf") else None

    def count(key: str) -> int | None:
        number = finite(window.get(key))
        if number is None or number < 0 or not number.is_integer():
            return None
        return int(number)

    transactions = count("transactions")
    buys = count("buy_transactions")
    sells = count("sell_transactions")
    buyers = count("independent_buyers")
    sellers = count("independent_sellers")
    if None in (transactions, buys, sells, buyers, sellers):
        return {**unknown, "transactions": transactions,
                "flags": ["交易笔数或独立买卖钱包数缺失/无效，不能给出正面换手结论"]}

    # The aggregate counts must describe one coherent observation window.
    if (transactions != buys + sells or buyers > buys or sellers > sells
            or transactions < 0):
        return {**unknown, "transactions": transactions,
                "flags": ["交易总数与买卖笔数/独立钱包数互相矛盾，拒绝正面分类"]}

    # The producer always emits these fields. A missing or malformed emitted
    # metric is not equivalent to a genuinely absent optional signal.
    if "repeat_buyer_rate_pct" not in window:
        return {**unknown, "transactions": transactions,
                "flags": ["重复买家比例缺失，无法验证参与广度"]}
    repeat_rate = finite(window.get("repeat_buyer_rate_pct"))
    if repeat_rate is None or not 0 <= repeat_rate <= 100:
        return {**unknown, "transactions": transactions,
                "flags": ["重复买家比例格式无效或超出0至100范围"]}
    concentration = window.get("token_amount_concentration")
    if not isinstance(concentration, dict) or "top1_share_pct" not in concentration:
        return {**unknown, "transactions": transactions,
                "flags": ["买入集中度数据缺失或结构异常"]}
    top_share = finite(concentration.get("top1_share_pct"))
    if top_share is None or not 0 <= top_share <= 100:
        return {**unknown, "transactions": transactions,
                "flags": ["买入集中度数值无效或超出0至100范围"]}
    net_buy = finite(window.get("net_buy_token_amount"))
    ratio = finite(window.get("buy_sell_amount_ratio"))
    if ((repeat_rate is not None and not 0 <= repeat_rate <= 100)
            or (top_share is not None and not 0 <= top_share <= 100)
            or (ratio is not None and ratio < 0)
            or (net_buy is not None and net_buy < 0 and ratio is not None and ratio >= 1)
            or (net_buy is not None and net_buy > 0 and ratio is not None and ratio < 1)
            or (net_buy == 0 and ratio is not None and ratio != 1)):
        return {**unknown, "transactions": transactions,
                "flags": ["比例、净买入与买卖金额方向存在异常或矛盾，拒绝正面分类"]}

    if "wallets" not in window:
        return {**unknown, "transactions": transactions,
                "flags": ["钱包地址并集缺失，无法交叉核验独立参与人数"]}
    raw_wallets = window.get("wallets")
    if not isinstance(raw_wallets, list) or any(
        not isinstance(item, str) or not item.strip() for item in raw_wallets
    ):
        return {**unknown, "transactions": transactions,
                "flags": ["钱包地址列表格式异常，拒绝正面分类"]}
    # Solana base58 addresses are case-sensitive; never lowercase wallet identities.
    wallets = {item.strip() for item in raw_wallets}
    unique_wallets = len(wallets) if wallets is not None else None
    if unique_wallets is not None and unique_wallets < max(buyers, sellers):
        return {**unknown, "transactions": transactions, "unique_wallets": unique_wallets,
                "flags": ["钱包地址数量少于独立买家/卖家计数，证据互相矛盾"]}

    tx_per_wallet = round(transactions / unique_wallets, 2) if unique_wallets else None
    flags = []
    if transactions >= 20 and unique_wallets is not None and unique_wallets <= 3:
        flags.append("交易笔数较多但独立钱包极少，存在循环交易/刷量调查线索")
    if repeat_rate is not None and repeat_rate >= 50:
        flags.append("重复买家比例偏高，新增参与者不足")
    if top_share is not None and top_share >= 50:
        flags.append("买入代币数量高度集中，换手广度不足")
    if ratio is not None and ratio < 0.8:
        flags.append("卖出代币数量明显超过买入，成交活跃但资金方向偏空")
    if net_buy is not None and net_buy <= 0:
        flags.append("可观察窗口净买入代币量不为正")

    complete = (transactions > 0 and buyers > 0 and sellers > 0 and buys > 0
                and sells > 0 and net_buy is not None and ratio is not None)
    if not complete:
        status = "INCOMPLETE"
    elif len(flags) >= 2:
        status = "LOW_QUALITY_TURNOVER"
    elif not flags and buyers >= 5 and sellers >= 2 and net_buy > 0 and ratio >= 1:
        status = "BROAD_PARTICIPATION"
    else:
        status = "MIXED"
    return {
        "status": status, "transactions": transactions, "buy_transactions": buys,
        "sell_transactions": sells, "independent_buyers": buyers,
        "independent_sellers": sellers, "unique_wallets": unique_wallets,
        "transactions_per_wallet": tx_per_wallet,
        "repeat_buyer_rate_pct": repeat_rate, "top_buyer_token_share_pct": top_share,
        "net_buy_token_amount": net_buy, "buy_sell_amount_ratio": ratio, "flags": flags,
        "note": "钱包地址数量不等于独立控制人数；高交易笔数不证明有机需求。需结合资金来源、交易对手及完整时间序列复核。本诊断不单独触发买入。",
    }


def select_wallet_flow_scan_targets(
    candidates_by_chain: dict[str, list[dict[str, Any]]],
    request_limit: int = 3,
    scan_slot: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Interleave and rotate chain/token samples under one shared provider budget.

    This is collection scheduling only. It does not change wallet-flow scoring or
    recommendation eligibility. Deferred candidates remain available next scan.
    """
    if isinstance(request_limit, bool) or not isinstance(request_limit, int) or not 1 <= request_limit <= 12:
        raise ValueError("request_limit must be an integer between 1 and 12")
    if isinstance(scan_slot, bool) or not isinstance(scan_slot, int) or scan_slot < 0:
        raise ValueError("scan_slot must be a non-negative integer")

    chains = ("solana", "bsc", "base", "ethereum")
    start = scan_slot % len(chains)
    chain_order = chains[start:] + chains[:start]
    def interleave_group(priority: bool) -> list[dict[str, Any]]:
        rotated: dict[str, list[dict[str, Any]]] = {}
        for chain in chain_order:
            raw_rows = candidates_by_chain.get(chain)
            rows = [
                row for row in raw_rows
                if isinstance(row, dict) and _is_fast_discovery_target(row) is priority
            ] if isinstance(raw_rows, list) else []
            if rows:
                # Rotate within each priority tier so a busy chain cannot starve
                # other new/gainer/new-pool discoveries across successive scans.
                offset = scan_slot % len(rows)
                rotated[chain] = rows[offset:] + rows[:offset]
            else:
                rotated[chain] = []
        queue: list[dict[str, Any]] = []
        max_depth = max((len(rows) for rows in rotated.values()), default=0)
        for depth in range(max_depth):
            for chain in chain_order:
                rows = rotated[chain]
                if depth < len(rows):
                    queue.append(rows[depth])
        return queue

    # AVE New/Gainer, GeckoTerminal new pools and GMGN trending discoveries get first access
    # to the bounded wallet-flow budget; the remaining backlog still rotates.
    queue = interleave_group(True) + interleave_group(False)
    return queue[:request_limit], queue[request_limit:]


def analyze_early_wallet_flow(
    transactions: list[dict[str, Any]],
    launch_timestamp: int | float,
    launch_slot: int | None = None,
    creator_wallet: str | None = None,
    liquidity_observations: list[dict[str, Any]] | None = None,
    price_observations: list[dict[str, Any]] | None = None,
    feed_coverage_complete: bool = False,
) -> dict[str, Any]:
    """Analyze normalized, explicitly classified pool swaps; never infer sells from transfers.

    Each transaction may contain timestamp, slot, wallet_address, side ("buy"/"sell"),
    token_delta (positive token quantity), and optional decoded native_transfers.
    Legacy buyer_wallet + positive token_delta rows without side remain buy observations.
    """
    launch_ts = _number(launch_timestamp)
    if launch_ts is None:
        raise ValueError("launch_timestamp must be a finite Unix timestamp")

    valid: list[dict[str, Any]] = []
    valid_rows_before_dedup = 0
    duplicate_swap_events_removed = 0
    unkeyed_swap_rows_retained = 0
    invalid_trade_rows = 0
    seen_swap_events: set[tuple[str, str, str]] = set()
    for tx in transactions:
        if isinstance(tx, dict) and "_invalid_trade_rows" in tx:
            marker_count = tx.get("_invalid_trade_rows")
            if isinstance(marker_count, int) and not isinstance(marker_count, bool) and marker_count > 0:
                invalid_trade_rows += marker_count
            else:
                invalid_trade_rows += 1
            continue
        if not isinstance(tx, dict) or tx.get("error"):
            continue
        timestamp = _number(tx.get("timestamp"))
        slot = _number(tx.get("slot"))
        wallet = str(tx.get("wallet_address") or tx.get("buyer_wallet") or tx.get("seller_wallet") or "").strip()
        delta = _number(tx.get("token_delta"))
        side = str(tx.get("side") or "buy").strip().lower()
        if side not in {"buy", "sell"}:
            continue
        if timestamp is None or timestamp < launch_ts or not wallet or delta is None or delta <= 0:
            continue
        valid_rows_before_dedup += 1
        signature = str(tx.get("signature") or tx.get("tx_signature") or tx.get("transaction_signature") or "").strip()
        event_id = str(tx.get("event_id") or tx.get("swap_id") or "").strip()
        event_index = tx.get("log_index")
        if event_index is None:
            event_index = tx.get("event_index")
        if event_index is None:
            event_index = tx.get("swap_index")
        if event_id:
            event_key = ("event_id", signature, event_id)
        elif signature and event_index is not None:
            event_key = ("signature_index", signature, str(event_index))
        else:
            event_key = None
            unkeyed_swap_rows_retained += 1
        if event_key is not None:
            if event_key in seen_swap_events:
                duplicate_swap_events_removed += 1
                continue
            seen_swap_events.add(event_key)
        raw_volume_usd = tx.get("volume_usd")
        volume_usd = None if isinstance(raw_volume_usd, bool) else _number(raw_volume_usd)
        if volume_usd is not None and volume_usd <= 0:
            volume_usd = None
        valid.append({**tx, "_ts": timestamp, "_slot": int(slot) if slot is not None else None,
                      "_wallet": wallet, "_delta": delta, "_side": side, "_volume_usd": volume_usd})
    valid.sort(key=lambda row: (row["_ts"], row["_slot"] or 0))
    observed_timestamps = [row["_ts"] for row in valid]
    observation_coverage = {
        "source_rows_received": len(transactions),
        "valid_swap_rows_before_dedup": valid_rows_before_dedup,
        "unique_swap_rows_counted": len(valid),
        "duplicate_swap_events_removed": duplicate_swap_events_removed,
        "valid_rows_without_stable_event_id_retained": unkeyed_swap_rows_retained,
        "invalid_trade_rows_rejected": invalid_trade_rows,
        "evidence_status": "INCOMPLETE" if invalid_trade_rows else "OBSERVED",
        "first_observed_trade_timestamp": min(observed_timestamps) if observed_timestamps else None,
        "last_observed_trade_timestamp": max(observed_timestamps) if observed_timestamps else None,
        "observed_trade_span_seconds": round(max(observed_timestamps) - min(observed_timestamps), 2) if len(observed_timestamps) >= 2 else None,
        "coverage_note": "仅说明本次接口返回并被识别的成交记录；近期成交接口可能截断或漏掉早期事件，不能据此证明完整覆盖整个1/3/5分钟窗口。",
    }

    def window(seconds: int, end_timestamp: float | None = None) -> dict[str, Any]:
        if end_timestamp is None:
            rows = [row for row in valid if 0 <= row["_ts"] - launch_ts <= seconds]
        else:
            # Rolling windows end at the latest observed swap; callers must also
            # check observation freshness and provider coverage before acting.
            rows = [row for row in valid if end_timestamp - seconds <= row["_ts"] <= end_timestamp]
        buy_rows = [row for row in rows if row["_side"] == "buy"]
        sell_rows = [row for row in rows if row["_side"] == "sell"]

        def by_wallet(source: list[dict[str, Any]]) -> dict[str, float]:
            values: dict[str, float] = defaultdict(float)
            for row in source:
                values[row["_wallet"]] += row["_delta"]
            return values

        buy_wallet_amounts = by_wallet(buy_rows)
        sell_wallet_amounts = by_wallet(sell_rows)
        buy_wallet_tx_counts: dict[str, int] = defaultdict(int)
        for row in buy_rows:
            buy_wallet_tx_counts[row["_wallet"]] += 1
        repeat_buyers = sum(1 for count in buy_wallet_tx_counts.values() if count > 1)
        repeat_buy_transactions = sum(max(0, count - 1) for count in buy_wallet_tx_counts.values())

        def concentration(values: dict[str, float]) -> dict[str, Any]:
            total = sum(values.values())
            if total <= 0:
                return {"top1_share_pct": None, "top3_share_pct": None, "hhi": None,
                        "largest_wallet_share_pct": None}
            shares = [value / total for value in values.values()]
            return {
                "top1_share_pct": round(max(shares) * 100, 2),
                "top3_share_pct": round(sum(sorted(shares, reverse=True)[:3]) * 100, 2),
                "hhi": round(sum(share * share for share in shares), 4),
                "largest_wallet_share_pct": round(max(shares) * 100, 2),
            }

        buy_amount = sum(row["_delta"] for row in buy_rows)
        sell_amount = sum(row["_delta"] for row in sell_rows)
        buyers = set(buy_wallet_amounts)
        sellers = set(sell_wallet_amounts)
        return {
            "transactions": len(rows),
            "buy_transactions": len(buy_rows),
            "sell_transactions": len(sell_rows),
            "independent_buyers": len(buyers),
            "independent_sellers": len(sellers),
            "repeat_buyers": repeat_buyers,
            "repeat_buy_transactions": repeat_buy_transactions,
            "repeat_buyer_rate_pct": round(repeat_buyers / len(buyers) * 100, 2) if buyers else None,
            "wallets": sorted(buyers | sellers),
            "buy_token_amount": round(buy_amount, 12),
            "sell_token_amount": round(sell_amount, 12),
            "buy_volume_usd_observed": round(sum(row["_volume_usd"] for row in buy_rows if row["_volume_usd"] is not None), 2) if any(row["_volume_usd"] is not None for row in buy_rows) else None,
            "sell_volume_usd_observed": round(sum(row["_volume_usd"] for row in sell_rows if row["_volume_usd"] is not None), 2) if any(row["_volume_usd"] is not None for row in sell_rows) else None,
            "volume_usd_observed_swaps": sum(row["_volume_usd"] is not None for row in rows),
            "volume_usd_missing_swaps": sum(row["_volume_usd"] is None for row in rows),
            "volume_usd_coverage_pct": round(sum(row["_volume_usd"] is not None for row in rows) / len(rows) * 100, 2) if rows else None,
            "volume_usd_coverage_status": "complete" if rows and all(row["_volume_usd"] is not None for row in rows) else "partial" if any(row["_volume_usd"] is not None for row in rows) else "unavailable",
            "net_buy_volume_usd": round(sum(row["_volume_usd"] for row in buy_rows) - sum(row["_volume_usd"] for row in sell_rows), 2) if rows and all(row["_volume_usd"] is not None for row in rows) and buy_rows and sell_rows else None,
            "buy_sell_volume_usd_ratio": round(sum(row["_volume_usd"] for row in buy_rows) / sum(row["_volume_usd"] for row in sell_rows), 4) if rows and all(row["_volume_usd"] is not None for row in rows) and buy_rows and sell_rows and sum(row["_volume_usd"] for row in sell_rows) > 0 else None,
            "net_buy_token_amount": round(buy_amount - sell_amount, 12),
            "buy_sell_amount_ratio": round(buy_amount / sell_amount, 4) if sell_amount > 0 else (None if buy_amount <= 0 else "no_observed_sells"),
            "buy_transaction_concentration": concentration({wallet: float(count) for wallet, count in buy_wallet_tx_counts.items()}),
            "token_amount_concentration": concentration(buy_wallet_amounts),
            "seller_token_amount_concentration": concentration(sell_wallet_amounts),
            "concentration_note": "集中度只描述可见买入笔数/代币数量分布，不代表钱包属于同一人，也不等于持仓集中度。",
            "flow_note": "买卖数量按数据源明确标记的池内 swap 方向统计；不把普通转账推断为卖出。",
        }

    all_buyers = {row["_wallet"] for row in valid if row["_side"] == "buy"}
    earliest_slot = launch_slot
    if earliest_slot is None:
        slots = [row["_slot"] for row in valid if row["_slot"] is not None]
        earliest_slot = min(slots) if slots else None
    early_observed_slots = []
    if earliest_slot is not None:
        early_observed_slots = sorted({
            row["_wallet"] for row in valid
            if row["_side"] == "buy" and row["_slot"] is not None
            and 0 <= row["_slot"] - earliest_slot <= 2
        })
    sniper_slots = early_observed_slots if launch_slot is not None else None

    creator_funded: set[str] = set()
    funder_to_buyers: dict[str, set[str]] = defaultdict(set)
    seen_native_transfer_edges: set[tuple[Any, ...]] = set()
    for row in valid:
        if row["_side"] != "buy":
            continue
        for transfer in row.get("native_transfers") or []:
            if not isinstance(transfer, dict):
                continue
            source = str(transfer.get("source") or "").strip()
            destination = str(transfer.get("destination") or "").strip()
            amount = _number(transfer.get("amount"))
            transfer_timestamp = _number(transfer.get("timestamp"))
            signature = str(transfer.get("signature") or "").strip()
            # Funding edges are security evidence only when they are traceable
            # to a transaction and demonstrably precede the associated buy.
            # The Solana RPC adapter supplies both fields; incomplete fixture or
            # provider payloads must not create creator/shared-funder links.
            if (
                not source
                or not _same_wallet_address(destination, row["_wallet"])
                or amount is None
                or amount <= 0
                or transfer_timestamp is None
                or transfer_timestamp > row["_ts"]
                or transfer_timestamp < row["_ts"] - 86400
                or not signature
            ):
                continue
            edge_key = (
                signature, source, destination,
                str(transfer.get("lamports") or ""),
                round(amount, 12),
                transfer_timestamp,
            )
            if edge_key in seen_native_transfer_edges:
                continue
            seen_native_transfer_edges.add(edge_key)
            # Normalize to the same identity used by the observed swap rows.
            # EVM address case-insensitivity is only for matching; downstream
            # cohort joins must use row["_wallet"], not the provider's raw casing.
            matched_buyer = row["_wallet"]
            funder_to_buyers[source].add(matched_buyer)
            if creator_wallet and _same_wallet_address(source, creator_wallet):
                creator_funded.add(matched_buyer)

    shared_funders = {
        funder: sorted(wallets) for funder, wallets in funder_to_buyers.items()
        if len(wallets) >= 2
    }

    # Link later sells to the exact wallets observed buying in the first five minutes.
    # This is address-level continuity, not proof of common ownership or intent.
    first_five_minute_buys: dict[str, dict[str, float]] = {}
    for row in valid:
        if row["_side"] != "buy" or row["_ts"] - launch_ts > 300:
            continue
        entry = first_five_minute_buys.setdefault(
            row["_wallet"], {"first_buy_timestamp": row["_ts"], "buy_token_amount": 0.0}
        )
        entry["first_buy_timestamp"] = min(entry["first_buy_timestamp"], row["_ts"])
        entry["buy_token_amount"] += row["_delta"]

    early_buyer_repeat_buyers = []
    early_buyer_rebuy_after_sell = []
    for wallet, buy_data in first_five_minute_buys.items():
        wallet_rows = [row for row in valid if row["_wallet"] == wallet]
        wallet_buys = [row for row in wallet_rows if row["_side"] == "buy"]
        wallet_sells = [row for row in wallet_rows if row["_side"] == "sell"]
        if len(wallet_buys) > 1:
            early_buyer_repeat_buyers.append({
                "wallet_address": wallet,
                "buy_transactions": len(wallet_buys),
                "repeat_buy_transactions": len(wallet_buys) - 1,
                "first_buy_timestamp": min(row["_ts"] for row in wallet_buys),
                "last_buy_timestamp": max(row["_ts"] for row in wallet_buys),
            })
        if wallet_sells and any(
            buy["_ts"] > min(sell["_ts"] for sell in wallet_sells)
            for buy in wallet_buys
        ):
            early_buyer_rebuy_after_sell.append(wallet)

    early_buyer_later_sells = []
    early_buyer_sell_followup_windows = []
    followup_horizons = {"5m": 300, "15m": 900, "1h": 3600, "6h": 21600}
    latest_observed_trade_timestamp = max((row["_ts"] for row in valid), default=None)
    for wallet, buy_data in first_five_minute_buys.items():
        sells = [
            row for row in valid
            if row["_side"] == "sell" and row["_wallet"] == wallet
            and row["_ts"] >= buy_data["first_buy_timestamp"]
        ]
        if sells:
            early_buyer_later_sells.append({
                "wallet_address": wallet,
                "first_buy_timestamp": buy_data["first_buy_timestamp"],
                "early_buy_token_amount": round(buy_data["buy_token_amount"], 12),
                "later_sell_transactions": len(sells),
                "later_sell_token_amount": round(sum(row["_delta"] for row in sells), 12),
                "first_sell_timestamp": min(row["_ts"] for row in sells),
                "last_sell_timestamp": max(row["_ts"] for row in sells),
            })

        horizon_results = {}
        for label, seconds in followup_horizons.items():
            window_end = buy_data["first_buy_timestamp"] + seconds
            window_sells = [row for row in sells if row["_ts"] <= window_end]
            if window_sells:
                status = "sell_observed"
            elif latest_observed_trade_timestamp is not None and latest_observed_trade_timestamp >= window_end:
                status = "no_sell_observed_in_returned_feed"
            else:
                status = "awaiting_window"
            sell_amount = sum(row["_delta"] for row in window_sells)
            horizon_results[label] = {
                "status": status,
                "window_start_timestamp": buy_data["first_buy_timestamp"],
                "window_end_timestamp": window_end,
                "observed_through_timestamp": latest_observed_trade_timestamp,
                "sell_transactions": len(window_sells),
                "sell_token_amount": round(sell_amount, 12),
                "first_sell_timestamp": min((row["_ts"] for row in window_sells), default=None),
                "first_sell_latency_seconds": round(min(row["_ts"] for row in window_sells) - buy_data["first_buy_timestamp"], 2) if window_sells else None,
                "sell_amount_vs_early_buy_pct": round(sell_amount / buy_data["buy_token_amount"] * 100, 2) if buy_data["buy_token_amount"] > 0 and window_sells else None,
                "coverage_note": "只表示本次返回的成交记录是否延伸到该时间点；近期成交接口可能截断或漏单，未见卖出不等于没有卖出或仍然持有。",
            }
        early_buyer_sell_followup_windows.append({
            "wallet_address": wallet,
            "first_buy_timestamp": buy_data["first_buy_timestamp"],
            "early_buy_token_amount": round(buy_data["buy_token_amount"], 12),
            "horizons": horizon_results,
        })
    creator_sells = [
        row for row in valid
        if creator_wallet and _same_wallet_address(row["_wallet"], creator_wallet) and row["_side"] == "sell"
    ]

    creator_sell_monitoring = {
        "status": "creator_wallet_missing" if not creator_wallet else "no_verified_creator_sell_observed",
        "creator_wallet": creator_wallet,
        "first_sell_timestamp": None,
        "first_sell_latency_seconds": None,
        "sell_transactions_1m": 0,
        "sell_transactions_3m": 0,
        "sell_transactions_5m": 0,
        "sell_token_amount_1m": 0.0,
        "sell_token_amount_3m": 0.0,
        "sell_token_amount_5m": 0.0,
        "sell_volume_usd_1m": None,
        "sell_volume_usd_3m": None,
        "sell_volume_usd_5m": None,
        "usd_coverage_status_5m": "unavailable",
        "note": "只统计数据源明确解码为该创建者钱包的池内卖出；未观察到不代表没有卖出，代币转账不当作卖出。",
    }
    if creator_sells:
        first_creator_sell = min(creator_sells, key=lambda row: row["_ts"])
        creator_sell_monitoring.update({
            "status": "creator_sell_observed",
            "first_sell_timestamp": first_creator_sell["_ts"],
            "first_sell_latency_seconds": round(first_creator_sell["_ts"] - launch_ts, 2),
        })
        for label, seconds in (("1m", 60), ("3m", 180), ("5m", 300)):
            horizon_rows = [row for row in creator_sells if row["_ts"] - launch_ts <= seconds]
            creator_sell_monitoring[f"sell_transactions_{label}"] = len(horizon_rows)
            creator_sell_monitoring[f"sell_token_amount_{label}"] = round(sum(row["_delta"] for row in horizon_rows), 12)
            if horizon_rows and all(row["_volume_usd"] is not None for row in horizon_rows):
                creator_sell_monitoring[f"sell_volume_usd_{label}"] = round(sum(row["_volume_usd"] for row in horizon_rows), 2)
        rows_5m = [row for row in creator_sells if row["_ts"] - launch_ts <= 300]
        if rows_5m:
            creator_sell_monitoring["usd_coverage_status_5m"] = (
                "complete" if all(row["_volume_usd"] is not None for row in rows_5m)
                else "partial" if any(row["_volume_usd"] is not None for row in rows_5m)
                else "unavailable"
            )

    early_buyer_addresses = set(first_five_minute_buys)
    creator_funded_early_buyers = sorted(creator_funded & early_buyer_addresses)
    early_buyer_seller_addresses = {
        item["wallet_address"] for item in early_buyer_later_sells
    }
    creator_funded_early_buyers_that_sold = sorted(
        set(creator_funded_early_buyers) & early_buyer_seller_addresses
    )
    shared_funder_early_buyer_clusters = {
        funder: sorted(set(wallets) & early_buyer_addresses)
        for funder, wallets in shared_funders.items()
        if len(set(wallets) & early_buyer_addresses) >= 2
    }
    shared_funder_early_seller_clusters = {
        funder: sorted(set(wallets) & early_buyer_seller_addresses)
        for funder, wallets in shared_funder_early_buyer_clusters.items()
        if len(set(wallets) & early_buyer_seller_addresses) >= 2
    }
    # Detect close-together first sells among early buyers with the same
    # directly observed funder. This is a review signal, not proof of control.
    first_sell_by_wallet = {
        item["wallet_address"]: item["first_sell_timestamp"]
        for item in early_buyer_later_sells
        if item.get("wallet_address") and item.get("first_sell_timestamp") is not None
    }
    shared_funder_early_seller_sync_clusters = []
    for funder, wallets in shared_funder_early_seller_clusters.items():
        observed = sorted(
            [
                (wallet, first_sell_by_wallet[wallet])
                for wallet in wallets if wallet in first_sell_by_wallet
            ],
            key=lambda item: item[1],
        )
        if len(observed) < 2:
            continue
        spread_seconds = observed[-1][1] - observed[0][1]
        if 0 <= spread_seconds <= 120:
            shared_funder_early_seller_sync_clusters.append({
                "funder_wallet": funder,
                "seller_wallets": [wallet for wallet, _ in observed],
                "seller_count": len(observed),
                "first_sell_timestamps": [timestamp for _, timestamp in observed],
                "first_to_last_sell_spread_seconds": round(spread_seconds, 2),
                "window_seconds": 120,
                "interpretation": "共同资金来源下的早期买家出现接近时间的卖出；仅为关联线索，不证明同一控制人",
            })
    native_transfer_rows = len(seen_native_transfer_edges)
    early_buyer_count = len(first_five_minute_buys)
    early_buyer_seller_count = len(early_buyer_later_sells)

    # Aggregate sell flow for the first-five-minute buyer cohort at each wallet's
    # own first-buy-relative horizon. This is observed swap flow, not token holdings.
    early_buyer_sell_pressure_horizons = {}
    for label, seconds in followup_horizons.items():
        cohort_buy_amount = sum(item["buy_token_amount"] for item in first_five_minute_buys.values())
        seller_amounts: dict[str, float] = {}
        mature_wallets = 0
        awaiting_wallets = 0
        sell_transactions = 0
        for wallet, buy_data in first_five_minute_buys.items():
            window_end = buy_data["first_buy_timestamp"] + seconds
            if latest_observed_trade_timestamp is not None and latest_observed_trade_timestamp >= window_end:
                mature_wallets += 1
            else:
                awaiting_wallets += 1
            wallet_sells = [
                row for row in valid
                if row["_side"] == "sell" and row["_wallet"] == wallet
                and buy_data["first_buy_timestamp"] <= row["_ts"] <= window_end
            ]
            if wallet_sells:
                seller_amounts[wallet] = sum(row["_delta"] for row in wallet_sells)
                sell_transactions += len(wallet_sells)
        observed_sell_amount = sum(seller_amounts.values())
        top_seller_share = (
            max(seller_amounts.values()) / observed_sell_amount * 100
            if observed_sell_amount > 0 else None
        )
        early_buyer_sell_pressure_horizons[label] = {
            "status": "feed_reached_all_wallet_horizons" if first_five_minute_buys and awaiting_wallets == 0
                      else "partial_feed_horizon_coverage" if mature_wallets > 0
                      else "awaiting_window",
            "early_buyer_wallets": early_buyer_count,
            "feed_reached_wallet_horizons": mature_wallets,
            "awaiting_wallet_horizons": awaiting_wallets,
            "wallets_with_observed_sells": len(seller_amounts),
            "observed_seller_rate_pct": round(len(seller_amounts) / early_buyer_count * 100, 2) if early_buyer_count else None,
            "observed_sell_transactions": sell_transactions,
            "observed_sell_token_amount": round(observed_sell_amount, 12),
            "early_buy_token_amount": round(cohort_buy_amount, 12),
            "observed_sell_flow_vs_early_buy_flow_pct": round(observed_sell_amount / cohort_buy_amount * 100, 2) if cohort_buy_amount > 0 and (observed_sell_amount > 0 or awaiting_wallets == 0) else None,
            "top_seller_share_of_observed_sell_flow_pct": round(top_seller_share, 2) if top_seller_share is not None else None,
            "measure": "observed_pool_sell_flow_vs_first_5m_buy_flow_not_wallet_holdings",
            "coverage_note": "每个钱包从首次买入时间起算窗口；仅统计窗口内明确标记的池内卖出。feed_reached 仅代表返回记录时间已越过窗口，不证明完整成交覆盖；比例不是持仓卖出比例，可能因窗口外买入/卖出、重复成交及数据缺失而偏离。",
        }
    wallet_behavior = {
        "early_buyer_wallets_in_first_5m": early_buyer_count,
        "early_buyers_with_later_observed_sells": early_buyer_seller_count,
        "early_buyer_observed_sell_rate_pct": round(early_buyer_seller_count / early_buyer_count * 100, 2) if early_buyer_count else None,
        "early_buyer_repeat_buyers": sorted(early_buyer_repeat_buyers, key=lambda item: item["repeat_buy_transactions"], reverse=True),
        "early_buyer_repeat_buyer_count": len(early_buyer_repeat_buyers),
        "early_buyer_repeat_buy_transactions": sum(item["repeat_buy_transactions"] for item in early_buyer_repeat_buyers),
        "early_buyer_rebuy_after_sell_wallets": sorted(early_buyer_rebuy_after_sell),
        "early_buyer_quality_note": "重复买入是可见成交行为，不代表盈利或聪明钱；未观察到卖出不等于仍持有，卖出比例只覆盖数据源返回的成交记录。",
        "early_buyer_later_sells": sorted(
            early_buyer_later_sells, key=lambda item: item["later_sell_token_amount"], reverse=True
        ),
        "early_buyer_sell_followup_windows": sorted(
            early_buyer_sell_followup_windows, key=lambda item: item["wallet_address"]
        ),
        "early_buyer_sell_pressure_horizons": early_buyer_sell_pressure_horizons,
        "sell_followup_note": "仅按明确标记的同地址池内 sell swap 统计；no_sell_observed_in_returned_feed 只代表本次返回记录中未见卖出且记录时间已越过窗口，不证明完整成交覆盖、未卖出或仍持有；awaiting_window 表示返回记录尚未延伸到窗口终点。",
        "creator_wallet": creator_wallet or None,
        "creator_sell_transactions": len(creator_sells) if creator_wallet else None,
        "creator_sell_token_amount": round(sum(row["_delta"] for row in creator_sells), 12) if creator_wallet else None,
        "creator_sell_first_timestamp": min((row["_ts"] for row in creator_sells), default=None) if creator_wallet else None,
        "creator_sell_last_timestamp": max((row["_ts"] for row in creator_sells), default=None) if creator_wallet else None,
        "creator_sell_status": "observed" if creator_sells else "no_creator_sell_in_observed_feed" if creator_wallet else "unknown_no_creator_wallet",
        "creator_funded_early_buyers": creator_funded_early_buyers,
        "creator_funded_early_buyers_that_sold": creator_funded_early_buyers_that_sold,
        "shared_funder_early_buyer_clusters": shared_funder_early_buyer_clusters,
        "shared_funder_early_seller_clusters": shared_funder_early_seller_clusters,
        "shared_funder_early_seller_sync_clusters": shared_funder_early_seller_sync_clusters,
        "decoded_native_transfer_rows": native_transfer_rows,
        "funding_link_status": "observed" if native_transfer_rows else "unknown_no_decoded_native_transfers",
        "note": "只将前5分钟实际买入的钱包与后续同地址卖出匹配；统计范围受数据源返回的近期成交记录限制。创建者卖出仅在明确创建者地址与卖家地址完全一致时计入。",
    }
    liquidity = []
    for observation in sorted(
        (x for x in (liquidity_observations or []) if isinstance(x, dict)),
        key=lambda x: _number(x.get("timestamp")) or 0,
    ):
        timestamp = _number(observation.get("timestamp"))
        amount = _number(observation.get("liquidity_usd"))
        if timestamp is None or amount is None or timestamp < launch_ts:
            continue
        liquidity.append({"timestamp": timestamp, "liquidity_usd": round(amount, 2)})
    liquidity_change = None
    liquidity_interval_change = None
    liquidity_interval_minutes = None
    rapid_liquidity_drop = False
    if len(liquidity) >= 2:
        first, last = liquidity[0]["liquidity_usd"], liquidity[-1]["liquidity_usd"]
        if first > 0:
            liquidity_change = round((last - first) / first * 100, 2)
        previous, current = liquidity[-2], liquidity[-1]
        previous_amount = previous["liquidity_usd"]
        if previous_amount > 0:
            liquidity_interval_change = round((current["liquidity_usd"] - previous_amount) / previous_amount * 100, 2)
            liquidity_interval_minutes = round((current["timestamp"] - previous["timestamp"]) / 60, 2)
            rapid_liquidity_drop = (
                liquidity_interval_change <= -30
                and 0 <= liquidity_interval_minutes <= 15
            )

    liquidity_horizon_diagnostics = _liquidity_horizon_diagnostics(liquidity, launch_ts)
    risk_timeline = _build_risk_timeline(valid, liquidity, price_observations or [], launch_ts, creator_wallet, set(first_five_minute_buys))

    windows = {"1m": window(60), "3m": window(180), "5m": window(300)}
    latest_observed_trade_timestamp = max(observed_timestamps) if observed_timestamps else None
    rolling_windows = (
        {
            "1m": window(60, latest_observed_trade_timestamp),
            "3m": window(180, latest_observed_trade_timestamp),
            "5m": window(300, latest_observed_trade_timestamp),
        }
        if latest_observed_trade_timestamp is not None else {}
    )
    one, three, five = windows["1m"], windows["3m"], windows["5m"]
    def _share(value: Any) -> float | None:
        parsed = _number(value)
        return parsed if parsed is not None else None

    buyer_growth = None
    if one["independent_buyers"] > 0:
        buyer_growth = round((five["independent_buyers"] - one["independent_buyers"]) / one["independent_buyers"] * 100, 2)
    buy_sell_ratio = five["buy_sell_amount_ratio"]
    top_buyer_share = five["token_amount_concentration"]["top1_share_pct"]
    two_sided_observed = (
        five["buy_transactions"] > 0
        and five["independent_buyers"] > 0
        and five["sell_transactions"] > 0
        and five["independent_sellers"] > 0
    )
    # A recent-trades response containing both sides is not proof that the
    # provider returned every swap in the five-minute window. Only an upstream
    # source that explicitly attests complete coverage may unlock this gate.
    evidence_complete = bool(feed_coverage_complete and two_sided_observed and invalid_trade_rows == 0)
    flow_flags = []
    if invalid_trade_rows:
        flow_flags.append(f"成交源存在 {invalid_trade_rows} 条畸形/无效记录；买卖样本不完整，不能放行严格推荐")
    if five["sell_transactions"] == 0:
        flow_flags.append("5分钟未观察到可验证卖出：卖压未知，不能视为零风险")
    if five["buy_transactions"] == 0:
        flow_flags.append("5分钟没有可验证买入")
    if top_buyer_share is not None and top_buyer_share >= 50:
        flow_flags.append("买入代币数量高度集中于单一钱包")
    if buy_sell_ratio == "no_observed_sells":
        flow_flags.append("买卖数量比不可计算：当前成交源未提供卖出")
    elif isinstance(buy_sell_ratio, (int, float)) and buy_sell_ratio < 1:
        flow_flags.append("5分钟卖出代币数量超过买入")
    if five["independent_sellers"] >= five["independent_buyers"] > 0 and isinstance(buy_sell_ratio, (int, float)) and buy_sell_ratio < 1:
        flow_flags.append("独立卖家不少于独立买家，且卖出数量占优")
    if five["repeat_buyer_rate_pct"] is not None and five["repeat_buyer_rate_pct"] >= 40:
        flow_flags.append("存在较多重复买入地址；不代表净流入或盈利")
    if not evidence_complete:
        flow_status = "INSUFFICIENT_EVIDENCE"
    elif isinstance(buy_sell_ratio, (int, float)) and buy_sell_ratio < 1:
        flow_status = "SELL_PRESSURE"
    elif top_buyer_share is not None and top_buyer_share >= 50:
        flow_status = "CONCENTRATED_BUYS"
    elif five["net_buy_token_amount"] > 0 and five["independent_buyers"] >= 3:
        flow_status = "BUY_SIDE_BUILDING"
    else:
        flow_status = "MIXED"
    turnover_quality = assess_turnover_quality(five)
    flow_quality = {
        "status": flow_status,
        "turnover_quality": turnover_quality,
        "unique_buyer_growth_1m_to_5m_pct": buyer_growth,
        "unique_buyers_1m": one["independent_buyers"],
        "unique_buyers_3m": three["independent_buyers"],
        "unique_buyers_5m": five["independent_buyers"],
        "net_buy_token_amount_5m": five["net_buy_token_amount"],
        "buy_volume_usd_observed_5m": five["buy_volume_usd_observed"],
        "sell_volume_usd_observed_5m": five["sell_volume_usd_observed"],
        "net_buy_volume_usd_5m": five["net_buy_volume_usd"],
        "buy_sell_volume_usd_ratio_5m": five["buy_sell_volume_usd_ratio"],
        "volume_usd_coverage_pct_5m": five["volume_usd_coverage_pct"],
        "volume_usd_coverage_status_5m": five["volume_usd_coverage_status"],
        "buy_sell_amount_ratio_5m": buy_sell_ratio,
        "top_buyer_token_share_5m_pct": top_buyer_share,
        "repeat_buyer_rate_5m_pct": five["repeat_buyer_rate_pct"],
        "independent_sellers_5m": five["independent_sellers"],
        "evidence_complete": evidence_complete,
        "two_sided_observed": two_sided_observed,
        "feed_coverage_status": (
            "invalid_source_rows_rejected" if invalid_trade_rows
            else "provider_attested_complete" if feed_coverage_complete
            else "unknown_recent_feed_may_be_truncated"
        ),
        "invalid_trade_rows_rejected": invalid_trade_rows,
        "flags": flow_flags,
        "note": "只对数据源明确分类的池内买卖成交做判断；无卖出记录代表卖压未知，不代表没有卖压。钱包集中和重复买入均不证明同一控制人或真实持仓。",
    }

    wash_trade_diagnostics = _wash_trade_diagnostics(valid)

    return {
        "status": "observed" if any(row["_side"] == "buy" for row in valid) else "sell_only" if valid else "no_verified_pool_swaps",
        "observation_coverage": observation_coverage,
        "flow_quality": flow_quality,
        "creator_sell_monitoring": creator_sell_monitoring,
        "wash_trade_diagnostics": wash_trade_diagnostics,
        "windows": windows,
        "rolling_windows": rolling_windows,
        "latest_observed_trade_timestamp": latest_observed_trade_timestamp,
        "unique_buyers_5m": window(300)["independent_buyers"],
        "unique_sellers_5m": window(300)["independent_sellers"],
        "sniper_wallets_first_3_slots": sniper_slots,
        "early_buyers_first_3_observed_slots": early_observed_slots,
        "first_three_slot_basis": "actual_launch_slot" if launch_slot is not None else "first_observed_buy_slot",
        "creator_funded_wallets": sorted(creator_funded),
        "shared_funder_clusters": shared_funders,
        "wallet_behavior": wallet_behavior,
        "wallet_linkage_note": "仅依据已解码的直接原生币转账建立关联；同区块出现或相似行为不等于同一控制人",
        "liquidity_observations": liquidity,
        "liquidity_horizon_diagnostics": liquidity_horizon_diagnostics,
        "risk_timeline": risk_timeline,
        "liquidity_change_pct": liquidity_change,
        "liquidity_last_interval_change_pct": liquidity_interval_change,
        "liquidity_last_interval_minutes": liquidity_interval_minutes,
        "rapid_liquidity_drop": rapid_liquidity_drop,
        "missing": [
            name for name, present in (
                ("decoded_native_transfers", native_transfer_rows > 0),
                ("creator_wallet", bool(creator_wallet)),
                ("two_or_more_liquidity_snapshots", len(liquidity) >= 2),
                ("launch_slot", launch_slot is not None),
                ("verified_sell_swaps", any(row["_side"] == "sell" for row in valid)),
            ) if not present
        ],
    }
