from typing import Any
from datetime import datetime, timezone
import math
import re


def _num(value: Any) -> float:
    try:
        number = float(value) if value not in (None, "") else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if math.isfinite(number) else 0.0



def _finite_number(value: Any) -> float | None:
    """Parse an explicitly supplied finite number; never coerce malformed data to zero."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


MAX_RECOMMENDATION_AGE_HOURS = 12.0

def classify_old_coin_pump_watch(x: dict[str, Any]) -> dict[str, Any]:
    """Classify older active tokens separately from early-launch discovery."""
    ages = [_finite_number(x.get(k)) for k in ("token_age_hours", "pool_age_hours", "ave_listing_age_hours")]
    ages = [v for v in ages if v is not None and v >= 0]
    age = max(ages) if ages else None
    volume = _finite_number(x.get("volume_24h_usd"))
    holders = _finite_number(x.get("holders", x.get("holder_count")))
    buys, sells = _finite_number(x.get("buys_24h")), _finite_number(x.get("sells_24h"))
    tx = _finite_number(x.get("tx_count_24h"))
    if tx is None and buys is not None and sells is not None: tx = buys + sells
    active = volume is not None and volume >= 50_000 and ((holders is not None and holders >= 100) or (tx is not None and tx >= 100))
    eligible = age is not None and age > MAX_RECOMMENDATION_AGE_HOURS and active
    return {"eligible": eligible, "age_hours": age, "label": "老币二波异动" if eligible else None}



def _verified_candidate_age_hours(x: dict[str, Any]) -> float | None:
    """Use the oldest provider-reported age so a newer pool cannot disguise an older token."""
    ages = []
    for key in ("pool_age_hours", "ave_listing_age_hours"):
        value = _finite_number(x.get(key))
        if value is not None and value >= 0:
            ages.append(value)
    return max(ages) if ages else None


def _invalid_numeric_observations(x: dict[str, Any]) -> list[str]:
    """Hard-block malformed or impossible supplied market metrics from recommendation."""
    blockers: list[str] = []
    if x.get("ave_price_change_24h_invalid") is True:
        blockers.append("数据质量硬拦截：AVE 曾返回格式无效的24小时价格变化，不能用其他来源的数值掩盖该异常")
    change_24h = _finite_number(x.get("price_change_24h_pct"))
    if change_24h is None:
        change_24h = _finite_number(x.get("ave_price_change_24h_pct"))
    liquidity = _finite_number(x.get("liquidity_usd"))
    if change_24h is not None and abs(change_24h) > 100_000 and liquidity is not None and liquidity < 10_000:
        blockers.append("数据质量硬拦截：24小时涨幅超过100,000%且流动性低于$10,000，疑似异常报价/刷量数据")
    nonnegative_fields = {
        "pool_age_hours": "交易池年龄",
        "ave_listing_age_hours": "AVE代币上架年龄",
        "liquidity_usd": "流动性",
        "volume_24h_usd": "24小时成交量",
        "buys_24h": "24小时买入笔数",
        "sells_24h": "24小时卖出笔数",
        "buys_5m": "5分钟买入笔数",
        "sells_5m": "5分钟卖出笔数",
        "buyers_5m": "5分钟独立买家数",
        "sellers_5m": "5分钟独立卖家数",
        "buys_15m": "15分钟买入笔数",
        "sells_15m": "15分钟卖出笔数",
        "buyers_15m": "15分钟独立买家数",
        "sellers_15m": "15分钟独立卖家数",
        "volume_5m_usd": "5分钟成交额",
        "volume_15m_usd": "15分钟成交额",
    }
    for key, label in nonnegative_fields.items():
        raw = x.get(key)
        if raw is None:
            continue
        number = _finite_number(raw)
        if number is None or number < 0:
            blockers.append(f"数据质量硬拦截：{label}数值无效或为负数，不能用于推荐")
    integer_count_fields = {
        "buys_24h": "24小时买入笔数",
        "sells_24h": "24小时卖出笔数",
        "buys_5m": "5分钟买入笔数",
        "sells_5m": "5分钟卖出笔数",
        "buyers_5m": "5分钟独立买家数",
        "sellers_5m": "5分钟独立卖家数",
        "buys_15m": "15分钟买入笔数",
        "sells_15m": "15分钟卖出笔数",
        "buyers_15m": "15分钟独立买家数",
        "sellers_15m": "15分钟独立卖家数",
    }
    for key, label in integer_count_fields.items():
        raw = x.get(key)
        if raw is None:
            continue
        number = _finite_number(raw)
        if number is None or number < 0 or not number.is_integer():
            blockers.append(f"数据质量硬拦截：{label}数值无效（笔数/人数必须为非负整数），不能用于推荐")
    for key, label in (
        ("price_change_5m_pct", "5分钟价格变化"),
        ("price_change_15m_pct", "15分钟价格变化"),
        ("price_change_1h_pct", "1小时价格变化"),
        ("price_change_24h_pct", "24小时价格变化"),
        ("ave_price_change_24h_pct", "AVE 24小时价格变化"),
    ):
        raw = x.get(key)
        if raw is not None and _finite_number(raw) is None:
            blockers.append(f"数据质量硬拦截：{label}不是有效有限数值，不能当作0处理")
    for key, label in (
        ("gmgn_rug_ratio", "GMGN Rug风险比例"),
        ("gmgn_top10_holder_rate", "GMGN前10持有人比例"),
        ("gmgn_dev_team_hold_rate", "GMGN开发团队持仓比例"),
        ("gmgn_insider_rate", "GMGN内幕交易比例"),
        ("gmgn_bundler_rate", "GMGN Bundler比例"),
    ):
        raw = x.get(key)
        if raw is None:
            continue
        number = _finite_number(raw)
        if number is None or not 0 <= number <= 1:
            blockers.append(f"数据质量硬拦截：{label}超出有效范围或格式无效")
    return blockers


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return math.isfinite(float(value)) and value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return False


def _short_window_signal(x: dict[str, Any]) -> dict[str, Any]:
    """Prefer the strongest observed 5m/15m signal; never infer missing values."""
    observations = []
    windows = (
        ("5分钟", "buys_5m", "sells_5m", "buyers_5m", "sellers_5m", "price_change_5m_pct"),
        ("15分钟", "buys_15m", "sells_15m", "buyers_15m", "sellers_15m", "price_change_15m_pct"),
    )
    for label, buy_key, sell_key, buyer_key, seller_key, change_key in windows:
        # A window is usable only when every count is explicitly supplied.
        # Partial provider payloads must not become zero-buy/zero-sell evidence.
        has_data = all(key in x and x.get(key) is not None for key in (buy_key, sell_key, buyer_key, seller_key))
        if not has_data:
            continue
        buys, sells = _num(x.get(buy_key)), _num(x.get(sell_key))
        buyers, sellers = _num(x.get(buyer_key)), _num(x.get(seller_key))
        trades = buys + sells
        ratio = buys / trades if trades else 0.0
        min_trades, min_buyers, min_ratio = (3, 2, 0.60) if label == "5分钟" else (8, 4, 0.55)
        observations.append({
            "window": label, "available": True,
            "buys": int(buys), "sells": int(sells),
            "buyers": int(buyers), "sellers": int(sellers),
            "buy_pressure_pct": round(ratio * 100, 1),
            "buyer_seller_ratio": round(buyers / sellers, 2) if sellers else None,
            "positive": trades >= min_trades and buyers >= min_buyers and ratio >= min_ratio,
            "price_change_pct": _num(x.get(change_key)) if x.get(change_key) is not None else None,
        })
    if observations:
        positive = [item for item in observations if item["positive"]]
        return positive[0] if positive else observations[0]
    return {
        "window": "暂无", "available": False, "buys": None, "sells": None,
        "buyers": None, "sellers": None, "buy_pressure_pct": None,
        "buyer_seller_ratio": None, "positive": False, "price_change_pct": None,
    }


def _critical_security_blockers(x: dict[str, Any]) -> list[str]:
    """Return hard-stop blockers only for explicit, high-confidence security evidence."""
    blockers: list[str] = []
    hp = x.get("honeypot_is_result") if isinstance(x.get("honeypot_is_result"), dict) else {}
    if hp.get("is_honeypot") is True or _truthy(x.get("ave_honeypot")) or _truthy(x.get("gmgn_is_honeypot")):
        blockers.append("安全硬拦截：至少一个来源明确检测到 Honeypot")
    permissions = x.get("ave_permissions") if isinstance(x.get("ave_permissions"), dict) else {}
    if _truthy(x.get("evm_proxy_detected")) and not _truthy(x.get("evm_proxy_implementation_verified")):
        blockers.append("安全硬拦截：检测到 EVM 代理合约，但代理实现与管理员权限尚未独立验证")
    permission_labels = {
        "cannot_buy": "合约标记无法买入",
        "cannot_sell_all": "合约标记无法全部卖出",
        "has_black_method": "合约具有黑名单/限制交易方法",
        "hidden_owner": "检测到隐藏所有者权限",
        "can_take_back_ownership": "所有权可能被重新夺回",
        "selfdestruct": "合约具有自毁能力",
        "has_mint_method": "合约仍具有额外增发能力",
    }
    for key, label in permission_labels.items():
        if _truthy(permissions.get(key)):
            blockers.append(f"安全硬拦截：{label}")
    if x.get("rugcheck_mint_authority") not in (None, ""):
        blockers.append("安全硬拦截：Solana Mint Authority 仍存在")
    if x.get("rugcheck_freeze_authority") not in (None, ""):
        blockers.append("安全硬拦截：Solana Freeze Authority 仍存在")
    if _truthy(x.get("rugcheck_metadata_mutable")):
        blockers.append("安全硬拦截：Solana Metadata 仍可修改")

    # AVE's normalized score is a hard stop at 65/100. Accept either the
    # normalized percent field or a raw 0..1 / 0..100 score, without defaulting
    # missing data to zero.
    score = _finite_number(x.get("ave_risk_score_pct"))
    if score is None:
        raw_score = _finite_number(x.get("ave_risk_score"))
        if raw_score is not None:
            score = raw_score * 100 if 0 <= raw_score <= 1 else raw_score
    if score is not None and score >= 65:
        blockers.append(f"安全硬拦截：AVE风险评分达到{score:.1f}/100（硬阈值65）")
    # Provider summaries are human-readable; match only explicit danger labels,
    # not generic warnings such as low liquidity or incomplete LP-lock coverage.
    danger_terms = (
        "honeypot", "cannot sell", "cannot buy", "cannot_sell", "cannot_buy",
        "无法卖", "不能卖", "无法买", "不能买", "黑名单", "blacklist",
        "不可转让", "non-transferable", "non_transferable", "未知 token-2022 扩展类型", "transfer_hook_upgradable", "transfer hook", "permanent delegate", "defaultaccountstate 为 frozen", "pausable 扩展", "privilege_withdraw", "selfdestruct", "self-destruct",
        "隐藏所有者", "hidden owner", "夺回所有权", "take back ownership",
        "mint authority 仍存在", "freeze authority 仍存在",
        "未验证合约源码", "未验证源码开放状态",
        "高风险", "critical", "danger",
    )
    seen = set(blockers)
    for flag in list(x.get("risk_flags") or []) + list(x.get("ave_risk_flags") or []):
        message = str(flag or "").strip()
        lowered = message.lower()
        if message and any(term in lowered for term in danger_terms):
            blocker = f"安全硬拦截：{message[:180]}"
            if blocker not in seen:
                blockers.append(blocker)
                seen.add(blocker)
    return blockers



def _liquidity_exit_control_blockers(x: dict[str, Any]) -> list[str]:
    """Require explicit evidence that the pool's LP position is not freely withdrawable."""
    blockers: list[str] = []
    chain = str(x.get("chain") or "").lower()
    ave_raw = x.get("ave_lp_locked_pct")
    try:
        ave_locked_pct = float(ave_raw) if ave_raw not in (None, "") else None
    except (TypeError, ValueError, OverflowError):
        ave_locked_pct = None
    if ave_locked_pct is not None and (not math.isfinite(ave_locked_pct) or not 0 <= ave_locked_pct <= 100):
        blockers.append("流动性硬拦截：AVE LP锁仓比例格式无效")
        ave_locked_pct = None
    if ave_locked_pct is not None and ave_locked_pct < 90:
        blockers.append(f"流动性硬拦截：AVE LP锁仓比例仅 {ave_locked_pct:.1f}%，低于90%严格门槛")
    if chain == "solana":
        raw = x.get("rugcheck_lp_locked_pct")
        try:
            locked_pct = float(raw) if raw not in (None, "") else None
        except (TypeError, ValueError, OverflowError):
            locked_pct = None
        if locked_pct is None or not math.isfinite(locked_pct) or not 0 <= locked_pct <= 100:
            blockers.append("流动性硬拦截：Solana RugCheck LP 锁仓比例未知/无效，无法排除创建者撤池风险")
        elif locked_pct < 90:
            blockers.append(f"流动性硬拦截：Solana RugCheck LP 锁仓比例仅 {locked_pct:.1f}%，低于90%严格门槛")
    elif chain in {"bsc", "base", "ethereum"}:
        analysis = x.get("goplus_lp_holder_analysis")
        analysis = analysis if isinstance(analysis, dict) else {}
        raw = analysis.get("locked_lp_share_pct")
        try:
            locked_pct = float(raw) if raw not in (None, "") else None
        except (TypeError, ValueError, OverflowError):
            locked_pct = None
        coverage_complete = analysis.get("lock_coverage_complete") is True
        if not coverage_complete or locked_pct is None or not math.isfinite(locked_pct) or not 0 <= locked_pct <= 100:
            blockers.append("流动性硬拦截：EVM LP 持有人锁仓覆盖不完整或比例未知，无法排除撤池风险")
        elif locked_pct < 90:
            blockers.append(f"流动性硬拦截：EVM 已确认锁定的 LP 份额仅 {locked_pct:.1f}%，低于90%严格门槛")
    else:
        blockers.append("流动性硬拦截：链类型未知，无法验证 LP 提取控制权")

    creator_pct = x.get("ave_creator_percent")
    try:
        creator_pct = float(creator_pct) if creator_pct not in (None, "") else None
    except (TypeError, ValueError, OverflowError):
        creator_pct = None
    if creator_pct is not None and math.isfinite(creator_pct) and creator_pct >= 10:
        blockers.append(f"持仓集中度硬拦截：创建者持仓达到 {creator_pct:.1f}%（门槛10%）")

    top10_pct = x.get("ave_top10_holder_percent")
    try:
        top10_pct = float(top10_pct) if top10_pct not in (None, "") else None
    except (TypeError, ValueError, OverflowError):
        top10_pct = None
    if top10_pct is None:
        top10_pct = x.get("top10_holder_percent")
        try:
            top10_pct = float(top10_pct) if top10_pct not in (None, "") else None
        except (TypeError, ValueError, OverflowError):
            top10_pct = None
    if top10_pct is not None and math.isfinite(top10_pct) and top10_pct > 50:
        blockers.append(f"持仓集中度硬拦截：前10持有人合计达到 {top10_pct:.1f}%（门槛50%）")
    return blockers

def _blocker_categories(objections: list[str]) -> list[str]:
    """Group blocker explanations for diagnostics; counts are token counts, not probabilities."""
    rules = (
        ("security", ("安全", "合约", "权限", "honeypot", "源码", "authority", "token-2022", "holder")),
        ("pool_age", ("池龄", "交易池创建", "交易池已创建", "早期新币", "超过2小时")),
        ("liquidity", ("流动性",)),
        ("volume", ("成交量", "成交额", "换手")),
        ("trading_activity", ("交易活跃", "买卖", "笔数")),
        ("short_window", ("5分钟", "15分钟", "独立买家", "买盘")),
        ("sell_pressure", ("卖压", "卖出", "卖家", "抛售")),
        ("volatility", ("价格波动", "回撤", "崩盘", "过热", "下跌")),
        ("wallet_flow", ("钱包", "创建者", "资金来源", "早期买家")),
        ("multi_source", ("多源", "来源交叉", "数据源")),
    )
    found = set()
    for objection in objections:
        message = str(objection or "").lower()
        for category, terms in rules:
            if any(term in message for term in terms):
                found.add(category)
    if objections and not found:
        found.add("other")
    return sorted(found)


def _creator_funding_blockers(x: dict[str, Any]) -> list[str]:
    """Hard-block repeated direct creator funding of first-five-minute buyers."""
    flow = x.get("wallet_flow") if isinstance(x.get("wallet_flow"), dict) else {}
    behavior = flow.get("wallet_behavior") if isinstance(flow.get("wallet_behavior"), dict) else {}
    if flow.get("status") != "observed" or behavior.get("funding_link_status") != "observed":
        return []
    raw_wallets = behavior.get("creator_funded_early_buyers")
    if not isinstance(raw_wallets, list):
        return []
    wallets = {
        str(value).strip()
        for value in raw_wallets
        if isinstance(value, str) and value.strip()
    }
    if len(wallets) < 2:
        return []
    return [
        f"创建者资金关联拦截：已观察到创建者在链上直接向{len(wallets)}个前5分钟买家钱包转账；资金关联需人工核验，不能单凭转账认定同一控制人"
    ]


def _shared_project_funder_cluster_blockers(x: dict[str, Any]) -> list[str]:
    """Block only positively labelled project-controlled funders linked to early buyers.

    Shared funding alone is not proof of common control. Unknown services, exchanges,
    bridges, routers and market makers remain observation-only unless independently
    labelled as project/creator/developer-controlled.
    """
    flow = x.get("wallet_flow") if isinstance(x.get("wallet_flow"), dict) else {}
    if flow.get("status") != "observed":
        return []
    behavior = flow.get("wallet_behavior") if isinstance(flow.get("wallet_behavior"), dict) else {}
    clusters = behavior.get("shared_funder_early_buyer_clusters")
    if not isinstance(clusters, dict):
        return []
    labels = flow.get("known_funder_labels")
    if not isinstance(labels, dict):
        labels = x.get("known_funder_labels") if isinstance(x.get("known_funder_labels"), dict) else {}
    try:
        early_count = _finite_number(behavior.get("early_buyer_wallets_in_first_5m"))
    except (TypeError, ValueError, OverflowError):
        early_count = None
    trusted_project_labels = {
        "creator", "project", "project_wallet", "developer",
        "team", "launch_wallet", "insider",
    }
    blockers: list[str] = []
    for funder, raw_wallets in clusters.items():
        if not isinstance(raw_wallets, list):
            continue
        wallets = {
            str(value).strip()
            for value in raw_wallets
            if isinstance(value, str) and value.strip()
        }
        label = str(labels.get(str(funder)) or "").strip().lower().replace("-", "_").replace(" ", "_")
        if label not in trusted_project_labels:
            continue
        share = len(wallets) / early_count if early_count is not None and early_count > 0 else None
        if len(wallets) >= 3 or (len(wallets) >= 2 and share is not None and share >= 0.5):
            suffix = f"（占已观察首5分钟买家{share:.0%}）" if share is not None else ""
            blockers.append(
                f"共同资金来源拦截：已标记为项目相关的资金钱包关联{len(wallets)}个早期买家{suffix}；"
                "资金关联不等于同一控制人，需人工核验"
            )
    return blockers



def _early_wallet_entry_signal(wallet_flow: Any, use_rolling: bool = False) -> dict[str, Any]:
    """Find the earliest credible buy-side formation from fresh launch or rolling swaps."""
    flow = wallet_flow if isinstance(wallet_flow, dict) else {}
    window_key = "rolling_windows" if use_rolling else "windows"
    windows = flow.get(window_key) if isinstance(flow.get(window_key), dict) else {}
    freshness_blockers: list[str] = []
    if use_rolling:
        latest = _finite_number(flow.get("latest_observed_trade_timestamp"))
        now_ts = datetime.now(timezone.utc).timestamp()
        if latest is None or latest > now_ts + 60 or now_ts - latest > 300:
            freshness_blockers.append("当前滚动钱包成交样本已过期或缺少最新成交时间戳")
    best: dict[str, Any] | None = None
    for key, label in (("1m", "1分钟"), ("3m", "3分钟"), ("5m", "5分钟")):
        row = windows.get(key)
        if not isinstance(row, dict):
            continue
        names = ("buy_transactions", "sell_transactions", "independent_buyers", "independent_sellers")
        values = {name: _finite_number(row.get(name)) for name in names}
        if any(value is None or value < 0 or not float(value).is_integer() for value in values.values()):
            continue
        buys = int(values["buy_transactions"])
        sells = int(values["sell_transactions"])
        buyers = int(values["independent_buyers"])
        sellers = int(values["independent_sellers"])
        total = buys + sells
        buy_share = buys / total if total else None
        amount_ratio = _finite_number(row.get("buy_sell_amount_ratio"))
        concentration = row.get("token_amount_concentration")
        concentration = concentration if isinstance(concentration, dict) else {}
        top1_share = _finite_number(concentration.get("top1_share_pct"))
        blockers = list(freshness_blockers)
        if total < 3 or buys < 2 or buyers < 2:
            blockers.append(f"{label}真实成交还少：至少需要3笔成交、2笔买入和2个独立买家")
        if buy_share is None or buy_share < 0.60:
            blockers.append(f"{label}买入笔数占比不足60%")
        if amount_ratio is None or amount_ratio <= 1:
            blockers.append(f"{label}可验证买入代币量尚未超过卖出量")
        if top1_share is None or not 0 <= top1_share < 50:
            blockers.append(f"{label}买入钱包分散度未知或单一买家占比达到50%")
        sample = {
            "confirmed": not blockers,
            "window": label,
            "window_key": key,
            "transactions": total,
            "buy_transactions": buys,
            "sell_transactions": sells,
            "independent_buyers": buyers,
            "independent_sellers": sellers,
            "buy_share_pct": round(buy_share * 100, 2) if buy_share is not None else None,
            "buy_sell_amount_ratio": amount_ratio,
            "top_buyer_share_pct": top1_share,
            "blockers": blockers,
            "window_basis": "rolling" if use_rolling else "since_launch",
            "note": "只使用已分类池内买卖 swap；发射后5分钟内用发射窗口，之后改用当前滚动窗口；不等5分钟/15分钟涨幅确认。观察到的买盘不等于未来上涨或收益保证。",
        }
        if sample["confirmed"]:
            return sample
        best = sample
    return best or {
        "confirmed": False, "window": None, "window_key": None,
        "transactions": None, "buy_transactions": None, "sell_transactions": None,
        "independent_buyers": None, "independent_sellers": None,
        "buy_share_pct": None, "buy_sell_amount_ratio": None,
        "top_buyer_share_pct": None,
        "blockers": freshness_blockers + ["缺少1分钟/3分钟/5分钟可验证的独立钱包买卖样本"],
        "note": "缺少真实 swap 数据时不能把买盘或安全状态当作已确认。",
    }


def launch_wallet_risk_observations(x: dict[str, Any]) -> list[str]:
    """Return sniper/bundler exposure as scored evidence, never a standalone hard stop."""
    def number(*keys: str) -> float | None:
        for key in keys:
            raw = x.get(key)
            if raw is None or raw == "" or isinstance(raw, bool):
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value) and value >= 0:
                return value
        return None

    sniper_count = number(
        "sniper_count", "sniper_wallet_count", "sniper_wallets_count", "sniper_num",
        "ave_sniper_count", "gmgn_sniper_count", "binance_web3_sniper_count",
    )
    bundler_count = number(
        "bundler_count", "bundler_wallet_count", "bundled_wallet_count", "bundle_count",
        "ave_bundler_count", "gmgn_bundler_count", "binance_web3_bundler_count",
    )
    evidence_parts: list[str] = []
    for key in ("risk_flags", "ave_risk_flags", "gmgn_risk_flags", "ave_risk_info", "gmgn_risk_info"):
        value = x.get(key)
        if isinstance(value, (dict, list, tuple, set)):
            evidence_parts.extend(str(item) for item in value)
        elif value is not None:
            evidence_parts.append(str(value))
    evidence = " ".join(evidence_parts)
    if sniper_count is None:
        match = re.search(r"(?:狙击(?:钱包|地址)?|snipers?)[^0-9]{0,12}(\d+)", evidence, re.IGNORECASE)
        if match:
            sniper_count = float(match.group(1))
    if bundler_count is None:
        match = re.search(r"(?:捆绑(?:钱包|地址)?|bundlers?)[^0-9]{0,12}(\d+)", evidence, re.IGNORECASE)
        if match:
            bundler_count = float(match.group(1))

    observations: list[str] = []
    if sniper_count is not None and sniper_count > 2:
        observations.append(f"资金行为观察：检测到{int(sniper_count)}个狙击钱包；单独不否决候选，需继续追踪其是否集中卖出")
    if bundler_count is not None and bundler_count > 5:
        observations.append(f"资金行为观察：检测到{int(bundler_count)}个捆绑地址；单独不否决候选，需结合共同控制与后续卖出判断")
    gmgn_rate = number("gmgn_bundler_rate")
    if gmgn_rate is not None and gmgn_rate > 0.30:
        observations.append(f"资金行为观察：GMGN Bundler占比{gmgn_rate:.1%}；作为风险扣分项，不单独硬拦截")
    binance_pct = number("binance_web3_bundler_percent")
    if binance_pct is not None and binance_pct > 30:
        observations.append(f"资金行为观察：Binance Web3 Bundler占比{binance_pct:.1f}%；作为风险扣分项，不单独硬拦截")
    return observations


def launch_safety_hard_blockers(x: dict[str, Any]) -> list[str]:
    """Hard reject unsafe liquidity and ungraduated launchpad states; wallet clustering is scored separately."""
    blockers: list[str] = []
    def number(*keys: str) -> float | None:
        for key in keys:
            raw = x.get(key)
            if raw is None or raw == "" or isinstance(raw, bool): continue
            try: value = float(raw)
            except (TypeError, ValueError, OverflowError): continue
            if math.isfinite(value) and value >= 0: return value
        return None
    liquidity = number("liquidity_usd", "ave_liquidity_usd", "gmgn_liquidity")
    if liquidity is not None and liquidity < 10000: blockers.append(f"内盘硬拦截：流动性仅${liquidity:,.0f}，低于$10,000")
    sniper_count = number(
        "sniper_count", "sniper_wallet_count", "sniper_wallets_count", "sniper_num",
        "ave_sniper_count", "gmgn_sniper_count", "binance_web3_sniper_count",
    )
    bundler_count = number(
        "bundler_count", "bundler_wallet_count", "bundled_wallet_count", "bundle_count",
        "ave_bundler_count", "gmgn_bundler_count", "binance_web3_bundler_count",
    )
    evidence_parts: list[str] = []
    for key in ("risk_flags", "ave_risk_flags", "gmgn_risk_flags", "ave_risk_info", "gmgn_risk_info"):
        value = x.get(key)
        if isinstance(value, (dict, list, tuple, set)): evidence_parts.extend(str(item) for item in value)
        elif value is not None: evidence_parts.append(str(value))
    evidence = " ".join(evidence_parts)
    if sniper_count is None:
        match = re.search(r"(?:狙击(?:钱包|地址)?|snipers?)[^0-9]{0,12}(\d+)", evidence, re.IGNORECASE)
        if match: sniper_count = float(match.group(1))
    if bundler_count is None:
        match = re.search(r"(?:捆绑(?:钱包|地址)?|bundlers?)[^0-9]{0,12}(\d+)", evidence, re.IGNORECASE)
        if match: bundler_count = float(match.group(1))
    # Sniper/bundler exposure is surfaced by launch_wallet_risk_observations();\n    # it is not a standalone reason to suppress a newly discovered candidate.
    launchpad_values = [x.get("launchpad"), x.get("launchpad_platform"), x.get("gmgn_launchpad_platform")]
    launchpad_values.extend(x.get("launchpads") if isinstance(x.get("launchpads"), list) else [])
    launchpad = " ".join(str(value).strip().lower() for value in launchpad_values if value)
    source_text = " ".join(str(value).strip().lower() for value in (x.get("sources") or []))
    known_launchpad_source = any(name in source_text for name in ("pump.fun", "pumpfun", "bags", "letsbonk", "moonshot", "launchlab", "heaven", "meteora dbc"))
    bonding_progress = number("bonding_curve_progress", "bonding_progress_pct", "bonding_curve_progress_pct")
    if bonding_progress is not None and bonding_progress <= 1:
        bonding_progress *= 100
    migrated_raw = x.get("is_migrated", x.get("migrated"))
    is_launchpad = bool(launchpad) or known_launchpad_source or x.get("launchpad_discovered") is True or bonding_progress is not None or migrated_raw is not None
    if is_launchpad:
        if migrated_raw is not True and str(migrated_raw).strip().lower() not in {"true", "1", "yes", "migrated"}:
            blockers.append("内盘硬拦截：尚未确认毕业/迁移到外部交易池")
        if bonding_progress is not None and bonding_progress < 60:
            blockers.append(f"内盘硬拦截：Bonding Curve进度仅{bonding_progress:.1f}%，低于60%")
    return blockers

def assess_token(x: dict[str, Any]) -> dict[str, Any]:
    """Prioritize early 0–2h pools using first verified wallet flow, while retaining strict safety gates."""
    # Pool age controls newborn/precheck and wallet-window routing. The older
    # verified pool/listing age is used only for the hard 12-hour recommendation cap.
    pool_age = _finite_number(x.get("pool_age_hours"))
    age = _verified_candidate_age_hours(x)
    liq, vol = _num(x.get("liquidity_usd")), _num(x.get("volume_24h_usd"))
    buys, sells = _num(x.get("buys_24h")), _num(x.get("sells_24h"))
    change = abs(_num(x.get("price_change_24h_pct") or x.get("ave_price_change_24h_pct")))
    change_1h = abs(_num(x.get("price_change_1h_pct")))
    flags = list(x.get("risk_flags") or [])
    reasons: list[str] = []
    wallet_cluster_observations = launch_wallet_risk_observations(x)
    reasons.extend(wallet_cluster_observations)
    objections: list[str] = (
        launch_safety_hard_blockers(x)
        + _invalid_numeric_observations(x)
        + _critical_security_blockers(x)
        + _liquidity_exit_control_blockers(x)
        + _creator_funding_blockers(x)
        + _shared_project_funder_cluster_blockers(x)
    )
    if x.get("creator_history_hard_block") is True:
        reason = str(x.get("creator_history_block_reason") or "创建者历史出现重复严重回撤模式")
        objections.append(reason)
    if x.get("creator_history_status") == "history_unavailable":
        objections.append("创建者历史不可读，历史状态未知，不能进入严格推荐")
    elif x.get("creator_history_status") == "history_conflicted":
        objections.append("创建者历史存在同快照价格冲突，证据不可靠，不能进入严格推荐")
    points = 0
    wallet_cluster_penalty = min(20, len(wallet_cluster_observations) * 4)
    if x.get("is_dex_listed") is False or x.get("dexscreener_listed") is False:
        objections.append("数据来源硬拦截：DexScreener明确未收录该交易池，不能作为可交易推荐")
    if x.get("chain_identity_verified") is False:
        objections.append("链身份硬拦截：合约地址与声明链不匹配，拒绝跨链误配")

    # EVM source verification is a mandatory gate, not a soft score.
    # Unknown provider coverage is not treated as open-source or safe.
    chain = str(x.get("chain") or "").lower()
    if chain in {"bsc", "base", "ethereum"}:
        source_verified = x.get("contract_source_verified")
        if source_verified is False:
            objections.append("安全硬拦截：EVM 合约源码未开源/未验证，无法充分审查隐藏逻辑")
        elif source_verified is not True:
            objections.append("安全硬拦截：EVM 合约源码验证状态未知，不能进入推荐")

    fast_early_track = pool_age is not None and 0 <= pool_age < 0.25
    launch_wallet_track = pool_age is not None and 0 <= pool_age < (5 / 60)
    if pool_age is None:
        objections.append("缺少真实交易池创建时间，不能确认是否为早期新币")
    elif pool_age < 0:
        objections.append("真实交易池年龄无效，不能确认早期资格")
    elif pool_age < 0.25:
        if pool_age < (1 / 60):
            reasons.append("真实交易池不足1分钟，进入极速安全预检；先发观察信号，不提前给买入就绪判断")
        else:
            reasons.append(f"真实交易池年龄约{pool_age * 60:.1f}分钟，进入1至15分钟极速早期筛选")
        points += 22
    elif pool_age <= 2:
        reasons.append(f"真实交易池年龄约{pool_age:.2f}小时，使用当前滚动钱包成交进行早期发现")
        points += 20 if pool_age <= 0.5 else 16 if pool_age <= 1 else 12
    elif pool_age <= MAX_RECOMMENDATION_AGE_HOURS:
        reasons.append(f"真实交易池年龄约{pool_age:.2f}小时，执行完整安全与当前买盘复核")
        points += 8

    if age is not None and age > MAX_RECOMMENDATION_AGE_HOURS:
        objections.append(f"已验证代币/交易池年龄约{age:.1f}小时，超过12小时硬性推荐上限")

    if liq >= 100000:
        reasons.append(f"流动性约USD {liq:,.0f}")
        points += 15
    elif liq >= 50000:
        reasons.append(f"流动性约USD {liq:,.0f}")
        points += 12
    elif liq >= 25000:
        reasons.append(f"流动性约USD {liq:,.0f}")
        points += 9
    else:
        objections.append("流动性不足USD 25,000")

    observed_volume_for_turnover = vol
    turnover_observation_window = "24小时"
    if fast_early_track:
        # For a pool under two hours, provider "24h" metrics are only its
        # lifetime-to-date values. Never demand a full-day volume/trade history
        # before acting on the earliest independently verified wallet sample.
        early_window_volume = _finite_number(x.get("volume_5m_usd"))
        early_window_label = "5分钟"
        if early_window_volume is None:
            early_window_volume = _finite_number(x.get("volume_15m_usd"))
            early_window_label = "15分钟"
        if early_window_volume is None:
            reasons.append("新池早期成交额窗口尚未形成；优先使用1分钟/3分钟真实钱包成交判断")
        else:
            turnover_observation_window = early_window_label
            observed_volume_for_turnover = early_window_volume
            minimum_early_volume = max(500.0, min(liq * 0.02, 5000.0))
            if early_window_volume < minimum_early_volume:
                reasons.append(
                    f"当前{early_window_label}成交额USD {early_window_volume:,.0f}，尚未达到常规观察量；不单独否决最早期钱包信号"
                )
            else:
                reasons.append(
                    f"真实{early_window_label}成交额约USD {early_window_volume:,.0f}"
                )
                points += 8 if early_window_volume >= minimum_early_volume * 2 else 6
        # Old 24h gates are replaced by the early-wallet signal during this window.
    else:
        if x.get("volume_24h_usd") is None:
            objections.append("24小时成交量数据未知，无法确认是否达到USD 10,000门槛")
        elif vol >= 100000:
            reasons.append(f"24小时成交量约USD {vol:,.0f}")
            points += 10
        elif vol >= 50000:
            reasons.append(f"24小时成交量约USD {vol:,.0f}")
            points += 8
        elif vol >= 10000:
            reasons.append(f"24小时成交量约USD {vol:,.0f}")
            points += 6
        else:
            objections.append("24小时成交量低于USD 10,000")

        total_trades = buys + sells
        if total_trades >= 200 and buys > 0 and sells > 0:
            reasons.append(f"24小时买卖共{int(total_trades)}笔")
            points += 10
        elif total_trades >= 80 and buys > 0 and sells > 0:
            reasons.append(f"24小时买卖共{int(total_trades)}笔")
            points += 8
        elif x.get("buys_24h") is None or x.get("sells_24h") is None:
            objections.append("24小时买入/卖出笔数数据未知，无法确认真实双向交易活跃度")
        else:
            objections.append("24小时买卖活跃度低于80笔，或缺少买入/卖出一侧")

        if x.get("price_change_24h_pct") is None and x.get("ave_price_change_24h_pct") is None:
            objections.append("24小时价格变化数据未知，无法完成波动风险评估")

    if fast_early_track and all(
        _finite_number(x.get(key)) is None
        for key in ("price_change_5m_pct", "price_change_15m_pct")
    ):
        reasons.append("5分钟/15分钟价格窗口尚未形成；不等待涨幅确认，继续检查实时买卖钱包与崩跌风险")
    # For a pool younger than 15 minutes, provider "1h/24h" changes are
    # effectively since-launch returns, not full-hour/day returns. Do not reject
    # an early breakout solely because its first minutes produced a large gain.
    # Short-window blow-off and independent-seller checks below remain active.
    if not fast_early_track:
        if change > 80:
            objections.append(f"24小时价格波动过大（{change:.1f}%）")
        if change_1h > 40:
            objections.append(f"1小时价格波动过大（{change_1h:.1f}%）")

    # Check every observed horizon independently; a positive short burst cannot hide a collapse.
    for label, key, crash_limit in (
        ("5分钟", "price_change_5m_pct", -35.0),
        ("15分钟", "price_change_15m_pct", -50.0),
        ("1小时", "price_change_1h_pct", -60.0),
        ("24小时", "price_change_24h_pct", -80.0),
    ):
        raw_change = x.get(key)
        if raw_change is not None:
            observed_change = _num(raw_change)
            if observed_change <= crash_limit:
                objections.append(f"跑路/崩盘风险硬拦截：{label}价格下跌{abs(observed_change):.1f}%，超过观察阈值")

    # Extreme turnover relative to pool depth can be wash-trading or bot churn.
    turnover_ratio = observed_volume_for_turnover / liq if liq > 0 and observed_volume_for_turnover is not None else None
    if turnover_ratio is not None and turnover_ratio > 20:
        objections.append(f"{turnover_observation_window}成交量约为流动性的{turnover_ratio:.1f}倍，异常换手需排查刷量")

    short = _short_window_signal(x)
    if fast_early_track:
        # Legacy 5m counts are diagnostic only in the first two hours; the
        # 1m/3m/5m launch-relative wallet sample is the earliest entry signal.
        raw_fast_counts = [x.get(key) for key in ("buys_5m", "sells_5m", "buyers_5m", "sellers_5m")]
        fast_counts = [_finite_number(value) for value in raw_fast_counts]
        fast_sample_valid = all(
            value is not None and value >= 0 and float(value).is_integer()
            for value in fast_counts
        )
        fast_buys, fast_sells, fast_buyers, fast_sellers = (
            fast_counts if fast_sample_valid else (None, None, None, None)
        )
        fast_total = fast_buys + fast_sells if fast_sample_valid else 0
        fast_buy_share = fast_buys / fast_total if fast_total > 0 else 0
        fast_early_signal_ready = (
            fast_sample_valid and fast_total >= 8 and fast_buyers >= 5
            and fast_buy_share >= 0.65 and fast_sellers <= fast_buyers
        )
        if not fast_early_signal_ready:
            reasons.append(
                "尚未达到旧版强确认量（8笔/5个买家/65%）；改由1分钟/3分钟独立钱包买盘判断，不等待成交量堆高"
            )
    if fast_early_track:
        # Evaluate both short windows independently; a strong 5m sample must
        # not hide a simultaneous 15m blow-off, or vice versa.
        for label, key, heat_limit in (
            ("5分钟", "price_change_5m_pct", 80.0),
            ("15分钟", "price_change_15m_pct", 150.0),
        ):
            observed_change = _finite_number(x.get(key))
            if observed_change is not None and abs(observed_change) > heat_limit:
                objections.append(
                    f"{label}价格波动过热（{observed_change:.1f}%），避免追逐瞬时拉升"
                )
    if short["available"]:
        short_change = short.get("price_change_pct")
        short_5m_limit = 35
        short_15m_limit = 80
        if not fast_early_track and short_change is not None and (
            (short["window"] == "5分钟" and abs(float(short_change)) > short_5m_limit)
            or (short["window"] == "15分钟" and abs(float(short_change)) > short_15m_limit)
        ):
            objections.append(f"{short['window']}价格波动过热（{float(short_change):.1f}%），避免追逐瞬时拉升")
        if short["sellers"] is not None and short["buyers"] is not None and short["sellers"] > short["buyers"]:
            objections.append(
                f"{short['window']}独立卖家多于买家（{short['sellers']}比{short['buyers']}），卖压风险"
            )
        if short["positive"]:
            reasons.append(
                f"{short['window']}买盘较强：{short['buys']}笔买入、"
                f"{short['buyers']}个独立买家，买入占比{short['buy_pressure_pct']}%"
            )
            points += 15
        else:
            if fast_early_track:
                reasons.append(
                    f"{short['window']}价格/买盘窗口尚未达到旧版确认标准；继续依据1分钟/3分钟池内钱包成交观察"
                )
            else:
                objections.append(
                    f"{short['window']}买盘尚未形成共振：买入占比{short['buy_pressure_pct']}%，"
                    f"独立买家{short['buyers']}"
                )
            if short["buy_pressure_pct"] is not None and short["buy_pressure_pct"] < 40:
                points -= 8
        if short["buyers"] is not None:
            points += 8 if short["buyers"] >= 10 else 5 if short["buyers"] >= 4 else 2 if short["buyers"] >= 2 else 0
    else:
        if fast_early_track:
            reasons.append("尚无完整5分钟/15分钟买盘统计，等待早期钱包成交样本")
        else:
            objections.append("缺少5分钟/15分钟独立买家数据，短线买盘未确认")

    # Do not let a strong 5m burst hide distribution in the broader 15m window.
    # Only act on explicit, sufficiently populated buy/sell observations.
    multi_window_sell_pressure = []
    for label, buy_key, sell_key, buyer_key, seller_key, min_trades in (
        ("5分钟", "buys_5m", "sells_5m", "buyers_5m", "sellers_5m", 4),
        ("15分钟", "buys_15m", "sells_15m", "buyers_15m", "sellers_15m", 10),
    ):
        if any(x.get(key) is None for key in (buy_key, sell_key, buyer_key, seller_key)):
            continue
        window_buys, window_sells = _num(x.get(buy_key)), _num(x.get(sell_key))
        unique_buyers, unique_sellers = _num(x.get(buyer_key)), _num(x.get(seller_key))
        if window_buys + window_sells >= min_trades and window_sells > window_buys and unique_sellers >= unique_buyers:
            multi_window_sell_pressure.append(
                f"{label}买卖方向与独立钱包同时显示卖压（卖出{int(window_sells)}笔/买入{int(window_buys)}笔，卖家{int(unique_sellers)}/买家{int(unique_buyers)}）"
            )
    objections.extend(multi_window_sell_pressure)

    # Wallet risk is based only on provider-classified swaps and persisted liquidity snapshots.
    # Thresholds are explicit heuristics, not proof of coordinated selling.
    flow = x.get("wallet_flow") if isinstance(x.get("wallet_flow"), dict) else {}
    behavior = flow.get("wallet_behavior") if isinstance(flow.get("wallet_behavior"), dict) else {}
    flow_quality = flow.get("flow_quality") if isinstance(flow.get("flow_quality"), dict) else {}
    early_entry_signal = _early_wallet_entry_signal(
        flow, use_rolling=age is not None and age >= (5 / 60)
    )
    five_minute = (flow.get("windows") or {}).get("5m") or {}
    early_sell_rows = behavior.get("early_buyer_later_sells") or []
    early_buy_amount = sum(_num(row.get("early_buy_token_amount")) for row in early_sell_rows if isinstance(row, dict))
    early_sell_amount = sum(_num(row.get("later_sell_token_amount")) for row in early_sell_rows if isinstance(row, dict))
    early_seller_count = len(early_sell_rows)
    early_sell_ratio_pct = round(early_sell_amount / early_buy_amount * 100, 2) if early_buy_amount > 0 else None
    creator_sell_status = behavior.get("creator_sell_status", "unknown_no_creator_wallet")
    creator_funded_sellers = behavior.get("creator_funded_early_buyers_that_sold") or []
    shared_funder_seller_clusters = behavior.get("shared_funder_early_seller_clusters") or {}
    synchronized_shared_funder_seller_clusters = behavior.get("shared_funder_early_seller_sync_clusters") or []
    creator_sell_amount = _num(behavior.get("creator_sell_token_amount")) if creator_sell_status == "observed" else None
    rapid_liquidity_drop = flow.get("rapid_liquidity_drop") is True
    # Treat synchronized price + pool-liquidity collapses as a distinct exit-risk event.
    # The timeline records temporal proximity only; it does not establish causation.
    risk_timeline = flow.get("risk_timeline") if isinstance(flow.get("risk_timeline"), dict) else {}
    coincidence_checks = risk_timeline.get("coincidence_checks")
    if not isinstance(coincidence_checks, list):
        coincidence_checks = []
    synchronized_price_liquidity_collapse = False
    for check in coincidence_checks:
        if not isinstance(check, dict):
            continue
        drop_type = str(check.get("drop_event_type") or "")
        nearby = check.get("nearby_events")
        if not isinstance(nearby, list):
            continue
        event_types = {str(event.get("event_type") or "") for event in nearby if isinstance(event, dict)}
        if drop_type in {"price_drop", "liquidity_drop"} and (
            "price_drop" in event_types and "liquidity_drop" in event_types
        ):
            synchronized_price_liquidity_collapse = True
            break
    sell_amount_5m = _num(five_minute.get("sell_token_amount"))
    buy_amount_5m = _num(five_minute.get("buy_token_amount"))
    buyers_5m = five_minute.get("independent_buyers")
    sellers_5m = five_minute.get("independent_sellers")
    net_sell_pressure = (
        five_minute.get("sell_token_amount") is not None
        and five_minute.get("buy_token_amount") is not None
        and sell_amount_5m > buy_amount_5m
        and sellers_5m is not None and buyers_5m is not None
        and int(sellers_5m) >= int(buyers_5m)
    )
    wallet_risk = {
        "early_buyer_sell_wallets": early_seller_count,
        "early_buyer_sell_amount": round(early_sell_amount, 12),
        "early_buyer_initial_buy_amount_for_sellers": round(early_buy_amount, 12),
        "early_buyer_sell_ratio_pct": early_sell_ratio_pct,
        "creator_sell_status": creator_sell_status,
        "creator_sell_token_amount": creator_sell_amount,
        "creator_funded_early_buyers_that_sold": len(creator_funded_sellers),
        "shared_funder_early_seller_clusters": {
            funder: list(wallets) for funder, wallets in shared_funder_seller_clusters.items()
        },
        "synchronized_shared_funder_sell_clusters": [
            dict(cluster) for cluster in synchronized_shared_funder_seller_clusters
            if isinstance(cluster, dict)
        ],
        "net_sell_pressure_5m": net_sell_pressure,
        "rapid_liquidity_drop": rapid_liquidity_drop,
        "synchronized_price_liquidity_collapse": synchronized_price_liquidity_collapse,
        "level": "LOW",
        "signals": [],
        "thresholds": {
            "early_buyer_sell_ratio_pct": 25,
            "rapid_liquidity_drop_pct": -30,
            "rapid_liquidity_drop_window_minutes": 15,
        },
        "note": "只使用已分类池内 swap 和连续流动性快照；阈值是风险筛查规则，不代表钱包协同或确定性跑路。",
    }
    if early_sell_ratio_pct is not None and early_sell_ratio_pct >= 25:
        wallet_risk["signals"].append("早期买家卖出量达到其已观察买入量的25%以上")
        objections.append(f"早期买家出现后续卖出：{early_seller_count}个钱包，观察卖出量约为对应早期买入量的{early_sell_ratio_pct:.1f}%")
        points -= 12
    if creator_sell_status == "observed" and creator_sell_amount is not None and creator_sell_amount > 0:
        wallet_risk["signals"].append("明确创建者地址出现池内卖出")
        objections.append(f"观察到创建者地址卖出，卖出代币量约{creator_sell_amount:.8g}")
        points -= 15
    if creator_funded_sellers:
        wallet_risk["signals"].append(
            f"有{len(creator_funded_sellers)}个前5分钟买家存在创建者直接注资证据，且同地址后续出现卖出"
        )
        objections.append(
            f"创建者直接注资的早期买家出现后续卖出：{len(creator_funded_sellers)}个钱包；需核查资金用途，不能据此断定同一控制人"
        )
        points -= 10
    if shared_funder_seller_clusters:
        cluster_wallet_count = sum(len(wallets) for wallets in shared_funder_seller_clusters.values())
        wallet_risk["signals"].append(
            f"{len(shared_funder_seller_clusters)}个共同资金来源簇中，至少两个早期买家均出现后续卖出"
        )
        objections.append(
            f"发现共同资金来源簇内早期买家后续卖出：涉及{cluster_wallet_count}个钱包；仅为直接转账关联证据"
        )
        points -= 10
    if synchronized_shared_funder_seller_clusters:
        synchronized_wallet_count = sum(
            int(cluster.get("seller_count") or 0)
            for cluster in synchronized_shared_funder_seller_clusters
            if isinstance(cluster, dict)
        )
        wallet_risk["signals"].append(
            f"{len(synchronized_shared_funder_seller_clusters)}个共同资金来源簇出现120秒内接近时间的早期买家卖出"
        )
        objections.append(
            f"发现共同资金来源关联的早期买家集中卖出：涉及{synchronized_wallet_count}个钱包，首次卖出时间差不超过120秒；属于风险复核线索，不证明同一控制人"
        )
        points -= 8
    if net_sell_pressure:
        wallet_risk["signals"].append("近5分钟卖出量高于买入量，且独立卖家不少于买家")
        objections.append("近5分钟出现净卖压：卖出代币量高于买入量，且独立卖家不少于买家")
        points -= 10
    if synchronized_price_liquidity_collapse:
        wallet_risk["signals"].append("5分钟邻近窗口内同时观察到价格与池流动性大幅下跌")
        objections.append("联合崩跌硬拦截：价格与池流动性在5分钟邻近窗口内同步大幅下降；属于高危撤池/抛售迹象，暂停正式推荐")
        points -= 30
    if rapid_liquidity_drop:
        wallet_risk["signals"].append("最近一次流动性快照在15分钟内下降至少30%")
        objections.append("流动性快速下降：最近一次观测区间15分钟内下降至少30%")
        points -= 20
    if wallet_risk["signals"]:
        wallet_risk["level"] = "HIGH" if rapid_liquidity_drop or creator_sell_status == "observed" or (early_sell_ratio_pct is not None and early_sell_ratio_pct >= 50) else "ELEVATED"

    volume_5m = _num(x.get("volume_5m_usd")) if x.get("volume_5m_usd") is not None else None
    volume_15m = _num(x.get("volume_15m_usd")) if x.get("volume_15m_usd") is not None else None
    volume_acceleration = (
        volume_5m / volume_15m
        if volume_5m is not None and volume_15m is not None and volume_15m > 0
        else None
    )
    if volume_acceleration is not None and volume_acceleration >= 0.50:
        reasons.append(f"近5分钟成交额占近15分钟{volume_acceleration * 100:.1f}%，短时成交正在加速")
        points += 5
    elif volume_acceleration is not None and volume_acceleration < 0.15:
        objections.append("近5分钟成交额明显减弱，短线热度可能正在退潮")

    sources = x.get("sources") or (["DexScreener"] if x.get("dex") else [])
    source_count = len(set(str(item) for item in sources if item))
    if source_count >= 2:
        reasons.append("至少两个公开数据源交叉发现")
        points += 10
    elif source_count == 1:
        reasons.append(f"当前仅由{sources[0]}提供数据，缺少第二来源交叉确认")
        points += 4
    else:
        objections.append("缺少可核验的数据来源记录")

    severe = {
        "流动性极低或缺失", "24小时价格波动超过100%",
        "FDV与流动性比值过高", "缺少代币地址",
    }
    objections.extend(flag for flag in flags if flag in severe)
    ave_flags = list(x.get("ave_risk_flags") or [])
    objections.extend(ave_flags)

    # GMGN is an independent warning source, not a replacement for the AVE hard gate.
    if x.get("gmgn_is_honeypot") is not None and str(x.get("chain") or "").lower() in ("bsc", "base", "ethereum") and _truthy(x.get("gmgn_is_honeypot")):
        objections.append("GMGN 检测到 Honeypot/无法正常卖出风险")
    gmgn_rug_ratio = x.get("gmgn_rug_ratio")
    if gmgn_rug_ratio is not None and _num(gmgn_rug_ratio) > 0.3:
        objections.append(f"GMGN Rug 风险比例偏高（{_num(gmgn_rug_ratio):.2f}）")
    gmgn_top10 = x.get("gmgn_top10_holder_rate")
    if gmgn_top10 is not None and _num(gmgn_top10) > 0.60:
        objections.append(f"GMGN 前10持有人集中度偏高（{_num(gmgn_top10):.1%}）")
    gmgn_dev = x.get("gmgn_dev_team_hold_rate")
    if gmgn_dev is not None and _num(gmgn_dev) > 0.30:
        objections.append(f"GMGN 开发团队持仓比例偏高（{_num(gmgn_dev):.1%}）")
    gmgn_insider = x.get("gmgn_insider_rate")
    if gmgn_insider is not None and _num(gmgn_insider) > 0.30:
        objections.append(f"GMGN 内幕/老鼠仓交易占比偏高（{_num(gmgn_insider):.1%}）")
    if _truthy(x.get("gmgn_wash_trading")):
        objections.append("GMGN 标记存在疑似刷量交易")

    if x.get("dexscreener_boosted"):
        objections.append("检测到付费推广/Boost标记，不计入自然热度")
        points -= 5
    if x.get("community_takeover"):
        objections.append("检测到社区接管标记，接管方身份尚需核实")
        points -= 3

    # A strong candidate must have a successful contract-risk response.
    # Unknown security is a hard blocker; missing data is never interpreted as safe.
    security_checked = _truthy(x.get("ave_risk_checked"))
    security_complete = _truthy(x.get("ave_security_complete"))
    # Security evidence is only valid for a short window. A previous scan must
    # never keep a candidate eligible after its provider report has gone stale.
    checked_at_raw = x.get("security_checked_at")
    security_age_seconds = None
    security_fresh = False
    if isinstance(checked_at_raw, str) and checked_at_raw.strip():
        try:
            checked_at = datetime.fromisoformat(checked_at_raw.replace("Z", "+00:00"))
            if checked_at.tzinfo is None:
                checked_at = checked_at.replace(tzinfo=timezone.utc)
            security_age_seconds = (datetime.now(timezone.utc) - checked_at.astimezone(timezone.utc)).total_seconds()
            security_fresh = -60 <= security_age_seconds <= 900
        except (TypeError, ValueError, OverflowError):
            security_fresh = False
    if not security_checked:
        objections.append("未完成独立合约风险检查（权限、蜜罐与持仓风险未知）")
    elif not security_fresh:
        objections.append("合约安全报告缺少有效时间戳、时间戳异常或已超过15分钟，必须重新检查")
    elif not security_complete:
        missing = list(x.get("ave_security_missing_fields") or [])
        objections.append("合约风险数据不完整，关键权限/持仓字段未知" + (f"：{','.join(missing)}" if missing else ""))
    allowed_missing = (
        "缺少5分钟/15分钟独立买家数据，短线买盘未确认",
    )
    passed = not [item for item in objections if item not in allowed_missing and not item.startswith("当前仅由")]
    points -= wallet_cluster_penalty
    gem_score = max(0, min(100, points))
    # A high-confidence candidate must have independently observed pool swaps,
    # balanced buy/sell coverage, distributed buyers, and a known creator wallet.
    # Missing wallet-flow evidence is not interpreted as zero risk.
    wallet_flow_observed = flow.get("status") == "observed"
    flow_quality_status = str(flow_quality.get("status") or "unknown")
    flow_quality_complete = flow_quality.get("evidence_complete") is True
    flow_coverage_attested = flow_quality.get("feed_coverage_status") == "provider_attested_complete"
    flow_unique_buyers = _finite_number(flow_quality.get("unique_buyers_5m"))
    flow_buy_sell_ratio = _finite_number(flow_quality.get("buy_sell_amount_ratio_5m"))
    flow_top_buyer_share = _finite_number(flow_quality.get("top_buyer_token_share_5m_pct"))
    wallet_quality_gate_blockers: list[str] = []
    if not wallet_flow_observed:
        wallet_quality_gate_blockers.append("独立钱包成交尚未核验：没有可用的池内买卖钱包记录")
    if fast_early_track:
        # Under five minutes use launch-relative swaps; after five minutes use
        # a fresh rolling 1m/3m/5m window. Never reuse launch-only counts.
        if not flow_coverage_attested:
            wallet_quality_gate_blockers.append("成交数据源未证明完整覆盖5分钟窗口：真实买卖样本不能放行")
        if launch_wallet_track and flow_quality_status in {"SELL_PRESSURE", "CONCENTRATED_BUYS"}:
            wallet_quality_gate_blockers.append(f"发射初期钱包资金流出现明确风险（当前状态：{flow_quality_status}）")
        invalid_flow_rows = _finite_number(flow_quality.get("invalid_trade_rows_rejected"))
        if invalid_flow_rows is not None and invalid_flow_rows > 0:
            wallet_quality_gate_blockers.append("池内 swap 数据存在无效记录，样本不完整")
        if not early_entry_signal.get("confirmed"):
            wallet_quality_gate_blockers.extend(
                early_entry_signal.get("blockers") or ["当前独立钱包买盘尚未确认"]
            )
    else:
        if not flow_quality_complete:
            wallet_quality_gate_blockers.append("独立钱包成交覆盖不完整：缺少买入或卖出证据，不能把缺失当作安全")
        if not flow_coverage_attested:
            wallet_quality_gate_blockers.append("成交数据源未证明完整覆盖5分钟窗口：近期样本不能作为完整买卖证据")
        if wallet_flow_observed and flow_quality_status != "BUY_SIDE_BUILDING":
            wallet_quality_gate_blockers.append(f"独立钱包资金流未形成健康买盘（当前状态：{flow_quality_status}）")
        if flow_unique_buyers is None or flow_unique_buyers < 3:
            wallet_quality_gate_blockers.append("5分钟独立买家不足3个或数据未知")
        if flow_buy_sell_ratio is None or flow_buy_sell_ratio <= 1:
            wallet_quality_gate_blockers.append("5分钟可观察买入代币量没有明确超过卖出量")
        if flow_top_buyer_share is None or not 0 <= flow_top_buyer_share < 50:
            wallet_quality_gate_blockers.append("5分钟买入过度集中或缺少集中度数据（单一钱包必须低于50%）")
    creator_wallet = str(behavior.get("creator_wallet") or "").strip()
    if not creator_wallet:
        wallet_quality_gate_blockers.append("创建者钱包地址未知，无法核验创建者是否在池内卖出")
    elif creator_sell_status != "no_creator_sell_in_observed_feed":
        wallet_quality_gate_blockers.append("创建者卖出状态未能确认安全：需要有效创建者地址且当前成交记录未见其卖出")

        # Pools under two hours use the earliest verified 1m/3m/5m net-buy signal.
    # They do not wait for a 5m price rise or a 5m/15m turnover-share threshold.
    short_price_change = _finite_number(short.get("price_change_pct")) if short.get("available") else None
    early_price_not_falling = short_price_change is None or short_price_change >= 0
    early_price_rising = (
        short.get("available") is True
        and short.get("positive") is True
        and short_price_change is not None
        and short_price_change > 0
    )
    short_price_rising = (
        short["available"]
        and short.get("positive") is True
        and short_price_change is not None
        and short_price_change > 0
    )
    turnover_accelerating = volume_acceleration is not None and volume_acceleration >= 0.50
    if fast_early_track:
        # Early buy flow alone is an orange observation. A green buy-ready
        # signal also needs current short-window price confirmation.
        entry_momentum_confirmed = bool(early_entry_signal.get("confirmed")) and early_price_rising
    elif age is not None and age <= 2:
        # Early tokens do not need to wait for 5m/15m turnover acceleration;
        # current price direction and strict wallet-flow evidence are enough.
        entry_momentum_confirmed = short_price_rising and short.get("positive") is True
    else:
        entry_momentum_confirmed = short_price_rising and turnover_accelerating
    entry_momentum_blockers = []
    if fast_early_track:
        if not early_entry_signal.get("confirmed"):
            entry_momentum_blockers.extend(early_entry_signal.get("blockers") or ["当前独立钱包买盘尚未确认"])
        if not early_price_rising:
            entry_momentum_blockers.append("当前短线价格尚未明确向上；先发早期观察提醒，不升级为买入就绪")
        if not early_price_not_falling:
            entry_momentum_blockers.append("已有短线价格数据正在走低，先观察，不追")
    else:
        if not short["available"] or short.get("positive") is not True:
            entry_momentum_blockers.append("短线真实买盘尚未确认")
        elif short_price_change is None:
            entry_momentum_blockers.append("短线价格方向数据缺失")
        elif short_price_change <= 0:
            entry_momentum_blockers.append("短线价格尚未持续向上")
        if not turnover_accelerating and (age is None or age > 2):
            entry_momentum_blockers.append("近5分钟成交额占近15分钟比例尚未达到50%，较长期池暂不确认入场")

    early_age_ready = age is not None and age >= (1 / 60)
    momentum_gate = (
        entry_momentum_confirmed
        and (fast_early_track or short.get("positive") is True)
        and (not fast_early_track or early_age_ready)
    )
    if fast_early_track and not early_age_ready:
        entry_momentum_blockers.append("交易池不足1分钟：先发早期观察提醒，完成安全复核后再给买入就绪判断")
    strong = (
        passed and security_checked and security_fresh and security_complete
        and gem_score >= 70 and momentum_gate and source_count >= 2
        and not wallet_quality_gate_blockers
    )
    if strong:
        grade, label = "STRONG_WATCH", "安全与买盘同步确认"
        trade_action = "可考虑买入"
        trade_action_reason = "安全硬门槛通过，短线价格向上、真实买盘成立且成交额正在加速；仍需控制仓位和滑点，不保证盈利"
        buyer_decision = "BUY_READY"
        buyer_action = "🟢 现在可考虑介入"
        buyer_action_reason = (
            "安全硬门槛通过 + " + str(early_entry_signal.get("window")) + "真实独立钱包净买盘成立；不等5分钟/15分钟涨幅或成交额堆高，仍需控制仓位和滑点"
            if fast_early_track else
            "安全检查通过 + 当前独立买家持续买入 + 短线价格向上；不等待成交额堆高"
            if age is not None and age <= 2 else
            "安全检查通过 + 独立买家持续买入 + 短线价格上涨 + 成交额加速"
        )
    elif passed:
        grade, label = "WATCH", "安全条件通过，等待买点"
        trade_action = "不买"
        trade_action_reason = (
            wallet_quality_gate_blockers[0] if wallet_quality_gate_blockers
            else entry_momentum_blockers[0] if entry_momentum_blockers
            else "尚未同时满足严格候选条件，等待买盘与交叉证据"
        )
        buyer_decision = "WAIT"
        buyer_action = "🟡 先观察，不追"
        buyer_action_reason = "安全初筛通过，但入场动能还没有同时确认：" + "；".join(
            wallet_quality_gate_blockers[:2] or entry_momentum_blockers[:2]
        )
    else:
        grade, label = "NO_RECOMMENDATION", "拒绝"
        trade_action = "不买"
        trade_action_reason = objections[0] if objections else "存在未解决风险或关键数据缺失"
        buyer_decision = "DO_NOT_BUY"
        buyer_action = "🔴 不买"
        buyer_action_reason = trade_action_reason

    return {
        "decision": "SHORTLIST" if passed and (not fast_early_track or early_age_ready) else "INSUFFICIENT_DATA",
        "decision_label": label,
        "trade_action": trade_action,
        "trade_action_reason": trade_action_reason,
        "buyer_decision": buyer_decision,
        "buyer_action": buyer_action,
        "buyer_action_reason": buyer_action_reason,
        "entry_momentum_confirmed": entry_momentum_confirmed,
        "entry_momentum_blockers": entry_momentum_blockers,
        "early_entry_signal": early_entry_signal,
        "launch_wallet_track": launch_wallet_track,
        "gem_score": gem_score,
        "gem_grade": grade,
        "pool_age_hours": x.get("pool_age_hours"),
        "ave_listing_age_hours": x.get("ave_listing_age_hours"),
        "short_window_signal": short,
        "wallet_risk": wallet_risk,
        "risk_observations": wallet_cluster_observations,
        "wallet_quality_gate": {
            "passed": not wallet_quality_gate_blockers,
            "blockers": wallet_quality_gate_blockers,
            "flow_status": flow_quality_status,
            "evidence_complete": flow_quality_complete,
            "feed_coverage_status": flow_quality.get("feed_coverage_status"),
            "unique_buyers_5m": flow_unique_buyers,
            "buy_sell_amount_ratio_5m": flow_buy_sell_ratio,
            "top_buyer_token_share_5m_pct": flow_top_buyer_share,
            "creator_wallet_known": bool(creator_wallet),
            "creator_sell_status": creator_sell_status,
            "early_entry_signal": early_entry_signal,
            "note": (
                "2小时内新池可用最短1m/3m/5m窗口：至少3笔成交、2个独立买家、买入笔数占比≥60%、买入代币量超过卖出、单一买家占比<50%；仍要求来源覆盖证明、创建者钱包未观察到卖出及全部合约/LP硬门槛。较老池沿用完整5分钟严格门槛。缺失数据不会被视为安全。"
                if fast_early_track else
                "较老池要求真实池内买卖记录、至少3个独立买家、买入量超过卖出量、单一买家占比低于50%，并核验创建者钱包；缺失数据不会被视为安全。"
            ),
        },
        "source_count": source_count,
        "volume_5m_usd": volume_5m if x.get("volume_5m_usd") is not None else None,
        "volume_15m_usd": volume_15m if x.get("volume_15m_usd") is not None else None,
        "volume_acceleration_ratio": round(volume_acceleration, 3) if volume_acceleration is not None else None,
        "volume_liquidity_turnover_24h": (
            round(turnover_ratio, 2) if turnover_ratio is not None and not fast_early_track else None
        ),
        "turnover_to_liquidity_ratio": round(turnover_ratio, 2) if turnover_ratio is not None else None,
        "turnover_observation_window": turnover_observation_window,
        "reasons": reasons,
        "objections": objections + (["合约安全尚未验证"] if passed and not (security_checked and security_complete) else []),
        "security_status": x.get("ave_security_status") or "未验证：未完成权限、持仓集中度及 honeypot 审查",
        "security_checked": security_checked,
        "security_fresh": security_fresh,
        "security_age_seconds": round(security_age_seconds, 1) if security_age_seconds is not None else None,
        "security_checked_at": checked_at_raw,
        "security_complete": security_complete,
        "invalidation_conditions": ["流动性快速下降", "买盘转弱或卖压增加", "发现权限、持仓集中或 honeypot 风险"],
    }


def build_decisions(results: list[dict[str, Any]]) -> dict[str, Any]:
    for item in results:
        item.update(assess_token(item))
    eligible = [item for item in results if item["decision"] == "SHORTLIST"]
    # Strict mode: only STRONG_WATCH may enter the Telegram candidate shortlist.
    # WATCH remains visible in scan data but is never presented as a recommendation.
    picks = [item for item in eligible if item.get("gem_grade") == "STRONG_WATCH"]
    # Rank from an entry-timing perspective: accelerating real turnover and
    # distributed short-window buyers matter more than stale 24h volume.
    picks.sort(
        key=lambda item: (
            bool(item.get("entry_momentum_confirmed")),
            {"1m": 3, "3m": 2, "5m": 1}.get(
                (item.get("early_entry_signal") or {}).get("window_key"), 0
            ),
            -float((item.get("early_entry_signal") or {}).get("top_buyer_share_pct") or 100),
            (item.get("early_entry_signal") or {}).get("buy_sell_amount_ratio") or 0,
            (item.get("short_window_signal") or {}).get("buy_pressure_pct") or 0,
            (item.get("short_window_signal") or {}).get("buyers") or 0,
            item.get("gem_score", 0),
            item.get("research_score", 0),
        ),
        reverse=True,
    )
    fields = (
        "chain", "token_name", "token_symbol", "token_address", "price_usd", "pool_age_hours", "ave_listing_age_hours", "security_provider",
        "trade_action", "trade_action_reason", "buyer_decision", "buyer_action",
        "buyer_action_reason", "entry_momentum_confirmed", "entry_momentum_blockers", "early_entry_signal",
        "liquidity_usd", "volume_24h_usd", "decision", "gem_score", "gem_grade", "short_window_signal",
        "source_count", "reasons", "objections", "wallet_risk", "risk_observations", "sniper_count", "bundler_count", "binance_web3_bundler_percent", "wallet_quality_gate", "security_status", "security_checked", "security_complete",
        "contract_source_verified", "contract_source_status", "ave_risk_score", "ave_risk_score_pct",
        "ave_risk_score_block_threshold", "ave_risk_level", "ave_risk_flags", "security_provider_results",
        "security_checked_at", "security_fresh", "ave_security_missing_fields", "risk_flags",
        "rugcheck_mint_authority", "rugcheck_freeze_authority", "rugcheck_metadata_mutable",
        "unknown_token_2022_extension_types", "evm_proxy_detected", "honeypot_is_result",
        "ave_creator_percent", "ave_total_supply", "ave_circulating_supply", "ave_circulating_supply_pct",
        "ave_supply_decimals", "ave_supply_mintable", "ave_supply_scarcity_band", "ave_supply_source",
        "ave_top10_holder_percent", "ave_holder_rows_checked", "ave_permissions", "sources",
        "buys_5m", "sells_5m", "buyers_5m", "sellers_5m", "buys_15m", "sells_15m",
        "volume_5m_usd", "volume_15m_usd", "volume_acceleration_ratio", "volume_liquidity_turnover_24h",
        "buyers_15m", "sellers_15m", "price_change_5m_pct", "price_change_15m_pct",
        "url", "social_presence", "social_status", "community_activity_status", "community_activity_verified",
        "community_quality_note", "community_link_reuse_status", "community_link_reuse_risk", "reused_social_links",
        "x_url", "telegram_url", "discord_url", "github_url", "reddit_url", "youtube_url",
        "website_url", "x_followers", "x_followers_status", "x_mention_count", "x_mention_accounts",
        "x_mention_posts", "x_mention_latest_at", "x_mention_disclosure_accounts", "x_mention_quality",
        "creator_launch_history",
        "creator_history_status", "creator_history", "creator_history_hard_block", "creator_history_block_reason", "dexscreener_boosted", "community_takeover", "research_notes",
        "smart_wallet_overlap_count", "smart_wallets", "gmgn_trending", "gmgn_rank", "gmgn_smart_degen_count",
        "gmgn_renowned_count", "gmgn_top10_holder_rate", "gmgn_insider_rate", "gmgn_bundler_rate",
        "gmgn_is_honeypot", "gmgn_rug_ratio", "gmgn_owner_renounced", "gmgn_renounced_mint",
        "gmgn_renounced_freeze", "gmgn_dev_team_hold_rate", "gmgn_creator_hold_rate",
        "gmgn_wash_trading", "gmgn_creator_address", "gmgn_creator_token_status",
        "gmgn_diligence_status", "gmgn_diligence_missing_fields", "early_flow", "wallet_flow", "wallet_flow_source", "wallet_flow_trade_rows",
    )
    # Explain every empty recommendation cycle with counts, not a vague zero.
    from collections import Counter
    blocker_counts = Counter(
        str(reason)
        for item in results
        for reason in (
            list(item.get("objections") or [])
            + list((item.get("wallet_quality_gate") or {}).get("blockers") or [])
        )
    )
    blocker_category_counts = Counter(
        category
        for item in results
        for category in _blocker_categories(
            list(item.get("objections") or [])
            + list((item.get("wallet_quality_gate") or {}).get("blockers") or [])
        )
    )
    security_checked_count = sum(1 for item in results if item.get("security_checked"))
    security_complete_count = sum(1 for item in results if item.get("security_complete"))
    short_signal_count = sum(1 for item in results if (item.get("short_window_signal") or {}).get("available"))
    short_positive_count = sum(1 for item in results if (item.get("short_window_signal") or {}).get("positive"))
    candidates = []
    for item in picks[:5]:
        candidate = {field: item.get(field) for field in fields}
        candidate["chain"] = candidate.get("chain") or "solana"
        candidate["decision"] = item.get("decision_label")
        candidate["smart_wallet_overlap_count"] = item.get("smart_wallet_overlap_count", 0)
        candidate["smart_wallets"] = item.get("smart_wallets", [])
        candidates.append(candidate)

    # Near-misses are diagnostic only. They are never included in the recommendation
    # shortlist or Telegram candidate alerts; every blocker remains visible.
    near_misses = []
    for item in sorted(
        results,
        key=lambda row: (row.get("gem_score", 0), row.get("research_score", 0)),
        reverse=True,
    ):
        if item.get("gem_grade") == "STRONG_WATCH":
            continue
        near_misses.append({
            "chain": item.get("chain"),
            "token_name": item.get("token_name"),
            "token_symbol": item.get("token_symbol"),
            "token_address": item.get("token_address"),
            "gem_score": item.get("gem_score"),
            "gem_grade": item.get("gem_grade"),
            "pool_age_hours": item.get("pool_age_hours"),
            "liquidity_usd": item.get("liquidity_usd"),
            "volume_24h_usd": item.get("volume_24h_usd"),
            "short_window_signal": item.get("short_window_signal"),
            "source_count": item.get("source_count"),
            "security_provider": item.get("security_provider"),
            "security_checked": item.get("security_checked"),
            "security_complete": item.get("security_complete"),
            "wallet_flow": item.get("wallet_flow"),
            "risk_observations": item.get("risk_observations", []),
            "wallet_quality_gate": item.get("wallet_quality_gate"),
            "wallet_flow_source": item.get("wallet_flow_source"),
            "wallet_flow_trade_rows": item.get("wallet_flow_trade_rows"),
            "blockers": list(dict.fromkeys(
                list(item.get("objections") or [])
                + list((item.get("wallet_quality_gate") or {}).get("blockers") or [])
            ))[:8],
            "diagnostic_only": True,
        })
        if len(near_misses) >= 5:
            break
    return {
        "status": "STRONG_CANDIDATES_AVAILABLE" if picks else "NO_STRONG_CANDIDATES" if eligible else "NO_RECOMMENDATION",
        "summary": "仅展示通过严格多源与短线买盘共振门槛的重点候选；普通观察币不会进入推荐榜。研究筛选不是收益保证或买入指令。" if picks else "本轮没有通过严格金狗候选门槛的代币；普通观察币仅留在雷达，不推送推荐。",
        "shortlist_count": len(picks),
        "strong_watch_count": len(picks),
        "watch_only_count": sum(1 for item in eligible if item.get("gem_grade") == "WATCH"),
        "eligible_before_strict_gate_count": len(eligible),
        "diagnostics": {
            "analyzed_count": len(results),
            "security_checked_count": security_checked_count,
            "security_incomplete_count": max(0, security_checked_count - security_complete_count),
            "security_not_checked_count": max(0, len(results) - security_checked_count),
            "short_window_data_count": short_signal_count,
            "short_window_positive_count": short_positive_count,
            "multi_source_count": sum(1 for item in results if int(item.get("source_count") or 0) >= 2),
            "unknown_pool_age_count": sum(1 for item in results if item.get("pool_age_hours") is None),
            "watch_count": sum(1 for item in results if item.get("gem_grade") == "WATCH"),
            "no_recommendation_count": sum(1 for item in results if item.get("gem_grade") == "NO_RECOMMENDATION"),
            "top_blockers": [{"reason": reason, "count": count} for reason, count in blocker_counts.most_common(12)],
            "blocker_category_counts": dict(sorted(blocker_category_counts.items())),
            "blocker_count_semantics": "每个类别按至少命中一条该类拦截原因的代币计数；同一代币可计入多个类别；不是概率或独立事件数。",
        },
        "top_candidates": candidates,
        "near_misses": near_misses,
    }


def classify_radar(x: dict[str, Any]) -> dict[str, Any]:
    """Discovery stages are separate from BUY eligibility and never confuse token age with pool age."""
    pool_age = _finite_number(x.get("pool_age_hours"))
    token_age = _finite_number(x.get("token_age_hours"))
    early_entry_signal = _early_wallet_entry_signal(
        x.get("wallet_flow"),
        use_rolling=pool_age is not None and pool_age >= (5 / 60),
    )
    liq, vol = _num(x.get("liquidity_usd")), _num(x.get("volume_24h_usd"))
    buys, sells = _num(x.get("buys_24h")), _num(x.get("sells_24h"))
    if pool_age is None:
        if token_age is None:
            stage, label = "DATA_PENDING", "发行时间与池龄待核实"
            reasons = ["没有可验证的发行时间或交易池创建时间；保留数据待核，不进入买入推荐"]
        elif token_age < (1 / 60):
            stage, label = "ULTRA_NEW_PRECHECK", "已确认新发行（0–1分钟，交易池待核）"
            reasons = ["发行事件已核实，立即检查合约与创建者；真实交易池年龄尚未确认，不发买入指令"]
        elif token_age < 0.25:
            stage, label = "LAUNCH_PENDING_POOL", "新发行待交易池核验（1–15分钟）"
            reasons = ["发行事件已核实，优先完成合约安全预检并等待真实交易池；池龄未知时不得进入买入推荐"]
        elif token_age < 0.5:
            stage, label = "NEW_TOKEN_RADAR", "新币早期发现（发行源时间）"
            reasons = ["发行源时间显示项目刚出现；交易池年龄仍未知，只进入观察，不直接推荐"]
        elif token_age <= 2:
            stage, label = "WATCH_NEEDS_DATA", "早期观察（交易池数据待补）"
            reasons = ["发行源时间处于早期窗口，但真实交易池年龄未知；等待市场与安全数据"]
        elif token_age <= 6:
            stage, label = "WATCH_ONLY", "观察区（发行后2–6小时）"
            reasons = ["发行源时间显示已超过最早观察窗口；池龄仍未知，不作买入推荐"]
        elif token_age <= 24:
            stage, label = "OUT_OF_RECOMMENDATION", "已过早期发现时段"
            reasons = ["发行源时间显示已超过早期推荐时段；池龄未知，不进入新币推荐榜"]
        else:
            stage, label = "OUT_OF_WINDOW", "超出新币观察范围"
            reasons = ["发行源时间显示已超过24小时；保留历史记录，不进入早期推荐"]
        return {"radar_stage": stage, "radar_label": label, "radar_reasons": reasons}
    age = pool_age
    if age < 2:
        if age < (5 / 60):
            if early_entry_signal.get("confirmed"):
                stage, label = "EARLY_ENTRY_SIGNAL", "发射初期买盘刚出现（进入安全入场复核）"
                reasons = [
                    f"{early_entry_signal.get('window')}已出现{early_entry_signal.get('independent_buyers')}个独立买家，"
                    f"买入占比{early_entry_signal.get('buy_share_pct')}%；这是发射初期样本，不代表安全或买入指令"
                ]
            elif age < (1 / 60):
                stage, label = "ULTRA_NEW_PRECHECK", "刚发射极速预检（0–1分钟）"
                reasons = list(early_entry_signal.get("blockers") or []) + [
                    "立即检查合约、初始流动性与创建者；出现第一批真实独立买家时升级早期信号"
                ]
            else:
                stage, label = "FAST_EARLY", "发射初期观察（等待第一批买盘）"
                reasons = list(early_entry_signal.get("blockers") or []) + [
                    "持续检查发射后1/3/5分钟池内 swap；不等待价格大涨或成交量堆高"
                ]
        else:
            current_short = _short_window_signal(x)
            if early_entry_signal.get("confirmed"):
                stage, label = "CURRENT_5M_ENTRY_SIGNAL", "当前滚动独立钱包买盘出现（进入安全复核）"
                reasons = [
                    f"当前{early_entry_signal.get('window')}观察到{early_entry_signal.get('independent_buyers')}个独立买家，"
                    f"买入占比{early_entry_signal.get('buy_share_pct')}%；不是发射时的旧累计数据"
                ]
            elif age >= 0.5 and liq >= 25000 and vol >= 10000 and buys + sells >= 80 and buys > 0 and sells > 0:
                stage, label = "EARLY_ACTIVE", "早期活跃观察（尚未形成当前独立钱包入场信号）"
                reasons = ["当前成交活跃，但独立钱包买卖/集中度/覆盖证据尚未同时通过严格门槛"]
            elif age >= 0.5:
                stage, label = "WATCH_NEEDS_DATA", "早期观察（流动性或成交活跃度不足）"
                reasons = ["池龄仍在早期范围，但流动性、当前成交或独立钱包数据未达到严格门槛"]
            elif current_short.get("positive") is True:
                stage, label = "FAST_EARLY", "当前短线买盘出现（等待钱包与安全复核）"
                reasons = ["市场短线买盘有迹象，但独立钱包当前滚动窗口未完整确认；严格门槛未通过前不作为买入推荐"]
            else:
                stage, label = "FAST_EARLY", "早期观察（等待当前买盘）"
                reasons = ["只使用当前滚动5分钟交易数据；发射初期累计数据不再当作当前信号，严格门槛未通过前不作买入推荐"]
    elif age <= 6:
        stage, label = "WATCH_ONLY", "观察区（2–6小时，不作早期推荐）"
        reasons = ["超过早期推荐窗口，只保留观察，不发送早期推荐"]
    elif age <= 24:
        stage, label = "OUT_OF_RECOMMENDATION", "已过早期推荐时段（6–24小时）"
        reasons = ["不进入新币推荐榜；如有需要仅在历史观察中保留"]
    else:
        stage, label = "OUT_OF_WINDOW", "超出新币观察范围（超过24小时）"
        reasons = ["从新币推荐与观察榜排除；历史表现另行统计"]
    return {"radar_stage": stage, "radar_label": label, "radar_reasons": reasons}


def build_radar_summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    stages = (
        "ULTRA_NEW_PRECHECK", "LAUNCH_PENDING_POOL", "FAST_EARLY",
        "NEW_TOKEN_RADAR", "EARLY_ENTRY_SIGNAL", "CURRENT_5M_ENTRY_SIGNAL", "EARLY_ACTIVE", "WATCH_NEEDS_DATA",
        "WATCH_ONLY", "DATA_PENDING", "OUT_OF_RECOMMENDATION", "OUT_OF_WINDOW",
    )
    by_chain: dict[str, dict[str, int]] = {}
    totals = {stage: 0 for stage in stages}
    for item in results:
        chain = str(item.get("chain") or "unknown").lower()
        bucket = by_chain.setdefault(chain, {stage: 0 for stage in stages})
        stage = str(item.get("radar_stage") or classify_radar(item)["radar_stage"])
        if stage in totals:
            bucket[stage] += 1
            totals[stage] += 1
    return {
        "discovered_total": len(results),
        "by_stage": totals,
        "by_chain": by_chain,
        "note": "池龄0–2小时持续追踪最早1分钟/3分钟/5分钟独立钱包买盘；出现早期信号即进入安全入场复核，不等待价格大涨或成交量堆高。合约、LP、创建者、持仓和数据覆盖硬门槛仍全部保留；雷达收录不等于买入推荐。",
    }
