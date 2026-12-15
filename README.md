# Bill Doctor（账单医生）

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Unit Tests](https://github.com/hanalice/bill-doctor/actions/workflows/test.yml/badge.svg)](https://github.com/hanalice/bill-doctor/actions/workflows/test.yml)
[![Privacy Guard](https://github.com/hanalice/bill-doctor/actions/workflows/privacy-check.yml/badge.svg)](https://github.com/hanalice/bill-doctor/actions/workflows/privacy-check.yml)
[![Release](https://img.shields.io/github/v/release/hanalice/bill-doctor?include_prereleases)](https://github.com/hanalice/bill-doctor/releases)

> **本地离线引擎 · 确定性 Python 校验 + 可选 AI 对话洗账 · 个人财务全景诊断与跨年趋势看板**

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
* **AI 对话式洗账与体检（不绑定特定 IDE）**：内置通用开放规范的双 Skill（`.agents/skills/`）与 `AGENTS.md`，兼容 **Antigravity / Cursor / Claude Code / Codex / WorkBuddy / 豆包工作**（客户端接入见下）；也可脱离 AI 纯跑 Python CLI。
* **本地离线优先，隐私边界透明**：工具本身无后端、无遥测，生成的 `finance_dashboard.html` 零外网 CDN 依赖，纯命令行模式可 **100% 断网物理离线**运行；接入云端 AI 协作时，原始全量流水仍由本地 Python 解析，仅汇总指标与待核实片段进入你所选的模型上下文（[详见隐私边界与分工 FAQ](docs/METRICS_AND_FAQ.md#q6既然有-ai-参与为什么还说本地离线账单到底会不会上传)）。

---

## 快速上手

### 路径一：普通用户零命令行上手（推荐 WorkBuddy / 豆包工作）

不会用 Git、不想敲命令或手改 JSON？只需 3 步，剩下的环境安装与配置全交给 AI 自动完成：

1. **下载项目**：点击本页右上角 `Code → Download ZIP` 下载并解压到任意文件夹（如桌面 `bill-doctor`）。
2. **用桌面 AI 工具打开**：
   * **WorkBuddy（腾讯）**：直接「打开文件夹」选中解压后的 `bill-doctor` 目录（项目内 `.codebuddy/` 会自动加载规则与双 Skill，无需额外导入）。
   * **豆包工作**：先在「技能 → 导入本地技能」依次导入 `.agents/skills/personal-finance-analysis` 与 `.agents/skills/personal-finance-yoy-review`，再授权打开该目录。
3. **拖入账单并发送一句话**：把导出的招行/建行 PDF、支付宝 CSV、微信 XLSX 直接拖进该文件夹，发送：
   > 「帮我初始化 Bill Doctor 环境和个人配置，并分析我刚放进来的账单，生成诊断报告和离线看板」

AI 会自动检测并安装唯一依赖 `pypdf`、通过 3–4 个日常问答帮你生成 `config/rules.json`、归置账单目录、运行本地 Python 确定性勾稽、对话确认大额未分类项，最后生成诊断报告并让你双击打开 `finance_dashboard.html`。

> 隐私提示：若你使用云端模型，仅汇总 JSON、大额未分类片段与 `config/rules.json` 会进入模型上下文，原始全量流水留在本地解析（详见 [隐私边界 FAQ](docs/METRICS_AND_FAQ.md#q6既然有-ai-参与为什么还说本地离线账单到底会不会上传)）。

<details>
<summary><b>展开查看实测效果（豆包工作 / WorkBuddy 零命令行跑通虚构样例）</b></summary>

**豆包工作：一句话冷启动 + 内嵌预览离线交互式 Dashboard**
![豆包工作零命令行启动与看板预览](docs/images/doubao-dashboard-demo.png)

**豆包工作：深度诊断要点、交互确认与 15 列明细账预览**
![豆包工作诊断要点与CSV明细账预览](docs/images/doubao-csv-demo.png)

**WorkBuddy（腾讯）：自动初始化环境、四项门禁全过并输出 4 大产物**
![WorkBuddy零命令行初始化与产物汇总](docs/images/workbuddy-demo.png)

</details>

---

### 路径二：开发者 / 命令行 3 步上手

#### 第 1 步：克隆与安装唯一依赖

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

#### 第 2 步：准备个人规则与原始账单（默认被 `.gitignore` 忽略）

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

#### 第 3 步：运行分析（推荐 AI 驱动全流程，也可纯命令行运行）

##### 方式 A（推荐）：AI 对话式全流程（Antigravity / Cursor / Claude Code / Codex / WorkBuddy / 豆包工作）

AI 底层依然调用本地 Python 脚本做确定性勾稽与去重，同时自动完成**大额未分类对话确认、规则沉淀、撰写深度诊断报告（`.md`）与刷新离线看板**（若接入云端模型，仅汇总 JSON、大额未分类片段与 `rules.json` 会进入模型上下文；如需全链路离线可改用本地模型或下方方式 B，详见 [FAQ Q6–Q7](docs/METRICS_AND_FAQ.md#q6既然有-ai-参与为什么还说本地离线账单到底会不会上传)）。用 AI 工具打开你的财务工作区，发送自然语言指令即可自动触发内置 Skill：
* 单期入账与诊断：「帮我分析 `账单流水-2026/` 并更新 2026 年财务诊断报告」
* 跨年复盘与看板：「帮我做 2024–2026 跨年财务健康度对比并刷新 Dashboard」

**各客户端接入**：
* **Antigravity / Cursor / Claude Code / Codex**：直接打开本仓库，读取 `AGENTS.md` 与 `.agents/skills/*/SKILL.md`，无需额外配置。
* **WorkBuddy（腾讯）**：项目级自动读取 `.codebuddy/`——`CODEBUDDY.md` 与 `rules/bill-doctor.md` 已把入口指向 `AGENTS.md` 与两个 Skill，打开仓库即可用。
* **豆包工作**：本地技能目录同为 `~/.agents/skills`，可在「技能 → 导入本地技能」选择 `.agents/skills/personal-finance-analysis` 与 `.agents/skills/personal-finance-yoy-review`，再授权本仓库目录（或把内容直接放进工作区）；按官方文档的本地技能格式与本仓库 Skill 一致。

##### 方式 B：纯本地命令行（无需 AI，100% 物理离线）

如果不需要 AI 交互洗账与文字版 `.md` 诊断报告，或希望全程零外网运行，可直接运行 Python 脚本生成标准明细账 CSV、跨年指标汇总，以及完整的**多年 + 单年离线 HTML 看板（含健康度评分与安全跑道）**：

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
- [x] **国产桌面 AI 助手零命令行适配**：支持 WorkBuddy 与豆包工作冷启动自动装依赖、问答生成个人配置与隐私边界透明化（`v0.3.0` 已发布）
- [ ] **免 Python 环境单文件可执行包**：通过 GitHub Releases 提供 Windows `.exe` 与 macOS 预编译二进制，让完全未安装 Python 的普通用户也能开箱即用
- [ ] **更多银行信用卡与借记卡适配器**（如建行信用卡、工行/农行/中行流水，欢迎在 [GitHub Discussions](https://github.com/hanalice/bill-doctor/discussions) 留言投票你最希望优先支持的银行，或通过 Issue 模板提交脱敏表头样例）

---

## License

MIT
