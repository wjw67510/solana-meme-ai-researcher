# Full Project Coverage and Risk Audit

Audit baseline: main commit `b59f0cf6abd96ba1009dc7ad3ff6913da5edb841` (2026-12-06). This document distinguishes code paths, scheduled execution, and live provider validation. A module existing in source code does not prove its upstream service is currently returning complete data.

## Last observed production snapshot

The most recent successful main-branch research artifact inspected during this audit was run #921, triggered by a push (not by the scheduled cron). It analyzed 280 tokens and recorded 184 provider errors, 27 security-provider checks and 0 strict recommendations. Per-chain, only five tokens were sent through the security-check selection cap; every checked token was still marked security-incomplete. The X report showed 8/8 feeds returning HTTP 404 and zero matched posts. GeckoTerminal returned HTTP 429 and its circuit breaker skipped seven remaining pool-trade requests; Flaunch returned HTTP 522; Moonshot had a DNS lookup failure. Launchpad adapter counts included Bags 120, Raydium LaunchLab 30, LetsBonk 30 and Clanker Base 20, while on-chain event-ledger counts were zero in that snapshot. These are observations from that specific run, not claims about the state of every later run.

## Current coverage

| Area | Implemented in code | Important live/coverage limit |
|---|---|---|
| Market discovery | DexScreener token profiles and GeckoTerminal new pools across Solana, BNB Chain, Base and Ethereum | Public endpoints can rate-limit, delay, omit tokens or return partial fields |
| Launch discovery | Pump.fun, Raydium LaunchLab, Meteora DBC and Heaven Solana program-log listeners; LetsBonk, Moonshot, Bags, Clanker and Flaunch public adapters; Flap, Four.Meme, Genius.fun and Zora event listeners | Each adapter needs repeated live schema/uptime validation. Meteora DBC does not prove a specific brand such as Bags, Jupiter Studio or Heaven. Do not infer brand from mint suffix |
| Early swap flow | GeckoTerminal recent pool trades, up to three eligible pools per chain and 12 pool-trade requests per main scan; bounded Solana direct-funder lookups | This is not a gapless first-five-minute transaction index. Recent-trade APIs can omit the earliest swaps on busy pools. Creator funding links are only decoded for Solana and only explicit SOL transfers are counted |
| Public wallet watch | Explicit watchlist; Solana native balance, recent signatures and SPL holdings; candidate overlap | No default verified institution wallet list. EVM currently observes native balance/nonce, not candidate-token holdings. A current balance is not proof of a fresh buy |
| Token security | EVM GoPlus + Honeypot.is, optional AVE; Solana RugCheck + GoPlus Solana Beta + SPL/Token-2022 mint base-authority RPC read | Solana security remains deliberately partial: no complete sell simulation/honeypot verdict, and not every Token-2022 extension is independently decoded. The current strict gate therefore does not mark Solana reports complete |
| X / public-post watch | Categorized ecosystem/public-figure/on-chain research watchlist; exact-contract mentions; unique cashtag + explicit launch/endorsement/warning matching; exact-address launch posts enter a 48h ledger and the newest 2h are replayed into bounded market enrichment; separate Telegram observation alerts and forward-price observations | RSS mirrors are not the official X API and may be unavailable; identity labels are not real-time verification. Coverage is a curated list, not every account. EVM posts without one explicit chain are rejected. Post time is never treated as token creation time. Social signals never change recommendation scoring or risk gates |
| Recommendation | Transparent rule score, hard risk blockers, minimum market activity, age and multi-source gates; WATCH is separated from STRONG_WATCH | STRONG_WATCH is a research shortlist, not a probability or buy instruction. A strict gate can correctly produce zero recommendations |
| History / backtest | Snapshot history, token follow-up and cross-token wallet observations | Adjacent snapshots are not a strategy backtest. Survivorship, discovery delay, missing prices, liquidity and executable slippage still need dedicated evaluation |
| Automation | GitHub Actions scheduled scans and short-duration launch listeners; reports uploaded as artifacts | GitHub scheduling is not a 24/7 service. Five-minute cron may be delayed; a 210-second listener leaves gaps between runs. Public RPC quotas and concurrent state commits can cause missing observations |

## Audit findings addressed in PR #47

1. X-mentioned tokens could disappear from a latest-token feed before their +1h/+6h/+24h performance window was recorded. The follow-up ledger now selects up to eight tracked tokens per scan and re-queries their public token-pair price even when they are no longer in the current candidate list.
2. Meteora DBC token mint suffixes were used to guess “Jupiter Studio”. This is not reliable brand evidence. DBC events are now labelled as DBC with brand unconfirmed.
3. Market API parsing accepted non-finite numbers and assumed nested objects were well-formed. Market normalization and recommendation scoring now reject NaN/infinity and tolerate malformed nested fields.
4. Multiple scheduled workflows can write different state files to `main` at nearly the same time. State writers now fetch/rebase before committing and retry non-fast-forward pushes up to three times. The main CI workflow uses read-only permissions by default and grants write access only to its research job.
5. Several modules lowercased token/creator addresses without considering chain semantics. Solana base58 addresses are case-sensitive, unlike EVM hex addresses. A shared chain-aware identity helper now preserves Solana case and normalizes EVM addresses; regression tests cover history, creator, cross-token and X matching.
6. The latest production snapshot showed all eight default `rsshub.app` X feeds returning HTTP 404. The default feed host has been changed to a primary public mirror with two fallbacks; reports now distinguish connected, fallback-connected, partial and unavailable. This needs a fresh scheduled run to confirm the mirrors actually serve posts.
7. The latest production snapshot also showed GoPlus Solana Beta returning unrecognized/unsuccessful responses. Current API documentation requires Bearer Authorization; the code now requires optional `GOPLUS_API_KEY` and reports the provider as unconfigured when absent, instead of counting failed anonymous requests as completed checks.

## Remaining priority work

### P0 — operational proof
- The repository contains five-minute cron definitions, but the Actions history inspected during this audit had no `schedule`-event runs. A successful push-triggered scan exists, but this does not prove the cloud schedules are firing. Verify Actions are enabled for the repository/default branch and confirm a real scheduled run before calling this autonomous monitoring.
- Confirm every scheduled workflow's latest successful run, not just unit tests.
- Add source health timestamps, last successful fetch, last error, records received, and stale-data alarms to each source.
- `main` currently has no branch-protection rule, while automation persists data by committing directly to `main`. Move runtime state to a dedicated data branch/artifact store first; then protect source `main` with required CI checks without breaking state writers.
- Confirm the Telegram bot receives a test alert and that alert deduplication survives concurrent runs.

### P1 — early launch coverage
- Replace recent-trade-only inference with bounded transaction/signature backfill per mint and explicit swap decoding, including slot/time coverage and pagination status.
- Persist the first observed pool snapshot and continue following tokens after they leave discovery feeds; report delisted/unavailable tokens rather than silently dropping them.
- Add EVM token-balance overlap for explicitly configured public wallets; validate all wallet labels with source URL, role, confidence and verification date.
- Decode Meteora DBC launch configuration/accounts before attributing a launch to Bags, Jupiter Studio or Heaven. Keep unknown when evidence is absent.
- Validate LetsBonk, Bags, Flaunch and Clanker endpoint response schemas against live responses and record provider health.

### P1 — security coverage
- Decode relevant Token-2022 extensions, including permanent delegate, transfer hook, transfer fee and default account state; do not treat base mint authority checks as a complete Token-2022 audit.
- Add a clearly scoped sellability/simulation source for Solana only if a reliable, free and permitted endpoint is available; otherwise retain UNKNOWN and block strict recommendations.
- Track provider report age and recheck critical security signals before any candidate alert.

### P2 — evaluation quality
- Build an outcome ledger that retains winners and losers, tokens that disappear, detection delay, liquidity at detection, peak/trough, drawdown and executable-volume constraints.
- Measure recommendation precision and false-positive rates on out-of-sample data; avoid using future outcome fields as detection-time features.
- Keep KOL metrics separated by chain, post type, paid-promotion disclosure, first-observation delay and sample count. Never score ticker-only mentions or unverified account identity.
- Validate public RSS mirror health on repeated scheduled runs; the current parser and Telegram channel are tested with fixtures, but code-level tests do not prove RSS hosts are live or that every post is captured.

## Repository hygiene observations

At audit time, older open PRs #3, #16, #38 and #39 are based on stale branches and are not mergeable. Do not merge them blindly: #39 documents an earlier wallet-flow state, while the current main pipeline already contains a newer integration. Review or close stale PRs individually after comparing their unique changes with main.

No private keys, seed phrases, signing or automatic trading are part of this project. Public wallet observations and token screening cannot guarantee safety or returns.
