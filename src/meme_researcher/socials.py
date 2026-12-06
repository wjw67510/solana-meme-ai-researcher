from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


def _host(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    try:
        return (urlparse(text).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def summarize_social_presence(profile_links: Any = None, pair_info: Any = None) -> dict[str, Any]:
    """Summarize declared public links only; presence is not proof of an active audience."""
    links: list[dict[str, str]] = []
    for item in profile_links or []:
        if isinstance(item, dict):
            links.append({"type": str(item.get("type") or item.get("label") or ""), "url": str(item.get("url") or "")})
    info = pair_info if isinstance(pair_info, dict) else {}
    for item in info.get("socials") or []:
        if isinstance(item, dict):
            links.append({"type": str(item.get("platform") or item.get("type") or ""), "url": str(item.get("url") or item.get("handle") or "")})
    for item in info.get("websites") or []:
        if isinstance(item, dict):
            links.append({"type": "website", "url": str(item.get("url") or "")})

    found: dict[str, str] = {}
    for item in links:
        url = item.get("url", "").strip()
        host = _host(url)
        kind = (item.get("type") or "").lower()
        if "twitter" in host or host in {"x.com", "t.co"} or "twitter" in kind or kind == "x":
            found.setdefault("x", url)
        elif "t.me" in host or "telegram" in host or "telegram" in kind:
            found.setdefault("telegram", url)
        elif "discord" in host or "discord" in kind:
            found.setdefault("discord", url)
        elif host and host not in {"x.com", "t.co", "twitter.com", "t.me"}:
            found.setdefault("website", url)

    declared = sorted(found)
    return {
        "social_presence": found,
        "social_links_count": len(declared),
        "social_status": "已发现公开社交/官网链接" if declared else "未发现可验证的公开社交/官网链接",
        "x_url": found.get("x"),
        "telegram_url": found.get("telegram"),
        "discord_url": found.get("discord"),
        "website_url": found.get("website"),
        "x_followers": None,
        "x_followers_status": "未查询：当前未接入 X 官方粉丝数数据源",
        "creator_launch_history": None,
        "creator_history_status": "未知：当前数据源未提供可核验的创建者历史发币记录",
    }
