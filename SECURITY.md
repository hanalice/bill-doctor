# 安全与隐私策略（Security Policy）

## 核心隐私承诺

**Bill Doctor 是一款 100% 本地离线运行的个人财务工具**：
- 所有账单解析、去重勾稽、统计分析与离线 HTML Dashboard 生成均在用户本地完成，**不向任何外部服务器上传账单数据、不内置任何遥测埋点（telemetry）**；
- 生成的 `finance_dashboard.html` 零外部 CDN 依赖，可断网在本地浏览器直接打开。

## 个人账单防误提交机制

仓库默认通过三重机制防止个人财务数据泄露到 GitHub：
1. `.gitignore` 默认忽略 `账单流水*/`、`*.pdf`、`*.xlsx`、`*.xls`、`config/rules.json` 及个人报告产物；
2. 本地 `.githooks/pre-commit` 与 `scripts/check_privacy.sh` 在提交前拦截敏感文件与本地 `.privacy_blocklist` 关键词；
3. GitHub Actions `.github/workflows/privacy-check.yml` 在每次 Push / PR 自动复核。

## 漏洞与安全问题反馈

如发现代码存在安全漏洞（例如离线 HTML 看板 XSS、路径穿越或潜在隐私泄露风险），请**勿直接公开披露细节**，可通过以下方式私下联系：
- 使用 GitHub 仓库的 **Security → Advisories → Report a vulnerability**（Private Vulnerability Reporting）提交报告；
- 我们将在确认后尽快修复并发布安全更新。
