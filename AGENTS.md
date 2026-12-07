# Bill Doctor · AI Agent 协作指南

本仓库是开源个人财务诊断工具 **Bill Doctor（账单医生）**，支持所有主流 AI 编程工具（Antigravity、Claude Code、Cursor、Codex）。

## 内置双 Skill 分工

1. **单年度入账与逐月/分季度复盘**：`.agents/skills/personal-finance-analysis/SKILL.md`
   * 触发时机：用户拉取了新的年度/半年度/季度个人账单（招行借记卡 PDF、招行信用卡 PDF、支付宝 CSV、微信 XLSX）。
   * 核心规则：一年一套产物（`合并财务明细账_<YYYY>.csv` + `个人财务状况诊断报告_<YYYY>.md`），季度/半年账单使用 `--merge-existing` 原地幂等合入。
2. **跨年长期对比与健康度复盘**：`.agents/skills/personal-finance-yoy-review/SKILL.md`
   * 触发时机：用户需要对比两年及以上财务趋势、消费迁移与健康度评级。
   * 核心规则：全局唯一维护 `年度财务健康度与跨年对比报告.md` 与离线 `finance_dashboard.html`。

## 隐私红线

* 本开源仓库严禁提交任何真实个人账单（`.pdf`/`.xlsx`/`.csv`）、真实 `config/rules.json`、个人诊断报告或生成的 `finance_dashboard.html`。
* 提交前务必运行 `bash scripts/check_privacy.sh`。
