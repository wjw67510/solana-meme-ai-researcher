from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Callable

import websockets

from meme_researcher.telegram import _send_text

STREAM_URL = "wss://api.shrine.trade/bnb/api/stream/ws?protocols=FLAP,FOURMEME"


def format_launch_event(event: dict[str, Any]) -> tuple[str, str] | None:
    kind = str(event.get("type") or "")
    protocol = str(event.get("protocol") or event.get("launchpad") or "").upper()
    if kind not in {"create", "migrate"} or protocol not in {"FLAP", "FOURMEME", "PANCAKESWAP"}:
        return None
    address = str(event.get("token") or "").strip()
    if not address:
        return None
    name = str(event.get("name") or "未知")
    symbol = str(event.get("symbol") or "未知")
    chart_url = f"https://dexscreener.com/bsc/{address}"
    chain_url = f"https://bscscan.com/token/{address}"
    if kind == "create":
        tax_buy = event.get("buyTaxBps")
        tax_sell = event.get("sellTaxBps")
        tax_text = "未提供"
        if tax_buy is not None or tax_sell is not None:
            tax_text = f"买税 {float(tax_buy or 0)/100:.2f}% / 卖税 {float(tax_sell or 0)/100:.2f}%"
        timestamp = event.get("timestamp")
        when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(float(timestamp))) if timestamp else "时间未提供"
        details = [
            "🆕 Flap / four.meme 新币刚创建",
            "$" + symbol + f"（{name}）｜{protocol}",
            f"创建时间：{when}",
            f"代币类型：{event.get('tokenType') or '未知'}",
            f"报价资产：{event.get('quoteToken') or '未知'}",
            f"税率：{tax_text}",
            f"创建者：{event.get('trader') or event.get('creator') or '未提供'}",
            f"行情图：{chart_url}",
            f"链上查询：{chain_url}",
            "提醒：这是创建事件，不代表已有买盘、流动性或安全性。",
        ]
    else:
        details = [
            "🎓 Flap / four.meme 代币已迁移到 PancakeSwap",
            "$" + symbol + f"（{name}）｜来源 {event.get('launchpad') or protocol}",
            f"新池：{event.get('pool') or '未提供'}",
            f"行情图：{chart_url}",
            f"链上查询：{chain_url}",
            "提醒：迁移事件不代表后续价格表现。",
        ]
    return "\n".join(details), address


def record_trade_event(state: dict[str, Any], event: dict[str, Any], now: float | None = None) -> tuple[str, str] | None:
    """Alert on the first two observed buys from two distinct wallets within five minutes."""
    kind = str(event.get("type") or "").lower()
    launchpad = str(event.get("launchpad") or event.get("protocol") or "").upper()
    if kind not in {"buy", "sell"} or launchpad not in {"FLAP", "FOURMEME"}:
        return None
    address = str(event.get("token") or "").strip()
    trader = str(event.get("trader") or "").lower()
    if not address or not trader:
        return None
    current = float(now if now is not None else time.time())
    try:
        event_time = float(event.get("timestamp") or current)
    except (TypeError, ValueError):
        event_time = current
    if event_time < current - 300 or event_time > current + 60:
        return None
    windows = state.setdefault("_trade_windows", {})
    token_state = windows.setdefault(address.lower(), {
        "address": address, "symbol": str(event.get("symbol") or "未知"),
        "name": str(event.get("name") or "未知"), "events": [], "seen": [],
        "last_alert": 0,
    })
    event_id = f"{event.get('txHash') or ''}:{event.get('logIndex') or ''}:{kind}"
    if event_id == "::" or event_id in token_state["seen"]:
        return None
    token_state["seen"].append(event_id)
    token_state["seen"] = token_state["seen"][-500:]
    token_state["events"].append({"time": event_time, "type": kind, "trader": trader})
    token_state["last_activity"] = current
    token_state["events"] = [item for item in token_state["events"] if current - float(item["time"]) <= 300]
    token_state["symbol"] = str(event.get("symbol") or token_state["symbol"])
    token_state["name"] = str(event.get("name") or token_state["name"])
    buys = [item for item in token_state["events"] if item["type"] == "buy"]
    buyers = {item["trader"] for item in buys}
    if len(buys) < 2 or len(buyers) < 2 or (float(token_state.get("last_alert") or 0) > 0 and current - float(token_state.get("last_alert") or 0) < 1800):
        return None
    # Do not start the cooldown until both Telegram messages are acknowledged.
    # A timeout or partial delivery must remain retryable on the next stream run.
    chart = f"https://dexscreener.com/bsc/{address}"
    explorer = f"https://bscscan.com/token/{address}"
    detail = "\n".join([
        "🔥 Flap / four.meme 早期买盘异动",
        "$" + token_state["symbol"] + f"（{token_state['name']}）｜{launchpad}",
        "最近5分钟：至少2笔买入、至少2个不同买家（首次买盘迹象）",
        f"买入笔数：{len(buys)}｜独立买家：{len(buyers)}",
        f"行情图：{chart}",
        f"链上查询：{explorer}",
        "说明：按公开交易流统计，不代表钱包是聪明钱，也不代表安全或建议买入。",
    ])
    return detail, address


def mark_trade_alert_delivered(state: dict[str, Any], address: str, now: float | None = None) -> bool:
    """Start the 30-minute cooldown only after both alert messages were delivered."""
    windows = state.get("_trade_windows")
    if not isinstance(windows, dict):
        return False
    token_state = windows.get(str(address or "").lower())
    if not isinstance(token_state, dict):
        return False
    token_state["last_alert"] = float(now if now is not None else time.time())
    return True


def prune_state(state: dict[str, Any], now: float | None = None) -> None:
    """Bound persisted stream state while retaining recent deduplication and 5m windows."""
    current = float(now if now is not None else time.time())
    windows = state.get("_trade_windows", {})
    if isinstance(windows, dict):
        for key, item in list(windows.items()):
            if not isinstance(item, dict):
                windows.pop(key, None)
                continue
            events = item.get("events", [])
            item["events"] = [
                event for event in events
                if current - float(event.get("time", 0)) <= 300
            ][-200:]
            seen = item.get("seen", [])
            item["seen"] = seen[-500:] if isinstance(seen, list) else []
            last_activity = max(
                [float(event.get("time", 0)) for event in item["events"]] +
                [float(item.get("last_activity") or 0)]
            )
            if not last_activity or current - last_activity > 86400:
                windows.pop(key, None)
    for key, value in list(state.items()):
        if key == "_trade_windows" or not isinstance(value, dict):
            continue
        recorded = value.get("recorded_at")
        try:
            expired = recorded is not None and current - float(recorded) > 7 * 86400
        except (TypeError, ValueError):
            expired = True
        if expired:
            state.pop(key, None)


def _load_state(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


async def run_stream(
    state_path: Path,
    duration_seconds: int = 480,
    monotonic_provider: Callable[[], float] | None = None,
    now_provider: Callable[[], float] | None = None,
) -> dict[str, Any]:
    monotonic = monotonic_provider or time.monotonic
    wall_clock = now_provider or time.time
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "events": 0, "alerts": 0}
    state = _load_state(state_path)
    deadline = monotonic() + max(15, duration_seconds)
    events = alerts = 0
    last_error = None
    while monotonic() < deadline:
        try:
            async with websockets.connect(
                STREAM_URL, open_timeout=12, close_timeout=4,
                ping_interval=20, ping_timeout=20, max_size=2**20,
            ) as socket:
                while monotonic() < deadline:
                    remaining = max(1, deadline - monotonic())
                    try:
                        raw = await asyncio.wait_for(socket.recv(), timeout=remaining)
                    except asyncio.TimeoutError:
                        break
                    try:
                        event = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(event, dict):
                        continue
                    events += 1
                    formatted = format_launch_event(event)
                    if formatted:
                        detail, address = formatted
                        protocol = str(event.get("launchpad") or event.get("protocol") or "").upper()
                        event_id = str(event.get("txHash") or event.get("requestId") or event.get("blockNumber") or "")
                        key = f"{protocol}:{address.lower()}:{event.get('type')}:{event_id or 'latest'}"
                        if key in state:
                            continue
                    else:
                        formatted = record_trade_event(state, event, now=wall_clock())
                        prune_state(state, now=wall_clock())
                        _save_state(state_path, state)
                        if not formatted:
                            continue
                        detail, address = formatted
                        protocol = str(event.get("launchpad") or event.get("protocol") or "").upper()
                        key = f"activity:{protocol}:{address.lower()}:{int(wall_clock() // 1800)}"
                        if key in state:
                            continue
                    first = _send_text(token, chat_id, detail)
                    if first.get("status") != "sent":
                        last_error = first.get("message", "Telegram detail message failed")
                        # No cooldown is recorded for an incomplete Telegram delivery.
                        continue
                    second = _send_text(token, chat_id, address)
                    if second.get("status") != "sent":
                        last_error = second.get("message", "Telegram contract message failed")
                        if key.startswith("activity:"):
                            state.get("_trade_windows", {}).get(address.lower(), {})["last_alert"] = 0
                            _save_state(state_path, state)
                        continue
                    if key.startswith("activity:"):
                        mark_trade_alert_delivered(state, address, now=wall_clock())
                    state[key] = {
                        "protocol": protocol,
                        "type": event.get("type", "activity"),
                        "timestamp": event.get("timestamp"),
                        "recorded_at": wall_clock(),
                    }
                    prune_state(state, now=wall_clock())
                    _save_state(state_path, state)
                    from meme_researcher.event_dispatch import dispatch_research_signal
                    dispatch_research_signal("flap_fourmeme_live_stream", "new launch or qualifying buy-flow event")
                    alerts += 2
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {str(exc)[:180]}"
            await asyncio.sleep(min(8, max(1, deadline - monotonic())))
    prune_state(state, now=wall_clock())
    _save_state(state_path, state)
    return {"status": "completed" if not last_error else "completed_with_warnings", "events": events, "alerts": alerts, "error": last_error}


def main() -> int:
    seconds = int(os.getenv("FLAP_STREAM_SECONDS", "480"))
    result = asyncio.run(run_stream(Path(os.getenv("FLAP_STREAM_STATE", "data/flap_launch_seen.json")), seconds))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
