# 命令行工具参考（CLI Reference）

Bill Doctor 提供三个可脱离 AI 独立运行的本地 Python 脚本，全部支持 `-h` / `--help` 查看实时中文帮助。

> 所有脚本默认在当前工作目录查找 `config/rules.json` 与 `合并财务明细账_YYYY.csv`，因此也原生兼容「独立数据目录 + 软链接」用法（见下方第 5 节）。

## 0. 10 秒零隐私体验 Demo

无需准备真实账单，直接用仓库内置的 100% 虚构脱敏样例跑通全流程与离线看板：

```bash
mkdir -p examples/output
python3 scripts/run_analysis.py --bill-dir examples/demo-2025 --config examples/demo-2025/rules.demo.json --start-date 2025-01-01 --end-date 2025-06-30 --out-csv examples/output/合并财务明细账_2025.csv
python3 scripts/build_dashboard.py --root examples/output --out examples/output/finance_dashboard.html
```

完成后用浏览器打开 `examples/output/finance_dashboard.html` 即可交互体验。

### 原始账单目录与文件命名约定
将原始账单放入以 `账单流水` 开头的目录（如 `账单流水-2026/`，默认受 `.gitignore` 保护）：
- **借记卡流水 PDF**：招商银行 / 建设银行多借记卡 PDF（自动识别银行并分卡勾稽）
- **信用卡月度账单 PDF**：招商银行月度账单，文件名形如 `2026年01月信用卡账单.pdf`（可选）
- **支付宝交易明细 CSV**：文件名含 `支付宝`
- **微信支付账单 XLSX**：文件名含 `微信`

---

## 1. `scripts/run_analysis.py` —— 四账合一清洗与统计

将招商银行 / 建设银行多借记卡 PDF、招行信用卡月度 PDF、支付宝 CSV、微信 XLSX 合并清洗，执行 0 误差余额勾稽、跨账单去重、二级刚性分层与一次性大件判定，输出标准 15 列年度明细账 CSV。

### 参数说明

| 参数 | 必填 | 默认值 | 说明 |
| :--- | :---: | :--- | :--- |
| `--bill-dir` | 是 | - | 本期原始账单目录（含招行借记卡 PDF、支付宝 CSV、微信 XLSX） |
| `--cc-dir` | 否 | 无 | 招行信用卡月度账单目录；**可多次传入**以合并跨月/跨年账单（与借记卡同目录时传同一路径即可） |
| `--start-date` | 否 | 不限 | 本期账单起始日期 `YYYY-MM-DD`（闭区间） |
| `--end-date` | 否 | 不限 | 本期账单截止日期 `YYYY-MM-DD`（闭区间） |
| `--out-csv` | 是 | - | 目标年度合并明细账 CSV 路径（如 `合并财务明细账_2026.csv`） |
| `--merge-existing` | 否 | 关闭 | 若目标 CSV 已存在，保留区间外旧记录并与本期新记录幂等合并（季度/半年追加专用） |
| `--config` | 否 | `config/rules.json` | 分类与归属规则 JSON 配置文件路径 |
| `--out-summary` | 否 | 无 | 可选：将结构化汇总统计与质量告警导出为 JSON 文件 |
| `--out-finance-summary` | 否 | `<out-csv 同目录>/finance_summary.json` | 输出标准化机器可读摘要 `finance_summary.json`（含防重刚性基线、`recurring_bills`、`one_off_outliers`） |
| `--current-cash` | 否 | 无 | 可选：当前可用高流动性现金（元），传入后终端输出未来 90 天防断流谷底与预警；不传不报错 |

### 典型用法

**场景 A：单年全量入库**

```bash
python3 scripts/run_analysis.py \
  --bill-dir "账单流水-2026" \
  --cc-dir "账单流水-2026" \
  --start-date 2026-01-01 \
  --end-date 2026-12-31 \
  --out-csv "合并财务明细账_2026.csv"
```

**场景 B：季度 / 半年增量追加（幂等合入当年 CSV，不产生碎片文件）**

```bash
python3 scripts/run_analysis.py \
  --bill-dir "账单流水-2026Q2" \
  --cc-dir "账单流水-2026Q2" \
  --start-date 2026-04-01 \
  --end-date 2026-06-30 \
  --out-csv "合并财务明细账_2026.csv" \
  --merge-existing
```

---

## 2. `scripts/compare_years.py` —— 跨年财务指标对比

汇总两年及以上的核心收支、真实储蓄率、消费大类迁移与亲友往来敞口，用于跨年复盘。

### 参数说明

| 参数 | 必填 | 默认值 | 说明 |
| :--- | :---: | :--- | :--- |
| `--csv` | 是 | - | 格式为 `"标签=CSV路径"`，可传入 2 个及以上 |
| `--out-json` | 否 | 无 | 可选：导出结构化对比结果 JSON 路径 |

### 典型用法

```bash
python3 scripts/compare_years.py \
  --csv "2024全年=合并财务明细账_2024.csv" \
  --csv "2025全年=合并财务明细账_2025.csv" \
  --csv "2026全年=合并财务明细账_2026.csv"
```

---

## 3. `scripts/build_dashboard.py` —— 离线交互式 HTML 看板

自动扫描指定目录下所有 `合并财务明细账_YYYY.csv`，生成零外网依赖的单文件交互式看板（多年趋势 + 单年消费与逐月钻取 + 现金流跑道测算器），浏览器双击即可打开。

### 参数说明

| 参数 | 必填 | 默认值 | 说明 |
| :--- | :---: | :--- | :--- |
| `--root` | 否 | 当前工作目录 | 存放 `合并财务明细账_YYYY.csv` 的数据目录 |
| `--out` | 否 | `<root>/finance_dashboard.html` | 输出 HTML 文件路径 |
| `--summary` | 否 | `<root>/finance_summary.json` | 可选：指定 `finance_summary.json` 路径；若缺失则自动从最新年度 CSV 即时计算 |
| `--current-cash` | 否 | 无 | 可选：当前可用高流动性现金（元），用于初始化看板底部「未来 90 天防断流提示卡」；不传不报错 |

### 典型用法

```bash
# 默认扫描当前目录并输出 ./finance_dashboard.html
python3 scripts/build_dashboard.py

# 指定数据目录与输出路径
python3 scripts/build_dashboard.py --root ~/finance --out ~/finance/finance_dashboard.html
```

---

## 4. 规则配置继承（`extends`）

为了在 `bill-doctor` 升级通用消费大类与词库后无需手动复制合并，`config/rules.json` 支持类似 `tsconfig.json` 的 **`"extends"`** 继承机制：

```json
{
  "extends": "base",
  "owner": {
    "name": "张三",
    "debit_card_last4": "1234",
    "debit_card_label": "招行储蓄卡(1234)"
  },
  "primary_income": {
    "company_keywords": ["示例科技"],
    "summary_keywords": ["代发工资", "代发款项"],
    "cat2_label": "主业工资/奖金"
  },
  "sunk_cost_people": [],
  "family_transfer_people": [],
  "manual_overrides": [],
  "consumption_rules": [
    {
      "cat1": "餐饮与生鲜",
      "keywords": ["楼下常去的小店"]
    }
  ]
}
```

### 合并规则说明
* `"extends": "base"` 会自动定位 `bill-doctor/config/rules.base.json`（也支持填写相对路径或绝对路径）。
* **个人隐私段完全覆写**：`owner`、`primary_income`、`sunk_cost_people`、`family_transfer_people`、`other_income_counterparties`、`gift_allowance_keywords`、`suspect_merchant_keywords`、`manual_overrides` 完全以个人 `rules.json` 为准，绝不会混入基座示例数据。
* **通用词库与消费大类自动并集**：`cmb_known_summaries`、`investment_keywords`、`debt_repay_keywords` 及 `consumption_rules` 中同名的 `cat1` 大类会自动做保序去重并集，个人只需追加独有商户词即可随基座自动升级。

---

## 5. 代码与个人数据物理分离（独立目录软链接用法）

如果希望把个人账本和诊断报告存在独立私有目录（如 `~/finance`），方便长期 `git pull` 升级或在贡献代码时彻底避免误提交隐私：

```bash
mkdir -p ~/finance/.agents
cd ~/finance
ln -s ~/bill-doctor/scripts ./scripts
ln -s ~/bill-doctor/.agents/skills ./.agents/skills
```

此后在 `~/finance` 中运行的所有命令会自动读取 `~/finance/config/rules.json` 与个人数据，个人隐私永不进入开源仓库。
