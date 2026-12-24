#!/usr/bin/env python3
"""Bill Doctor（账单医生）四账合一财务分析 CLI 入口（支持单年全量与季度/半年幂等增量合并）。

用法示例（单年全量）：
  python3 scripts/run_analysis.py \
    --bill-dir "账单流水-2025年账单" \
    --cc-dir "账单流水-2025年账单" \
    --start-date 2025-01-01 \
    --end-date 2025-12-31 \
    --out-csv "合并财务明细账_2025.csv"

用法示例（季度/半年度追加到当年明细账，自动覆盖重叠日期区间实现幂等合并）：
  python3 scripts/run_analysis.py \
    --bill-dir "账单流水-2026Q2" \
    --start-date 2026-04-01 \
    --end-date 2026-06-30 \
    --out-csv "合并财务明细账_2026.csv" \
    --merge-existing
"""

import argparse
import csv
import glob
import json
import os
import re
import sys
from decimal import Decimal

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from finance_pipeline.parsers import (
    parse_alipay_csv,
    parse_bank_debit_pdf,
    parse_cc_pdf,
    parse_wechat_xlsx,
)
from finance_pipeline.engine import (
    export_csv,
    load_rules,
    merge_four_way,
    summarize,
)
from finance_pipeline.recurring import (
    build_finance_summary,
    compute_90d_cashflow_guard,
)


def _default_config_path():
    """优先使用当前工作目录下的 config/rules.json（兼容软链接模式），否则回退到脚本上级目录。"""
    cwd_cfg = os.path.join(os.getcwd(), 'config', 'rules.json')
    if os.path.exists(cwd_cfg):
        return cwd_cfg
    return os.path.join(os.path.dirname(SCRIPT_DIR), 'config', 'rules.json')


def _find_single_file(directory, patterns, label):
    """在指定目录中按通配模式查找唯一原始账单文件。"""
    matches = []
    for pat in patterns:
        matches.extend(glob.glob(os.path.join(directory, pat)))
    matches = sorted(set(matches))
    if not matches:
        return None
    if len(matches) > 1:
        print(f"[警告] {label} 匹配到多个文件，默认使用第一个: {matches}", file=sys.stderr)
    return matches[0]


def _collect_debit_pdfs(directory):
    """扫描目录内所有非信用卡的银行借记卡流水 PDF（支持多银行/多张储蓄卡）。"""
    pdfs = sorted(glob.glob(os.path.join(directory, '*.pdf')))
    return [p for p in pdfs if not re.search(r'信用卡账单\.pdf$', os.path.basename(p))]


def _collect_cc_pdfs(cc_dirs):
    """从多个目录收集招行信用卡账单 PDF，并按账单年月(YYYY-MM)去重。"""
    by_ym = {}
    for d in cc_dirs:
        if not os.path.isdir(d):
            print(f"[警告] 信用卡目录不存在，跳过: {d}", file=sys.stderr)
            continue
        for path in sorted(glob.glob(os.path.join(d, '*信用卡账单.pdf'))):
            m = re.search(r'(\d{4})年(\d{1,2})月信用卡账单\.pdf', os.path.basename(path))
            if not m:
                continue
            ym = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
            if ym not in by_ym:
                by_ym[ym] = path
    return [by_ym[k] for k in sorted(by_ym.keys())]


def _load_existing_csv(path):
    """读取已存在的 13 列或 15 列年度合并明细账 CSV，用于季度/半年增量合并。"""
    rows = []
    with open(path, 'r', encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            rows.append({
                'date': r['记账日期'].strip(),
                'month': r['月份'].strip(),
                'source': r['账单来源'].strip(),
                'scope': r['归属口径'].strip(),
                'cat1': r['一级分类'].strip(),
                'cat2': r['二级分类'].strip(),
                'direction': r['收支方向'].strip(),
                'amount': Decimal(r['金额(元)'].strip()),
                'net': Decimal(r['净影响(元)'].strip()),
                'method': r['支付/收款渠道'].strip(),
                'counterparty': r['交易对方'].strip(),
                'item': r['商品/摘要'].strip(),
                'remark': r['备注'].strip(),
                'tier': r.get('刚性层级', '').strip(),
                'one_off': r.get('一次性大件', '否').strip() or '否',
            })
    return rows


def _merge_with_existing(existing_rows, new_rows, start_date, end_date):
    """按日期区间幂等合并：保留原账本在 [start_date, end_date] 之外的记录，并合入本期新记录。"""
    kept = []
    replaced_cnt = 0
    for r in existing_rows:
        in_new_window = True
        if start_date and r['date'] < start_date:
            in_new_window = False
        if end_date and r['date'] > end_date:
            in_new_window = False
        if in_new_window:
            replaced_cnt += 1
        else:
            kept.append(r)
    merged = kept + new_rows
    merged.sort(key=lambda x: (x['date'], x['source']), reverse=True)
    return merged, len(kept), replaced_cnt


def _print_console_report(summary, merge_info=None):
    """在终端打印精炼的校验结果与核心财务摘要。"""
    p = summary['period']
    recon = summary['reconciliation']
    alerts = summary['quality_alerts']
    cc = summary['cc_stats']

    print("=" * 72)
    print(f"四账合一执行完成 | 覆盖区间: {p['start_date']} ~ {p['end_date']} | 账本总明细: {p['total_rows']} 条")
    if merge_info:
        print(f"增量合并模式: 保留原账本 {merge_info['kept']} 条 | 替换重叠区间 {merge_info['replaced']} 条 | "
              f"本次新入账 {merge_info['added']} 条")
    print(f"借记卡勾稽汇总: 共 {recon['total_records']} 笔 | 误差 {recon['mismatch_count']} 笔 | "
          f"期初 {recon['opening_balance']} -> 期末 {recon['closing_balance']}")
    for acc in recon.get('accounts', []):
        print(f"  - [{acc.get('bank', '银行')}] {acc['file']} | {acc['total_records']} 笔 | "
              f"误差 {acc['mismatch_count']} 笔 | 期初 {acc['opening_balance']} -> 期末 {acc['closing_balance']}")
    print(f"信用卡直刷补齐: {cc['direct_count']} 笔 (净额 {cc['direct_net_expense']}) | "
          f"银行与微/支去重剔除: {cc['cmb_deduped_with_ap_wx']} 笔")
    print("=" * 72)

    if alerts['unknown_cmb_summaries_count'] > 0:
        print(f"\n[告警] 发现 {alerts['unknown_cmb_summaries_count']} 笔未知招行摘要，建议补充到 config/rules.json:")
        for u in alerts['unknown_cmb_summaries_sample'][:10]:
            print(f"  {u['date']} | {u['amount']:>10s} | {u['raw_rest']}")

    if alerts.get('uncovered_credit_repayments_count', 0) > 0:
        items = alerts['uncovered_credit_repayments']
        total_uncov = sum(Decimal(x['amount']) for x in items)
        sources = sorted({x['credit_source'] for x in items})
        print(f"\n[告警] 发现 {len(items)} 笔未导入账单明细的信用还款（合计 {total_uncov:,.2f} 元，涉及: {', '.join(sources)}），已按消费计入以防漏记，建议补导对应账单:")
        for u in items[:10]:
            print(f"  {u['date']} | {u['amount']:>10s} | {u['credit_source']} | {u['counterparty']}")

    if alerts['large_other_consumption_count'] > 0:
        print(f"\n[告警] 发现 {alerts['large_other_consumption_count']} 笔 >=300 元的「其他日常消费」，建议核查归类:")
        for u in alerts['large_other_consumption'][:12]:
            print(f"  {u['date']} | {u['amount']:>9s} | {u['source']:10s} | {u['counterparty']} | {u['item']}")

    print("\n--- 归属口径全景 ---")
    for scope, d in sorted(summary['overview_by_scope'].items(), key=lambda x: -abs(Decimal(x[1]['net']))):
        print(f"  {scope:16s} | 笔数={d['count']:4d} | 流入={Decimal(d['in']):11,.2f} | "
              f"流出={Decimal(d['out']):11,.2f} | 净额={Decimal(d['net']):11,.2f}")

    print("\n--- 真实消费分类拆解 ---")
    cons = summary['consumption_by_category']
    for item in cons['items']:
        print(f"  {item['cat1']:12s} | 笔数={item['count']:4d} | 净额={Decimal(item['net_expense']):10,.2f} ({item['ratio_pct']:>5s}%)")
    print(f"  {'合计':12s} | 净额={Decimal(cons['total_net_expense']):10,.2f} (100.0%)")

    print("\n--- 按月追踪 (主业收入 / 刚性月供 / 真实消费 / 沉没成本净出) ---")
    for m in summary['monthly_tracking']:
        print(f"  {m['month']} | 收入={Decimal(m['primary_income']):10,.2f} | "
              f"月供={Decimal(m['debt_repay']):9,.2f} | 消费={Decimal(m['real_consumption']):9,.2f} | "
              f"沉没={Decimal(m['sunk_cost_net_out']):10,.2f}")


def _print_cashflow_guard(finance_summary, guard, out_finance_summary):
    """在终端打印周期账单基线与未来 90 天防断流 4 行精炼提示。"""
    base = finance_summary['burn_baseline']
    print(f"\n--- 周期固定账单与未来 90 天防断流 ({guard['start_month']} ~ {guard['end_month']}) ---")
    print(f"  机器可读摘要: {out_finance_summary} | 识别周期账单 {len(finance_summary['recurring_bills'])} 项")
    print(f"  刚性基线(防重): 日常浮动刚需 ¥{base['monthly_floating_rigid_burn']:,.2f}/月 + "
          f"周期刚需月化 ¥{base['monthly_recurring_rigid_burn']:,.2f}/月 | "
          f"可暂停订阅 ¥{base['monthly_cancellable_subscriptions']:,.2f}/月")
    if guard['status'] == 'missing_cash':
        print("  1. 90天余额谷底: 填入可用现金（--current-cash <金额>）即可开启 90 天防断流测算")
    else:
        flag = " [红灯警告: 低于1个月刚性支出]" if guard['red_alert'] else " [安全]"
        print(f"  1. 90天余额谷底: ¥{guard['min_balance']:,.2f}（{guard['min_balance_month']}）{flag}")
    if guard['upcoming_major_bills']:
        items_str = '；'.join(
            f"{b['month']} {b['name']} ¥{b['amount']:,.2f}" for b in guard['upcoming_major_bills'][:6]
        )
        print(f"  2. 90天到期大额周期账单: {items_str}")
    else:
        print("  2. 90天到期大额周期账单: 暂无识别到的大额固定周期账单")
    if guard['cancellable_subscriptions']:
        subs_str = '、'.join(s['name'] for s in guard['cancellable_subscriptions'][:6])
        print(f"  3. 可暂停订阅清单: 全部停掉每月可省 ¥{guard['cancellable_monthly_saving']:,.2f}（{subs_str}）")
    else:
        print("  3. 可暂停订阅清单: 暂无识别到的可暂停周期订阅")
    print(f"  4. 口径声明: {guard['formula_note']}")


def main():
    """解析命令行参数并串联多源解析、四账合并、增量合入、CSV 导出与统计汇总。"""
    parser = argparse.ArgumentParser(description='Bill Doctor（账单医生）四账合一财务分析 CLI')
    parser.add_argument('--bill-dir', required=True, help='本期原始账单目录（含招行借记卡 PDF、支付宝 CSV、微信 XLSX）')
    parser.add_argument('--cc-dir', action='append', default=[], help='信用卡账单目录（可多次传入以合并跨月/跨年账单）')
    parser.add_argument('--config', default=_default_config_path(),
                        help='分类规则配置文件路径（默认读取当前目录 config/rules.json）')
    parser.add_argument('--start-date', default=None, help='本期账单起始日期 YYYY-MM-DD（闭区间）')
    parser.add_argument('--end-date', default=None, help='本期账单截止日期 YYYY-MM-DD（闭区间）')
    parser.add_argument('--out-csv', required=True, help='目标年度合并明细账 CSV 路径（如 合并财务明细账_2026.csv）')
    parser.add_argument('--merge-existing', action='store_true',
                        help='若目标 CSV 已存在，则保留其区间外记录并与本期新记录幂等合并（适用于季度/半年追加）')
    parser.add_argument('--out-summary', default=None, help='输出结构化汇总统计 JSON 路径（可选）')
    parser.add_argument('--out-finance-summary', default=None,
                        help='输出机器可读 finance_summary.json 路径（默认写至 --out-csv 同目录 finance_summary.json）')
    parser.add_argument('--current-cash', type=float, default=None,
                        help='当前可用高流动性现金（元），可选；传入后启用未来 90 天防断流测算')
    args = parser.parse_args()

    if not os.path.isdir(args.bill_dir):
        parser.error(f"账单目录不存在: {args.bill_dir}（请检查路径或目录名是否正确）")

    rules = load_rules(args.config)

    debit_pdfs = _collect_debit_pdfs(args.bill_dir)
    alipay_path = _find_single_file(args.bill_dir, ['*支付宝*.csv'], '支付宝交易明细 CSV')
    wechat_path = _find_single_file(args.bill_dir, ['*微信*.xlsx'], '微信支付账单 XLSX')

    cc_dirs = args.cc_dir if args.cc_dir else [args.bill_dir]
    cc_files = _collect_cc_pdfs(cc_dirs)

    print(f"读取配置: {args.config}")
    print(f"  银行借记卡: 共 {len(debit_pdfs)} 份 {debit_pdfs if debit_pdfs else '未找到'}")
    print(f"  支付宝 CSV: {alipay_path or '未找到'}")
    print(f"  微信 XLSX : {wechat_path or '未找到'}")
    print(f"  信用卡 PDF: 共 {len(cc_files)} 份")

    cmb = []
    unknown_summaries = []
    account_recons = []
    for pdf_path in debit_pdfs:
        recs, unk, recon = parse_bank_debit_pdf(pdf_path, rules.get('cmb_known_summaries', []))
        cmb.extend(recs)
        unknown_summaries.extend(unk)
        account_recons.append(recon)

    if len(account_recons) == 1:
        cmb_recon = dict(account_recons[0])
        cmb_recon['accounts'] = account_recons
    else:
        total_open = sum((Decimal(a['opening_balance']) for a in account_recons), Decimal('0.00'))
        total_close = sum((Decimal(a['closing_balance']) for a in account_recons), Decimal('0.00'))
        all_mismatches = [m for a in account_recons for m in a.get('mismatches', [])]
        cmb_recon = {
            'file': ', '.join(a['file'] for a in account_recons) if account_recons else None,
            'total_records': sum(a['total_records'] for a in account_recons),
            'opening_balance': str(total_open),
            'closing_balance': str(total_close),
            'mismatch_count': sum(a['mismatch_count'] for a in account_recons),
            'mismatches': all_mismatches[:20],
            'accounts': account_recons,
        }

    alipay = parse_alipay_csv(alipay_path) if alipay_path else []
    wechat = parse_wechat_xlsx(wechat_path) if wechat_path else []

    cc_all = []
    cc_stmt_months = []
    for f in cc_files:
        ym, recs = parse_cc_pdf(f)
        cc_stmt_months.append(ym)
        cc_all.extend(recs)

    new_unified, cc_stats = merge_four_way(
        cmb=cmb, alipay=alipay, wechat=wechat, cc_all=cc_all,
        rules=rules, start_date=args.start_date, end_date=args.end_date
    )
    cc_stats['statement_months_loaded'] = cc_stmt_months

    merge_info = None
    final_unified = new_unified
    if args.merge_existing and os.path.exists(args.out_csv):
        existing_rows = _load_existing_csv(args.out_csv)
        final_unified, kept_cnt, replaced_cnt = _merge_with_existing(
            existing_rows, new_unified, args.start_date, args.end_date
        )
        merge_info = {'kept': kept_cnt, 'replaced': replaced_cnt, 'added': len(new_unified)}

    export_csv(final_unified, args.out_csv)

    effective_start = min((r['date'] for r in final_unified), default=args.start_date)
    effective_end = max((r['date'] for r in final_unified), default=args.end_date)
    summary = summarize(final_unified, cmb_recon, unknown_summaries, cc_stats, effective_start, effective_end)
    if merge_info:
        summary['merge_info'] = merge_info

    if args.out_summary:
        with open(args.out_summary, 'w', encoding='utf-8') as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

    out_finance_summary = args.out_finance_summary or os.path.join(
        os.path.dirname(os.path.abspath(args.out_csv)), 'finance_summary.json'
    )
    finance_summary = build_finance_summary(
        final_unified,
        cmb_recon=cmb_recon,
        start_date=effective_start,
        end_date=effective_end,
        settled_recurring=rules.get('settled_recurring'),
    )
    should_write_summary = True
    # 默认输出路径下执行 period.end 单调保护，防止补跑历史年份时静默覆盖最新年度摘要
    if (not args.out_finance_summary) and os.path.isfile(out_finance_summary) and effective_end:
        try:
            with open(out_finance_summary, 'r', encoding='utf-8') as f:
                existing_fs = json.load(f)
            existing_end = str((existing_fs.get('period') or {}).get('end') or '').strip()
            if existing_end and existing_end > effective_end:
                should_write_summary = False
                print(
                    f"⚠ 保留现有 {out_finance_summary}（区间截止 {existing_end} 新于本次 {effective_end}）；"
                    "如需强制写入请显式指定 --out-finance-summary"
                )
        except (OSError, json.JSONDecodeError, AttributeError):
            pass

    if should_write_summary:
        with open(out_finance_summary, 'w', encoding='utf-8') as f:
            json.dump(finance_summary, f, ensure_ascii=False, indent=2)

    guard = compute_90d_cashflow_guard(finance_summary, current_cash=args.current_cash)

    _print_console_report(summary, merge_info=merge_info)
    _print_cashflow_guard(
        finance_summary, guard,
        out_finance_summary if should_write_summary else f"{out_finance_summary}（未覆盖，保留更新区间）"
    )


if __name__ == '__main__':
    main()
