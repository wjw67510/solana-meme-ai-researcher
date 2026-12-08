# 手机端运行与维护

## 当前自动能力

- 每轮研究扫描都会执行九个本地研究岗位，并在报告中列出角色、结论、证据缺口和反方意见。
- 角色流程无需付费模型 API Key；它是可复现的规则型协作，不是独立常驻 LLM 智能体。

- 每次向 main 或 bootstrap 分支推送时运行单元测试。
- 主研究扫描每 5 分钟自动运行一次；Flap/four.meme 监听工作流每 5 分钟启动一次、单次最多监听 210 秒。GitHub Actions 可能延迟，两个工作流都不是 24 小时常驻进程。
- 也可在 Actions 页面手动运行 Project checks and research。
- 运行完成后，在该次任务的 Artifacts 下载 JSON 和 Markdown 报告。Telegram 观察榜按北京时间日期记录每条详情和合约地址的发送状态；失败重试时只补发未成功部分。
- 功能分支推送会执行一次真实行情采集烟测，但关闭 Telegram 外发，避免开发验证期间重复打扰；只有 main 的正式扫描才发送通知。
- 连续没有严格候选时，Telegram 每 6 小时最多发送一次“扫描诊断”，列出安全检查缺口、主要拦截原因和少量待验证观察对象；这些对象明确标为雷达观察，不会冒充推荐。
- 新池活跃雷达从约 2 分钟池龄开始观察；15 分钟以内采用更高的买家数、成交笔数、买入占比和流动性门槛，达到后只发早期观察提醒，不等同于严格推荐。

## Telegram 手机提醒配置

1. 在 Telegram 中联系 `@BotFather`，发送 `/newbot`，按提示创建机器人并复制 Bot Token。
2. 打开新建机器人的聊天，点击 Start，或发送 `/start`。
3. 获取 Chat ID：可在 Telegram 搜索 `@userinfobot` 并按提示获取自己的数字 ID；将它作为私聊 Chat ID。先向你自己创建的机器人发送 `/start`。不要把 Bot Token 发给任何人。
4. 打开 GitHub 仓库 Settings → Secrets and variables → Actions → New repository secret，新增 `TELEGRAM_BOT_TOKEN` 和 `TELEGRAM_CHAT_ID`。
5. 到 Actions 手动运行一次工作流；若本轮有新候选，机器人会发消息。

Bot Token 相当于机器人密码，只放在 GitHub Secret 中，不要提交到代码或发到聊天。

## 免费优先说明

当前流程不需要配置付费 API Key，也不需要服务器充值。GitHub Actions 对公共仓库有免费运行政策，但额度和限制以 GitHub 当前账户政策为准。DexScreener 公共 API 无需本项目配置 API Key，但受服务商速率限制与服务条款约束。

## 社交与发射平台数据说明

- 当前读取 DexScreener 项目资料中的 X、Telegram、Discord、官网链接，并标注缺失项；Boost 可能付费曝光，不作为自然人气或推荐加分。
- X 公开动态观察名单分为生态官方账号、公众人物/项目创始人、链上研究账号，默认覆盖主要 Solana、Base、BNB Chain 相关账号；通过 `X_WATCH_FEEDS_JSON` 可配置最多30个账号源。
- 动态分类为“新币发行/上线、明确看好/支持、风险警告”。匹配优先使用完整合约地址；没有地址时仅接受唯一候选代号的 `$CASHTAG` 加明确动作措辞。普通代号提及、含糊表达、同代号多候选一律不作关联。
- 这组动态仅生成独立观察提醒，不修改旧版精确合约提及统计、不增加推荐分、不覆盖安全和买盘硬门槛。Telegram 按链+合约+账号+原帖去重；账号归类不等于 X 认证，消息可能付费、被冒充或来自被盗号。
- 对明确发行/上线帖子，若正文或帖子链接含可识别 Solana Mint，或含带唯一明确链标签的 EVM 合约地址，会写入 `data/x_public_launch_leads.json`。下一轮最多回查最近2小时、最多50个地址，走既有市场分析和安全检查；帖子发布时间只表示社媒发现时间，绝不填成代币创建时间。无链标识的 EVM 地址、多链含糊文本不入队。
- 目前依赖公开 RSS 镜像，不是 X 官方 API；镜像可能延迟、漏报、限流或全不可用。必须依据每轮 feeds_checked / feeds_successful / errors 判断覆盖；全部失败时标记 unavailable，不能解释为“无人提及”。当前也不能声称监控了所有官方、大 V 或名人账号。
- X 粉丝数仍需要授权数据源；报告不猜测、不填0。创建者历史发币必须先可靠识别创建者钱包并查询链上历史。
- Pump.fun 官方 API 的授权公开社交资料不是通用的代币发行事件 API。Four.meme 开发文档公开的是创建/交易集成流程，也不能据此假定存在可查询所有新币的公开 REST 列表。

## 自定义公开钱包观察（可选，无需 API Key）

在仓库中创建 `data/public_wallets.json`，内容示例：

```json
{"wallets":[{"chain":"solana","address":"公开钱包地址","label":"观察对象"}]}
```

支持 `solana`、`bsc`、`base`、`ethereum`，每轮最多查询前 20 个地址的原生币余额与近期活动。它不会自动发现聪明钱，也不会读取完整代币持仓；仅作为公开地址观察，不代表盈利或跟单信号。

## 智能钱包观察配置

1. 打开 https://developers.pump.fun/ 并申请只读 API Key；官方说明获批团队可免费使用，默认额度与权限以控制台为准。
2. 在仓库 Settings → Secrets and variables → Actions 添加 `PUMP_API_KEY`。
3. 主研究扫描每 10 分钟尝试读取周度 PnL 排行榜，记录公开钱包地址、排名、榜单 PnL 字段和可用的热门持仓。
4. 若候选代币地址出现在榜单钱包的热门持仓中，会在报告与 Telegram 提醒中显示重合钱包数量和地址。
5. 当前仅覆盖 Pump.fun API 可识别的 Solana 生态公开账户；不是 Solana 全链所有钱包的完整监控，也不代表独立审计过的盈利记录。后续再扩展 BNB Chain 钱包标签和自定义钱包观察名单。

官方 API 为只读；默认速率限制、可用字段和授权范围可能调整。API Key 只存 GitHub Secret，绝不写入代码或报告。

## GMGN 只读数据源（可选）

GMGN 官方 CLI 支持代币行情、5分钟/1小时热度榜、合约安全、Top持有人、交易者、聪明钱与K线等只读查询。本项目已接入5分钟成交热度榜，并对每条链每轮最多1个匹配候选调用 token info + token security，读取蜜罐、Rug比例、权限放弃状态、Top10/Dev持仓、内幕交易和Bundler等可用字段。

启用方法：
1. 在 GMGN 官方页面 https://gmgn.ai/ai 生成 API Key，并按官方说明绑定公钥；查询权限只需要 API Key，不需要钱包交易私钥。
2. 在 GitHub 仓库 Settings → Secrets and variables → Actions 添加 Secret：`GMGN_API_KEY`。
3. 不要提交 API Key、密钥对或钱包私钥，也不要启用交易权限。
4. 主扫描会按 Solana、BNB Chain、Base、Ethereum 各查询一次 5 分钟热度榜；每条链最多再对一个匹配候选查询 token info 与 token security。未配置 Key 时自动跳过，不影响其他数据源。
5. Free 档有速率限制；遇到 429/权限错误会记录状态，不会反复重试或升级付费。

当前限制：GMGN 的 token info/security 字段已加入风险阻断（例如 Honeypot、Rug比例过高、Top10/Dev集中度、内幕和Bundler异常），但 GMGN 返回缺字段仍记为未知，不能代替 AVE 完整审查。为了遵守免费档限频，暂不自动调用权重较高的 token holders / token traders（单次权重5）；聪明钱/KOL计数仅使用热度榜公开字段。

## 严格金狗推荐门槛

- 只有真实池龄、流动性、成交活跃、短线独立买家和至少两个公开来源交叉验证均通过的代币，才可能进入重点候选。
- 即使市场指标通过，也必须成功取得完整合约风险字段：蜜罐/买卖限制、关键权限方法、创建者持仓比例和持有人列表。字段缺失或接口失败时，一律不进入推荐榜。
- AVE 是可选数据源。未配置 AVE 时，BNB Chain、Base、Ethereum 使用 GoPlus 免费只读 Token Security API 作为独立检查；GoPlus 任一必要字段或前10持有人比例缺失，仍然拦截。
- Solana 在未配置 AVE 时使用 RugCheck 单币报告补充权限、持仓、流动性和风险标记。RugCheck 报告本身不覆盖本项目全部买卖行为/honeypot 检查，因此目前只能标记为“已检查但不完整”，不能单独通过严格推荐门槛。
- 报告按链显示已检查、检查不完整、未检查数量，以及最常见拦截原因。完整字段通过也不等于绝对安全，仍需人工复核。
- 普通 WATCH 只留在雷达，不发推荐通知；没有符合条件的代币时就不推送。


## 创建者历史重复严重回撤硬拦截

- 只按相同链 + 明确创建者地址关联历史；不同链的钱包地址不会混合。
- 历史数据只统计当前扫描之前已保存的快照，并排除当前代币。
- 至少需要3个有多次价格观察的历史代币，且其中至少2个出现观察到的峰值至后续价格回撤达到80%，才触发创建者历史硬拦截。
- 少于3个可评估历史代币时只展示样本不足，不将未知解释为清白，也不因小样本直接给创建者贴跑路标签。
- 该规则使用本系统已记录的价格快照，不代表创建者完整发行历史，也不等同于钱包实际亏损或已实现损失。
- 历史硬拦截会在 Telegram 推荐、研究报告和快照保存前重新计算各链 shortlist。

## 额外严格撤池与持仓集中度拦截

- Solana 候选必须取得有效 RugCheck LP 锁仓比例，且至少90%；缺失、无效或低于门槛时不进入推荐。
- BNB Chain、Base、Ethereum 候选必须取得 GoPlus LP holder 锁仓覆盖完整的结果，已确认锁定份额至少90%；覆盖不完整或比例未知时不进入推荐。
- 创建者持仓达到10%或前10持有人合计达到60%时硬拦截。
- LP 锁仓数据只是提供方报告的观察值，不等于已独立审计锁仓合约，也不保证永久不可撤回；仍需人工核验锁仓合约、解锁时间和 LP token 持有人。
- 这些门槛优先减少撤池和集中抛售风险，可能导致没有任何严格候选；不得为了凑推荐而降低门槛。

## 下一阶段能力

1. 保存连续历史快照，建立可复现回测。
2. 增加代币权限、持仓集中度、合约风险等独立数据源；没有数据时必须标记未知。
3. 接入模型驱动的多角色复核。只有确认模型免费额度、使用条款和可用性后才启用。
4. 通过 GitHub Issues 和 Pull Requests 审批高风险代码变更。

## 安全

- 不要把钱包私钥、助记词、交易所密钥或个人访问令牌提交到仓库。
- 当前项目不连接钱包、不签名、不下单。
- 研究评分是透明的启发式筛选，不是收益预测或买卖指令。
- 任何自动合并、部署或资金相关操作，都需要单独明确授权。


## 发射平台源头发现（新增）

主研究扫描不再只依赖 AVE/GMGN 榜单。现已增加以下第一方发行入口：

- **Raydium LaunchLab（Solana）**：读取官方公开 LaunchLab Mint API 的最新发行列表（`/get/list?sort=new`），无需钱包签名或 API Key。
- **Clanker（Base、Ethereum）**：读取 Clanker 官方公开 `/api/tokens` 发行账本，按部署时间倒序；无需 API Key。
- **Flap / four.meme（BNB Chain）**：独立 WebSocket 监听新发行和毕业事件，工作流每 5 分钟启动一次，单次监听约 210 秒；不是全天候常驻连接。

这些入口负责“第一时间发现发行”，不是自动推荐。发现的合约仍要补充真实交易池、买卖活跃度、流动性、合约风险和来源交叉数据；只有通过既有严格门槛才可能进入重点候选。未上市或市场数据尚未形成的币会保留在雷达并标记待验证，不会伪造价格或安全结果。

**Pump.fun 链上监听已加入开发分支**：由于 Pump.fun 官方开发 API 不提供官方新币发行行情流，新增 Solana 公共 RPC WebSocket 监听 Pump Program 的 Create/CreateV2 日志，并按官方创建指令账户定义提取 mint；同时监听 Raydium LaunchLab 创建日志。每 5 分钟启动一次、单次约 210 秒，记录事件到 data/solana_launch_events.json，再由主扫描补市场数据和安全检查。公共 RPC 可能限流、断连或漏掉时间窗口，报告必须保留错误状态；这不是零延迟、无间断的专业索引服务。

**免费边界**：本次新增的 Raydium 与 Clanker 读取接口为公开只读入口；仍需遵守服务商限频。不会为此自动开通付费套餐。


### Additional direct launchpad coverage

- **Moonshot (Solana)**: added the documented public `/tokens/v1/new/solana` view as a direct new-token discovery source. It does not require a wallet or signing.
- **Meteora DBC (Solana)**: the public Solana RPC event listener now also watches the DBC program and recognizes both SPL and Token-2022 pool initialization instructions. New token mints are extracted only from transaction token-balance changes; if no mint can be established, no token is fabricated. DBC is also used by launch partners such as Jupiter Studio and Believe, so this source is a launch-protocol feed rather than a reliable attribution to one front-end brand.
- The Bitquery launchpad documentation identifies additional launch ecosystems including Heaven, Bags, Jupiter Studio, Moonit and LetsBonk migration markers. Bitquery currently documents API-key based access and a limited free trial, so it is not silently added as a dependency or paid service.


### BNB Chain: direct Four.Meme TokenCreate events

A separate public BSC JSON-RPC scanner reads logs from the official TokenManager2 V2 contract (0x5c952063c7fc8610ffdb798152d69f0b9550762b). It decodes the documented all-non-indexed TokenCreate event, records token/creator/name/symbol/block/transaction, persists a block cursor, and resumes from the next block on the next run. The first run scans only a bounded recent window. No wallet, private key, signing, or paid RPC key is used. Public RPC limits and outages are recorded as workflow failures; this is not a guaranteed gapless stream.


## Free-first security fallback details

- GoPlus EVM endpoint: `GET https://api.gopluslabs.io/api/v1/token_security/{chain_id}?contract_addresses={address}` (chain IDs used here: BNB Chain 56, Base 8453, Ethereum 1). Official docs: https://docs.gopluslabs.io/reference/tokensecurityusingget_1
- GoPlus support currently documents the Security API as free with a 30 calls/minute limit: https://docs.gopluslabs.io/reference/support. The scanner caps this pass at five candidates per chain per run.
- RugCheck single-token report: `GET https://api.rugcheck.xyz/v1/tokens/{mint}/report`. The scanner does not request paid forced refresh or bulk endpoints.
- RugCheck's summary/score and authority fields are supplementary risk evidence, not proof that a token can be sold. Missing buy/sell behavior checks remain unknown and block STRONG_WATCH.
- Provider errors, rate limits and partial payloads are reported. No payment credentials, wallet keys or signing are used.


## Genius.fun BNB Chain 发行事件雷达（新增）

- 只读扫描 Genius.fun 4.1 与 4.2 两个生产 Factory 的 `TokenLaunched` 事件；记录 token、curve、deployer、计价资产、launch config、毕业阈值、区块和交易哈希。
- 每个 Factory 独立保存区块游标；首次只回看最近约 1,000 个区块，后续每轮最多扫描 1,000 个区块，避免首次历史回扫过大。
- 排除以 GENIUS 生态币作为计价资产的发行；其他计价资产保留原始地址，不能把它们都当作 BNB 计价。
- 新事件进入 BNB 共用行情与风险检查流程；事件本身不是安全证明或买入推荐。
- 使用公开 BSC RPC，不需要私钥或付费 API。首次生产运行仍需验证公共 RPC 是否稳定返回日志。


## 已推荐代币短时流动性撤出预警

- 对已进入推荐跟踪的代币，比较相邻两次有效流动性观察；只有观察间隔大于0且不超过15分钟时才计算短时变化。
- 相邻观察间隔内流动性下降达到30%或以上，标记为“流动性快速撤出预警”并触发独立 Telegram 回验警报。
- 观察间隔超过15分钟、时间戳无效、流动性基线为零或数据缺失时，不推断为快速撤池。
- 该警报是异常变化信号，不等于链上已确认撤池或诈骗；需要结合池地址、LP 事件、价格和成交证据复核。


## 已推荐代币严重安全问题撤销机制

- 对已经登记的推荐对象，后续只有取得新鲜、明确的安全检查结果，才会触发严重安全撤销；数据缺失、超时或过期不会被当作危险结论，也不会被当作安全证明。
- 当前仅将明确的 Honeypot=true、无法正常买入/卖出、黑名单限制方法、可重新夺回所有权或自毁能力作为自动撤销证据；普通风险评分上升、单纯权限标记或来源缺失仍走风险告警和人工复核，不扩大为自动撤销。
- 撤销状态会持续保存在跟踪记录中；后续数据恢复不会自动恢复推荐资格，必须经过重新审查后由后续明确流程处理。
- Telegram 会发送独立的“已撤销推荐资格”通知并列出证据。撤销表示本项目不再将其作为有效推荐，不代表对项目方主观意图作出法律判断。

## 新币活跃雷达崩盘抑制

- 活跃雷达先检查已观测到的价格变化，再判断独立买家和买卖笔数；买家数量达标不能覆盖极端下跌。
- 任一已观测窗口达到崩盘阈值时，抑制该轮活跃提醒：5分钟下跌35%或以上、15分钟下跌50%或以上、1小时下跌60%或以上、24小时下跌80%或以上。
- 缺失或无法解析的价格窗口仍标记为未知，不把未知伪装成零跌幅；此规则只针对明确的严重下跌。
- 被抑制的代币不会写入“已提醒”状态；如果后续重新满足活跃条件且不再触发崩盘阈值，可在后续扫描重新评估。
- 这是提醒降噪与风险拦截，不是对代币安全性的证明，也不能保证识别所有跑路或操纵行为。

## 活跃雷达数据质量与买盘结构拦截

- 池龄与流动性必须是有限、有效的数值；NaN、无穷大、缺失或非正流动性不会触发活跃提醒。
- 若所选成交窗口提供代币数量集中度，Top1 买入占比达到50%或Top3达到90%时抑制提醒，避免把单一大额钱包主导误读为广泛买盘。
- 若同一窗口提供买卖代币数量比且低于0.80，视为明显卖压并抑制提醒。
- 集中度/数量比缺失仍为未知，不伪造为零或安全结论；活跃提醒仍不等于安全或买入建议。

- 若上游钱包流质量模块已给出结论，雷达必须要求 `evidence_complete=true`，并抑制 `INSUFFICIENT_EVIDENCE`、`SELL_PRESSURE`、`CONCENTRATED_BUYS`；单一买家代币数量份额达到50%也抑制提醒。
- 只有完整买卖证据且没有明确卖压/集中买入结论时，才允许通过这道质量检查；该检查不替代合约安全、LP锁定、持仓集中度等其他风控。
