from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _message(report: dict[str, Any], candidates: list[dict[str, Any]]) -> str:
    lines = [
        "🔎 Solana + BNB 新币观察提醒",
        f"扫描时间：{report.get('generated_at', '未知')}",
        f"本轮候选：{len(candidates)} 个",
        "",
    ]
    for item in candidates[:8]:
        lines.extend([
            f"【{str(item.get('chain', 'unknown')).upper()}】{item.get('token_name', 'Unknown')}（{item.get('token_symbol', 'N/A')}）",
            f"合约：{item.get('token_address', '未知')}",
            f"价格：{item.get('price_usd') or '未知'} USD",
            f"流动性：{item.get('liquidity_usd', '未知')} USD",
            f"24h成交量：{item.get('volume_24h_usd', '未知')} USD",
            f"买/卖笔数：{item.get('buys_24h', '?')}/{item.get('sells_24h', '?')}",
            f"观察结论：{item.get('decision', '待复核')}",
            f"社交：{item.get('social_status') or '未知'}；X：{item.get('x_url') or '未提供'}；TG：{item.get('telegram_url') or '未提供'}",
            f"X粉丝：{item.get('x_followers_status') or '未查询'}；创建者历史：{item.get('creator_history_status') or '未知'}",
            f"推广标记：Boost={item.get('dexscreener_boosted', False)}；社区接管={item.get('community_takeover', False)}",
            f"周榜观察钱包重合：{item.get('smart_wallet_overlap_count', 0)} 个；钱包：{', '.join(item.get('smart_wallets') or []) or '暂无匹配'}",
            f"风险：{'；'.join(item.get('objections') or item.get('risk_flags') or []) or '仍需独立核查'}",
            "",
        ])
    lines.append("注意：规则筛选不是上涨概率或买入指令；新币可能快速归零。")
    return "\n".join(lines)[:3900]


def _send_text(token: str, chat_id: str, text: str) -> dict[str, Any]:
    payload = urlencode({"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}).encode()
    request = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))
        if isinstance(result, dict) and result.get("ok"):
            return {"status": "sent", "sent": 1}
        description = result.get("description", "Telegram API rejected the message") if isinstance(result, dict) else "Invalid Telegram response"
        return {"status": "send_failed", "sent": 0, "message": str(description)[:240]}
    except HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
            detail = str(body.get("description") or f"Telegram HTTP {exc.code}")
        except (ValueError, OSError):
            detail = f"Telegram HTTP {exc.code}"
        return {"status": "send_failed", "sent": 0, "message": detail[:240]}
    except (URLError, TimeoutError, ValueError, OSError):
        return {"status": "send_failed", "sent": 0, "message": "Telegram network or response error"}


def send_test_message() -> dict[str, Any]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0, "message": "Telegram secrets not configured"}
    result = _send_text(token, chat_id, "✅ Telegram 通知测试成功。Solana + BNB 新币研究系统已能向此聊天发送消息。")
    if result["status"] == "sent":
        result["message"] = "Telegram test message delivered"
    return result


def send_candidate_alerts(report: dict[str, Any], state_path: Path) -> dict[str, Any]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0, "message": "Telegram secrets not configured"}

    candidates = (report.get("decision_summary") or {}).get("top_candidates") or []
    if not candidates:
        return {"status": "no_candidates", "sent": 0, "message": "No shortlisted tokens this scan"}

    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}

    pending = []
    for item in candidates:
        address = str(item.get("token_address") or "").strip()
        chain = str(item.get("chain") or "").lower()
        if address and chain:
            key = f"{chain}:{address.lower()}"
            if key not in state:
                pending.append((key, item))
    if not pending:
        return {"status": "already_sent", "sent": 0, "message": "All shortlisted token contracts were already alerted"}

    result = _send_text(token, chat_id, _message(report, [item for _, item in pending]))
    if result["status"] != "sent":
        return result

    for key, _ in pending:
        state[key] = report.get("generated_at", "sent")
    if len(state) > 2000:
        state = dict(list(state.items())[-1500:])
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"status": "sent", "sent": len(pending), "message": "Telegram candidate alert delivered"}


def send_golden_leaderboard(tracker: dict[str, Any]) -> dict[str, Any]:
    """Send only repeat-observed 24-hour cohort results; otherwise report accumulation."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0}
    rows = tracker.get("top_10_24h") or []
    lines = [
        "🏆 金狗趋势榜｜24H首次发现追踪",
        f"已追踪：{tracker.get('tracked_tokens', 0)} 个｜已复查：{tracker.get('observed_count_24h', 0)} 个｜等待下轮复查：{tracker.get('awaiting_followup_count_24h', 0)} 个",
        f"AVE 多榜：{'已连接' if tracker.get('ave_connected') else '未连接（待配置 AVE_API_KEY）'}",
        "",
    ]
    if not rows:
        lines.extend([
            "目前尚无完成至少两次观测的有效榜单样本。",
            "系统正在累计首次发现后的价格/市值变化；不会把刚发现的币虚报成 1 倍金狗。",
            "样本包括后续上涨和下跌项目，不只保留赢家。",
        ])
    else:
        for i, row in enumerate(rows[:10], 1):
            metric = "FDV代理" if row.get("metric") == "fdv_proxy" else "市值"
            lines.append(f"{i}. [{row.get('chain')}] ${row.get('symbol')}｜{metric}最高 {row.get('peak_multiple', 0):.2f}x｜当前 {row.get('current_multiple', 0):.2f}x｜距峰值 {row.get('drawdown_from_peak_pct', 0):.1f}%")
            lines.append(f"   首次 ${row.get('initial_market_cap_usd', 0):,.0f} → 观测峰值 ${row.get('peak_market_cap_usd', 0):,.0f}")
    lines.extend(["", "统计从系统首次发现后开始；历史盘中高点不补造，不代表可成交收益或买入建议。"])
    return _send_text(token, chat_id, "\\n".join(lines)[:3900])
