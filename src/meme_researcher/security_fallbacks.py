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


def _optional_bool(value: Any) -> bool | None:
    """Parse an explicit boolean provider field; unknown strings are not truthy."""
    if isinstance(value, bool):
        return value
    # GoPlus documents this field as "1" = locked and "0" = unlocked.
    # Do not broaden the security meaning to undocumented decimal/text aliases.
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip()
        if normalized == "1":
            return True
        if normalized == "0":
            return False
    return None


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
        invalid_lock_state_rows = 0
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
            lock_value = _optional_bool(_first(lp, "is_locked", "locked"))
            if lock_value is None:
                invalid_lock_state_rows += 1
            else:
                known_lock_rows += 1
                if lock_value and pct is not None:
                    locked_total += pct
            burn_value = _first(lp, "burn_ratio", "burn_percent")
            try:
                if burn_value is not None and not isinstance(burn_value, bool):
                    burn_number = float(burn_value)
                    if 0 <= burn_number <= 100:
                        burned_total += burn_number * (100 if burn_number <= 1 else 1)
            except (TypeError, ValueError, OverflowError):
                pass
        invalid_aggregate_total = lp_total > 100.01
        lock_coverage_complete = (
            known_lock_rows == len(lp_rows)
            and invalid_percentage_rows == 0
            and invalid_lock_state_rows == 0
            and not invalid_aggregate_total
        )
        lp_analysis = {
            "rows": len(lp_rows),
            "lp_share_pct": round(lp_total, 4) if lp_total else None,
            "observed_locked_lp_share_pct": round(locked_total, 4) if known_lock_rows and lp_total else None,
            "locked_lp_share_pct": round(locked_total, 4) if lock_coverage_complete and lp_total else None,
            "lock_coverage_rows": known_lock_rows,
            "invalid_percentage_rows": invalid_percentage_rows,
            "invalid_lock_state_rows": invalid_lock_state_rows,
            "invalid_aggregate_total": invalid_aggregate_total,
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
    if _truthy(metadata_mutable):
        risk_flags.append("RugCheck：代币 Metadata 仍可修改")
    for risk in risks:
        if not isinstance(risk, dict):
            continue
        level = str(risk.get("level") or "").lower()
        if level in {"danger", "high", "critical"}:
            risk_flags.append(f"RugCheck 高风险：{risk.get('name') or '未命名风险'}")
        elif level in {"warn", "warning", "medium"}:
            risk_flags.append(f"RugCheck 警告：{risk.get('name') or '未命名风险'}")
    return {
        "provider": "RugCheck",
        "status": "complete" if not missing else "partial",
        "checked": True,
        "complete": not missing,
        "missing_fields": missing,
        "risk_score_normalised": payload.get("score_normalised"),
        "risk_flags": risk_flags,
        "mint_authority": mint_authority,
        "freeze_authority": freeze_authority,
        "mint_authority_revoked": (mint_authority in (None, "") if "mintAuthority" in token else None),
        "freeze_authority_revoked": (freeze_authority in (None, "") if "freezeAuthority" in token else None),
        "metadata_mutable": metadata_mutable,
        "lp_locked_pct": payload.get("lpLockedPct"),
        "holder_rows": len(normalized_holders) if isinstance(normalized_holders, list) else 0,
        "note": "RugCheck 风险报告是独立风险信号；不把未提供的蜜罐/买卖权限字段推断为安全。",
    }



def fetch_goplus_solana_security(address: str, get_json) -> dict[str, Any]:
    """Read-only GoPlus Solana Beta report; requires the documented bearer token."""
    api_key = os.getenv("GOPLUS_API_KEY", "").strip()
    if not api_key:
        return {
            "provider": "GoPlusSolanaBeta",
            "status": "not_configured",
            "checked": False,
            "complete": False,
            "missing_fields": ["GOPLUS_API_KEY 未配置；GoPlus Solana Beta 文档要求 Bearer Authorization"],
            "risk_flags": [],
        }
    url = (
        f"{GOPLUS_BASE}/api/v1/solana/token_security"
        f"?contract_addresses={quote(address, safe='')}"
    )
    payload = get_json(url, timeout=20, headers={"Authorization": f"Bearer {api_key}"})
    if not isinstance(payload, dict) or str(payload.get("code")) not in {"1", "200"}:
        raise RuntimeError("GoPlus Solana returned an unsuccessful or unrecognized response")
    result = payload.get("result")
    if not isinstance(result, dict):
        raise RuntimeError("GoPlus Solana response has no result object")
    # Solana mint addresses are case-sensitive; never borrow another row.
    row = result.get(address)
    if not isinstance(row, dict):
        raise RuntimeError("GoPlus Solana response did not contain this exact mint")

    def status_value(key: str) -> Any:
        value = row.get(key)
        if isinstance(value, dict):
            return _first(value, "status", "value")
        return value

    holders = row.get("holders")
    holder_rows = []
    if isinstance(holders, list):
        for holder in holders[:10]:
            if not isinstance(holder, dict):
                holder_rows.append({})
                continue
            raw_percent = _first(holder, "percent", "percentage")
            try:
                percent = float(raw_percent) * 100 if raw_percent is not None else None
            except (TypeError, ValueError):
                percent = None
            holder_rows.append({
                "percent": percent,
                "address": holder.get("account") or holder.get("address"),
                "is_locked": _truthy(holder.get("is_locked")),
            })

    fields = {
        "metadata_mutable": status_value("metadata_mutable"),
        "mintable": status_value("mintable"),
        "freezable": status_value("freezable"),
        "closable": status_value("closable"),
        "non_transferable": row.get("non_transferable"),
        "default_account_state": row.get("default_account_state"),
        "transfer_fee": row.get("transfer_fee"),
        "transfer_hook": row.get("transfer_hook"),
        "transfer_fee_upgradable": status_value("transfer_fee_upgradable"),
        "default_account_state_upgradable": status_value("default_account_state_upgradable"),
        "balance_mutable_authority": status_value("balance_mutable_authority"),
        "transfer_hook_upgradable": status_value("transfer_hook_upgradable"),
        "blacklist": status_value("blacklist"),
        "selfdestruct": status_value("selfdestruct"),
        "approval_abuse": status_value("approval_abuse"),
        "is_proxy": row.get("is_proxy"),
        "is_open_source": row.get("is_open_source"),
        "creator": row.get("creator"),
        "owner": row.get("owner"),
        "privilege_withdraw": row.get("privilege_withdraw"),
        "withdraw_missing": row.get("withdraw_missing"),
    }
    missing = [key for key, value in fields.items() if value is None]
    if not isinstance(holders, list) or len(holders) < 10:
        missing.append("holders（不足10条持有人记录）")
    elif any(item.get("percent") is None for item in holder_rows):
        missing.append("holders.percent（前10持有人比例不完整）")

    risks = []
    for key in ("mintable", "freezable", "closable", "blacklist", "selfdestruct",
                "approval_abuse", "is_proxy", "metadata_mutable",
                "transfer_fee_upgradable", "default_account_state_upgradable",
                "balance_mutable_authority", "transfer_hook_upgradable",
                "privilege_withdraw"):
        value = fields.get(key)
        if _truthy(value):
            risks.append(f"GoPlus Solana 风险信号：{key}={value}")
    if _truthy(fields.get("non_transferable")):
        risks.append("GoPlus Solana 标记代币不可转让")
    if fields.get("is_open_source") in (0, "0", False):
        risks.append("GoPlus Solana 未验证源码开放状态")

    # GoPlus Solana Beta does not establish actual buy/sell execution or honeypot behavior.
    missing.extend([
        "Solana 实际买入/卖出模拟检查",
        "Solana honeypot 行为检查",
    ])
    return {
        "provider": "GoPlusSolanaBeta",
        "status": "partial",
        "checked": True,
        "complete": False,
        "missing_fields": missing,
        "fields": fields,
        "top_holders": holder_rows,
        "risk_flags": risks,
        "note": "GoPlus Solana Beta 仅作为补充风险证据；不等同于买卖模拟或蜜罐检测。",
    }



def _base58_encode(raw: bytes) -> str:
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    zeros = len(raw) - len(raw.lstrip(b"\\x00"))
    number = int.from_bytes(raw, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded
    return "1" * zeros + encoded


def _decode_token_2022_mint_extensions(raw: bytes) -> dict[str, Any]:
    """Decode Token-2022 mint TLV extensions conservatively; malformed data stays unknown."""
    if len(raw) == 82:
        return {"checked": True, "extensions": [], "unknown_extension_types": [], "risk_flags": [], "missing_fields": []}
    if len(raw) < 166:
        raise ValueError("Token-2022 mint extension header is truncated")
    if any(raw[82:165]):
        raise ValueError("Token-2022 mint padding is not zeroed")
    if raw[165] != 1:
        raise ValueError("Token-2022 account type is not Mint")
    names = {
        1: "TransferFeeConfig",
        3: "MintCloseAuthority",
        4: "ConfidentialTransferMint",
        6: "DefaultAccountState",
        9: "NonTransferable",
        10: "InterestBearingConfig",
        12: "PermanentDelegate",
        14: "TransferHook",
        18: "MetadataPointer",
        19: "TokenMetadata",
        20: "GroupPointer",
        21: "TokenGroup",
        22: "GroupMemberPointer",
        23: "TokenGroupMember",
        25: "ScaledUiAmount",
        26: "Pausable",
    }
    extensions = []
    unknown = []
    seen = set()
    flags = []
    offset = 166
    while offset < len(raw):
        remaining = len(raw) - offset
        if remaining < 4:
            if any(raw[offset:]):
                raise ValueError("Token-2022 TLV header is truncated")
            break
        extension_type = int.from_bytes(raw[offset:offset + 2], "little")
        length = int.from_bytes(raw[offset + 2:offset + 4], "little")
        offset += 4
        if extension_type == 0 and length == 0:
            if any(raw[offset:]):
                raise ValueError("Non-zero bytes follow Token-2022 TLV terminator")
            break
        if extension_type == 0 or extension_type in seen:
            raise ValueError("Token-2022 TLV contains an invalid or duplicate extension")
        if length > len(raw) - offset:
            raise ValueError("Token-2022 TLV extension length exceeds account data")
        payload = raw[offset:offset + length]
        offset += length
        seen.add(extension_type)
        name = names.get(extension_type)
        if name is None:
            unknown.append(extension_type)
            name = f"UnknownExtension({extension_type})"
        entry = {"type": extension_type, "name": name, "length": length}
        if extension_type == 6:
            if length != 1:
                raise ValueError("DefaultAccountState extension has invalid length")
            state = payload[0]
            entry["state"] = state
            if state == 2:
                flags.append("Token-2022 DefaultAccountState 为 Frozen，新账户默认冻结")
            elif state not in (0, 1):
                raise ValueError("DefaultAccountState contains an invalid account state")
        if extension_type == 12:
            if length != 32:
                raise ValueError("PermanentDelegate extension has invalid length")
            flags.append("Token-2022 存在 Permanent Delegate，第三方可代表持有人转移代币")
        if extension_type == 14:
            if length != 64:
                raise ValueError("TransferHook extension has invalid length")
            flags.append("Token-2022 存在 Transfer Hook，转账会执行外部程序逻辑")
        if extension_type == 9:
            if length != 0:
                raise ValueError("NonTransferable extension has invalid length")
            flags.append("Token-2022 标记为 NonTransferable，不可转让")
        if extension_type == 26:
            flags.append("Token-2022 存在 Pausable 扩展，代币转账可能被暂停")
        if extension_type == 4:
            flags.append("Token-2022 启用 Confidential Transfer，部分交易活动可能不可公开观察")
        if extension_type == 1:
            flags.append("Token-2022 配置 Transfer Fee，需核查费率与配置权限")
        extensions.append(entry)
    missing = [f"未知 Token-2022 扩展类型：{value}" for value in unknown]
    flags.extend(f"Token-2022 存在未知扩展类型 {value}，无法确认其权限与转账行为" for value in unknown)
    return {
        "checked": True,
        "extensions": extensions,
        "unknown_extension_types": unknown,
        "risk_flags": flags,
        "missing_fields": missing,
    }


def fetch_solana_mint_authority_rpc(address: str, post_json, rpc_urls: list[str] | None = None) -> dict[str, Any]:
    """Read SPL/Token-2022 mint authority directly from public Solana RPC, with endpoint mirrors."""
    import os

    endpoints = rpc_urls or [
        os.getenv("SOLANA_RPC_URL", "").strip(),
        "https://api.mainnet-beta.solana.com",
        "https://solana-rpc.publicnode.com",
    ]
    endpoints = list(dict.fromkeys(url for url in endpoints if url))
    errors: list[str] = []
    supported_programs = {
        "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
        "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
    }
    for endpoint in endpoints:
        try:
            payload = post_json(endpoint, {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "getAccountInfo",
                "params": [address, {"encoding": "base64", "commitment": "confirmed"}],
            }, timeout=15)
            if not isinstance(payload, dict) or payload.get("error"):
                raise RuntimeError("RPC returned an error or invalid response")
            value = ((payload.get("result") or {}).get("value"))
            if not isinstance(value, dict):
                raise RuntimeError("mint account not found")
            owner = str(value.get("owner") or "")
            if owner not in supported_programs:
                raise RuntimeError("account owner is not a supported SPL Token program")
            account_data = value.get("data")
            if not isinstance(account_data, list) or not account_data or not isinstance(account_data[0], str):
                raise RuntimeError("RPC did not return base64 account data")
            import base64
            raw = base64.b64decode(account_data[0], validate=True)
            if len(raw) < 82:
                raise RuntimeError("mint account data is shorter than the SPL Mint base layout")
            mint_option = int.from_bytes(raw[0:4], "little")
            freeze_option = int.from_bytes(raw[46:50], "little")
            if mint_option not in (0, 1) or freeze_option not in (0, 1):
                raise RuntimeError("mint authority option fields are invalid")
            mint_authority = _base58_encode(raw[4:36]) if mint_option == 1 else None
            freeze_authority = _base58_encode(raw[50:82]) if freeze_option == 1 else None
            is_token_2022 = owner == "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
            extension_analysis = _decode_token_2022_mint_extensions(raw) if is_token_2022 else {
                "checked": True, "extensions": [], "unknown_extension_types": [],
                "risk_flags": [], "missing_fields": [],
            }
            flags = list(extension_analysis["risk_flags"])
            if mint_authority:
                flags.append("Solana RPC 镜像确认 Mint Authority 仍存在")
            if freeze_authority:
                flags.append("Solana RPC 镜像确认 Freeze Authority 仍存在")
            return {
                "provider": "Solana public RPC mirror",
                "status": "partial",
                "checked": True,
                "complete": False,
                "owner_program": owner,
                "token_program_kind": "Token-2022" if is_token_2022 else "SPL Token",
                "token_2022_extensions_checked": extension_analysis["checked"],
                "token_2022_extensions": extension_analysis["extensions"],
                "unknown_token_2022_extension_types": extension_analysis["unknown_extension_types"],
                "mint_authority": mint_authority,
                "freeze_authority": freeze_authority,
                "mint_authority_revoked": mint_option == 0,
                "freeze_authority_revoked": freeze_option == 0,
                "risk_flags": flags,
                "missing_fields": [
                    "RPC 不验证买卖模拟、蜜罐行为、持有人分布或 LP 锁仓",
                    *extension_analysis["missing_fields"],
                ],
                "endpoint_kind": "public_rpc_or_mirror",
            }
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {str(exc)[:100]}")
    return {
        "provider": "Solana public RPC mirror",
        "status": "unavailable",
        "checked": False,
        "complete": False,
        "missing_fields": ["所有配置的 Solana RPC/镜像端点均未返回有效 Mint 账户数据"],
        "errors": errors[:3],
    }


def fetch_honeypot_is_security(chain: str, address: str, get_json, pair_address: str | None = None) -> dict[str, Any]:
    """Read-only Honeypot.is simulation for supported EVM tokens; supplemental, never a complete audit."""
    chain_id = EVM_CHAIN_IDS.get(str(chain).lower())
    if not chain_id:
        return {"provider": "Honeypot.is", "status": "unsupported_chain", "checked": False, "complete": False}
    url = (
        "https://api.honeypot.is/v2/IsHoneypot"
        f"?address={quote(address, safe='')}&chainID={chain_id}"
    )
    if pair_address:
        url += f"&pair={quote(pair_address, safe='')}"
    payload = get_json(url, timeout=18)
    if not isinstance(payload, dict):
        raise RuntimeError("Honeypot.is returned an unrecognized response")
    hp = payload.get("honeypotResult") if isinstance(payload.get("honeypotResult"), dict) else {}
    simulation = payload.get("simulationResult") if isinstance(payload.get("simulationResult"), dict) else {}
    contract = payload.get("contractCode") if isinstance(payload.get("contractCode"), dict) else {}
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    # Current docs describe summary.flags; legacy top-level flags may also appear.
    flags = summary.get("flags") if isinstance(summary.get("flags"), list) else payload.get("flags")
    flags = flags if isinstance(flags, list) else []
    is_honeypot = hp.get("isHoneypot")
    missing = []
    if not isinstance(is_honeypot, bool):
        missing.append("honeypotResult.isHoneypot")
    if simulation.get("buyTax") is None:
        missing.append("simulationResult.buyTax（模拟失败或未提供）")
    if simulation.get("sellTax") is None:
        missing.append("simulationResult.sellTax（模拟失败或未提供）")
    simulation_success = payload.get("simulationSuccess")
    holder_analysis = payload.get("holderAnalysis") if isinstance(payload.get("holderAnalysis"), dict) else {}
    risk_flags = []
    reason = hp.get("honeypotReason")
    if is_honeypot is True:
        risk_flags.append("Honeypot.is 模拟/分析检测为 Honeypot" + (f"：{reason}" if reason else ""))
    risk_level = summary.get("riskLevel")
    try:
        if risk_level is not None and float(risk_level) >= 60:
            risk_flags.append(f"Honeypot.is 综合风险等级偏高：{summary.get('risk')} / {risk_level}")
    except (TypeError, ValueError):
        pass
    try:
        failed_holders = int(holder_analysis.get("failed") or 0)
        analyzed_holders = int(holder_analysis.get("holders") or 0)
        if failed_holders > 0:
            risk_flags.append(f"Honeypot.is 持有人卖出测试失败：{failed_holders}/{analyzed_holders} 个被抽样钱包")
    except (TypeError, ValueError):
        pass
    for flag in flags:
        if isinstance(flag, dict):
            label = flag.get("description") or flag.get("flag") or flag.get("type")
            if label:
                risk_flags.append(f"Honeypot.is 风险标记：{label}")
        elif flag:
            risk_flags.append(f"Honeypot.is 风险标记：{str(flag)[:120]}")
    buy_tax, sell_tax = simulation.get("buyTax"), simulation.get("sellTax")
    try:
        if buy_tax is not None and float(buy_tax) > 10:
            risk_flags.append(f"Honeypot.is 买入税偏高：{float(buy_tax):g}%")
    except (TypeError, ValueError):
        missing.append("simulationResult.buyTax（格式无效）")
    try:
        if sell_tax is not None and float(sell_tax) > 10:
            risk_flags.append(f"Honeypot.is 卖出税偏高：{float(sell_tax):g}%")
    except (TypeError, ValueError):
        missing.append("simulationResult.sellTax（格式无效）")
    if simulation_success is False:
        missing.append("实际买卖模拟未成功")
        if payload.get("simulationError"):
            risk_flags.append(f"Honeypot.is 模拟失败：{str(payload.get('simulationError'))[:160]}")
    return {
        "provider": "Honeypot.is",
        "status": "partial" if missing else "supplemental",
        "checked": True,
        "complete": False,
        "missing_fields": missing + ["持有人集中度/前10持有人分布与完整管理员权限（此接口不提供）"],
        "is_honeypot": is_honeypot,
        "honeypot_reason": reason,
        "risk": summary.get("risk"),
        "risk_level": risk_level,
        "buy_tax": buy_tax,
        "sell_tax": sell_tax,
        "buy_gas": simulation.get("buyGas"),
        "sell_gas": simulation.get("sellGas"),
        "simulation_success": simulation_success,
        "contract_open_source": contract.get("openSource"),
        "contract_is_proxy": contract.get("isProxy"),
        "contract_has_proxy_calls": contract.get("hasProxyCalls"),
        "holder_analysis": holder_analysis,
        "risk_flags": sorted(set(risk_flags)),
        "note": "Honeypot.is 模拟/风险结果是补充证据；模拟失败或未提供字段必须标为未知，不能视为通过。",
    }