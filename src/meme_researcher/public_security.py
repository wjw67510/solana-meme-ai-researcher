from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

RUGCHECK_BASE = "https://api.rugcheck.xyz/v1"
HONEYPOT_BASE = "https://api.honeypot.is"
CHAIN_IDS = {"ethereum": 1, "bsc": 56, "base": 8453}


def _get_json(url: str, timeout: int = 18) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "solana-meme-ai-researcher/1.0"})
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("security provider returned a non-object response")
    return payload


def fetch_public_security(token_address: str, chain: str) -> dict[str, Any]:
    """Fetch free public risk evidence. This is enrichment, not a complete audit."""
    chain = str(chain or "").lower()
    if chain == "solana":
        data = _get_json(f"{RUGCHECK_BASE}/tokens/{token_address}/report")
        token = data.get("token") if isinstance(data.get("token"), dict) else {}
        holders = data.get("topHolders") if isinstance(data.get("topHolders"), list) else []
        risks = data.get("risks") if isinstance(data.get("risks"), list) else []
        flags = [
            f"RugCheck：{row.get('name') or row.get('description') or '风险项'}（{row.get('level') or 'unknown'}）"
            for row in risks if isinstance(row, dict)
        ]
        mint_authority = token.get("mintAuthority")
        freeze_authority = token.get("freezeAuthority")
        if mint_authority:
            flags.append("RugCheck：仍存在 Mint Authority")
        if freeze_authority:
            flags.append("RugCheck：仍存在 Freeze Authority")
        insider_networks = data.get("insiderNetworks") if isinstance(data.get("insiderNetworks"), list) else []
        if insider_networks:
            flags.append(f"RugCheck：检测到 {len(insider_networks)} 个关联交易/转账网络")
        creator_pct = None
        try:
            supply = float(token.get("supply") or 0)
            creator_balance = float(data.get("creatorBalance") or 0)
            if supply > 0:
                creator_pct = round(creator_balance / supply * 100, 4)
        except (TypeError, ValueError):
            pass
        top10_pct = None
        if len(holders) >= 10 and all(isinstance(x, dict) and x.get("pct") is not None for x in holders[:10]):
            top10_pct = round(sum(float(x["pct"]) for x in holders[:10]), 4)
        return {
            "public_security_source": "RugCheck",
            "public_security_checked": True,
            "public_security_score_normalised": data.get("score_normalised"),
            "public_security_flags": flags,
            "public_mint_authority_present": bool(mint_authority),
            "public_freeze_authority_present": bool(freeze_authority),
            "public_creator_percent": creator_pct,
            "public_top10_holder_percent": top10_pct,
            "public_holder_rows": len(holders),
            "public_insider_networks": len(insider_networks),
            "public_security_complete": False,
            "public_security_note": "RugCheck 免费报告已提供 Solana 风险/权限/持仓线索，但不能替代完整买卖模拟与独立审计。",
        }
    if chain in CHAIN_IDS:
        params = urlencode({"address": token_address, "chainID": CHAIN_IDS[chain]})
        data = _get_json(f"{HONEYPOT_BASE}/v2/IsHoneypot?{params}")
        hp = data.get("honeypotResult") if isinstance(data.get("honeypotResult"), dict) else {}
        summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}
        code = data.get("contractCode") if isinstance(data.get("contractCode"), dict) else {}
        flags = []
        if hp.get("isHoneypot") is True:
            flags.append("Honeypot.is 检测为蜜罐")
        if summary.get("riskLevel") is not None and float(summary["riskLevel"]) >= 60:
            flags.append(f"Honeypot.is 风险等级偏高：{summary['riskLevel']}")
        for row in summary.get("flags") or []:
            if isinstance(row, dict):
                flags.append(f"Honeypot.is：{row.get('flag') or row.get('description') or '风险标记'}")
        if code.get("openSource") is False:
            flags.append("Honeypot.is：合约调用路径未完全开源")
        if code.get("isProxy") is True or code.get("hasProxyCalls") is True:
            flags.append("Honeypot.is：检测到代理调用")
        if data.get("simulationSuccess") is False:
            flags.append("Honeypot.is：买卖模拟未成功，不能视为通过")
        return {
            "public_security_source": "Honeypot.is",
            "public_security_checked": bool(data),
            "public_security_score": summary.get("riskLevel"),
            "public_security_flags": flags,
            "public_honeypot": hp.get("isHoneypot"),
            "public_simulation_success": data.get("simulationSuccess"),
            "public_contract_open_source": code.get("openSource"),
            "public_contract_proxy": code.get("isProxy") or code.get("hasProxyCalls"),
            "public_security_complete": False,
            "public_security_note": "Honeypot.is 提供蜜罐/模拟/源码线索，但不返回可验证的创建者持仓比例和完整前十持有人比例。",
        }
    return {
        "public_security_source": None,
        "public_security_checked": False,
        "public_security_flags": [],
        "public_security_complete": False,
        "public_security_note": "当前没有接入该链的免费公开合约风险源。",
    }
