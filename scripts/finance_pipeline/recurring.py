"""周期性固定账单挖掘、防重复扣减基线计算、finance_summary.json 构建与 90 天防断流测算。"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from statistics import median


# 周期账单识别口径：仅覆盖真实生活支出、刚性还贷与固定沉没成本
_ELIGIBLE_SCOPES = frozenset({'真实消费', '债务偿还', '沉没成本(亲友转出)'})
_RIGID_TIERS = frozenset({'基础刚需', '契约保障'})
# 单年账本中允许按 1 次历史命中识别为中置信度年付账单的典型刚性类目
_SINGLE_YEAR_ANNUAL_CAT2 = frozenset({'健康险', '寿险与意外险', '车险'})
_SINGLE_YEAR_ANNUAL_MIN_AMOUNT = Decimal('500')

# 交易对方清洗正则：去掉支付渠道前缀、括号尾号与长数字订单后缀
_PREFIX_RE = re.compile(r'^(?:支付宝|财付通|微信支付|银联|网联|快捷支付|云闪付)[-—_:：/\s]+')
_PAREN_RE = re.compile(r'[（(][^）)]{1,24}[）)]')
_LONG_DIGITS_RE = re.compile(r'\d{4,}')
_LOAN_ACCT_RE = re.compile(r'(\d{6,})')
_SPACE_RE = re.compile(r'\s+')


def _to_decimal(val) -> Decimal:
    """将数字或字符串安全转为 Decimal。"""
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val).strip())


def _round2(val: Decimal) -> float:
    """将 Decimal 四舍五入保留两位小数并转为 float，供 JSON 序列化使用。"""
    return float(val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def _normalize_row(row: dict) -> dict:
    """兼容内存记录字典与 CSV DictReader 行，统一转为内部标准字段。"""
    if 'date' in row and 'scope' in row:
        return {
            'date': str(row['date']).strip(),
            'month': str(row.get('month') or str(row['date'])[:7]).strip(),
            'source': str(row.get('source', '')).strip(),
            'scope': str(row['scope']).strip(),
            'cat1': str(row.get('cat1', '')).strip(),
            'cat2': str(row.get('cat2', '')).strip(),
            'direction': str(row.get('direction', '')).strip(),
            'amount': _to_decimal(row['amount']),
            'net': _to_decimal(row['net']),
            'counterparty': str(row.get('counterparty', '')).strip(),
            'item': str(row.get('item', '')).strip(),
            'tier': str(row.get('tier', '')).strip(),
            'one_off': str(row.get('one_off', '否')).strip() or '否',
        }
    return {
        'date': str(row.get('记账日期', '')).strip(),
        'month': str(row.get('月份', '')).strip(),
        'source': str(row.get('账单来源', '')).strip(),
        'scope': str(row.get('归属口径', '')).strip(),
        'cat1': str(row.get('一级分类', '')).strip(),
        'cat2': str(row.get('二级分类', '')).strip(),
        'direction': str(row.get('收支方向', '')).strip(),
        'amount': _to_decimal(row.get('金额(元)', '0')),
        'net': _to_decimal(row.get('净影响(元)', '0')),
        'counterparty': str(row.get('交易对方', '')).strip(),
        'item': str(row.get('商品/摘要', '')).strip(),
        'tier': str(row.get('刚性层级', '')).strip(),
        'one_off': str(row.get('一次性大件', '否')).strip() or '否',
    }


def normalize_counterparty(cp: str, item: str = '', scope: str = '', cat1: str = '', cat2: str = '') -> tuple[str, str]:
    """归一化交易对方，返回 (分组键, 友好展示名)。"""
    if scope == '债务偿还':
        label = cat2 or '刚性还贷'
        raw_cp = (cp or '').strip()
        acct_match = _LOAN_ACCT_RE.search(raw_cp)
        if acct_match:
            acct = acct_match.group(1)
            # 按贷款账号区分同一二级类目下的多笔并行贷款，展示名仅保留后 4 位脱敏标识
            return (f'debt::{label}::{acct}', f'{label}({acct[-4:]})')
        cp_clean = _SPACE_RE.sub(' ', _PREFIX_RE.sub('', raw_cp)).strip(' -_/·:：').lower()
        key = f'debt::{label}::{cp_clean}' if cp_clean else f'debt::{label}'
        return (key, label)
    if scope == '沉没成本(亲友转出)':
        label = f'固定赡养-{cat2}' if cat2 else '固定赡养'
        return (f'sunk::{cat2 or label}', label)

    raw = (cp or item or cat2 or cat1 or '未知商户').strip()
    cleaned = _PREFIX_RE.sub('', raw)
    cleaned = _PAREN_RE.sub('', cleaned)
    cleaned = _LONG_DIGITS_RE.sub('', cleaned)
    cleaned = _SPACE_RE.sub(' ', cleaned).strip(' -_/·:：')
    if not cleaned:
        cleaned = raw
    display = cleaned[:36]
    key = f'cons::{cleaned.lower()}'
    return (key, display)


def _select_stable_amount_cluster(entries: list[dict], tolerance: float = 0.15) -> list[dict]:
    """从同一商户的历史记录中挑选金额相对中位数在容差内的稳定主簇，避免偶发大额消费污染。"""
    if len(entries) <= 1:
        return list(entries)
    amounts = [float(e['amount']) for e in entries]
    # 尝试以每个出现金额为锚，选出命中数最多、波动最小的主簇
    best_cluster: list[dict] = []
    best_spread = float('inf')
    for anchor in set(amounts):
        if anchor <= 0:
            continue
        cluster = [e for e in entries if abs(float(e['amount']) - anchor) / anchor <= tolerance]
        if not cluster:
            continue
        c_amts = [float(e['amount']) for e in cluster]
        med = median(c_amts)
        spread = max(abs(a - med) / med for a in c_amts) if med > 0 else 0.0
        if len(cluster) > len(best_cluster) or (len(cluster) == len(best_cluster) and spread < best_spread):
            best_cluster = cluster
            best_spread = spread
    return best_cluster


def _classify_cycle(cluster: list[dict], span_days: int) -> tuple[str | None, list[int], int | None, str]:
    """基于相邻间隔天数与金额波动度判定周期类型 (monthly/quarterly/yearly) 及置信度。"""
    ordered = sorted(cluster, key=lambda e: e['dt'])
    # 同一天多笔只保留日期序列用于间隔计算
    unique_dates = []
    for e in ordered:
        if not unique_dates or unique_dates[-1] != e['dt']:
            unique_dates.append(e['dt'])

    amounts = [float(e['amount']) for e in ordered]
    med_amt = median(amounts)
    max_dev = max(abs(a - med_amt) / med_amt for a in amounts) if med_amt > 0 else 1.0
    due_day = int(round(median([d.day for d in unique_dates])))
    due_day = max(1, min(28, due_day))

    if len(unique_dates) >= 2:
        deltas = [(unique_dates[i] - unique_dates[i - 1]).days for i in range(1, len(unique_dates))]
        med_delta = median(deltas)

        # 1. 月付：至少 3 期且覆盖 >=3 个不同月份，中位间隔在 25~36 天
        distinct_ym = {(d.year, d.month) for d in unique_dates}
        monthly_hits = sum(1 for d in deltas if 24 <= d <= 37 or 56 <= d <= 65)
        if len(distinct_ym) >= 3 and 24 <= med_delta <= 37 and (monthly_hits / len(deltas)) >= 0.6:
            conf = 'high' if (len(distinct_ym) >= 3 and max_dev <= 0.10) else 'medium'
            return ('monthly', list(range(1, 13)), due_day, conf)

        # 2. 季付：至少 2 期，中位间隔 80~105 天
        quarterly_hits = sum(1 for d in deltas if 75 <= d <= 110)
        if len(unique_dates) >= 2 and 78 <= med_delta <= 108 and (quarterly_hits / len(deltas)) >= 0.7:
            anchor_month = unique_dates[-1].month
            due_months = sorted({((anchor_month - 1 + 3 * k) % 12) + 1 for k in range(4)})
            conf = 'high' if (len(unique_dates) >= 3 and max_dev <= 0.10) or (len(unique_dates) >= 2 and max_dev <= 0.05) else 'medium'
            return ('quarterly', due_months, due_day, conf)

        # 3. 年付（跨年多期）：至少 2 期，中位间隔 345~385 天
        yearly_hits = sum(1 for d in deltas if 340 <= d <= 390)
        if len(unique_dates) >= 2 and 345 <= med_delta <= 385 and (yearly_hits / len(deltas)) >= 0.7:
            due_months = sorted({d.month for d in unique_dates})
            conf = 'high' if max_dev <= 0.10 else 'medium'
            return ('yearly', due_months, due_day, conf)

    # 4. 单年账本中对典型年付保单/车险的兜底识别（仅在跨度 <= 400 天且单笔 >= 500 元时触发）
    if len(unique_dates) == 1 and span_days <= 400:
        sample = ordered[0]['row']
        if (
            sample['scope'] == '真实消费'
            and sample['cat2'] in _SINGLE_YEAR_ANNUAL_CAT2
            and ordered[0]['amount'] >= _SINGLE_YEAR_ANNUAL_MIN_AMOUNT
        ):
            d = unique_dates[0]
            return ('yearly', [d.month], max(1, min(28, d.day)), 'medium')

    return (None, [], None, 'medium')


def _is_cancellable(scope: str, cat1: str, rigidity: str) -> bool:
    """判断周期固定账单是否可暂停：订阅/弹性品质=True，房贷/赡养/保险/刚需=False。"""
    if scope in ('债务偿还', '沉没成本(亲友转出)'):
        return False
    if cat1 == '数字订阅与会员':
        return True
    if rigidity in _RIGID_TIERS:
        return False
    return True


def _bill_monthly_equivalent(bill: dict) -> Decimal:
    """将单条周期账单按标准周期折算为月化金额。"""
    amt = _to_decimal(bill['amount'])
    cycle = bill['cycle']
    if cycle == 'monthly':
        return amt
    if cycle == 'quarterly':
        return amt / Decimal('3')
    if cycle == 'yearly':
        return amt / Decimal('12')
    return Decimal('0')


def detect_recurring_bills(records: list[dict], amount_tolerance: float = 0.15) -> tuple[list[dict], set[int]]:
    """从全量清洗明细中自动挖掘月付/季付/年付固定账单，并返回命中的原始行索引集合（用于防重复扣减）。"""
    norm_rows = [_normalize_row(r) for r in records]
    all_dates = []
    for r in norm_rows:
        if r['date']:
            try:
                all_dates.append(datetime.strptime(r['date'], '%Y-%m-%d').date())
            except ValueError:
                continue
    span_days = (max(all_dates) - min(all_dates)).days if len(all_dates) >= 2 else 0

    groups: dict[str, list[dict]] = defaultdict(list)
    display_names: dict[str, str] = {}

    for idx, r in enumerate(norm_rows):
        if r['scope'] not in _ELIGIBLE_SCOPES:
            continue
        if r['net'] >= 0:
            continue
        if r['one_off'] == '是':
            continue
        try:
            dt = datetime.strptime(r['date'], '%Y-%m-%d').date()
        except ValueError:
            continue

        key, disp = normalize_counterparty(
            r['counterparty'], r['item'], r['scope'], r['cat1'], r['cat2']
        )
        groups[key].append({
            'idx': idx,
            'dt': dt,
            'amount': -r['net'],
            'row': r,
        })
        display_names.setdefault(key, disp)

    recurring_bills: list[dict] = []
    matched_indices: set[int] = set()

    for key, entries in groups.items():
        cluster = _select_stable_amount_cluster(entries, tolerance=amount_tolerance)
        cycle, due_months, due_day_est, confidence = _classify_cycle(cluster, span_days)
        if not cycle:
            continue

        sample_row = cluster[-1]['row']
        scope = sample_row['scope']
        if scope == '债务偿还':
            category = sample_row['cat2'] or '债务偿还'
            rigidity = '基础刚需'
        elif scope == '沉没成本(亲友转出)':
            category = '沉没成本(亲友转出)'
            rigidity = '基础刚需'
        else:
            category = sample_row['cat1'] or '其他日常消费'
            rigidity = sample_row['tier'] or '未分层'

        cancellable = _is_cancellable(scope, sample_row['cat1'], rigidity)
        med_amount = Decimal(str(median([float(e['amount']) for e in cluster])))
        distinct_periods = len({(e['dt'].year, e['dt'].month) for e in cluster}) if cycle == 'monthly' else len({e['dt'] for e in cluster})

        bill = {
            'name': display_names[key],
            'amount': _round2(med_amount),
            'cycle': cycle,
            'due_months': due_months,
            'due_day_est': due_day_est,
            'category': category,
            'rigidity': rigidity,
            'cancellable': cancellable,
            'confidence': confidence,
            'evidence_count': distinct_periods,
        }
        recurring_bills.append(bill)
        for e in cluster:
            matched_indices.add(e['idx'])

    # 按月化金额降序排列，便于下游与人工阅读
    recurring_bills.sort(key=lambda b: (-float(_bill_monthly_equivalent(b)), b['name']))
    return recurring_bills, matched_indices


def compute_burn_baseline(
    records: list[dict],
    recurring_bills: list[dict],
    matched_indices: set[int],
    month_count: int,
) -> tuple[dict, dict]:
    """计算防重复扣减后的刚性消耗基线，并返回勾稽校验明细。

    防重复扣减铁律：
    - 凡已被 recurring_bills 命中的历史明细行（idx in matched_indices），必须从日常浮动刚需池中剔除。
    - 刚性支出全集 = 债务偿还 + 沉没成本(亲友转出) + 真实消费(基础刚需/契约保障 且 非一次性大件)。
    """
    norm_rows = [_normalize_row(r) for r in records]
    months_div = Decimal(str(max(month_count, 1)))

    total_rigid_hist = Decimal('0')
    floating_rigid_total = Decimal('0')
    matched_rigid_hist = Decimal('0')

    for idx, r in enumerate(norm_rows):
        is_rigid_row = (
            r['scope'] in ('债务偿还', '沉没成本(亲友转出)')
            or (r['scope'] == '真实消费' and r['tier'] in _RIGID_TIERS and r['one_off'] != '是')
        )
        if not is_rigid_row:
            continue
        outflow = -r['net']
        total_rigid_hist += outflow
        if idx in matched_indices:
            matched_rigid_hist += outflow
        else:
            floating_rigid_total += outflow

    monthly_floating_rigid = max(Decimal('0'), floating_rigid_total) / months_div
    monthly_recurring_rigid = sum(
        (_bill_monthly_equivalent(b) for b in recurring_bills if (not b['cancellable']) and b['rigidity'] in _RIGID_TIERS),
        Decimal('0'),
    )
    monthly_cancellable_subs = sum(
        (_bill_monthly_equivalent(b) for b in recurring_bills if b['cancellable']),
        Decimal('0'),
    )

    baseline = {
        'monthly_floating_rigid_burn': _round2(monthly_floating_rigid),
        'monthly_recurring_rigid_burn': _round2(monthly_recurring_rigid),
        'monthly_cancellable_subscriptions': _round2(monthly_cancellable_subs),
    }

    reconciliation_check = {
        'orig_monthly_rigid_burn': _round2(max(Decimal('0'), total_rigid_hist) / months_div),
        'matched_rigid_hist_monthly': _round2(max(Decimal('0'), matched_rigid_hist) / months_div),
        'calendar_normalization_diff': _round2(monthly_recurring_rigid - (max(Decimal('0'), matched_rigid_hist) / months_div)),
    }
    return baseline, reconciliation_check


def extract_one_off_outliers(records: list[dict]) -> list[dict]:
    """提取被标记为一次性大件（one_off == '是'）的真实消费异常支出清单。"""
    norm_rows = [_normalize_row(r) for r in records]
    outliers = []
    for r in norm_rows:
        if r['scope'] == '真实消费' and r['one_off'] == '是' and r['net'] < 0:
            outliers.append({
                'date': r['date'],
                'amount': _round2(-r['net']),
                'category': r['cat1'],
                'sub_category': r['cat2'],
                'counterparty': r['counterparty'],
                'item': r['item'],
            })
    outliers.sort(key=lambda x: (-x['amount'], x['date']))
    return outliers


def _apply_settled_recurring(recurring_bills: list[dict], settled_recurring: list[dict] | None) -> list[dict]:
    """根据用户配置的 settled_recurring 规则，为已结清/停扣的周期账单打上 end_month/settled 标记。"""
    if not settled_recurring:
        return recurring_bills
    for bill in recurring_bills:
        bname = str(bill.get('name', ''))
        for rule in settled_recurring:
            target = str(rule.get('name', '')).strip()
            if not target:
                continue
            if bname == target or target in bname:
                end_m = str(rule.get('end_month', '')).strip()
                if end_m:
                    bill['end_month'] = end_m
                else:
                    bill['settled'] = True
                note = str(rule.get('note', '')).strip()
                if note:
                    bill['settled_note'] = note
                break
    return recurring_bills


def _is_bill_active_for_month(bill: dict, ym: str) -> bool:
    """判断周期账单在指定预测月份 YYYY-MM 是否仍处于活跃计入状态。"""
    if bill.get('settled'):
        return False
    end_m = str(bill.get('end_month') or '').strip()
    if end_m and ym > end_m:
        return False
    return True


def build_finance_summary(
    records: list[dict],
    cmb_recon: dict | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    generated_at: str | None = None,
    settled_recurring: list[dict] | None = None,
) -> dict:
    """构建下游 lifespan-mock 优先消费的标准化机器可读摘要 finance_summary.json（schema 1.0）。"""
    norm_rows = [_normalize_row(r) for r in records]
    months_set = sorted({r['month'] for r in norm_rows if r['month']})
    month_cnt = max(len(months_set), 1)
    eff_start = start_date or min((r['date'] for r in norm_rows if r['date']), default='')
    eff_end = end_date or max((r['date'] for r in norm_rows if r['date']), default='')

    recurring_bills, matched_indices = detect_recurring_bills(norm_rows)
    _apply_settled_recurring(recurring_bills, settled_recurring)
    burn_baseline, _ = compute_burn_baseline(norm_rows, recurring_bills, matched_indices, month_cnt)
    one_off_outliers = extract_one_off_outliers(norm_rows)

    known_balance = None
    balance_source = '未导入银行借记卡流水'
    if cmb_recon and cmb_recon.get('total_records', 0) > 0 and cmb_recon.get('closing_balance') is not None:
        known_balance = _round2(_to_decimal(cmb_recon['closing_balance']))
        accounts = cmb_recon.get('accounts') or []
        if len(accounts) == 1:
            bank_label = accounts[0].get('bank', '银行')
            balance_source = f'{bank_label}借记卡流水期末勾稽余额'
        elif len(accounts) > 1:
            balance_source = f'已导入 {len(accounts)} 张借记卡流水期末勾稽余额合计'
        else:
            balance_source = '银行借记卡流水期末勾稽余额'

    return {
        'schema_version': '1.0',
        'generated_at': generated_at or date.today().isoformat(),
        'period': {
            'start': eff_start,
            'end': eff_end,
            'months': month_cnt,
        },
        'ending_balance': {
            'known_bank_balance': known_balance,
            'source': balance_source,
            'note': '仅含已导入借记卡，不含未导入理财/现金账户',
        },
        'burn_baseline': burn_baseline,
        'recurring_bills': recurring_bills,
        'one_off_outliers': one_off_outliers,
    }


def _next_ym_list(start_ym: str, count: int = 3) -> list[tuple[str, int]]:
    """从 YYYY-MM 起生成连续 count 个 (YYYY-MM, month_int)。"""
    y, m = int(start_ym[:4]), int(start_ym[5:7])
    out = []
    for i in range(count):
        total_m = (y * 12 + (m - 1)) + i
        ny, nm = divmod(total_m, 12)
        nm += 1
        out.append((f'{ny:04d}-{nm:02d}', nm))
    return out


def _default_guard_start_month() -> str:
    """默认从当前系统月起算，避免历史账单截止日期导致预测窗口过期。"""
    today = date.today()
    return f'{today.year:04d}-{today.month:02d}'


def compute_90d_cashflow_guard(
    finance_summary: dict,
    current_cash: float | Decimal | None = None,
    start_month: str | None = None,
) -> dict:
    """基于 finance_summary.json 执行确定性 90 天防断流测算（向后推 3 个月）。"""
    baseline = finance_summary.get('burn_baseline') or {}
    floating_burn = _to_decimal(baseline.get('monthly_floating_rigid_burn', 0))
    recurring_bills = finance_summary.get('recurring_bills') or []

    period = finance_summary.get('period') or {}
    eff_start_ym = start_month or _default_guard_start_month()
    horizon = _next_ym_list(eff_start_ym, count=3)

    # 仅汇总预测窗口首月仍未结清的周期刚性账单，确保红灯阈值与实际未来支出一致
    active_recurring_rigid = sum(
        (_bill_monthly_equivalent(b) for b in recurring_bills if (not b.get('cancellable')) and _is_bill_active_for_month(b, eff_start_ym)),
        Decimal('0'),
    )
    one_month_rigid_burn = floating_burn + active_recurring_rigid

    upcoming_bills: list[dict] = []
    monthly_projection: list[dict] = []
    running_cash = _to_decimal(current_cash) if current_cash is not None else None

    for ym, m_num in horizon:
        due_this_month = [
            b for b in recurring_bills
            if _is_bill_active_for_month(b, ym) and m_num in (b.get('due_months') or [])
        ]
        rec_out = sum((_to_decimal(b['amount']) for b in due_this_month), Decimal('0'))
        total_out = floating_burn + rec_out

        for b in due_this_month:
            upcoming_bills.append({
                'month': ym,
                'month_num': m_num,
                'name': b['name'],
                'amount': b['amount'],
                'cycle': b['cycle'],
                'category': b['category'],
                'cancellable': bool(b.get('cancellable', False)),
            })

        end_bal = None
        if running_cash is not None:
            running_cash = running_cash - total_out
            end_bal = _round2(running_cash)

        monthly_projection.append({
            'month': ym,
            'floating_rigid_burn': _round2(floating_burn),
            'recurring_due_total': _round2(rec_out),
            'total_outflow': _round2(total_out),
            'ending_balance': end_bal,
        })

    # 90 天内到期大额周期账单清单：优先展示非月付或单笔 >= 500 元的周期账单，按金额降序
    major_upcoming = [
        b for b in upcoming_bills if (not b['cancellable']) and (b['cycle'] != 'monthly' or b['amount'] >= 500)
    ]
    major_upcoming.sort(key=lambda x: (-x['amount'], x['month']))

    cancellable_subs = [b for b in recurring_bills if b.get('cancellable') and _is_bill_active_for_month(b, eff_start_ym)]
    cancellable_monthly_saving = _round2(
        sum((_bill_monthly_equivalent(b) for b in cancellable_subs), Decimal('0'))
    )

    min_balance = None
    min_balance_month = None
    red_alert = False
    status = 'missing_cash'
    if current_cash is not None:
        status = 'ok'
        min_item = min(monthly_projection, key=lambda x: x['ending_balance'])
        min_balance = min_item['ending_balance']
        min_balance_month = min_item['month']
        if _to_decimal(min_balance) < one_month_rigid_burn:
            red_alert = True
            status = 'red_alert'

    period_label = ''
    if period.get('start') and period.get('end'):
        period_label = f"基线样本区间：{period['start']} ~ {period['end']}；"
    return {
        'status': status,
        'start_month': horizon[0][0],
        'end_month': horizon[-1][0],
        'current_cash': _round2(_to_decimal(current_cash)) if current_cash is not None else None,
        'one_month_rigid_burn': _round2(one_month_rigid_burn),
        'min_balance': min_balance,
        'min_balance_month': min_balance_month,
        'red_alert': red_alert,
        'monthly_projection': monthly_projection,
        'upcoming_major_bills': major_upcoming,
        'cancellable_subscriptions': [
            {
                'name': b['name'],
                'amount': b['amount'],
                'cycle': b['cycle'],
                'monthly_saving': _round2(_bill_monthly_equivalent(b)),
            }
            for b in cancellable_subs
        ],
        'cancellable_monthly_saving': cancellable_monthly_saving,
        'formula_note': (
            f'{period_label}'
            '逐月余额 = 上月余额 − 日常浮动刚需月均值(monthly_floating_rigid_burn) − 当月到期周期账单(due_months)；'
            '红灯阈值 = 最低余额 < 1 个月刚性支出。边界：不含未录入现金/理财账户、未来收入入账及突发大额支出。'
        ),
    }
