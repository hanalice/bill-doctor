# Bill Doctor（账单医生）

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Unit Tests](https://github.com/hanalice/bill-doctor/actions/workflows/test.yml/badge.svg)](https://github.com/hanalice/bill-doctor/actions/workflows/test.yml)
[![Privacy Guard](https://github.com/hanalice/bill-doctor/actions/workflows/privacy-check.yml/badge.svg)](https://github.com/hanalice/bill-doctor/actions/workflows/privacy-check.yml)
[![Release](https://img.shields.io/github/v/release/hanalice/bill-doctor?include_prereleases)](https://github.com/hanalice/bill-doctor/releases)

> **100% 本地离线 · 确定性 Python 校验 + AI 对话式洗账 · 个人财务全景诊断与跨年趋势看板**

将杂乱的 **招商银行 / 建设银行多借记卡 PDF + 招行信用卡月度 PDF + 支付宝 CSV + 微信支付 XLSX** 四账合一，自动完成分币种余额勾稽（0 误差）、跨账单去重、12 大类 × 34 项二级刚性分层与单笔人工覆写，输出标准 15 列年度明细账、深度财务诊断报告与完全离线的交互式 HTML Dashboard。

![多年收支与储蓄趋势预览](docs/images/多年收支与储蓄趋势.png)

<details>
<summary><b>展开查看更多看板视图（单年消费与逐月钻取 / 健康度与现金流跑道测算）</b></summary>

![单年消费与逐月钻取](docs/images/单年消费与逐月钻取.png)

![健康度与跑道测算](docs/images/健康度与跑道测算.png)

</details>

> 注：以上预览图均基于 100% 虚构的演示数据生成。

---

## 核心特性

* **零复式记账门槛**：不用学 Beancount/复式记账，只需维护一份直观的 `config/rules.json`。
* **确定性校验（防 AI 算错数）**：Python 引擎负责 0 误差余额勾稽、跨账单去重（信用卡还款防重、微/支走储蓄卡快捷支付去重）与区间幂等合并（季度/半年账单直接追加进当年 CSV，不产生碎片文件）。
* **AI 对话式洗账与体检（不绑定特定 IDE）**：内置通用开放规范的双 Skill（`.agents/skills/`）与 `AGENTS.md`，兼容 **Antigravity / Cursor / Claude Code / Codex**；也可脱离 AI 纯跑 Python CLI。
* **100% 本地离线隐私安全**：不上传任何银行流水到云端，生成的 `finance_dashboard.html` 零外网 CDN 依赖，浏览器双击即看「多年趋势 + 单年消费与逐月钻取 + 现金流跑道测算器」。

---

## 3 步快速上手

### 第 1 步：克隆与安装唯一依赖

```bash
git clone https://github.com/hanalice/bill-doctor.git
cd bill-doctor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

> **10 秒零隐私体验 Demo**（无需准备真实账单，直接用仓库内置的 100% 虚构脱敏样例跑通全流程与离线看板）：
> ```bash
> mkdir -p examples/output
> python3 scripts/run_analysis.py --bill-dir examples/demo-2025 --config examples/demo-2025/rules.demo.json --start-date 2025-01-01 --end-date 2025-06-30 --out-csv examples/output/合并财务明细账_2025.csv
> python3 scripts/build_dashboard.py --root examples/output --out examples/output/finance_dashboard.html
> ```
> 完成后用浏览器打开 `examples/output/finance_dashboard.html` 即可交互体验。

### 第 2 步：准备个人规则与原始账单（默认被 `.gitignore` 忽略）

```bash
cp config/rules.example.json config/rules.json
# 编辑 config/rules.json，填入本人姓名、储蓄卡尾号、主业公司及亲友/分类规则
```

将原始账单放入以 `账单流水` 开头的目录（如 `账单流水-2026/`）：
* 招商银行 / 建设银行借记卡流水 PDF（支持同时放入多张储蓄卡，自动识别银行并分卡勾稽）
* 招商银行信用卡月度账单 PDF（文件名形如 `2026年01月信用卡账单.pdf`，可选）
* 支付宝交易明细 CSV（文件名含 `支付宝`）
* 微信支付账单 XLSX（文件名含 `微信`）

<details>
<summary><b>进阶 / 贡献者可选：代码与个人数据物理分离（独立目录软链接用法）</b></summary>

默认直接放在当前仓库目录即可（已由 `.gitignore` 忽略）。如果你希望把个人账本和诊断报告存在独立私有目录（如 `~/finance`），方便长期 `git pull` 升级或在贡献代码时彻底避免误提交隐私：

```bash
mkdir -p ~/finance/.agents
cd ~/finance
ln -s ~/bill-doctor/scripts ./scripts
ln -s ~/bill-doctor/.agents/skills ./.agents/skills
```

此后在 `~/finance` 中运行的所有命令会自动读取 `~/finance/config/rules.json` 与个人数据，个人隐私永不进入开源仓库。

**推荐配置继承写法（默认已内置，零同步维护成本）**：`config/rules.example.json` 顶层已默认声明 `"extends": "base"`，会自动继承本仓库 `config/rules.base.json` 的全部通用大类与词库，个人 `config/rules.json` 只需填写姓名/卡号/亲友名单、`manual_overrides` 及个人独有商户词（详见 [docs/CLI.md](docs/CLI.md#4-规则配置继承extends)）。

</details>

### 第 3 步：运行分析（推荐 AI 驱动全流程，也可纯命令行运行）

#### 方式 A（推荐）：AI 对话式全流程（Antigravity / Cursor / Claude Code / Codex）

AI 底层依然调用本地 Python 脚本做确定性勾稽与去重，同时自动完成**大额未分类对话确认、规则沉淀、撰写深度诊断报告（`.md`）与刷新离线看板**。用 AI 工具打开你的财务工作区，发送自然语言指令即可自动触发内置 Skill：
* 单期入账与诊断：「帮我分析 `账单流水-2026/` 并更新 2026 年财务诊断报告」
* 跨年复盘与看板：「帮我做 2024–2026 跨年财务健康度对比并刷新 Dashboard」

#### 方式 B：纯本地命令行（无需 AI，仅生成明细账 CSV 与离线看板）

如果不需要 AI 交互洗账与文字版诊断报告，也可以直接运行脚本生成明细账 CSV、多年度统计汇总与离线 HTML 看板：

```bash
# 1. 单年全量入库（季度/半年追加时加上 --merge-existing 即可幂等合并）
python3 scripts/run_analysis.py \
  --bill-dir "账单流水-2026" \
  --cc-dir "账单流水-2026" \
  --start-date 2026-01-01 \
  --end-date 2026-12-31 \
  --out-csv "合并财务明细账_2026.csv"

# 2. 多年度指标汇总（可选）
python3 scripts/compare_years.py \
  --csv "2025全年=合并财务明细账_2025.csv" \
  --csv "2026全年=合并财务明细账_2026.csv"

# 3. 一键生成离线交互式看板（自动扫描当前目录所有 合并财务明细账_YYYY.csv）
python3 scripts/build_dashboard.py
```

**常用参数速查**与季度追加示例见 [docs/CLI.md](docs/CLI.md)（所有脚本均支持 `--help` 查看实时中文参数说明）。

---

## 进阶文档与参与贡献

* **分类体系与规则设计白皮书（通俗版）**：[docs/RULES_DESIGN.md](docs/RULES_DESIGN.md)（5 分钟看懂四口袋资金口径、12 个消费大类、防误吸排除词与一次性大件双基线；文末附面向专业用户的 [底层金融概念建模与多视角审阅](docs/advanced/FINANCIAL_DOMAIN_MODEL.md)）
* **指标口径、评分模型与 FAQ**：[docs/METRICS_AND_FAQ.md](docs/METRICS_AND_FAQ.md)（解释为何拆解创收/真实消费/沉没成本/亲友互转、与竞品差异、Dashboard 四维评分与安全跑道公式）
* **命令行与参数完整手册**：[docs/CLI.md](docs/CLI.md)（含全部脚本参数表、季度 `--merge-existing` 追加与看板自定义路径用法）
* **参与贡献与隐私规范**：[docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)（欢迎新增银行解析器、扩充通用词库与优化看板；含物理隔离与双重隐私门禁说明）
* **安全与隐私承诺**：[SECURITY.md](SECURITY.md) · **版本变更记录**：[CHANGELOG.md](CHANGELOG.md)

---

## Roadmap

- [x] **中国建设银行（CCB）借记卡账单适配**：支持建行借记卡流水解析、多借记卡自动分派与跨账单去重（`v0.2.0` 已发布）
- [ ] **更多银行信用卡与借记卡适配器**（如建行信用卡、工行/农行/中行流水，欢迎在 [GitHub Discussions](https://github.com/hanalice/bill-doctor/discussions) 留言投票你最希望优先支持的银行，或通过 Issue 模板提交脱敏表头样例）

---

## License

MIT
