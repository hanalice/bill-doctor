# Bill Doctor · AI Agent 协作指南

本仓库是开源个人年度财务诊断工具 **Bill Doctor（账单医生）**，支持主流 AI 编程工具（Antigravity、Claude Code、Cursor、Codex）。

## 内置双 Skill 分工

1. **单年度入账与逐月/分季度复盘**：`.agents/skills/personal-finance-analysis/SKILL.md`
   * 触发时机：用户拉取了新的年度/半年度/季度个人账单（招行借记卡 PDF、招行信用卡 PDF、支付宝 CSV、微信 XLSX）。
   * 核心规则：一年一套产物（`合并财务明细账_<YYYY>.csv` + `个人财务状况诊断报告_<YYYY>.md`），季度/半年账单使用 `--merge-existing` 原地幂等合入。
2. **跨年长期对比与健康度复盘**：`.agents/skills/personal-finance-yoy-review/SKILL.md`
   * 触发时机：用户需要对比两年及以上财务趋势、消费迁移与健康度评级。
   * 核心规则：全局唯一维护 `年度财务健康度与跨年对比报告.md` 与离线 `finance_dashboard.html`。

## 核心目录索引

* `config/rules.base.json`：系统通用词库与消费大类底座（由 `"extends": "base"` 自动继承，普通用户无需修改）。
* `config/rules.example.json`：极简带中文注释的个人配置模板（默认继承 `rules.base.json`，本地真实规则为被忽略的 `config/rules.json`）。
* `scripts/run_analysis.py`：四账合一主 CLI（支持 `--merge-existing` 区间幂等合并）。
* `scripts/finance_pipeline/`：多源账单解析器（`parsers.py`）与去重/分类/统计引擎（`engine.py`）。
* `scripts/compare_years.py`：多年度财务指标与消费迁移汇总脚本。
* `scripts/build_dashboard.py`：离线零依赖交互式 HTML Dashboard 生成器。
* `scripts/check_privacy.sh`：隐私防泄密检查脚本（默认扫描暂存区，`--all` 扫描全仓库）。
* `.githooks/pre-commit` & `.github/workflows/privacy-check.yml`：本地提交前与远端 CI 双重隐私门禁。
* `docs/METRICS_AND_FAQ.md`：核心财务归属口径、与竞品差异、Dashboard 四维健康度/跑道公式与常见 Q&A。
* `docs/CLI.md`：命令行脚本完整参数与典型场景参考手册。
* `docs/CONTRIBUTING.md`：开源贡献指南与隐私安全规范。

## 迭代与发版原则（0.x 阶段）

* **零兼容包袱，直接按目标实现**：当前处于 `0.x` 早期迭代且尚无外部真实用户阶段，代码与配置设计**直接按目标状态实现，不为历史版本写多余的向后兼容或降级代码**，允许引入 Breaking Changes。
* **显式变更告知**：每次引入不兼容变更时，**必须在 `CHANGELOG.md`（及 GitHub Release Notes）中单列 `### Breaking Changes` 显式说明**。

## AI 参与透明披露与 Changelog 规范

* **默认纯本地原则**：本工具的核心解析、去重、统计、周期账单识别与离线看板默认由纯本地 Python 确定性完成，不依赖 AI。
* **AI 参与必须显式标注**：编写或更新 `CHANGELOG.md`、Release Notes、`README.md`、`site/` 及相关文档时，凡涉及 AI 参与的功能或环节（即使仅用于生成报告文案、辅助配置或解读待核实项），**必须明确指出「哪个环节用到了 AI、以及进入 AI 上下文的数据边界」**，消除用户对隐私的顾虑。
* **Changelog 用户视角**：`CHANGELOG.md` 参考 `0.3.0` 风格精炼撰写，聚焦「用户能做什么、解决了什么问题」，不堆砌内部字段名、函数名或实现细节。

## 隐私红线

* 本开源仓库严禁提交任何真实个人账单（`.pdf`/`.xlsx`/`.csv`）、真实 `config/rules.json`、个人诊断报告、`finance_summary.json` 或生成的 `finance_dashboard.html`。
* 仓库已配置 `.githooks/pre-commit` 与 GitHub Actions 双重隐私门禁；若本地未启用 `git config core.hooksPath .githooks`，提交前请先启用或运行 `bash scripts/check_privacy.sh`。
