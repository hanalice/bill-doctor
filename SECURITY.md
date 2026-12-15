# 安全与隐私策略（Security Policy）

## 核心隐私承诺与边界

**Bill Doctor 工具本身（Python 解析引擎与 HTML 看板）100% 本地离线运行**：
- 所有账单解析、去重勾稽、统计分析与离线 HTML Dashboard 生成均在用户本地完成，**Bill Doctor 自身没有任何后端服务器，不上传账单数据、不内置任何遥测埋点（telemetry）**；
- 生成的 `finance_dashboard.html` 零外部 CDN 依赖，可断网在本地浏览器直接打开；
- **纯本地命令行模式（方式 B）**全程无需联网，100% 物理离线。

**可选 AI 协作模式（方式 A）的数据流向说明**：
- 原始银行 PDF、微信 XLSX、支付宝 CSV 的全量流水仍留在本地由 Python 解析；
- 若你使用**云端大模型**（如 Claude、GPT、Gemini 等）执行对话式洗账与报告撰写，脚本产出的汇总数据（`summary.json` 中的聚合指标、Top 大额明细与 ≥300 元未分类片段）、本地 `config/rules.json` 及 `.md` 报告文本会作为 Prompt 上下文发往你所选模型服务商的推理接口（数据策略受对应服务商条款约束）；
- 对数据零出境有严格要求的用户，请使用**纯本地命令行模式**，或接入**本地部署模型**（Ollama / LM Studio / vLLM 等）。完整三模式对照与 Python/AI 分工见 [docs/METRICS_AND_FAQ.md](docs/METRICS_AND_FAQ.md#q6既然有-ai-参与为什么还说本地离线账单到底会不会上传)。

## 个人账单防误提交机制

仓库默认通过三重机制防止个人财务数据泄露到 GitHub：
1. `.gitignore` 默认忽略 `账单流水*/`、`*.pdf`、`*.xlsx`、`*.xls`、`config/rules.json` 及个人报告产物；
2. 本地 `.githooks/pre-commit` 与 `scripts/check_privacy.sh` 在提交前拦截敏感文件与本地 `.privacy_blocklist` 关键词；
3. GitHub Actions `.github/workflows/privacy-check.yml` 在每次 Push / PR 自动复核。

## 漏洞与安全问题反馈

如发现代码存在安全漏洞（例如离线 HTML 看板 XSS、路径穿越或潜在隐私泄露风险），请**勿直接公开披露细节**，可通过以下方式私下联系：
- 使用 GitHub 仓库的 **Security → Advisories → Report a vulnerability**（Private Vulnerability Reporting）提交报告；
- 我们将在确认后尽快修复并发布安全更新。
