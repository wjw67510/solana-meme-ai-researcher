from __future__ import annotations

from typing import Any
import os
from urllib.parse import quote


GOPLUS_BASE = "https://api.gopluslabs.io"
RUGCHECK_BASE = "https://api.rugcheck.xyz"
EVM_CHAIN_IDS = {"bsc": "56", "base": "8453", "ethereum": "1"}


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in {"1", "true", "yes", "y"}


def _first(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return None


def _valid_ratio(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return 0 <= number <= 1 and number == number and number not in (float("inf"), float("-inf"))


def fetch_goplus_security(chain: str, address: str, get_json) -> dict[str, Any]:
    """Read-only, keyless GoPlus token-security lookup for EVM chains."""
    chain_id = EVM_CHAIN_IDS.get(str(chain).lower())
    if not chain_id:
        return {"provider": "GoPlus", "status": "unsupported_chain", "checked": False}
    url = f"{GOPLUS_BASE}/api/v1/token_security/{chain_id}?contract_addresses={quote(address, safe='')}"
    payload = get_json(url, timeout=15)
    if not isinstance(payload, dict) or str(payload.get("code")) not in {"1", "200"}:
        raise RuntimeError("GoPlus returned an unsuccessful or unrecognized response")
    result = payload.get("result")
    if not isinstance(result, dict):
        raise RuntimeError("GoPlus response has no result object")
    # EVM addresses are case-insensitive, but a single unrelated result is never a match.
    row = next((value for key, value in result.items()
                if isinstance(key, str) and key.lower() == address.lower()
                and isinstance(value, dict)), None)
    if not isinstance(row, dict):
        raise RuntimeError("GoPlus response did not contain this exact contract address")

    holders = _first(row, "holders", "token_holders_rank")
    normalized_holders = None
    if isinstance(holders, list):
        normalized_holders = []
        for holder in holders:
            if not isinstance(holder, dict):
                normalized_holders.append({})
                continue
            percent = _first(holder, "percent", "percentage")
            normalized_holders.append({
                "percent": percent if _valid_ratio(percent) else None,
                "is_lp": _truthy(holder.get("is_lp")),
            })

    # GoPlus exposes LP holders separately from token holders. Measure only
    # explicit LP-holder rows; missing lock fields remain unknown, never "unlocked".
    lp_rows = row.get("lp_holders")
    lp_analysis = None
    if isinstance(lp_rows, list) and lp_rows:
        lp_total = 0.0
        locked_total = 0.0
        burned_total = 0.0
        known_lock_rows = 0
        invalid_percentage_rows = 0
        for lp in lp_rows:
            if not isinstance(lp, dict):
                invalid_percentage_rows += 1
                continue
            raw_pct = _first(lp, "percent", "percentage")
            try:
                raw_number = float(raw_pct) if raw_pct is not None and not isinstance(raw_pct, bool) else None
            except (TypeError, ValueError, OverflowError):
                raw_number = None
            pct_valid = raw_number is not None and 0 <= raw_number <= 1
            pct = raw_number * 100 if pct_valid else None
            if not pct_valid:
                invalid_percentage_rows += 1
            else:
                lp_total += pct
            lock_value = _first(lp, "is_locked", "locked")
            if lock_value is not None:
                known_lock_rows += 1
                if _truthy(lock_value) and pct is not None:
                    locked_total += pct
            burn_value = _first(lp, "burn_ratio", "burn_percent")
            try:
                if burn_value is not None and not isinstance(burn_value, bool):
                    burn_number = float(burn_value)
                    if 0 <= burn_number <= 100:
                        burned_total += burn_number * (100 if burn_number <= 1 else 1)
            except (TypeError, ValueError, OverflowError):
                pass
        lock_coverage_complete = known_lock_rows == len(lp_rows) and invalid_percentage_rows == 0
        lp_analysis = {
            "rows": len(lp_rows),
            "lp_share_pct": round(lp_total, 4) if lp_total else None,
            "observed_locked_lp_share_pct": round(locked_total, 4) if known_lock_rows and lp_total else None,
            "locked_lp_share_pct": round(locked_total, 4) if lock_coverage_complete and lp_total else None,
            "lock_coverage_rows": known_lock_rows,
            "invalid_percentage_rows": invalid_percentage_rows,
            "lock_coverage_complete": lock_coverage_complete,
            "burn_ratio_sum_pct": round(burned_total, 4) if burned_total else None,
            "note": "按 GoPlus 返回的 LP holder 行统计；不代表锁仓合约已独立审计，也不证明流动性永久不可撤回。",
        }

    raw_creator_percent = _first(row, "creator_percent", "creator_percentage")
    creator_percent = None
    creator_percent_valid = raw_creator_percent is None
    if raw_creator_percent is not None and not isinstance(raw_creator_percent, bool):
        try:
            creator_ratio = float(raw_creator_percent)
            creator_percent_valid = 0 <= creator_ratio <= 1
            if creator_percent_valid:
                creator_percent = creator_ratio * 100
        except (TypeError, ValueError, OverflowError):
            creator_percent_valid = False

    def percentage_points(value: Any) -> Any:
        if value in (None, ""):
            return None
        try:
            return float(value) * 100
        except (TypeError, ValueError):
            return value

    invalid_fields = []
    if raw_creator_percent is not None and not creator_percent_valid:
        invalid_fields.append("creator_percent")
    # A short but valid holder list is incomplete coverage, not malformed
    # evidence. Only explicitly supplied invalid rows should create an invalid
    # marker; the completeness gate separately requires ten valid rows.
    if isinstance(normalized_holders, list) and any(
        not isinstance(item, dict) or item.get("percent") is None
        or isinstance(item.get("percent"), bool) or not _valid_ratio(item.get("percent"))
        for item in normalized_holders[:10]
    ):
        invalid_fields.append("token_holders_rank.percent")
    if lp_analysis and lp_analysis.get("invalid_percentage_rows", 0):
        invalid_fields.append("lp_holder_percentages")

    normalized = {
        "is_honeypot": _first(row, "is_honeypot", "honeypot"),
        "cannot_buy": _first(row, "cannot_buy"),
        "cannot_sell_all": _first(row, "cannot_sell_all"),
        "has_black_method": _first(row, "is_blacklisted", "has_black_method"),
        "has_mint_method": _first(row, "is_mintable", "has_mint_method"),
        "hidden_owner": _first(row, "hidden_owner"),
        "can_take_back_ownership": _first(row, "can_take_back_ownership"),
        "is_open_source": _first(row, "is_open_source"),
        "is_proxy": _first(row, "is_proxy"),
        "creator_percent": creator_percent,
        "creator_percent_valid": creator_percent_valid,
        "invalid_fields": sorted(set(invalid_fields)),
        "token_holders_rank": normalized_holders,
        "lp_holder_analysis": lp_analysis,
        "buy_tax": percentage_points(_first(row, "buy_tax")),
        "sell_tax": percentage_points(_first(row, "sell_tax")),
        "external_call": _first(row, "external_call"),
        "selfdestruct": _first(row, "selfdestruct"),
        "err_code": 0,
    }
    required = (
        "is_honeypot", "cannot_buy", "cannot_sell_all", "has_black_method",
        "has_mint_method", "hidden_owner", "can_take_back_ownership",
        "is_open_source", "creator_percent", "token_holders_rank",
    )
    missing = [key for key in required if normalized.get(key) is None]
    if not creator_percent_valid:
        missing.append("creator_percent（原始比例无效，必须为0–1）")
    if not isinstance(normalized_holders, list) or len(normalized_holders) < 10:
        missing.append("token_holders_rank（不足10条持有人记录）")
    elif any(not isinstance(item, dict) or item.get("percent") is None or
             isinstance(item.get("percent"), bool) or
             not _valid_ratio(item.get("percent")) for item in normalized_holders[:10]):
        missing.append("token_holders_rank.percent（前10持有人比例无效或不完整）")
    return {
        "provider": "GoPlus",
        "status": "complete" if not missing else "partial",
        "checked": True,
        "complete": not missing,
        "missing_fields": missing,
        "normalized": normalized,
        "raw_risk_flags": [
            f"GoPlus 标记 {key}={row.get(key)}"
            for key in ("is_honeypot", "cannot_buy", "cannot_sell_all", "is_blacklisted", "is_mintable",
                        "hidden_owner", "can_take_back_ownership", "owner_change_balance",
                        "transfer_pausable", "slippage_modifiable", "personal_slippage_modifiable",
                        "trading_cooldown", "is_proxy")
            if key in row and _truthy(row.get(key))
        ] + (["GoPlus 未验证合约源码（is_open_source=0）"] if row.get("is_open_source") in (0, "0", False) else []),
    }


def fetch_rugcheck_security(address: str, get_json) -> dict[str, Any]:
    """Free, single-token Solana report. Missing fields remain unknown; summary scores never mean safe."""
    url = f"{RUGCHECK_BASE}/v1/tokens/{quote(address, safe='')}/report"
    payload = get_json(url, timeout=20)
    if not isinstance(payload, dict) or not payload:
        raise RuntimeError("RugCheck returned an empty or unrecognized report")
    token = payload.get("token") if isinstance(payload.get("token"), dict) else {}
    meta = payload.get("tokenMeta") if isinstance(payload.get("tokenMeta"), dict) else {}
    holders = payload.get("topHolders")
    if not isinstance(holders, list):
        holders = payload.get("top_holders")
    normalized_holders = None
    if isinstance(holders, list):
        normalized_holders = []
        for holder in holders:
            if not isinstance(holder, dict):
                normalized_holders.append({})
                continue
            percent = _first(holder, "pct", "percent", "percentage")
            normalized_holders.append({"percent": percent, "is_lp": _truthy(holder.get("isLp"))})

    # Solana report fields are intentionally not coerced into EVM honeypot flags.
    # A revoked mint authority is useful evidence, but does not prove sellability.
    missing = []
    if "mintAuthority" not in token:
        missing.append("token.mintAuthority")
    if "freezeAuthority" not in token:
        missing.append("token.freezeAuthority")
    if not isinstance(normalized_holders, list) or len(normalized_holders) < 10:
        missing.append("topHolders（不足10条持有人记录）")
    elif any(item.get("percent") is None for item in normalized_holders[:10]):
        missing.append("topHolders.percent（前10持有人比例不完整）")
    if not any(key in payload for key in ("creatorBalance", "creator_balance", "creator")):
        missing.append("creatorBalance/creator")
    # RugCheck's report is useful for Solana authority, holder and liquidity
    # risk, but it does not establish EVM-style buy/sell honeypot checks.
    # Keep these as explicit unknowns so this provider alone cannot pass the
    # project's full security gate.
    missing.extend([
        "Solana 买入限制/无法买入行为检查",
        "Solana 卖出限制/无法卖出行为检查",
        "Solana honeypot 行为检查",
    ])
    risks = payload.get("risks") if isinstance(payload.get("risks"), list) else []
    risk_flags = []
    mint_authority = token.get("mintAuthority")
    freeze_authority = token.get("freezeAuthority")
    metadata_mutable = meta.get("mutable")
    if mint_authority not in (None, ""):
        risk_flags.append("RugCheck：Mint Authority 仍存在，代币增发权限未撤销")
    if freeze_authority not in (None, ""):
        risk_flags.append("RugCheck：Freeze Authority 仍存在，账户冻结权限未撤销")