from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import urlparse
from urllib.request import Request, urlopen

USER_AGENT = "solana-meme-ai-researcher/0.3 (+https://github.com/wjw67510/solana-meme-ai-researcher)"
_SOLANA_ADDRESS = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")
_EVM_ADDRESS = re.compile(r"(?i)(?<![0-9a-f])0x[0-9a-f]{40}(?![0-9a-f])")


def _safe_feed_url(value: Any) -> str | None:
    url = str(value or "").strip()
    try:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return None
        host = parsed.hostname.lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
            return None
        try:
            ip = ipaddress.ip_address(host)
            if not ip.is_global:
                return None
        except ValueError:
            # Resolve hostnames before requesting to avoid obvious private-network targets.
            for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
                if not ipaddress.ip_address(info[4][0]).is_global:
                    return None
        return url
    except (ValueError, OSError):
        return None


def load_x_watch_feeds(raw: str | None = None) -> list[dict[str, str]]:
    """Load a small, explicit allowlist of public RSS mirror feeds; no X credentials."""
    raw = os.getenv("X_WATCH_FEEDS_JSON", "") if raw is None else raw
    try:
        rows = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    feeds: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows[:30]:
        if not isinstance(row, dict):
            continue
        handle = str(row.get("handle") or "").strip().lstrip("@").lower()
        feed_url = _safe_feed_url(row.get("feed_url"))
        if not handle or not feed_url:
            continue
        key = (handle, feed_url)
        if key in seen:
            continue
        seen.add(key)
        feeds.append({"handle": handle, "feed_url": feed_url})
    return feeds


def _entry_text(entry: ET.Element) -> tuple[str, str, str]:
    values: dict[str, str] = {}
    for node in entry.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower()
        if tag in {"title", "description", "summary", "content", "encoded", "published", "updated", "pubdate", "link"}:
            value = node.attrib.get("href", "") if tag == "link" else "".join(node.itertext())
            if value and tag not in values:
                values[tag] = value
    text = " ".join(values.get(k, "") for k in ("title", "description", "summary", "content", "encoded"))
    published = values.get("published") or values.get("updated") or values.get("pubdate") or ""
    return text, values.get("link", ""), published


def _parse_published(value: str) -> datetime | None:
    value = str(value or "").strip()
    if not value:
        return None
    try:
        from email.utils import parsedate_to_datetime
        parsed = parsedate_to_datetime(value)
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
        except ValueError:
            return None


def parse_x_rss_feed(xml_text: str, handle: str, now: datetime | None = None, max_age_hours: int = 24) -> list[dict[str, Any]]:
    """Parse RSS/Atom posts. Exact contract-address matching only; ticker mentions are not enough."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now.astimezone(timezone.utc) - timedelta(hours=max(1, max_age_hours))
    entries = [node for node in root.iter() if node.tag.rsplit("}", 1)[-1].lower() in {"item", "entry"}]
    posts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries[:100]:
        body, link, published_raw = _entry_text(entry)
        published = _parse_published(published_raw)
        if published is None or published < cutoff or published > now.astimezone(timezone.utc) + timedelta(minutes=10):
            continue
        identity = link or body[:300]
        if identity in seen:
            continue
        seen.add(identity)
        addresses = sorted(set(_SOLANA_ADDRESS.findall(body)) | set(_EVM_ADDRESS.findall(body)))
        if not addresses:
            continue
        posts.append({
            "handle": handle.lstrip("@").lower(),
            "url": link,
            "published_at": published.isoformat(),
            "contract_addresses": addresses,
            "text_excerpt": re.sub(r"\s+", " ", body)[:500],
            "disclosure_flag": bool(re.search(r"(?i)\\b(ad|sponsored|paid promotion|partner|affiliate)\\b|广告|赞助|付费推广|合作推广", body)),
        })
    return posts


def _fetch_feed(url: str, timeout: int = 8) -> str:
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
    with urlopen(request, timeout=timeout) as response:
        payload = response.read(1_000_001)
    if len(payload) > 1_000_000:
        raise ValueError("RSS feed exceeds 1 MB safety limit")
    return payload.decode("utf-8", errors="replace")


def collect_x_mentions(
    candidates: list[dict[str, Any]],
    feeds: list[dict[str, str]] | None = None,
    fetcher: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Attach observed X-post references to candidates; never changes recommendation scores."""
    feeds = load_x_watch_feeds() if feeds is None else feeds
    fetcher = fetcher or _fetch_feed
    by_address: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []
    posts_seen = 0
    checked = 0
    for feed in feeds[:30]:
        handle = str(feed.get("handle") or "").lstrip("@").lower()
        url = _safe_feed_url(feed.get("feed_url"))
        if not handle or not url:
            continue
        checked += 1
        try:
            posts = parse_x_rss_feed(fetcher(url), handle)
            posts_seen += len(posts)
            for post in posts:
                for address in post["contract_addresses"]:
                    by_address.setdefault(address.lower(), []).append(post)
        except Exception as exc:
            errors.append(f"{handle}: {type(exc).__name__}: {str(exc)[:120]}")
    matched = 0
    for candidate in candidates:
        address = str(candidate.get("token_address") or "").lower()
        mentions = by_address.get(address, [])
        # Keep only the newest post per watched account for the same token.
        unique: dict[str, dict[str, Any]] = {}
        for post in mentions:
            unique.setdefault(post["handle"], post)
        ordered = sorted(unique.values(), key=lambda x: x.get("published_at") or "", reverse=True)
        matched += len(ordered)
        candidate["x_mention_count"] = len(ordered)
        candidate["x_mention_accounts"] = [post["handle"] for post in ordered]
        candidate["x_mention_posts"] = ordered[:5]
        candidate["x_mention_latest_at"] = ordered[0]["published_at"] if ordered else None
        candidate["x_mention_status"] = "发现精确合约地址提及，需核验账号与资金行为" if ordered else "未发现可匹配的监控账号合约地址提及"
    return {
        "status": "configured" if feeds else "not_configured",
        "feeds_configured": len(feeds),
        "feeds_checked": checked,
        "posts_with_contract_addresses": posts_seen,
        "matched_mentions": matched,
        "errors": errors[:20],
        "note": "仅读取显式配置的公开 RSS 镜像；只按完整合约地址匹配，不按币名/代号猜测；不增加推荐分、不构成买入信号。" if feeds else "未配置 X_WATCH_FEEDS_JSON；没有连接 X 官方 API，也不会伪称已监控推特。",
    }
