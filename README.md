# Solana Meme AI Researcher

免费优先的 Solana Meme 代币公开数据研究项目。

## 已实现（v0.2.0）

- 自动发现 DexScreener 最新公开 Solana token profiles。
- 拉取交易池公开指标：流动性、24 小时成交量、买卖笔数、价格波动、FDV、交易池年龄。
- 透明规则评分与风险提示；多角色报告说明数据、研究、风险、回测和工程检查职责。
- 输出 JSON 与 Markdown 报告。
- GitHub Actions：推送/PR 自动单元测试；每 6 小时定时采集；也支持手动运行。
- 研究报告以 GitHub Actions Artifact 保存 14 天。

## 手机管理

1. 打开仓库的 Actions 页面。
2. 选择 **Project checks and research**。
3. 点击 **Run workflow** 可立即启动一次研究。
4. 运行完成后打开任务记录，在 **Artifacts** 下载 `solana-research-<运行编号>`。

仓库地址：https://github.com/wjw67510/solana-meme-ai-researcher/actions

## 免费与运行边界

- 不需要配置付费 API Key，不需要自建服务器。
- GitHub Actions 公共仓库免费额度及限额以 GitHub 当前政策为准。
- DexScreener 公共 API 无需本项目配置 API Key，但受其速率限制和服务条款约束。
- 目前是自动化、可解释的规则研究流水线，不是已经接入大语言模型的自主 AI 员工团队。
- 当前没有历史数据库，因此尚未进行可靠的时间序列回测；下一阶段需积累连续快照。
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
