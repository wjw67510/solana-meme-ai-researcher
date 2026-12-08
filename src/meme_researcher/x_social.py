from __future__ import annotations

import ipaddress
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
import math
import statistics
from typing import Any, Callable

from meme_researcher.identity import normalize_chain_address, token_identity
from urllib.parse import urlparse
from urllib.request import Request, urlopen

USER_AGENT = "solana-meme-ai-researcher/0.3 (+https://github.com/wjw67510/solana-meme-ai-researcher)"
DEFAULT_X_WATCH_ACCOUNTS = (
    {"handle": "elonmusk", "source_group": "public_figure", "source_role": "公众人物/科技企业家"},
    {"handle": "cz_binance", "source_group": "public_figure", "source_role": "加密行业公众人物"},
    {"handle": "vitalikbuterin", "source_group": "public_figure", "source_role": "以太坊联合创始人"},
    {"handle": "toly", "source_group": "public_figure", "source_role": "Solana 联合创始人"},
    {"handle": "a1lon9", "source_group": "public_figure", "source_role": "Pump.fun 联合创始人"},
    {"handle": "lookonchain", "source_group": "onchain_research", "source_role": "链上数据研究"},
    {"handle": "zachxbt", "source_group": "onchain_research", "source_role": "链上安全调查"},
    {"handle": "jupiterexchange", "source_group": "ecosystem_official", "source_role": "Solana 生态平台"},
    {"handle": "pumpdotfun", "source_group": "ecosystem_official", "source_role": "Solana 发射平台"},
    {"handle": "solana", "source_group": "ecosystem_official", "source_role": "Solana 生态官方账号"},
    {"handle": "solanafndn", "source_group": "ecosystem_official", "source_role": "Solana Foundation"},
    {"handle": "raydium", "source_group": "ecosystem_official", "source_role": "Solana DEX"},
    {"handle": "base", "source_group": "ecosystem_official", "source_role": "Base 生态官方账号"},
    {"handle": "bnbchain", "source_group": "ecosystem_official", "source_role": "BNB Chain 官方账号"},
    {"handle": "four_meme_", "source_group": "ecosystem_official", "source_role": "BNB Chain 发射平台"},
)
DEFAULT_X_WATCH_HANDLES = tuple(item["handle"] for item in DEFAULT_X_WATCH_ACCOUNTS)
_SOLANA_ADDRESS = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")
_EVM_ADDRESS = re.compile(r"(?i)(?<![0-9a-f])0x[0-9a-f]{40}(?![0-9a-f])")
_CASHTAG = re.compile(r"(?<![A-Za-z0-9_])\$([A-Za-z][A-Za-z0-9_]{1,14})\b")
_SIGNAL_PATTERNS = (
    ("warning", re.compile(r"(?i)\b(?:scam|rug(?:pull)?|fraud|avoid|sell|exit|dump|warning|exploit|hacked)\b|跑路|诈骗|避开|卖出|出货|警告")),
    ("new_launch", re.compile(r"(?i)\b(?:new\s+(?:token|coin)|token\s+launch|just\s+launched|launch(?:ed|ing)?|now\s+live|live\s+now|debut(?:ed)?|mint(?:ed)?|deploy(?:ed)?)\b|新币|发行|上线|发射")),
    ("bullish", re.compile(r"(?i)\b(?:bullish|back(?:ing)?|support(?:ing)?|favorite|favourite|buy(?:ing)?|long(?:ing)?|accumulate|holding|gem|undervalued|high.conviction)\b|看好|支持|买入|持有|潜力")),
)


def _classify_post_signal(text: str) -> str | None:
    """Classify only explicit launch, endorsement or warning language."""
    for signal_kind, pattern in _SIGNAL_PATTERNS:
        if pattern.search(str(text or "")):
            return signal_kind
    return None


_CHAIN_HINTS = {
    "solana": re.compile(r"(?i)\b(?:solana|sol)\b|索拉纳"),
    "bsc": re.compile(r"(?i)\b(?:bsc|bnb\s*chain|binance\s*smart\s*chain)\b|币安链"),
    "base": re.compile(r"(?i)\b(?:on\s+base|base\s+(?:chain|network|mainnet))\b"),
    "ethereum": re.compile(r"(?i)\b(?:ethereum|eth(?:ereum)?\s+mainnet)\b|以太坊"),
}


def extract_post_token_refs(body: str, link: str = "") -> list[dict[str, str]]:
    """Extract chain-scoped token references only when the chain is explicit.

    Solana base58 mints are chain-scoped by format. EVM addresses require one
    unambiguous chain hint in the post text or URL path; never guess among EVMs.
    """
    combined = f"{body or ''} {link or ''}"
    refs: dict[tuple[str, str], dict[str, str]] = {}
    for address in _SOLANA_ADDRESS.findall(combined):
        refs[("solana", address)] = {"chain": "solana", "token_address": address}
    evm_addresses = set(_EVM_ADDRESS.findall(combined))
    chain_hints = [chain for chain, pattern in _CHAIN_HINTS.items() if pattern.search(combined)]
    # URL path can provide a precise chain label even when post text is terse.
    path_hints = set()
    for match in re.finditer(r"(?i)(?:dexscreener\.com|birdeye\.so|gmgn\.ai|ave\.ai)/([a-z0-9_-]+)/", combined):
        slug = match.group(1).lower()
        mapped = {"sol": "solana", "solana": "solana", "bsc": "bsc", "bnb": "bsc",
                  "base": "base", "ethereum": "ethereum", "eth": "ethereum"}.get(slug)
        if mapped:
            path_hints.add(mapped)
    explicit_hints = sorted(set(chain_hints) | path_hints)
    if len(explicit_hints) == 1:
        chain = explicit_hints[0]
        for address in evm_addresses:
            refs[(chain, address.lower())] = {"chain": chain, "token_address": address}
    return list(refs.values())


def record_x_launch_leads(posts: list[dict[str, Any]], path: Path, now: datetime | None = None) -> dict[str, int]:
    """Persist fresh public-post token launch leads for the next market-enrichment cycle."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    try:
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        state = raw if isinstance(raw, dict) else {}
    except (OSError, ValueError, TypeError):
        state = {}
    leads = state.get("leads")
    if not isinstance(leads, dict):
        leads = {}
    added = 0
    skipped_ambiguous = 0
    for post in posts:
        if not isinstance(post, dict) or post.get("signal_kind") != "new_launch":
            continue
        token_refs = post.get("token_refs") or []
        if not token_refs:
            if post.get("contract_addresses"):
                skipped_ambiguous += 1
            continue
        published = _parse_published(str(post.get("published_at") or ""))
        if published is None or published > now + timedelta(minutes=10) or published < now - timedelta(hours=48):
            continue
        for ref in token_refs:
            chain = str(ref.get("chain") or "").lower()
            address = str(ref.get("token_address") or "").strip()
            if chain not in {"solana", "bsc", "base", "ethereum"} or not address:
                continue
            identity = token_identity(chain, address)
            key = f"{identity[0]}:{identity[1]}"
            previous = leads.get(key) if isinstance(leads.get(key), dict) else {}
            post_record = {
                "handle": str(post.get("handle") or ""),
                "source_group": str(post.get("source_group") or "custom_watchlist"),
                "source_role": str(post.get("source_role") or "观察名单账号"),
                "post_url": str(post.get("url") or ""),
                "published_at": published.isoformat(),
                "text_excerpt": str(post.get("text_excerpt") or "")[:240],
                "match_confidence": "exact_address_in_public_post",
            }
            post_records = previous.get("posts") if isinstance(previous.get("posts"), list) else []
            if not any(
                isinstance(item, dict) and item.get("post_url") == post_record["post_url"]
                and item.get("handle") == post_record["handle"]
                for item in post_records
            ):
                post_records.append(post_record)
                added += 1
            previous_latest = _parse_published(str(previous.get("last_seen_post_at") or ""))
            latest_published = max(
                (value for value in (previous_latest, published) if value is not None),
                default=published,
            )
            leads[key] = {
                "chain": chain,
                "token_address": address,
                "first_seen_post_at": previous.get("first_seen_post_at") or published.isoformat(),
                "last_seen_post_at": latest_published.isoformat(),
                "posts": post_records[-10:],
            }
    cutoff = now - timedelta(hours=48)
    for key, lead in list(leads.items()):
        if not isinstance(lead, dict):
            leads.pop(key, None)
            continue
        published = _parse_published(str(lead.get("last_seen_post_at") or ""))
        if published is None or published < cutoff:
            leads.pop(key, None)
    if len(leads) > 500:
        ordered = sorted(leads.items(), key=lambda item: str((item[1] or {}).get("last_seen_post_at") or ""))
        leads = dict(ordered[-500:])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps({"schema_version": 1, "leads": leads}, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return {"new_post_leads": added, "tracked_tokens": len(leads), "ambiguous_chain_skipped": skipped_ambiguous}


def load_recent_x_launch_leads(
    path: Path, now: datetime | None = None, max_age_hours: int = 2, limit: int = 50
) -> list[dict[str, Any]]:
    """Load only recent public-post launch leads; post time is not token creation time."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError, TypeError):
        return []
    leads = state.get("leads") if isinstance(state, dict) else {}
    if not isinstance(leads, dict):
        return []
    max_age = max(1, min(48, int(max_age_hours)))
    rows = []
    for lead in leads.values():
        if not isinstance(lead, dict):
            continue
        chain = str(lead.get("chain") or "").lower()
        address = str(lead.get("token_address") or "").strip()
        published = _parse_published(str(lead.get("last_seen_post_at") or ""))
        if chain not in {"solana", "bsc", "base", "ethereum"} or not address or published is None:
            continue
        age_seconds = (now - published).total_seconds()
        if age_seconds < -300 or age_seconds > max_age * 3600:
            continue
        posts = lead.get("posts") if isinstance(lead.get("posts"), list) else []
        latest = max(
            (item for item in posts if isinstance(item, dict)),
            key=lambda item: str(item.get("published_at") or ""),
            default={},
        )
        rows.append({
            "chain": chain,
            "token_address": address,
            "token_name": "Unknown",
            "token_symbol": "N/A",
            "launchpad": "X public-account launch post",
            "launchpad_created_at": None,
            "launchpad_discovered_at": published.isoformat(),
            "launchpad_discovered": True,
            "sources": ["X public-account launch post"],
            "social_signal_kind": "new_launch",
            "social_signal_handle": latest.get("handle"),
            "social_signal_source_role": latest.get("source_role"),
            "social_signal_post_url": latest.get("post_url"),
            "social_signal_excerpt": latest.get("text_excerpt"),
            "social_signal_match_confidence": latest.get("match_confidence"),
            "social_signal_post_published_at": published.isoformat(),
            "social_signal_creation_time_note": "帖子发布时间不是代币创建时间；必须以链上/发射平台创建时间或交易池年龄为准。",
        })
    rows.sort(key=lambda item: item.get("launchpad_discovered_at") or "", reverse=True)
    return rows[:max(0, min(int(limit), 100))]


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
            # Hostnames are administrator-supplied through repository configuration.
            pass
        return url
    except (ValueError, OSError):
        return None


def load_x_watch_feeds(raw: str | None = None) -> list[dict[str, Any]]:
    """Load an explicit public-feed allowlist with account roles; no X credentials."""
    if raw is None:
        rows = [
            {
                **account,
                "feed_url": f"https://hub.slarker.me/twitter/user/{account['handle']}",
                "fallback_urls": [
                    f"https://rsshub.stsecurity.moe/twitter/user/{account['handle']}",
                    f"https://rsshub.rssforever.com/twitter/user/{account['handle']}",
                ],
            }
            for account in DEFAULT_X_WATCH_ACCOUNTS
        ]
        # Repository-configured accounts extend the curated defaults instead of
        # silently replacing all ecosystem and public-figure coverage.
        custom_raw = os.getenv("X_WATCH_FEEDS_JSON")
        if custom_raw:
            try:
                custom_rows = json.loads(custom_raw)
            except (TypeError, ValueError):
                custom_rows = []
            if isinstance(custom_rows, list):
                rows.extend(custom_rows)
    else:
        try:
            rows = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
    if not isinstance(rows, list):
        return []
    feeds: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    allowed_groups = {"ecosystem_official", "public_figure", "onchain_research"}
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
        fallback_urls = []
        for fallback in row.get("fallback_urls") or []:
            safe_fallback = _safe_feed_url(fallback)
            if safe_fallback and safe_fallback != feed_url and safe_fallback not in fallback_urls:
                fallback_urls.append(safe_fallback)
        group = str(row.get("source_group") or "custom_watchlist").strip().lower()
        if group not in allowed_groups:
            group = "custom_watchlist"
        role = re.sub(r"\s+", " ", str(row.get("source_role") or "自定义观察账号").strip())[:100]
        feed_row = {
            "handle": handle,
            "feed_url": feed_url,
            "source_group": group,
            "source_role": role,
            # This only describes local watchlist classification, not X identity verification.
            "identity_status": "watchlist_only_not_verified",
        }
        if fallback_urls:
            feed_row["fallback_urls"] = fallback_urls
        feeds.append(feed_row)
    return feeds


def _entry_text(entry: ET.Element) -> tuple[str, str, str]:
    values: dict[str, str] = {}
    for node in entry.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower()
        if tag in {"title", "description", "summary", "content", "encoded", "published", "updated", "pubdate", "link"}:
            value = (node.attrib.get("href") or "".join(node.itertext())) if tag == "link" else "".join(node.itertext())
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


def parse_x_rss_feed(
    xml_text: str,
    handle: str,
    now: datetime | None = None,
    max_age_hours: int = 24,
    include_text_signals: bool = False,
) -> list[dict[str, Any]]:
    """Parse recent public posts; text-only signals are opt-in and need a cashtag plus explicit intent."""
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
        searchable_text = f"{body} {link}"
        addresses = sorted(set(_SOLANA_ADDRESS.findall(searchable_text)) | set(_EVM_ADDRESS.findall(searchable_text)))
        token_refs = extract_post_token_refs(body, link)
        cashtags = sorted({item.upper() for item in _CASHTAG.findall(body)})
        signal_kind = _classify_post_signal(body)
        if not addresses and not (include_text_signals and cashtags and signal_kind):
            continue
        posts.append({
            "handle": handle.lstrip("@").lower(),
            "url": link,
            "published_at": published.isoformat(),
            "contract_addresses": addresses,
            "token_refs": token_refs,
            "cashtags": cashtags,
            "signal_kind": signal_kind or "contract_mention",
            "text_excerpt": re.sub(r"\s+", " ", body)[:500],
            "disclosure_flag": bool(re.search(r"(?i)\b(ad|sponsored|paid promotion|partner|affiliate)\b|广告|赞助|付费推广|合作推广", body)),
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
    feeds: list[dict[str, Any]] | None = None,
    fetcher: Callable[[str], str] | None = None,
    now: datetime | None = None,
    launch_leads_path: Path | None = None,
) -> dict[str, Any]:
    """Attach exact-address mentions and isolated public-post signals without changing scores."""
    feeds = load_x_watch_feeds() if feeds is None else feeds
    fetcher = fetcher or _fetch_feed
    by_address: dict[str, list[dict[str, Any]]] = {}
    posts_by_symbol: dict[str, list[dict[str, Any]]] = {}
    symbol_candidates: dict[str, list[dict[str, Any]]] = {}
    reserved_symbols = {"USD", "USDT", "USDC", "BTC", "ETH", "SOL", "BNB", "WETH", "WBTC", "DAI"}
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        symbol = str(candidate.get("token_symbol") or candidate.get("symbol") or "").strip().upper()
        if re.fullmatch(r"[A-Z0-9]{2,15}", symbol) and symbol not in reserved_symbols:
            symbol_candidates.setdefault(symbol, []).append(candidate)
    errors: list[str] = []
    posts_seen = 0
    posts_with_intent = 0
    checked = 0
    feeds_successful = 0
    feed_requests_attempted = 0
    fallbacks_used = 0
    for feed in feeds[:30]:
        handle = str(feed.get("handle") or "").lstrip("@").lower()
        primary = _safe_feed_url(feed.get("feed_url"))
        urls = [primary] if primary else []
        for fallback in feed.get("fallback_urls") or []:
            safe_fallback = _safe_feed_url(fallback)
            if safe_fallback and safe_fallback not in urls:
                urls.append(safe_fallback)
        if not handle or not urls:
            continue
        checked += 1
        feed_success = False
        feed_errors = []
        for index, url in enumerate(urls):
            feed_requests_attempted += 1
            try:
                parsed_posts = parse_x_rss_feed(
                    fetcher(url), handle, now=now, include_text_signals=True
                )
                feed_posts = []
                for raw_post in parsed_posts:
                    post = {
                        **raw_post,
                        "source_group": feed.get("source_group") or "custom_watchlist",
                        "source_role": feed.get("source_role") or "自定义观察账号",
                        "identity_status": "watchlist_only_not_verified",
                    }
                    feed_posts.append(post)
                    if post.get("contract_addresses"):
                        posts_seen += 1
                    if post.get("signal_kind") in {"new_launch", "bullish", "warning"}:
                        posts_with_intent += 1
                    for address in post["contract_addresses"]:
                        address_key = address.lower() if address.lower().startswith("0x") else address
                        by_address.setdefault(address_key, []).append(post)
                    if post.get("signal_kind") in {"new_launch", "bullish", "warning"}:
                        for cashtag in post.get("cashtags") or []:
                            if cashtag in symbol_candidates:
                                posts_by_symbol.setdefault(cashtag, []).append(post)
                feed_success = True
                feeds_successful += 1
                if index > 0:
                    fallbacks_used += 1
                break
            except Exception as exc:
                feed_errors.append(f"{url}: {type(exc).__name__}: {str(exc)[:100]}")
        if not feed_success:
            errors.append(f"{handle}: all RSS mirrors failed: {' | '.join(feed_errors[:3])[:240]}")
    launch_lead_summary = (
        record_x_launch_leads(
            [post for posts in by_address.values() for post in posts],
            launch_leads_path,
            now=now,
        )
        if launch_leads_path is not None else
        {"new_post_leads": 0, "tracked_tokens": 0, "ambiguous_chain_skipped": 0}
    )
    feed_quality_status = (
        "not_configured" if not feeds else
        "unavailable" if checked and feeds_successful == 0 else
        "partial" if errors else
        "active"
    )
    matched = 0
    public_signal_matches = 0
    cashtag_signal_matches = 0
    intent_counts = {"new_launch": 0, "bullish": 0, "warning": 0}
    for candidate in candidates:
        address = normalize_chain_address(candidate.get("chain"), candidate.get("token_address"))
        exact_mentions = by_address.get(address, [])
        exact_unique: dict[str, dict[str, Any]] = {}
        for post in exact_mentions:
            enriched = {**post, "match_method": "exact_contract_address", "match_confidence": "exact_address_match"}
            handle = post["handle"]
            previous = exact_unique.get(handle)
            if previous is None or str(post.get("published_at") or "") > str(previous.get("published_at") or ""):
                exact_unique[handle] = enriched
        ordered_exact = sorted(exact_unique.values(), key=lambda x: x.get("published_at") or "", reverse=True)
        matched += len(ordered_exact)
        disclosed_accounts = sorted({
            post["handle"] for post in exact_mentions if post.get("disclosure_flag") is True
        })
        latest_unmarked_accounts = [
            post["handle"] for post in ordered_exact if post.get("disclosure_flag") is not True
        ]
        unmarked_accounts = [
            handle for handle in latest_unmarked_accounts if handle not in set(disclosed_accounts)
        ]
        candidate["x_mention_count"] = None if feed_quality_status in {"unavailable", "not_configured"} else len(ordered_exact)
        candidate["x_mention_accounts"] = [post["handle"] for post in ordered_exact]
        candidate["x_mention_posts"] = ordered_exact[:5]
        candidate["x_mention_latest_at"] = ordered_exact[0]["published_at"] if ordered_exact else None
        candidate["x_mention_disclosure_accounts"] = disclosed_accounts
        candidate["x_mention_quality"] = {
            "status": ("source_unavailable" if feed_quality_status == "unavailable" else "not_configured" if feed_quality_status == "not_configured" else "partial_coverage_with_mentions" if feed_quality_status == "partial" and ordered_exact else "partial_coverage_no_exact_mentions" if feed_quality_status == "partial" else "exact_contract_mentions_observed" if ordered_exact else "no_exact_contract_mention"),
            "source_status": feed_quality_status,
            "coverage_note": "全部 RSS 镜像失败或未配置时，提及数量为未知而不是0；部分源失败时只代表成功来源覆盖范围。" if feed_quality_status in {"unavailable", "not_configured", "partial"} else "所有配置的监控源均成功读取。",
            "matched_watchlist_accounts": None if feed_quality_status in {"unavailable", "not_configured"} else len(ordered_exact),
            "disclosure_flagged_accounts": len(disclosed_accounts),
            "accounts_without_detected_disclosure_marker": len(unmarked_accounts),
            "disclosure_flagged_handles": disclosed_accounts,
            "unmarked_handles": unmarked_accounts,
            "latest_post_unmarked_handles": latest_unmarked_accounts,
            "disclosure_scope": "all_matching_posts_in_current_monitoring_window",
            "community_activity_verified": False,
            "note": "只代表配置的公开监控账号发布过精确合约地址提及；未检测到广告标记不等于自然推荐，也不证明项目社区真实活跃或账号与项目方有关。",
        }
        candidate["x_mention_status"] = "发现精确合约地址提及，需核验账号身份、披露信息与资金行为" if ordered_exact else "未发现可匹配的监控账号合约地址提及"

        symbol = str(candidate.get("token_symbol") or candidate.get("symbol") or "").strip().upper()
        symbol_rows = symbol_candidates.get(symbol, [])
        symbol_posts = posts_by_symbol.get(symbol, []) if len(symbol_rows) == 1 else []
        signal_by_url: dict[str, dict[str, Any]] = {}
        for post in exact_mentions:
            if post.get("signal_kind") in {"new_launch", "bullish", "warning"}:
                enriched = {**post, "match_method": "exact_contract_address", "match_confidence": "exact_address_match"}
                identity = str(post.get("url") or f"{post.get('handle')}:{post.get('published_at')}")
                signal_by_url[identity] = enriched
        for post in symbol_posts:
            enriched = {
                **post,
                "matched_symbol": symbol,
                "match_method": "unique_cashtag_plus_explicit_language",
                "match_confidence": "medium_cashtag_match",
            }
            identity = str(post.get("url") or f"{post.get('handle')}:{post.get('published_at')}")
            signal_by_url.setdefault(identity, enriched)
        signal_posts = sorted(signal_by_url.values(), key=lambda x: x.get("published_at") or "", reverse=True)
        public_signal_matches += len(signal_posts)
        cashtag_signal_matches += sum(
            1 for post in signal_posts if post.get("match_method") == "unique_cashtag_plus_explicit_language"
        )
        for post in signal_posts:
            if post.get("signal_kind") in intent_counts:
                intent_counts[post["signal_kind"]] += 1
        candidate["x_public_signal_count"] = None if feed_quality_status in {"unavailable", "not_configured"} else len(signal_posts)
        candidate["x_public_signal_posts"] = signal_posts[:8]
        candidate["x_public_signal_accounts"] = sorted({post["handle"] for post in signal_posts})
        candidate["x_public_signal_status"] = (
            "source_unavailable" if feed_quality_status in {"unavailable", "not_configured"} else
            "发现公开账号明确发行/看好/风险动态，需独立核实" if signal_posts else
            "本轮未发现可匹配的明确发行/看好/风险动态"
        )
    return {
        "status": (
            "not_configured" if not feeds else
            "unavailable" if checked and feeds_successful == 0 else
            "partial" if errors else
            "connected_with_fallbacks" if fallbacks_used else
            "active"
        ),
        "feeds_succeeded": feeds_successful,
        "feeds_configured": len(feeds),
        "feeds_checked": checked,
        "feeds_successful": feeds_successful,
        "feed_requests_attempted": feed_requests_attempted,
        "fallbacks_used": fallbacks_used,
        "posts_with_contract_addresses": posts_seen,
        "posts_with_action_language": posts_with_intent,
        "matched_mentions": matched,
        "public_signal_matches": public_signal_matches,
        "cashtag_signal_matches": cashtag_signal_matches,
        "signal_counts": intent_counts,
        "launch_lead_queue": launch_lead_summary,
        "watchlist_groups": {
            group: sum(1 for feed in feeds if feed.get("source_group") == group)
            for group in ("ecosystem_official", "public_figure", "onchain_research", "custom_watchlist")
        },
        "watchlist_accounts": [
            {"handle": feed.get("handle"), "source_group": feed.get("source_group", "custom_watchlist"),
             "source_role": feed.get("source_role", "自定义观察账号"),
             "identity_status": "watchlist_only_not_verified"}
            for feed in feeds
        ],
        "errors": errors[:20],
        "note": "旧版完整合约地址提及统计与推荐评分保持不变。新增动态线索仅接受完整合约地址，或唯一候选代号的$CASHTAG加明确发行/看好/风险措辞；不按普通币名猜测，不增加推荐分，不构成买入信号。名单分类不是X认证，RSS镜像可能延迟、限流或漏报；未连接X官方API。" if feeds else "没有可用 X RSS 监控源；未连接 X 官方 API。",
    }


def _valid_price(value: Any) -> float | None:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if math.isfinite(price) and price > 0 else None


def summarize_x_account_performance(posts: dict[str, Any]) -> list[dict[str, Any]]:
    """Aggregate observed forward returns by source account; small samples stay unranked."""
    grouped: dict[str, dict[str, list[float]]] = {}
    post_counts: dict[str, int] = {}
    for record in posts.values():
        if not isinstance(record, dict):
            continue
        handle = str(record.get("handle") or "").lower()
        if not handle:
            continue
        post_counts[handle] = post_counts.get(handle, 0) + 1
        grouped.setdefault(handle, {})
        for horizon, observation in (record.get("forward_returns") or {}).items():
            if not isinstance(observation, dict):
                continue
            # Return percentages can be negative, so parse separately from prices.
            try:
                value = float(observation.get("return_pct"))
            except (TypeError, ValueError):
                continue
            if math.isfinite(value):
                grouped[handle].setdefault(horizon, []).append(value)
    output: list[dict[str, Any]] = []
    for handle, horizons in grouped.items():
        metrics: dict[str, Any] = {}
        for horizon in ("5m", "15m", "60m", "360m", "1440m"):
            values = horizons.get(horizon, [])
            metrics[horizon] = {
                "sample_count": len(values),
                "average_return_pct": round(sum(values) / len(values), 4) if values else None,
                "positive_rate_pct": round(sum(value > 0 for value in values) / len(values) * 100, 2) if values else None,
                "median_return_pct": round(statistics.median(values), 4) if values else None,
            }
        sample_1h = metrics["60m"]["sample_count"]
        output.append({
            "handle": handle,
            "tracked_post_count": post_counts.get(handle, 0),
            "status": "可观察（至少5个+1h样本）" if sample_1h >= 5 else "样本不足（少于5个+1h样本）",
            "horizons": metrics,
        })
    return sorted(output, key=lambda row: (
        row["horizons"]["60m"]["sample_count"] >= 5,
        row["horizons"]["60m"]["average_return_pct"] if row["horizons"]["60m"]["average_return_pct"] is not None else -1e9,
        row["horizons"]["60m"]["sample_count"],
    ), reverse=True)


def load_x_followup_targets(
    path: Path,
    limit: int = 8,
    now: datetime | None = None,
) -> list[dict[str, str]]:
    """Return unique tracked token identities still inside the 24h post window."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError, TypeError):
        return []
    posts = state.get("posts") if isinstance(state, dict) else {}
    if not isinstance(posts, dict):
        return []
    targets: dict[tuple[str, str], dict[str, str]] = {}
    for record in posts.values():
        if not isinstance(record, dict):
            continue
        chain = str(record.get("chain") or "").lower()
        address = str(record.get("token_address") or "").strip()
        published = _parse_published(str(record.get("post_published_at") or ""))
        forward = record.get("forward_returns") or {}
        if not chain or not address or published is None:
            continue
        try:
            baseline_started = datetime.fromisoformat(str(record.get("first_observed_at") or "").replace("Z", "+00:00"))
            if baseline_started.tzinfo is None:
                baseline_started = baseline_started.replace(tzinfo=timezone.utc)
            baseline_started = baseline_started.astimezone(timezone.utc)
        except (TypeError, ValueError):
            baseline_started = published
        if now - baseline_started > timedelta(hours=24) or "1440m" in forward:
            continue
        key = token_identity(chain, address)
        targets.setdefault(key, {"chain": chain, "token_address": address})
    return list(targets.values())[:max(0, min(int(limit), 50))]


def update_x_post_performance(
    candidates: list[dict[str, Any]],
    path: Path,
    now: datetime | None = None,
    price_updates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Track returns from the first scanner observation after an X post.

    This deliberately does not fabricate a price at the post timestamp. It stores
    the first observed market price as the baseline and measures later snapshots
    against that baseline.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError, TypeError):
        state = {}
    posts = state.get("posts") if isinstance(state, dict) else {}
    if not isinstance(posts, dict):
        posts = {}
    matched_records = 0
    observations_added = 0
    followup_updates_applied = 0

    def add_price_observation(record: dict[str, Any], price: float | None, published: datetime | None) -> None:
        nonlocal observations_added
        if price is None:
            return
        if _valid_price(record.get("first_observed_price_usd")) is None:
            record["first_observed_at"] = now.isoformat()
            record["first_observed_price_usd"] = price
            if published is not None:
                record["observation_delay_minutes"] = round(max(0.0, (now - published).total_seconds() / 60), 2)
        observations = record.setdefault("observations", [])
        if not observations or observations[-1].get("observed_at") != now.isoformat():
            observations.append({"observed_at": now.isoformat(), "price_usd": price})
            observations[:] = observations[-120:]
            observations_added += 1
        baseline = _valid_price(record.get("first_observed_price_usd"))
        if baseline is not None:
            try:
                first_seen = datetime.fromisoformat(record["first_observed_at"])
                if first_seen.tzinfo is None:
                    first_seen = first_seen.replace(tzinfo=timezone.utc)
                elapsed = (now - first_seen.astimezone(timezone.utc)).total_seconds() / 60
            except (KeyError, TypeError, ValueError):
                return
            forward = record.setdefault("forward_returns", {})
            for target in (5, 15, 60, 360, 1440):
                label = f"{target}m"
                if elapsed >= target and label not in forward:
                    forward[label] = {
                        "observed_at": now.isoformat(),
                        "observed_after_baseline_minutes": round(elapsed, 2),
                        "price_usd": price,
                        "return_pct": round((price / baseline - 1) * 100, 4),
                    }

    # First register any newly observed exact-contract posts.
    for candidate in candidates:
        address = str(candidate.get("token_address") or "").strip()
        chain = str(candidate.get("chain") or "").lower()
        price = _valid_price(candidate.get("price_usd"))
        for post in candidate.get("x_mention_posts") or []:
            handle = str(post.get("handle") or "").lower()
            post_url = str(post.get("url") or "").strip()
            published = _parse_published(str(post.get("published_at") or ""))
            if not address or not chain or not handle or not post_url or published is None:
                continue
            key = "|".join((*token_identity(chain, address), handle, post_url))
            record = posts.get(key)
            if not isinstance(record, dict):
                record = {
                    "chain": chain,
                    "token_address": address,
                    "handle": handle,
                    "post_url": post_url,
                    "post_published_at": published.isoformat(),
                    "first_observed_at": now.isoformat(),
                    "first_observed_price_usd": None,
                    "observation_delay_minutes": round(max(0.0, (now - published).total_seconds() / 60), 2),
                    "baseline_semantics": "first scanner observation after post; not the price at post time",
                    "observations": [],
                    "forward_returns": {},
                }
                posts[key] = record
            add_price_observation(record, price, published)
            matched_records += 1

    # Recheck tracked tokens even after they disappear from the current discovery feeds.
    # This avoids silently dropping forward outcomes when a token leaves a "latest" list.
    for update in price_updates or []:
        chain = str(update.get("chain") or "").lower()
        address = str(update.get("token_address") or "").strip()
        price = _valid_price(update.get("price_usd"))
        if not chain or not address or price is None:
            continue
        matched = False
        for record in posts.values():
            if not isinstance(record, dict):
                continue
            if str(record.get("chain") or "").lower() != chain:
                continue
            if normalize_chain_address(chain, record.get("token_address")) != normalize_chain_address(chain, address):
                continue
            published = _parse_published(str(record.get("post_published_at") or ""))
            add_price_observation(record, price, published)
            matched = True
        if matched:
            followup_updates_applied += 1

    for candidate in candidates:
        address = str(candidate.get("token_address") or "").strip()
        chain = str(candidate.get("chain") or "").lower()
        candidate_records: list[dict[str, Any]] = []
        for post in candidate.get("x_mention_posts") or []:
            handle = str(post.get("handle") or "").lower()
            post_url = str(post.get("url") or "").strip()
            key = "|".join((*token_identity(chain, address), handle, post_url))
            record = posts.get(key)
            if not isinstance(record, dict):
                continue
            candidate_records.append({
                "handle": handle,
                "post_url": post_url,
                "post_published_at": record.get("post_published_at"),
                "first_observed_at": record.get("first_observed_at"),
                "observation_delay_minutes": record.get("observation_delay_minutes"),
                "first_observed_price_usd": record.get("first_observed_price_usd"),
                "forward_returns": record.get("forward_returns", {}),
                "baseline_semantics": record.get("baseline_semantics"),
            })
        candidate["x_post_performance"] = candidate_records
    if len(posts) > 1000:
        ordered = sorted(posts.items(), key=lambda item: str((item[1] or {}).get("first_observed_at") or ""))
        posts = dict(ordered[-1000:])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps({"schema_version": 1, "posts": posts}, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return {
        "status": "tracking" if matched_records else "no_matched_posts",
        "matched_post_records": matched_records,
        "new_price_observations": observations_added,
        "followup_price_updates_applied": followup_updates_applied,
        "tracked_posts_total": len(posts),
        "account_performance": summarize_x_account_performance(posts),
        "baseline_note": "收益以首次扫描观察价为基准，不是推文发布时间的历史成交价；缺少价格时不计算。",
    }
