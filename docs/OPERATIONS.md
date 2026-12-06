# 手机端运行与维护

## 当前自动能力

- 每轮研究扫描都会执行九个本地研究岗位，并在报告中列出角色、结论、证据缺口和反方意见。
- 角色流程无需付费模型 API Key；它是可复现的规则型协作，不是独立常驻 LLM 智能体。

- 每次向 main 或 bootstrap 分支推送时运行单元测试。
- 每 30 分钟自动运行一次公开数据采集（GitHub Actions schedule）。
- 也可在 Actions 页面手动运行 Project checks and research。
- 运行完成后，在该次任务的 Artifacts 下载 JSON 和 Markdown 报告。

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

- 当前已可读取 DexScreener 项目资料中的 X、Telegram、Discord、官网链接，并标注缺失项。
- DexScreener Boost 与 Community Takeover 作为推广/社区事件线索展示；Boost 可能付费，不能当作自然人气。
- X 粉丝数需要可用的 X 数据授权；创建者历史发币需要先可靠识别创建者钱包并查询链上历史。目前两项都没有接通，报告会标记未知。
- Pump.fun 官方 API 当前提供经授权的公开社交资料、关注关系、callout 与钱包持仓数据；它不是通用的代币发行事件 API。官方 API 免费但需申请组织 key。不要将第三方不明 API 当成官方来源。
- Four.meme 官方开发文档公开的是创建/交易集成流程，不能据此假定存在可直接查询所有新币的公开 REST 列表。

## 免费公开地址监控（无需 Key）

1. 打开仓库中的 `data/wallet_watchlist.json`。
2. 在 `wallets` 数组中添加公开地址，`chain` 只能填写 `solana`、`bsc`、`base` 或 `ethereum`，并可填写 `label` 方便识别。
3. 保存后下一轮 Actions 会读取对应链的公共 RPC：Solana 读取 SOL 余额和最近签名；EVM 链读取 ETH/BNB 余额、交易计数和区块高度。
4. 结果写入 `reports/latest.json`、`reports/latest.md`，历史写入 `data/wallet_watch_history.jsonl`。

公共 RPC 可能限流或不可用；余额和交易计数不是完整交易明细，也不构成实时告警保证。不要在名单文件中放私钥、助记词或任何签名材料。

## 智能钱包观察配置

1. 打开 https://developers.pump.fun/ 并申请只读 API Key；官方说明获批团队可免费使用，默认额度与权限以控制台为准。
2. 在仓库 Settings → Secrets and variables → Actions 添加 `PUMP_API_KEY`。
3. 工作流每 30 分钟尝试读取周度 PnL 排行榜，记录公开钱包地址、排名、榜单 PnL 字段和可用的热门持仓。
4. 若候选代币地址出现在榜单钱包的热门持仓中，会在报告与 Telegram 提醒中显示重合钱包数量和地址。
5. 当前仅覆盖 Pump.fun API 可识别的 Solana 生态公开账户；不是 Solana 全链所有钱包的完整监控，也不代表独立审计过的盈利记录。公开 RPC 自定义观察名单现已覆盖 Solana、BNB Chain、Base、Ethereum；Pump.fun 排行榜仍是可选的额外发现来源。

官方 API 为只读；默认速率限制、可用字段和授权范围可能调整。API Key 只存 GitHub Secret，绝不写入代码或报告。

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
