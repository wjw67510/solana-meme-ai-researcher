# Solana Meme AI Researcher

完全免费优先的 Solana、BNB Smart Chain、Base 与 Ethereum Meme 代币公开数据研究项目。

## 当前版本（v0.9.0 多角色研究团队开发中）

- 自动发现 DexScreener 最新公开 Solana、BNB Chain、Base 与 Ethereum token profiles，各链分别筛查、评分和保存历史；AVE 仅作为可选补充源。\n- 新增早期新币决策名单：显示候选币名、合约地址、池龄、流动性、成交量、入选理由、反对理由和安全验证状态；无合格候选时明确显示暂不推荐。\n- 候选仅供优先研究，不是买入指令；合约权限、持仓集中度和 honeypot 未验证时明确标注。
- 拉取交易池公开指标：流动性、24 小时成交量、买卖笔数、价格波动、FDV、交易池年龄。
- 透明规则评分与风险提示；多角色报告说明数据、研究、风险、回测和工程检查职责。
- 输出 JSON 与 Markdown 报告。
- GitHub Actions：推送/PR 自动单元测试；每 30 分钟定时采集；配置 AVE_API_KEY 后增加 AVE 新币榜与合约风险报告交叉检查；也支持手动运行。
- 每次成功采集后，将代币价格与当时评分追加保存到仓库历史记录，供后续连续时点复核。\n- 自动比较相邻快照中相同代币的价格变化，显示样本数、平均变化和正向样本比例；样本不足时明确显示不足，不伪造回测成绩。\n- Actions 自动保存历史记录，避免每次运行后历史数据丢失；数据文件变更不会触发重复采集。\n- 研究报告以 GitHub Actions Artifact 保存 14 天。

## 社交与推广线索（v0.7 开发中）

- 从 DexScreener token profile 与交易池元数据提取 X、Telegram、Discord、官网链接。
- 额外读取 DexScreener 最新 Boost 与 Community Takeover 标记；Boost 可能是付费曝光，不作为真实人气或推荐加分。
- 报告明确区分“找到社交链接”和“真实粉丝/互动”。当前 X 粉丝数、账号真实性、创建者历史发币数量仍显示未知，不会猜测或填 0。
- DexScreener 提供的链接属于项目自填/公开元数据，不能证明账号真实或社区活跃。

## 免费公开 RPC 钱包监控

- 无需 API Key：在 `data/wallet_watchlist.json` 中添加自己希望观察的公开地址，支持 Solana、BNB Chain、Base、Ethereum。
- 每轮读取原生币余额与可用的最近活动/交易计数；历史写入 `data/wallet_watch_history.jsonl`。
- 默认使用各链公共 RPC，可能限流、超时或临时不可用；报告逐地址标注状态，不保证完整交易流或实时推送。
- 只监控公开地址，不需要钱包连接、私钥、助记词或签名。

示例：

```json
{
  "wallets": [
    {"chain": "solana", "address": "填写公开地址", "label": "观察钱包1"},
    {"chain": "bsc", "address": "0x填写公开地址", "label": "BNB观察钱包"},
    {"chain": "base", "address": "0x填写公开地址", "label": "Base观察钱包"},
    {"chain": "ethereum", "address": "0x填写公开地址", "label": "ETH观察钱包"}
  ]
}
```

## 智能钱包观察（可选扩展）

- 配置 GitHub Actions Secret：`PUMP_API_KEY`，从 Pump.fun 官方开发者控制台申请获批的免费只读 API Key。
- 每轮扫描读取 Pump.fun 周度 PnL 排行榜，建立公开观察钱包列表，并在候选币的公开持仓数据可匹配时标记钱包重合。
- 钱包榜单只用于发现观察对象，不代表未来收益；本功能不连接钱包、不读取私钥、不签名、不跟单、不交易。
- 未配置 Key 时，钱包监控会明确显示未启用，不影响其他新币扫描。

## AVE 多榜发现与合约风险（推荐配置）

- 在 AVE Cloud 注册并创建数据 API Key：https://cloud.ave.ai/ （官方文档说明 API Key 通过请求头 `X-API-KEY` 使用；数据 API 与交易 API 不同，本项目只调用只读数据接口）。
- 打开 GitHub 仓库 Settings → Secrets and variables → Actions → New repository secret。
- 名称填写 `AVE_API_KEY`，值粘贴 AVE Cloud 生成的 Key。不要把 Key 发到聊天、写进代码或提交到仓库。
- 配置后，每轮扫描才会实际读取 AVE 排行榜与合约风险报告；未配置时只运行 DexScreener 公共数据，并在报告/Telegram 状态中明确提示。

## Telegram 新币提醒（可选）

- 配置 GitHub Actions Secrets：`TELEGRAM_BOT_TOKEN` 与 `TELEGRAM_CHAT_ID`。也可直接打开 https://github.com/wjw67510/solana-meme-ai-researcher/settings/secrets/actions 。
- 每次扫描只对新进入候选名单的代币发送提醒；已提醒过的链+合约地址会去重。
- 没有候选时不发送新币推荐。推送失败不会把代币标记为已发送，后续扫描可重试。
- 机器人只发送消息，不连接钱包、不签名、不交易。

## 自动化多角色研究团队

每轮扫描都会执行九个研究岗位：总指挥、链上与市场数据、社交社区、创建者历史、聪明钱钱包、合约风险、统计回测、反方质疑、最终决策。每个候选都会生成角色复核证据，汇总到 JSON/Markdown 报告；不是只在 README 中列岗位名称。

当前使用本地可复现的确定性研究角色，不需要付费模型 API。它不等于九个独立常驻 LLM 代理；未接入的数据（例如 X 粉丝、真实互动、创建者历史）会明确标为未知。完整岗位与边界见 [docs/TEAM_ROLES.md](docs/TEAM_ROLES.md)。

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
python -m pip install -e .
python -m unittest discover -s tests -v
python -m meme_researcher.pipeline
```

完整操作说明见 [docs/OPERATIONS.md](docs/OPERATIONS.md)，团队角色见 [docs/TEAM_ROLES.md](docs/TEAM_ROLES.md)。
