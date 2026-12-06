from __future__ import annotations

from typing import Any


ROLE_NAMES = (
    "总指挥与证据协调员",
    "链上与市场数据研究员",
    "社交与社区研究员",
    "创建者与历史项目研究员",
    "聪明钱与钱包观察员",
    "合约与流动性风险审查员",
    "统计回测研究员",
    "反方质疑与独立复核员",
    "最终决策汇总员",
)


def _candidate_review(item: dict[str, Any], historical_review: dict[str, Any]) -> dict[str, Any]:
    notes: list[dict[str, str]] = []
    def add(role: str, status: str, evidence: str) -> None:
        notes.append({"role": role, "status": status, "evidence": evidence})

    liq = float(item.get("liquidity_usd") or 0)
    vol = float(item.get("volume_24h_usd") or 0)
    buys = int(item.get("buys_24h") or 0)
    sells = int(item.get("sells_24h") or 0)
    add("市场数据研究员", "已检查", f"流动性 ${liq:,.0f}；24小时成交量 ${vol:,.0f}；买/卖 {buys}/{sells}。")
    social_count = int(item.get("social_links_count") or 0)
    add("社交社区研究员", "发现链接" if social_count else "证据不足",
        f"公开链接 {social_count} 个；X粉丝：{item.get('x_followers_status') or '未知'}。链接存在不等于真实活跃用户。")
    creator_status = item.get("creator_history_status") or "未知"
    add("创建者历史研究员", "已验证" if item.get("creator_launch_history") is not None else "未知",
        str(creator_status))
    overlap = item.get("smart_wallets") or []
    add("聪明钱观察员", "发现重合" if overlap else "暂无重合证据",
        f"公开观察钱包持仓重合 {len(overlap)} 个；不能据此跟单。")
    ave_status = item.get("ave_security_status") or "未完成独立合约检查"
    flags = list(item.get("risk_flags") or []) + list(item.get("ave_risk_flags") or [])
    add("合约与流动性风险审查员", "有风险标记" if flags else ("已检查但不等于安全" if item.get("ave_security_status") else "未充分验证"),
        f"{ave_status}；风险标记：{'；'.join(flags) if flags else '当前可用数据未触发规则'}。")
    samples = int(historical_review.get("sample_count") or 0)
    add("统计回测研究员", "有观察样本" if samples else "样本不足",
        f"相邻快照可匹配样本 {samples}；不是严格策略回测，也不能证明未来收益。")
    objections = list(item.get("objections") or [])
    if item.get("dexscreener_boosted"):
        objections.append("检测到 Boost 推广标记，不能当作自然热度")
    if item.get("community_takeover"):
        objections.append("检测到社区接管标记，需核实接管方身份")
    add("反方质疑员", "提出反对意见" if objections else "未发现额外反对项",
        "；".join(objections) if objections else "仍存在数据源覆盖不足，不将未发现风险解释为安全。")
    passed = item.get("decision") == "SHORTLIST"
    add("最终决策汇总员", "进入重点观察名单" if passed else "暂不推荐",
        "沿用硬性筛选结论；任何关键安全信息未知时，不升级为买入建议。")
    return {
        "chain": item.get("chain"),
        "token_address": item.get("token_address"),
        "token_symbol": item.get("token_symbol"),
        "decision": item.get("decision_label") or item.get("decision") or "暂不推荐",
        "role_reviews": notes,
        "blockers": [n["evidence"] for n in notes if n["status"] in {"未知", "证据不足", "样本不足", "未充分验证"}],
    }


def run_team_review(
    results: list[dict[str, Any]],
    decision_summary: dict[str, Any],
    historical_review: dict[str, Any] | None = None,
    wallet_watch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run every deterministic research role on each scan; no external LLM or paid key required."""
    historical_review = historical_review or {}
    wallet_watch = wallet_watch or {}
    reviews = [_candidate_review(item, historical_review) for item in results]
    shortlist = int(decision_summary.get("shortlist_count") or 0)
    unknown_social = sum(1 for item in results if item.get("x_followers") is None)
    unknown_creator = sum(1 for item in results if item.get("creator_launch_history") is None)
    return {
        "mode": "deterministic_multi_role_review",
        "roles_total": len(ROLE_NAMES),
        "roles_run": list(ROLE_NAMES),
        "candidates_reviewed": len(reviews),
        "shortlist_count": shortlist,
        "unknown_x_audience_count": unknown_social,
        "unknown_creator_history_count": unknown_creator,
        "wallet_monitor_status": wallet_watch.get("status", "unknown"),
        "historical_sample_count": int(historical_review.get("sample_count") or 0),
        "candidate_reviews": reviews,
        "team_conclusion": (
            "团队完成多角色交叉检查；仅将通过早期规则筛选的项目列为重点观察，"
            "关键数据缺失、合约安全未知或样本不足均明确保留，不以角色投票掩盖风险。"
        ),
        "limitations": [
            "当前角色由本地可复现规则执行，不是九个独立常驻大语言模型代理。",
            "未接通的 X 粉丝、创建者历史和链上持仓字段保持未知，不推测或补零。",
            "统计角色当前只使用连续采集快照，不宣称完成严格的样本外策略回测。",
        ],
    }
