# 手机端运行与维护

## 当前自动能力

- 每次向 main 或 bootstrap 分支推送时运行单元测试。
- 每六小时自动运行一次公开数据采集（GitHub Actions schedule）。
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
