#!/usr/bin/env python3
"""自动读取工作区全部年度合并明细账 CSV，生成完全离线的多年+单年交互式财务 Dashboard。

用法：
  python3 scripts/build_dashboard.py
  python3 scripts/build_dashboard.py --root . --out finance_dashboard.html

特性：
  - 自动扫描目标目录 `合并财务明细账_<YYYY>.csv`（4位年份，自动忽略旧滚动文件）
  - 新增任意新年度账本后重跑即可自动扩展多年趋势与单年钻取
  - 零外网 CDN 依赖、零个人硬编码（所有亲友图例、健康度评分与跑道测算器均由数据动态生成）
"""

import argparse
import csv
import glob
import json
import os
import re
import sys
from collections import defaultdict
from decimal import Decimal

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from finance_pipeline.engine import (
    NON_RECURRING_OTHER_INCOME_CAT2,
    VALID_RECORD_TIERS,
    compute_one_off,
    get_one_off_threshold,
    load_rules,
    lookup_rule_meta,
)
from finance_pipeline.recurring import (
    build_finance_summary,
    compute_90d_cashflow_guard,
)


def _load_fallback_rules(root_dir):
    """加载用于回查 13 列旧账本的规则配置（优先目录内 rules.json -> 仓库 rules.base.json）。"""
    candidates = [
        os.path.join(root_dir, 'config', 'rules.json'),
        os.path.join(os.path.dirname(SCRIPT_DIR), 'config', 'rules.base.json'),
    ]
    for p in candidates:
        if os.path.isfile(p):
            try:
                return load_rules(p)
            except ValueError:
                continue
    return {'consumption_rules': [], 'analysis': {'one_off_threshold': 3000}}


def _discover_yearly_csvs(root_dir):
    """按年份升序发现所有标准年度明细账（合并财务明细账_YYYY.csv）。"""
    found = []
    for path in sorted(glob.glob(os.path.join(root_dir, '合并财务明细账_*.csv'))):
        m = re.match(r'^合并财务明细账_(\d{4})\.csv$', os.path.basename(path))
        if m:
            found.append((m.group(1), path))
    return found


def _aggregate_year(year, path, rules=None):
    """聚合单年明细账（兼容 13 列与 15 列）的核心指标、消费类目、刚性结构、税费与逐月明细。"""
    if rules is None:
        rules = _load_fallback_rules(os.path.dirname(os.path.abspath(path)))
    threshold = get_one_off_threshold(rules)

    with open(path, 'r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        has_tier_col = '刚性层级' in fieldnames
        has_one_off_col = '一次性大件' in fieldnames
        rows = list(reader)

    by_scope = defaultdict(Decimal)
    cons_by_cat = defaultdict(Decimal)
    cons_by_cat2 = defaultdict(lambda: defaultdict(Decimal))
    cons_by_tier = defaultdict(Decimal)
    inv_by_cat2 = defaultdict(Decimal)
    asset_by_cat2 = defaultdict(Decimal)
    asset_out = Decimal('0')
    fam_by_person = defaultdict(lambda: {'in': Decimal('0'), 'out': Decimal('0'), 'net': Decimal('0')})
    monthly = defaultdict(lambda: {
        'income': Decimal('0'), 'debt': Decimal('0'), 'cons': Decimal('0'),
        'sunk': Decimal('0'), 'fam': Decimal('0'), 'tax': Decimal('0')
    })
    months = set()
    non_recurring_other_in = Decimal('0')
    one_off_cons = Decimal('0')
    uncovered_cc_count = 0
    uncovered_cc_amt = Decimal('0')

    for r in rows:
        net = Decimal(r['净影响(元)'].strip())
        amount = Decimal(r['金额(元)'].strip())
        scope = r['归属口径'].strip()
        cat1 = r['一级分类'].strip()
        cat2 = r['二级分类'].strip()
        direction = r['收支方向'].strip()
        m = r['月份'].strip()
        months.add(m)
        by_scope[scope] += net

        if scope == '主业收入':
            monthly[m]['income'] += net
        elif scope == '债务偿还':
            monthly[m]['debt'] += -net
        elif scope == '真实消费':
            cons_by_cat[cat1] += -net
            cons_by_cat2[cat1][cat2 or '其他'] += -net
            monthly[m]['cons'] += -net
            if cat2 == '他行信用卡还款(明细未导入)':
                uncovered_cc_count += 1
                uncovered_cc_amt += -net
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
        elif scope == '沉没成本(亲友转出)':
            monthly[m]['sunk'] += -net
        elif scope == '税费与政务':
            monthly[m]['tax'] += -net
        elif scope == '投资理财变动':
            inv_by_cat2[cat2] += -net
        elif '资产购置' in scope or '大额资本' in scope:
            asset_out += -net
            asset_by_cat2[cat2 or cat1 or scope] += -net
        elif scope == '亲友互转':
            monthly[m]['fam'] += net
            if net >= 0:
                fam_by_person[cat2]['in'] += net
            else:
                fam_by_person[cat2]['out'] += -net
            fam_by_person[cat2]['net'] += net
        elif scope == '其他收入' and (
            cat2 in NON_RECURRING_OTHER_INCOME_CAT2 or '生育津贴' in cat2 or '医保基金' in cat2 or '公积金' in cat2 or '保险理赔' in cat2
        ):
            non_recurring_other_in += net

    income = by_scope['主业收入']
    other_in = by_scope['其他收入']
    loan_in = by_scope['融资借贷']
    debt_out = -by_scope['债务偿还']
    cons_out = -by_scope['真实消费']
    sunk_out = -by_scope['沉没成本(亲友转出)']
    tax_out = -by_scope['税费与政务']
    fam_net = by_scope['亲友互转']
    inv_net_in = -by_scope['投资理财变动']
    month_cnt = max(len(months), 1)
    label = f"{year}全年" if month_cnt >= 12 else f"{year}(1-{month_cnt}月)"

    return {
        'year': year,
        'label': label,
        'monthCount': month_cnt,
        'rowCount': len(rows),
        'dateMin': min((r['记账日期'] for r in rows), default=''),
        'dateMax': max((r['记账日期'] for r in rows), default=''),
        'income': float(income),
        'otherIncome': float(other_in),
        'extraIncome': float(non_recurring_other_in),
        'loan': float(loan_in),
        'debt': float(debt_out),
        'cons': float(cons_out),
        'oneOffCons': float(one_off_cons),
        'sunk': float(sunk_out),
        'tax': float(tax_out),
        'famNet': float(fam_net),
        'invNetIn': float(inv_net_in),
        'invByCat2': {k: float(v) for k, v in inv_by_cat2.items()},
        'assetOut': float(asset_out),
        'assetByCat2': [
            [k, float(v)] for k, v in sorted(asset_by_cat2.items(), key=lambda x: -x[1]) if v != 0
        ],
        'consByTier': {t: float(cons_by_tier[t]) for t in VALID_RECORD_TIERS},
        'uncoveredCcCount': uncovered_cc_count,
        'uncoveredCcAmt': float(uncovered_cc_amt),
        'famByPerson': {
            k: {'in': float(v['in']), 'out': float(v['out']), 'net': float(v['net'])}
            for k, v in fam_by_person.items()
        },
        'consByCat': [
            [k, float(v)] for k, v in sorted(cons_by_cat.items(), key=lambda x: -x[1])
        ],
        'consByCat2': {
            c1: [[c2, float(v)] for c2, v in sorted(sub.items(), key=lambda x: -x[1]) if v != 0]
            for c1, sub in cons_by_cat2.items()
        },
        'monthly': [
            {
                'month': m,
                'income': float(monthly[m]['income']),
                'debt': float(monthly[m]['debt']),
                'cons': float(monthly[m]['cons']),
                'sunk': float(monthly[m]['sunk']),
                'tax': float(monthly[m]['tax']),
                'fam': float(monthly[m]['fam']),
            }
            for m in sorted(months)
        ],
    }


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Bill Doctor · 个人财务健康度与跨年趋势看板</title>
  <style>
    :root {
      --bg: #f8fafc; --card: #ffffff; --border: #e2e8f0;
      --fg: #0f172a; --muted: #64748b;
      --primary: #2563eb; --primary-fg: #ffffff;
      --success: #16a34a; --warning: #d97706; --error: #dc2626;
      --c1: #2563eb; --c2: #f97316; --c3: #8b5cf6; --c4: #14b8a6; --c5: #ec4899; --c6: #06b6d4;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #0b1120; --card: #111827; --border: #1f2937;
        --fg: #f1f5f9; --muted: #94a3b8;
        --primary: #3b82f6; --primary-fg: #ffffff;
        --success: #22c55e; --warning: #f59e0b; --error: #f87171;
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 20px 16px 40px;
      background: var(--bg); color: var(--fg);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      font-size: 14px; line-height: 1.5;
    }
    .wrap { max-width: 1080px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
    .header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; border-bottom: 1px solid var(--border); padding-bottom: 12px; }
    .header h1 { margin: 0; font-size: 20px; font-weight: 700; }
    .sub { font-size: 12px; color: var(--muted); margin-top: 2px; }
    .badge { font-size: 12px; padding: 5px 12px; border-radius: 999px; background: var(--card); border: 1px solid var(--border); font-weight: 600; }
    .grid-4 { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
    .grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
    @media (max-width: 780px) { .grid-4, .grid-2, .grid-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    @media (max-width: 520px) { .grid-4, .grid-2, .grid-3 { grid-template-columns: 1fr; } }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
    .kpi-card { position: relative; }
    .kpi-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 6px; }
    .kpi-help {
      position: relative; flex-shrink: 0; width: 18px; height: 18px; border-radius: 999px;
      border: 1px solid var(--border); background: var(--bg); color: var(--muted);
      font-size: 11px; font-weight: 700; line-height: 16px; text-align: center;
      cursor: pointer; padding: 0; user-select: none;
    }
    .kpi-help:hover, .kpi-help.open { border-color: var(--primary); color: var(--primary); }
    .kpi-pop {
      display: none; position: absolute; top: 24px; right: 0; width: 256px; z-index: 30;
      background: var(--card); color: var(--fg); border: 1px solid var(--border);
      border-radius: 8px; padding: 10px 12px; font-size: 12px; font-weight: 400;
      line-height: 1.55; text-align: left; box-shadow: 0 8px 24px rgba(15, 23, 42, .14);
      white-space: pre-line;
    }
    .kpi-help:hover .kpi-pop, .kpi-help:focus-within .kpi-pop, .kpi-help.open .kpi-pop { display: block; }
    .kpi-card:first-child .kpi-pop { right: auto; left: 0; }
    .kpi-val { font-size: 22px; font-weight: 700; font-variant-numeric: tabular-nums; margin: 4px 0 2px; }
    .tabs { display: flex; gap: 8px; overflow-x: auto; padding-bottom: 2px; }
    .btn { padding: 7px 14px; border-radius: 7px; border: 1px solid var(--border); background: var(--card); color: var(--fg); font-size: 13px; font-weight: 500; cursor: pointer; white-space: nowrap; }
    .btn.active { background: var(--primary); color: var(--primary-fg); border-color: var(--primary); }
    .pill { padding: 4px 10px; border-radius: 6px; border: 1px solid var(--border); background: var(--bg); color: var(--fg); font-size: 12px; cursor: pointer; }
    .pill.active { background: var(--primary); color: var(--primary-fg); border-color: var(--primary); }
    .hidden { display: none !important; }
    .legend { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; color: var(--muted); margin: 6px 0 10px; }
    .dot { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }
    .line-dot { display: inline-block; width: 14px; height: 3px; margin-right: 5px; vertical-align: middle; }
    .chart-box { width: 100%; overflow-x: auto; }
    .tip { margin-top: 8px; padding: 8px 12px; border-radius: 6px; background: var(--bg); border: 1px solid var(--border); font-size: 12px; font-family: ui-monospace, SFMono-Regular, monospace; color: var(--muted); }
    .bar-row { margin-bottom: 10px; }
    .bar-head { display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px; }
    .bar-row.clickable { cursor: pointer; padding: 4px 6px; margin: 0 -6px 6px; border-radius: 8px; transition: background .12s; }
    .bar-row.clickable:hover { background: var(--bg); }
    .sub-bars { margin: 6px 0 2px 12px; padding-left: 10px; border-left: 2px solid var(--border); display: none; }
    .sub-bars.open { display: block; }
    .sub-bar-row { margin-bottom: 6px; }
    .sub-bar-row .bar-head { font-size: 11px; color: var(--muted); margin-bottom: 2px; }
    .sub-bar-row .track { height: 5px; }
    .tier-stack { display: flex; width: 100%; height: 12px; border-radius: 999px; overflow: hidden; background: var(--bg); margin: 6px 0 8px; }
    .tier-legend { display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--muted); }
    .tier-legend span { display: inline-flex; align-items: center; gap: 5px; }
    .track { width: 100%; height: 8px; border-radius: 999px; background: var(--bg); overflow: hidden; }
    .fill { height: 100%; border-radius: 999px; }
    table { width: 100%; border-collapse: collapse; font-size: 12px; font-variant-numeric: tabular-nums; }
    th, td { padding: 6px 8px; border-bottom: 1px solid var(--border); text-align: right; }
    th:first-child, td:first-child { text-align: left; }
    th { color: var(--muted); font-weight: 600; }
    svg text { font-size: 12px; fill: var(--muted); }
    input[type="range"] { width: 100%; accent-color: var(--primary); }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="header">
      <div>
        <h1 id="page-title">Bill Doctor · 个人财务健康度与跨年趋势看板</h1>
        <div id="page-sub" class="sub"></div>
      </div>
      <div class="badge">多年汇总 + 单年钻取 · 100% 本地离线</div>
    </div>

    <div id="kpi-grid" class="grid-4"></div>

    <div class="tabs" role="tablist">
      <button class="btn active" data-tab="trend">多年收支与储蓄趋势</button>
      <button class="btn" data-tab="transfer">亲友互转多年敞口</button>
      <button class="btn" data-tab="drilldown">单年消费与逐月钻取</button>
      <button class="btn" data-tab="health">健康度与跑道测算</button>
    </div>

    <!-- Panel 1 -->
    <section id="panel-trend" class="card">
      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;">
        <div>
          <strong style="font-size:15px;">年度收支结构与自身储蓄率趋势（万元）</strong>
          <div class="sub">悬停或点击任意年份柱条查看精确明细</div>
        </div>
        <label style="font-size:12px;color:var(--muted);cursor:pointer;">
          <input id="toggle-extra" type="checkbox" checked /> 计入医保生育津贴等专项收入
        </label>
      </div>
      <div class="legend">
        <span><span class="dot" style="background:var(--c1)"></span>总创收</span>
        <span><span class="dot" style="background:var(--c2)"></span>真实消费</span>
        <span><span class="dot" style="background:var(--c3)"></span>刚性还贷</span>
        <span><span class="dot" style="background:var(--c4)"></span>固定沉没成本</span>
        <span><span class="line-dot" style="background:var(--success)"></span>扣沉没后储蓄率(%)</span>
      </div>
      <div id="trend-chart" class="chart-box"></div>
      <div id="trend-tip" class="tip">鼠标悬停或点击柱条查看该年度精确明细。</div>
    </section>

    <!-- Panel 2 -->
    <section id="panel-transfer" class="card hidden">
      <strong style="font-size:15px;">亲友互转年度净额与累计净敞口（万元）</strong>
      <div class="sub">正值(+)向上表示净转入，负值(-)向下表示净转出；悬停或点击任意年份柱条查看逐人精确明细</div>
      <div id="transfer-legend" class="legend"></div>
      <div id="transfer-chart" class="chart-box"></div>
      <div id="transfer-tip" class="tip">鼠标悬停或点击任意年份柱条查看该年度亲友互转精确明细。</div>
      <div id="transfer-cards" class="grid-3" style="margin-top:12px;"></div>
    </section>

    <!-- Panel 3 -->
    <section id="panel-drilldown" class="card hidden">
      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px;">
        <div>
          <strong style="font-size:15px;">单年消费结构与逐月追踪钻取</strong>
          <div class="sub">点击任意年份，同时查看该年消费类目占比与 1–12 月流水节奏</div>
        </div>
        <div id="year-pills" style="display:flex;flex-wrap:wrap;gap:6px;"></div>
      </div>
      <div id="drill-summary" class="tip" style="margin-bottom:12px;"></div>
      <div id="tier-box" style="margin-bottom:14px;">
        <strong style="font-size:13px;display:block;">消费刚性结构分层</strong>
        <div id="tier-stack" class="tier-stack"></div>
        <div id="tier-legend" class="tier-legend"></div>
      </div>
      <div class="grid-2">
        <div>
          <strong style="font-size:13px;display:block;margin-bottom:8px;">消费类目分布 <span style="font-weight:400;color:var(--muted);font-size:11px;">（点击一级类目展开二级明细）</span></strong>
          <div id="cons-bars"></div>
        </div>
        <div style="overflow-x:auto;">
          <strong style="font-size:13px;display:block;margin-bottom:8px;">逐月收支与互转节奏（元）</strong>
          <table id="monthly-table"></table>
        </div>
      </div>
      <div id="drill-extra" class="grid-2 hidden" style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border);">
        <div id="inv-tier-box" class="hidden">
          <strong style="font-size:13px;display:block;margin-bottom:8px;">投资理财净投入分层（元）</strong>
          <div id="inv-tier-bars"></div>
        </div>
        <div id="asset-box" class="hidden">
          <strong style="font-size:13px;display:block;margin-bottom:8px;">大额资产购置明细（独立于消费）</strong>
          <div id="asset-bars"></div>
        </div>
      </div>
    </section>

    <!-- Panel 4 -->
    <section id="panel-health" class="hidden" style="display:flex;flex-direction:column;gap:12px;">
      <div class="grid-2">
        <div class="card">
          <strong style="font-size:15px;display:block;margin-bottom:10px;">自动财务健康度四维体检</strong>
          <div id="health-bars"></div>
        </div>
        <div class="card">
          <strong style="font-size:15px;">现金流安全跑道测算器</strong>
          <div class="sub" style="margin-bottom:10px;">拖动滑块模拟不同刚性支出、生活预算与安全垫下的可支撑月数</div>
          <div style="margin-bottom:8px;">
            <div class="bar-head"><span style="color:var(--muted)">每月刚性支出（月供 + 固定赡养）</span><strong id="sim-rigid-val">¥8,000</strong></div>
            <input id="sim-rigid" type="range" min="0" max="25000" step="200" value="8000" />
          </div>
          <div style="margin-bottom:8px;">
            <div class="bar-head"><span style="color:var(--muted)">月均生活消费预算</span><strong id="sim-cons-val">¥4,000</strong></div>
            <input id="sim-cons" type="range" min="1500" max="15000" step="200" value="4000" />
          </div>
          <div style="margin-bottom:12px;">
            <div class="bar-head"><span style="color:var(--muted)">可用高流动性资金（活期+货基+理财）</span><strong id="sim-cash-val">¥15.00万</strong></div>
            <input id="sim-cash" type="range" min="20000" max="600000" step="5000" value="150000" />
          </div>
          <div class="grid-2">
            <div style="background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:10px;">
              <div class="sub">月总预计流出</div>
              <div id="sim-monthly" style="font-size:18px;font-weight:700;margin-top:2px;">¥12,000</div>
            </div>
            <div style="background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:10px;">
              <div class="sub">预计安全跑道</div>
              <div id="sim-runway" style="font-size:18px;font-weight:700;margin-top:2px;color:var(--success);">12.5 个月</div>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <strong style="font-size:15px;display:block;margin-bottom:10px;">数据驱动行动建议（按当前短板自动排序 P0 → P3）</strong>
        <div id="health-actions" class="grid-2" style="font-size:13px;"></div>
      </div>
    </section>

    <!-- 未来 90 天防断流提示卡（始终位于看板底部） -->
    <section id="panel-guard-90d" class="card">
      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px;">
        <div>
          <strong style="font-size:15px;">未来 90 天防断流提示</strong>
          <span id="guard-window" class="sub" style="margin-left:8px;"></span>
        </div>
        <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);">
          当前可用现金（元）
          <input id="guard-cash-input" type="number" min="0" step="500" placeholder="填入即可测算"
            style="width:128px;padding:4px 8px;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--fg);font-size:12px;font-variant-numeric:tabular-nums;" />
        </label>
      </div>
      <div id="guard-rows" style="display:flex;flex-direction:column;gap:8px;font-size:13px;"></div>
    </section>
  </div>

  <script>
    const DATA = __FINANCE_DATA_JSON__;
    const GUARD_INIT = __GUARD_90D_JSON__;
    const SVG_NS = 'http://www.w3.org/2000/svg';
    const PALETTE = ['var(--c5)', 'var(--c2)', 'var(--c1)', 'var(--c4)', 'var(--c3)', 'var(--c6)'];
    function svgEl(tag, attrs = {}, text = '') {
      const n = document.createElementNS(SVG_NS, tag);
      for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
      if (text) n.textContent = text;
      return n;
    }
    function fmtMoney(v) { return '¥' + Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
    function fmtW(v) { return (v / 10000).toFixed(2) + '万'; }

    const firstY = DATA[0].year, lastY = DATA[DATA.length - 1].label;
    document.getElementById('page-title').textContent = `Bill Doctor · 个人财务健康度与跨年趋势看板（${firstY} – ${lastY}）`;
    document.getElementById('page-sub').textContent = `数据源：自动聚合 ${DATA.length} 个年度合并明细账 CSV · 共 ${DATA.reduce((s, d) => s + d.rowCount, 0).toLocaleString('zh-CN')} 条去重记录`;

    const totInc = DATA.reduce((s, d) => s + d.income + d.otherIncome, 0);
    const totCons = DATA.reduce((s, d) => s + d.cons, 0);
    const totSunk = DATA.reduce((s, d) => s + d.sunk, 0);
    const totTax = DATA.reduce((s, d) => s + (d.tax || 0), 0);
    const totDebt = DATA.reduce((s, d) => s + d.debt, 0);
    const totFcf = totInc - totCons - totDebt - totSunk - totTax;
    const totFam = DATA.reduce((s, d) => s + d.famNet, 0);
    const totAsset = DATA.reduce((s, d) => s + (d.assetOut || 0), 0);
    const totUncovCc = DATA.reduce((s, d) => s + (d.uncoveredCcCount || 0), 0);
    const totUncovAmt = DATA.reduce((s, d) => s + (d.uncoveredCcAmt || 0), 0);

    if (totUncovCc > 0) {
      const warn = document.createElement('div');
      warn.className = 'tip';
      warn.style.cssText = 'margin-bottom:14px;border-color:var(--warning);color:var(--warning);font-weight:600;';
      warn.textContent = `⚠ 提示：检测到 ${totUncovCc} 笔未导入账单明细的信用还款（合计 ${fmtMoney(totUncovAmt)}），已整笔计入消费以防漏记，建议补导对应信用卡账单。`;
      document.querySelector('.wrap').insertBefore(warn, document.getElementById('kpi-grid'));
    }

    const consSubParts = [`税费与政务：¥${fmtW(totTax)}`, `固定赡养：¥${fmtW(totSunk)}`];
    if (totAsset > 0) consSubParts.push(`资产购置：¥${fmtW(totAsset)}`);
    const kpis = [
      {
        t: `${DATA.length} 年累计总创收`,
        v: '¥' + fmtW(totInc),
        s: `最新周期 ${lastY}：¥${fmtW(DATA[DATA.length - 1].income + DATA[DATA.length - 1].otherIncome)}`,
        c: 'var(--success)',
        tip: '公式：主业收入（工资/奖金 − 个税补税或退薪）+ 其他收入（生育津贴、公积金、礼金、房租、利息等）。\n不含：银行借入款（个贷放款）与亲友转账。'
      },
      {
        t: `${DATA.length} 年累计真实生活消费`,
        v: '¥' + fmtW(totCons),
        s: consSubParts.join(' ｜ '),
        c: 'var(--c1)',
        tip: '包含：衣食住行、育儿教育、医疗健康、人身保险、日用网购、旅行休闲、人情宴请、养车交通等真实生活净支出（已冲销退款并去重）。\n不含：购房资产购置、贷款月供、固定赡养/社保代缴、税费、亲友互转、内部互转与理财申赎。'
      },
      {
        t: `${DATA.length} 年累计家庭自由现金流 FCF`,
        v: (totFcf >= 0 ? '+¥' : '-¥') + fmtW(Math.abs(totFcf)),
        s: `扣沉没与税费后储蓄率 ${totInc > 0 ? (totFcf / totInc * 100).toFixed(1) : '0.0'}%`,
        c: totFcf < 0 ? 'var(--error)' : 'var(--success)',
        tip: '公式：总创收 − 真实生活消费 − 刚性还贷 − 固定沉没成本 − 税费与政务。\n含义：扣除一切不可回收支出后，真正留下来可自由支配的净结余（用于储蓄、投资、攒首付或备用金）。'
      },
      {
        t: `${DATA.length} 年亲友互转累计净敞口`,
        v: (totFam >= 0 ? '+¥' : '-¥') + fmtW(Math.abs(totFam)),
        s: '正(+)为净转入，负(-)为净转出',
        c: totFam < 0 ? 'var(--error)' : 'var(--success)',
        tip: '公式：亲友转入总额 − 转给亲友总额（仅含配置中的双向亲友往来）。\n正数(+)表示净流入，负数(-)表示净流出/垫付敞口；不算消费，但直接影响实际可用现金。'
      }
    ];
    const kpiGrid = document.getElementById('kpi-grid');
    kpis.forEach(k => {
      const c = document.createElement('div'); c.className = 'card kpi-card';
      const head = document.createElement('div'); head.className = 'kpi-head';
      const t = document.createElement('div'); t.className = 'sub'; t.textContent = k.t;
      const help = document.createElement('button');
      help.type = 'button'; help.className = 'kpi-help'; help.setAttribute('aria-label', `${k.t} 说明`);
      help.textContent = '?';
      const pop = document.createElement('div'); pop.className = 'kpi-pop'; pop.textContent = k.tip;
      help.appendChild(pop);
      help.addEventListener('click', (e) => {
        e.stopPropagation();
        const willOpen = !help.classList.contains('open');
        document.querySelectorAll('.kpi-help.open').forEach(el => el.classList.remove('open'));
        if (willOpen) help.classList.add('open');
      });
      head.append(t, help);
      const v = document.createElement('div'); v.className = 'kpi-val'; v.textContent = k.v;
      if (k.c === 'var(--error)') v.style.color = k.c;
      const s = document.createElement('div'); s.className = 'sub'; s.style.color = k.c; s.textContent = k.s;
      c.append(head, v, s); kpiGrid.appendChild(c);
    });
    document.addEventListener('click', () => {
      document.querySelectorAll('.kpi-help.open').forEach(el => el.classList.remove('open'));
    });

    function renderTrend() {
      const incExtra = document.getElementById('toggle-extra').checked;
      const box = document.getElementById('trend-chart'); box.replaceChildren();
      const W = 760, H = 260, padL = 48, padR = 46, padT = 22, padB = 34;
      const plotW = W - padL - padR, plotH = H - padT - padB;
      const maxVal = Math.max(20, Math.ceil(Math.max(...DATA.map(d => (d.income + (incExtra ? d.extraIncome : 0)) / 10000)) / 10) * 10 + 6);
      const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, style: 'width:100%;min-width:560px;height:auto;' });

      const step = maxVal > 40 ? 10 : 5;
      for (let v = 0; v <= maxVal; v += step) {
        const y = padT + plotH - (v / maxVal) * plotH;
        svg.appendChild(svgEl('line', { x1: padL, x2: W - padR, y1: y, y2: y, stroke: 'var(--border)', 'stroke-dasharray': v === 0 ? '' : '3,3' }));
        svg.appendChild(svgEl('text', { x: padL - 6, y: y + 4, 'text-anchor': 'end' }, `${v}万`));
      }
      for (const pct of [0, 30, 60]) {
        const y = padT + plotH - ((pct + 20) / 100) * plotH;
        svg.appendChild(svgEl('text', { x: W - padR + 6, y: y + 4, 'text-anchor': 'start' }, `${pct}%`));
      }

      const grpW = plotW / DATA.length;
      const barW = Math.min(14, Math.max(8, (grpW - 20) / 4));
      const pts = [];

      DATA.forEach((d, idx) => {
        const inc = d.income + d.otherIncome - (incExtra ? 0 : d.extraIncome);
        const tax = d.tax || 0;
        const fcf = inc - d.debt - d.cons - d.sunk - tax;
        const rate = inc > 0 ? (fcf / inc * 100) : 0;
        const cx = padL + idx * grpW + grpW / 2;
        const g = svgEl('g', { style: 'cursor:pointer;' });
        g.appendChild(svgEl('rect', { x: padL + idx * grpW + 2, y: padT, width: grpW - 4, height: plotH, fill: 'transparent' }));
        [
          { v: inc / 10000, c: 'var(--c1)' },
          { v: d.cons / 10000, c: 'var(--c2)' },
          { v: d.debt / 10000, c: 'var(--c3)' },
          { v: d.sunk / 10000, c: 'var(--c4)' }
        ].forEach((b, bi) => {
          const bh = Math.max(2, (b.v / maxVal) * plotH);
          const bx = cx - 2 * barW - 3 + bi * (barW + 2);
          g.appendChild(svgEl('rect', { x: bx, y: padT + plotH - bh, width: barW, height: bh, rx: 2, fill: b.c }));
        });
        g.appendChild(svgEl('text', { x: cx, y: H - 10, 'text-anchor': 'middle' }, d.monthCount < 12 ? `${d.year}*` : d.year));
        const show = () => {
          const recurMonthly = (d.cons - (d.oneOffCons || 0)) / d.monthCount;
          const assetTag = (d.assetOut || 0) > 0 ? ` ｜ 资产购置 ${fmtMoney(d.assetOut)}` : '';
          document.getElementById('trend-tip').textContent =
            `${d.label} ｜ 总创收 ${fmtMoney(inc)} ｜ 消费 ${fmtMoney(d.cons)}（日常月均 ${fmtMoney(recurMonthly)}）｜ 还贷 ${fmtMoney(d.debt)} ｜ 固定沉没 ${fmtMoney(d.sunk)} ｜ 税费与政务 ${fmtMoney(tax)}${assetTag} ｜ 家庭FCF ${fmtMoney(fcf)}（储蓄率 ${rate.toFixed(1)}%）`;
        };
        g.addEventListener('mouseenter', show); g.addEventListener('click', show);
        svg.appendChild(g);
        const ly = padT + plotH - (Math.max(-20, Math.min(80, rate)) + 20) / 100 * plotH;
        pts.push({ x: cx, y: ly, rate });
      });

      const pathD = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
      svg.appendChild(svgEl('path', { d: pathD, fill: 'none', stroke: 'var(--success)', 'stroke-width': 2.2 }));
      pts.forEach(p => {
        svg.appendChild(svgEl('circle', { cx: p.x, cy: p.y, r: 3.5, fill: 'var(--success)', stroke: 'var(--card)', 'stroke-width': 1.5 }));
        svg.appendChild(svgEl('text', { x: p.x, y: p.y - 7, 'text-anchor': 'middle', style: 'fill:var(--success);font-weight:600;' }, `${p.rate.toFixed(0)}%`));
      });
      box.appendChild(svg);
    }

    function renderTransfer() {
      const personAgg = {};
      DATA.forEach(d => {
        for (const [p, v] of Object.entries(d.famByPerson)) {
          if (!personAgg[p]) personAgg[p] = { in: 0, out: 0, net: 0 };
          personAgg[p].in += v.in; personAgg[p].out += v.out; personAgg[p].net += v.net;
        }
      });
      const people = Object.keys(personAgg).sort((a, b) => personAgg[a].net - personAgg[b].net);
      const totalCum = DATA.reduce((s, d) => s + d.famNet, 0);
      const cumColor = totalCum < 0 ? 'var(--error)' : 'var(--success)';
      const fmtSignedW = (w, digits = 1) => {
        if (Math.abs(w) < 0.005) return '0万';
        return `${w > 0 ? '+' : '-'}${Math.abs(w).toFixed(digits)}万`;
      };
      const fmtSignedMoney = (v) => `${v > 0 ? '+' : (v < 0 ? '-' : '')}${fmtMoney(Math.abs(v))}`;

      const leg = document.getElementById('transfer-legend'); leg.replaceChildren();
      people.forEach((p, idx) => {
        const sp = document.createElement('span');
        const dt = document.createElement('span'); dt.className = 'dot'; dt.style.background = PALETTE[idx % PALETTE.length];
        sp.append(dt, document.createTextNode(`${p}（+转入 / -转出）`));
        leg.appendChild(sp);
      });
      const spL = document.createElement('span');
      const ld = document.createElement('span'); ld.className = 'line-dot'; ld.style.background = cumColor;
      spL.append(ld, document.createTextNode('多年累计净额（右轴）'));
      leg.appendChild(spL);

      const box = document.getElementById('transfer-chart'); box.replaceChildren();
      const tipEl = document.getElementById('transfer-tip');
      const W = 760, H = 264, padL = 56, padR = 64, padT = 26, padB = 34;
      const plotW = W - padL - padR, plotH = H - padT - padB;

      let barPosRaw = 0, barNegRaw = 0, cumPosRaw = 0, cumNegRaw = 0, running = 0;
      const yearMeta = DATA.map(d => {
        let posSum = 0, negSum = 0, yearIn = 0, yearOut = 0;
        people.forEach(p => {
          const item = d.famByPerson[p];
          if (!item) return;
          yearIn += item.in || 0;
          yearOut += item.out || 0;
          const nw = (item.net || 0) / 10000;
          if (nw > 0) posSum += nw;
          else if (nw < 0) negSum += Math.abs(nw);
        });
        barPosRaw = Math.max(barPosRaw, posSum);
        barNegRaw = Math.max(barNegRaw, negSum);
        running += d.famNet / 10000;
        cumPosRaw = Math.max(cumPosRaw, Math.max(0, running));
        cumNegRaw = Math.max(cumNegRaw, Math.max(0, -running));
        return { d, yearIn, yearOut, cumW: running };
      });

      const niceCeil = (v) => {
        if (v <= 0) return 0;
        const step = v > 40 ? 20 : (v > 10 ? 10 : 5);
        return Math.ceil((v * 1.15) / step) * step;
      };
      const hasPos = barPosRaw > 0 || cumPosRaw > 0;
      const hasNeg = barNegRaw > 0 || cumNegRaw > 0;
      let barPosMax = niceCeil(barPosRaw) || (hasPos ? 10 : 0);
      let barNegMax = niceCeil(barNegRaw) || (hasNeg ? 10 : 0);
      let cumPosMax = niceCeil(cumPosRaw) || (hasPos ? 10 : 0);
      let cumNegMax = niceCeil(cumNegRaw) || (hasNeg ? 10 : 0);
      if (!hasPos && !hasNeg) { barPosMax = 10; cumPosMax = 10; }

      // 双轴共享同一条 0 轴：0 轴上方严格为 +（净转入），下方严格为 -（净转出）
      let posH = 0, negH = 0;
      if (hasPos && hasNeg) {
        const ratio = Math.max(barPosMax / (barPosMax + barNegMax), cumPosMax / (cumPosMax + cumNegMax));
        const clamped = Math.max(0.28, Math.min(0.72, ratio));
        posH = plotH * clamped;
        negH = plotH - posH;
      } else if (hasNeg) {
        posH = 0; negH = plotH;
      } else {
        posH = plotH; negH = 0;
      }
      const zeroY = padT + posH;
      const yFromBar = (w) => w >= 0
        ? (barPosMax > 0 ? zeroY - (w / barPosMax) * posH : zeroY)
        : (barNegMax > 0 ? zeroY + (Math.abs(w) / barNegMax) * negH : zeroY);
      const yFromCum = (w) => w >= 0
        ? (cumPosMax > 0 ? zeroY - (w / cumPosMax) * posH : zeroY)
        : (cumNegMax > 0 ? zeroY + (Math.abs(w) / cumNegMax) * negH : zeroY);

      const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, style: 'width:100%;min-width:560px;height:auto;' });

      // 绘制网格线与左轴（单年净额）
      const leftTicks = [0];
      if (posH > 0 && barPosMax > 0) leftTicks.push(barPosMax / 2, barPosMax);
      if (negH > 0 && barNegMax > 0) leftTicks.push(-barNegMax / 2, -barNegMax);
      leftTicks.forEach(tv => {
        const y = yFromBar(tv);
        const isZero = tv === 0;
        svg.appendChild(svgEl('line', {
          x1: padL, x2: W - padR, y1: y, y2: y,
          stroke: isZero ? 'var(--muted)' : 'var(--border)',
          'stroke-width': isZero ? 1.2 : 1,
          'stroke-dasharray': isZero ? '' : '3,3'
        }));
        svg.appendChild(svgEl('text', { x: padL - 6, y: y + 4, 'text-anchor': 'end' }, fmtSignedW(tv, 0)));
      });

      // 绘制右轴（多年累计净额）
      const rightTicks = [0];
      if (posH > 0 && cumPosMax > 0) rightTicks.push(cumPosMax / 2, cumPosMax);
      if (negH > 0 && cumNegMax > 0) rightTicks.push(-cumNegMax / 2, -cumNegMax);
      rightTicks.forEach(cv => {
        const y = yFromCum(cv);
        const tickColor = cv > 0 ? 'var(--success)' : (cv < 0 ? 'var(--error)' : 'var(--muted)');
        svg.appendChild(svgEl('text', { x: W - padR + 6, y: y + 4, 'text-anchor': 'start', style: `fill:${tickColor}` }, fmtSignedW(cv, 0)));
      });

      const grpW = plotW / DATA.length;
      const pts = [];
      const showDetail = (meta) => {
        const { d, yearIn, yearOut, cumW } = meta;
        const perPerson = people
          .map(p => ({ p, v: d.famByPerson[p] }))
          .filter(x => x.v && (x.v.in > 0 || x.v.out > 0))
          .map(x => `${x.p} ${fmtSignedMoney(x.v.net)}（转入${fmtW(x.v.in)}/转出${fmtW(x.v.out)}）`)
          .join('；');
        const dirText = d.famNet > 0 ? '净转入' : (d.famNet < 0 ? '净转出' : '收支平衡');
        tipEl.textContent =
          `${d.label} ｜ 当年亲友互转 ${fmtSignedMoney(d.famNet)}（${dirText}｜转入 ${fmtMoney(yearIn)} / 转出 ${fmtMoney(yearOut)}）｜ 截至当年累计 ${fmtSignedW(cumW, 2)}${perPerson ? ' ｜ 明细：' + perPerson : ''}`;
      };

      yearMeta.forEach((meta, idx) => {
        const { d, cumW } = meta;
        const cx = padL + idx * grpW + grpW / 2;
        const bw = 24;
        const g = svgEl('g', { style: 'cursor:pointer;' });
        // 整列透明热区，确保即使某年柱条很矮或为 0 也能轻松悬停/点击
        g.appendChild(svgEl('rect', {
          x: padL + idx * grpW + 2, y: padT, width: Math.max(grpW - 4, 24), height: plotH,
          fill: 'transparent'
        }));

        let accPosY = zeroY, accNegY = zeroY;
        people.forEach((p, pi) => {
          const nw = (d.famByPerson[p]?.net || 0) / 10000;
          if (nw > 0 && barPosMax > 0) {
            const h = (nw / barPosMax) * posH;
            accPosY -= h;
            g.appendChild(svgEl('rect', { x: cx - bw / 2, y: accPosY, width: bw, height: h, rx: 2, fill: PALETTE[pi % PALETTE.length] }));
          } else if (nw < 0 && barNegMax > 0) {
            const h = (Math.abs(nw) / barNegMax) * negH;
            g.appendChild(svgEl('rect', { x: cx - bw / 2, y: accNegY, width: bw, height: h, rx: 2, fill: PALETTE[pi % PALETTE.length] }));
            accNegY += h;
          }
        });

        if (d.loan > 0) {
          g.appendChild(svgEl('text', { x: cx, y: Math.max(padT + 10, accPosY - 6), 'text-anchor': 'middle', style: 'fill:var(--warning);font-weight:600;' }, `借${(d.loan/10000).toFixed(0)}万`));
        }
        g.appendChild(svgEl('text', { x: cx, y: H - 10, 'text-anchor': 'middle' }, d.monthCount < 12 ? `${d.year}*` : d.year));
        g.addEventListener('mouseenter', () => showDetail(meta));
        g.addEventListener('click', () => showDetail(meta));
        svg.appendChild(g);

        pts.push({ x: cx, y: yFromCum(cumW), cum: cumW, meta });
      });

      const pathD = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
      svg.appendChild(svgEl('path', { d: pathD, fill: 'none', stroke: cumColor, 'stroke-width': 2.2, 'pointer-events': 'none' }));
      pts.forEach((p, i) => {
        const ptColor = p.cum < 0 ? 'var(--error)' : 'var(--success)';
        const dot = svgEl('circle', { cx: p.x, cy: p.y, r: 4, fill: ptColor, stroke: 'var(--card)', 'stroke-width': 1.5, style: 'cursor:pointer;' });
        dot.addEventListener('mouseenter', () => showDetail(p.meta));
        dot.addEventListener('click', () => showDetail(p.meta));
        svg.appendChild(dot);
        if (i === pts.length - 1 || (pts.length >= 4 && i === Math.floor(pts.length / 2))) {
          const labelY = p.y < padT + 16 ? p.y + 15 : p.y - 8;
          svg.appendChild(svgEl('text', { x: p.x, y: labelY, 'text-anchor': 'middle', style: `fill:${ptColor};font-weight:600;pointer-events:none;` }, fmtSignedW(p.cum, 1)));
        }
      });
      box.appendChild(svg);
      if (yearMeta.length > 0) showDetail(yearMeta[yearMeta.length - 1]);

      const cards = document.getElementById('transfer-cards'); cards.replaceChildren();
      people.forEach(name => {
        const v = personAgg[name];
        const div = document.createElement('div');
        div.style.cssText = 'background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:10px;font-size:12px;';
        const h = document.createElement('div'); h.className = 'sub'; h.textContent = `${name}（${DATA.length} 年累计对账）`;
        const b = document.createElement('div'); b.style.cssText = 'font-weight:600;margin-top:4px;'; b.textContent = `转出 ${fmtW(v.out)} ｜ 转入 ${fmtW(v.in)}`;
        const n = document.createElement('div'); n.style.cssText = 'font-family:monospace;margin-top:2px;font-weight:600;';
        n.style.color = v.net < 0 ? 'var(--error)' : 'var(--success)';
        const dirTag = v.net > 0 ? '净转入' : (v.net < 0 ? '净转出' : '已结清');
        n.textContent = `累计净额：${v.net >= 0 ? '+' : '-'}${fmtW(Math.abs(v.net))}（${dirTag}）`;
        div.append(h, b, n); cards.appendChild(div);
      });
    }

    let curYear = DATA[DATA.length - 1].year;
    function renderDrilldown() {
      const pills = document.getElementById('year-pills'); pills.replaceChildren();
      DATA.forEach(d => {
        const b = document.createElement('button');
        b.className = 'pill' + (d.year === curYear ? ' active' : '');
        b.textContent = d.label;
        b.addEventListener('click', () => { curYear = d.year; renderDrilldown(); });
        pills.appendChild(b);
      });

      const d = DATA.find(x => x.year === curYear);
      const recurAvg = (d.cons - (d.oneOffCons || 0)) / d.monthCount;
      const assetSummary = (d.assetOut || 0) > 0 ? ` ｜ 资产购置 ${fmtMoney(d.assetOut)}` : '';
      document.getElementById('drill-summary').textContent =
        `${d.label}（${d.dateMin} ~ ${d.dateMax}）｜ 主业收入 ${fmtMoney(d.income)} ｜ 真实消费 ${fmtMoney(d.cons)}（全口径月均 ${fmtMoney(d.cons / d.monthCount)} / 日常月均 ${fmtMoney(recurAvg)}）｜ 税费与政务 ${fmtMoney(d.tax || 0)} ｜ 固定沉没 ${fmtMoney(d.sunk)}${assetSummary} ｜ 亲友互转净额 ${d.famNet >= 0 ? '+' : ''}${fmtMoney(d.famNet)}`;

      // P0: 消费刚性结构可视化三色堆叠条
      const tierCfg = [
        { k: '基础刚需', c: 'var(--c1)' },
        { k: '契约保障', c: 'var(--c6)' },
        { k: '弹性品质', c: 'var(--c2)' },
        { k: '未分层', c: '#94a3b8' }
      ];
      const tStack = document.getElementById('tier-stack'); tStack.replaceChildren();
      const tLeg = document.getElementById('tier-legend'); tLeg.replaceChildren();
      const tierTotal = tierCfg.reduce((s, t) => s + Math.max(0, d.consByTier?.[t.k] || 0), 0);
      tierCfg.forEach(t => {
        const val = Math.max(0, d.consByTier?.[t.k] || 0);
        if (val <= 0) return;
        const pct = tierTotal > 0 ? (val / tierTotal * 100) : 0;
        const seg = document.createElement('div');
        seg.style.cssText = `width:${pct.toFixed(2)}%;background:${t.c};height:100%;`;
        seg.title = `${t.k}: ${fmtMoney(val)} (${pct.toFixed(1)}%)`;
        tStack.appendChild(seg);
        const sp = document.createElement('span');
        const dot = document.createElement('span'); dot.className = 'dot'; dot.style.background = t.c;
        sp.append(dot, document.createTextNode(`${t.k} ${fmtMoney(val)} (${pct.toFixed(1)}%)`));
        tLeg.appendChild(sp);
      });

      // P0: 一级类目支持点击展开精细二级类目明细
      const bars = document.getElementById('cons-bars'); bars.replaceChildren();
      const maxAmt = d.consByCat.length ? Math.max(...d.consByCat.map(x => Math.abs(x[1])), 1) : 1;
      const cp = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)', 'var(--c6)'];
      d.consByCat.forEach(([name, amt], i) => {
        const subs = (d.consByCat2 && d.consByCat2[name]) ? d.consByCat2[name] : [];
        const hasSubs = subs.length > 0;
        const row = document.createElement('div');
        row.className = 'bar-row' + (hasSubs ? ' clickable' : '');
        const head = document.createElement('div'); head.className = 'bar-head';
        const l = document.createElement('span');
        const arrow = document.createElement('span');
        arrow.style.cssText = 'display:inline-block;width:12px;color:var(--muted);transition:transform .15s;';
        arrow.textContent = hasSubs ? '▸' : '';
        l.append(arrow, document.createTextNode(name));
        const r = document.createElement('span'); r.style.color = 'var(--muted)'; r.textContent = `${fmtMoney(amt)} (${d.cons > 0 ? (amt / d.cons * 100).toFixed(1) : '0.0'}%)`;
        head.append(l, r);
        const tr = document.createElement('div'); tr.className = 'track';
        const fl = document.createElement('div'); fl.className = 'fill';
        fl.style.width = `${Math.max(2, Math.abs(amt) / maxAmt * 100).toFixed(1)}%`;
        fl.style.background = cp[i % cp.length];
        tr.appendChild(fl);
        row.append(head, tr);
        if (hasSubs) {
          const subBox = document.createElement('div'); subBox.className = 'sub-bars';
          const subMax = Math.max(...subs.map(x => Math.abs(x[1])), 1);
          subs.forEach(([sName, sAmt]) => {
            const sRow = document.createElement('div'); sRow.className = 'sub-bar-row';
            const sHead = document.createElement('div'); sHead.className = 'bar-head';
            const sl = document.createElement('span'); sl.textContent = sName;
            const sr = document.createElement('span');
            sr.textContent = `${fmtMoney(sAmt)} (${amt > 0 ? (sAmt / amt * 100).toFixed(0) : '0'}%)`;
            sHead.append(sl, sr);
            const sTr = document.createElement('div'); sTr.className = 'track';
            const sFl = document.createElement('div'); sFl.className = 'fill';
            sFl.style.width = `${Math.max(2, Math.abs(sAmt) / subMax * 100).toFixed(1)}%`;
            sFl.style.background = cp[i % cp.length];
            sFl.style.opacity = '0.65';
            sTr.appendChild(sFl); sRow.append(sHead, sTr); subBox.appendChild(sRow);
          });
          row.appendChild(subBox);
          row.addEventListener('click', () => {
            const open = subBox.classList.toggle('open');
            arrow.textContent = open ? '▾' : '▸';
          });
        }
        bars.appendChild(row);
      });

      // P1 & P2: 投资理财净投入分层 + 大额资产购置明细（有值自动展示，无值自动隐藏）
      const invEntries = Object.entries(d.invByCat2 || {}).filter(([, v]) => Math.abs(v) > 0.01).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
      const assetEntries = d.assetByCat2 || [];
      const extraBox = document.getElementById('drill-extra');
      const invBox = document.getElementById('inv-tier-box');
      const assetBox = document.getElementById('asset-box');
      extraBox.classList.toggle('hidden', invEntries.length === 0 && assetEntries.length === 0);
      invBox.classList.toggle('hidden', invEntries.length === 0);
      assetBox.classList.toggle('hidden', assetEntries.length === 0);

      const invBars = document.getElementById('inv-tier-bars'); invBars.replaceChildren();
      const invMax = Math.max(...invEntries.map(([, v]) => Math.abs(v)), 1);
      invEntries.forEach(([k, v]) => {
        const row = document.createElement('div'); row.className = 'bar-row';
        const head = document.createElement('div'); head.className = 'bar-head';
        const l = document.createElement('span'); l.textContent = k;
        const r = document.createElement('span');
        r.style.color = v >= 0 ? 'var(--c1)' : 'var(--warning)';
        r.textContent = `${v >= 0 ? '+' : '-'}${fmtMoney(Math.abs(v))} (${v >= 0 ? '净投入' : '净赎回'})`;
        head.append(l, r);
        const tr = document.createElement('div'); tr.className = 'track';
        const fl = document.createElement('div'); fl.className = 'fill';
        fl.style.width = `${Math.max(3, Math.abs(v) / invMax * 100).toFixed(1)}%`;
        fl.style.background = v >= 0 ? 'var(--c1)' : 'var(--warning)';
        tr.appendChild(fl); row.append(head, tr); invBars.appendChild(row);
      });

      const assetBars = document.getElementById('asset-bars'); assetBars.replaceChildren();
      const assetMax = Math.max(...assetEntries.map(([, v]) => Math.abs(v)), 1);
      assetEntries.forEach(([k, v]) => {
        const row = document.createElement('div'); row.className = 'bar-row';
        const head = document.createElement('div'); head.className = 'bar-head';
        const l = document.createElement('span'); l.textContent = k;
        const r = document.createElement('span'); r.style.color = 'var(--c6)'; r.textContent = fmtMoney(v);
        head.append(l, r);
        const tr = document.createElement('div'); tr.className = 'track';
        const fl = document.createElement('div'); fl.className = 'fill';
        fl.style.width = `${Math.max(3, Math.abs(v) / assetMax * 100).toFixed(1)}%`;
        fl.style.background = 'var(--c6)';
        tr.appendChild(fl); row.append(head, tr); assetBars.appendChild(row);
      });

      const tbl = document.getElementById('monthly-table'); tbl.replaceChildren();
      const thead = document.createElement('thead');
      const htr = document.createElement('tr');
      ['月份', '主业收入', '刚性月供', '真实消费', '固定沉没', '亲友互转净'].forEach(t => {
        const th = document.createElement('th'); th.textContent = t; htr.appendChild(th);
      });
      thead.appendChild(htr);
      const tbody = document.createElement('tbody');
      d.monthly.forEach(m => {
        const tr = document.createElement('tr');
        [
          m.month,
          m.income.toLocaleString('zh-CN', { maximumFractionDigits: 0 }),
          m.debt.toLocaleString('zh-CN', { maximumFractionDigits: 0 }),
          m.cons.toLocaleString('zh-CN', { maximumFractionDigits: 0 }),
          m.sunk.toLocaleString('zh-CN', { maximumFractionDigits: 0 }),
          (m.fam >= 0 ? '+' : '') + m.fam.toLocaleString('zh-CN', { maximumFractionDigits: 0 })
        ].forEach(val => {
          const td = document.createElement('td'); td.textContent = val; tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      tbl.append(thead, tbody);
    }

    function renderHealth() {
      const latest = DATA[DATA.length - 1];
      const latestInc = latest.income + latest.otherIncome;
      const latestTax = latest.tax || 0;
      const latestOneOff = latest.oneOffCons || 0;
      const latestRecurCons = Math.max(0, latest.cons - latestOneOff);
      const consRatio = latestInc > 0 ? latest.cons / latestInc : 0;
      const recurConsRatio = latestInc > 0 ? latestRecurCons / latestInc : 0;
      const debtRatio = latestInc > 0 ? latest.debt / latestInc : 0;
      const savRate = latestInc > 0 ? (latestInc - latest.debt - latest.cons - latest.sunk - latestTax) / latestInc : 0;
      const famRatio = totInc > 0 ? Math.max(0, -totFam) / totInc : 0;

      // P1: 消费自律度采用剔除一次性大件后的日常消费占比评分，避免计划内换新/礼金误拉低日常自律度
      const sCons = Math.round(Math.max(40, Math.min(98, 100 - recurConsRatio * 80)));
      const sSav = Math.round(Math.max(30, Math.min(98, 40 + savRate * 100)));
      const sDebt = Math.round(Math.max(35, Math.min(98, 100 - debtRatio * 100)));
      const sFam = Math.round(Math.max(25, Math.min(98, 100 - famRatio * 90)));
      const grade = s => s >= 90 ? 'A' : (s >= 80 ? 'A-' : (s >= 70 ? 'B+' : (s >= 55 ? 'B-' : '预警')));
      const col = s => s >= 80 ? 'var(--success)' : (s >= 60 ? 'var(--warning)' : 'var(--error)');

      const consDesc = latestOneOff > 0
        ? `日常消费占比 ${(recurConsRatio*100).toFixed(1)}%（剔除一次性大件 ${fmtW(latestOneOff)}），全口径占比 ${(consRatio*100).toFixed(1)}%`
        : `最新周期消费占比 ${(consRatio*100).toFixed(1)}%，历史平均 ${(totCons/totInc*100).toFixed(1)}%`;
      const items = [
        { name: '消费自律度（日常消费/总创收）', score: sCons, d: consDesc },
        { name: '自身储蓄能力（扣固定沉没后）', score: sSav, d: `最新周期扣沉没后储蓄率 ${(savRate*100).toFixed(1)}%` },
        { name: '偿债负担健康度（还贷/收入）', score: sDebt, d: `最新周期刚性还贷占比 ${(debtRatio*100).toFixed(1)}%` },
        { name: '亲友互转敞口控制（累计净敞口/总创收）', score: sFam, d: `累计亲友互转净敞口占总创收 ${(famRatio*100).toFixed(1)}%` }
      ];
      const box = document.getElementById('health-bars'); box.replaceChildren();
      items.forEach(it => {
        const row = document.createElement('div'); row.className = 'bar-row';
        const h = document.createElement('div'); h.className = 'bar-head';
        const l = document.createElement('strong'); l.textContent = it.name;
        const r = document.createElement('strong'); r.style.color = col(it.score); r.textContent = `${it.score}/100 (${grade(it.score)})`;
        h.append(l, r);
        const tr = document.createElement('div'); tr.className = 'track';
        const fl = document.createElement('div'); fl.className = 'fill'; fl.style.width = `${it.score}%`; fl.style.background = col(it.score);
        tr.appendChild(fl);
        const desc = document.createElement('div'); desc.className = 'sub'; desc.style.marginTop = '3px'; desc.textContent = it.d;
        row.append(h, tr, desc); box.appendChild(row);
      });

      // 基于四维真实指标动态生成行动建议，按得分从低到高排序为 P0 → P3
      const topCat = latest.consByCat[0] || ['日常消费', 0];
      const latestSav = latestInc - latest.debt - latest.cons - latest.sunk - latestTax;
      const avgDebtVal = latest.debt / latest.monthCount;
      const famOutNet = Math.max(0, -totFam);

      const actionCandidates = [
        {
          score: sCons,
          title: recurConsRatio >= 0.45 ? '压降核心消费占比' : (recurConsRatio >= 0.30 ? '稳住消费节奏与弹性支出' : '保持自律消费结构'),
          desc: recurConsRatio >= 0.45
            ? `最新周期日常消费占总创收 ${(recurConsRatio*100).toFixed(1)}%（偏高），第一大支出为「${topCat[0]}」（${fmtW(topCat[1])}），建议为该类目设立月度预算上限并复查大额弹性支出。`
            : (recurConsRatio >= 0.30
              ? `最新周期日常消费占总创收 ${(recurConsRatio*100).toFixed(1)}%（处于合理区间），第一大类目为「${topCat[0]}」（${fmtW(topCat[1])}），重点防冲动网购与重复订阅即可。`
              : `最新周期日常消费仅占总创收 ${(recurConsRatio*100).toFixed(1)}%（自律度优秀），第一大类目为「${topCat[0]}」（${fmtW(topCat[1])}），维持当前节奏即可。`)
        },
        {
          score: sSav,
          title: savRate < 0.20 ? '抬升真实储蓄率并隔离大额入账' : (savRate < 0.35 ? '巩固储蓄率与资金分层' : '强化超额结余的稳健配置'),
          desc: savRate < 0.20
            ? `最新周期扣沉没后储蓄率仅 ${(savRate*100).toFixed(1)}%（结余 ${fmtW(latestSav)}），建议年终奖/报销 T+1 强制划入独立储蓄账户，先筑牢 12 个月备用金。`
            : (savRate < 0.35
              ? `最新周期扣沉没后储蓄率 ${(savRate*100).toFixed(1)}%（结余 ${fmtW(latestSav)}），建议大额入账 T+1 隔离留存，活期仅留 1–2 个月刚性支出水位。`
              : `最新周期扣沉没后储蓄率达 ${(savRate*100).toFixed(1)}%（结余 ${fmtW(latestSav)}），造血能力很强，超出 12 个月安全垫的部分可按风险偏好分层配置。`)
        },
        {
          score: sDebt,
          title: debtRatio >= 0.30 ? '缓释刚性偿债压力' : (debtRatio > 0 ? '平衡还贷节奏与安全垫' : '保持零刚性负债优势'),
          desc: debtRatio >= 0.30
            ? `最新周期还贷占收入 ${(debtRatio*100).toFixed(1)}%（月均 ${fmtMoney(avgDebtVal)}），压力偏高；务必守住 12 个月备用金跑道，严控新增消费贷并优先置换高息短债。`
            : (debtRatio > 0
              ? `最新周期还贷占收入 ${(debtRatio*100).toFixed(1)}%（月均 ${fmtMoney(avgDebtVal)}），负担可控；低息长贷无需急于提前还清，优先确保高流动性备用金充足。`
              : `最新周期无刚性还贷支出，现金流抗风险弹性极佳，继续保持零高息负债并将月度结余转化为生息资产。`)
        },
        {
          score: sFam,
          title: famRatio >= 0.15 ? '收紧亲友互转累计敞口' : (famRatio > 0 ? '跟踪亲友往来小额垫付' : '保持亲友往来账目清晰'),
          desc: famRatio >= 0.15
            ? `跨年累计亲友互转净流出 ${fmtW(famOutNet)}（占总创收 ${(famRatio*100).toFixed(1)}%），建议单独追踪回款计划并设定转出上限，避免挤占个人备用金。`
            : (famRatio > 0
              ? `跨年累计亲友互转净流出 ${fmtW(famOutNet)}（占总创收 ${(famRatio*100).toFixed(1)}%），敞口可控，保持清晰记账与定期对账即可。`
              : `跨年亲友往来无净流出敞口，外部资金风险可控；固定赡养等沉没支出（最新周期 ${fmtW(latest.sunk)}）按预算平稳执行即可。`)
        }
      ];

      actionCandidates.sort((a, b) => a.score - b.score);
      const actBox = document.getElementById('health-actions'); actBox.replaceChildren();
      actionCandidates.forEach((act, idx) => {
        const card = document.createElement('div');
        card.style.cssText = 'background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:10px;';
        const title = document.createElement('strong');
        title.style.color = col(act.score);
        title.textContent = `P${idx} · ${act.title}`;
        const sub = document.createElement('div');
        sub.className = 'sub';
        sub.style.marginTop = '4px';
        sub.textContent = act.desc;
        card.append(title, sub);
        actBox.appendChild(card);
      });

      // 自动用最新周期「剔除一次性大件后的日常月均消费」初始化跑道测算器（分母不含税费）
      const avgCons = Math.round(((latest.cons - (latest.oneOffCons || 0)) / latest.monthCount) / 200) * 200;
      const avgSunk = Math.round((latest.sunk / latest.monthCount) / 200) * 200;
      const avgDebt = Math.round((latest.debt / latest.monthCount) / 200) * 200;
      let initRigid = avgDebt + avgSunk;
      // 优先使用未结清的周期刚性账单月化合计，避免把已结清贷款摊入当前月度刚性支出
      if (GUARD_INIT && GUARD_INIT.summary && Array.isArray(GUARD_INIT.summary.recurring_bills)) {
        const startYm = (GUARD_INIT.guard && GUARD_INIT.guard.start_month) || '';
        const activeRigid = GUARD_INIT.summary.recurring_bills
          .filter(b => !b.cancellable && !b.settled && (!b.end_month || !startYm || startYm <= b.end_month))
          .reduce((acc, b) => {
            const amt = Number(b.amount || 0);
            const eq = b.cycle === 'yearly' ? amt / 12 : b.cycle === 'quarterly' ? amt / 3 : amt;
            return acc + eq;
          }, 0);
        initRigid = Math.round(activeRigid / 200) * 200;
      }
      document.getElementById('sim-cons').value = Math.min(15000, Math.max(1500, avgCons));
      document.getElementById('sim-rigid').value = Math.min(25000, Math.max(0, initRigid));
    }

    function updateSim() {
      const rigid = Number(document.getElementById('sim-rigid').value);
      const cons = Number(document.getElementById('sim-cons').value);
      const cash = Number(document.getElementById('sim-cash').value);
      const monthly = rigid + cons;
      const rw = monthly > 0 ? cash / monthly : 0;
      document.getElementById('sim-rigid-val').textContent = `¥${rigid.toLocaleString('zh-CN')} / 月`;
      document.getElementById('sim-cons-val').textContent = `¥${cons.toLocaleString('zh-CN')} / 月`;
      document.getElementById('sim-cash-val').textContent = `¥${(cash / 10000).toFixed(2)}万`;
      document.getElementById('sim-monthly').textContent = `¥${monthly.toLocaleString('zh-CN')}`;
      const elRw = document.getElementById('sim-runway');
      elRw.textContent = `${rw.toFixed(1)} 个月`;
      elRw.style.color = rw >= 12 ? 'var(--success)' : (rw >= 9 ? 'var(--warning)' : 'var(--error)');
    }

    document.querySelectorAll('.btn[data-tab]').forEach(btn => {
      btn.addEventListener('click', () => {
        const t = btn.dataset.tab;
        document.querySelectorAll('.btn[data-tab]').forEach(b => b.classList.toggle('active', b === btn));
        ['trend', 'transfer', 'drilldown', 'health'].forEach(id => {
          document.getElementById(`panel-${id}`).classList.toggle('hidden', id !== t);
        });
      });
    });
    document.getElementById('toggle-extra').addEventListener('change', renderTrend);
    document.getElementById('sim-rigid').addEventListener('input', updateSim);
    document.getElementById('sim-cons').addEventListener('input', updateSim);
    document.getElementById('sim-cash').addEventListener('input', updateSim);

    function renderGuard90d(cashOverride) {
      const box = document.getElementById('guard-rows');
      const winEl = document.getElementById('guard-window');
      if (!GUARD_INIT || !GUARD_INIT.summary) {
        box.replaceChildren();
        return;
      }
      const g = GUARD_INIT.guard;
      const summary = GUARD_INIT.summary;
      const base = summary.burn_baseline || {};
      const floating = Number(base.monthly_floating_rigid_burn || 0);
      const recurringRigid = Number(base.monthly_recurring_rigid_burn || 0);
      const oneMonthRigid = Number(g.one_month_rigid_burn ?? (floating + recurringRigid));
      const bills = summary.recurring_bills || [];

      winEl.textContent = `预测窗口：${g.start_month} ~ ${g.end_month}`;

      const hasCash = cashOverride !== null && cashOverride !== undefined && cashOverride !== '' && !Number.isNaN(Number(cashOverride));
      let minBal = null;
      let minMonth = null;
      let redAlert = false;
      if (hasCash) {
        let bal = Number(cashOverride);
        const proj = g.monthly_projection || [];
        proj.forEach(p => {
          bal -= Number(p.total_outflow || 0);
          if (minBal === null || bal < minBal) {
            minBal = bal;
            minMonth = p.month;
          }
        });
        redAlert = minBal !== null && minBal < oneMonthRigid;
      }

      box.replaceChildren();
      const makeRow = (label, valueText, color, subtle) => {
        const row = document.createElement('div');
        row.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px;align-items:baseline;padding:6px 10px;border-radius:6px;background:var(--bg);border:1px solid var(--border);';
        const k = document.createElement('strong');
        k.style.cssText = 'min-width:152px;font-size:12px;color:var(--muted);';
        k.textContent = label;
        const v = document.createElement('span');
        v.style.cssText = subtle ? 'font-size:12px;color:var(--muted);flex:1;' : 'font-weight:600;flex:1;';
        if (color) v.style.color = color;
        v.textContent = valueText;
        row.append(k, v);
        box.appendChild(row);
      };

      // 第 1 行：最低余额谷底与红灯警告
      if (!hasCash) {
        makeRow('1. 90 天最低余额谷底', '填入可用现金即可开启 90 天防断流测算（或在 CLI 传入 --current-cash <金额>）', 'var(--muted)', false);
      } else {
        const badge = redAlert
          ? ` 🔴 红灯警告（低于 1 个月刚性支出 ${fmtMoney(oneMonthRigid)}）`
          : ` 🟢 安全（高于 1 个月刚性支出 ${fmtMoney(oneMonthRigid)}）`;
        makeRow('1. 90 天最低余额谷底', `${fmtMoney(minBal)}（预计发生于 ${minMonth}）${badge}`, redAlert ? 'var(--error)' : 'var(--success)', false);
      }

      // 第 2 行：90 天内即将到期的大额周期账单清单
      const major = g.upcoming_major_bills || [];
      const majorText = major.length > 0
        ? major.slice(0, 6).map(b => `${b.month} ${b.name} ${fmtMoney(b.amount)}`).join('；')
        : '暂无识别到的 90 天内大额固定周期账单';
      makeRow('2. 即将到期大额周期账单', majorText, major.length > 0 ? 'var(--fg)' : 'var(--muted)', false);

      // 第 3 行：可暂停订阅清单与月省金额
      const subs = g.cancellable_subscriptions || [];
      const saveAmt = Number(g.cancellable_monthly_saving || 0);
      const subsText = subs.length > 0
        ? `全部停掉每月可省 ${fmtMoney(saveAmt)}（${subs.slice(0, 6).map(s => `${s.name} ${fmtMoney(s.monthly_saving)}/月`).join('、')}）`
        : '暂无识别到的可暂停周期订阅';
      makeRow('3. 可暂停订阅清单', subsText, subs.length > 0 ? 'var(--primary)' : 'var(--muted)', false);

      // 第 4 行：口径声明
      makeRow('4. 口径声明', `${g.formula_note}（当前基线：日常浮动刚需 ${fmtMoney(floating)}/月 + 周期刚需月化 ${fmtMoney(recurringRigid)}/月，共识别 ${bills.length} 项周期账单）`, null, true);
    }

    const guardInput = document.getElementById('guard-cash-input');
    if (GUARD_INIT && GUARD_INIT.guard && GUARD_INIT.guard.current_cash !== null && GUARD_INIT.guard.current_cash !== undefined) {
      guardInput.value = GUARD_INIT.guard.current_cash;
    }
    guardInput.addEventListener('input', () => renderGuard90d(guardInput.value));

    renderTrend(); renderTransfer(); renderDrilldown(); renderHealth(); updateSim();
    renderGuard90d(guardInput.value);
  </script>
</body>
</html>
"""


def _load_or_build_finance_summary(root_dir, csv_list, rules, summary_path=None):
    """优先读取已有且未过期的 finance_summary.json；缺失或过期时基于最新年度明细账即时计算。"""
    _, latest_csv = csv_list[-1]
    threshold = get_one_off_threshold(rules)
    rows = []
    latest_csv_end = ''
    with open(latest_csv, 'r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        has_tier_col = '刚性层级' in fieldnames
        has_one_off_col = '一次性大件' in fieldnames
        for r in reader:
            row_date = r['记账日期'].strip()
            if row_date > latest_csv_end:
                latest_csv_end = row_date
            scope = r['归属口径'].strip()
            cat1 = r['一级分类'].strip()
            cat2 = r['二级分类'].strip()
            direction = r['收支方向'].strip()
            amount = Decimal(r['金额(元)'].strip())
            tier = r.get('刚性层级', '').strip() if has_tier_col else ''
            one_off = r.get('一次性大件', '').strip() if has_one_off_col else ''
            if scope == '真实消费' and (not tier or not one_off):
                looked_tier, looked_rec = lookup_rule_meta(rules, cat1, cat2)
                if not tier:
                    tier = looked_tier
                if not one_off:
                    one_off = compute_one_off(scope, direction, amount, cat1, cat2, looked_rec, threshold)
            rows.append({
                'date': row_date,
                'month': r['月份'].strip(),
                'source': r['账单来源'].strip(),
                'scope': scope,
                'cat1': cat1,
                'cat2': cat2,
                'direction': direction,
                'amount': amount,
                'net': Decimal(r['净影响(元)'].strip()),
                'counterparty': r['交易对方'].strip(),
                'item': r['商品/摘要'].strip(),
                'tier': tier,
                'one_off': one_off or '否',
            })

    candidate = summary_path or os.path.join(root_dir, 'finance_summary.json')
    if os.path.isfile(candidate):
        try:
            with open(candidate, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and 'burn_baseline' in loaded and 'recurring_bills' in loaded:
                loaded_end = str((loaded.get('period') or {}).get('end') or '').strip()
                is_stale = bool(latest_csv_end and (not loaded_end or loaded_end < latest_csv_end))
                if not is_stale:
                    return loaded
                if summary_path:
                    print(
                        f"⚠ 显式指定的 {candidate}（截止 {loaded_end or '未知'}）早于最新年度 CSV（截止 {latest_csv_end}），"
                        "仍按指定文件加载"
                    )
                    return loaded
                print(
                    f"⚠ 检测到 {candidate} 已过期（截止 {loaded_end or '未知'} < 最新 CSV 截止 {latest_csv_end}），"
                    "已自动回退基于最新年度 CSV 即时重算（不含银行期末勾稽余额；重跑最新年份 run_analysis.py 可补齐）"
                )
        except (OSError, json.JSONDecodeError):
            pass

    return build_finance_summary(rows, settled_recurring=rules.get('settled_recurring'))


def main():
    """扫描目标目录所有年度明细账 CSV 并生成自包含离线交互式 Dashboard HTML。"""
    parser = argparse.ArgumentParser(description='Bill Doctor：生成离线个人财务健康度 Dashboard HTML')
    parser.add_argument('--root', default=os.getcwd(),
                        help='存放 合并财务明细账_YYYY.csv 的数据目录（默认当前工作目录）')
    parser.add_argument('--out', default=None, help='输出 HTML 路径（默认 <root>/finance_dashboard.html）')
    parser.add_argument('--summary', default=None,
                        help='可选：指定 finance_summary.json 路径（默认自动读取 <root>/finance_summary.json 或即时计算）')
    parser.add_argument('--current-cash', type=float, default=None,
                        help='当前可用高流动性现金（元），可选；未传时看板提示手动填入，不报错')
    args = parser.parse_args()

    out_path = args.out or os.path.join(args.root, 'finance_dashboard.html')
    csv_list = _discover_yearly_csvs(args.root)
    if not csv_list:
        raise FileNotFoundError(f"未在 {args.root} 找到任何 合并财务明细账_YYYY.csv 文件")

    rules = _load_fallback_rules(args.root)
    data = [_aggregate_year(y, p, rules=rules) for y, p in csv_list]
    finance_summary = _load_or_build_finance_summary(args.root, csv_list, rules, summary_path=args.summary)
    guard_90d = compute_90d_cashflow_guard(finance_summary, current_cash=args.current_cash)

    payload = json.dumps(data, ensure_ascii=False).replace('</', '<\\/')
    guard_payload = json.dumps({'summary': finance_summary, 'guard': guard_90d}, ensure_ascii=False).replace('</', '<\\/')
    html = (
        HTML_TEMPLATE
        .replace('__FINANCE_DATA_JSON__', payload)
        .replace('__GUARD_90D_JSON__', guard_payload)
    )

    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(html)
    print(f"已生成离线 Dashboard: {out_path}（聚合 {len(data)} 个年度：{[d['label'] for d in data]}）")


if __name__ == '__main__':
    main()
