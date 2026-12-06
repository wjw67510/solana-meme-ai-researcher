from typing import Any


def assess_token(x: dict[str, Any]) -> dict[str, Any]:
    """Only recommend candidates with verified pool age in the 15m–2h window."""
    age = x.get("pool_age_hours")
    liq = float(x.get("liquidity_usd") or 0)
    vol = float(x.get("volume_24h_usd") or 0)
    buys = int(x.get("buys_24h") or 0)
    sells = int(x.get("sells_24h") or 0)
    change = abs(float(x.get("price_change_24h_pct") or x.get("ave_price_change_24h_pct") or 0))
    change_1h = abs(float(x.get("price_change_1h_pct") or 0))
    flags = list(x.get("risk_flags") or [])
    reasons: list[str] = []
    objections: list[str] = []

    if age is None:
        objections.append("缺少真实交易池创建时间，不能确认是否为早期新币")
    elif age < 0.25:
        objections.append("交易池创建不足15分钟，先观察，不作重点推荐")
    elif age > 2:
        objections.append(f"交易池已创建{age:.1f}小时，超过2小时早期推荐窗口")
    else:
        reasons.append(f"真实交易池年龄约{age:.2f}小时，处于15分钟至2小时窗口")

    if liq >= 25000:
        reasons.append(f"流动性约{liq:,.0f}美元")
    else:
        objections.append("流动性不足25,000美元")
    if vol >= 10000:
        reasons.append(f"24小时成交量约{vol:,.0f}美元")
    else:
        objections.append("24小时成交量不足10,000美元")
    if buys + sells >= 80 and buys > 0 and sells > 0:
        reasons.append(f"24小时买卖共{buys + sells}笔，买卖双方均有活动")
    else:
        objections.append("买卖活跃度不足80笔，或缺少买入/卖出一侧")
    if change > 80:
        objections.append(f"24小时价格波动过大（{change:.1f}%）")
    if change_1h > 40:
        objections.append(f"1小时价格波动过大（{change_1h:.1f}%）")

    severe = {
        "流动性极低或缺失",
        "24小时价格波动超过100%",
        "FDV与流动性比值过高",
        "缺少代币地址",
    }
    objections.extend(flag for flag in flags if flag in severe)
    objections.extend(x.get("ave_risk_flags") or [])
    passed = not objections
    return {
        "decision": "SHORTLIST" if passed else "INSUFFICIENT_DATA",
        "decision_label": "早期重点研究候选（非买入指令）" if passed else "暂不推荐",
        "reasons": reasons,
        "objections": objections + (["合约安全尚未验证"] if passed else []),
        "security_status": "未验证：未完成权限、持仓集中度及 honeypot 审查",
        "invalidation_conditions": ["流动性快速下降", "买卖活跃度衰退", "发现权限或 honeypot 风险"],
    }


def build_decisions(results: list[dict[str, Any]]) -> dict[str, Any]:
    for item in results:
        item.update(assess_token(item))
    picks = [item for item in results if item["decision"] == "SHORTLIST"]
    picks.sort(key=lambda item: (item.get("research_score", 0), item.get("volume_24h_usd", 0)), reverse=True)
    fields = (
        "chain", "token_name", "token_symbol", "token_address", "price_usd", "pool_age_hours",
        "liquidity_usd", "volume_24h_usd", "decision", "reasons", "objections", "security_status",
        "url", "social_presence", "social_status", "x_url", "telegram_url", "discord_url",
        "website_url", "x_followers", "x_followers_status", "creator_launch_history",
        "creator_history_status", "dexscreener_boosted", "community_takeover", "research_notes",
        "smart_wallet_overlap_count", "smart_wallets",
    )
    candidates = []
    for item in picks[:5]:
        candidate = {field: item.get(field) for field in fields}
        candidate["chain"] = candidate.get("chain") or "solana"
        candidate["decision"] = item.get("decision_label")
        candidate["smart_wallet_overlap_count"] = item.get("smart_wallet_overlap_count", 0)
        candidate["smart_wallets"] = item.get("smart_wallets", [])
        candidates.append(candidate)
    return {
        "status": "SHORTLIST_AVAILABLE" if picks else "NO_RECOMMENDATION",
        "summary": "以下候选通过真实池龄、流动性、成交活跃度和基础风险筛选，仍需人工核验，不是买入指令。" if picks else "本轮没有通过15分钟至2小时早期筛选的代币，暂不推荐。",
        "shortlist_count": len(picks),
        "top_candidates": candidates,
    }


def classify_radar(x: dict[str, Any]) -> dict[str, Any]:
    """Discovery stages are separate from recommendation eligibility."""
    age = x.get("pool_age_hours")
    liq = float(x.get("liquidity_usd") or 0)
    vol = float(x.get("volume_24h_usd") or 0)
    buys = int(x.get("buys_24h") or 0)
    sells = int(x.get("sells_24h") or 0)
    if age is None:
        stage, label = "DATA_PENDING", "池龄未核实"
        reasons = ["没有真实交易池创建时间；不进入早期推荐"]
    elif age < 0.5:
        stage, label = "NEW_TOKEN_RADAR", "优先新币雷达（0–30分钟）"
        reasons = ["新池刚出现，先快速观察流动性与真实买卖，不直接推荐"]
    elif age <= 2:
        active = liq >= 25000 and vol >= 10000 and buys + sells >= 80 and buys > 0 and sells > 0
        if active:
            stage, label = "EARLY_ACTIVE", "早期活跃候选（30分钟–2小时）"
            reasons = ["达到基础流动性、成交量和双向交易门槛；仍需风险审查"]
        else:
            stage, label = "WATCH_NEEDS_DATA", "早期观察（等待信号）"
            reasons = ["年龄合格，但流动性、成交量或买卖活跃度未达推荐门槛"]
    elif age <= 6:
        stage, label = "WATCH_ONLY", "观察区（2–6小时，不作早期推荐）"
        reasons = ["超过早期推荐窗口，只保留观察，不发送早期推荐"]
    elif age <= 24:
        stage, label = "OUT_OF_RECOMMENDATION", "已过早期推荐时段（6–24小时）"
        reasons = ["不进入新币推荐榜；如有需要仅在历史观察中保留"]
    else:
        stage, label = "OUT_OF_WINDOW", "超出新币观察范围（超过24小时）"
        reasons = ["从新币推荐与观察榜排除；历史表现另行统计"]
    return {"radar_stage": stage, "radar_label": label, "radar_reasons": reasons}


def build_radar_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    stages = (
        "NEW_TOKEN_RADAR", "EARLY_ACTIVE", "WATCH_NEEDS_DATA", "WATCH_ONLY",
        "DATA_PENDING", "OUT_OF_RECOMMENDATION", "OUT_OF_WINDOW",
    )
    by_chain: dict[str, dict[str, int]] = {}
    totals = {stage: 0 for stage in stages}
    for item in results:
        chain = str(item.get("chain") or "unknown").lower()
        bucket = by_chain.setdefault(chain, {stage: 0 for stage in stages})
        stage = str(item.get("radar_stage") or classify_radar(item)["radar_stage"])
        if stage in totals:
            bucket[stage] += 1
            totals[stage] += 1
    return {
        "discovered_total": len(results),
        "by_stage": totals,
        "by_chain": by_chain,
        "note": "只有真实池龄15分钟至2小时且通过独立筛选的项目才进入早期推荐；雷达收录不等于推荐。",
    }
