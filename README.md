# Bill Doctor（账单医生）

> **100% 本地离线 · 确定性 Python 校验 + AI 对话式洗账 · 个人财务全景诊断与跨年趋势看板**

将杂乱的 **招商银行借记卡 PDF + 招行信用卡月度 PDF + 支付宝 CSV + 微信支付 XLSX** 四账合一，自动完成分币种余额勾稽（0 误差）、跨账单去重、规则分类与单笔人工覆写，输出标准 13 列年度明细账、深度财务诊断报告与完全离线的交互式 HTML Dashboard。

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
git clone https://github.com/<your-username>/bill-doctor.git
cd bill-doctor
pip install PyPDF2
```

### 第 2 步：准备个人规则与原始账单（默认被 `.gitignore` 忽略）

```bash
cp config/rules.example.json config/rules.json
# 编辑 config/rules.json，填入本人姓名、储蓄卡尾号、主业公司及亲友/分类规则
```

将原始账单放入以 `账单流水` 开头的目录（如 `账单流水-2026/`）：
* 招商银行借记卡流水 PDF（文件名含 `招商`）
* 招商银行信用卡月度账单 PDF（文件名形如 `2026年01月信用卡账单.pdf`，可选）
* 支付宝交易明细 CSV（文件名含 `支付宝`）
* 微信支付账单 XLSX（文件名含 `微信`）

### 第 3 步：运行分析（纯脚本 或 AI 对话二选一）

#### 方式 A：纯本地命令行（无需 AI）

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

#### 方式 B：配合 AI 编程工具（Antigravity / Cursor / Claude Code / Codex）

直接用 AI 工具打开你的财务工作区，发送自然语言指令即可自动触发内置 Skill：
* 单期入账与诊断：「帮我分析 `账单流水-2026/` 并更新 2026 年财务诊断报告」
* 跨年复盘与看板：「帮我做 2024–2026 跨年财务健康度对比并刷新 Dashboard」

---

## 推荐的“代码与个人数据分离”用法

如果你希望把个人账本和诊断报告存在独立私有目录（如 `~/finance`），同时持续升级 `bill-doctor`：

```bash
cd ~/finance
ln -s ~/workspace/bill-doctor/scripts ./scripts
mkdir -p .agents
ln -s ~/workspace/bill-doctor/.agents/skills ./.agents/skills
```

此后在 `~/finance` 中运行的所有命令自动读取 `~/finance/config/rules.json` 与个人数据，个人隐私永不进入开源仓库。

---

## 仓库结构

```text
bill-doctor/
├── AGENTS.md                         # 跨 AI 工具统一引导说明
├── config/
│   └── rules.example.json            # 脱敏分类与归属规则模板
├── scripts/
│   ├── run_analysis.py               # 四账合一 CLI（支持季度/半年 --merge-existing）
│   ├── compare_years.py              # 跨年指标与消费迁移汇总脚本
│   ├── build_dashboard.py            # 离线交互式 HTML Dashboard 生成器
│   ├── check_privacy.sh              # 提交前隐私防泄密检查脚本
│   └── finance_pipeline/             # 多源解析器（parsers.py）与去重分类引擎（engine.py）
└── .agents/skills/
    ├── personal-finance-analysis/    # Skill 1：单年度入账、质量门禁与 8 板块诊断报告
    └── personal-finance-yoy-review/  # Skill 2：跨年健康度评估、长期复盘与看板刷新
```

## License

MIT
