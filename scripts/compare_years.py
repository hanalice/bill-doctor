#!/usr/bin/env python3
"""跨年个人财务对比汇总脚本。

读取多份已归档的年度合并明细账 CSV（支持任意年份数量），输出核心财务指标、
储蓄率与消费类目跨年迁移对比表，用于原地更新 `年度财务健康度与跨年对比报告.md`。

用法示例：
  python3 scripts/compare_years.py \
    --csv "2025全年=合并财务明细账_2025.csv" \
    --csv "2026全年=合并财务明细账_2026.csv"
"""

import argparse
import csv
import json
from collections import defaultdict
from decimal import Decimal


def _analyze_single_csv(label, path):
    """汇总单份标准 13 列合并明细账的核心指标与消费类目分布。"""
    with open(path, 'r', encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))

    by_scope = defaultdict(Decimal)
    cons_by_cat = defaultdict(Decimal)
    months = set()

    for r in rows:
        net = Decimal(r['净影响(元)'].strip())
        scope = r['归属口径'].strip()
        by_scope[scope] += net
        months.add(r['月份'].strip())
        if scope == '真实消费':
            cons_by_cat[r['一级分类'].strip()] += -net

    income = by_scope['主业收入']
    loan_in = by_scope['融资借贷']
    debt_out = -by_scope['债务偿还']
    cons_out = -by_scope['真实消费']
    sunk_out = -by_scope['沉没成本(亲友转出)']
    fam_net = by_scope['亲友互转']
    inv_net_in = -by_scope['投资理财变动']
    other_in = by_scope['其他收入']

    surplus_before_sunk = income - debt_out - cons_out
    surplus_after_sunk = surplus_before_sunk - sunk_out
    month_cnt = max(len(months), 1)

    return {
        'label': label,
        'file': path,
        'row_count': len(rows),
        'month_count': len(months),
        'date_min': min((r['记账日期'] for r in rows), default=''),
        'date_max': max((r['记账日期'] for r in rows), default=''),
        'primary_income': income,
        'other_income': other_in,
        'loan_in': loan_in,
        'debt_out': debt_out,
        'cons_out': cons_out,
        'cons_monthly_avg': cons_out / month_cnt,
        'sunk_out': sunk_out,
        'fam_net': fam_net,
        'inv_net_in': inv_net_in,
        'surplus_before_sunk': surplus_before_sunk,
        'surplus_after_sunk': surplus_after_sunk,
        'saving_rate_before_sunk': (surplus_before_sunk / income * 100) if income else Decimal('0'),
        'saving_rate_after_sunk': (surplus_after_sunk / income * 100) if income else Decimal('0'),
        'cons_by_cat': cons_by_cat,
    }


def _print_markdown_tables(periods):
    """在终端打印可直接贴入跨年对比报告的 Markdown 对比表。"""
    headers = ['核心维度'] + [p['label'] for p in periods]
    print("\n### 1. 核心财务指标跨年对比（Markdown）\n")
    print('| ' + ' | '.join(headers) + ' |')
    print('| :--- |' + ' ---: |' * len(periods))

    metrics = [
        ('覆盖区间', lambda p: f"{p['date_min']} ~ {p['date_max']} ({p['month_count']}个月)"),
        ('主业收入（元）', lambda p: f"{p['primary_income']:,.2f}"),
        ('新增融资借贷（元）', lambda p: f"{p['loan_in']:,.2f}"),
        ('刚性债务偿还（元）', lambda p: f"{p['debt_out']:,.2f}"),
        ('真实生活消费（元）', lambda p: f"{p['cons_out']:,.2f}（月均 {p['cons_monthly_avg']:,.0f}）"),
        ('沉没成本净出（元）', lambda p: f"{p['sunk_out']:,.2f}"),
        ('亲友互转净额（元）', lambda p: f"{p['fam_net']:+,.2f}"),
        ('扣沉没前盈余 / 储蓄率', lambda p: f"{p['surplus_before_sunk']:+,.2f}（{p['saving_rate_before_sunk']:.1f}%）"),
        ('扣沉没后盈余 / 储蓄率', lambda p: f"{p['surplus_after_sunk']:+,.2f}（{p['saving_rate_after_sunk']:.1f}%）"),
        ('投资理财净投入（元）', lambda p: f"{p['inv_net_in']:+,.2f}"),
    ]
    for name, fn in metrics:
        print('| ' + ' | '.join([f"**{name}**"] + [fn(p) for p in periods]) + ' |')

    all_cats = sorted(
        set().union(*(p['cons_by_cat'].keys() for p in periods)),
        key=lambda k: -sum(p['cons_by_cat'][k] for p in periods),
    )
    print("\n### 2. 真实生活消费结构跨年对比（Markdown）\n")
    print('| 消费类目 | ' + ' | '.join(p['label'] for p in periods) + ' |')
    print('| :--- |' + ' ---: |' * len(periods))
    for cat in all_cats:
        vals = [f"{p['cons_by_cat'][cat]:,.2f}" for p in periods]
        print(f"| **{cat}** | " + ' | '.join(vals) + ' |')
    totals = [f"**{p['cons_out']:,.2f}**" for p in periods]
    print("| **真实消费合计** | " + ' | '.join(totals) + ' |')


def main():
    """解析多期 CSV 参数并输出跨年对比表及可选 JSON。"""
    parser = argparse.ArgumentParser(description='跨年个人财务对比汇总脚本')
    parser.add_argument('--csv', action='append', required=True,
                        help='格式为 "标签=CSV路径"，可传入 2 个及以上，如 --csv "2025全年=合并财务明细账_2025.csv"')
    parser.add_argument('--out-json', default=None, help='可选：导出结构化对比 JSON 路径')
    args = parser.parse_args()

    periods = []
    for item in args.csv:
        if '=' not in item:
            raise ValueError(f"--csv 参数必须为 '标签=路径' 格式: {item}")
        label, path = item.split('=', 1)
        periods.append(_analyze_single_csv(label.strip(), path.strip()))

    _print_markdown_tables(periods)

    if args.out_json:
        def _serialize(obj):
            if isinstance(obj, Decimal):
                return str(obj)
            if isinstance(obj, defaultdict):
                return {k: str(v) for k, v in obj.items()}
            raise TypeError(type(obj))
        with open(args.out_json, 'w', encoding='utf-8') as f:
            json.dump(periods, f, ensure_ascii=False, indent=2, default=_serialize)


if __name__ == '__main__':
    main()
