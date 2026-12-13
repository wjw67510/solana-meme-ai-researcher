from __future__ import annotations

from typing import Any


GRICE_COMMUNICATION_POLICY = {
    "quality": "只陈述可追溯到输入字段的事实；未知不补全，不把缺失当作安全。",
    "quantity": "给出足以判断的关键数据与风险，不堆砌重复信息，也不隐去重要限制。",
    "relevance": "只保留与候选早期交易、流动性、合约安全、钱包行为和数据覆盖有关的信息。",
    "manner": "结论简洁明确，区分已核实、观察、推断、未知和未覆盖。",
}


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


def _candidate_review(item: dict[str, Any], historical_review: dict[str, Any],
                      wallet_watch: dict[str, Any]) -> dict[str, Any]:
    notes: list[dict[str, str]] = []

    def add(role: str, status: str, evidence: str) -> None:
        notes.append({"role": role, "status": status, "evidence": evidence})

    chain = str(item.get("chain") or "unknown").upper()
    liq = float(item.get("liquidity_usd") or 0)
    vol = float(item.get("volume_24h_usd") or 0)
    buys = int(item.get("buys_24h") or 0)
    sells = int(item.get("sells_24h") or 0)
    age = item.get("pool_age_hours")
    add(ROLE_NAMES[0], "已执行",
        f"协调{chain}候选证据；池龄={age if age is not None else '未知'}小时，当前决策={item.get('gem_grade') or item.get('decision') or '未决'}。")
    add(ROLE_NAMES[1], "已检查",
        f"流动性USD {liq:,.0f}；24小时成交量USD {vol:,.0f}；买/卖笔数{buys}/{sells}；数据来源={','.join(item.get('sources') or []) or '未知'}。")

    social_count = int(item.get("social_links_count") or 0)
    add(ROLE_NAMES[2], "发现链接" if social_count else "证据不足",
        f"公开链接{social_count}个；X粉丝状态={item.get('x_followers_status') or '未知'}。链接存在不等于真实活跃用户。")

    creator_known = item.get("creator_launch_history") is not None
    add(ROLE_NAMES[3], "已验证" if creator_known else "未知",
        str(item.get("creator_history_status") or "未接入可核验创建者历史；不得猜测。"))

    overlap = item.get("smart_wallets") or []
    wallet_status = wallet_watch.get("status", "unknown")
    add(ROLE_NAMES[4], "发现重合" if overlap else ("观察源已运行但无重合" if wallet_status == "ok" else "数据源未配置/不可用"),
        f"候选公开钱包重合{len(overlap)}个；钱包观察状态={wallet_status}。排行榜或共同持仓不构成跟单依据。")

    security_checked = bool(item.get("ave_risk_checked"))
    flags = list(item.get("risk_flags") or []) + list(item.get("ave_risk_flags") or [])
    security_status = item.get("ave_security_status") or "未完成独立合约风险检查"
    add(ROLE_NAMES[5], "检查完成" if security_checked and not flags else ("发现风险" if flags else "未充分验证"),
        f"{security_status}；创建者持仓={item.get('ave_creator_percent', '未知')}%；前10持有人集中度={item.get('ave_top10_holder_percent', '未知')}%；持有人记录={item.get('ave_holder_rows_checked', 0)}条；权限字段={item.get('ave_permissions') or '未知'}；风险标记：{'；'.join(flags) if flags else '当前已取得数据未触发已知规则'}。")

    samples = int(historical_review.get("sample_count") or 0)
    add(ROLE_NAMES[6], "有观察样本" if samples else "样本不足",
        f"连续快照可匹配样本{samples}；这是前瞻观察统计，不等于严格样本外策略回测。")

    objections = list(item.get("objections") or [])
    if item.get("dexscreener_boosted"):
        objections.append("检测到付费Boost推广，不可视为自然需求")
    if item.get("community_takeover"):
        objections.append("检测到社区接管标记，接管方身份未核实")
    add(ROLE_NAMES[7], "提出反对意见" if objections else "未发现额外反对项",
        "；".join(str(x) for x in objections) if objections else "未发现额外反对项不代表安全；仍需考虑数据覆盖盲区。")

    passed = item.get("gem_grade") == "STRONG_WATCH"
    add(ROLE_NAMES[8], "通过严格观察门槛" if passed else "暂不推荐",
        "只有多源短线买盘共振且合约风险检查成功的候选才可进入重点观察；这不是买入指令。")

    return {
        "chain": item.get("chain"),
        "token_address": item.get("token_address"),
        "token_symbol": item.get("token_symbol"),
        "decision": item.get("decision_label") or item.get("decision") or "暂不推荐",
        "role_reviews": notes,
        "blockers": [n["evidence"] for n in notes if n["status"] in {
            "未知", "证据不足", "样本不足", "未充分验证", "数据源未配置/不可用", "发现风险"
        }],
    }


def run_team_review(
    results: list[dict[str, Any]],
    decision_summary: dict[str, Any],
    historical_review: dict[str, Any] | None = None,
    wallet_watch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run nine auditable deterministic research roles; no external LLM or paid model key."""
    historical_review = historical_review or {}
    wallet_watch = wallet_watch or {}
    reviews = [_candidate_review(item, historical_review, wallet_watch) for item in results]
    shortlist = int(decision_summary.get("shortlist_count") or 0)
    samples = int(historical_review.get("sample_count") or 0)
    unknown_social = sum(1 for item in results if item.get("x_followers") is None)
    unknown_creator = sum(1 for item in results if item.get("creator_launch_history") is None)
    security_complete = sum(
        1 for item in results
        if bool(item.get("ave_risk_checked")) and bool(item.get("ave_security_complete"))
    )
    social_evidence = sum(
        1 for item in results
        if item.get("social_links_count") or item.get("x_followers") is not None
    )
    creator_evidence = sum(1 for item in results if item.get("creator_launch_history") is not None)
    wallet_evidence = sum(1 for item in results if item.get("wallet_flow", {}).get("status") == "observed")
    role_execution = [
        {"role": ROLE_NAMES[0], "status": "已完成协调", "candidate_count": len(reviews),
         "evidence_count": len(reviews), "note": "统一候选身份、链别、池龄和决策状态。"},
        {"role": ROLE_NAMES[1], "status": "已完成字段检查", "candidate_count": len(reviews),
         "evidence_count": len(reviews), "note": "使用已采集的链上行情与成交字段；不代表覆盖所有池。"},
        {"role": ROLE_NAMES[2], "status": "有公开社交证据" if social_evidence else "数据不足",
         "candidate_count": len(reviews), "evidence_count": social_evidence,
         "note": "只检查已采集的公开链接与受众字段，不伪称已完成全网舆情搜索。"},
        {"role": ROLE_NAMES[3], "status": "有创建者历史证据" if creator_evidence else "数据源未完整接入",
         "candidate_count": len(reviews), "evidence_count": creator_evidence,
         "note": "只认可可核验的创建者历史；未知不当作无风险。"},
        {"role": ROLE_NAMES[4], "status": "有钱包流证据" if wallet_evidence or wallet_watch.get("status") == "ok" else "观察源受限",
         "candidate_count": len(reviews), "evidence_count": wallet_evidence,
         "note": "基于已观察的池内成交与明确钱包名单；不是全链聪明钱扫描。"},
        {"role": ROLE_NAMES[5], "status": "完整检查" if security_complete == len(reviews) and reviews else "部分或缺失",
         "candidate_count": len(reviews), "evidence_count": security_complete,
         "note": "只有完整安全字段才计为完整检查；不完整候选继续拦截。"},
        {"role": ROLE_NAMES[6], "status": "有历史样本" if samples else "样本不足",
         "candidate_count": len(reviews), "evidence_count": samples,
         "note": "当前是前瞻观察统计，不冒充样本外回测。"},
        {"role": ROLE_NAMES[7], "status": "已完成反方规则复核", "candidate_count": len(reviews),
         "evidence_count": sum(1 for item in results if item.get("objections") or item.get("risk_flags")),
         "note": "检查风险标记、推广、卖压及数据盲区。"},
        {"role": ROLE_NAMES[8], "status": "已完成汇总", "candidate_count": len(reviews),
         "evidence_count": shortlist, "note": "严格门槛不通过则保持暂不推荐。"},
    ]
    return {
        "mode": "deterministic_multi_role_review",
        "roles_total": len(ROLE_NAMES),
        "roles_run": list(ROLE_NAMES),
        "role_execution": role_execution,
        "candidates_reviewed": len(reviews),
        "shortlist_count": shortlist,
        "unknown_x_audience_count": unknown_social,
        "unknown_creator_history_count": unknown_creator,
        "wallet_monitor_status": wallet_watch.get("status", "unknown"),
        "historical_sample_count": int(historical_review.get("sample_count") or 0),
        "candidate_reviews": reviews,
        "communication_policy": dict(GRICE_COMMUNICATION_POLICY),
        "communication_policy_name": "Grice cooperative principle",
        "team_conclusion": (
            "九个本地研究岗位均已执行；只有通过真实池龄、流动性、成交活跃、短线独立买家、"
            "多源交叉及成功合约风险检查的候选才进入严格重点观察。缺失数据不补零、不推断为安全。"
        ),
        "limitations": [
            "九个岗位是可复现的本地规则流程，不是九个独立常驻大语言模型代理。",
            "X粉丝/互动、创建者历史及全链聪明钱发现并未完整接通；缺失项保持未知。",
            "自定义公开钱包只读用户明确加入的地址；Pump.fun排行榜仅覆盖其支持的数据范围。",
            "连续快照表现是前瞻观察，不等于严格样本外策略回测或可成交收益。",
        ],
    }
