from __future__ import annotations

import json
import math
import os
import tempfile
import unicodedata
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from html import escape
from pathlib import Path
from typing import Any, Callable

from meme_researcher.identity import normalize_chain_address, token_identity
from meme_researcher.decision import classify_old_coin_pump_watch, launch_safety_hard_blockers, launch_wallet_risk_observations
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    """Atomically replace Telegram delivery state so interrupted writes cannot corrupt it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise

def _grice_evidence_lines(item: dict[str, Any] | None = None) -> list[str]:
    """Render concise evidence discipline and optional decoded Pump.fun observations."""
    lines = [
        "证据纪律：事实只依据已取得的数据；缺失标未知；推断须标明；观察不等于买入信号。",
    ]
    activity = item.get("pump_fun_activity") if isinstance(item, dict) else None
    if not isinstance(activity, dict):
        return lines
    status = str(activity.get("status") or "unknown")
    status_label = {"alert": "观察到大额买入行为", "observed": "已观察到交易", "unknown": "数据未知", "not_observed": "当前未观察到匹配交易"}.get(status, "状态未知")
    def metric(key: str, suffix: str = "") -> str:
        value = activity.get(key)
        if isinstance(value, bool) or value is None:
            return "未知"
        try:
            number = float(value)
            if not math.isfinite(number):
                return "未知"
            return f"{number:,.6g}{suffix}"
        except (TypeError, ValueError, OverflowError):
            return "未知"
    lines.append(
        "Pump.fun资金观察（非买入信号）："
        f"{status_label}；窗口={metric('rolling_window_seconds', '秒')}；"
        f"买入={metric('rolling_buy_sol', ' SOL')}；卖出={metric('rolling_sell_sol', ' SOL')}；"
        f"净流入CVD={metric('rolling_cvd_sol', ' SOL')}；"
        f"独立买家={metric('rolling_independent_buyers')}；事件数={metric('event_count')}。"
    )
    lines.append("Pump.fun覆盖范围：" + str(activity.get("coverage") or "未知；未证明完整覆盖"))
    return lines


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
            f"最终结论：{'🟢 可考虑买入' if item.get('trade_action') == '可考虑买入' else '🔴 不买'}",
            f"原因：{item.get('trade_action_reason') or item.get('decision', '关键证据不足')}",
            f"社区情况：{item.get('community_activity_status') or '未核验社区实际活动'}",
            f"重复社区入口：{item.get('community_link_reuse_status') or '未分析'}",
            f"社区入口：X={item.get('x_url') or '无'}；TG={item.get('telegram_url') or '无'}；Discord={item.get('discord_url') or '无'}；GitHub={item.get('github_url') or '无'}；官网={item.get('website_url') or '无'}",
            f"X粉丝：{item.get('x_followers_status') or '未查询'}；创建者历史：{item.get('creator_history_status') or '未知'}",
            f"推广标记：Boost={item.get('dexscreener_boosted', False)}；社区接管={item.get('community_takeover', False)}",
            f"周榜观察钱包重合：{item.get('smart_wallet_overlap_count', 0)} 个；钱包：{', '.join(item.get('smart_wallets') or []) or '暂无匹配'}",
            f"风险：{'；'.join(item.get('objections') or item.get('risk_flags') or []) or '仍需独立核查'}",
            *_grice_evidence_lines(item),
            "",
        ])
    lines.append("说明：只有全部严格门槛通过才显示“可考虑买入”；其余一律“不买”。这不是收益保证；社区链接不等于真实活跃。")
    return "\n".join(lines)[:3900]


def _send_text(token: str, chat_id: str, text: str, parse_mode: str | None = None) -> dict[str, Any]:
    fields = {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    if parse_mode:
        fields["parse_mode"] = parse_mode
    payload = urlencode(fields).encode()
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
            message = result.get("result") if isinstance(result.get("result"), dict) else {}
            message_id = message.get("message_id")
            return {
                "status": "sent",
                "sent": 1,
                "message_id": message_id,
            }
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


def send_supply_scarcity_alerts(
    report: dict[str, Any], state_path: Path,
    now_provider: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Send bounded, per-token low-supply WATCH alerts with durable per-token delivery."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0, "message": "Telegram secrets not configured"}
    fresh, reason = _candidate_report_is_fresh(report, now=(now_provider or (lambda: datetime.now(timezone.utc)))())
    if not fresh:
        return {"status": "stale_data", "sent": 0, "message": reason}
    rows = report.get("supply_scarcity_watchlist") or []
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}

    pending = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        chain = str(row.get("chain") or "").strip().lower()
        address = str(row.get("token_address") or "").strip()
        try:
            supply = float(row.get("total_supply"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not chain or not address or not math.isfinite(supply) or supply <= 0 or supply > 21_000_000:
            continue
        if row.get("supply_source") != "AVE":
            continue
        symbol = str(row.get("token_symbol") or "").strip().upper()
        name = str(row.get("token_name") or "").strip().lower()
        equity_symbols = {
            "AAPL", "MSFT", "TSLA", "NVDA", "AMZN", "META", "GOOGL",
            "GOOG", "PLTR", "MSTR", "COIN", "HOOD", "AMD", "NFLX",
            "MU", "SNDK", "ORCL", "AVGO", "INTC", "QQQ", "SPY",
        }
        if (
            symbol in equity_symbols
            or symbol.endswith("C") and symbol[:-1] in equity_symbols
            or any(term in name for term in ("tokenized stock", "tokenized equity", "stock token", "equity token"))
            or (chain == "base" and address.lower().startswith("0xb200000000000000000000"))
        ):
            continue
        key = f"{chain}:{normalize_chain_address(chain, address)}"
        if key not in state:
            pending.append((key, row, supply))
    if not pending:
        return {"status": "already_sent_or_no_supply_candidates", "sent": 0}

    def display_number(value: Any, suffix: str = "") -> str:
        try:
            number = float(value)
            if not math.isfinite(number):
                return "未知"
            return f"{number:,.2f}{suffix}"
        except (TypeError, ValueError, OverflowError):
            return "未知"

    sent = 0
    failed = None
    # One token per Telegram message: no batch truncation can hide later candidates.
    # Only successfully delivered tokens are checkpointed; the next scan continues the queue.
    for key, row, supply in pending[:8]:
        mintable = row.get("supply_mintable")
        mint_text = "有增发权限" if mintable is True else "未发现增发权限" if mintable is False else "权限未知"
        verified = row.get("supply_verified") is True
        verification = "已链上核实" if verified else (
            "来源估算/待链上核实" if row.get("supply_verification_status") == "estimated"
            else "数据提供方报告/待链上核实"
        )
        blockers = row.get("watch_blockers") or []
        blockers_text = "；".join(str(item)[:100] for item in blockers[:4]) or "仍需独立安全和买盘核验"
        lines = [
            "🐶【低供应量优先雷达｜不是买入信号】",
            f"扫描时间：{report.get('generated_at', '未知')}",
            f"代币：{str(row.get('token_symbol') or '未知代币')[:64]}（{chain.upper()}）",
            f"总发行量：{display_number(supply)} 枚",
            f"目前流通：{display_number(row.get('circulating_supply'))} 枚（{display_number(row.get('circulating_supply_pct'), '%')}）",
            f"市值：{display_number(row.get('market_cap_usd'), ' 美元')}｜FDV：{display_number(row.get('fdv_usd'), ' 美元')}",
            f"增发情况：{mint_text}",
            f"交易池年龄：{display_number(row.get('pool_age_hours'))} 小时",
            f"供应量状态：{verification}",
            f"观察备注：{blockers_text}",
            f"合约地址：{address[:160]}",
            "结论：只触发优先跟踪，不代表买入；安全、LP、创建者和真实买盘仍须独立核验。",
        ]
        result = _send_text(token, chat_id, "\n".join(lines))
        if result.get("status") != "sent":
            failed = result
            break
        stamp = datetime.now(timezone.utc).isoformat()
        state[key] = {
            "first_alerted_at": stamp,
            "total_supply": supply,
            "token_address": address,
            "delivery_status": "sent",
        }
        _atomic_write_json(state_path, state)
        sent += 1

    if failed is not None:
        return {
            "status": "partial" if sent else failed.get("status", "send_failed"),
            "sent": sent,
            "alerted_count": sent,
            "remaining_count": len(pending) - sent,
            "message": str(failed.get("message") or "Telegram send failed")[:180],
        }
    return {
        "status": "sent",
        "sent": sent,
        "alerted_count": sent,
        "remaining_count": max(0, len(pending) - sent),
    }

def send_test_message() -> dict[str, Any]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0, "message": "Telegram secrets not configured"}
    result = _send_text(token, chat_id, "✅ Telegram 通知测试成功。四链 Meme 研究系统已能向此聊天发送消息。")
    if result["status"] == "sent":
        result["message"] = "Telegram test message delivered"
    return result


def _candidate_report_is_fresh(report: dict[str, Any], now: datetime | None = None) -> tuple[bool, str]:
    """Require a recent, parseable scan timestamp before any BUY-style alert."""
    raw = report.get("generated_at")
    if not isinstance(raw, str) or not raw.strip():
        return False, "缺少扫描生成时间"
    try:
        generated = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if generated.tzinfo is None:
            return False, "扫描生成时间缺少时区"
        generated = generated.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return False, "扫描生成时间格式无效"
    current = now or datetime.now(timezone.utc)
    age_seconds = (current.astimezone(timezone.utc) - generated).total_seconds()
    if age_seconds < -120:
        return False, "扫描时间异常超前"
    if age_seconds > 15 * 60:
        return False, "扫描数据超过15分钟，必须重新扫描"
    return True, "fresh"


def _candidate_within_recommendation_age(
    item: dict[str, Any],
    report_generated_at: str | None = None,
    now: datetime | None = None,
) -> bool:
    """Recompute token age at delivery time; never trust a frozen scan-time age."""
    ages = []
    for key in ("pool_age_hours", "ave_listing_age_hours"):
        raw = item.get(key)
        if raw is None:
            continue
        if isinstance(raw, bool):
            return False
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(value) or value < 0:
            return False
        ages.append(value)
    if not ages or not report_generated_at:
        return False
    try:
        generated = datetime.fromisoformat(str(report_generated_at).strip().replace("Z", "+00:00"))
        if generated.tzinfo is None:
            return False
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            return False
        elapsed_hours = (current.astimezone(timezone.utc) - generated.astimezone(timezone.utc)).total_seconds() / 3600
    except (TypeError, ValueError, OverflowError):
        return False
    if elapsed_hours < -2 / 60:
        return False
    return max(ages) + max(0.0, elapsed_hours) <= 12.0


def _candidate_has_complete_wallet_evidence(item: dict[str, Any]) -> bool:
    """Recheck the wallet-flow gate before Telegram emits a BUY-style alert."""
    gate = item.get("wallet_quality_gate")
    gate = gate if isinstance(gate, dict) else {}
    flow = item.get("wallet_flow")
    flow = flow if isinstance(flow, dict) else {}
    quality = flow.get("flow_quality")
    quality = quality if isinstance(quality, dict) else {}
    behavior = flow.get("wallet_behavior")
    behavior = behavior if isinstance(behavior, dict) else {}

    if gate.get("passed") is not True or gate.get("evidence_complete") is not True:
        return False
    if flow.get("status") != "observed" or quality.get("evidence_complete") is not True:
        return False
    if quality.get("feed_coverage_status") != "provider_attested_complete":
        return False
    if quality.get("status") != "BUY_SIDE_BUILDING":
        return False
    if gate.get("creator_wallet_known") is not True:
        return False
    if gate.get("creator_sell_status") != "no_creator_sell_in_observed_feed":
        return False
    if behavior.get("creator_sell_status") != "no_creator_sell_in_observed_feed":
        return False

    try:
        buyers = float(quality.get("unique_buyers_5m"))
        ratio = float(quality.get("buy_sell_amount_ratio_5m"))
        concentration = float(quality.get("top_buyer_token_share_5m_pct"))
    except (TypeError, ValueError, OverflowError):
        return False
    return (
        math.isfinite(buyers) and buyers >= 3
        and math.isfinite(ratio) and ratio > 1
        and math.isfinite(concentration) and 0 <= concentration < 50
    )


def send_candidate_alerts(
    report: dict[str, Any], state_path: Path,
    now_provider: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0, "message": "Telegram secrets not configured"}

    raw_candidates = (report.get("decision_summary") or {}).get("top_candidates") or []
    # Reject stale or malformed reports before interpreting candidate eligibility.
    clock = now_provider or (lambda: datetime.now(timezone.utc))
    scan_now = clock()
    fresh, freshness_reason = _candidate_report_is_fresh(report, now=scan_now)
    if not fresh:
        return {
            "status": "stale_data",
            "sent": 0,
            "message": f"拒绝发送买入候选提醒：{freshness_reason}",
            "rejected_non_strict_count": len(raw_candidates),
        }

    # Defense in depth: Telegram may only send a token that passed the complete
    # strict gate in this exact scan. Missing/false evidence is never upgraded.
    candidates = [
        item for item in raw_candidates
        if isinstance(item, dict)
        and item.get("gem_grade") == "STRONG_WATCH"
        and item.get("trade_action") == "可考虑买入"
        and item.get("security_checked") is True
        and item.get("security_complete") is True
        and item.get("security_fresh") is True
        and _candidate_has_complete_wallet_evidence(item)
        and not item.get("risk_observations")
    ]
    if not candidates:
        return {
            "status": "no_strict_golden_candidates" if raw_candidates else "no_candidates",
            "sent": 0,
            "message": "No token passed the complete strict recommendation gate this scan",
            "rejected_non_strict_count": len(raw_candidates),
        }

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
            key = f"{chain}:{normalize_chain_address(chain, address)}"
            if key not in state:
                pending.append((key, item))
    if not pending:
        return {"status": "already_sent", "sent": 0, "message": "All shortlisted token contracts were already alerted"}

    sent_tokens = 0
    sent_messages = 0
    for key, item in pending:
        # A long batch (or slow Telegram response) must not let a later
        # candidate start after this scan has crossed the freshness window.
        delivery_now = clock()
        fresh, freshness_reason = _candidate_report_is_fresh(report, now=delivery_now)
        if not fresh:
            return {
                "status": "stale_data",
                "sent": sent_tokens,
                "messages_sent": sent_messages,
                "message": f"停止发送后续候选提醒：{freshness_reason}",
            }
        if not _candidate_within_recommendation_age(item, report.get("generated_at"), delivery_now):
            return {
                "status": "age_limit_reached",
                "sent": sent_tokens,
                "messages_sent": sent_messages,
                "message": "停止发送后续候选提醒：候选在排队期间已超过12小时推荐上限",
            }
        chain = str(item.get("chain") or "unknown").lower()
        address = str(item.get("token_address") or "").strip()
        signal = item.get("short_window_signal") or {}
        chart, explorer = _token_links(chain, address)
        detail_lines = [
            "🚨 早期金狗研究提醒｜四链扫描",
            f"【{chain.upper()}】{item.get('token_name', 'Unknown')}（${item.get('token_symbol', 'N/A')}）",
            f"买入判断：{item.get('buyer_action') or ('🟢 可考虑买入' if item.get('trade_action') == '可考虑买入' else '🔴 不买')}",
            f"现在提醒的原因：{item.get('buyer_action_reason') or item.get('trade_action_reason') or '关键证据不足'}",
            *(
                [
                    f"🧪 模拟操盘：投入 ${item['paper_trade'].get('capital_usd', 100):,.2f}",
                    f"目标净赚：${item['paper_trade'].get('profit_target_usd', 1000):,.2f}（目标净值 ${item['paper_trade'].get('target_equity_usd', 1100):,.2f}）",
                    f"目标价：${item['paper_trade'].get('target_price_usd', 0):.12g}｜止损价：${item['paper_trade'].get('stop_price_usd', 0):.12g}",
                    f"模拟最大亏损：${item['paper_trade'].get('max_planned_loss_usd', 20):,.2f}；状态：{item['paper_trade'].get('status', '未知')}",
                    "仅模拟成交，不会连接钱包或自动下单。",
                ] if isinstance(item.get("paper_trade"), dict) else
                ["🧪 模拟操盘：尚未建立仓位（未达到完整模拟开仓条件）。"]
            ),
            f"研究等级：{item.get('decision', '观察')}｜信号分：{item.get('gem_score', '暂无')}/100",
            f"真实池龄：{item.get('pool_age_hours', '未知')} 小时",
            f"流动性：{_money(item.get('liquidity_usd'))}｜24h成交量：{_money(item.get('volume_24h_usd'))}",
            f"短线买盘：{signal.get('window', '暂无')}｜买入/卖出：{signal.get('buys', '未知')}/{signal.get('sells', '未知')}",
            *_grice_evidence_lines(item),
            f"独立买家/卖家：{signal.get('buyers', '未知')}/{signal.get('sellers', '未知')}｜买入占比：{signal.get('buy_pressure_pct', '未知')}%",
            f"5分钟/15分钟成交额：{_money(item.get('volume_5m_usd'))}/{_money(item.get('volume_15m_usd'))}｜5m占15m：{item.get('volume_acceleration_ratio', '未知')}",
            f"发行量：总量={item.get('ave_total_supply', '未知')}｜流通量={item.get('ave_circulating_supply', '未知')}｜流通比例={item.get('ave_circulating_supply_pct', '未知')}%｜小数位={item.get('ave_supply_decimals', '未知')}",
            f"增发权限：{'可继续增发' if item.get('ave_supply_mintable') is True else '已报告不可增发' if item.get('ave_supply_mintable') is False else '未知'}｜供应量来源：{item.get('ave_supply_source') or '未核实'}",
            f"数据来源数：{item.get('source_count', 0)}｜来源：{', '.join(item.get('sources') or []) or '未注明'}",
            f"入选依据：{'；'.join(item.get('reasons') or []) or '暂无'}",
            f"风险与待核实：{'；'.join(item.get('objections') or []) or '仍需人工复核'}",
            f"合约安全：{item.get('security_status') or '未知'}",
            f"源码验证：{'已验证开源' if item.get('contract_source_verified') is True else '未开源/未验证' if item.get('contract_source_verified') is False else '未知（不应推荐）'}",
            f"AVE风险分数：{item.get('ave_risk_score_pct') if item.get('ave_risk_score_pct') is not None else '暂无'} /100；项目拦截线：{item.get('ave_risk_score_block_threshold', 70)} /100；等级：{item.get('ave_risk_level') or '未知'}",
            f"AVE风险原因：{'；'.join(item.get('ave_risk_flags') or []) or '未返回明确风险项'}",
            f"行情图：{chart}",
            f"链上查询：{explorer}",
            "说明：这是研究筛选，不是买入指令或收益保证；Meme币可能快速归零。",
        ]
        result = _send_text(token, chat_id, "\n".join(detail_lines))
        if result.get("status") != "sent":
            return {"status": "partial_or_failed", "sent": sent_tokens, "messages_sent": sent_messages,
                    "message": result.get("message", "Telegram detail message failed")}
        sent_messages += 1
        result = _send_text(token, chat_id, address)
        if result.get("status") != "sent":
            return {"status": "partial_or_failed", "sent": sent_tokens, "messages_sent": sent_messages,
                    "message": result.get("message", "Telegram contract message failed")}
        sent_messages += 1
        state[key] = report.get("generated_at", "sent")
        sent_tokens += 1
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    if len(state) > 2000:
        state = dict(list(state.items())[-1500:])
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"status": "sent", "sent": sent_tokens, "messages_sent": sent_messages,
            "message": "Telegram candidate detail and copyable address delivered"}


def send_recommendation_followup_alerts(
    summary: dict[str, Any], state_path: Path, include_all: bool = False,
    checkpoint_callback=None,
) -> dict[str, Any]:
    """Send resumable alerts with durable intent, bounded messages and fair retries."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0, "sent_identities": [], "sent_events": []}
    records = summary.get("records") or []
    urgent = [
        row for row in records
        if isinstance(row, dict) and (
            row.get("security_alert_pending") or row.get("security_alert_this_run")
            or row.get("liquidity_alert_this_run")
            or (
                isinstance(row.get("paper_trade"), dict)
                and (row["paper_trade"].get("closed_this_run") is True
                     or row["paper_trade"].get("status") == "RISK_EXIT_PENDING")
            ) or (
                (row.get("checked_this_run") or (include_all and row.get("attempted_this_run"))) and (
                    include_all
                    or row.get("status") == "疑似跑路/严重崩盘"
                    or (row.get("max_drawdown_pct") is not None and row["max_drawdown_pct"] <= -30)
                    or (row.get("liquidity_change_pct") is not None and row["liquidity_change_pct"] <= -50)
                )
            )
        )
    ]
    if not urgent:
        return {"status": "no_material_change", "sent": 0, "sent_identities": [], "sent_events": []}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}

    def _identity(row: dict[str, Any]) -> tuple[str, str]:
        return token_identity(row.get("chain"), row.get("token_address"))

    def _pool_state_key(row: dict[str, Any]) -> str:
        identity = _identity(row)
        raw_pool = str(row.get("pool_address") or row.get("pair_address") or "").strip()
        if not raw_pool:
            return f"{identity[0]}:{identity[1]}"
        pool = normalize_chain_address(identity[0], raw_pool)
        return f"{identity[0]}:{identity[1]}:{pool}"

    def _last_attempt(saved: Any) -> str:
        if not isinstance(saved, dict):
            return ""
        return str(saved.get("last_attempt_at") or saved.get("sent_at") or "")

    # Security events take priority. Failed/previously sent alerts rotate by
    # last attempt so a poison message cannot block the rest of the queue.
    urgent.sort(key=lambda row: (
        0 if row.get("security_alert_pending") or row.get("security_alert_this_run") else 1,
        _last_attempt(state.get(_pool_state_key(row))),
    ))

    pending_to_send = []
    sent_identity_set: set[tuple[str, str]] = set()
    sent_events: list[dict[str, Any]] = []
    for row in urgent:
        identity = _identity(row)
        key = _pool_state_key(row)
        pending_reasons = [
            str(value) for value in (
                row.get("security_alert_pending_reasons") or row.get("security_alert_reasons") or []
            ) if isinstance(value, str) and value
        ]
        # Backward compatibility for same-run liquidity alerts created before
        # the durable pending-event migration.
        liquidity_reason = row.get("liquidity_alert_reason")
        if row.get("liquidity_alert_this_run") and isinstance(liquidity_reason, str) and liquidity_reason:
            legacy_liquidity_reason = "流动性警报：" + liquidity_reason
            if legacy_liquidity_reason not in pending_reasons:
                pending_reasons.append(legacy_liquidity_reason)
        observed_risks = [
            str(value) for value in (row.get("security_alert_pending_observed_risks") or [])
            if isinstance(value, str) and value
        ]
        event_id = row.get("security_alert_pending_event_id")
        signature = (
            f"security-event:{event_id}" if isinstance(event_id, str) and event_id
            else f"{row.get('status')}|{row.get('current_multiple')}|{row.get('liquidity_change_pct')}|"
                 f"{'；'.join(pending_reasons)}|{'；'.join(observed_risks)}|"
                 f"{row.get('liquidity_interval_change_pct')}|{row.get('liquidity_alert_reason')}|"
                 f"{(row.get('paper_trade') or {}).get('status')}|"
                 f"{(row.get('paper_trade') or {}).get('exit_reason')}|"
                 f"{(row.get('paper_trade') or {}).get('realized_pnl_usd')}"
        )
        saved = state.get(key)
        if isinstance(event_id, str) and event_id and isinstance(saved, dict):
            if saved.get("event_id") == event_id and saved.get("complete") is True:
                new_risks = set(observed_risks) - set(saved.get("observed_risks") or [])
                new_reasons = set(pending_reasons) - set(saved.get("pending_reasons") or [])
                if not new_risks and not new_reasons:
                    if identity[0] and identity[1]:
                        sent_identity_set.add(identity)
                        sent_events.append({
                            "chain": identity[0], "token_address": identity[1],
                            "event_id": event_id,
                            "pending_reasons": list(saved.get("pending_reasons") or []),
                            "observed_risks": list(saved.get("observed_risks") or []),
                        })
                    continue
        elif saved == signature or (
            isinstance(saved, dict) and saved.get("signature") == signature
            and saved.get("complete") is True
        ):
            if identity[0] and identity[1]:
                sent_identity_set.add(identity)
            continue
        delivered_chunks = set()
        if isinstance(saved, dict) and saved.get("signature") == signature:
            delivered_chunks = {
                index for index in saved.get("delivered_chunks", [])
                if isinstance(index, int) and not isinstance(index, bool) and index >= 0
            }
        pending_to_send.append((
            row, key, identity, signature, event_id, pending_reasons,
            observed_risks, delivered_chunks, saved,
        ))

    def _chunk_risks(risks: list[str]) -> list[list[str]]:
        chunks: list[list[str]] = []
        current: list[str] = []
        length = 0
        for risk in risks:
            segments = [risk[index:index + 1800] for index in range(0, max(1, len(risk)), 1800)]
            for segment in segments:
                if current and length + len(segment) + 2 > 2200:
                    chunks.append(current)
                    current = []
                    length = 0
                current.append(segment)
                length += len(segment) + 2
        if current:
            chunks.append(current)
        return chunks

    def _split_telegram_message(message: str, limit: int = 3500) -> list[str]:
        if len(message) <= limit:
            return [message]
        pieces: list[str] = []
        current = ""
        for raw_line in message.splitlines():
            segments = [raw_line[index:index + 3000] for index in range(0, max(1, len(raw_line)), 3000)]
            for segment in segments:
                line = segment
                if current and len(current) + len(line) + 1 > limit:
                    pieces.append(current)
                    current = ""
                if current:
                    current += "\n"
                current += line
        if current:
            pieces.append(current)
        return [
            (piece if index == 0 else f"🔎 告警内容续段（{index + 1}/{len(pieces)}）\n" + piece)
            for index, piece in enumerate(pieces)
        ]

    def _build_messages(
        row: dict[str, Any], reasons: list[str], risks: list[str],
        continuation: bool = False,
    ) -> list[str]:
        token_label = f"【{str(row.get('chain') or '').upper()}】" + "$" + str(row.get("token_symbol") or "未知")
        if continuation:
            base = [
                f"🔎 安全风险续报｜{token_label}",
                f"合约：{row.get('token_address')}",
            ]
            if reasons:
                base.append("新增待处理变化：" + "；".join(reasons))
        else:
            base = [
                "🔁 上一轮推荐回验结果（研究跟踪，不代表Telegram提醒已发送）" if include_all and row.get("status") not in {"疑似跑路/严重崩盘", "严重回撤/风险升高"} else "🔁 已推荐代币回验警报（研究跟踪，不代表Telegram提醒已发送）",
                token_label,
                f"回验结论：{row.get('status')}",
                "本轮行情未取得，价格倍数为上次有效观察" if not row.get("checked_this_run") else "本轮已取得新的行情观察",
                f"推荐基准价：{row.get('entry_price_usd') if row.get('entry_price_usd') is not None else '未知'}",
                f"最近有效价格：{row.get('current_price_usd') if row.get('current_price_usd') is not None else '未知'}",
                f"当前倍数：{row.get('current_multiple') if row.get('current_multiple') is not None else '未知'}x；历史最高：{row.get('max_multiple') if row.get('max_multiple') is not None else '未知'}x",
                f"最大回撤：{row.get('max_drawdown_pct') if row.get('max_drawdown_pct') is not None else '未知'}%；相对推荐时流动性变化：{row.get('liquidity_change_pct') if row.get('liquidity_change_pct') is not None else '未知'}%",
                f"短时流动性变化：{row.get('liquidity_interval_change_pct') if row.get('liquidity_interval_change_pct') is not None else '未知'}% / {row.get('liquidity_interval_minutes') if row.get('liquidity_interval_minutes') is not None else '未知'}分钟；警报：{row.get('liquidity_alert_reason') or '无'}",
                f"合约：{row.get('token_address')}",
                f"交易池：{row.get('pool_address') or row.get('pair_address') or '历史记录未保存'}",
                f"安全复核：{(row.get('security_review') or {}).get('status') or '未知'}；完整检查={((row.get('security_review') or {}).get('complete'))}",
                f"本轮安全数据：{row.get('security_review_status') or ('已更新' if row.get('security_review_checked_this_run') else '未取得新复核')}",
                f"安全变化：{'；'.join(reasons) or '无新增安全变化'}",
                "说明：安全变化提醒表示数据/风险信号发生变化；历史资料缺失时列出的风险仅代表本轮观察，不等于确认本轮新出现。数据缺失不会视为安全。",
                "证据纪律：只陈述已观察事实；缺失信息标未知；不把相关性说成因果；不把风险观察说成已确认跑路。",
            ]
        chunks = _chunk_risks(risks)
        if not chunks:
            raw_messages = ["\n".join(base)]
        else:
            raw_messages = []
            for index, chunk in enumerate(chunks):
                lines = list(base) if index == 0 else [
                    f"🔎 安全风险续报（第{index + 1}/{len(chunks)}段）",
                    token_label,
                    f"合约：{row.get('token_address')}",
                ]
                lines.append(f"本轮观察到的风险（不代表已确认新增；第{index + 1}/{len(chunks)}段）：")
                lines.extend(f"- {risk}" for risk in chunk)
                raw_messages.append("\n".join(lines))
        return [
            piece for raw_message in raw_messages
            for piece in _split_telegram_message(raw_message)
        ]

    def _build_market_message(row: dict[str, Any]) -> list[str]:
        token_label = f"【{str(row.get('chain') or '').upper()}】" + "$" + str(row.get("token_symbol") or "未知")
        lines = [
            f"📊 上一轮推荐回验结果｜{token_label}",
            f"合约：{row.get('token_address')}",
            f"状态：{row.get('status') or '未知'}",
            f"入选价格：{_money(row.get('entry_price_usd'))}",
            f"当前价格：{_money(row.get('current_price_usd'))}",
            f"当前倍数：{row.get('current_multiple') if row.get('current_multiple') is not None else '未知'}x",
            f"历史最高倍数：{row.get('max_multiple') if row.get('max_multiple') is not None else '未知'}x",
            f"最大回撤：{row.get('max_drawdown_pct') if row.get('max_drawdown_pct') is not None else '未知'}%",
            f"流动性变化：{row.get('liquidity_change_pct') if row.get('liquidity_change_pct') is not None else '未知'}%",
        ]
        paper = row.get("paper_trade") if isinstance(row.get("paper_trade"), dict) else None
        if paper:
            lines.extend([
                f"模拟操盘状态：{paper.get('status')}",
                f"模拟投入/目标净赚：${paper.get('capital_usd', 0):,.2f} / ${paper.get('profit_target_usd', 0):,.2f}",
                f"模拟浮动盈亏：{paper.get('unrealized_pnl_usd') if paper.get('unrealized_pnl_usd') is not None else '未知'} USD",
                f"模拟已实现盈亏：{paper.get('realized_pnl_usd') if paper.get('realized_pnl_usd') is not None else '尚未平仓'} USD",
                f"模拟退出原因：{paper.get('exit_reason') or '持仓中'}",
            ])
        if not row.get("checked_this_run"):
            lines.append("本轮行情未取得；以上仅为最近一次已保存的回验结果。")
        else:
            lines.append("本轮行情已更新。")
        return _split_telegram_message("\n".join(lines))

    def _build_liquidity_message(row: dict[str, Any], reasons: list[str]) -> list[str]:
        token_label = f"【{str(row.get('chain') or '').upper()}】" + "$" + str(row.get("token_symbol") or "未知")
        lines = [
            "🚨 快速流动性撤出告警｜独立事件消息",
            token_label,
            "告警依据：" + "；".join(reasons),
            f"流动性区间变化：{row.get('liquidity_interval_change_pct') if row.get('liquidity_interval_change_pct') is not None else '未知'}% / {row.get('liquidity_interval_minutes') if row.get('liquidity_interval_minutes') is not None else '未知'}分钟",
            f"最近有效流动性：{_money(row.get('current_liquidity_usd'))}",
            f"最近观察时间：{row.get('last_checked_at') or '未知'}",
            f"合约：{row.get('token_address')}",
            f"交易池：{row.get('pool_address') or row.get('pair_address') or '历史记录未保存'}",
            "说明：流动性快速下降可能导致无法退出；这不是买入建议。",
            "证据纪律：仅报告观测到的区间变化；未取得储备/交易证据时不推断具体撤池原因。",
        ]
        return _split_telegram_message("\n".join(lines))

    sent = 0
    messages_sent = 0
    failures = 0
    to_send = pending_to_send[:10]
    for (row, key, identity, signature, event_id, pending_reasons,
         observed_risks, delivered_chunks, saved) in to_send:
        liquidity_reasons = [
            reason for reason in pending_reasons if reason.startswith("流动性警报：")
        ]
        security_reasons = [
            reason for reason in pending_reasons if not reason.startswith("流动性警报：")
        ]
        if (isinstance(event_id, str) and event_id and isinstance(saved, dict)
                and saved.get("event_id") == event_id
                and isinstance(saved.get("messages"), list)):
            messages = list(saved["messages"])
            known_risks = set(saved.get("observed_risks") or [])
            known_reasons = set(saved.get("pending_reasons") or [])
            added_risks = [risk for risk in observed_risks if risk not in known_risks]
            added_reasons = [reason for reason in security_reasons if reason not in known_reasons]
            added_liquidity_reasons = [reason for reason in liquidity_reasons if reason not in known_reasons]
            if added_risks or added_reasons:
                messages.extend(_build_messages(row, added_reasons, added_risks, continuation=True))
            if added_liquidity_reasons:
                messages.extend(_build_liquidity_message(row, added_liquidity_reasons))
            known_risks.update(observed_risks)
            known_reasons.update(pending_reasons)
            stored_risks = sorted(known_risks)
            stored_reasons = sorted(known_reasons)
        else:
            if security_reasons or observed_risks:
                messages = _build_messages(row, security_reasons, observed_risks)
            elif row.get("checked_this_run") or row.get("attempted_this_run") or include_all:
                messages = _build_market_message(row)
            else:
                messages = []
            if liquidity_reasons:
                messages.extend(_build_liquidity_message(row, liquidity_reasons))
            stored_risks = sorted(set(observed_risks))
            stored_reasons = sorted(set(pending_reasons))
            delivered_chunks = set()

        delivered = set(delivered_chunks)
        failed_this_item = False
        for chunk_index, message in enumerate(messages):
            if chunk_index in delivered:
                continue
            # Persist an in-flight intent before sending. If the runner dies after
            # Telegram accepts the message, the next run retries at-least-once.
            state[key] = {
                "signature": signature,
                "event_id": event_id if isinstance(event_id, str) else None,
                "messages": messages,
                "delivered_chunks": sorted(delivered),
                "sending_chunk": chunk_index,
                "complete": False,
                "expected_chunks": len(messages),
                "observed_risks": stored_risks,
                "pending_reasons": stored_reasons,
                "last_attempt_at": datetime.now(timezone.utc).isoformat(),
                "failure_count": int(saved.get("failure_count", 0)) if isinstance(saved, dict) else 0,
            }
            state_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write_json(state_path, state)
            if callable(checkpoint_callback):
                try:
                    checkpoint_ok = checkpoint_callback(state_path, state)
                except Exception:
                    checkpoint_ok = False
                if checkpoint_ok is False:
                    failures += 1
                    failed_this_item = True
                    break

            result = _send_text(token, chat_id, message)
            if result.get("status") != "sent":
                failures += 1
                failed_this_item = True
                state[key]["sending_chunk"] = None
                state[key]["failure_count"] = state[key].get("failure_count", 0) + 1
                state[key]["last_attempt_at"] = datetime.now(timezone.utc).isoformat()
                _atomic_write_json(state_path, state)
                if callable(checkpoint_callback):
                    try:
                        checkpoint_callback(state_path, state)
                    except Exception:
                        pass
                break

            delivered.add(chunk_index)
            messages_sent += 1
            complete = len(delivered) == len(messages)
            state[key] = {
                "signature": signature,
                "event_id": event_id if isinstance(event_id, str) else None,
                "messages": messages,
                "delivered_chunks": sorted(delivered),
                "sending_chunk": None,
                "complete": complete,
                "expected_chunks": len(messages),
                "observed_risks": stored_risks,
                "pending_reasons": stored_reasons,
                "last_attempt_at": datetime.now(timezone.utc).isoformat(),
                "failure_count": int(saved.get("failure_count", 0)) if isinstance(saved, dict) else 0,
                "sent_at": datetime.now(timezone.utc).isoformat() if complete else (
                    saved.get("sent_at") if isinstance(saved, dict) else None
                ),
            }
            _atomic_write_json(state_path, state)
            if callable(checkpoint_callback):
                try:
                    checkpoint_ok = checkpoint_callback(state_path, state)
                except Exception:
                    checkpoint_ok = False
                if checkpoint_ok is False:
                    failures += 1
                    failed_this_item = True
                    break

        if failed_this_item:
            continue
        if identity[0] and identity[1]:
            sent_identity_set.add(identity)
            if isinstance(event_id, str) and event_id:
                sent_events.append({
                    "chain": identity[0], "token_address": identity[1],
                    "pool_address": row.get("pool_address") or row.get("pair_address"),
                    "event_id": event_id,
                    "pending_reasons": stored_reasons,
                    "observed_risks": stored_risks,
                })
        sent += 1

    return {
        "status": "partial_or_failed" if failures else ("sent" if sent else "already_sent"),
        "sent": sent,
        "messages_sent": messages_sent,
        "failed": failures,
        "sent_identities": sorted(sent_identity_set),
        "sent_events": sent_events,
        "pending_unsent_count": max(0, len(pending_to_send) - len(to_send)) + failures,
    }


def _safe_diagnostic_count(value: Any) -> int:
    """Convert only finite, non-negative integral counters; malformed values stay zero."""
    if isinstance(value, bool):
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if not math.isfinite(number) or number < 0 or not number.is_integer():
        return 0
    return int(number)


def _single_line_untrusted(value: Any, limit: int = 180) -> str:
    """Keep provider-controlled values on one line and strip Unicode control characters."""
    raw = str(value if value is not None else "")
    safe = "".join(char for char in raw if not unicodedata.category(char).startswith("C"))
    return " ".join(safe.split())[:max(1, limit)]


def send_no_recommendation_digest(report: dict[str, Any], state_path: Path, cooldown_hours: int = 6) -> dict[str, Any]:
    """Send a rate-limited, sanitized explanation when strict gates produce no picks."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0}
    report = report if isinstance(report, dict) else {}
    summary = report.get("decision_summary")
    summary = summary if isinstance(summary, dict) else {}
    if summary.get("top_candidates"):
        return {"status": "not_needed", "sent": 0}

    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    now = datetime.now(timezone.utc)
    cooldown_values: list[tuple[datetime, Any]] = []
    for field in ("last_sent_at", "last_attempt_at"):
        raw_timestamp = state.get(field)
        if not raw_timestamp:
            continue
        try:
            previous = datetime.fromisoformat(str(raw_timestamp).replace("Z", "+00:00"))
            if previous.tzinfo is None:
                return {"status": "invalid_cooldown_state", "sent": 0}
            previous = previous.astimezone(timezone.utc)
            if (now - previous).total_seconds() < 0:
                return {"status": "invalid_cooldown_state", "sent": 0}
            cooldown_values.append((previous, raw_timestamp))
        except (TypeError, ValueError, OverflowError):
            return {"status": "invalid_cooldown_state", "sent": 0}
    if cooldown_values:
        previous, previous_raw = max(cooldown_values, key=lambda item: item[0])
        cooldown = max(1, _safe_diagnostic_count(cooldown_hours) or 6)
        if (now - previous).total_seconds() < cooldown * 3600:
            return {"status": "cooldown", "sent": 0, "last_attempt_or_sent_at": previous_raw}

    by_chain = summary.get("by_chain")
    by_chain = by_chain if isinstance(by_chain, dict) else {}
    diagnostics = summary.get("diagnostics")
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    raw_near = summary.get("near_misses")
    near = [item for item in raw_near if isinstance(item, dict)] if isinstance(raw_near, list) else []
    if not diagnostics and by_chain:
        totals = {
            "analyzed_count": 0, "security_checked_count": 0,
            "security_incomplete_count": 0, "security_not_checked_count": 0,
            "short_window_data_count": 0, "short_window_positive_count": 0,
        }
        blocker_totals: dict[str, int] = {}
        for chain_data in by_chain.values():
            if not isinstance(chain_data, dict):
                continue
            chain_diag = chain_data.get("diagnostics")
            chain_diag = chain_diag if isinstance(chain_diag, dict) else {}
            for key in totals:
                totals[key] += _safe_diagnostic_count(chain_diag.get(key))
            raw_blockers = chain_diag.get("top_blockers")
            if isinstance(raw_blockers, list):
                for blocker in raw_blockers:
                    if not isinstance(blocker, dict):
                        continue
                    reason = _single_line_untrusted(blocker.get("reason") or "未知原因", 180)
                    blocker_totals[reason] = blocker_totals.get(reason, 0) + _safe_diagnostic_count(blocker.get("count"))
            chain_near = chain_data.get("near_misses")
            if isinstance(chain_near, list):
                near.extend(item for item in chain_near if isinstance(item, dict))
        diagnostics = {
            **totals,
            "security_complete_count": max(0, totals["security_checked_count"] - totals["security_incomplete_count"]),
            "top_blockers": [
                {"reason": reason, "count": count}
                for reason, count in sorted(blocker_totals.items(), key=lambda item: item[1], reverse=True)
            ],
        }

    checked = _safe_diagnostic_count(diagnostics.get("security_checked_count"))
    incomplete = _safe_diagnostic_count(diagnostics.get("security_incomplete_count"))
    diagnostics.setdefault("security_complete_count", max(0, checked - incomplete))
    blockers = diagnostics.get("top_blockers")
    blockers = [item for item in blockers if isinstance(item, dict)] if isinstance(blockers, list) else []
    near.sort(
        key=lambda item: (
            _safe_diagnostic_count(item.get("gem_score")),
            _safe_diagnostic_count(item.get("research_score")),
        ),
        reverse=True,
    )
    lines = [
        "🧭 扫描诊断｜本轮暂无严格推荐",
        f"扫描时间：{_single_line_untrusted(report.get('generated_at') or now.isoformat(), 48)}",
        f"本轮分析：{_safe_diagnostic_count(diagnostics.get('analyzed_count') if diagnostics.get('analyzed_count') is not None else report.get('analyzed_tokens'))} 个代币",
        f"安全检查：已检查 {_safe_diagnostic_count(diagnostics.get('security_checked_count'))}｜完整 {_safe_diagnostic_count(diagnostics.get('security_complete_count'))}｜未检查 {_safe_diagnostic_count(diagnostics.get('security_not_checked_count'))}",
        f"短线买盘数据：{_safe_diagnostic_count(diagnostics.get('short_window_data_count'))} 个有数据，{_safe_diagnostic_count(diagnostics.get('short_window_positive_count'))} 个达到观察阈值",
        "",
        "主要拦截原因：",
    ]
    if blockers:
        lines.extend(
            f"• {_single_line_untrusted(item.get('reason') or '未知原因', 120)} ×{_safe_diagnostic_count(item.get('count'))}"
            for item in blockers[:5]
        )
    else:
        lines.append("• 暂无可用拦截统计")
    if near:
        lines.extend(["", "接近观察门槛（仅雷达，不是推荐）："])
        for item in near[:3]:
            chain = _single_line_untrusted(item.get("chain") or "?", 16)
            symbol = _single_line_untrusted(item.get("token_symbol") or "N/A", 32)
            score = _single_line_untrusted(item.get("gem_score", "?"), 16)
            liquidity_raw = item.get("liquidity_usd")
            liquidity = _money(liquidity_raw)
            if isinstance(liquidity_raw, bool):
                liquidity = "暂无数据"
            try:
                liquidity_number = float(liquidity_raw)
                if not math.isfinite(liquidity_number) or liquidity_number < 0:
                    liquidity = "暂无数据"
            except (TypeError, ValueError, OverflowError):
                liquidity = "暂无数据"
            raw_reasons = item.get("blockers")
            reasons = raw_reasons if isinstance(raw_reasons, list) else []
            lines.append(
                f"• {chain} ${symbol}｜分数 {score}｜流动性 {liquidity}｜拦截："
                f"{_single_line_untrusted('；'.join(str(value) for value in reasons), 180)}"
            )
            address = item.get("token_address")
            if address:
                lines.append(f"  合约：{_single_line_untrusted(address, 96)}")
    errors = report.get("errors")
    if isinstance(errors, list) and errors:
        lines.extend(["", "数据源异常："] + [f"• {_single_line_untrusted(error, 180)}" for error in errors[:3]])
    lines.extend(["", "说明：未通过完整安全与买盘验证的币不会冒充金狗推荐；观察名单不代表安全或买入建议。"])
    state_path.parent.mkdir(parents=True, exist_ok=True)
    # Reserve the cooldown before contacting Telegram. An ambiguous network result
    # must not allow the next scan to immediately send the same diagnostic again.
    state["last_attempt_at"] = now.isoformat()
    state["last_status"] = "no_recommendation_send_attempted"
    try:
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        return {"status": "attempt_state_persist_failed", "sent": 0}
    result = _send_text(token, chat_id, "\n".join(lines)[:3900])
    if result.get("status") != "sent":
        state["last_status"] = "no_recommendation_send_failed_or_unknown"
        try:
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        return {"status": "send_failed", "sent": 0, "message": result.get("message", "Telegram send failed")}
    state["last_sent_at"] = now.isoformat()
    state["last_status"] = "no_strict_candidates"
    try:
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        return {"status": "sent_state_persist_failed", "sent": 1}
    return {"status": "sent", "sent": 1}



def _money(value: Any) -> str:
    """Format USD values without rounding small token prices down to $0."""
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite():
            return "暂无数据"
        if number == 0:
            return "$0"
        if number >= Decimal("1000000000"):
            return f"${number / Decimal('1000000000'):.2f}B"
        if number >= Decimal("1000000"):
            return f"${number / Decimal('1000000'):.2f}M"
        if number >= Decimal("1000"):
            return f"${number / Decimal('1000'):.1f}K"
        if number >= 1:
            return f"${number:,.2f}".rstrip("0").rstrip(".")
        # Keep eight significant digits and render fixed-point notation, even
        # when the provider sends scientific notation such as 1.23e-8.
        quantum = Decimal(1).scaleb(number.adjusted() - 7)
        rendered = format(number.quantize(quantum), "f").rstrip("0").rstrip(".")
        return f"${rendered}"
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return "暂无数据"


def _display_count(value: Any, unknown: str = "获取中") -> str:
    """Render provider counts as integers where possible; never show None/NaN."""
    if value is None or value == "":
        return unknown
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite() or number < 0:
            return unknown
        if number == number.to_integral_value():
            return f"{int(number):,}"
        return f"{number:,.2f}".rstrip("0").rstrip(".")
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return unknown

def _display_percent(value: Any, unknown: str = "未知") -> str:
    """Format provider percentage metrics without inventing missing values."""
    if value is None or value == "":
        return unknown
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite() or number < 0:
            return unknown
        return f"{number:.1f}%"
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return unknown


def _price(value: Any) -> str:
    """A zero/missing token price is unknown, not a valid $0 quote."""
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite() or number <= 0:
            return "待核实"
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return "待核实"
    return _money(number)


def _token_links(chain: str, address: str) -> tuple[str, str]:
    chart = f"https://dexscreener.com/{chain}/{address}"
    explorer = {
        "solana": f"https://solscan.io/token/{address}",
        "bsc": f"https://bscscan.com/token/{address}",
        "base": f"https://basescan.org/token/{address}",
        "ethereum": f"https://etherscan.io/token/{address}",
    }.get(chain, chart)
    return chart, explorer



def _display_time(value: Any) -> str:
    """Render ISO timestamps in China Standard Time (UTC+8), preserving missing values."""
    if not value:
        return "暂无记录"
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        local = parsed.astimezone(timezone(timedelta(hours=8)))
        return local.strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OverflowError):
        return "时间格式异常"


def _dt(value: Any) -> datetime | None:
    """Parse an ISO timestamp; return None rather than inventing a time."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def send_golden_leaderboard(tracker: dict[str, Any], state_path: Path | None = None) -> dict[str, Any]:
    """Send the daily observation leaderboard with per-message retry state.

    A successful detail message and its address are checkpointed separately, so
    a failed address delivery does not resend the already delivered detail.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0}

    rows = tracker.get("top_10_24h") or []
    if not rows:
        message = (
            "🟡 历史观察榜｜过去24小时｜非买入推荐\n"
            f"统计截止：{_display_time(tracker.get('updated_at'))}（北京时间 UTC+8）\n"
            f"已收集 {tracker.get('cohort_count_24h', 0)} 个；"
            f"{tracker.get('observed_count_24h', 0)} 个已复查，"
            f"{tracker.get('awaiting_followup_count_24h', 0)} 个等待复查。\n"
            "目前没有足够的复查数据，暂不排名。"
        )
        return _send_text(token, chat_id, message)

    stamp = tracker.get("updated_at")
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        moment = datetime.now(timezone.utc)
    day_key = (moment.astimezone(timezone(timedelta(hours=8)))).date().isoformat()

    state: dict[str, Any] = {"sent": {}}
    if state_path is not None and state_path.exists():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("sent"), dict):
                state = loaded
        except (OSError, ValueError):
            pass
    sent_state = state.setdefault("sent", {})

    def checkpoint() -> None:
        if state_path is None:
            return
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    sent = 0
    completed = 0
    for i, row in enumerate(rows[:10], 1):
        chain = str(row.get("chain") or "unknown").lower()
        symbol = escape(str(row.get("symbol") or "未知"))
        address = str(row.get("address") or "").strip()
        if not address:
            # Stable fallback identity for rows whose upstream data lacks an address.
            address = str(row.get("symbol") or f"rank-{i}").strip()
        key = f"{day_key}:{chain}:{normalize_chain_address(chain, address)}"
        progress = sent_state.setdefault(key, {"detail": False, "address": False})
        raw_address = str(row.get("address") or "").strip()
        metric = "完全稀释估值（FDV参考值）" if row.get("metric") == "fdv_proxy" else "市值"
        initial = row.get("initial_market_cap_usd")
        peak = row.get("peak_market_cap_usd")
        current = row.get("current_market_cap_usd")
        peak_x = float(row.get("peak_multiple") or 0)
        current_x = float(row.get("current_multiple") or 0)
        drop = float(row.get("drawdown_from_peak_pct") or 0)
        chart, explorer = _token_links(chain, raw_address) if raw_address else ("", "")
        lines = [
            f"🟡 历史观察榜（非买入推荐） {i}/{min(len(rows), 10)}｜${symbol}（{escape(chain.upper())}）",
            f"统计截止：{_display_time(tracker.get('updated_at'))}（北京时间 UTC+8）",
            f"首次发现：{_display_time(row.get('first_seen_at'))}",
            f"刚发现时{metric}：{_money(initial)}",
            f"后来最高：{peak_x:.2f}倍（{_money(peak)}）",
            f"最高点时间：{_display_time(row.get('peak_at'))}",
            f"最近一次：{current_x:.2f}倍（{_money(current)}）",
            f"最近更新：{_display_time(row.get('last_seen_at'))}",
            f"从最高点回落：{abs(drop):.1f}%" if drop <= -1 else "最近数据接近观察到的最高点",
        ]
        if raw_address:
            lines.extend([f"行情图：{chart}", f"链上查询：{explorer}"])
        else:
            lines.append("合约地址：数据源未提供，暂时无法核对")
        lines.extend([
            "说明：1倍约等于首次观测市值；最高倍数不是可成交收益，也不是买入推荐。",
            "新币可能快速暴跌或归零，请独立核查合约与流动性。",
        ])

        if not progress.get("detail"):
            result = _send_text(token, chat_id, "\n".join(lines))
            if result.get("status") != "sent":
                checkpoint()
                return {"status": "partial_or_failed", "sent": sent, "completed_tokens": completed,
                        "message": result.get("message", "Telegram detail send failed")}
            progress["detail"] = True
            sent += 1
            checkpoint()

        if raw_address and not progress.get("address"):
            result = _send_text(token, chat_id, raw_address)
            if result.get("status") != "sent":
                checkpoint()
                return {"status": "partial_or_failed", "sent": sent, "completed_tokens": completed,
                        "message": result.get("message", "Telegram address send failed")}
            progress["address"] = True
            sent += 1
            checkpoint()
        elif not raw_address:
            progress["address"] = True
            checkpoint()

        if progress.get("detail") and progress.get("address"):
            completed += 1

    return {"status": "sent" if completed == min(len(rows), 10) else "partial_or_failed",
            "sent": sent, "tokens_sent": completed, "completed_tokens": completed}


def send_launchpad_discovery_alerts(results: list[dict[str, Any]], state_path: Path) -> dict[str, Any]:
    """Send grouped observation-only alerts; keep each contract independently checkpointed."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=30)
    for old_key, raw_time in list(state.items()):
        try:
            recorded = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
            if recorded.tzinfo is not None and recorded.astimezone(timezone.utc) < cutoff:
                state.pop(old_key, None)
        except (TypeError, ValueError, OverflowError):
            continue

    eligible: list[dict[str, Any]] = []
    for row in results:
        if not isinstance(row, dict) or row.get("launchpad_discovered") is not True:
            continue
        chain = str(row.get("chain") or "").strip().lower()
        address = str(row.get("token_address") or "").strip()
        if not chain or not address:
            continue
        raw_age = row.get("token_age_hours")
        try:
            age = float(raw_age) if raw_age is not None else float("nan")
        except (TypeError, ValueError, OverflowError):
            age = float("nan")
        created_at: datetime | None = None
        if not math.isfinite(age):
            created = row.get("launchpad_created_at")
            try:
                if isinstance(created, (int, float)) and not isinstance(created, bool):
                    stamp = float(created)
                    if stamp > 10_000_000_000:
                        stamp /= 1000.0
                    created_at = datetime.fromtimestamp(stamp, tz=timezone.utc)
                elif isinstance(created, str) and created.strip():
                    raw_created = created.strip()
                    try:
                        stamp = float(raw_created)
                        if stamp > 10_000_000_000:
                            stamp /= 1000.0
                        created_at = datetime.fromtimestamp(stamp, tz=timezone.utc)
                    except ValueError:
                        created_at = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
                        if created_at.tzinfo is None:
                            created_at = created_at.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError):
                created_at = None
            if created_at is None:
                continue
            age = (now - created_at.astimezone(timezone.utc)).total_seconds() / 3600.0
        if not math.isfinite(age) or age < 0 or age > 2:
            continue

        key = f"{chain}:{address.lower()}"
        if key in state:
            continue
        name = " ".join(str(row.get("token_name") or "").casefold().split())
        symbol = " ".join(str(row.get("token_symbol") or "").casefold().split())
        launchpad = " ".join(str(row.get("launchpad") or ", ".join(row.get("launchpads") or [])).casefold().split())
        # Group only same-chain, same-name, same-symbol, same-launchpad events
        # in a 10-minute issuance bucket. Addresses remain separate evidence.
        if name and symbol:
            bucket = int((now.timestamp() - age * 3600) // 600)
            group_key = (chain, launchpad, name, symbol, bucket)
        else:
            group_key = (chain, address.lower())
        eligible.append({
            **row, "_discovery_key": key, "_token_age": age,
            "_group_key": group_key,
        })

    if not eligible:
        return {"status": "no_new_discoveries", "sent": 0, "eligible": 0}

    groups_by_key: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in eligible:
        groups_by_key.setdefault(row["_group_key"], []).append(row)
    groups = list(groups_by_key.values())
    batch = groups[:8]
    lines = [
        "🛰️ 新币早期发现｜先观察，不是买入推荐",
        f"发现时间：{now.isoformat()}",
        "以下项目来自发行平台/链上创建事件，市场与安全数据仍需补齐：",
        "",
    ]
    for group in batch:
        first = group[0]
        chain = str(first.get("chain") or "unknown").upper()
        name = first.get("token_name") or "未命名"
        symbol = first.get("token_symbol") or "未知代号"
        launchpad = first.get("launchpad") or ", ".join(first.get("launchpads") or []) or "已验证发行事件"
        if len(group) > 1:
            lines.append(
                f"【{chain}】{name}（{symbol}）｜短时间出现 {len(group)} 个同名同代号合约"
            )
            lines.append("注意：这些是不同合约，不视为同一个项目；逐个独立核验，谨防仿盘。")
        else:
            lines.append(f"【{chain}】{name}（{symbol}）")
        lines.append(f"发行来源：{launchpad}")
        for row in group[:5]:
            age_minutes = max(0, int(row["_token_age"] * 60))
            lines.append(
                f"- 发行约{age_minutes}分钟前｜合约：{row.get('token_address')}｜"
                f"创建者：{row.get('creator_address') or '未知'}"
            )
        if len(group) > 5:
            lines.append(f"- 另有 {len(group) - 5} 个不同合约，已记录并纳入独立核验")
        for row in group[:1]:
            lines.append(
                f"流动性：{row.get('liquidity_usd') if row.get('liquidity_usd') is not None else '未知'} USD｜"
                f"成交量：{row.get('volume_24h_usd') if row.get('volume_24h_usd') is not None else '未知'} USD"
            )
        lines.append("当前结论：🟠 早期观察；未完成合约、LP、持仓和真实买卖核验前一律不买")
        lines.append("")
    lines.append("提醒：同名不代表同一项目；观察提醒不代表安全或推荐买入，只有通过全部严格门槛才会另行发出买入候选。")
    result = _send_text(token, chat_id, "\n".join(lines)[:3900])
    if result.get("status") != "sent":
        return {
            "status": "send_failed", "sent": 0, "eligible": len(eligible),
            "grouped_alerts": len(batch), "message": result.get("message", "Telegram send failed"),
        }

    sent_at = now.isoformat()
    sent_rows = [row for group in batch for row in group]
    for row in sent_rows:
        state[row["_discovery_key"]] = sent_at
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(state_path)
    except OSError:
        return {
            "status": "sent_checkpoint_failed", "sent": 1,
            "tokens_sent": len(sent_rows), "grouped_alerts": len(batch), "eligible": len(eligible),
        }
    return {
        "status": "sent", "sent": 1, "tokens_sent": len(sent_rows),
        "grouped_alerts": len(batch), "eligible": len(eligible),
        "deferred": max(0, len(groups) - len(batch)),
    }

def send_x_public_signal_alerts(results: list[dict[str, Any]], state_path: Path) -> dict[str, Any]:
    """Send deduplicated observation-only alerts for explicit public-account launch/bullish/warning posts."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError, TypeError):
        state = {}

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=30)
    for old_key, raw_time in list(state.items()):
        try:
            recorded = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
            if recorded.tzinfo is not None and recorded.astimezone(timezone.utc) < cutoff:
                state.pop(old_key, None)
        except (TypeError, ValueError, OverflowError):
            continue

    signal_labels = {
        "new_launch": "🆕 提到新币发行/上线",
        "bullish": "📈 明确看好/支持",
        "warning": "⚠️ 提醒风险/避雷",
    }
    eligible: list[dict[str, Any]] = []
    for row in results:
        if not isinstance(row, dict):
            continue
        chain = str(row.get("chain") or "").strip().lower()
        address = str(row.get("token_address") or "").strip()
        if not chain or not address:
            continue
        for post in row.get("x_public_signal_posts") or []:
            if not isinstance(post, dict) or post.get("signal_kind") not in signal_labels:
                continue
            handle = str(post.get("handle") or "").strip().lstrip("@").lower()
            published = str(post.get("published_at") or "").strip()
            post_url = str(post.get("url") or "").strip()
            if not handle or not published:
                continue
            try:
                posted_at = datetime.fromisoformat(published.replace("Z", "+00:00"))
                if posted_at.tzinfo is None:
                    posted_at = posted_at.replace(tzinfo=timezone.utc)
                posted_at = posted_at.astimezone(timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
            if posted_at < now - timedelta(hours=24) or posted_at > now + timedelta(minutes=10):
                continue
            identity = token_identity(chain, address)
            event_key = f"{identity[0]}:{identity[1]}:{handle}:{post_url or published}"
            if event_key in state:
                continue
            eligible.append({
                "chain": chain,
                "address": address,
                "name": str(row.get("token_name") or "未命名"),
                "symbol": str(row.get("token_symbol") or row.get("symbol") or "未知代号"),
                "handle": handle,
                "source_group": str(post.get("source_group") or "custom_watchlist"),
                "source_role": str(post.get("source_role") or "观察名单账号"),
                "signal_kind": str(post.get("signal_kind")),
                "match_method": str(post.get("match_method") or "unknown"),
                "match_confidence": str(post.get("match_confidence") or "unknown"),
                "excerpt": str(post.get("text_excerpt") or "")[:240],
                "url": post_url,
                "published_at": published,
                "_state_key": event_key,
            })

    if not eligible:
        return {"status": "no_new_signals", "sent": 0, "eligible": 0}

    batch = eligible[:8]
    lines = [
        "📡【官方/公众人物动态雷达｜仅观察，不是买入推荐】",
        f"发现时间：{now.isoformat()}",
        "以下动态与当前候选代币匹配，先核实原帖、账号和合约：",
        "",
    ]
    for item in batch:
        lines.extend([
            f"【{item['chain'].upper()}】{item['name']}（${item['symbol']}）",
            f"动态类型：{signal_labels[item['signal_kind']]}",
            f"来源：@{item['handle']}｜{item['source_role']}",
            f"关联方式：{'完整合约地址匹配' if item['match_method'] == 'exact_contract_address' else '唯一代号 + 明确措辞匹配（中等可信度）'}",
            f"合约：{item['address']}",
            f"原文摘要：{item['excerpt'] or '未提供摘要'}",
            f"原帖：{item['url'] or '链接缺失'}",
            "",
        ])
    lines.append("注意：观察名单分类不等于 X 实时认证；账号可能被冒充或盗用，发帖也可能是付费推广。此提醒不会提高金狗评分；仍须通过原有合约安全、流动性和真实买盘门槛。")
    result = _send_text(token, chat_id, "\n".join(lines)[:3900])
    if result.get("status") != "sent":
        return {
            "status": "send_failed", "sent": 0, "eligible": len(eligible),
            "message": result.get("message", "Telegram send failed"),
        }

    sent_at = now.isoformat()
    for item in batch:
        state[item["_state_key"]] = sent_at
    try:
        _atomic_write_json(state_path, state)
    except OSError:
        return {
            "status": "sent_checkpoint_failed", "sent": 1,
            "signals_sent": len(batch), "eligible": len(eligible),
        }
    return {
        "status": "sent", "sent": 1, "signals_sent": len(batch),
        "eligible": len(eligible), "deferred": max(0, len(eligible) - len(batch)),
    }


def send_radar_activity_alerts(results: list[dict[str, Any]], state_path: Path) -> dict[str, Any]:
    """Send the first short-window buyer-activity observation, not a late breakout alert.

    Under-15-minute pools use the earliest available launch-relative 1m/3m/5m
    wallet-flow window. Older pools use current market-provider 5m/15m fields;
    the launch-relative windows are not reused as if they were current activity.
    This alert is observation-only and never overrides a security hard block.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "sent": 0}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}

    sent = 0
    for row in results:
        try:
            token_age = float(row.get("token_age_hours"))
            age = float(row.get("pool_age_hours"))
            liquidity = float(row.get("liquidity_usd"))
        except (TypeError, ValueError, OverflowError):
            continue
        if launch_safety_hard_blockers(row):
            continue
        if (
            not math.isfinite(token_age) or not 0 <= token_age <= 2
            or not math.isfinite(age) or not 0 <= age <= 2
            or not math.isfinite(liquidity) or liquidity < 3000
        ):
            continue

        chain = str(row.get("chain") or "").lower()
        address = str(row.get("token_address") or "").strip()
        if not chain or not address:
            continue
        key = f"{chain}:{address.lower()}"
        if key in state:
            continue

        # A visible crash on any available horizon always suppresses an activity alert.
        crash_limits = (
            ("5分钟", "price_change_5m_pct", -35.0),
            ("15分钟", "price_change_15m_pct", -50.0),
            ("1小时", "price_change_1h_pct", -60.0),
            ("24小时", "price_change_24h_pct", -80.0),
        )
        crash_detected = False
        for _label, field, threshold in crash_limits:
            raw_change = row.get(field)
            if raw_change is None or raw_change == "":
                continue
            try:
                observed_change = float(raw_change)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(observed_change) and observed_change <= threshold:
                crash_detected = True
                break
        if crash_detected:
            continue

        flow = row.get("wallet_flow") if isinstance(row.get("wallet_flow"), dict) else {}
        windows = flow.get("windows") if isinstance(flow.get("windows"), dict) else {}

        def metric(value: Any) -> int | None:
            try:
                parsed = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            if not math.isfinite(parsed) or parsed < 0 or not parsed.is_integer():
                return None
            return int(parsed)

        def candidate_window(
            label: str, source: dict[str, Any], buyer_key: str = "independent_buyers",
            buy_key: str = "buy_transactions", sell_key: str = "sell_transactions",
            minimum_buyers: int = 11, minimum_trades: int = 3, minimum_buy_share: float = 0.60,
        ) -> dict[str, Any] | None:
            buyers = metric(source.get(buyer_key))
            buys = metric(source.get(buy_key))
            sells = metric(source.get(sell_key))
            if buyers is None or buys is None or sells is None:
                return None
            trades = buys + sells
            buy_share = buys / trades if trades else 0.0
            # For Solana, either >10 independent buyers or >=5 SOL of observed
            # buy volume is enough to pass the first-wave size gate. On other
            # chains, require >10 independent buyers; do not guess native units.
            buy_amount_sol = None
            if chain == "solana":
                for amount_key in ("buy_amount_sol", "buy_volume_sol", "buy_value_sol", "buy_amount_native_sol", "buy_volume_native_sol"):
                    raw_amount = source.get(amount_key)
                    if raw_amount is None:
                        continue
                    try:
                        parsed_amount = float(raw_amount)
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if math.isfinite(parsed_amount) and parsed_amount >= 0:
                        buy_amount_sol = parsed_amount
                        break
            strong_buyer_count = buyers >= minimum_buyers
            strong_buy_amount = buy_amount_sol is not None and buy_amount_sol >= 5.0
            if (not strong_buyer_count and not strong_buy_amount) or buys < 2 or trades < minimum_trades or buy_share < minimum_buy_share:
                return None
            concentration = source.get("token_amount_concentration")
            concentration = concentration if isinstance(concentration, dict) else {}
            top1 = concentration.get("top1_share_pct")
            try:
                top1 = float(top1) if top1 is not None else None
            except (TypeError, ValueError, OverflowError):
                top1 = None
            if top1 is not None and (not math.isfinite(top1) or top1 >= 50):
                return None
            amount_ratio = source.get("buy_sell_amount_ratio")
            try:
                amount_ratio = float(amount_ratio) if amount_ratio is not None else None
            except (TypeError, ValueError, OverflowError):
                amount_ratio = None
            if amount_ratio is not None and math.isfinite(amount_ratio) and amount_ratio < 0.80:
                return None
            return {
                "label": label, "buyers": buyers, "buys": buys, "sells": sells,
                "trades": trades, "buy_share_pct": round(buy_share * 100, 1),
                "top1_share_pct": top1, "buy_sell_amount_ratio": amount_ratio,
            }

        selected = None
        if age < (5 / 60):
            # Launch-relative 1m/3m/5m samples are valid only during the
            # first five minutes after pool creation.
            for window_key, label in (
                ("1m", "近1分钟·初始买盘"),
                ("3m", "近3分钟·早期买盘"),
                ("5m", "近5分钟·早期买盘"),
            ):
                source = windows.get(window_key)
                if isinstance(source, dict):
                    selected = candidate_window(label, source)
                    if selected:
                        break
            if selected is None and not windows:
                aggregate = {
                    "independent_buyers": row.get("buyers_5m"),
                    "buy_transactions": row.get("buys_5m"),
                    "sell_transactions": row.get("sells_5m"),
                }
                selected = candidate_window("近5分钟·早期买盘", aggregate)
        else:
            rolling_windows = flow.get("rolling_windows") if isinstance(flow.get("rolling_windows"), dict) else {}
            for window_key, label in (
                ("1m", "当前滚动近1分钟买盘"),
                ("3m", "当前滚动近3分钟买盘"),
                ("5m", "当前滚动近5分钟买盘"),
            ):
                source = rolling_windows.get(window_key)
                if isinstance(source, dict):
                    selected = candidate_window(label, source)
                    if selected:
                        break
            if selected is None and not rolling_windows:
                # Compatibility fallback for feeds that have not yet emitted
                # wallet-level rolling windows; this remains observation-only.
                current_5m = {
                    "independent_buyers": row.get("buyers_5m"),
                    "buy_transactions": row.get("buys_5m"),
                    "sell_transactions": row.get("sells_5m"),
                }
                selected = candidate_window("当前近5分钟", current_5m)
                if selected is None:
                    current_15m = {
                        "independent_buyers": row.get("buyers_15m"),
                        "buy_transactions": row.get("buys_15m"),
                        "sell_transactions": row.get("sells_15m"),
                    }
                    selected = candidate_window(
                        "当前近15分钟", current_15m,
                        minimum_buyers=11, minimum_trades=8, minimum_buy_share=0.55,
                    )
        if selected is None:
            continue

        quality = flow.get("flow_quality") if isinstance(flow.get("flow_quality"), dict) else {}
        # flow_quality is launch-relative; only apply its status/concentration
        # to the first five minutes. Later alerts are gated by current rolling
        # windows above, never by stale launch-time sell pressure.
        if age < (5 / 60):
            quality_status = str(quality.get("status") or "").upper()
            if quality_status in {"SELL_PRESSURE", "CONCENTRATED_BUYS"}:
                continue
            quality_top_share = quality.get("top_buyer_token_share_5m_pct")
            try:
                quality_top_share = float(quality_top_share) if quality_top_share is not None else None
            except (TypeError, ValueError, OverflowError):
                quality_top_share = None
            if quality_top_share is not None and (
                not math.isfinite(quality_top_share) or quality_top_share >= 50
            ):
                continue
        invalid_rows = metric(quality.get("invalid_trade_rows_rejected"))
        if invalid_rows is not None and invalid_rows > 0:
            continue
        coverage_attested = quality.get("feed_coverage_status") == "provider_attested_complete"

        symbol = escape(str(row.get("token_symbol") or "未知"))
        name = escape(str(row.get("token_name") or "未知"))
        chart, explorer = _token_links(chain, address)
        coverage_note = "成交覆盖已由来源声明完整" if coverage_attested else "成交覆盖尚未完整验证，卖压仍可能有遗漏"
        message = "\n".join([
            f"🟠 新币初始买盘提醒｜{selected['label']}首次出现早期买家",
            f"${symbol}（{name}）｜{chain.upper()}",
            f"流动性：{_money(liquidity)}",
            f"代币年龄：{token_age * 60:.1f} 分钟｜交易池年龄：{age * 60:.1f} 分钟",
            f"独立买家：{selected['buyers']}｜买卖笔数：{selected['buys']}/{selected['sells']}｜买入占比：{selected['buy_share_pct']}%",
            f"单一买家占比：{selected['top1_share_pct'] if selected['top1_share_pct'] is not None else '未知'}%｜买入/卖出代币量比：{selected['buy_sell_amount_ratio'] if selected['buy_sell_amount_ratio'] is not None else '未知'}",
            f"数据状态：{coverage_note}",
            f"行情图：{chart}",
            f"链上查询：{explorer}",
            "提醒：这是最早期活动信号，不代表合约安全或推荐买入；未观察到卖出不等于没有卖压。",
        ])
        first = _send_text(token, chat_id, message)
        if first.get("status") != "sent":
            return {"status": "partial_or_failed", "sent": sent, "message": first.get("message", "Telegram send failed")}
        second = _send_text(token, chat_id, address)
        if second.get("status") != "sent":
            return {"status": "partial_or_failed", "sent": sent + 1, "message": second.get("message", "Telegram address send failed")}
        state[key] = {
            "first_alerted_at": datetime.now(timezone.utc).isoformat(),
            "window": selected["label"],
            "coverage_attested": coverage_attested,
        }
        sent += 2
    if sent:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(state_path)
    return {"status": "sent" if sent else "no_new_signal", "sent": sent}

def _homepage_dead_pool_reason(row: dict[str, Any]) -> str | None:
    """Suppress demonstrably dead/near-zero-activity pools; missing metrics are never treated as zero."""
    def metric(*keys: str) -> float | None:
        for key in keys:
            value = row.get(key)
            if value is None or isinstance(value, bool):
                continue
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(number) and number >= 0:
                return number
        return None

    holders = metric("holders", "holder_count", "holders_count", "holderCount", "holdersCount", "gmgn_holder_count")
    buys = metric("buys_24h", "tx_buys_24h", "buy_count_24h", "buys24h")
    sells = metric("sells_24h", "tx_sells_24h", "sell_count_24h", "sells24h")
    tx = metric("tx_count_24h", "transactions_24h", "txns_24h", "tx_count", "transactions", "txns", "trade_count")
    if tx is None and buys is not None and sells is not None:
        tx = buys + sells
    # Binance Meme Rush counts are kept separate from 24h DEX counters, but
    # still provide independent evidence that a listed launch has no activity.
    binance_buys = metric("binance_web3_buys")
    binance_sells = metric("binance_web3_sells")
    if tx is None and binance_buys is not None and binance_sells is not None:
        tx = binance_buys + binance_sells
    volume = metric("volume_24h_usd", "vol_24h_usd", "volume_24h", "volume24h", "volume_usd_24h", "gmgn_volume_24h")
    liquidity = metric("liquidity_usd", "liquidity", "liquidityUsd", "gmgn_liquidity")
    net_buy = metric("binance_web3_net_buy_usd", "net_buy_usd", "netBuy")
    # Hard dead-pool vetoes apply regardless of discovery source. A known zero
    # counter is evidence; a missing counter remains unknown and is handled by
    # the activity gate below rather than silently converted to zero.
    if tx is not None and tx == 0:
        return "24小时交易笔数为0，绝对死盘"
    if holders is not None and holders < 5:
        return "持币人数少于5，真实参与者不足"
    if liquidity is not None and liquidity < 2000:
        return "流动性低于2000美元，退出深度不足"
    if tx is not None and tx <= 1 and volume is not None and volume < 10:
        return "交易不超过1笔且成交额不足10美元，缺乏真实市场活动"
    if net_buy is not None and net_buy <= 1 and holders is not None and holders < 5:
        return "Binance Web3净买入不超过1美元且持币人数不足5"
    return None


def _homepage_verified_market_reason(row: dict[str, Any]) -> str | None:
    """Require a verifiable live pool and usable liquidity before cross-source Telegram delivery."""
    pool_age = row.get("pool_age_hours")
    try:
        pool_age_value = float(pool_age) if pool_age is not None and not isinstance(pool_age, bool) else None
    except (TypeError, ValueError, OverflowError):
        pool_age_value = None
    if pool_age_value is not None and (not math.isfinite(pool_age_value) or pool_age_value < 0):
        pool_age_value = None
    pool_ref = str(
        row.get("pool_address") or row.get("pair_address") or row.get("dex_pair_address")
        or row.get("market_pool_address") or row.get("pair_id") or ""
    ).strip()
    exact_ave_pool = row.get("ave_market_crosscheck_status") == "matched_exact_token_pool"
    if pool_age_value is None and not pool_ref and not exact_ave_pool:
        return "未确认真实DEX交易池（平台首页上榜不等于已开池）"

    liquidity = None
    for key in ("liquidity_usd", "liquidity", "liquidityUsd", "gmgn_liquidity"):
        raw = row.get(key)
        if raw is None or isinstance(raw, bool):
            continue
        try:
            parsed = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(parsed) and parsed >= 0:
            liquidity = parsed
            break
    if liquidity is None:
        return "真实池流动性未知，暂不推送（保留雷达等待补数）"
    if liquidity < 2000:
        return "真实池流动性低于2000美元，暂不推送"
    return None


def _homepage_activity_gate(row: dict[str, Any], age_hours: float | None, old_pump: bool = False) -> str | None:
    """Require real market participation before any homepage/cross-source Telegram push."""
    def number(*keys: str) -> float | None:
        for key in keys:
            raw = row.get(key)
            if raw is None or isinstance(raw, bool):
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value) and value >= 0:
                return value
        return None

    liquidity = number("liquidity_usd", "liquidity", "liquidityUsd", "gmgn_liquidity")
    # Verified provider mappings: Binance Web3 normalizes to volume_5m_usd;
    # GMGN trending's 5m interval exposes gmgn_volume_5m.
    volume_5m = number("volume_5m_usd", "vol_5m_usd", "volume5m", "volume_5m", "gmgn_volume_5m")
    buyers_5m = number(
        "buyers_5m", "unique_buyers_5m", "independent_buyers_5m",
        "buy_wallets_5m", "gmgn_buyers_5m",
    )
    if buyers_5m is None:
        flow = row.get("wallet_flow") if isinstance(row.get("wallet_flow"), dict) else {}
        windows = flow.get("windows") if isinstance(flow.get("windows"), dict) else {}
        five_minute = windows.get("5m") if isinstance(windows.get("5m"), dict) else {}
        buyers_5m = None
        raw_buyers = five_minute.get("independent_buyers")
        try:
            parsed_buyers = float(raw_buyers) if raw_buyers is not None and not isinstance(raw_buyers, bool) else None
            if parsed_buyers is not None and math.isfinite(parsed_buyers) and parsed_buyers >= 0:
                buyers_5m = parsed_buyers
        except (TypeError, ValueError, OverflowError):
            pass
    tx_24h = number("tx_count_24h", "transactions_24h", "txns_24h", "tx_count")
    buys_24h = number("buys_24h", "tx_buys_24h", "buy_count_24h")
    sells_24h = number("sells_24h", "tx_sells_24h", "sell_count_24h")
    if tx_24h is None and buys_24h is not None and sells_24h is not None:
        tx_24h = buys_24h + sells_24h
    holders = number("holders", "holder_count", "holders_count", "holderCount", "gmgn_holder_count")
    # A known zero is a hard veto. For a pool younger than 30 minutes,
    # verified 5m volume and independent buyers are the relevant activity
    # proof; 24h counters/volume may legitimately be absent at launch.
    if tx_24h == 0:
        return "24小时交易笔数为0，绝对死盘"
    if holders is None:
        return "持币人数未知，等待真实持币数据"
    if holders < 5:
        return "持币人数少于5，绝对死盘"
    if liquidity is None:
        return "流动性未知，等待真实行情补全"
    if liquidity < 2000:
        return "流动性低于2000美元，绝对死盘"

    # New-launch push: pool younger than 30 minutes AND strong current
    # 5-minute turnover AND more than 15 independent buyers. These verified
    # short-window metrics can qualify a launch without a 24h history yet.
    if age_hours is not None and 0 <= age_hours < 0.5:
        if volume_5m is None or buyers_5m is None:
            return "5分钟成交额或独立买家数据缺失，暂缓推送"
        if volume_5m < 10000 or buyers_5m <= 15:
            return "未达到早期异动门槛（5分钟成交额≥10000美元且独立买家>15）"
        return None

    if tx_24h is None:
        return "24小时交易笔数未知，等待真实交易数据"

    rank = number(
        "ave_rank", "ave_trending_rank", "gmgn_rank", "gmgn_trending_rank",
        "trending_rank", "binance_web3_rank", "coinwings_rank",
    )
    top10 = rank is not None and 1 <= rank <= 10

    # 30m–12h is a distinct observation lane. It still needs a live signal:
    # modest 5m turnover (> $5k) OR a verifiable professional-board top-10 rank.
    if age_hours is not None and 0.5 <= age_hours <= 12:
        if (volume_5m is not None and volume_5m > 5000) or top10:
            return None
        return "30分钟至12小时观察期缺少活跃证据（5分钟成交额需>5000美元或榜单前十）"

    # Older second-wave alerts are separate from new-token discovery.
    if age_hours is not None and age_hours > 12:
        if (volume_5m is not None and volume_5m >= 20000) or top10 or old_pump:
            return None
        return "老币二波未达到5分钟成交额20000美元或专业榜单前十"
    return "池龄未知，等待年龄与行情数据补全"


def _homepage_security_fresh(row: dict[str, Any], now: datetime) -> bool:
    if row.get("security_checked") is not True or row.get("security_complete") is not True:
        return False
    raw = row.get("security_checked_at") or row.get("security_last_checked_at") or row.get("security_checked_at_unix")
    try:
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            checked = datetime.fromtimestamp(float(raw), tz=timezone.utc)
        elif isinstance(raw, str) and raw.strip():
            checked = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            if checked.tzinfo is None:
                return False
            checked = checked.astimezone(timezone.utc)
        else:
            return False
    except (TypeError, ValueError, OverflowError, OSError):
        return False
    age = (now.astimezone(timezone.utc) - checked).total_seconds()
    return 0 <= age <= 900


def send_cross_source_candidate_alerts(
    results: list[dict[str, Any]], state_path: Path, limit: int = 10,
) -> dict[str, Any]:
    """Notify fresh multi-source and promising watch candidates without calling them golden or buy-ready."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    extra_chat_ids = [
        value.strip()
        for value in os.getenv("TELEGRAM_CHAT_IDS", "").split(",")
        if value.strip()
    ]
    destinations = list(dict.fromkeys(([chat_id] if chat_id else []) + extra_chat_ids))
    if not token or not destinations:
        return {"status": "not_configured", "sent": 0, "eligible": 0}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    now = datetime.now(timezone.utc)
    # A homepage candidate is muted for 48 hours, not for 30 days. This
    # prevents repeat spam while allowing a genuinely re-listed token to be
    # reconsidered after the user's requested two-day cooldown.
    cutoff = now - timedelta(hours=48)
    for old_key, raw_value in list(state.items()):
        raw_time = raw_value.get("sent_at") if isinstance(raw_value, dict) else raw_value
        try:
            recorded = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
            if recorded.tzinfo is None:
                recorded = recorded.replace(tzinfo=timezone.utc)
            if recorded.astimezone(timezone.utc) < cutoff:
                state.pop(old_key, None)
        except (TypeError, ValueError, OverflowError):
            # Preserve unreadable legacy state rather than risk duplicate spam.
            continue

    def rank_number(value: Any) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return number if math.isfinite(number) else 0.0

    eligible: dict[str, dict[str, Any]] = {}
    blocked_dead_pool = 0
    pending_changed = False
    pending_count = 0
    stale_unknown_count = 0
    for row in results:
        if not isinstance(row, dict):
            continue
        chain = str(row.get("chain") or "").strip().lower()
        address = str(row.get("token_address") or "").strip()
        if not chain or not address:
            continue
        # Token/listing age may veto an old token, but it is not proof of pool age.
        # Only a real pool_age_hours value may classify a candidate as an early pool.
        known_ages = []
        pool_ages = []
        for field in ("token_age_hours", "pool_age_hours", "ave_listing_age_hours"):
            try:
                value = float(row.get(field))
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value) and value >= 0:
                known_ages.append(value)
                if field == "pool_age_hours":
                    pool_ages.append(value)
        oldest_known_age = max(known_ages) if known_ages else None
        verified_pool_age = max(pool_ages) if pool_ages else None
        # Old token/listing evidence remains a conservative veto. For a token
        # not known to be old, missing pool age stays UNKNOWN and is never
        # promoted to an early_burst lane using token_age_hours alone.
        # Use token/listing age only for the 12-hour freshness window.
        # Keep verified pool age separate: missing pool age may be surfaced as
        # an observation, but must never be labelled as a newly-created pool.
        age = oldest_known_age if oldest_known_age is not None else verified_pool_age
        # Homepage observation is not a new-token recommendation: retain older
        # listings as clearly labelled context instead of silently dropping them.
        sources = row.get("sources") if isinstance(row.get("sources"), list) else []
        try:
            source_count = int(row.get("source_count")) if row.get("source_count") is not None else len(set(str(x) for x in sources if x))
        except (TypeError, ValueError, OverflowError):
            source_count = len(set(str(x) for x in sources if x))
        ave_matched = row.get("ave_market_crosscheck_status") == "matched_exact_token_pool"
        ave_board_match = bool(row.get("ave_source_topics") or row.get("ave_discovery_boards"))
        gecko_trending = row.get("gecko_trending_pool") is True
        gmgn_trending = row.get("gmgn_trending") is True
        binance_boards = row.get("binance_web3_boards") if isinstance(row.get("binance_web3_boards"), list) else []
        binance_board_match = bool(binance_boards) or row.get("binance_web3_trending") is True
        coinwings_board_match = bool(
            row.get("coinwings_homepage_listed") is True
            or row.get("coinwings_homepage") is True
            or row.get("coinwings_homepage_boards")
        )
        watch_grade = str(row.get("gem_grade") or "").upper() == "WATCH"
        multi_source = source_count >= 2 or ave_matched or gecko_trending or gmgn_trending
        homepage_listed = bool(ave_board_match or binance_board_match or gmgn_trending or coinwings_board_match)
        if age is None and not (ave_matched or homepage_listed or multi_source):
            continue
        # Critical audit findings suppress every alert category, including old-coin
        # second-wave and early-anomaly observations.
        audit_risk = rank_number(row.get("binance_web3_audit_risk_num"))
        audit_critical = audit_risk >= 4 or any(
            "审计RISK" in str(flag) for flag in (row.get("binance_web3_audit_risk_items") or [])
        )
        if audit_critical:
            continue
        # A homepage re-listing does not make an old token an early discovery.
        # The user's 12-hour window applies to every Telegram early-candidate alert.
        old_pump = classify_old_coin_pump_watch(row)
        if age is not None and age > 12 and not old_pump.get("eligible"):
            continue
        if not (homepage_listed or multi_source or watch_grade):
            continue
        if _homepage_dead_pool_reason(row):
            blocked_dead_pool += 1
            continue
        pending_key = f"pending:{chain}:{normalize_chain_address(chain, address)}"
        market_block = _homepage_verified_market_reason(row)
        if market_block:
            blocked_dead_pool += 1
            prior_pending = state.get(pending_key) if isinstance(state.get(pending_key), dict) else {}
            state[pending_key] = {
                "status": "pending_market_data",
                "attempts": int(prior_pending.get("attempts", 0) or 0) + 1,
                "first_seen_at": prior_pending.get("first_seen_at") or now.isoformat(),
                "last_seen_at": now.isoformat(),
                "reason": market_block[:160],
            }
            pending_changed = True
            pending_count += 1
            continue
        activity_block = _homepage_activity_gate(row, age, old_pump=bool(old_pump.get("eligible")))
        pending_key = f"pending:{chain}:{normalize_chain_address(chain, address)}"
        activity_pending_reason = None
        if activity_block:
            is_unknown = any(word in activity_block for word in ("未知", "缺失", "等待", "暂缓"))
            # Do not silently lose a fresh, professionally surfaced candidate just
            # because early-launch holder/volume fields have not populated yet.
            # Unknown evidence is an OBSERVATION-only lane; known dead pools,
            # low liquidity, critical audit flags and launch safety blockers still
            # remain hard stops. Unknown age is deliberately not covered here.
            surface_unknown_early = (
                is_unknown
                and age is not None
                and 0 <= age <= 12
                and (homepage_listed or ave_matched or multi_source)
            )
            if surface_unknown_early:
                activity_pending_reason = activity_block
                if pending_key in state:
                    state.pop(pending_key, None)
                    pending_changed = True
            else:
                blocked_dead_pool += 1
                if is_unknown:
                    prior_pending = state.get(pending_key) if isinstance(state.get(pending_key), dict) else {}
                    if prior_pending.get("status") == "stale_unknown":
                        stale_unknown_count += 1
                        continue
                    first_seen = prior_pending.get("first_seen_at")
                    try:
                        first_seen_dt = datetime.fromisoformat(str(first_seen).replace("Z", "+00:00"))
                        if first_seen_dt.tzinfo is None:
                            first_seen_dt = first_seen_dt.replace(tzinfo=timezone.utc)
                    except (TypeError, ValueError, OverflowError):
                        first_seen_dt = now
                    attempts = int(prior_pending.get("attempts", 0) or 0) + 1
                    timed_out = attempts >= 3 or (now - first_seen_dt.astimezone(timezone.utc)).total_seconds() >= 900
                    state[pending_key] = {
                        "status": "stale_unknown" if timed_out else "pending",
                        "attempts": attempts,
                        "first_seen_at": first_seen_dt.astimezone(timezone.utc).isoformat(),
                        "last_seen_at": now.isoformat(),
                        "reason": activity_block[:160],
                    }
                    pending_changed = True
                    if timed_out:
                        stale_unknown_count += 1
                    else:
                        pending_count += 1
                continue
        elif pending_key in state:
            state.pop(pending_key, None)
            pending_changed = True
        # Separate BUY hard-stops from observation eligibility. Sniper/bundler
        # concentration must still block a BUY, but a fresh active homepage
        # candidate should be surfaced as HIGH-RISK / DO NOT BUY, not silently lost.
        launch_blockers = launch_safety_hard_blockers(row)
        # Wallet clustering is a high-risk observation lane, not a silent
        # discovery veto. It is kept separate from genuine launch safety stops.
        observation_risk_blockers = list(dict.fromkeys(
            [str(value) for value in (row.get("risk_observations") or []) if value]
            + launch_wallet_risk_observations(row)
        ))
        non_observation_blockers = launch_blockers
        if non_observation_blockers:
            continue
        if (
            row.get("gem_grade") == "STRONG_WATCH"
            and row.get("trade_action") == "可考虑买入"
            and not observation_risk_blockers
        ):
            continue
        base_key = f"{chain}:{normalize_chain_address(chain, address)}"
        if age is None:
            # Discovery is retained by upstream scans, but unknown age cannot
            # be classified into a Telegram launch/observation/second-wave lane.
            continue
        lane = "second_wave" if age > 12 else (
            "early_burst" if verified_pool_age is not None and verified_pool_age < 0.5
            else "early_observation"
        )
        key = f"{base_key}:{lane}"
        stage = "security_verified" if _homepage_security_fresh(row, now) else ("market_enriched" if rank_number(row.get("price_usd")) > 0 and rank_number(row.get("liquidity_usd")) > 0 else "observed")
        stage_rank = {"observed": 1, "market_enriched": 2, "security_verified": 3}
        previous = state.get(key)
        # Honor pre-lane 48h checkpoints during migration for the primary chat.
        if previous is None:
            previous = state.get(base_key)
        previous_record = previous if isinstance(previous, dict) else {}
        deliveries = previous_record.get("deliveries") if isinstance(previous_record.get("deliveries"), dict) else {}
        pending_chat_ids = []
        for destination in destinations:
            delivery = deliveries.get(destination) if isinstance(deliveries.get(destination), dict) else None
            if delivery is not None:
                previous_stage = str(delivery.get("alert_stage") or "observed")
            elif destination == chat_id and previous_record:
                # Legacy state recorded a single successful send to TELEGRAM_CHAT_ID.
                previous_stage = str(previous_record.get("alert_stage") or "observed")
            else:
                previous_stage = ""
            if not previous_stage or stage_rank.get(stage, 0) > stage_rank.get(previous_stage, 0):
                pending_chat_ids.append(destination)
        if not pending_chat_ids:
            continue
        item = dict(row)
        item["_activity_pending_reason"] = activity_pending_reason
        item["_alert_stage"] = stage
        item["_alert_stage_label"] = {"observed": "首页观察（数据未补全）", "market_enriched": "数据补全中（已有行情/流动性）", "security_verified": "安全数据完整（仍非自动买入）"}[stage]
        item["_homepage_listed"] = homepage_listed
        item["_discovery_age_hours"] = age
        item["_verified_pool_age_hours"] = verified_pool_age
        item["_discovery_age_label"] = f"{age * 60:.1f} 分钟" if age is not None else "未知（平台/交叉候选，不能当作新池）"
        item["_multi_source_candidate"] = multi_source
        item["_ave_exact_match"] = ave_matched
        item["_source_count_normalized"] = source_count
        item["_old_coin_pump_watch"] = bool(old_pump.get("eligible"))
        item["_alert_lane"] = lane
        item["_observation_risk_blockers"] = observation_risk_blockers
        item["_pending_chat_ids"] = pending_chat_ids
        eligible[key] = item

    if pending_changed:
        _atomic_write_json(state_path, state)

    ranked = sorted(
        eligible.items(),
        key=lambda pair: (
            -rank_number(pair[1].get("_discovery_age_hours")),
            bool(pair[1].get("_multi_source_candidate")),
            bool(pair[1].get("_ave_exact_match")),
            pair[1].get("_source_count_normalized", 0),
            rank_number(pair[1].get("gem_score")),
            rank_number(pair[1].get("research_score")),
            rank_number(pair[1].get("liquidity_usd")),
        ),
        reverse=True,
    )
    batch = ranked[:max(1, min(int(limit), 10))]
    if pending_changed:
        _atomic_write_json(state_path, state)
    if not batch:
        return {
            "status": "no_new_candidates", "sent": 0, "eligible": 0, "sent_events": [],
            "blocked_dead_pool": blocked_dead_pool, "pending": pending_count,
            "stale_unknown": stale_unknown_count,
        }

    sent = 0
    failures = 0
    sent_events: list[dict[str, Any]] = []
    for key, row in batch:
        # Revalidate security freshness immediately before delivery. If the
        # 15-minute evidence window expired while queued, downgrade the stage
        # rather than consuming a stale security_verified checkpoint.
        delivery_now = datetime.now(timezone.utc)
        stage = str(row.get("_alert_stage") or "observed")
        if stage == "security_verified" and not _homepage_security_fresh(row, delivery_now):
            stage = "market_enriched" if rank_number(row.get("price_usd")) > 0 and rank_number(row.get("liquidity_usd")) > 0 else "observed"
            previous = state.get(key)
            previous_stage = str(previous.get("alert_stage") or "observed") if isinstance(previous, dict) else ("observed" if previous is not None else "")
            stage_rank = {"observed": 1, "market_enriched": 2, "security_verified": 3}
            if previous is not None and stage_rank.get(stage, 0) <= stage_rank.get(previous_stage, 0):
                continue
            row["_alert_stage"] = stage
            row["_alert_stage_label"] = {"observed": "首页观察（数据未补全）", "market_enriched": "数据补全中（已有行情/流动性）", "security_verified": "安全数据完整（仍非自动买入）"}[stage]
        chain = str(row.get("chain") or "unknown").lower()
        address = str(row.get("token_address") or "").strip()
        chart, explorer = _token_links(chain, address)
        # Provider board labels can occasionally leak into token metadata.
        # Never display a keyword soup as a verified token name or ticker.
        raw_symbol = " ".join(str(row.get("token_symbol") or "").split())
        raw_name = " ".join(str(row.get("token_name") or "").split())
        display_symbol = raw_symbol if 0 < len(raw_symbol) <= 18 else "未知代号"
        display_name = raw_name if 0 < len(raw_name) <= 48 else "名称待核验"
        source_names = [str(x) for x in (row.get("sources") or []) if x]
        if row.get("gecko_trending_pool") and "GeckoTerminal Trending" not in source_names:
            source_names.append("GeckoTerminal Trending")
        ave_boards = row.get("ave_source_topics") or row.get("ave_discovery_boards") or []
        gmgn_boards = row.get("gmgn_boards") or []
        binance_boards = row.get("binance_web3_boards") if isinstance(row.get("binance_web3_boards"), list) else []
        coinwings_boards = row.get("coinwings_homepage_boards") or []
        homepage_boards = (
            [f"AVE:{x}" for x in ave_boards if str(x).strip()]
            + [f"GMGN:{x}" for x in gmgn_boards if str(x).strip()]
            + [f"Binance Web3:{x}" for x in binance_boards if str(x).strip()]
            + [f"CoinWings:{x}" for x in coinwings_boards if str(x).strip()]
        )
        if row.get("gmgn_trending") is True and "GMGN 5分钟热榜" not in source_names:
            source_names.append("GMGN 5分钟热榜")
        if (bool(row.get("binance_web3_boards")) or row.get("binance_web3_trending") is True) and "Binance Web3" not in source_names:
            source_names.append("Binance Web3")
        cross_status = "AVE 已匹配到同一代币的真实交易池" if row.get("_ave_exact_match") else (
            "专业平台首页/榜单发现" if homepage_boards or row.get("gmgn_trending") is True or bool(row.get("binance_web3_boards")) or row.get("binance_web3_trending") is True
            else "多个数据来源交叉发现" if row.get("_multi_source_candidate") else "单一来源观察候选"
        )
        risks = list(dict.fromkeys(
            [str(x) for x in (row.get("risk_flags") or []) if x]
            + [str(x) for x in (row.get("objections") or []) if x]
            + [str(x) for x in ((row.get("wallet_quality_gate") or {}).get("blockers") or []) if x]
            + ([str(row.get("_activity_pending_reason"))] if row.get("_activity_pending_reason") else [])
        ))
        score = row.get("research_score")
        try:
            score_value = float(score) if score is not None else None
        except (TypeError, ValueError, OverflowError):
            score_value = None
        dead_reason = _homepage_dead_pool_reason(row)
        audit_risk = rank_number(row.get("binance_web3_audit_risk_num"))
        audit_critical = audit_risk >= 4 or any(
            "审计RISK" in str(flag) for flag in (row.get("binance_web3_audit_risk_items") or [])
        )
        holders_value = rank_number(row.get("holders", row.get("holder_count")))
        volume_5m_value = rank_number(
            row.get("volume_5m_usd")
            if row.get("volume_5m_usd") is not None
            else row.get("gmgn_volume_5m")
        )
        volume_24h_value = rank_number(row.get("volume_24h_usd"))
        discovery_age = row.get("_discovery_age_hours")
        try:
            discovery_age_value = float(discovery_age) if discovery_age is not None else None
        except (TypeError, ValueError, OverflowError):
            discovery_age_value = None
        # High-activity early anomalies bypass missing/unknown security and LP
        # lock blockers for an observation alert only. They never become BUY.
        early_anomaly = chain == "solana" and discovery_age_value is not None and 0 <= discovery_age_value <= 12 and holders_value >= 100 and (volume_5m_value >= 10_000 or volume_24h_value >= 100_000)
        old_coin_pump = row.get("_old_coin_pump_watch") is True
        if row.get("_observation_risk_blockers"):
            headline = "🟠 高风险观察｜禁止买入"
        elif old_coin_pump:
            headline = "🔥 老币二波异动｜热点追踪"
        elif early_anomaly:
            headline = "🟠 早期异动·数据待核观察"
        elif dead_reason:
            headline = "🚨 高危标的｜明确拒绝"
        elif row.get("_homepage_listed"):
            headline = "🔥 榜单热点观察"
        else:
            headline = "🟡 多源异动观察"

        def age_label(hours):
            if hours is None:
                return "待核实"
            if hours >= 24:
                days = hours / 24
                if abs(days - round(days)) < 0.05:
                    return f"{days:.0f}天"
                return f"{days:.1f}天"
            if hours >= 1:
                return f"{hours:.1f}小时"
            return f"{hours * 60:.0f}分钟"
        short_risks = []
        if row.get("rugcheck_lp_locked_pct") is None:
            short_risks.append("LP锁仓未知")
        try:
            if (
                row.get("buys_5m") is not None
                and row.get("sells_5m") is not None
                and float(row["sells_5m"]) > float(row["buys_5m"])
            ):
                short_risks.append("5分钟卖盘笔数高于买盘")
        except (TypeError, ValueError, OverflowError):
            pass
        for risk in risks:
            if len(short_risks) >= 2:
                break
            clean = " ".join(str(risk).split())
            if clean and clean not in short_risks:
                short_risks.append(clean[:72])
        for risk in (row.get("_observation_risk_blockers") or []):
            clean = " ".join(str(risk).split())
            if clean and clean not in short_risks:
                short_risks.append(clean[:96])
        # Render provider count evidence even if an upstream blocker formatter
        # omitted one of the aliases. This keeps sniper and bundler risks visible.
        for count_keys, label, threshold in (
            (("sniper_count", "sniper_wallet_count", "sniper_wallets_count", "sniper_num",
              "ave_sniper_count", "gmgn_sniper_count", "binance_web3_sniper_count"), "狙击钱包", 2),
            (("bundler_count", "bundler_wallet_count", "bundled_wallet_count", "bundle_count",
              "ave_bundler_count", "gmgn_bundler_count", "binance_web3_bundler_count"), "捆绑地址", 5),
        ):
            count_value = None
            for count_key in count_keys:
                try:
                    parsed = float(row.get(count_key))
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(parsed):
                    count_value = parsed
                    break
            if count_value is not None and count_value > threshold and not any(label in risk for risk in short_risks):
                short_risks.append(f"检测到{int(count_value)}个{label}（上限{threshold}个）")
        if not short_risks:
            short_risks.append("安全数据未完整核验")
        holders = row.get("holders", row.get("holder_count", "未知"))
        tx_count = row.get("tx_count_24h")
        # Never synthesize a total from only one side: missing sells is unknown,
        # not zero. The gate above follows the same rule.
        if tx_count is None and row.get("buys_24h") is not None and row.get("sells_24h") is not None:
            tx_count = rank_number(row.get("buys_24h")) + rank_number(row.get("sells_24h"))
        boards = "、".join(dict.fromkeys([*(f"AVE {x}" for x in ave_boards if str(x).strip()), *(f"GMGN {x}" for x in gmgn_boards if str(x).strip()), *(f"Binance Web3 {x}" for x in binance_boards if str(x).strip()), *(f"CoinWings {x}" for x in coinwings_boards if str(x).strip())])) or "多源发现"
        binance_inflow = row.get("binance_web3_smart_money_inflow_usd")
        binance_traders = row.get("binance_web3_smart_money_traders")
        binance_smart_money_line = None
        if binance_inflow is not None or binance_traders is not None:
            binance_smart_money_line = (
                f"🧠 币安Web3 5m聪明钱净流入：{_money(binance_inflow)}"
                f"｜参与钱包数：{_display_count(binance_traders, '未知')}"
            )
        # Binance Meme Rush supplies token-level wallet concentration and a
        # developer address. These are provider observations, not proof of
        # beneficial ownership or a complete wallet-history feed.
        binance_wallet_parts = []
        smart_money_holders = row.get("binance_web3_smart_money_holders")
        if smart_money_holders is not None:
            binance_wallet_parts.append(
                f"聪明钱持币数：{_display_count(smart_money_holders, '未知')}"
            )
        dev_position = row.get("binance_web3_dev_position")
        if dev_position == 2 or str(dev_position).strip() == "2":
            binance_wallet_parts.append("开发者仓位：平台标记已清仓")
        elif dev_position is not None:
            binance_wallet_parts.append(f"开发者仓位代码：{escape(str(dev_position))}")
        for field, label in (
            ("binance_web3_dev_sell_percent", "开发者卖出"),
            ("binance_web3_sniper_percent", "狙击持仓"),
            ("binance_web3_insider_percent", "内幕持仓"),
            ("binance_web3_bundler_percent", "捆绑持仓"),
        ):
            value = row.get(field)
            if value is not None:
                binance_wallet_parts.append(f"{label}：{_display_percent(value)}")
        binance_dev_address = str(row.get("binance_web3_dev_address") or "").strip()
        if binance_dev_address:
            binance_wallet_parts.append(f"开发者钱包：<code>{escape(binance_dev_address[:160])}</code>")
        binance_wallet_line = (
            "👛 币安Web3钱包/筹码观察：" + "｜".join(binance_wallet_parts)
            if binance_wallet_parts else None
        )
        age_text = age_label(discovery_age_value)
        if discovery_age_value is not None and discovery_age_value > 12:
            age_text += "（老盘异动，不属于新币）"
        verified_pool_age = row.get("_verified_pool_age_hours")
        try:
            verified_pool_age_value = float(verified_pool_age) if verified_pool_age is not None else None
        except (TypeError, ValueError, OverflowError):
            verified_pool_age_value = None
        pool_age_text = age_label(verified_pool_age_value) if verified_pool_age_value is not None else "未知（尚未核实）"
        stage_label = str(row.get("_alert_stage_label") or "观察（数据待补全）")
        earliest_age = age_text if discovery_age_value is not None else "未知"
        disclaimer = (
            "🚫 检测到狙击/捆绑集中风险证据：只作高风险观察，禁止买入；不构成买入指令。"
            if row.get("_observation_risk_blockers")
            else "⚠️ 数据待核，禁止视为买入；仅供观察，不是买入指令。"
            if early_anomaly
            else "⚠️ 本提醒不代表买入；仅供观察，不是买入指令。"
        )
        message = "\n".join([
            f"<b>{escape(headline)}｜${escape(display_symbol)} ({escape(display_name)})</b>",
            "━━━━━━━━━━━━━━",
            f"📌 状态：{escape(stage_label)}",
            f"🔎 观察线索：{escape(cross_status)}｜代币/上架年龄：{escape(earliest_age)}",
            f"💰 价格：{_price(row.get('price_usd'))}｜市值：{_money(row.get('market_cap_usd'))}",
            f"💧 流动性：{_money(row.get('liquidity_usd'))}",
            f"📊 成交：24h {_money(row.get('volume_24h_usd'))}｜5m {_money(row.get('volume_5m_usd') if row.get('volume_5m_usd') is not None else row.get('gmgn_volume_5m'))}｜24h {_display_count(tx_count, '笔数未知')}笔",
            f"⏳ 真实池龄：{escape(pool_age_text)}",
            f"⏳ 代币/上架时间：{escape(age_text)}",
            f"👥 持币人数：{escape(_display_count(holders))}｜GMGN 5m独立买家：{escape(_display_count(row.get('buyers_5m') if row.get('buyers_5m') is not None else row.get('gmgn_buyers_5m')))}",
            *([escape(binance_smart_money_line)] if binance_smart_money_line else []),
            *([binance_wallet_line] if binance_wallet_line else []),
            f"🏷️ 上榜：{escape(boards)}",
            f"🛡️ 风险：{escape('；'.join(short_risks + [str(x) for x in (row.get('_observation_risk_blockers') or []) if str(x) not in short_risks]))}",
            f"🔗 合约：<code>{escape(address)}</code>",
            f'📈 <a href="{escape(chart, quote=True)}">查看K线</a>｜<a href="{escape(explorer, quote=True)}">链上浏览器</a>',
            disclaimer,
        ])
        successful_destinations: list[tuple[str, dict[str, Any]]] = []
        for destination in row.get("_pending_chat_ids", [chat_id]):
            result = _send_text(token, destination, message, parse_mode="HTML")
            if result.get("status") != "sent" and len(message) > 3900:
                # Bounded fallback retains the contract address and non-buy disclaimer.
                fallback = "\n".join([
                    f"{escape(headline)}｜{escape(display_symbol)}",
                    f"合约：<code>{escape(address)}</code>",
                    "⚠️ 本提醒仅供观察，不是买入指令。",
                ])
                result = _send_text(token, destination, fallback, parse_mode="HTML")
            if result.get("status") == "sent":
                successful_destinations.append((destination, result))
        if not successful_destinations:
            failures += 1
            continue
        previous_record = state.get(key) if isinstance(state.get(key), dict) else {}
        deliveries = dict(previous_record.get("deliveries") or {})
        sent_at = datetime.now(timezone.utc).isoformat()
        for destination, delivery_result in successful_destinations:
            deliveries[destination] = {
                "status": "sent",
                "sent_at": sent_at,
                "message_id": delivery_result.get("message_id"),
                "alert_stage": row.get("_alert_stage", "observed"),
            }
        state[key] = {
            **previous_record,
            "sent_at": sent_at,
            "alert_type": str(row.get("_alert_lane") or "homepage_observation"),
            "alert_stage": row.get("_alert_stage", "observed"),
            "deliveries": deliveries,
        }
        sent += 1
        for destination, delivery_result in successful_destinations:
            sent_events.append({
                "chain": chain,
                "token_address": address,
                "token_symbol": str(row.get("token_symbol") or ""),
                "token_name": str(row.get("token_name") or ""),
                "sent_at": sent_at,
                "message_id": delivery_result.get("message_id"),
                "alert_stage": row.get("_alert_stage", "observed"),
                "delivery_status": "sent",
            })
        try:
            _atomic_write_json(state_path, state)
        except OSError:
            return {"status": "sent_checkpoint_failed", "sent": sent, "eligible": len(eligible), "blocked_dead_pool": blocked_dead_pool,
                    "deferred": max(0, len(ranked) - len(batch)), "sent_events": sent_events}
    return {
        "status": "partial_or_failed" if failures else ("sent" if sent else "send_failed"),
        "sent": sent, "eligible": len(eligible),
        "deferred": max(0, len(ranked) - len(batch)), "failed": failures,
        "pending": pending_count, "stale_unknown": stale_unknown_count,
        "sent_events": sent_events,
    }
