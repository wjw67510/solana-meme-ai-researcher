# Full-repository Golden Discovery Audit — 2026-12-20

## Scope and evidence boundary

This is a source-level audit of the current `main` tree and available GitHub Actions evidence. It is not a fresh full production scan: the connector exposed a successful PR CI run, but that run skipped the research job and had no research artifacts. Therefore no live provider coverage or candidate outcome is claimed here.

Files reviewed:
- `README.md`
- `docs/FULL_PROJECT_AUDIT.md`
- `docs/OPERATIONS.md`
- `src/meme_researcher/pipeline.py`
- `src/meme_researcher/decision.py`
- `src/meme_researcher/ave.py`
- `src/meme_researcher/gmgn.py`
- `src/meme_researcher/binance_web3.py`
- `src/meme_researcher/history.py`
- `src/meme_researcher/telegram.py`
- Open issues #287, #291, #349; merged PR #348; open PR #347.

## Executive verdict

The repository is not yet meeting the user's stated objective: discover promising tokens early from AVE, Binance Web3 and GMGN home/ranking surfaces, evaluate momentum and survival risk, and send a small, high-quality, explainable shortlist.

There is substantial code, but source coverage, execution proof, and recommendation quality are not joined into a verifiable loop. The system must not claim "golden coin detection" based on adapters or passing unit tests.

## Critical findings

### P0 — The main discovery sources are not all available in the zero-key default path

- `ave.py::discover_market_tokens` immediately returns an empty list when `AVE_API_KEY` is absent. The code covers hot/meme/new/gainer and chain trending topics only when configured.
- `gmgn.py::_run_cli` immediately returns an error without `GMGN_API_KEY`; `enrich_with_gmgn` skips discovery when the key is absent.
- `binance_web3.py::discover_homepage_tokens` has public rank-board code for 5m trending/newest/volume and Meme Rush lifecycle, but code presence does not prove the current upstream endpoint is stable or that scheduled runs ingest all pages/rows.
- The pipeline currently labels AVE and GMGN as optional and uses GeckoTerminal trending as a no-key substitute. A substitute feed is not the same as monitoring the exact homepage lists the user asked for.

**Impact:** The default free run can miss the very homepage candidates the user expects. This is a direct product requirement gap, not a scoring tweak.

### P0 — There is no fresh live scan evidence in the CI run checked for this audit

- The latest PR check inspected was run #50557856819: unit tests succeeded; the research snapshot job was skipped because it was a PR check; no research artifacts were present.
- The full-project audit document still cites a much older production snapshot (280 analyzed, 184 provider errors, 27 security checks, zero strict recommendations). That snapshot is useful as a warning, but it is not evidence of current live source health.
- A successful test-only workflow must never be described as a successful market scan.

**Impact:** We currently cannot prove that today's feeds are being polled, that records enter the pipeline, or that Telegram receives valid shortlist messages.

### P0 — Discovery and recommendation eligibility are conflated

- The pipeline uses `homepage_whitelist_candidates` as the input to strict `build_decisions` per chain.
- `is_homepage_whitelist_candidate` recognizes explicit AVE, GMGN, Binance Web3 and CoinWings provenance. New pools and launchpad discoveries alone do not qualify for strict recommendation.
- The decision function rejects EVM candidates when source verification is false or unknown; requires a fresh (15-minute) complete AVE contract-risk response; requires complete, provider-attested swap coverage; and requires known creator-wallet behavior.
- Early candidates can be discovered and scored in the general result set but still never reach the strict recommendation shortlist.

**Impact:** Some safety gates are defensible for a "trade-ready" label, but using the same gate as the only recommendation funnel can suppress promising early observations. The design must explicitly separate RADAR, HIGH-RISK OBSERVE, STRONG WATCH and NO-TRADE/BUY-ELIGIBLE. Do not relax catastrophic risk blockers.

### P1 — The strict gate is likely too dependent on unavailable/incomplete fields

- The recommendation gate currently requires `ave_risk_checked` and `ave_security_complete` even though other security sources (GoPlus, Honeypot.is, RugCheck, Binance audit) are present.
- The gate also requires a fresh security timestamp and complete provider-attested pool swap coverage. If the source does not provide creator wallet or the trade feed does not attest complete coverage, candidates cannot pass.
- EVM source verification unknown is a hard blocker.
- The repository audit already documents partial Solana security and incomplete sell simulation. This means a zero strict shortlist may be a predictable outcome of the current data contract, not proof that no good candidates existed.

**Impact:** Security uncertainty should prevent BUY eligibility, but it should not erase a strong, source-backed observation candidate from the research radar. Independent security sources should be combined by field/provenance rather than requiring one provider to supply every field.

### P1 — Homepage observations are not yet a durable ranking-history product

- AVE and Binance modules normalize board provenance, but the reviewed pipeline/history schema does not demonstrate a durable, timestamped per-board observation ledger retaining rank entry/exit and rank movement.
- The user's screenshot example cannot be replayed from a durable raw homepage snapshot unless that payload was captured elsewhere.
- A current rank or source label alone is insufficient to measure whether the system saw a token early.

**Impact:** Missed winners cannot be explained accurately without first-seen times, board rank snapshots, source health and replayable raw evidence.

### P1 — Market flow is incomplete and rate-limited

- The prior audit records GeckoTerminal HTTP 429 and request-budget skips.
- The current pipeline caps and rotates pool trade requests. Rotation is fairer than starvation, but it does not guarantee first-five-minute coverage.
- The prior audit records that some launchpad event ledgers were empty in the inspected run, despite adapters returning rows.
- BSC public RPC log coverage has recently required failover work; a provider appearing in a fallback list is not live validation.

**Impact:** Buy/sell breadth, first buyer timing and early acceleration can be incomplete or delayed.

### P1 — Telegram semantics risk confusing radar alerts with recommendations

- The Telegram renderer includes a binary "可考虑买入 / 不买" final label for candidate details.
- Other alert functions report radar/activity and cross-source observations.
- These must be clearly separated in message headers and severity so an observation alert is never interpreted as a recommendation.

**Impact:** Even when the decision engine blocks trade eligibility, the user can perceive a weak observation alert as a recommended coin.

### P2 — Outcome evaluation is not yet strong enough to optimize "golden coin" quality

- Snapshot history and recommendation follow-up exist.
- The README and prior audit explicitly warn that adjacent snapshot changes are not a strategy backtest.
- The system needs an all-candidate outcome ledger, including winners, losers, disappeared tokens, rug/liquidity exits, detection delay, max drawdown, liquidity at signal, and realistic slippage/fees.
- Avoid training or tuning only on famous winners such as the user-provided missed example; that would introduce hindsight bias.

## Required correction architecture

1. **Homepage ingestion first:** AVE, Binance Web3 and GMGN boards should be independent source adapters with explicit source status, pagination, first-seen time, rank, raw metric window and payload provenance. Default no-key path must report which feeds are genuinely accessible without authentication. Do not bypass provider access controls.
2. **Unified observation ledger:** persist every board observation keyed by chain + full contract address + source + board + observation time. Retain rank movement and disappearance. Preserve source-specific metrics; do not overwrite incompatible windows.
3. **Two-stage decision engine:** source-backed discovery enters RADAR immediately. Then classify WATCH / HIGH-RISK OBSERVE / STRONG WATCH / NO-TRADE / BUY-ELIGIBLE. Catastrophic hard stops remain hard stops. Unknown fields lower confidence and block BUY but should not delete a radar record.
4. **Cross-source corroboration:** compare homepage listing, independent pool data, liquidity, 1m/5m/15m buy/sell flow, distinct buyer/seller breadth, holder concentration, creator/deployer behavior, and liquidity changes.
5. **Source-health telemetry:** last success, last error, HTTP status/rate limit, rows fetched/parsed/rejected, candidates admitted, data age, polling gaps, and per-source coverage status.
6. **One Telegram path with explicit alert class:** RADAR is not a recommendation. Only a separate strong-watch/BUY-eligible state may be rendered as a recommendation, with evidence coverage and blockers.
7. **Replay and out-of-sample scoring:** include the user-provided BSC contract `0x5384d176485abf7bfa98c97092771c6db24e7777` as a missed-observation fixture, but do not label it a safe winner: later reports described liquidity withdrawal. Replay early state without future data, and replay the later risk state separately.
8. **Operational proof:** scheduled main-branch scan must produce an artifact with source-health summary, candidate ledger, shortlist, rejection reasons, Telegram delivery receipt, and outcome tracking. Unit tests alone are insufficient.

## Priority implementation sequence

- **P0.1:** run a main-branch live scan and obtain artifact; report source availability and actual feed records.
- **P0.2:** map every source through fetch → normalize → merge → score → classify → alert; prove candidate counts at each stage.
- **P0.3:** separate homepage radar admission from strict BUY gate and clarify Telegram alert classes without weakening hard safety blockers.
- **P1.1:** implement durable homepage observation history and rank-change replay.
- **P1.2:** remove single-provider AVE completeness as a universal requirement only where independently equivalent evidence is present; preserve field-level provenance and UNKNOWN states.
- **P1.3:** improve bounded trade-feed coverage and BSC RPC/launchpad health with transparent gaps.
- **P2:** evaluate precision, recall, false positives, missed winners, detection delay, max drawdown and executable liquidity on time-separated samples.

## Repository state at audit time

- PR #348 merged: history sharding and BSC public RPC failover code landed. This addresses storage/provider resilience, not gold-candidate discovery quality.
- PR #347 open: additional artifact checkpointing for large history. Do not count as merged.
- Issue #287 open: dynamic scoring, token monitoring and paper-trading loop.
- Issue #291 open: zero-key/no-paid-provider constraint.
- Issue #349 open: homepage-first AVE/Binance Web3/GMGN discovery.

## Acceptance criteria

The project is not complete until a real scheduled or manually triggered main-branch research run demonstrates:
- each source's actual status and fetched/parsed row counts;
- homepage candidates admitted to the observation ledger even without a DEX pool;
- explicit reasons for every candidate rejected from higher tiers;
- a small shortlist with explainable positive evidence and separate risk evidence, or an honest "no strong candidates" result;
- Telegram message type matches the decision tier;
- replayable outcome data includes winners and losers;
- all relevant CI and integration tests pass.

No promise of a "golden coin" or profit is possible. The engineering target is higher-quality early discovery, fewer false positives, measurable missed-winner recall, and honest uncertainty.
