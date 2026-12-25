# Bill Doctor（账单医生）

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Unit Tests](https://github.com/hanalice/bill-doctor/actions/workflows/test.yml/badge.svg)](https://github.com/hanalice/bill-doctor/actions/workflows/test.yml)
[![Privacy Guard](https://github.com/hanalice/bill-doctor/actions/workflows/privacy-check.yml/badge.svg)](https://github.com/hanalice/bill-doctor/actions/workflows/privacy-check.yml)
[![Release](https://img.shields.io/github/v/release/hanalice/bill-doctor?include_prereleases)](https://github.com/hanalice/bill-doctor/releases)
[![Website](https://img.shields.io/badge/%E5%9C%A8%E7%BA%BF%E4%B8%BB%E9%A1%B5-GitHub%20Pages-1d4ed8)](https://hanalice.github.io/bill-doctor/)

> **微信、支付宝与银行卡账单合并、去重与对账稽核工具 · Python 本地离线财务分析 + 可选 AI 对话洗账· 个人财务全景诊断与跨年趋势看板**

将杂乱的 **招商银行 / 建设银行多借记卡 PDF + 招行信用卡月度 PDF + 支付宝账单 CSV + 微信支付账单 XLSX** 四账合一，自动完成分币种余额勾稽（对账 / 稽核，0 误差）、跨账单去重、12 大类 × 34 项二级刚性分层与单笔人工覆写，输出标准 15 列年度明细账、深度个人财务分析报告与完全离线的交互式 HTML Dashboard。

![多年收支与储蓄趋势预览](docs/images/多年收支与储蓄趋势.png)

<details>
<summary><b>展开查看更多看板视图（单年消费与逐月钻取 / 健康度与现金流跑道测算）</b></summary>

![单年消费与逐月钻取](docs/images/单年消费与逐月钻取.png)

![健康度与跑道测算](docs/images/健康度与跑道测算.png)

</details>

> 注：以上预览图均基于 100% 虚构的演示数据生成。

---

## 解决什么问题

* **多平台账单分散难合并**：同时使用微信、支付宝、招商银行/建设银行借记卡与信用卡，年度流水格式各异，手工整理 Excel 容易重复记账。
* **流水核对易出错、不放心全交给 AI**：用确定性 Python 脚本完成跨账单去重、余额勾稽与对账稽核，避免 AI 直接算错金额。
* **不想学 Beancount，又担心账单隐私**：零复式记账门槛，纯命令行模式 100% 本地离线完成个人财务分析与跨年对比。

## 核心特性

* **零复式记账门槛**：不用学 Beancount，只需一份继承通用词库的 `config/rules.json`。
* **确定性校验（防 AI 算错数）**：Python 引擎负责 0 误差余额勾稽、跨账单去重与季度 `--merge-existing` 幂等合并。
* **多端 AI 协作（也可脱离 AI 运行）**：内置开放规范双 Skill（`.agents/skills/`）与 `AGENTS.md`，兼容 **WorkBuddy / 豆包工作 / Cursor / Claude Code / Antigravity / Codex**。
* **本地离线优先，隐私边界透明**：工具无后端、无遥测、看板零 CDN，纯命令行 **100% 断网物理离线**；云端 AI 模式下原始全量流水留在本地解析，仅汇总与待核实片段进入所选模型上下文（[详见隐私与分工 FAQ](docs/METRICS_AND_FAQ.md#q6既然有-ai-参与为什么还说本地离线账单到底会不会上传)）。

---

## 快速上手

### 方式 A（推荐）：AI 零命令行上手

适合普通用户与所有支持本地工具的 AI 助手，环境安装、规则配置与账单归位均由 AI 自动完成：

1. **获取项目**：点击右上角 `Code → Download ZIP` 解压（或 `git clone https://github.com/hanalice/bill-doctor.git`）。
2. **用 AI 工具打开目录**：
   * **WorkBuddy（腾讯）**：直接打开项目文件夹，`.codebuddy/` 自动加载规则与双 Skill。
   * **豆包工作**：在「技能 → 导入本地技能」导入 `.agents/skills/personal-finance-analysis` 与 `personal-finance-yoy-review`，再授权该目录。
   * **Antigravity / Cursor / Claude Code / Codex**：直接打开仓库即可自动读取 `AGENTS.md` 与双 Skill。
3. **拖入账单并发送一句话**：把招行/建行 PDF、支付宝 CSV、微信 XLSX 拖入目录，发送：
   > 「帮我初始化 Bill Doctor 环境和个人配置，并分析我刚放进来的账单，生成诊断报告和离线看板」

后续日常追加或跨年对比，直接发「帮我分析 `账单流水-2026Q2/` 并更新 2026 年诊断报告」或「做 2024–2026 跨年对比并刷新 Dashboard」即可。

<details>
<summary><b>展开查看实测效果（豆包工作 / WorkBuddy 零命令行跑通虚构样例）</b></summary>

**豆包工作：一句话冷启动 + 内嵌预览离线交互式 Dashboard**
![豆包工作零命令行启动与看板预览](docs/images/doubao-dashboard-demo.png)

**豆包工作：深度诊断要点、交互确认与 15 列明细账预览**
![豆包工作诊断要点与CSV明细账预览](docs/images/doubao-csv-demo.png)

**WorkBuddy（腾讯）：自动初始化环境、四项门禁全过并输出 4 大产物**
![WorkBuddy零命令行初始化与产物汇总](docs/images/workbuddy-demo.png)

</details>

### 方式 B：纯本地命令行（无需 AI，100% 物理离线）

不依赖任何 AI，可直接生成标准 15 列明细账 CSV、跨年汇总与完整的**多年 + 单年离线 HTML 看板（含健康度评分与安全跑道）**：

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cp config/rules.example.json config/rules.json   # 填入本人姓名、卡号后4位与发薪公司

# 单年入库（季度追加加 --merge-existing）与生成离线看板
python3 scripts/run_analysis.py --bill-dir "账单流水-2026" --cc-dir "账单流水-2026" --start-date 2026-01-01 --end-date 2026-12-31 --out-csv "合并财务明细账_2026.csv"
python3 scripts/build_dashboard.py
```

> 10 秒虚构数据 Demo、跨年对比 `compare_years.py`、账单命名规范与独立目录物理隔离（`ln -s`）详见 [命令行手册 docs/CLI.md](docs/CLI.md)。

---

## 文档导航

* **命令行与 Demo 手册**：[docs/CLI.md](docs/CLI.md) — 10 秒 Demo、完整参数表、季度追加与物理隔离用法
* **分类体系与规则设计**：[docs/RULES_DESIGN.md](docs/RULES_DESIGN.md) — 四口袋口径、12 大类分层与防误吸规则（附 [高级金融领域模型](docs/advanced/FINANCIAL_DOMAIN_MODEL.md)）
* **指标口径、评分与 FAQ**：[docs/METRICS_AND_FAQ.md](docs/METRICS_AND_FAQ.md) — 健康度与安全跑道公式、隐私边界与 Python/AI 分工
* **参与贡献与隐私门禁**：[docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) · **安全策略**：[SECURITY.md](SECURITY.md) · **变更日志**：[CHANGELOG.md](CHANGELOG.md)

---

## Roadmap

- [x] **中国建设银行（CCB）借记卡账单适配**：多借记卡自动分派与 0 误差勾稽（`v0.2.0`）
- [x] **国产桌面 AI 助手零命令行适配**：支持 WorkBuddy 与豆包工作冷启动、隐私边界透明化（`v0.3.0`）
- [x] **周期账单自动挖掘、90 天防断流提示与 `finance_summary.json`**：防重复扣减刚性基线、已结清账单隔离与下游机器可读契约（`v0.4.0`）
- [ ] **免 Python 环境单文件可执行包**：通过 GitHub Releases 提供 Windows `.exe` 与 macOS 预编译二进制
- [ ] **更多银行账单适配器**：建行信用卡、工行/农行/中行流水（欢迎在 [Discussions](https://github.com/hanalice/bill-doctor/discussions) 投票或提 Issue 样例）

---

## License

MIT
