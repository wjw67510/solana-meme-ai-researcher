# Solana Meme AI Researcher

免费优先的 Solana、BNB Chain、Base 与 Ethereum Meme 代币公开数据研究项目。

## Early launch flow tracking

Each scheduled research pass now stores a per-token observation and compares it with the prior pass:
- 5-minute unique-buyer count delta when the provider supplies it;
- liquidity USD change between scans;
- 5-minute buy/sell ratio when both sides are present;
- creator and launch-wallet provenance only when explicitly supplied by a source;
- sniper-wallet list only when a provider returns wallet-level evidence.

The first observation is a baseline, not a trend. Missing creator, sniper, or wallet-linkage data stays unknown. Aggregate buyer counts are not treated as proof of independent wallet identities, and no wallet is copied or traded automatically.

Launchpad coverage is broader but not uniformly live-verified: Pump.fun, Raydium LaunchLab, Meteora DBC and Heaven have Solana on-chain event listeners; LetsBonk, Moonshot, Bags, Clanker and Flaunch have public discovery adapters; Flap, Four.Meme, Genius.fun and Zora have separate event/listener workflows. A Meteora DBC event alone cannot identify whether a launch came from Bags, Jupiter Studio or another DBC partner, so brand attribution stays unknown until its launch configuration is decoded. Provider schemas and uptime still require ongoing live validation.

## 当前版本（v0.9.0 多角色研究团队开发中）

- 多源发现 Solana、BNB Chain、Base 与 Ethereum：DexScreener 最新 token profiles + GeckoTerminal 最新新池列表 + AVE（配置 Key 时）；按链与完整合约地址去重。\n- 新增早期新币决策名单：显示候选币名、合约地址、池龄、流动性、成交量、入选理由、反对理由和安全验证状态；无合格候选时明确显示暂不推荐。\n- 严格金狗候选必须同时通过真实池龄、流动性/成交、5m/15m独立买家、多源交叉，以及 AVE 合约权限/蜜罐/创建者比例/持仓数据完整性检查；普通观察币不进入推荐榜。候选仅供研究，不是买入指令。
- 拉取交易池公开指标：流动性、24 小时成交量、买卖笔数、价格波动、FDV、交易池年龄。
- 透明规则评分与风险提示；多角色报告说明数据、研究、风险、回测和工程检查职责。
- 输出 JSON 与 Markdown 报告。
- GitHub Actions：推送/PR 自动单元测试；Solana 专用监听每轮运行约 270 秒，状态成功保存后通过 repository_dispatch 自动接续下一轮，整点小时定时任务作为恢复后备；主研究快照由发行事件保存后的 dispatch 触发，并保留小时级定时后备。GitHub 调度、排队和公共 RPC 仍可能延迟；也支持手动运行。
- 每次成功采集后，将代币价格与当时评分追加保存到仓库历史记录，供后续连续时点复核。\n- 自动比较相邻快照中相同代币的价格变化，显示样本数、平均变化和正向样本比例；样本不足时明确显示不足，不伪造回测成绩。\n- Actions 自动保存历史记录，避免每次运行后历史数据丢失；数据文件变更不会触发重复采集。\n- 研究报告以 GitHub Actions Artifact 保存 14 天。

## 官方生态 / 公众人物动态雷达

- 默认观察名单覆盖 Solana、Base、BNB Chain 生态账号，发射平台、项目创始人、公众人物和链上研究账号；可通过 Actions Variable `X_WATCH_FEEDS_JSON` 配置最多30个公开账号源。
- 动态按“新币发行/上线、明确看好/支持、风险警告”分类。可用完整合约地址关联候选；没有合约地址时，只接受**唯一候选代号 + $CASHTAG + 明确措辞**，普通币名或代号提及不作匹配。
- 旧版“完整合约地址提及”统计保持独立；新增动态线索只进入观察提醒和报告，**不改变金狗评分、买入门槛或安全过滤**。重复代号对应多个候选时不猜测匹配。
- Telegram 动态提醒会去重，明确标示账号、原帖、代币合约和匹配方式；这是关注线索，不是买入推荐。账号名单分类不等于 X 实时认证，需核实账号是否本人、是否被盗号或付费推广。
- 若明确“新币发行/上线”的公开帖子包含可识别的 Solana Mint，或带有唯一明确链信息的 EVM 合约地址，会进入最多48小时的线索账本；下一轮仅对最近2小时的线索尝试行情/交易池补查。该线索不会跳过安全、流动性和真实买盘检查；帖子时间绝不冒充代币创建时间。
- 当前通过公开 RSS 镜像读取 X 公开帖子，**不是 X 官方 API，也不能保证覆盖所有官方、大 V 或名人账号**。镜像延迟、限流、404 或完全不可用时会报告 partial/unavailable，不能将未知说成“没有人提及”。
- DexScreener 提供的项目社交链接仍属于项目自填/公开元数据，不能证明账号真实或社区活跃。

## 智能钱包观察（可选）

- 配置 GitHub Actions Secret：`PUMP_API_KEY`，从 Pump.fun 官方开发者控制台申请获批的免费只读 API Key。
- 每轮扫描读取 Pump.fun 周度 PnL 排行榜，建立公开观察钱包列表，并在候选币的公开持仓数据可匹配时标记钱包重合。
- 钱包榜单只用于发现观察对象，不代表未来收益；本功能不连接钱包、不读取私钥、不签名、不跟单、不交易。
- 未配置 Key 时，钱包监控会明确显示未启用，不影响其他新币扫描。

### 自定义公开钱包观察（可选，无需 API Key）

- 在仓库中创建 `data/public_wallets.json`，格式为 `{"wallets":[{"chain":"solana","address":"公开钱包地址","label":"备注"}]}`。
- 支持 Solana、BNB Chain（bsc）、Base、Ethereum；每轮最多查询前 20 个地址的原生币余额和近期活动。
- 这是只读公开 RPC 观察，不会自动发现聪明钱，也不读取代币持仓明细；余额和活动不能证明钱包盈利或持有某个候选币。
- 没有名单时报告显示“未配置”，不影响其他扫描。

## GoPlus Solana Beta（可选）

- 当前 GoPlus Solana Token Security Beta 接口要求 Bearer Authorization。若你已有获批的 GoPlus API Key，可在 GitHub Actions Secrets 中添加 `GOPLUS_API_KEY`；未配置时程序会明确标记未启用，不再把必然失败的匿名请求计作一次安全检查。
- 即使配置成功，该接口仍不等于真实买入/卖出模拟或完整蜜罐检测，Solana 严格安全门槛不会因此自动放开。

## AVE 多榜发现与合约风险（推荐配置）

- 在 AVE Cloud 注册并创建数据 API Key：https://cloud.ave.ai/ （官方文档说明 API Key 通过请求头 `X-API-KEY` 使用；数据 API 与交易 API 不同，本项目只调用只读数据接口）。
- 打开 GitHub 仓库 Settings → Secrets and variables → Actions → New repository secret。
- 名称填写 `AVE_API_KEY`，值粘贴 AVE Cloud 生成的 Key。不要把 Key 发到聊天、写进代码或提交到仓库。
- 配置后，每轮扫描才会实际读取 AVE 排行榜与合约风险报告；未配置时只运行 DexScreener 公共数据，并在报告/Telegram 状态中明确提示。

## 已推荐代币逐轮回验

- 每次扫描先复查此前进入严格推荐名单的代币，再登记本轮新推荐。
- 按链 + 完整合约地址隔离，记录推荐时基准价、当前价、当前倍数、历史最高倍数、最大回撤和流动性变化。
- 代币离开最新发现列表后，最多每轮补查 20 个历史推荐合约的公开交易池；只接受合约地址精确匹配的池子。
- 每次出现新的严格推荐时，先将上一轮已推荐代币的复查结果（上涨/下跌、当前倍数、历史最高倍数、回撤和流动性变化）发送到 Telegram，再发送新币提醒；大幅异常会额外触发去重风险警报。疑似跑路只是风险预警，不等于链上确认。
- 公开行情源查不到、限流或数据缺失时显示“本轮未取得数据”，不会将未知价格/流动性当成零，也不会伪造涨幅倍数。
- 跟踪状态保存在 `data/recommendation_tracker.json`，告警去重状态保存在 `data/recommendation_followup_alerts.json`。

## Telegram 新币提醒（可选）

- 配置 GitHub Actions Secrets：`TELEGRAM_BOT_TOKEN` 与主频道 `TELEGRAM_CHAT_ID`。也可直接打开 https://github.com/wjw67510/solana-meme-ai-researcher/settings/secrets/actions 。
- 可选增加 `TELEGRAM_CHAT_IDS`，填写额外频道/群组 ID，多个 ID 用英文逗号分隔；主频道仍由 `TELEGRAM_CHAT_ID` 指定，重复 ID 会自动去重。机器人必须已加入每个目标频道/群组，并具备发消息权限。
- 多频道逐个独立记录发送状态：某个频道发送失败，只会在后续扫描补发给该频道，不会重复轰炸已成功的频道；旧版主频道发送记录继续兼容。
- 每轮最多发送 10 个候选，先按早期发现与多源证据排序；这只是观察提醒，不会因增加频道而放松安全拦截或变成买入信号。
- 没有候选时不发送新币提醒。机器人只发送消息，不连接钱包、不签名、不交易。

## 自动化多角色研究团队

每轮扫描都会执行九个研究岗位：总指挥、链上与市场数据、社交社区、创建者历史、聪明钱钱包、合约风险、统计回测、反方质疑、最终决策。每个候选都会生成角色复核证据，汇总到 JSON/Markdown 报告；不是只在 README 中列岗位名称。

当前使用本地可复现的确定性研究角色，不需要付费模型 API。每个候选均输出九个岗位的执行记录、证据和阻断项；它不等于九个独立常驻 LLM 代理。未接入的数据（例如 X 粉丝、真实互动、创建者历史）会明确标为未知。完整岗位与边界见 [docs/TEAM_ROLES.md](docs/TEAM_ROLES.md)。

## 手机管理

1. 打开仓库的 Actions 页面。
2. 选择 **Project checks and multi-chain research**。
3. 点击 **Run workflow** 可立即启动一次研究。
4. 运行完成后打开任务记录，在 **Artifacts** 下载 `multi-chain-research-<运行编号>`。

仓库地址：https://github.com/wjw67510/solana-meme-ai-researcher/actions

## 免费与运行边界

- 不需要配置付费 API Key，不需要自建服务器。
- GitHub Actions 公共仓库免费额度及限额以 GitHub 当前政策为准。
- DexScreener 公共 API 无需本项目配置 API Key，但受其速率限制和服务条款约束。
- 目前是自动化、可解释的规则研究流水线，不是已经接入大语言模型的自主 AI 员工团队。
- 历史记录从本版本开始逐次积累。连续快照数量不足时不会给出可靠回测结论；相邻快照价格变化也不是策略收益回测。
- 当前不连接钱包、不读取私钥、不签名、不自动交易。

## 研究分数的含义

分数是根据流动性、成交量、交易活跃度等指标构建的启发式观察分，不是上涨概率、项目安全认证或买卖信号。风险提示也不等于完整合约审计。

## 本地运行

需要 Python 3.10+：

```bash
python -m pip install -e ".[test]"
python -m unittest discover -s tests -v
python -m meme_researcher.pipeline
```

完整操作说明见 [docs/OPERATIONS.md](docs/OPERATIONS.md)，团队角色见 [docs/TEAM_ROLES.md](docs/TEAM_ROLES.md)。 全项目覆盖与待办风险见 [docs/FULL_PROJECT_AUDIT.md](docs/FULL_PROJECT_AUDIT.md)。


## 四链早期雷达修复（开发分支）

- DexScreener 最新 token profile 扫描扩展为 Solana、BNB Chain、Base、Ethereum 四条链；每条链独立查询交易池、分析并计数。
- AVE 已知榜单返回的 Base/Ethereum 代币不再因链名不在白名单而被静默丢弃；只调用已验证的榜单 topic，避免猜测接口参数。
- 雷达阶段与重点候选继续分开：新币先进入观察，不因尚无完整 24 小时数据而直接消失；风险门槛不会为了追涨而取消。
- 外部 flap.sh/第三方“聪明钱共振”消息目前尚未接入为实时数据源；报告不会伪称已监控该服务。要接入需有其公开 API/Webhook 规范或合法可用的数据接口。
\n\n## 事件触发式即时复核（新增）

- Solana Pump.fun / Raydium LaunchLab / Meteora DBC、BNB Four.Meme / Genius.fun、Base Zora 的发行事件扫描器在记录到新发行后，会通过 GitHub repository dispatch 请求主研究工作流立即复核。
- 即时复核仍执行同一套严格安全、流动性、交易流和独立买家门槛；“发现新币”只触发复核，不等于买入推荐。
- Solana 专用监听每轮最多运行 270 秒，只有事件账本成功提交后才会自 dispatch 接续下一轮；小时级 schedule 用于链条中断后的恢复。主研究工作流在账本提交后立即复核，小时级 schedule 作为后备。
- 如果需要真正不间断的事件监听，仍需部署常驻服务并配置可靠 RPC/WebSocket 与告警出口；不能把 GitHub 的定时任务描述成 24/7 实时监控。

## 独立新池雷达（免费公开数据）\n\n- 新增 GeckoTerminal 公共 API 的 Solana、BNB Chain、Base、Ethereum 最新新池入口，与 DexScreener token profile 并行发现。\n- 记录 5 分钟、15 分钟、30 分钟、1 小时价格变化，以及买卖笔数和独立买家/卖家字段（上游提供时）。\n- 新池即使没有 DexScreener profile，也会先进入观察数据集；缺少流动性或交易数据时标为待验证，不会伪装成已完成安全审查。\n- 这不是 Flap.sh 接口集成；Flap 的私有/未公开信号仍不在监控范围内。\n

## Flap / four.meme live launch and buy-flow radar

- Uses Shrine's documented public BNB Chain WebSocket stream for Flap and four.meme launch events and curve trades; no API key is required by the provider documentation.
- A dedicated GitHub Actions workflow listens for up to 210 seconds every five minutes (and can be started manually), sends a launch alert when a new token is created, then sends the full contract address in a separate Telegram message.
- The stream counts five-minute buy events and distinct buyer addresses. It sends an activity alert after at least 3 buys from at least 2 distinct wallets, with a 30-minute per-token cooldown.
- Rolling five-minute trade windows and deduplication state are persisted between scheduled runs; GitHub scheduling can still be delayed and is not a 24/7 server.
- The system labels these as public trade-flow observations, not smart-money signals. Wallets are not called smart wallets without a separate performance-based classification.
- GitHub scheduled runs are not an always-on server: they may be delayed, the listener has gaps between runs, and a reconnect only receives the provider's latest replay event rather than a full historical backlog.


## Research signals added in the buyer-flow quality pass

- Keep launch discovery separate from recommendation: a new pool is a radar event, not a buy signal.
- Read GeckoTerminal 5m and 15m USD volume alongside unique buyers and sellers; compare 5m volume share of the 15m window as a short-term acceleration clue, never as a standalone trigger.
- Require buyer breadth as well as trade count. If distinct sellers outnumber distinct buyers in the selected short window, block the early shortlist.
- Flag 24h turnover above 20x pool liquidity for manual wash-trading review; this is a warning heuristic, not proof of manipulation.
- Preserve unknown holder concentration, creator history, and contract security as unknown. Do not silently treat missing provider coverage as a pass.
- The public June 2026 research dataset is a useful feature checklist (holder concentration, creator holdings, wallet funding clusters, buyer/seller breadth, net flow, and time-bucket momentum), but its authors disclose survivorship bias and a negative live expected-value result. Its future-return labels must never be used as features at detection time.

These are transparent screening features, not a trained prediction model or a claim that a token will become a multi-bagger.


## 发射平台源头发现

除市场聚合与 AVE/GMGN 复核外，研究扫描现已增加第一方发行入口：Raydium LaunchLab（Solana 最新发行列表）、Clanker（Base/Ethereum 部署账本），以及独立的 Flap/four.meme（BNB Chain）实时发行事件监听。发行源头只负责发现候选，不会自动视为金狗；必须继续通过交易池活跃度、流动性、合约安全和交叉验证门槛。

Pump.fun 官方开发 API 不提供官方新币发行行情流，因此开发分支新增 Solana 公共 RPC WebSocket 监听 Pump.fun Create/CreateV2 与 Raydium LaunchLab 创建事件，持久化 mint 后交给主扫描继续验证。公共 RPC 有限流、断线和时间窗口遗漏风险；不把它描述成无间断专业索引服务。不会把未经官方支持的网页私有接口当作可靠数据源，也不会为了扩展来源启用付费服务。


Additional Solana sources now include Moonshot's public new-token view and Meteora DBC on-chain pool-initialization events (both SPL and Token-2022). DBC is a shared launch protocol used by multiple launch partners; discovery does not imply verified front-end attribution or token quality.


BNB Chain now has a direct Four.Meme TokenManager2 V2 TokenCreate event scanner using public BSC JSON-RPC. It persists a block cursor and feeds newly created token contracts into the radar for market/security verification. Public RPC limits can cause gaps; no paid key or wallet is required.


## Free-first independent security fallback (development branch)

- When AVE is not configured, EVM candidates (BNB Chain, Base, Ethereum) receive a read-only GoPlus Token Security lookup. The official GoPlus support page describes the Security API as free with a conservative limit of 30 calls/minute: https://docs.gopluslabs.io/reference/support
- Solana candidates receive a single-token RugCheck report from https://api.rugcheck.xyz/v1/tokens/{mint}/report. This adds authority, holder, liquidity and risk-flag evidence where returned.
- RugCheck does **not** establish all of the project's buy/sell honeypot behavior checks. Its results are therefore marked partial for the strict gate; missing behavior fields remain unknown. This fallback alone cannot promote a Solana token to STRONG_WATCH.
- GoPlus results are also marked partial whenever any required field or the first ten holder percentages are missing. No missing field is interpreted as a clean result.
- Each chain is capped at five security lookups per scan to limit provider load. Reports expose provider counts, per-chain checked/incomplete/unchecked counts, and the most common blockers.
- These are independent public security signals, not a guarantee of safety or profitability. No paid API, wallet, private key, signing or trading is required by these fallbacks.


## 防跑路硬拦截与 Solana RPC 镜像复核

- 明确检测到 Honeypot、无法买入/卖出、黑名单限制、隐藏所有者、可夺回所有权、自毁能力或额外增发权限时，候选直接进入“暂不推荐”，不能被高成交量或高评分抵消。
- Solana 在 RugCheck / GoPlus Solana Beta 之外，增加只读 getAccountInfo 直读 Mint 账户权限的备用路径。
- RPC 顺序：可选 SOLANA_RPC_URL → Solana 官方公共 RPC → PublicNode 公共 RPC 镜像；主端点失败时尝试下一个。镜像只提供链上账户状态，不等于 TP Wallet 私有安全接口。
- 直接读取 SPL Token / Token-2022 Mint 基础布局中的 Mint Authority 与 Freeze Authority；RPC 结果仍为部分检查，不能替代买卖模拟、蜜罐检测、持有人集中度、LP 锁仓或 Token-2022 全部扩展检查。
- 缺失、超时、非 Token 程序账户或格式异常均标记为未知/不可用，不会当成安全通过。镜像数据不会单独让候选通过严格安全门槛。
- 这套检测只能降低已知风险，无法保证发现所有新型跑路方式；任何一个安全源都不能提供 100% 保证。


### Optional X / Twitter public-post observation (free-first)

The scanner can observe public posts through administrator-configured RSS mirror feeds without an X API key. Set the GitHub Actions repository variable `X_WATCH_FEEDS_JSON` to a JSON array such as:

```json
[
  {"handle":"elonmusk","feed_url":"https://YOUR-TRUSTED-RSS-MIRROR/your-feed"}
]
```

Use only feeds for accounts you have independently verified. A public RSS mirror is not an official X API and may be delayed, incomplete, unavailable, or subject to its operator's terms. Do not assume that a verified badge proves a post is genuine or that a mention is an endorsement.

When `X_WATCH_FEEDS_JSON` is empty, the scanner tries a small default public RSSHub watchlist: Elon Musk, CZ, Vitalik Buterin, Lookonchain, ZachXBT, Jupiter, Pump.fun and Solana. It tries a primary public mirror and two fallback mirrors in order; each mirror is a third party, not the official X API, and may be delayed, rate-limited, unavailable or incomplete. A fallback success is reported separately. You can override the list with your own verified feed configuration.

The watcher matches complete token contract addresses only; ticker/name-only mentions are ignored. It records the source handle, post link, timestamp and basic promotion-disclosure flags. A post-performance ledger records the first scanner-observed price and later +5m/+15m/+1h/+6h/+24h observations when available. It also rechecks up to eight previously mentioned tokens per scan through the public token-pairs endpoint, even after they leave the latest-token discovery feeds, until the 24-hour follow-up window is complete. **The first observed price is not the historical price at the post timestamp**; the report records the delay and never invents an at-post price. It also aggregates observed returns by source account, including sample count, average change and positive-return rate; fewer than five +1h samples are marked insufficient and are not ranked. X mentions do **not** add recommendation points and never override security, liquidity, wallet-flow or creator-risk blockers. No X login cookie, private key, wallet permission or trading permission is used.


### Public exchange / fund / market-maker wallet watch (read-only)

The optional `data/public_wallets.json` watchlist accepts public addresses with explicit attribution metadata. Example:

```json
{
  "wallets": [
    {
      "chain": "solana",
      "address": "PUBLIC_WALLET_ADDRESS",
      "label": "Example venture fund",
      "entity_type": "fund",
      "wallet_role": "venture_investment",
      "attribution_confidence": "verified",
      "source_name": "official portfolio disclosure",
      "source_url": "https://official.example.org/disclosures",
      "verified_at": "2026-12-01",
      "notes": "Only add an address when the public attribution is documented."
    }
  ]
}
```

Supported role distinctions should include `exchange_hot_wallet`, `exchange_cold_wallet`, `customer_deposit_address`, `venture_investment`, `fund_treasury`, `market_maker`, `project_treasury` and `unknown`. Do not classify an exchange-operated hot wallet as an exchange proprietary investment wallet. Customer deposit addresses are user-specific and must not be treated as the exchange's own position.

For Solana, the read-only RPC watcher can compare current SPL token-account balances for listed wallets against current candidate mints. This is a holdings snapshot only: it does not prove when the token was bought, whether the holder is still accumulating, whether the entity endorsed the token, or whether the position is profitable. The watcher does not yet perform equivalent EVM token-balance overlap checks. Public RPC limits and incomplete attribution can cause missing results.

Attribution must include a source URL and confidence level where possible. Never silently upgrade an unknown label to verified. Wallet overlap is reported as supporting research context only and does not add recommendation points or bypass any token safety gate. No private keys, wallet connection, signing, copy-trading or paid API are used.


## GMGN 首页热度榜独立发现

- 配置 `GMGN_API_KEY` 后，研究流水线会读取 GMGN 5 分钟热度榜，作为独立候选来源，而不只给已有候选贴热度标签。
- GMGN 新发现的代币必须通过同链、同合约地址的 DexScreener 实时交易池核对，才进入市场分析；没有精确交易池的只记为未交叉验证，不会推荐。
- AVE 新币/涨幅、GeckoTerminal 新池、GMGN 热度榜共用优先资金流核验通道；GMGN 榜单名次、Smart Degen/KOL 数量仅作辅助证据，不能单独触发推荐。
- GMGN 数据通过只读 CLI 获取，不抓取登录网页、不使用交易/钱包签名接口；缺少 API Key 时自动跳过。


### Public trending-rank discovery without user API keys

- GeckoTerminal's public per-network `trending_pools` feed is scanned alongside `new_pools` for Solana, BNB Chain, Base and Ethereum. It is a public no-key trending-pool signal, not a private GMGN/CoinWings mirror.
- Exact chain + token + pool identity is used when merging results. Trending-rank presence adds discovery context only; it never bypasses contract/security, liquidity, sellability or wallet-flow checks and never independently triggers a Telegram recommendation.
- GMGN's official agent API currently requires its own account/API credential, so the scanner skips it when no key is configured. CoinWings' public site describes in-app AI signals and discovery but does not publish a verifiable anonymous data API; the project does not scrape private app endpoints or claim to mirror CoinWings. Public trending pools and on-chain wallet/trade evidence provide a transparent substitute.
- No user action, API-key entry, paid proxy, paid actor or account login is required for the GeckoTerminal trending feed. Provider rate limits and availability still apply.


## REA 逆向分析协作（可选研究工具）

- REA 不是行情源，也不作为生产扫描运行时依赖；它用于对公开网页、已保存 HAR、浏览器观察证据和 JavaScript 资源做离线/被动分析，帮助验证 AVE、GMGN、Binance Web3 等公开榜单的数据入口与字段。
- 研究流程、证据要求、免费接口准入条件和生产适配器验收标准见 [docs/REA_REVERSE_ENGINEERING_WORKFLOW.md](docs/REA_REVERSE_ENGINEERING_WORKFLOW.md)。
- 只有经过可重复验证、允许公开访问且不要求绕过登录/付费/访问控制的接口，才可转成生产数据适配器。REA 的静态发现结果不能证明接口实际执行、持续可用或字段语义正确。
- 不将 REA 整个仓库复制进本项目，不在 GitHub Actions 中启动用户浏览器，也不把 HAR、Cookie、Authorization、API Key 或钱包私密信息提交到仓库。
