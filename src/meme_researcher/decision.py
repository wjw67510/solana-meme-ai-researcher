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
