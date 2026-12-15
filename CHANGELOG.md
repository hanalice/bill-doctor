# Changelog

本项目版本记录遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与语义化版本规范。

## [0.3.0] - 2026-12-15

### Added
- **国产桌面 AI 助手（WorkBuddy / 豆包工作）零命令行支持**：打开项目即可自动加载规则与双 Skill，首次使用由 AI 自动完成依赖安装、中文问答生成 `config/rules.json` 与账单目录归位，大幅降低非程序员上手门槛。
- **隐私边界与 Python / AI 分工说明**：在 FAQ 与 `SECURITY.md` 中完整拆清「纯本地命令行 / 本地模型 / 云端模型」三模式的数据流向，以及确定性 Python 引擎与可选 AI 协作层的职责边界。

## [0.2.0] - 2026-12-13

### Breaking Changes
- **配置底座物理拆分与强校验**：通用词库迁入 `config/rules.base.json`，个人配置须通过 `"extends": "base"` 继承或按新格式为每条 `consumption_rules` 声明 `cat2` 与合法 `tier`（`基础刚需` / `契约保障` / `弹性品质`），且 `(cat1, cat2)` 必须唯一。
- **标准明细账升级为 15 列 CSV**：在原 13 列基础上新增第 14 列 `刚性层级` 与第 15 列 `一次性大件`；建议用新版 `run_analysis.py` 重跑历史年份账单以应用新分类与税费口径。
- **移除「转账」消费类目**：微信/支付宝转账退回统一归入 `其他收入 / 转账退回`，不再进入真实消费。

### Added
- **多借记卡与中国建设银行（CCB）借记卡流水解析**：自动扫描目录内全部非信用卡银行流水 PDF，按首页特征分派招行/建行解析器并分卡 0 误差余额勾稽；配置支持 `owner.debit_cards` 多卡数组与本人他行互转隔离。
- **金融概念设计与分类体系升级**：
  - 通用底座升级为 **12 个固定一级类目 × 34 条二级规则**，拆分房租/物业水电、市内通勤/城际出行、数码家电/服饰美妆/日用百货，新增「人身保险」与「人情与宴请」；
  - 新增非消费独立口径 **`税费与政务`**（个税补税、社保/医保缴费、行政罚款），不污染真实消费与安全跑道，但在储蓄率与家庭自由现金流（FCF）中据实扣减；
  - 规则引擎新增 `exclude_keywords` 防跨类目误吸、`(cat1, cat2)` 复合键合并、结构化 `credit_sources` 与 `refund_offset_rules`（彻底移除引擎内硬编码商户特判）；
  - 新增**信用还款覆盖判定**：未导入账单明细的信用还款整笔计入消费并触发告警，宁可粗记绝不漏记；
  - 新增确定性「一次性大件」标记（默认阈值 3,000 元，`recurring: true` 类目除外），报表与看板输出全口径/日常双月均消费、家庭 FCF、结余转化率、刚性三层占比与投资分层。
- **Dashboard 交互大升级**：
  - 顶部四大 KPI 增加口径说明气泡；
  - 单年消费支持点击一级类目展开/收起二级分类下钻；
  - 新增消费刚性结构分层堆叠条与大额资产购置展示；
  - 亲友互转多年敞口图升级为正负双向共享零轴，新增年份悬停/点击逐人明细。
- **双层设计文档与验收用例集**：新增通俗版 [docs/RULES_DESIGN.md](docs/RULES_DESIGN.md)、高级规格 [docs/advanced/FINANCIAL_DOMAIN_MODEL.md](docs/advanced/FINANCIAL_DOMAIN_MODEL.md)、[docs/METRICS_AND_FAQ.md](docs/METRICS_AND_FAQ.md) 及 41 条分类回归用例集（`tests/fixtures/classification_cases.json`）与规则覆盖率 CI 门禁。

### Fixed
- 修复 `pypdf` 抽取招行 PDF 文本时在中文字符及全角括号间插入多余空格的问题。
- 修复亲友互转净转入时右轴与折线标签硬拼负号、净转入柱条丢失的方向歧义问题。
- 修复退款改写二级分类导致原二级类目无法净额冲销的问题。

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
