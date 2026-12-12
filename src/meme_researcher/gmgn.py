from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any

from meme_researcher.identity import token_identity

CHAIN_IDS = {"solana": "sol", "bsc": "bsc", "base": "base", "ethereum": "eth"}


def _nodes(payload: Any) -> list[dict[str, Any]]:
    """Flatten documented GMGN JSON envelopes while retaining only object records."""
    found: list[dict[str, Any]] = []
    if isinstance(payload, list):
        for item in payload:
            found.extend(_nodes(item))
    elif isinstance(payload, dict):
        if any(key in payload for key in ("address", "token_address", "contract_address")):
            found.append(payload)
        for key in ("data", "result", "list", "tokens", "items", "rows",
                    "new_creation", "pump", "completed"):
            value = payload.get(key)
            if isinstance(value, (dict, list)):
                found.extend(_nodes(value))
    return found


def _address(row: dict[str, Any]) -> str:
    token = row.get("token")
    if isinstance(token, dict):
        token = token.get("address") or token.get("token_address")
    return str(row.get("token_address") or row.get("address")
               or row.get("contract_address") or token or "").strip()


def _find(payload: Any, names: tuple[str, ...]) -> Any:
    if isinstance(payload, dict):
        for name in names:
            if name in payload and payload[name] is not None:
                return payload[name]
        for value in payload.values():
            result = _find(value, names)
            if result is not None:
                return result
    elif isinstance(payload, list):
        for value in payload:
            result = _find(value, names)
            if result is not None:
                return result
    return None


def _metric_number(value: Any, *, integer: bool = False) -> int | float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError, OverflowError):
        return None
    if not (number == number and abs(number) != float("inf")) or number < 0:
        return None
    return int(number) if integer and number.is_integer() else (None if integer else number)


def _five_minute_metric(row: dict[str, Any], metric: str) -> int | float | None:
    """Normalize explicit GMGN 5m aliases without borrowing a different time window."""
    aliases = {
        "volume": (
            "volume_5m_usd", "volume_usd_5m", "volume_5m", "vol_5m",
            "volume5m", "volume",
        ),
        "buyers": (
            "independent_buyers_5m", "unique_buyers_5m", "buyers_5m",
            "independent_buyer_count_5m", "unique_buyer_count_5m",
            "buyer_count_5m", "buyers5m",
        ),
        "sellers": (
            "independent_sellers_5m", "unique_sellers_5m", "sellers_5m",
            "independent_seller_count_5m", "unique_seller_count_5m",
            "seller_count_5m", "sellers5m",
        ),
        "buys": ("buy_tx_count_5m", "buy_count_5m", "buys_5m", "buys5m"),
        "sells": ("sell_tx_count_5m", "sell_count_5m", "sells_5m", "sells5m"),
    }
    names = aliases.get(metric, ())
    value = _find(row, names)
    # Some GMGN responses nest interval values under txns/transactions or volume.
    if isinstance(value, dict):
        value = value.get("m5", value.get("5m"))
    if value is None:
        for container_name in ("txns", "transactions", "volume", "stats"):
            container = row.get(container_name)
            if not isinstance(container, dict):
                continue
            bucket = container.get("m5", container.get("5m"))
            if isinstance(bucket, dict) and metric in bucket:
                value = bucket.get(metric)
                break
    if value is None and metric == "volume":
        # The trending endpoint is explicitly queried with --interval 5m;
        # its unsuffixed scalar volume is therefore scoped to that request.
        value = row.get("volume")
    return _metric_number(value, integer=metric in {"buyers", "sellers", "buys", "sells"})


def _run_cli(args: list[str], *, runner=subprocess.run) -> tuple[Any | None, str | None]:
    api_key = os.getenv("GMGN_API_KEY", "").strip()
    if not api_key:
        return None, "GMGN 未连接：缺少 GMGN_API_KEY"
    cli = shutil.which("gmgn-cli")
    command = ([cli] if cli else ["npx", "--yes", "gmgn-cli"]) + args + ["--raw"]
    env = dict(os.environ)
    env["GMGN_API_KEY"] = api_key
    # Deliberately do not pass or configure GMGN_PRIVATE_KEY: this integration is read-only.
    env.pop("GMGN_PRIVATE_KEY", None)
    try:
        completed = runner(command, check=False, capture_output=True, text=True,
                           timeout=35, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"GMGN CLI 执行失败：{type(exc).__name__}"
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "CLI returned non-zero").strip()
        # Provider errors may include sensitive request details; cap and scrub obvious keys.
        detail = detail.replace(api_key, "[REDACTED]")
        return None, f"GMGN 查询失败：{detail[:240]}"
    try:
        return json.loads(completed.stdout), None
    except (TypeError, ValueError):
        return None, "GMGN 返回内容不是有效 JSON"


def fetch_trending(*, chain: str, limit: int = 30, interval: str = "5m",
                   runner=subprocess.run) -> tuple[list[dict[str, Any]], str | None]:
    """Query GMGN short-window trending; no trading or wallet commands are invoked."""
    chain_id = CHAIN_IDS.get(chain)
    if not chain_id:
        return [], f"GMGN 不支持该链：{chain}"
    payload, error = _run_cli(
        ["market", "trending", "--chain", chain_id, "--interval", interval,
         "--limit", str(max(1, min(limit, 100))), "--order-by", "volume"],
        runner=runner,
    )
    if error:
        return [], error
    normalized = []
    for row in _nodes(payload):
        address = _address(row)
        if not address:
            continue
        normalized.append({
            "chain": chain,
            "token_address": address,
            "gmgn_symbol": row.get("symbol") or row.get("token_symbol"),
            "gmgn_name": row.get("name") or row.get("token_name"),
            "gmgn_rank": row.get("rank"),
            "gmgn_smart_degen_count": row.get("smart_degen_count"),
            "gmgn_renowned_count": row.get("renowned_count"),
            "gmgn_holder_count": _metric_number(
                row.get("holder_count") if row.get("holder_count") is not None
                else row.get("holders"), integer=True
            ),
            "gmgn_market_cap": _metric_number(
                row.get("market_cap") if row.get("market_cap") is not None
                else row.get("market_cap_usd")
            ),
            "gmgn_liquidity": _metric_number(
                row.get("liquidity") if row.get("liquidity") is not None
                else row.get("liquidity_usd")
            ),
            "gmgn_volume_5m": _five_minute_metric(row, "volume"),
            "gmgn_buyers_5m": _five_minute_metric(row, "buyers"),
            "gmgn_sellers_5m": _five_minute_metric(row, "sellers"),
            "gmgn_buys_5m": _five_minute_metric(row, "buys"),
            "gmgn_sells_5m": _five_minute_metric(row, "sells"),
            "gmgn_top10_holder_rate": (row.get("top_10_holder_rate") if row.get("top_10_holder_rate") is not None else row.get("top10_holder_rate")),
            "gmgn_insider_rate": (row.get("insider_rate") if row.get("insider_rate") is not None else row.get("rat_trader_amount_rate")),
            "gmgn_bundler_rate": row.get("bundler_rate"),
            "gmgn_rug_ratio": row.get("rug_ratio"),
            "gmgn_is_honeypot": row.get("is_honeypot"),
            "gmgn_source": "GMGN",
        })
    # Preserve an empty result as a valid successful response.
    return normalized, None


def fetch_token_diligence(*, chain: str, address: str,
                          runner=subprocess.run) -> tuple[dict[str, Any], list[str]]:
    """Read token info + security only. Never calls holders/traders or swap endpoints."""
    chain_id = CHAIN_IDS.get(chain)
    if not chain_id or not address:
        return {}, ["GMGN 尽调参数缺失或链不支持"]
    info, info_error = _run_cli(
        ["token", "info", "--chain", chain_id, "--address", address], runner=runner
    )
    security, security_error = _run_cli(
        ["token", "security", "--chain", chain_id, "--address", address], runner=runner
    )
    errors = [error for error in (info_error, security_error) if error]
    if info is None and security is None:
        return {"gmgn_diligence_status": "failed"}, errors

    combined = {"info": info or {}, "security": security or {}}
    fields = {
        "gmgn_is_honeypot": ("is_honeypot",),
        "gmgn_rug_ratio": ("rug_ratio",),
        "gmgn_owner_renounced": ("owner_renounced",),
        "gmgn_renounced_mint": ("renounced_mint",),
        "gmgn_renounced_freeze": ("renounced_freeze_account",),
        "gmgn_top10_holder_rate": ("top_10_holder_rate", "top10_holder_rate"),
        "gmgn_dev_team_hold_rate": ("dev_team_hold_rate",),
        "gmgn_creator_hold_rate": ("creator_hold_rate",),
        "gmgn_insider_rate": ("top_rat_trader_percentage", "rat_trader_amount_rate"),
        "gmgn_bundler_rate": ("top_bundler_trader_percentage", "bundler_rate"),
        "gmgn_wash_trading": ("is_wash_trading", "wash_trading"),
        "gmgn_creator_address": ("creator_address",),
        "gmgn_creator_token_status": ("creator_token_status",),
        "gmgn_holder_count": ("holder_count",),
        "gmgn_liquidity": ("liquidity",),
        "gmgn_launchpad_platform": ("launchpad_platform",),
        "is_migrated": ("is_migrated", "migrated", "is_graduated", "graduated"),
        "bonding_curve_progress": ("bonding_curve_progress", "bonding_progress", "bonding_curve_progress_pct"),
        "sniper_count": ("sniper_count", "sniper_wallet_count", "snipers_count"),
        "bundler_count": ("bundler_count", "bundler_wallet_count", "bundled_wallet_count", "bundle_count"),
        "gmgn_risk_info": ("risk_info", "risk_tags", "risk_flags"),
    }
    result = {key: _find(combined, names) for key, names in fields.items()}
    common_required = ("gmgn_rug_ratio", "gmgn_top10_holder_rate")
    chain_required = (("gmgn_is_honeypot", "gmgn_owner_renounced")
                      if chain in ("bsc", "base", "ethereum")
                      else ("gmgn_renounced_mint", "gmgn_renounced_freeze"))
    creator_available = result.get("gmgn_dev_team_hold_rate") is not None or result.get("gmgn_creator_hold_rate") is not None
    required_present = all(result.get(key) is not None for key in common_required + chain_required) and creator_available
    result["gmgn_diligence_status"] = "complete_fields" if not errors and required_present else "partial_response"
    result["gmgn_diligence_fields_returned"] = sorted(key for key, value in result.items()
                                                       if key.startswith("gmgn_") and value is not None)
    result["gmgn_diligence_errors"] = errors
    result["gmgn_diligence_missing_fields"] = [
        key for key in common_required + chain_required if result.get(key) is None
    ] + (["gmgn_dev_team_hold_rate_or_gmgn_creator_hold_rate"] if not creator_available else [])
    return result, errors


def enrich_with_gmgn(results: list[dict[str, Any]], *, fetcher=fetch_trending,
                     diligence_fetcher=fetch_token_diligence) -> dict[str, Any]:
    """Attach independent radar + capped token diligence; never certifies full safety."""
    if not os.getenv("GMGN_API_KEY", "").strip():
        return {"status": "not_configured", "connected": False, "queried_by_chain": {},
                "matched_tokens": 0, "diligence_checked": 0, "errors": [],
                "note": "未配置 GMGN_API_KEY；不影响其他公开数据扫描。"}
    by_identity = {
        token_identity(item.get("chain"), item.get("token_address")): item
        for item in results
    }
    queried: dict[str, int] = {}
    errors: list[str] = []
    matched = 0
    for chain in CHAIN_IDS:
        rows, error = fetcher(chain=chain, limit=30, interval="5m")
        queried[chain] = len(rows)
        if error:
            errors.append(f"{chain} 5分钟热度榜：{error}")
        for row in rows:
            identity = token_identity(chain, row.get("token_address"))
            candidate = by_identity.get(identity)
            if candidate is None:
                continue
            candidate["gmgn_trending"] = True
            for key, value in row.items():
                if key.startswith("gmgn_"):
                    candidate[key] = value
            candidate.setdefault("research_notes", []).append(
                "GMGN 5分钟成交热度榜出现；仅作交叉线索，不代表安全或推荐"
            )
            matched += 1

    # Expensive token-level checks are capped at one best-matched token per chain per scan.
    diligence_checked = 0
    diligence_attempted = 0
    for chain in CHAIN_IDS:
        matched_rows = [x for x in results
                        if str(x.get("chain") or "").lower() == chain and x.get("gmgn_trending")]
        if not matched_rows:
            continue
        target = max(matched_rows, key=lambda x: (
            float(x.get("research_score") or 0),
            float(x.get("liquidity_usd") or 0),
            float(x.get("volume_24h_usd") or 0),
        ))
        diligence_attempted += 1
        details, detail_errors = diligence_fetcher(
            chain=chain, address=str(target.get("token_address") or "")
        )
        target.update(details)
        errors.extend(f"{chain} 代币尽调：{error}" for error in detail_errors)
        if details.get("gmgn_diligence_status") == "complete_fields":
            diligence_checked += 1
            target.setdefault("research_notes", []).append(
                "GMGN 已补充代币基础信息与安全字段；仍需 AVE/其他来源复核"
            )

    return {
        "status": "connected_with_errors" if errors else "connected",
        "connected": True,
        "queried_by_chain": queried,
        "matched_tokens": matched,
        "diligence_checked": diligence_checked,
        "diligence_attempted": diligence_attempted,
        "diligence_policy": "每链每轮最多1个匹配候选；仅 token info + token security；不调用 holders/traders 高权重接口",
        "errors": errors[:20],
        "note": "GMGN 热度与安全字段作为独立证据；缺失字段保持未知，GMGN 不替代 AVE 完整审查，也不单独触发推荐。",
    }
