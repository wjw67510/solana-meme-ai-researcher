from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

def _num(v: Any):
    try:
        n=float(v)
        return n if n>0 else None
    except (TypeError,ValueError):
        return None

def _dt(v):
    try:
        d=datetime.fromisoformat(str(v).replace("Z","+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError,ValueError):
        return datetime.now(timezone.utc)

def update_golden_tracker(path: Path, results: list[dict[str,Any]], generated_at: str|None=None):
    """Track all first-seen tokens, including losers; never invent pre-discovery highs."""
    now=_dt(generated_at)
    try:
        data=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError,ValueError):
        data={}
    tokens=data.get("tokens",{}) if isinstance(data,dict) else {}
    if not isinstance(tokens,dict): tokens={}
    new_count=0
    for x in results:
        chain=str(x.get("chain") or "").lower()
        address=str(x.get("token_address") or "").strip()
        if chain not in ("solana","bsc","base","ethereum") or not address: continue
        metric=_num(x.get("market_cap_usd"))
        metric_name="market_cap"
        if metric is None:
            metric=_num(x.get("fdv_usd"))
            metric_name="fdv_proxy"
        if metric is None: continue
        key=f"{chain}:{address.lower()}"
        row=tokens.get(key)
        if row is None:
            row={"chain":chain,"address":address,"symbol":x.get("token_symbol","N/A"),
                 "name":x.get("token_name","Unknown"),"first_seen_at":now.isoformat(),
                 "initial_market_cap_usd":metric,"peak_market_cap_usd":metric,
                 "peak_at":now.isoformat(),"metric":metric_name,"observations":0}
            tokens[key]=row
            new_count+=1
        if row.get("metric") != metric_name: continue
        initial=float(row["initial_market_cap_usd"])
        if metric>float(row.get("peak_market_cap_usd") or 0):
            row["peak_market_cap_usd"]=metric
            row["peak_at"]=now.isoformat()
        row.update({"current_market_cap_usd":metric,"last_seen_at":now.isoformat(),
                    "observations":int(row.get("observations",0))+1,
                    "current_multiple":round(metric/initial,4),
                    "peak_multiple":round(float(row["peak_market_cap_usd"])/initial,4),
                    "drawdown_from_peak_pct":round((metric/float(row["peak_market_cap_usd"])-1)*100,2),
                    "price_change_1h_pct":x.get("price_change_1h_pct"),
                    "price_change_24h_pct":x.get("price_change_24h_pct"),
                    "liquidity_usd":x.get("liquidity_usd"),"volume_24h_usd":x.get("volume_24h_usd"),\n                    "risk_flags":x.get("risk_flags") or [],"security_status":x.get("security_status") or x.get("ave_security_status"),\n                    "decision":x.get("decision"),"url":x.get("url")})
    cutoff=now-timedelta(hours=24)
    cohort=[v for v in tokens.values() if _dt(v.get("first_seen_at"))>=cutoff]
    observed=[v for v in cohort if int(v.get("observations",0)) >= 2]
    observed.sort(key=lambda v:float(v.get("peak_multiple") or 0),reverse=True)
    keep=now-timedelta(days=7)
    tokens={k:v for k,v in tokens.items() if _dt(v.get("first_seen_at"))>=keep or _dt(v.get("last_seen_at"))>=keep}
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps({"updated_at":now.isoformat(),"tokens":tokens},ensure_ascii=False,indent=2),encoding="utf-8")
    return {"tracked_tokens":len(tokens),"new_tokens":new_count,"cohort_count_24h":len(cohort),
            "top_10_24h":observed[:10],
            "observed_count_24h":len(observed),
            "awaiting_followup_count_24h":len(cohort)-len(observed),
            "note":"按首次观测后的市值倍数排序；无市值时使用FDV代理并单独标记；包含失败样本，不补造历史高点。"}
