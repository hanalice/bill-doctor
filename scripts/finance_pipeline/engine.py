"""四账合一清洗、跨账单去重、规则分类与结构化统计引擎。"""

import copy
import csv
import json
import os
from collections import defaultdict
from datetime import datetime
from decimal import Decimal


# 固定允许的一级消费分类集合（保证历史账本跨年可比）
ALLOWED_CAT1 = (
    '居家与水电通信',
    '餐饮与生鲜',
    '医疗健康',
    '日常交通',
    '育儿与教育',
    '人身保险',
    '用车与车险',
    '人情与宴请',
    '旅行与酒店',
    '日用网购与休闲',
    '运动健身',
    '数字订阅与会员',
)

# 规则允许的刚性层级与明细账允许的四值集合
ALLOWED_TIERS = ('基础刚需', '契约保障', '弹性品质')
VALID_RECORD_TIERS = ('基础刚需', '契约保障', '弹性品质', '未分层')

# 非经常性其他收入二级分类（看板关闭非经常性开关时剔除）
NON_RECURRING_OTHER_INCOME_CAT2 = frozenset({'保险理赔', '补贴与津贴', '公积金提取'})

# 个人隐私/专属配置键：存在继承时完全以子配置为准，绝不从基座示例继承
_PERSONAL_OVERRIDE_KEYS = (
    'owner',
    'primary_income',
    'sunk_cost_people',
    'family_transfer_people',
    'other_income_counterparties',
    'gift_allowance_keywords',
    'suspect_merchant_keywords',
    'manual_overrides',
    'settled_recurring',
)

# 顶层通用词库列表：继承时做保序去重并集
_UNION_LIST_KEYS = (
    'internal_transfer_keywords',
    'other_income_summaries',
    'cmb_ignore_summaries',
    'cmb_known_summaries',
    'tax_gov_keywords',
)

# 嵌套字典内的通用词库列表：继承时按子键做保序去重并集
_UNION_NESTED_LIST_KEYS = (
    'investment_keywords',
    'debt_repay_keywords',
    'credit_repay_keywords',
)


def _union_list(base_list, extra_list):
    """对两个列表做保序去重并集。"""
    seen = set()
    out = []
    for item in list(base_list or []) + list(extra_list or []):
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _merge_consumption_rules(base_rules, extra_rules):
    """按 (cat1, cat2) 复合键合并消费规则；子配置仅写 cat1 时默认追加至该 cat1 首条规则。"""
    merged = [copy.deepcopy(r) for r in (base_rules or [])]
    for er in (extra_rules or []):
        c1 = er.get('cat1', '').strip()
        c2 = er.get('cat2', '').strip() if er.get('cat2') else ''
        target = None
        if c2:
            for r in merged:
                if r.get('cat1') == c1 and r.get('cat2') == c2:
                    target = r
                    break
        else:
            for r in merged:
                if r.get('cat1') == c1:
                    target = r
                    break

        if target is not None:
            for lk in ('keywords', 'exclude_keywords', 'exact_categories', 'exact_counterparties'):
                if lk in er or lk in target:
                    target[lk] = _union_list(target.get(lk, []), er.get(lk, []))
            if er.get('case_insensitive'):
                target['case_insensitive'] = True
            if 'tier' in er:
                target['tier'] = er['tier']
            if 'recurring' in er:
                target['recurring'] = bool(er['recurring'])
        else:
            new_rule = copy.deepcopy(er)
            # 插入到同 cat1 最后一条规则之后，保持大类聚集
            insert_idx = len(merged)
            for idx, r in enumerate(merged):
                if r.get('cat1') == c1:
                    insert_idx = idx + 1
            merged.insert(insert_idx, new_rule)
    return merged


def _merge_credit_repay(base_cfg, extra_cfg):
    """合并结构化 credit_sources 与兼容列表字段。"""
    merged = copy.deepcopy(base_cfg or {})
    for sub_k, sub_v in (extra_cfg or {}).items():
        if sub_k == 'credit_sources':
            sources = [copy.deepcopy(s) for s in merged.get('credit_sources', [])]
            idx_by_name = {s.get('name'): i for i, s in enumerate(sources)}
            for es in (sub_v or []):
                name = es.get('name')
                if name in idx_by_name:
                    tgt = sources[idx_by_name[name]]
                    for lk in ('keywords', 'exact_counterparties'):
                        if lk in es or lk in tgt:
                            tgt[lk] = _union_list(tgt.get(lk, []), es.get(lk, []))
                    if 'covered_by' in es:
                        tgt['covered_by'] = es['covered_by']
                else:
                    sources.append(copy.deepcopy(es))
                    idx_by_name[name] = len(sources) - 1
            merged['credit_sources'] = sources
        elif isinstance(sub_v, list):
            merged[sub_k] = _union_list(merged.get(sub_k, []), sub_v)
        else:
            merged[sub_k] = copy.deepcopy(sub_v)
    return merged


def _merge_rules(base, override):
    """将基座规则与个人子配置安全合并：隐私段全覆写，通用词库与消费规则按复合键去重并集。"""
    result = copy.deepcopy(base)
    for k in _PERSONAL_OVERRIDE_KEYS:
        if k in override:
            result[k] = copy.deepcopy(override[k])
    for k in _UNION_LIST_KEYS:
        if k in override:
            result[k] = _union_list(result.get(k, []), override[k])
    for k in _UNION_NESTED_LIST_KEYS:
        if k in override:
            if k == 'credit_repay_keywords':
                result[k] = _merge_credit_repay(result.get(k, {}), override[k])
            else:
                merged_sub = copy.deepcopy(result.get(k, {}))
                for sub_k, sub_v in override[k].items():
                    if isinstance(sub_v, list):
                        merged_sub[sub_k] = _union_list(merged_sub.get(sub_k, []), sub_v)
                    else:
                        merged_sub[sub_k] = copy.deepcopy(sub_v)
                result[k] = merged_sub
    if 'refund_offset_rules' in override:
        base_offsets = list(result.get('refund_offset_rules', []))
        for item in override['refund_offset_rules']:
            if item not in base_offsets:
                base_offsets.append(copy.deepcopy(item))
        result['refund_offset_rules'] = base_offsets
    if 'analysis' in override:
        merged_analysis = copy.deepcopy(result.get('analysis', {}))
        merged_analysis.update(copy.deepcopy(override['analysis']))
        result['analysis'] = merged_analysis
    if 'consumption_rules' in override:
        result['consumption_rules'] = _merge_consumption_rules(
            result.get('consumption_rules', []), override['consumption_rules']
        )
    # 其余自定义扩展键直接保留
    for k, v in override.items():
        if k not in result and k != 'extends':
            result[k] = copy.deepcopy(v)
    result.pop('extends', None)
    return result


def validate_rules(rules):
    """校验合并后的消费规则：强制 (cat1, cat2) 唯一、cat1 属于固定集合且 tier 合法。"""
    seen_pairs = set()
    for idx, r in enumerate(rules.get('consumption_rules', []), start=1):
        c1 = (r.get('cat1') or '').strip()
        c2 = (r.get('cat2') or '').strip()
        tier = (r.get('tier') or '').strip()
        if c1 not in ALLOWED_CAT1:
            raise ValueError(f"consumption_rules 第 {idx} 条规则的一级分类 '{c1}' 不在允许集合内")
        if not c2:
            raise ValueError(f"consumption_rules 第 {idx} 条规则（{c1}）缺少必填字段 cat2")
        if tier not in ALLOWED_TIERS:
            raise ValueError(f"consumption_rules 规则 ({c1}, {c2}) 的 tier '{tier}' 非法，必须为 {ALLOWED_TIERS} 之一")
        key = (c1, c2)
        if key in seen_pairs:
            raise ValueError(f"consumption_rules 存在重复的 (cat1, cat2) 规则: {key}")
        seen_pairs.add(key)
        has_matcher = any(r.get(k) for k in ('keywords', 'exact_categories', 'exact_counterparties'))
        if not has_matcher:
            raise ValueError(f"consumption_rules 规则 ({c1}, {c2}) 至少需要配置 keywords / exact_categories / exact_counterparties 之一")


def _strip_comment_keys(obj):
    """递归过滤配置对象中以 _ 开头的说明/注释键，避免污染运行时规则。"""
    if isinstance(obj, dict):
        return {k: _strip_comment_keys(v) for k, v in obj.items() if not k.startswith('_')}
    if isinstance(obj, list):
        return [_strip_comment_keys(item) for item in obj]
    return obj


def _load_rules_raw(config_path):
    """递归加载配置并合并基座（不执行最终校验，便于子配置补齐字段后再校验）。"""
    with open(config_path, 'r', encoding='utf-8') as f:
        cfg = _strip_comment_keys(json.load(f))

    extends = cfg.get('extends')
    if not extends:
        return cfg

    if extends == 'base':
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
        base_path = os.path.join(repo_root, 'config', 'rules.base.json')
    else:
        base_path = extends if os.path.isabs(extends) else os.path.normpath(
            os.path.join(os.path.dirname(os.path.abspath(config_path)), extends)
        )

    base_cfg = _load_rules_raw(base_path)
    return _merge_rules(base_cfg, cfg)


def load_rules(config_path):
    """加载个人财务分类与归属规则配置 JSON，支持通过 extends 继承 bill-doctor 通用基座并执行校验。"""
    merged = _load_rules_raw(config_path)
    validate_rules(merged)
    return merged


def _in_range(date_str, start_date=None, end_date=None):
    """判断 YYYY-MM-DD 日期字符串是否落在指定闭区间内。"""
    if start_date and date_str < start_date:
        return False
    if end_date and date_str > end_date:
        return False
    return True


def _days_diff(d1_str, d2_str):
    """计算两个 YYYY-MM-DD 日期之间的绝对天数差，避免跨月数值相减误差。"""
    d1 = datetime.strptime(d1_str, '%Y-%m-%d')
    d2 = datetime.strptime(d2_str, '%Y-%m-%d')
    return abs((d1 - d2).days)


def _match_person(cp, people_list):
    """根据交易对方文本匹配人员配置项，命中则返回规范姓名。"""
    for item in people_list:
        if any(k in cp for k in item['keywords']):
            return item['name']
    return None


def classify_consumption_detail(rules, source, cat, cp, item, remark=''):
    """依据配置规则将消费或往来记录归类为 (一级分类, 二级分类, 刚性层级, 是否经常性)。"""
    text = f"{cat} {cp} {item} {remark}"
    text_u = text.upper()

    # 1. 待核实大额经营码
    if any(k in cp for k in rules.get('suspect_merchant_keywords', [])):
        return ('待核实大额经营码', f"{cp}(疑似额度周转)", '', False)

    # 2. 沉没成本亲友
    sunk_name = _match_person(cp, rules.get('sunk_cost_people', []))
    if sunk_name:
        return ('沉没成本-亲友转出', sunk_name, '', False)

    # 3. 人情与宴请（亲友零花/红包统一归口）
    if any(k in cp for k in rules.get('gift_allowance_keywords', [])):
        return ('人情与宴请', '红包与随礼', '契约保障', False)

    # 4. 亲友互转
    fam_name = _match_person(cp, rules.get('family_transfer_people', []))
    if fam_name:
        return ('亲友往来(互转)', fam_name, '', False)

    # 4.5 内部账户互转（如网商银行、零钱通等）
    if any(k in text for k in rules.get('internal_transfer_keywords', [])):
        return ('内部账户互转', '网商银行/零钱通互转', '', False)

    # 4.6 税费与政务（非消费独立隔离：个税补税、社保/医保缴费、行政罚款等）
    if any(k in text for k in rules.get('tax_gov_keywords', [])):
        return ('税费与政务', '个税/社保/政务缴费', '', False)

    # 5. 常规消费分类（按配置顺序优先匹配，支持 exclude_keywords 防止跨类目误吸）
    for rule in rules.get('consumption_rules', []):
        excl_kws = rule.get('exclude_keywords', [])
        if excl_kws:
            if rule.get('case_insensitive'):
                if any(k.upper() in text_u for k in excl_kws):
                    continue
            else:
                if any(k in text for k in excl_kws):
                    continue
        exact_cats = rule.get('exact_categories', [])
        exact_cps = rule.get('exact_counterparties', [])
        if exact_cats or exact_cps:
            if cat in exact_cats or cp in exact_cps:
                return (rule['cat1'], rule['cat2'], rule.get('tier', '未分层'), bool(rule.get('recurring', False)))
        keywords = rule.get('keywords', [])
        if keywords:
            if rule.get('case_insensitive'):
                if any(k.upper() in text_u for k in keywords):
                    return (rule['cat1'], rule['cat2'], rule.get('tier', '未分层'), bool(rule.get('recurring', False)))
            else:
                if any(k in text for k in keywords):
                    return (rule['cat1'], rule['cat2'], rule.get('tier', '未分层'), bool(rule.get('recurring', False)))

    return ('其他日常消费', '零星商户', '未分层', False)


def classify_consumption(rules, source, cat, cp, item, remark=''):
    """兼容接口：返回 (一级分类, 二级分类)。"""
    cat1, cat2, _, _ = classify_consumption_detail(rules, source, cat, cp, item, remark)
    return (cat1, cat2)


def lookup_rule_meta(rules, cat1, cat2=''):
    """按 (cat1, cat2) 回查规则的 (刚性层级, 是否经常性)；未找到返回 ('未分层', False)。"""
    for rule in rules.get('consumption_rules', []):
        if rule.get('cat1') == cat1 and (not cat2 or rule.get('cat2') == cat2):
            return (rule.get('tier', '未分层'), bool(rule.get('recurring', False)))
    if cat2:
        for rule in rules.get('consumption_rules', []):
            if rule.get('cat1') == cat1:
                return (rule.get('tier', '未分层'), bool(rule.get('recurring', False)))
    return ('未分层', False)


def get_one_off_threshold(rules):
    """读取一次性大件金额阈值（默认 3000 元）。"""
    val = (rules.get('analysis') or {}).get('one_off_threshold', 3000)
    return Decimal(str(val))


def compute_one_off(scope, direction, amount, cat1, cat2, recurring, threshold):
    """按规格 §7.3 判定是否为一次性大件：返回 '是' 或 '否'。"""
    if scope != '真实消费' or direction != '支出':
        return '否'
    if recurring or cat2 == '他行信用卡还款(明细未导入)':
        return '否'
    return '是' if Decimal(str(amount)) >= Decimal(str(threshold)) else '否'


def match_refund_offset(rules, text):
    """按 refund_offset_rules 配置匹配返现/退款冲销规则，替代硬编码商户特判。"""
    text_u = text.upper()
    for rule in rules.get('refund_offset_rules', []):
        excl_kws = rule.get('exclude_keywords', [])
        if any(k.upper() in text_u for k in excl_kws):
            continue
        if any(k.upper() in text_u for k in rule.get('keywords', [])):
            cat1 = rule['cat1']
            cat2 = rule['cat2']
            tier, _ = lookup_rule_meta(rules, cat1, cat2)
            return (cat1, cat2, tier)
    return None


def _prev_ym(ym):
    """计算 YYYY-MM 的上一个月字符串。"""
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"


def _match_credit_source(repay_cfg, summary, cp):
    """匹配结构化 credit_sources；命中返回源配置字典，否则兼容旧字段返回默认对象或 None。"""
    text = f"{summary} {cp}"
    for src in repay_cfg.get('credit_sources', []):
        if cp in src.get('exact_counterparties', []) or any(k in text for k in src.get('keywords', [])):
            return src
    if (
        summary in repay_cfg.get('cmb_summaries', [])
        or any(k in cp for k in repay_cfg.get('cmb_counterparties', []))
        or cp in repay_cfg.get('exact_counterparties', [])
    ):
        return {'name': cp[:12] or summary, 'covered_by': None}
    return None


def _is_credit_source_covered(src, pay_date, pay_month, cc_covered_yms, alipay_range, wechat_range):
    """按规格 §5.3 判断该信用来源的消费明细是否已被本次导入的账单覆盖。"""
    covered_by = src.get('covered_by')
    if not covered_by:
        return False
    if covered_by.startswith('cc_statement:'):
        bank = covered_by.split(':', 1)[1].strip()
        return (bank, pay_month) in cc_covered_yms or (bank, _prev_ym(pay_month)) in cc_covered_yms
    if covered_by == 'alipay':
        return bool(alipay_range) and alipay_range[0] <= pay_date <= alipay_range[1]
    if covered_by == 'wechat':
        return bool(wechat_range) and wechat_range[0] <= pay_date <= wechat_range[1]
    return False


def _classify_other_income_cat2(cp, item='', summary='', other_inc_cps=None):
    """将其他收入统一归入 §5.5 规定的 7 个标准二级分类。"""
    text = f"{cp} {item} {summary}"
    if '公积金' in text:
        return '公积金提取'
    if any(k in text for k in ('生育津贴', '医保基金', '医疗保险', '代发养老金', '政府补贴', '补贴', '津贴', '退税')):
        return '补贴与津贴'
    if any(k in text for k in ('保险理赔', '退保', '保单退费', '人寿', '寿险', '理赔', '保险')):
        return '保险理赔'
    if any(k in text for k in ('转账退回', '未收退回', '退还')):
        return '转账退回'
    if (other_inc_cps and any(k in cp for k in other_inc_cps)) or any(k in text for k in ('报销', '返现', '退费', '饭卡', '鼓励金')):
        return '报销与返现'
    if any(k in text for k in ('结息', '付息', '利息', '分红', '收益', '理财')):
        return '利息与理财收益'
    return '红包与零星收款'


def _resolve_expense_scope(cat1):
    """根据一级分类确定资金归属口径，隔离非消费项（税费/互转/沉没/待核实）。"""
    if cat1 == '待核实大额经营码':
        return '待核实(疑似周转)'
    if cat1 == '内部账户互转':
        return '内部互转'
    if cat1 == '税费与政务':
        return '税费与政务'
    if '沉没成本' in cat1:
        return '沉没成本(亲友转出)'
    if '互转' in cat1:
        return '亲友互转'
    return '真实消费'


def _collect_owner_debit_cards(owner):
    """提取配置中本人全部储蓄卡尾号与标签映射（向下兼容单卡 debit_card_last4 与多卡 debit_cards）。"""
    cards = []
    seen = set()
    for item in owner.get('debit_cards', []):
        last4 = str(item.get('last4', '')).strip()
        if last4 and last4 not in seen:
            seen.add(last4)
            cards.append((last4, item.get('label') or f'储蓄卡({last4})'))
    legacy_last4 = str(owner.get('debit_card_last4', '')).strip()
    if legacy_last4 and legacy_last4 not in seen:
        seen.add(legacy_last4)
        cards.append((legacy_last4, owner.get('debit_card_label') or f'储蓄卡({legacy_last4})'))
    return cards


def merge_four_way(cmb, alipay, wechat, cc_all, rules, start_date=None, end_date=None):
    """将多银行借记卡、支付宝、微信、信用卡四账合并，执行去重、防重标记与归属打标。"""
    owner = rules['owner']
    owner_name = owner['name']
    owner_cards = _collect_owner_debit_cards(owner)
    card_last4_list = [c[0] for c in owner_cards]
    card_label_by_last4 = {c[0]: c[1] for c in owner_cards}
    default_card_label = owner.get('debit_card_label') or (owner_cards[0][1] if owner_cards else '本人储蓄卡')

    primary_cfg = rules['primary_income']
    sunk_people = rules.get('sunk_cost_people', [])
    fam_people = rules.get('family_transfer_people', [])
    inv_cfg = rules['investment_keywords']
    debt_cfg = rules.get('debt_repay_keywords', {'cmb_summaries': ['个贷交易'], 'cmb_counterparties': []})
    repay_cfg = rules['credit_repay_keywords']
    other_inc_summaries = set(rules.get('other_income_summaries', []))
    ignore_summaries = set(rules.get('cmb_ignore_summaries', []))
    one_off_threshold = get_one_off_threshold(rules)

    # 统计已导入的信用卡账单覆盖年月及微/支日期区间，用于 §5.3 信用还款覆盖判定
    cc_covered_yms = set()
    for r in cc_all:
        ym = r.get('stmt_ym') or r.get('month')
        bank = r.get('bank_name') or '招商银行'
        if ym:
            cc_covered_yms.add((bank, ym))
    ap_dates = [r['date'] for r in alipay if r.get('date')]
    wx_dates = [r['date'] for r in wechat if r.get('date')]
    alipay_range = (min(ap_dates), max(ap_dates)) if ap_dates else None
    wechat_range = (min(wx_dates), max(wx_dates)) if wx_dates else None
    uncovered_credit_repayments = []

    unified = []

    # 构造微/支走本人任一储蓄卡扣款的去重池（保留全量用于跨日边界匹配）
    ap_wx_debit_pool = []
    for r in alipay:
        if r['direction'] == '支出':
            matched_last4 = next((l4 for l4 in card_last4_list if l4 in r['method']), None)
            if matched_last4:
                ap_wx_debit_pool.append([r['date'], r['amount'], False, matched_last4])
    for r in wechat:
        if r['direction'] == '支出':
            matched_last4 = next((l4 for l4 in card_last4_list if l4 in r['method']), None)
            if matched_last4:
                ap_wx_debit_pool.append([r['date'], r['amount'], False, matched_last4])

    # 1. 支付宝
    for r in alipay:
        if not _in_range(r['date'], start_date, end_date):
            continue
        if r['direction'] == '支出':
            cat1, cat2, tier, recurring = classify_consumption_detail(
                rules, '支付宝', r['category'], r['counterparty'], r['item'], r['remark']
            )
            scope = _resolve_expense_scope(cat1)
            unified.append({
                'source': '支付宝', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '支出',
                'amount': r['amount'], 'net': -r['amount'],
                'method': r['method'], 'counterparty': r['counterparty'],
                'item': r['item'], 'scope': scope, 'remark': r['remark'],
                'tier': tier if scope == '真实消费' else '',
                'recurring': recurring,
            })
        elif r['direction'] == '收入':
            fam_name = _match_person(r['counterparty'], fam_people)
            sunk_name = _match_person(r['counterparty'], sunk_people)
            offset = match_refund_offset(rules, f"{r['category']} {r['counterparty']} {r['item']} {r['remark']}")
            if sunk_name:
                cat1, cat2, scope, tier = '沉没成本-亲友转出', sunk_name, '沉没成本(亲友转出)', ''
            elif fam_name:
                cat1, cat2, scope, tier = '亲友往来(互转)', fam_name, '亲友互转', ''
            elif offset:
                cat1, cat2, tier = offset
                scope = '真实消费'
            else:
                cat1 = '其他收入'
                cat2 = _classify_other_income_cat2(
                    r['counterparty'], r['item'], r['category'], rules.get('other_income_counterparties', [])
                )
                scope, tier = '其他收入', ''
            unified.append({
                'source': '支付宝', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '退款' if offset else '收入',
                'amount': r['amount'], 'net': r['amount'],
                'method': r['method'], 'counterparty': r['counterparty'],
                'item': r['item'], 'scope': scope, 'remark': r['remark'],
                'tier': tier, 'recurring': False,
            })
        elif r['category'] == '退款' or '退款' in r['status'] or '退还' in r['status']:
            if '转账' in r['item'] and r['counterparty'] in ('/', ''):
                unified.append({
                    'source': '支付宝', 'date': r['date'], 'month': r['month'],
                    'cat1': '其他收入', 'cat2': '转账退回', 'direction': '收入',
                    'amount': r['amount'], 'net': r['amount'],
                    'method': r['method'], 'counterparty': r['counterparty'],
                    'item': r['item'], 'scope': '其他收入', 'remark': r['status'],
                    'tier': '', 'recurring': False,
                })
            else:
                cat1, cat2, tier, recurring = classify_consumption_detail(
                    rules, '支付宝', '', r['counterparty'], r['item'], r['remark']
                )
                scope = _resolve_expense_scope(cat1)
                rem = f"{r['status']};退款冲销(支付宝)" if r['status'] else '退款冲销(支付宝)'
                unified.append({
                    'source': '支付宝', 'date': r['date'], 'month': r['month'],
                    'cat1': cat1, 'cat2': cat2, 'direction': '退款',
                    'amount': r['amount'], 'net': r['amount'],
                    'method': r['method'], 'counterparty': r['counterparty'],
                    'item': r['item'], 'scope': scope, 'remark': rem,
                    'tier': tier if scope == '真实消费' else '',
                    'recurring': recurring,
                })

    # 2. 微信
    for r in wechat:
        if not _in_range(r['date'], start_date, end_date):
            continue
        if r['direction'] == '支出':
            cat1, cat2, tier, recurring = classify_consumption_detail(
                rules, '微信', r['category'], r['counterparty'], r['item'], r['remark']
            )
            scope = _resolve_expense_scope(cat1)
            unified.append({
                'source': '微信', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '支出',
                'amount': r['amount'], 'net': -r['amount'],
                'method': r['method'], 'counterparty': r['counterparty'],
                'item': r['item'], 'scope': scope, 'remark': r['status'],
                'tier': tier if scope == '真实消费' else '',
                'recurring': recurring,
            })
        elif r['direction'] == '收入':
            if '退款' in r['status'] or '退还' in r['status']:
                if r['counterparty'] == '/' and '转账' in r['item']:
                    # 微信转账退回不计入真实消费，统一归入 其他收入 / 转账退回
                    unified.append({
                        'source': '微信', 'date': r['date'], 'month': r['month'],
                        'cat1': '其他收入', 'cat2': '转账退回', 'direction': '收入',
                        'amount': r['amount'], 'net': r['amount'],
                        'method': r['method'], 'counterparty': r['counterparty'],
                        'item': r['item'], 'scope': '其他收入', 'remark': r['status'],
                        'tier': '', 'recurring': False,
                    })
                else:
                    cat1, cat2, tier, recurring = classify_consumption_detail(
                        rules, '微信', r['category'], r['counterparty'], r['item'], r['remark']
                    )
                    scope = _resolve_expense_scope(cat1)
                    rem = f"{r['status']};退款冲销(微信)" if r['status'] else '退款冲销(微信)'
                    unified.append({
                        'source': '微信', 'date': r['date'], 'month': r['month'],
                        'cat1': cat1, 'cat2': cat2, 'direction': '退款',
                        'amount': r['amount'], 'net': r['amount'],
                        'method': r['method'], 'counterparty': r['counterparty'],
                        'item': r['item'], 'scope': scope, 'remark': rem,
                        'tier': tier if scope == '真实消费' else '',
                        'recurring': recurring,
                    })
            elif _match_person(r['counterparty'], fam_people):
                fam_name = _match_person(r['counterparty'], fam_people)
                unified.append({
                    'source': '微信', 'date': r['date'], 'month': r['month'],
                    'cat1': '亲友往来(互转)', 'cat2': fam_name, 'direction': '收入',
                    'amount': r['amount'], 'net': r['amount'],
                    'method': r['method'], 'counterparty': r['counterparty'],
                    'item': r['item'], 'scope': '亲友互转', 'remark': r['status'],
                    'tier': '', 'recurring': False,
                })
            elif _match_person(r['counterparty'], sunk_people):
                sunk_name = _match_person(r['counterparty'], sunk_people)
                unified.append({
                    'source': '微信', 'date': r['date'], 'month': r['month'],
                    'cat1': '沉没成本-亲友转出', 'cat2': sunk_name, 'direction': '收入',
                    'amount': r['amount'], 'net': r['amount'],
                    'method': r['method'], 'counterparty': r['counterparty'],
                    'item': r['item'], 'scope': '沉没成本(亲友转出)', 'remark': r['status'],
                    'tier': '', 'recurring': False,
                })
            else:
                offset = match_refund_offset(rules, f"{r['category']} {r['counterparty']} {r['item']} {r['remark']}")
                if offset:
                    cat1, cat2, tier = offset
                    unified.append({
                        'source': '微信', 'date': r['date'], 'month': r['month'],
                        'cat1': cat1, 'cat2': cat2, 'direction': '退款',
                        'amount': r['amount'], 'net': r['amount'],
                        'method': r['method'], 'counterparty': r['counterparty'],
                        'item': r['item'], 'scope': '真实消费', 'remark': f"{r['status']};返现冲销",
                        'tier': tier, 'recurring': False,
                    })
                else:
                    cat2 = _classify_other_income_cat2(
                        r['counterparty'], r['item'], r['category'], rules.get('other_income_counterparties', [])
                    )
                    unified.append({
                        'source': '微信', 'date': r['date'], 'month': r['month'],
                        'cat1': '其他收入', 'cat2': cat2, 'direction': '收入',
                        'amount': r['amount'], 'net': r['amount'],
                        'method': r['method'], 'counterparty': r['counterparty'],
                        'item': r['item'], 'scope': '其他收入', 'remark': r['status'],
                        'tier': '', 'recurring': False,
                    })

    # 3. 招行信用卡（仅保留非还款、非支付宝/财付通渠道的直刷与外币消费）
    cc_added = 0
    cc_added_net = Decimal('0')
    for r in cc_all:
        if r['section'] == '还款' or r['amount'] == 0:
            continue
        if r['desc'].startswith('支付宝-') or r['desc'].startswith('财付通-'):
            continue
        if not _in_range(r['date'], start_date, end_date):
            continue
        cat1, cat2, tier, recurring = classify_consumption_detail(
            rules, '招行信用卡', r['section'], r['desc'], r['desc'], r['orig']
        )
        scope = _resolve_expense_scope(cat1)
        is_refund = r['amount'] < 0
        rem = f"账单期:{r['stmt_ym']}(未走微/支直刷)"
        if is_refund:
            rem += ';退款冲销(信用卡)'
        unified.append({
            'source': '招行信用卡(直刷)',
            'date': r['date'],
            'month': r['month'],
            'cat1': cat1,
            'cat2': cat2,
            'direction': '退款' if is_refund else '支出',
            'amount': abs(r['amount']),
            'net': -r['amount'],
            'method': f"招行信用卡({r['card4']})",
            'counterparty': r['desc'],
            'item': f"原币:{r['orig']}",
            'scope': scope,
            'remark': rem,
            'tier': tier if scope == '真实消费' else '',
            'recurring': recurring,
        })
        cc_added += 1
        cc_added_net += r['amount']

    cc_stats = {
        'direct_count': cc_added,
        'direct_net_expense': str(cc_added_net),
    }

    # 4. 银行借记卡流水（支持招商银行、建设银行等多张储蓄卡）
    cmb_deduped_cnt = 0
    for r in cmb:
        if not _in_range(r['date'], start_date, end_date):
            continue
        s = r['summary']
        cp = r['counterparty']
        amt = r['amount']
        bank_name = r.get('bank_name', '招商银行')
        rec_last4 = r.get('card_last4')
        card_label = card_label_by_last4.get(rec_last4) or r.get('card_label') or default_card_label

        if s in ignore_summaries:
            continue

        # 银行快捷/消费类扣款若命中亲友名单，先与微/支储蓄卡扣款池去重，防止通过微/支给亲友转账被双计
        if (
            amt < 0
            and s in ('快捷支付', '银联快捷支付', '银联无卡自助消费', '消费')
            and (_match_person(cp, sunk_people) or _match_person(cp, fam_people))
        ):
            matched_early = False
            for p in ap_wx_debit_pool:
                if (
                    not p[2]
                    and p[1] == -amt
                    and _days_diff(r['date'], p[0]) <= 2
                    and (not rec_last4 or p[3] == rec_last4)
                ):
                    p[2] = True
                    matched_early = True
                    cmb_deduped_cnt += 1
                    break
            if matched_early:
                continue

        # 主业收入（含专属工资摘要、以及命中公司关键字的银行入账/代理付款/代收付）
        if (
            s in primary_cfg['summary_keywords']
            or (
                amt > 0
                and s in ('转账汇款', '汇入汇款', '电子汇入', '代收付', '代理付款', '汇兑')
                and any(k in cp for k in primary_cfg['company_keywords'])
            )
        ):
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '主业收入', 'cat2': primary_cfg['cat2_label'],
                'direction': '收入' if amt > 0 else '支出',
                'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '主业收入', 'remark': ''
            })
            continue

        # 融资借贷
        if s == '个贷放款':
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '融资借贷', 'cat2': '招行个贷放款',
                'direction': '借入', 'amount': amt, 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '融资借贷', 'remark': ''
            })
            continue

        # 刚性债务偿还（房贷 / 车贷 / 消费贷与分期）
        if (
            s in debt_cfg.get('cmb_summaries', [])
            or any(k in cp for k in debt_cfg.get('cmb_counterparties', []))
        ):
            debt_text = f"{s} {cp}"
            if any(k in debt_text for k in debt_cfg.get('mortgage_keywords', ['住房按揭贷款还款', '个人住房贷款还款', '房贷', '按揭'])):
                cat2 = '房贷'
            elif any(k in debt_text for k in debt_cfg.get('car_loan_keywords', ['车贷', '汽车金融', '汽车贷款'])):
                cat2 = '车贷'
            else:
                cat2 = '消费贷与分期'
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '刚性债务偿还', 'cat2': cat2,
                'direction': '支出' if amt < 0 else '收入', 'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '债务偿还', 'remark': ''
            })
            continue

        # 沉没成本亲友
        sunk_name = _match_person(cp, sunk_people)
        if sunk_name:
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '沉没成本-亲友转出', 'cat2': sunk_name,
                'direction': '收入' if amt > 0 else '支出',
                'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '沉没成本(亲友转出)', 'remark': ''
            })
            continue

        # 亲友互转
        fam_name = _match_person(cp, fam_people)
        if fam_name:
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '亲友往来(互转)', 'cat2': fam_name,
                'direction': '收入' if amt > 0 else '支出',
                'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '亲友互转', 'remark': ''
            })
            continue

        # 投资理财申赎（存款类 / 银行理财 / 基金与证券）
        if (
            s in inv_cfg['cmb_summaries']
            or any(k in cp for k in inv_cfg['cmb_counterparties'])
        ):
            if s in ('受托理财申购', '受托理财赎回', '受托理财还本', '理财产品申购', '理财产品赎回'):
                cat2 = '银行理财'
            else:
                cat2 = '基金与证券'
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '投资与理财', 'cat2': cat2,
                'direction': '赎回/转入' if amt > 0 else '申购/转出',
                'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '投资理财变动', 'remark': ''
            })
            continue

        # 定期/大额存单/结构性存款
        if s in inv_cfg['deposit_summaries']:
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '投资与理财', 'cat2': '存款类',
                'direction': '还本' if amt > 0 else '存入',
                'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '投资理财变动', 'remark': ''
            })
            continue

        # 其他收入（按 §5.5 统一归入 7 个标准二级分类）
        other_inc_cps = rules.get('other_income_counterparties', [])
        if (
            s in other_inc_summaries
            or (amt > 0 and any(k in cp for k in other_inc_cps))
            or (('保险' in cp or '公积金' in cp or '医疗保险' in cp or '待处理现金管理业务' in cp) and amt > 0)
        ):
            cat2 = _classify_other_income_cat2(cp, s, s, other_inc_cps)
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '其他收入', 'cat2': cat2,
                'direction': '收入', 'amount': amt, 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '其他收入', 'remark': ''
            })
            continue

        # 信用还款（按 §5.3 覆盖判定：已导入明细则排除，未导入则整笔计入消费并告警）
        credit_src = _match_credit_source(repay_cfg, s, cp)
        if credit_src is not None:
            is_covered = _is_credit_source_covered(
                credit_src, r['date'], r['month'], cc_covered_yms, alipay_range, wechat_range
            )
            if is_covered:
                unified.append({
                    'source': bank_name, 'date': r['date'], 'month': r['month'],
                    'cat1': '信用还款(防重标记)',
                    'cat2': credit_src.get('name') or (s if s in repay_cfg.get('cmb_summaries', []) else cp[:12]),
                    'direction': '还款', 'amount': abs(amt), 'net': amt,
                    'method': card_label, 'counterparty': cp, 'item': s,
                    'scope': '信用还款(明细已展开)',
                    'remark': '避免与微/支/信用卡账单重复计算'
                })
            else:
                src_name = credit_src.get('name') or cp[:12] or s
                uncovered_credit_repayments.append({
                    'date': r['date'],
                    'month': r['month'],
                    'credit_source': src_name,
                    'amount': str(abs(amt)),
                    'counterparty': cp,
                    'item': s,
                })
                unified.append({
                    'source': bank_name, 'date': r['date'], 'month': r['month'],
                    'cat1': '其他日常消费',
                    'cat2': '他行信用卡还款(明细未导入)',
                    'direction': '支出' if amt < 0 else '退款',
                    'amount': abs(amt), 'net': amt,
                    'method': card_label, 'counterparty': cp, 'item': s,
                    'scope': '真实消费',
                    'remark': f'未导入{src_name}账单明细，整笔计入消费以防漏记',
                    'tier': '未分层',
                    'recurring': False,
                })
            continue

        # 内部账户互转（兼容 2020-2021 姓名后带卡号的格式及建行本人他行互转/支付宝微信提现）
        is_owner_cp = (cp == owner_name or cp.startswith(owner_name + ' '))
        is_internal_kw = any(k in cp for k in rules.get('internal_transfer_keywords', []))
        is_alipay_withdraw = (
            '支付宝支付科技' in cp
            or ('支付宝（中国）网络技术有限公司' in cp and s in ('银联代付', '网联收款', '银联入账', '支付机构提现') and amt > 0)
        )
        is_wechat_withdraw = (
            '财付通支付科技' in cp
            and s in ('网联收款', '银联入账', '支付机构提现')
            and amt > 0
        )
        if (
            (is_owner_cp and s in (
                '汇入汇款', '转账汇款', '网联收款', '行内转账转入', '银联代付', '结售汇即时售汇',
                '电子汇入', '跨行转出', '转账存入', '转账支取', '汇兑',
            ))
            or is_alipay_withdraw
            or is_wechat_withdraw
            or is_internal_kw
        ):
            if '支付宝' in cp:
                cat2 = '支付宝提现'
            elif '网商银行' in cp:
                cat2 = '网商银行互转'
            elif '零钱通' in cp or '*钱通' in cp:
                cat2 = '微信零钱通互转'
            elif s == '结售汇即时售汇':
                cat2 = '结售汇(外币互转)'
            elif s == '网联收款' or is_wechat_withdraw:
                cat2 = '微信提现'
            else:
                cat2 = '本人他行互转'
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '内部账户互转', 'cat2': cat2,
                'direction': '转入' if amt > 0 else '转出',
                'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '内部互转', 'remark': ''
            })
            continue

        # 其余银行支出：先与微/支储蓄卡扣款池按金额+2天窗口去重，未命中则作为银行直连消费
        if amt < 0:
            matched = False
            for p in ap_wx_debit_pool:
                if (
                    not p[2]
                    and p[1] == -amt
                    and _days_diff(r['date'], p[0]) <= 2
                    and (not rec_last4 or p[3] == rec_last4)
                ):
                    p[2] = True
                    matched = True
                    cmb_deduped_cnt += 1
                    break
            if matched:
                continue
            cat1, cat2, tier, recurring = classify_consumption_detail(rules, bank_name, s, cp, s)
            scope = _resolve_expense_scope(cat1)
            unified.append({
                'source': f'{bank_name}(直连)', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '支出',
                'amount': -amt, 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': scope, 'remark': '未走微/支的银行直连消费',
                'tier': tier if scope == '真实消费' else '',
                'recurring': recurring,
            })
        else:
            if cp == '微信转账':
                continue
            cat1, cat2, tier, recurring = classify_consumption_detail(rules, bank_name, s, cp, s)
            scope = _resolve_expense_scope(cat1)
            unified.append({
                'source': f'{bank_name}(直连)', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '退款',
                'amount': amt, 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': scope, 'remark': f'退款冲销({bank_name}直连)',
                'tier': tier if scope == '真实消费' else '',
                'recurring': recurring,
            })

    # 应用单笔人工覆写规则（如明确过账、代付等特例，保证重跑幂等）
    for ov in rules.get('manual_overrides', []):
        ov_net = Decimal(str(ov['net'])) if 'net' in ov else None
        for u in unified:
            if ov.get('date') and u['date'] != ov['date']:
                continue
            if ov_net is not None and u['net'] != ov_net:
                continue
            if ov.get('counterparty_contains') and ov['counterparty_contains'] not in u['counterparty']:
                continue
            if 'scope' in ov:
                u['scope'] = ov['scope']
            if 'cat1' in ov:
                u['cat1'] = ov['cat1']
            if 'cat2' in ov:
                u['cat2'] = ov['cat2']
            if 'tier' in ov:
                u['tier'] = ov['tier']
            if 'remark' in ov:
                u['remark'] = ov['remark']
            if u['scope'] == '真实消费' and 'tier' not in ov:
                u['tier'], u['recurring'] = lookup_rule_meta(rules, u['cat1'], u['cat2'])

    # 统一补全第 14 列（刚性层级）与第 15 列（一次性大件），保证全局不变量成立
    for u in unified:
        if u['scope'] == '真实消费':
            tier = u.get('tier', '')
            recurring = u.get('recurring')
            if tier not in VALID_RECORD_TIERS or recurring is None:
                looked_tier, looked_rec = lookup_rule_meta(rules, u['cat1'], u['cat2'])
                if tier not in VALID_RECORD_TIERS:
                    tier = looked_tier
                if recurring is None:
                    recurring = looked_rec
            u['tier'] = tier
            u['one_off'] = compute_one_off(
                u['scope'], u['direction'], u['amount'], u['cat1'], u['cat2'], bool(recurring), one_off_threshold
            )
        else:
            u['tier'] = ''
            u['one_off'] = '否'
        u.pop('recurring', None)

    unified.sort(key=lambda x: (x['date'], x['source']), reverse=True)
    cc_stats['cmb_deduped_with_ap_wx'] = cmb_deduped_cnt
    cc_stats['uncovered_credit_repayments'] = uncovered_credit_repayments
    return unified, cc_stats


def export_csv(unified, out_path):
    """导出 15 列标准 UTF-8 BOM 明细账 CSV（含刚性层级与一次性大件标记）。"""
    with open(out_path, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([
            '记账日期', '月份', '账单来源', '归属口径', '一级分类', '二级分类',
            '收支方向', '金额(元)', '净影响(元)', '支付/收款渠道', '交易对方', '商品/摘要', '备注',
            '刚性层级', '一次性大件'
        ])
        for u in unified:
            writer.writerow([
                u['date'], u['month'], u['source'], u['scope'], u['cat1'], u['cat2'],
                u['direction'], f"{u['amount']:.2f}", f"{u['net']:.2f}",
                u['method'], u['counterparty'], u['item'], u['remark'],
                u.get('tier', ''), u.get('one_off', '否')
            ])


def summarize(unified, cmb_recon, unknown_summaries, cc_stats, start_date, end_date):
    """计算用于撰写财务诊断报告的全部聚合指标与质量检查告警。"""
    by_scope = defaultdict(lambda: {'count': 0, 'in': Decimal('0'), 'out': Decimal('0'), 'net': Decimal('0')})
    for u in unified:
        d = by_scope[u['scope']]
        d['count'] += 1
        if u['net'] >= 0:
            d['in'] += u['net']
        else:
            d['out'] += -u['net']
        d['net'] += u['net']

    sunk_by_person = defaultdict(lambda: {'count': 0, 'in': Decimal('0'), 'out': Decimal('0'), 'net': Decimal('0')})
    for u in unified:
        if u['scope'] == '沉没成本(亲友转出)':
            d = sunk_by_person[u['cat2']]
            d['count'] += 1
            if u['net'] >= 0:
                d['in'] += u['net']
            else:
                d['out'] += -u['net']
            d['net'] += u['net']

    cons_by_cat = defaultdict(lambda: {'count': 0, 'net_expense': Decimal('0')})
    cons_by_tier = defaultdict(Decimal)
    one_off_cons = Decimal('0')
    for u in unified:
        if u['scope'] == '真实消费':
            cons_by_cat[u['cat1']]['count'] += 1
            cons_by_cat[u['cat1']]['net_expense'] += -u['net']
            cons_by_tier[u.get('tier') or '未分层'] += -u['net']
            if u.get('one_off') == '是':
                one_off_cons += -u['net']
    total_cons = sum((v['net_expense'] for v in cons_by_cat.values()), Decimal('0'))

    months = sorted(set(u['month'] for u in unified))
    month_cnt = max(len(months), 1)
    primary_inc = by_scope['主业收入']['net']
    other_inc = by_scope['其他收入']['net']
    total_rev = primary_inc + other_inc
    debt_out = -by_scope['债务偿还']['net']
    sunk_out = -by_scope['沉没成本(亲友转出)']['net']
    tax_out = -by_scope['税费与政务']['net']
    inv_net = -by_scope['投资理财变动']['net']
    fcf = total_rev - total_cons - debt_out - sunk_out - tax_out
    uncovered_cc = cc_stats.get('uncovered_credit_repayments', [])
    monthly = []
    for m in months:
        inc = sum((u['net'] for u in unified if u['month'] == m and u['scope'] == '主业收入'), Decimal('0'))
        debt = sum((-u['net'] for u in unified if u['month'] == m and u['scope'] == '债务偿还'), Decimal('0'))
        cons = sum((-u['net'] for u in unified if u['month'] == m and u['scope'] == '真实消费'), Decimal('0'))
        sunk = sum((-u['net'] for u in unified if u['month'] == m and u['scope'] == '沉没成本(亲友转出)'), Decimal('0'))
        inv_net = sum((-u['net'] for u in unified if u['month'] == m and u['scope'] == '投资理财变动'), Decimal('0'))
        monthly.append({
            'month': m,
            'primary_income': str(inc),
            'debt_repay': str(debt),
            'real_consumption': str(cons),
            'rigid_plus_consumption': str(debt + cons),
            'sunk_cost_net_out': str(sunk),
            'investment_net_in': str(inv_net),
        })

    cons_expenses = [u for u in unified if u['scope'] == '真实消费' and u['net'] < 0]
    cons_expenses.sort(key=lambda x: -x['amount'])
    top20 = [
        {
            'date': u['date'], 'amount': str(u['amount']), 'cat1': u['cat1'],
            'source': u['source'], 'counterparty': u['counterparty'],
            'item': u['item'], 'remark': u['remark']
        }
        for u in cons_expenses[:20]
    ]

    inv_by_org = defaultdict(lambda: {'count': 0, 'buy': Decimal('0'), 'redeem': Decimal('0'), 'net_invest': Decimal('0')})
    for u in unified:
        if u['scope'] == '投资理财变动':
            key = f"{u['cat2']} | {u['counterparty'] or u['item']}"
            d = inv_by_org[key]
            d['count'] += 1
            if u['net'] < 0:
                d['buy'] += -u['net']
                d['net_invest'] += -u['net']
            else:
                d['redeem'] += u['net']
                d['net_invest'] -= u['net']

    loans = [
        {'date': u['date'], 'month': u['month'], 'scope': u['scope'], 'amount': str(u['amount']), 'net': str(u['net']), 'counterparty': u['counterparty']}
        for u in unified if u['scope'] in ('融资借贷', '债务偿还')
    ]

    large_other = [
        {'date': u['date'], 'amount': str(u['amount']), 'source': u['source'], 'counterparty': u['counterparty'], 'item': u['item']}
        for u in cons_expenses if u['cat1'] == '其他日常消费' and u['amount'] >= Decimal('300')
    ]
    suspects = [
        {'date': u['date'], 'amount': str(u['amount']), 'source': u['source'], 'counterparty': u['counterparty'], 'item': u['item']}
        for u in unified if u['scope'] == '待核实(疑似周转)'
    ]

    def _dec_dict(d):
        return {k: {ik: str(iv) if isinstance(iv, Decimal) else iv for ik, iv in v.items()} for k, v in d.items()}

    return {
        'period': {'start_date': start_date, 'end_date': end_date, 'total_rows': len(unified)},
        'reconciliation': cmb_recon,
        'cc_stats': cc_stats,
        'quality_alerts': {
            'unknown_cmb_summaries_count': len(unknown_summaries),
            'unknown_cmb_summaries_sample': [
                {'date': u['date'], 'amount': str(u['amount']), 'raw_rest': u['raw_rest']}
                for u in unknown_summaries[:15]
            ],
            'large_other_consumption_count': len(large_other),
            'large_other_consumption': large_other[:20],
            'suspect_items_count': len(suspects),
            'suspect_items': suspects,
            'uncovered_credit_repayments_count': len(uncovered_cc),
            'uncovered_credit_repayments': uncovered_cc,
        },
        'core_metrics': {
            'total_revenue': str(total_rev),
            'real_consumption': str(total_cons),
            'one_off_consumption': str(one_off_cons),
            'monthly_avg_consumption': str((total_cons / month_cnt).quantize(Decimal('0.01'))),
            'monthly_avg_recurring_consumption': str(((total_cons - one_off_cons) / month_cnt).quantize(Decimal('0.01'))),
            'tax_gov_out': str(tax_out),
            'household_fcf': str(fcf),
            'saving_rate_after_sunk_pct': f"{(fcf / total_rev * 100):.1f}" if total_rev else '0.0',
            'investment_conversion_pct': f"{(inv_net / fcf * 100):.1f}" if fcf > 0 else None,
            'tier_breakdown': [
                {
                    'tier': t,
                    'amount': str(cons_by_tier[t]),
                    'ratio_pct': f"{(cons_by_tier[t] / total_cons * 100):.1f}" if total_cons else '0.0',
                }
                for t in VALID_RECORD_TIERS
            ],
        },
        'overview_by_scope': _dec_dict(by_scope),
        'sunk_cost_by_person': _dec_dict(sunk_by_person),
        'consumption_by_category': {
            'total_net_expense': str(total_cons),
            'items': [
                {
                    'cat1': k,
                    'count': v['count'],
                    'net_expense': str(v['net_expense']),
                    'ratio_pct': f"{(v['net_expense'] / total_cons * 100):.1f}" if total_cons else '0.0'
                }
                for k, v in sorted(cons_by_cat.items(), key=lambda x: -x[1]['net_expense'])
            ]
        },
        'monthly_tracking': monthly,
        'top20_consumption': top20,
        'investments_by_org': _dec_dict(inv_by_org),
        'loans': loans,
    }
