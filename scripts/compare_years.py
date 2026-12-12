#!/usr/bin/env python3
"""跨年个人财务对比汇总脚本。

读取多份已归档的年度合并明细账 CSV（兼容 13 列旧账本与 15 列新账本），
输出核心财务指标（含税费与政务、家庭自由现金流 FCF、结余转化率、双月均消费、
刚性结构比与投资分层）以及消费类目跨年迁移对比表。

用法示例：
  python3 scripts/compare_years.py \
    --csv "2025全年=合并财务明细账_2025.csv" \
    --csv "2026全年=合并财务明细账_2026.csv"
"""

import argparse
import csv
import json
import os
import sys
from collections import defaultdict
from decimal import Decimal

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from finance_pipeline.engine import (
    VALID_RECORD_TIERS,
    compute_one_off,
    get_one_off_threshold,
    load_rules,
    lookup_rule_meta,
)


def _load_fallback_rules(config_path=None):
    """加载用于回查 13 列旧账本的规则配置（优先指定路径 -> 当前目录 rules.json -> 仓库 rules.base.json）。"""
    candidates = []
    if config_path:
        candidates.append(config_path)
    candidates.append(os.path.join(os.getcwd(), 'config', 'rules.json'))
    repo_root = os.path.dirname(SCRIPT_DIR)
    candidates.append(os.path.join(repo_root, 'config', 'rules.base.json'))
    for p in candidates:
        if os.path.isfile(p):
            try:
                return load_rules(p)
            except ValueError:
                continue
    return {'consumption_rules': [], 'analysis': {'one_off_threshold': 3000}}


def _analyze_single_csv(label, path, rules=None):
    """汇总单份合并明细账（兼容 13 列与 15 列）的核心指标、刚性结构比、投资分层与消费类目分布。"""
    if rules is None:
        rules = _load_fallback_rules()
    threshold = get_one_off_threshold(rules)

    with open(path, 'r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        has_tier_col = '刚性层级' in fieldnames
        has_one_off_col = '一次性大件' in fieldnames
        rows = list(reader)

    by_scope = defaultdict(Decimal)
    cons_by_cat = defaultdict(Decimal)
    cons_by_tier = defaultdict(Decimal)
    inv_by_cat2 = defaultdict(Decimal)
    months = set()
    one_off_cons = Decimal('0')
    uncovered_cc_count = 0
    uncovered_cc_amount = Decimal('0')

    for r in rows:
        net = Decimal(r['净影响(元)'].strip())
        amount = Decimal(r['金额(元)'].strip())
        scope = r['归属口径'].strip()
        cat1 = r['一级分类'].strip()
        cat2 = r['二级分类'].strip()
        direction = r['收支方向'].strip()
        by_scope[scope] += net
        months.add(r['月份'].strip())

        if scope == '真实消费':
            cons_by_cat[cat1] += -net
            if cat2 == '他行信用卡还款(明细未导入)':
                uncovered_cc_count += 1
                uncovered_cc_amount += -net

            tier = r.get('刚性层级', '').strip() if has_tier_col else ''
            one_off = r.get('一次性大件', '').strip() if has_one_off_col else ''
            if not tier or not one_off:
                looked_tier, looked_rec = lookup_rule_meta(rules, cat1, cat2)
                if not tier:
                    tier = looked_tier
                if not one_off:
                    one_off = compute_one_off(scope, direction, amount, cat1, cat2, looked_rec, threshold)

            cons_by_tier[tier if tier in VALID_RECORD_TIERS else '未分层'] += -net
            if one_off == '是':
                one_off_cons += -net
        elif scope == '投资理财变动':
            inv_by_cat2[cat2] += -net

    income = by_scope['主业收入']
    other_in = by_scope['其他收入']
    total_rev = income + other_in
    loan_in = by_scope['融资借贷']
    debt_out = -by_scope['债务偿还']
    cons_out = -by_scope['真实消费']
    sunk_out = -by_scope['沉没成本(亲友转出)']
    tax_out = -by_scope['税费与政务']
    fam_net = by_scope['亲友互转']
    inv_net_in = -by_scope['投资理财变动']

    surplus_before_sunk = total_rev - debt_out - cons_out - tax_out
    fcf = surplus_before_sunk - sunk_out
    month_cnt = max(len(months), 1)
    recurring_cons = cons_out - one_off_cons

    return {
        'label': label,
        'file': path,
        'row_count': len(rows),
        'month_count': len(months),
        'date_min': min((r['记账日期'] for r in rows), default=''),
        'date_max': max((r['记账日期'] for r in rows), default=''),
        'primary_income': income,
        'other_income': other_in,
        'total_revenue': total_rev,
        'loan_in': loan_in,
        'debt_out': debt_out,
        'cons_out': cons_out,
        'one_off_cons': one_off_cons,
        'cons_monthly_avg': cons_out / month_cnt,
        'cons_monthly_recurring': recurring_cons / month_cnt,
        'sunk_out': sunk_out,
        'tax_out': tax_out,
        'fam_net': fam_net,
        'inv_net_in': inv_net_in,
        'inv_by_cat2': dict(inv_by_cat2),
        'surplus_before_sunk': surplus_before_sunk,
        'surplus_after_sunk': fcf,
        'household_fcf': fcf,
        'saving_rate_before_sunk': (surplus_before_sunk / total_rev * 100) if total_rev else Decimal('0'),
        'saving_rate_after_sunk': (fcf / total_rev * 100) if total_rev else Decimal('0'),
        'debt_to_income_pct': (debt_out / total_rev * 100) if total_rev else Decimal('0'),
        'investment_conversion_pct': (inv_net_in / fcf * 100) if fcf > 0 else None,
        'cons_by_cat': cons_by_cat,
        'cons_by_tier': {t: cons_by_tier[t] for t in VALID_RECORD_TIERS},
        'uncovered_cc_count': uncovered_cc_count,
        'uncovered_cc_amount': uncovered_cc_amount,
    }


def _print_markdown_tables(periods):
    """在终端打印可直接贴入跨年对比报告的 Markdown 对比表。"""
    headers = ['核心维度'] + [p['label'] for p in periods]
    print("\n### 1. 核心财务指标跨年对比（Markdown）\n")
    print('| ' + ' | '.join(headers) + ' |')
    print('| :--- |' + ' ---: |' * len(periods))

    def _fmt_conv(p):
        if p['investment_conversion_pct'] is None:
            return '无结余'
        return f"{p['investment_conversion_pct']:.1f}%"

    metrics = [
        ('覆盖区间', lambda p: f"{p['date_min']} ~ {p['date_max']} ({p['month_count']}个月)"),
        ('主业收入（元）', lambda p: f"{p['primary_income']:,.2f}"),
        ('其他收入（元）', lambda p: f"{p['other_income']:,.2f}"),
        ('总创收（元）', lambda p: f"{p['total_revenue']:,.2f}"),
        ('新增融资借贷（元）', lambda p: f"{p['loan_in']:,.2f}"),
        ('刚性债务偿还（元）', lambda p: f"{p['debt_out']:,.2f}（占比 {p['debt_to_income_pct']:.1f}%）"),
        ('真实生活消费（元）', lambda p: f"{p['cons_out']:,.2f}（全口径月均 {p['cons_monthly_avg']:,.0f} / 日常月均 {p['cons_monthly_recurring']:,.0f}）"),
        ('其中：一次性大件（元）', lambda p: f"{p['one_off_cons']:,.2f}"),
        ('固定沉没成本（元）', lambda p: f"{p['sunk_out']:,.2f}"),
        ('税费与政务（元）', lambda p: f"{p['tax_out']:,.2f}"),
        ('亲友互转净额（元）', lambda p: f"{p['fam_net']:+,.2f}"),
        ('扣沉没前结余 / 储蓄率', lambda p: f"{p['surplus_before_sunk']:+,.2f}（{p['saving_rate_before_sunk']:.1f}%）"),
        ('家庭自由现金流 FCF / 储蓄率', lambda p: f"{p['household_fcf']:+,.2f}（{p['saving_rate_after_sunk']:.1f}%）"),
        ('投资理财净投入（元）', lambda p: f"{p['inv_net_in']:+,.2f}（结余转化率 {_fmt_conv(p)}）"),
    ]
    for name, fn in metrics:
        print('| ' + ' | '.join([f"**{name}**"] + [fn(p) for p in periods]) + ' |')

    print("\n### 2. 消费刚性结构比（Markdown）\n")
    print('| 刚性层级 | ' + ' | '.join(p['label'] for p in periods) + ' |')
    print('| :--- |' + ' ---: |' * len(periods))
    for tier in VALID_RECORD_TIERS:
        vals = []
        for p in periods:
            amt = p['cons_by_tier'].get(tier, Decimal('0'))
            pct = (amt / p['cons_out'] * 100) if p['cons_out'] else Decimal('0')
            vals.append(f"{amt:,.2f}（{pct:.1f}%）")
        print(f"| **{tier}** | " + ' | '.join(vals) + ' |')

    all_inv_cats = sorted(set().union(*(p['inv_by_cat2'].keys() for p in periods)))
    if all_inv_cats:
        print("\n### 3. 投资理财净投入分层（Markdown）\n")
        print('| 投资类型 | ' + ' | '.join(p['label'] for p in periods) + ' |')
        print('| :--- |' + ' ---: |' * len(periods))
        for ic in all_inv_cats:
            vals = [f"{p['inv_by_cat2'].get(ic, Decimal('0')):+,.2f}" for p in periods]
            print(f"| **{ic}** | " + ' | '.join(vals) + ' |')

    all_cats = sorted(
        set().union(*(p['cons_by_cat'].keys() for p in periods)),
        key=lambda k: -sum(p['cons_by_cat'][k] for p in periods),
    )
    print("\n### 4. 真实生活消费结构跨年对比（Markdown）\n")
    print('| 消费类目 | ' + ' | '.join(p['label'] for p in periods) + ' |')
    print('| :--- |' + ' ---: |' * len(periods))
    for cat in all_cats:
        vals = [f"{p['cons_by_cat'][cat]:,.2f}" for p in periods]
        print(f"| **{cat}** | " + ' | '.join(vals) + ' |')
    totals = [f"**{p['cons_out']:,.2f}**" for p in periods]
    print("| **真实消费合计** | " + ' | '.join(totals) + ' |')

    for p in periods:
        if p['uncovered_cc_count'] > 0:
            print(f"\n[告警] {p['label']} 存在 {p['uncovered_cc_count']} 笔未导入账单明细的信用还款（合计 {p['uncovered_cc_amount']:,.2f} 元），建议补导对应账单。")


def main():
    """解析多期 CSV 参数并输出跨年对比表及可选 JSON。"""
    parser = argparse.ArgumentParser(description='跨年个人财务对比汇总脚本')
    parser.add_argument('--csv', action='append', required=True,
                        help='格式为 "标签=CSV路径"，可传入 2 个及以上，如 --csv "2025全年=合并财务明细账_2025.csv"')
    parser.add_argument('--config', default=None, help='可选：规则配置文件路径（用于回查 13 列旧账本）')
    parser.add_argument('--out-json', default=None, help='可选：导出结构化对比 JSON 路径')
    args = parser.parse_args()

    rules = _load_fallback_rules(args.config)
    periods = []
    for item in args.csv:
        if '=' not in item:
            raise ValueError(f"--csv 参数必须为 '标签=路径' 格式: {item}")
        label, path = item.split('=', 1)
        periods.append(_analyze_single_csv(label.strip(), path.strip(), rules=rules))

    _print_markdown_tables(periods)

    if args.out_json:
        def _serialize(obj):
            if isinstance(obj, Decimal):
                return str(obj)
            if isinstance(obj, defaultdict):
                return dict(obj)
            raise TypeError(type(obj))

        with open(args.out_json, 'w', encoding='utf-8') as f:
            json.dump(periods, f, ensure_ascii=False, indent=2, default=_serialize)
        print(f"\n已导出对比 JSON: {args.out_json}")


if __name__ == '__main__':
    main()
