---
name: personal-finance-analysis
description: >-
  个人单年度四账合一入账与逐月/分季度复盘工作流（招商银行借记卡 PDF + 招行信用卡月度 PDF + 支付宝 CSV + 微信 XLSX）。
  当用户拉取了新的年度、半年度或季度个人账单，需要清洗去重并写入/追加到当年的合并财务明细账 CSV 与单年诊断报告时使用。
---

# 个人单年度四账合一入账与复盘 SOP（Bill Doctor）

本 Skill 专职**单年度内部的数据入账、去重清洗与逐月/分季度复盘**；跨年度横向对比与长期健康度评估请调用独立 Skill `personal-finance-yoy-review`。

## 零、首次使用 / 零命令行冷启动（面向普通用户与 WorkBuddy / 豆包工作）

开始分析前，先静默检查运行环境与个人配置；只要缺任何一项，由 AI 主动替用户完成，**不要要求普通用户手敲 `venv`/`pip` 或手写 JSON**：

1. **Python 与依赖自检（兼容 macOS / Linux / Windows）**：
   - 优先检测工作区 `.venv/bin/python`（macOS/Linux）或 `.venv\Scripts\python.exe`（Windows），其次检测系统 `python3` / `python`。
   - 检查是否已安装唯一依赖 `pypdf`（`python -c "import pypdf"`）。若缺失，自动创建 `.venv` 并安装依赖（优先使用国内镜像 `pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple`，失败则回退默认源）。
   - 若本机完全未安装 Python：先征得用户同意，尝试通过系统包管理器一键安装（Windows 优先 `winget install -e --id Python.Python.3.12`；macOS 优先 `brew install python` 或 `xcode-select --install`）；若无法自动安装，再给出官网一步安装指引（Windows 提醒勾选 `Add python.exe to PATH`）并暂停等待用户装好后继续。
2. **对话式生成 `config/rules.json`（消灭手写 JSON）**：
   - 若工作区尚无 `config/rules.json`，**一次向用户提出不超过 4 个大白话问题**：
     1. 你的姓名，以及需要导入的储蓄卡银行与卡号后 4 位（支持招行/建行多卡，如 `招行 1234`）；
     2. 主业发薪公司简称或工资入账关键词（如 `某某科技`）；
     3. （可选）有没有长期固定转出/赡养对象姓名（如父母，计入沉没成本）或常有代付/周转的亲友姓名（计入亲友互转）？
   - 收到回复后，基于 `config/rules.example.json` 模板自动写入合法的 `config/rules.json`（保留 `"extends": "base"`，清空所有示例占位数据，切勿残留 `"张三"`、`"示例科技"`、`"示例过账对方"` 等样例词）。
3. **账单文件自动归位**：
   - 若用户直接把原始 PDF / CSV / XLSX 放进了工作区根目录或自定义文件夹，先核对文件归属年份，再协助移动或复制到 `账单流水-<YYYY>/`（或 `账单流水-<YYYY>Q<N>/`），确保受 `.gitignore` 的 `账单流水*/` 规则保护。
   - **Windows 路径兼容**：Windows 下 `/tmp/...` 不可用，执行 CLI 时 `--out-summary` 请使用系统临时目录（如 `%TEMP%\finance_summary_<YYYY>.json`），避免在工作区遗留未忽略的临时 JSON。
4. **首跑收尾必刷新看板**：
   - 单年分析与四项门禁全部通过后，顺手运行 `python scripts/build_dashboard.py` 刷新 `finance_dashboard.html`，并明确告诉用户「直接双击打开 `finance_dashboard.html` 即可查看交互式图表」。

## 一、文件粒度与命名铁律（一年一套，不碎片化）

1. **每年固定一套产物**：
   - 年度明细账：`合并财务明细账_<YYYY>.csv`（如 `合并财务明细账_2025.csv`）
   - 年度诊断报告：`个人财务状况诊断报告_<YYYY>.md`（如 `个人财务状况诊断报告_2025.md`）
2. **季度 / 半年度账单原地追加**：
   - 若拉取的是不足一年的账单（如 Q1、H1、Q3），**严禁新建碎片文件**。
   - 运行 CLI 时加上 `--merge-existing`，脚本会自动保留当年 CSV 中非本期区间的已有记录，并将本期记录幂等合并（自动覆盖重叠日期，杜绝重复），然后原地更新当年的 `个人财务状况诊断报告_<YYYY>.md`。
3. **隐私防护**：原始账单目录必须以 `账单流水` 开头（如 `账单流水-2026Q2/`），自动受 `.gitignore` 的 `账单流水*/` 规则保护。
4. **信用卡跨月边界**：信用卡账单日跨自然月，跑周期统计时可通过多个 `--cc-dir` 纳入相邻账单目录，由 `--start-date` / `--end-date` 精准截断。

## 二、执行四账合一分析 CLI

* **新一年首次入账 / 全年重跑**：
```bash
python3 scripts/run_analysis.py \
  --bill-dir "账单流水-2026Q1" \
  --cc-dir "账单流水-2026Q1" \
  --start-date 2026-01-01 \
  --end-date 2026-03-31 \
  --out-csv "合并财务明细账_2026.csv" \
  --out-summary "/tmp/finance_summary_2026.json"
```

* **同一年后续季度 / 半年追加（幂等合并到当年 CSV）**：
```bash
python3 scripts/run_analysis.py \
  --bill-dir "账单流水-2026Q2" \
  --cc-dir "账单流水-2026Q2" \
  --start-date 2026-04-01 \
  --end-date 2026-06-30 \
  --out-csv "合并财务明细账_2026.csv" \
  --merge-existing \
  --out-summary "/tmp/finance_summary_2026.json"
```

## 三、数据质量四项必检清单（Gate）

更新当年诊断报告前，必须逐项检查 CLI 输出：

1. **余额勾稽 0 误差**：确认 `reconciliation.mismatch_count == 0`（分币种独立校验）。
2. **未知招行摘要清零**：若 `unknown_cmb_summaries_count > 0`，核对后补充到 `config/rules.json` 的 `cmb_known_summaries` 并重跑。
3. **大额“其他日常消费”复核**：检查单笔 ≥ 300 元的未分类项，通过对话向用户确认归属后沉淀到 `config/rules.json` 或 `manual_overrides` 并重跑。
4. **防重与待核实项确认**：确认信用还款防重标记准确；疑似资金周转/大额经营码单独归类，不混入真实生活消费。

## 四、单年诊断报告 8 板块标准模板

原地更新 `个人财务状况诊断报告_<YYYY>.md`（聚焦本年度内部逐月与分季度对比，不放跨年对比）：

1. **一、核心财务结论（一页速览）**：3–4 条直击本质的年度/阶段性结论。
2. **二、年度四账合一资金全景表（去重口径）**：按归属口径列示笔数、流入、流出、净额、财务定性（`税费与政务` 单独列示；若存在 `他行信用卡还款(明细未导入)` 告警须在段首醒目提示）。
3. **三、沉没成本与亲友互转明细台账**：区分固定单向沉没成本与有进有出的双向亲友互转。
4. **四、真实生活消费结构拆解**：直接引用 `summary.json` 中 `core_metrics` 的确定性结果（不得自行重算），列示 12 大类累计净额与占比、刚性结构比（基础刚需 / 契约保障 / 弹性品质 / 未分层）、以及全口径月均与剔除一次性大件后的日常月均消费。
5. **五、按月资金流出与收支节奏追踪**：按月对比主业收入、刚性月供、真实消费、月供+消费、沉没成本净出及月度备注。
6. **六、Top 15–20 大额单笔真实消费明细**：剔除沉没成本、亲友互转、税费与政务、刚性债务与待核实项后的大额消费，并直接引用 CSV 第 15 列标注是否为「一次性大件」。
7. **七、投资理财与刚性债务台账**：分机构投资申赎净变动表 + 刚性贷款月供变化台账。
8. **八、年度分季度对比与现金流复盘**：本年度 Q1–Q4 分季度收支与盈余对比、逐月波动规律及本年度复盘建议（文末链接至 `年度财务健康度与跨年对比报告.md`）。
