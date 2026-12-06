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


def _explorer_token_url(chain: str, address: str) -> str:
    bases = {
        "solana": "https://solscan.io/token/",
        "bsc": "https://bscscan.com/token/",
        "base": "https://basescan.org/token/",
        "ethereum": "https://etherscan.io/token/",
    }
    return bases.get(chain, "") + address if chain in bases and address else ""


def _usd(value: Any) -> str:
    try:
        return f"${float(value):,.0f}"
    except (TypeError, ValueError):
        return "暂无数据"


def send_golden_leaderboard(tracker: dict[str, Any]) -> dict[str, Any]:
    """Send a concise, plain-language 24-hour first-observed performance report."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0}

    rows = tracker.get("top_10_24h") or []
    lines = [
        "🏆 新币24小时观察榜（系统首次发现后）",
        f"近24小时新发现 {tracker.get('cohort_count_24h', 0)} 个｜已复查 {tracker.get('observed_count_24h', 0)} 个｜等待复查 {tracker.get('awaiting_followup_count_24h', 0)} 个",
        "说明：最高/当前倍数，都是相对系统第一次发现时的市值；不是买入收益。",
        "",
    ]
    if not rows:
        lines.extend([
            "目前还没有完成至少两次观测的币。",
            "系统会继续复查；数据不足时不做排名。",
        ])
    else:
        for i, row in enumerate(rows[:6], 1):
            chain = str(row.get("chain") or "").lower()
            chain_name = {"solana": "Solana", "bsc": "BNB链", "base": "Base", "ethereum": "以太坊"}.get(chain, chain)
            symbol = str(row.get("symbol") or "未知币")
            name = str(row.get("name") or "").strip()
            initial = row.get("initial_market_cap_usd")
            current = row.get("current_market_cap_usd")
            peak = row.get("peak_market_cap_usd")
            peak_multiple = float(row.get("peak_multiple") or 0)
            current_multiple = float(row.get("current_multiple") or 0)
            peak_gain = (peak_multiple - 1) * 100
            current_gain = (current_multiple - 1) * 100
            drawdown = float(row.get("drawdown_from_peak_pct") or 0)
            address = str(row.get("address") or "")
            explorer = _explorer_token_url(chain, address)
            metric_label = "FDV估算" if row.get("metric") == "fdv_proxy" else "市值"
            risk_flags = row.get("risk_flags") or []
            lines.extend([
                f"{i}. ${symbol}｜{chain_name}" + (f"｜{name}" if name and name.lower() != symbol.lower() else ""),
                f"表现：最高 {peak_multiple:.2f} 倍（+{peak_gain:.1f}%）；现在 {current_multiple:.2f} 倍（{current_gain:+.1f}%）",
                f"{metric_label}：首次 {_usd(initial)} → 现在 {_usd(current)} → 最高 {_usd(peak)}",
                f"走势：从发现后的最高点回落 {abs(drawdown):.1f}%" if drawdown < 0 else "走势：目前仍在观测高点",
                f"流动性：{_usd(row.get('liquidity_usd'))}｜24小时成交量：{_usd(row.get('volume_24h_usd'))}",
                f"合约地址：{address or '数据源未提供'}",
                f"查看合约：{explorer}" if explorer else "查看合约：暂无浏览器链接",
                f"风险提示：{'；'.join(str(x) for x in risk_flags[:3])}" if risk_flags else "风险提示：尚无完整合约安全检测结果，不能视为安全",
                "",
            ])
        if len(rows) > 6:
            lines.append(f"另有 {len(rows) - 6} 个完成复查的项目未在本条展开。")
    lines.extend([
        "重要：这是发现后的表现记录，不代表现在还能买到同样价格，也不是买入建议。",
        "合约地址请核对链别；不要只凭倍数追高。",
    ])
    message = "\n".join(lines)
    if len(message) > 3900:
        message = message[:3850] + "\n…内容较长，已缩短；请查看系统报告。"
    return _send_text(token, chat_id, message)
