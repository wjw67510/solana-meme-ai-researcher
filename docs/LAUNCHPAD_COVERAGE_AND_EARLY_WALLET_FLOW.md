# Launchpad coverage and early-launch wallet analysis

This file separates implemented discovery from protocol-family detection and future work. A provider name in this document is not evidence that its feed is already active.

## Current repository coverage

| Source / family | Current status | Important limitation |
|---|---|---|
| Raydium LaunchLab | Existing public new-mint adapter and Solana program-log listener | LetsBonk and other LaunchLab-based brands are not yet reliably separated by launchpad identity |
| Meteora DBC | Existing on-chain pool-initialization listener | Bags, Jupiter Studio and Heaven use or are associated with Meteora DBC infrastructure; a DBC event alone does not prove which brand launched it |
| Flaunch | Existing Base new-token adapter | Endpoint/schema still needs live validation and monitoring |
| Clanker | Existing Base/Ethereum adapter | Public feed availability and response shape need live validation |
| Moonshot | Existing Solana new-token adapter | Must cross-check with pool/market data |
| Zora Coins | Not yet integrated | Official docs publish a factory address on Base; a production event decoder and live tests are still required |
| Genius.fun | Not yet integrated | No verified free public discovery API/contract event decoder in this project yet |
| LetsBonk | Partially covered through LaunchLab-family discovery | Brand attribution and launch-specific account decoding are not complete |
| Bags | Partially covered through Meteora DBC event family | Official Bags API documentation requires an API key; no key or paid service is assumed |
| Jupiter Studio | Partially covered through Meteora DBC event family | Brand attribution and launch-specific decoder are not complete |
| Heaven | Partially covered only if its launch is visible through monitored DBC/market feeds | Dedicated provider/decoder is not implemented |

## Early launch wallet-flow analysis

The new wallet_flow.py module adds a deterministic analysis core for normalized, read-only transaction observations:

- 1-minute, 3-minute and 5-minute transaction counts and unique buyer counts
- first-three-slot buyer list as a sniper-timing indicator (not proof of malicious intent)
- creator-funded wallets only when an explicit decoded native-token transfer from the creator to the buyer is supplied
- shared-funder clusters only when explicit decoded transfers show a common funder
- liquidity change only when at least two timestamped liquidity observations exist
- missing evidence is listed instead of being treated as safe

### Not yet wired to the live scanner

This analysis core is not yet connected to a continuous per-token transaction poller or the report/Telegram pipeline. The current Solana listener discovers launch transactions; it does not yet continuously fetch and decode every token's first five minutes of swaps, funding transfers, and pool reserve changes. Therefore do not describe these metrics as live monitoring until that integration and live-provider validation are complete.

## Free-first provider constraints

- Bags' official API docs state that API requests require an API key. This repository does not silently create an account or add a paid key.
- Zora's public REST API documentation describes an API-key header. The Base factory address is documented, but a factory event decoder still needs implementation and test vectors.
- For Solana launchpads sharing LaunchLab/Meteora infrastructure, on-chain family detection can be free via public RPC, but reliable brand attribution requires decoding launch-specific configuration/accounts. A shared program event must not be relabelled as a brand without evidence.
- Public RPC endpoints can throttle, drop WebSocket connections, or have limited history. Persistent cursors, gap detection, retry/backfill and per-source health metrics are required before calling coverage reliable.

## Next engineering sequence

1. Decode and validate LaunchLab and Meteora DBC account layouts so launchpad brand attribution is evidence-based.
2. Add Zora Base factory event decoding with fixtures from real transactions.
3. Add optional, explicitly configured Bags/Zora API enrichment only after free/no-key terms and quotas are confirmed.
4. Build per-mint first-five-minute swap polling and transaction decoding, with deduplication and time-bounded backfill.
5. Track liquidity snapshots from pool reserves and emit deltas with source timestamps.
6. Add tests and unbiased forward outcomes before enabling any candidate alert.
