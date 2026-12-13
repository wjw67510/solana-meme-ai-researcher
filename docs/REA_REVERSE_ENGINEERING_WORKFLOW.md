# REA 逆向分析协作流程

## 目的与边界

本项目用 REA（Reverse Engineer Anything）作为可选研究工具，定位公开行情网页的数据来源、请求结构和字段含义，帮助改进现有采集适配器。REA 不提供代币行情，不替代 AVE、GMGN、Binance Web3、DexScreener、GeckoTerminal 或链上 RPC，也不应成为生产扫描的硬依赖。

REA 上游文档确认了以下能力：
- 被动观察用户自有 Chrome 系浏览器页面，可记录 DOM、脚本、资源、网络/控制台元数据等；观察能力有明确范围，不等于完整抓包或自动化浏览器控制。
- 将保存的网页脚本导出到本地，再做静态 JavaScript 分析；导出不重新请求网站、不执行 JavaScript，也不证明某段代码实际运行。
- 离线检查 HAR 1.2 网络捕获；检查过程不会重新请求捕获中的 URL。
- 对已导出的脚本分析模块导入关系；静态模块关系不能证明执行路径或数据最终被页面使用。

因此，REA 发现的接口或字段只能作为待验证线索，不能直接当作已接入数据源。

## 一次完整研究

### 1. 固定观察目标

每次只研究一个公开页面/功能，例如 AVE 的 newest launches、trending、volume 页面；GMGN 的新币、热门榜和 5 分钟独立买家展示；Binance Web3 的 newest launches、meme rush、trending、volume 榜。记录页面名称、公开页面 URL、观察时间（UTC）、目标链、榜单名称、当时页面显示的代币合约地址。不要只凭币名匹配；必须以链 + 完整合约地址为主键。

### 2. 取得最小必要证据

优先使用用户正常打开且有权访问的公开页面及其可保存的观察证据。若使用 HAR：
- 在提交分析前移除 Cookie、Set-Cookie、Authorization、代理认证、API Key、个人标识和其他凭据；
- 不提交账户登录态、私有请求体、签名、助记词、私钥或钱包授权内容；
- 不为取得数据绕过登录、付费墙、验证码、访问控制或服务商速率限制；
- 不提交原始 HAR/浏览器配置文件到 Git；仓库只保存经过脱敏的必要结论和可公开复现的请求样例。

REA 的离线 HAR 检查不会重新访问 URL。浏览器页面观察需要用户本机的受支持浏览器和 REA 环境；不能假定 GitHub Actions 云端能看到用户手机里的浏览器。

### 3. 用 REA 分析，不直接执行未知脚本

建议顺序：被动观察页面，记录页面结构、脚本和网络元数据；保存并脱敏 HAR（如确有必要）；用 REA 检查 HAR，确认请求方法、公开 URL、状态码、响应类型和时间顺序；导出捕获的脚本，静态分析可能的请求构造、字段映射、分页参数和模块依赖；将静态结论与实际捕获的请求/响应对照。

静态代码中出现一个 URL、函数或字段名，不代表该请求真实发生；HAR 中一次成功请求，也不代表接口长期稳定或允许高频自动化。

### 4. 生成接口研究记录

每个候选接口必须记录以下字段；拿不到的写 unknown，不要猜：

| 字段 | 说明 |
|---|---|
| source / page | AVE、GMGN、Binance Web3 等来源及页面 |
| observed_at_utc | 实际观察时间 |
| request_method | GET/POST 等实际观察值 |
| endpoint | 脱敏后的公开接口 URL；不得含凭据 |
| query_or_body_shape | 参数结构；敏感值全部删除 |
| response_schema | 实际响应中观察到的字段和类型 |
| token_identity | 链名 + 完整合约地址字段映射 |
| pagination | 页码、游标、限制参数；未知则 unknown |
| rate_limit | 仅记录明确观察或官方文档证据 |
| evidence | 脱敏捕获文件摘要/哈希、响应样例摘要或公开文档链接 |
| limitations | 登录要求、地区限制、限流、字段缺失、观察次数等 |

### 5. 生产适配器准入

只有同时满足以下条件，才可把接口做成生产适配器：
- 不需要付费 API Key，或用户明确接受已有可选凭据；本项目默认优先无 Key 的公开接口。
- 不需要绕过认证、访问控制、付费墙、验证码或服务条款限制。
- 至少两次独立观察可重复取得相同结构；不同时间/不同候选均做过验证。
- 响应能稳定映射到链 + 完整合约地址，不能只靠币名或 ticker。
- 明确请求超时、限流、分页、空响应、字段缺失和错误处理。
- 有 fixture 测试覆盖正常响应、空结果、未知字段、错误响应、限流和数据不完整。
- 生产报告区分 available、partial、unavailable、unknown；未观察到不等于不存在。
- 接入后先以观察模式运行，对比现有来源和人工页面结果；未通过验收前不提升推荐等级。

### 6. 与本项目数据模型的映射

新接口只能补充发现或证据字段，不能自行提升安全结论：
- 新币榜单命中：增加来源 provenance 和首次观察时间。
- 池龄：必须来自真实池创建时间或已验证的池数据，不能用榜单首次出现时间冒充池龄。
- 5m 成交/买家：保留来源、窗口、时间戳和字段原始含义；聚合笔数不能冒充独立钱包数。
- LP 锁仓、合约权限、蜜罐、税率、创建者钱包、持有人分布：只有专门的安全数据源实际返回且完成解析时才标记已检查。
- 缺失字段继续是 unknown；榜单交叉命中提高发现优先级，不降低 BUY 安全门槛。
- 所有候选按 chain + contract address 去重；重复池、同名币和不同链同地址不得错误合并。

### 7. 验收清单

每次适配器 PR 至少附：脱敏、可复现的 fixture；请求/响应字段映射说明；单元测试与失败/限流测试；真实运行报告中的 source status、发现数量、去重数量、失败数；与 AVE/GMGN/Binance Web3 页面人工观察的差异清单；不改变安全门槛的证明。

验收时重点检查：是否更早发现截图中的候选、是否减少漏报、是否引入过期/重复数据、是否把未知误当安全、是否因单一来源故障拖垮整轮扫描。

## 手机用户的实际限制

REA 的核心观察流程依赖本机 Node.js、受支持的 agent/MCP 客户端和（网页观察时）本机 Chrome 系浏览器。它不是能直接在 Android 手机上的 GitHub Actions 里远程读取 AVE/GMGN 登录页面的服务。当前用户仅用手机管理仓库，因此先把 REA 作为研究方法与可选本地工具；不把它伪装成已在云端运行的自动接口发现器。

## 上游参考

- [REA 仓库](https://github.com/morluto/rea)
- [REA 网页观察](https://github.com/morluto/rea/blob/main/docs/guides/web/browser-observation.md)
- [REA HAR 离线检查](https://github.com/morluto/rea/blob/main/docs/guides/web/web-network-captures.md)
- [REA 网页脚本导出与静态分析](https://github.com/morluto/rea/blob/main/docs/guides/web/website-script-export.md)
- [REA 模块关系分析](https://github.com/morluto/rea/blob/main/docs/guides/web/website-module-trace.md)