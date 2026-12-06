from typing import Any

def assess_token(x: dict[str, Any]) -> dict[str, Any]:
    age=x.get("pool_age_hours")
    liq=float(x.get("liquidity_usd") or 0)
    vol=float(x.get("volume_24h_usd") or 0)
    buys=int(x.get("buys_24h") or 0); sells=int(x.get("sells_24h") or 0)
    change=abs(float(x.get("price_change_24h_pct") or x.get("ave_price_change_24h_pct") or 0))
    change_1h=abs(float(x.get("price_change_1h_pct") or 0))
    flags=list(x.get("risk_flags") or [])
    reasons=[]; objections=[]
    if age is not None and 0.25 <= age <= 24: reasons.append(f"交易池约 {age:.1f} 小时，处于早期观察窗口")
    elif age is not None and age < 0.25: objections.append("交易池创建不足15分钟，尚无足够稳定数据")
    else: objections.append("交易池超过24小时或缺少创建时间")
    min_liq = 25000 if age is not None and age < 2 else 10000
    min_vol = 10000 if age is not None and age < 2 else 5000
    min_tx = 80 if age is not None and age < 2 else 40
    if liq >= min_liq: reasons.append(f"流动性约 {liq:,.0f} 美元")
    else: objections.append(f"流动性不足{min_liq}美元")
    if vol >= min_vol: reasons.append(f"24小时成交量约 {vol:,.0f} 美元")
    else: objections.append(f"24小时成交量不足{min_vol}美元")
    if buys+sells >= min_tx and buys and sells: reasons.append(f"24小时买卖共{buys+sells}笔")
    else: objections.append(f"买卖活跃度不足，极早期池要求至少{min_tx}笔")
    if change > 80: objections.append(f"24小时价格波动过大（{change:.1f}%），疑似极端拉升/砸盘")
    if change_1h > 40: objections.append(f"1小时价格波动过大（{change_1h:.1f}%），暂不进入重点名单")
    severe={"流动性极低或缺失","24小时价格波动超过100%","FDV与流动性比值过高","缺少代币地址"}
    objections.extend([f for f in flags if f in severe])
    objections.extend(x.get("ave_risk_flags") or [])
    passed=not objections
    return {"decision":"SHORTLIST" if passed else "INSUFFICIENT_DATA",
      "decision_label":"重点观察候选（非买入指令）" if passed else "暂不推荐",
      "reasons":reasons,"objections":objections + (["合约安全尚未验证"] if passed else []),
      "security_status":"未验证：未完成权限、持仓集中度及 honeypot 审查",
      "invalidation_conditions":["流动性快速下降","买卖活跃度衰退","发现权限或 honeypot 风险"]}

def build_decisions(results: list[dict[str, Any]]) -> dict[str, Any]:
    for x in results: x.update(assess_token(x))
    picks=[x for x in results if x["decision"]=="SHORTLIST"]
    picks.sort(key=lambda x:(x.get("research_score",0),x.get("volume_24h_usd",0)),reverse=True)
    return {"status":"SHORTLIST_AVAILABLE" if picks else "NO_RECOMMENDATION",
      "summary":"以下是早期活跃候选，仅供优先研究，不是买入指令。" if picks else "没有通过早期筛选的代币，本轮暂不推荐。",
      "shortlist_count":len(picks),"top_candidates":[{"chain":x.get("chain", "solana"),"token_name":x.get("token_name"),"token_symbol":x.get("token_symbol"),
      "token_address":x.get("token_address"),"price_usd":x.get("price_usd"),"pool_age_hours":x.get("pool_age_hours"),
      "liquidity_usd":x.get("liquidity_usd"),"volume_24h_usd":x.get("volume_24h_usd"),
      "decision":x.get("decision_label"),"reasons":x.get("reasons"),"objections":x.get("objections"),
      "security_status":x.get("security_status"),"url":x.get("url"),
      "social_presence":x.get("social_presence"),"social_status":x.get("social_status"),
      "x_url":x.get("x_url"),"telegram_url":x.get("telegram_url"),"discord_url":x.get("discord_url"),"website_url":x.get("website_url"),
      "x_followers":x.get("x_followers"),"x_followers_status":x.get("x_followers_status"),
      "creator_launch_history":x.get("creator_launch_history"),"creator_history_status":x.get("creator_history_status"),
      "dexscreener_boosted":x.get("dexscreener_boosted"),"community_takeover":x.get("community_takeover"),
      "research_notes":x.get("research_notes"),
      "smart_wallet_overlap_count":x.get("smart_wallet_overlap_count", 0),"smart_wallets":x.get("smart_wallets", [])} for x in picks[:5]]}


def classify_radar(x: dict[str, Any]) -> dict[str, Any]:
    """Place every discovered token into a transparent observation stage; never imply a buy signal."""
    age = x.get("pool_age_hours")
    liq = float(x.get("liquidity_usd") or 0)
    vol = float(x.get("volume_24h_usd") or 0)
    buys = int(x.get("buys_24h") or 0)
    sells = int(x.get("sells_24h") or 0)
    if age is None:
        stage, label = "DATA_PENDING", "等待补齐池龄数据"
        reasons = ["数据源没有提供交易池创建时间，先保留观察，不直接淘汰"]
    elif age < 1:
        stage, label = "NEW_TOKEN_RADAR", "刚发现新币雷达（0–1小时）"
        reasons = ["处于最早期观察窗口；数据可能不完整，不代表推荐"]
    elif age <= 6:
        active = liq >= 5000 and vol >= 1000 and buys >= 10 and sells >= 10
        if active:
            stage, label = "EARLY_ACTIVE", "早期活跃（1–6小时）"
            reasons = ["流动性、成交量及买卖活动达到初步观察门槛，仍需风险复核"]
        else:
            stage, label = "WATCH_NEEDS_DATA", "早期观察（数据尚不足）"
            reasons = ["尚未同时达到流动性、成交量和买卖活跃门槛"]
    elif age <= 24:
        stage, label = "STANDARD_REVIEW", "进入常规筛选（6–24小时）"
        reasons = ["进入原有早期活跃筛选窗口"]
    else:
        stage, label = "OUT_OF_WINDOW", "超出早期观察窗口"
        reasons = ["交易池超过24小时，保留记录但不列入早期新币名单"]
    return {"radar_stage": stage, "radar_label": label, "radar_reasons": reasons}


def build_radar_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize discovery separately from recommendation eligibility."""
    stages = ("NEW_TOKEN_RADAR", "EARLY_ACTIVE", "WATCH_NEEDS_DATA", "DATA_PENDING", "STANDARD_REVIEW", "OUT_OF_WINDOW")
    by_chain: dict[str, dict[str, int]] = {}
    totals = {stage: 0 for stage in stages}
    for item in results:
        chain = str(item.get("chain") or "unknown").lower()
        bucket = by_chain.setdefault(chain, {stage: 0 for stage in stages})
        stage = str(item.get("radar_stage") or classify_radar(item)["radar_stage"])
        if stage not in totals:
            continue
        bucket[stage] += 1
        totals[stage] += 1
    return {
        "discovered_total": len(results),
        "by_stage": totals,
        "by_chain": by_chain,
        "note": "雷达收录不等于推荐；早期数据不足的项目会先观察，只有通过独立风险筛选的项目才进入重点研究。",
    }
