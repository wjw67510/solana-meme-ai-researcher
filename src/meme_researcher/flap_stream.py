from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import websockets

from meme_researcher.telegram import _send_text

STREAM_URL = "wss://api.shrine.trade/bnb/api/launches/ws"


def format_launch_event(event: dict[str, Any]) -> tuple[str, str] | None:
    kind = str(event.get("type") or "")
    protocol = str(event.get("protocol") or event.get("launchpad") or "").upper()
    if kind not in {"new_launch", "graduated"} or protocol not in {"FLAP", "FOURMEME", "PANCAKESWAP"}:
        return None
    address = str(event.get("token") or "").strip()
    if not address:
        return None
    name = str(event.get("name") or "未知")
    symbol = str(event.get("symbol") or "未知")
    chart_url = f"https://dexscreener.com/bsc/{address}"
    chain_url = f"https://bscscan.com/token/{address}"
    if kind == "new_launch":
        tax_buy = event.get("buyTaxBps")
        tax_sell = event.get("sellTaxBps")
        tax_text = "未提供"
        if tax_buy is not None or tax_sell is not None:
            tax_text = f"买税 {float(tax_buy or 0)/100:.2f}% / 卖税 {float(tax_sell or 0)/100:.2f}%"
        timestamp = event.get("timestamp")
        when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(float(timestamp))) if timestamp else "时间未提供"
        details = [
            "🆕 Flap / four.meme 新币刚创建",
            f"$\${symbol}（{name}）｜{protocol}",
            f"创建时间：{when}",
            f"代币类型：{event.get('tokenType') or '未知'}",
            f"报价资产：{event.get('quoteToken') or '未知'}",
            f"税率：{tax_text}",
            f"创建者：{event.get('creator') or '未提供'}",
            f"行情图：{chart_url}",
            f"链上查询：{chain_url}",
            "提醒：这是创建事件，不代表已有买盘、流动性或安全性。",
        ]
    else:
        details = [
            "🎓 Flap / four.meme 代币已迁移到 PancakeSwap",
            f"$\${symbol}（{name}）｜来源 {event.get('launchpad') or protocol}",
            f"新池：{event.get('pool') or '未提供'}",
            f"行情图：{chart_url}",
            f"链上查询：{chain_url}",
            "提醒：迁移事件不代表后续价格表现。",
        ]
    return "\n".join(details), address


def _load_state(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


async def run_stream(state_path: Path, duration_seconds: int = 480) -> dict[str, Any]:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"status": "not_configured", "events": 0, "alerts": 0}
    state = _load_state(state_path)
    deadline = time.monotonic() + max(15, duration_seconds)
    events = alerts = 0
    last_error = None
    while time.monotonic() < deadline:
        try:
            async with websockets.connect(
                STREAM_URL, open_timeout=12, close_timeout=4,
                ping_interval=20, ping_timeout=20, max_size=2**20,
            ) as socket:
                while time.monotonic() < deadline:
                    remaining = max(1, deadline - time.monotonic())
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
                    if not formatted:
                        continue
                    detail, address = formatted
                    protocol = str(event.get("launchpad") or event.get("protocol") or "").upper()
                    event_id = str(event.get("txHash") or event.get("requestId") or event.get("blockNumber") or "")
                    key = f"{protocol}:{address.lower()}:{event.get('type')}:{event_id or 'latest'}"
                    if key in state:
                        continue
                    first = _send_text(token, chat_id, detail)
                    if first.get("status") != "sent":
                        last_error = first.get("message", "Telegram detail message failed")
                        continue
                    second = _send_text(token, chat_id, address)
                    if second.get("status") != "sent":
                        last_error = second.get("message", "Telegram contract message failed")
                        continue
                    state[key] = {
                        "protocol": protocol,
                        "type": event.get("type"),
                        "timestamp": event.get("timestamp"),
                        "recorded_at": time.time(),
                    }
                    state_path.parent.mkdir(parents=True, exist_ok=True)
                    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                    alerts += 2
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {str(exc)[:180]}"
            await asyncio.sleep(min(8, max(1, deadline - time.monotonic())))
    return {"status": "completed" if not last_error else "completed_with_warnings", "events": events, "alerts": alerts, "error": last_error}


def main() -> int:
    seconds = int(os.getenv("FLAP_STREAM_SECONDS", "480"))
    result = asyncio.run(run_stream(Path(os.getenv("FLAP_STREAM_STATE", "data/flap_launch_seen.json")), seconds))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
