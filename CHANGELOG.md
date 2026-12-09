# Changelog

本项目版本记录遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与语义化版本规范。

## [0.1.0] - 2026-12-09

### Added
- **四账合一确定性解析与勾稽引擎**：支持招商银行借记卡 PDF、招行信用卡月度 PDF、支付宝 CSV 与微信支付 XLSX 合并清洗，自动完成分币种 0 误差余额勾稽、跨账单去重与区间幂等合并（`--merge-existing`）。
- **规则配置继承（`extends: "base"`）**：支持个人配置仅覆写隐私字段与个人独有词条，自动继承通用分类词库基座。
- **双内置 AI Skill**：提供单年入账复盘（`personal-finance-analysis`）与跨年健康度对比（`personal-finance-yoy-review`），兼容 Antigravity / Cursor / Claude Code / Codex。
- **离线零依赖交互式 HTML Dashboard**：支持多年收支与储蓄趋势、单年消费与逐月钻取、健康度评分与动态短板行动建议、现金流跑道测算器。
- **开箱即用脱敏 Demo 与自动化测试**：新增 `examples/demo-2025/` 虚构样例、`tests/test_pipeline.py` 单元测试与 GitHub Actions CI。
- **社区与隐私治理**：配置本地与 CI 双重隐私防泄密门禁、Issue 脱敏模板与 `SECURITY.md`。

### Changed
- PDF 解析依赖由已归档的 `PyPDF2` 迁移至活跃维护的 `pypdf>=4.0.0`，并通过 `requirements.txt` 统一声明。
