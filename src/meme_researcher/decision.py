from typing import Any

def assess_token(x: dict[str, Any]) -> dict[str, Any]:
    age=x.get("pool_age_hours")
    liq=float(x.get("liquidity_usd") or 0)
    vol=float(x.get("volume_24h_usd") or 0)
    buys=int(x.get("buys_24h") or 0); sells=int(x.get("sells_24h") or 0)
    change=abs(float(x.get("price_change_24h_pct") or 0))
    flags=list(x.get("risk_flags") or [])
    reasons=[]; objections=[]
    if age is not None and age <= 24: reasons.append(f"交易池约 {age:.1f} 小时，处于早期观察窗口")
    else: objections.append("交易池超过24小时或缺少创建时间")
    if liq >= 10000: reasons.append(f"流动性约 {liq:,.0f} 美元")
    else: objections.append("流动性不足1万美元")
    if vol >= 5000: reasons.append(f"24小时成交量约 {vol:,.0f} 美元")
    else: objections.append("24小时成交量不足5000美元")
    if buys+sells >= 40 and buys and sells: reasons.append(f"24小时买卖共{buys+sells}笔")
    else: objections.append("买卖活跃度不足或数据不完整")
    if change > 80: objections.append("24小时涨跌幅过大")
    severe={"流动性极低或缺失","24小时价格波动超过100%","交易池创建不足2小时，数据极不稳定","FDV与流动性比值过高","缺少代币地址"}
    objections.extend([f for f in flags if f in severe])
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
      "shortlist_count":len(picks),"top_candidates":[{"token_name":x.get("token_name"),"token_symbol":x.get("token_symbol"),
      "token_address":x.get("token_address"),"price_usd":x.get("price_usd"),"pool_age_hours":x.get("pool_age_hours"),
      "liquidity_usd":x.get("liquidity_usd"),"volume_24h_usd":x.get("volume_24h_usd"),
      "decision":x.get("decision_label"),"reasons":x.get("reasons"),"objections":x.get("objections"),
      "security_status":x.get("security_status"),"url":x.get("url")} for x in picks[:5]]}
