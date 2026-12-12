"""四账合一清洗、跨账单去重、规则分类与结构化统计引擎。"""

import copy
import csv
import json
import os
from collections import defaultdict
from datetime import datetime
from decimal import Decimal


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
    """以基座消费规则顺序为底，将子配置中同名 cat1 的关键词并集追加，新 cat1 追加至末尾。"""
    merged = [copy.deepcopy(r) for r in (base_rules or [])]
    idx_by_cat1 = {r['cat1']: i for i, r in enumerate(merged)}
    for er in (extra_rules or []):
        c1 = er['cat1']
        if c1 in idx_by_cat1:
            target = merged[idx_by_cat1[c1]]
            for lk in ('keywords', 'exclude_keywords', 'exact_categories', 'exact_counterparties'):
                if lk in er or lk in target:
                    target[lk] = _union_list(target.get(lk, []), er.get(lk, []))
            if er.get('case_insensitive'):
                target['case_insensitive'] = True
        else:
            merged.append(copy.deepcopy(er))
            idx_by_cat1[c1] = len(merged) - 1
    return merged


def _merge_rules(base, override):
    """将基座规则与个人子配置安全合并：隐私段全覆写，通用词库与消费大类做去重并集。"""
    result = copy.deepcopy(base)
    for k in _PERSONAL_OVERRIDE_KEYS:
        if k in override:
            result[k] = copy.deepcopy(override[k])
    for k in _UNION_LIST_KEYS:
        if k in override:
            result[k] = _union_list(result.get(k, []), override[k])
    for k in _UNION_NESTED_LIST_KEYS:
        if k in override:
            merged_sub = copy.deepcopy(result.get(k, {}))
            for sub_k, sub_v in override[k].items():
                if isinstance(sub_v, list):
                    merged_sub[sub_k] = _union_list(merged_sub.get(sub_k, []), sub_v)
                else:
                    merged_sub[sub_k] = copy.deepcopy(sub_v)
            result[k] = merged_sub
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


def _strip_comment_keys(obj):
    """递归过滤配置对象中以 _ 开头的说明/注释键，避免污染运行时规则。"""
    if isinstance(obj, dict):
        return {k: _strip_comment_keys(v) for k, v in obj.items() if not k.startswith('_')}
    if isinstance(obj, list):
        return [_strip_comment_keys(item) for item in obj]
    return obj


def load_rules(config_path):
    """加载个人财务分类与归属规则配置 JSON，支持通过 extends 继承 bill-doctor 通用基座。"""
    with open(config_path, 'r', encoding='utf-8') as f:
        cfg = _strip_comment_keys(json.load(f))

    extends = cfg.get('extends')
    if not extends:
        return cfg

    if extends == 'base':
        # 自动定位 engine.py 所在开源仓库根目录下的 config/rules.base.json
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
        base_path = os.path.join(repo_root, 'config', 'rules.base.json')
    else:
        base_path = extends if os.path.isabs(extends) else os.path.normpath(
            os.path.join(os.path.dirname(os.path.abspath(config_path)), extends)
        )

    base_cfg = load_rules(base_path)
    return _merge_rules(base_cfg, cfg)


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


def classify_consumption(rules, source, cat, cp, item, remark=''):
    """依据配置规则将消费或往来记录归类为 (一级分类, 二级分类)。"""
    text = f"{cat} {cp} {item} {remark}"
    text_u = text.upper()

    # 1. 待核实大额经营码
    if any(k in cp for k in rules.get('suspect_merchant_keywords', [])):
        return ('待核实大额经营码', f"{cp}(疑似额度周转)")

    # 2. 沉没成本亲友
    sunk_name = _match_person(cp, rules.get('sunk_cost_people', []))
    if sunk_name:
        return ('沉没成本-亲友转出', sunk_name)

    # 3. 人情与宴请（亲友零花/红包统一归口，不再与人情大类分裂）
    if any(k in cp for k in rules.get('gift_allowance_keywords', [])):
        return ('人情与宴请', '亲友零花/红包')

    # 4. 亲友互转
    fam_name = _match_person(cp, rules.get('family_transfer_people', []))
    if fam_name:
        return ('亲友往来(互转)', fam_name)

    # 4.5 内部账户互转（如网商银行、零钱通等）
    if any(k in text for k in rules.get('internal_transfer_keywords', [])):
        return ('内部账户互转', '网商银行/零钱通互转')

    # 4.6 税费与政务（非消费独立隔离：个税补税、社保/医保缴费、行政罚款等）
    if any(k in text for k in rules.get('tax_gov_keywords', [])):
        return ('税费与政务', '个税/社保/政务缴费')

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
                return (rule['cat1'], rule['cat2'])
        keywords = rule.get('keywords', [])
        if keywords:
            if rule.get('case_insensitive'):
                if any(k.upper() in text_u for k in keywords):
                    return (rule['cat1'], rule['cat2'])
            else:
                if any(k in text for k in keywords):
                    return (rule['cat1'], rule['cat2'])

    return ('其他日常消费', '扫二维码/零星商户')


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
            cat1, cat2 = classify_consumption(rules, '支付宝', r['category'], r['counterparty'], r['item'], r['remark'])
            scope = _resolve_expense_scope(cat1)
            unified.append({
                'source': '支付宝', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '支出',
                'amount': r['amount'], 'net': -r['amount'],
                'method': r['method'], 'counterparty': r['counterparty'],
                'item': r['item'], 'scope': scope, 'remark': r['remark']
            })
        elif r['direction'] == '收入':
            fam_name = _match_person(r['counterparty'], fam_people)
            sunk_name = _match_person(r['counterparty'], sunk_people)
            if sunk_name:
                cat1, cat2, scope = '沉没成本-亲友转出', sunk_name, '沉没成本(亲友转出)'
            elif fam_name:
                cat1, cat2, scope = '亲友往来(互转)', fam_name, '亲友互转'
            else:
                cat1, cat2, scope = '其他零星收入', r['category'], '其他收入'
            unified.append({
                'source': '支付宝', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '收入',
                'amount': r['amount'], 'net': r['amount'],
                'method': r['method'], 'counterparty': r['counterparty'],
                'item': r['item'], 'scope': scope, 'remark': r['remark']
            })
        elif r['category'] == '退款' or '退款' in r['status']:
            cat1, _ = classify_consumption(rules, '支付宝', '', r['counterparty'], r['item'], r['remark'])
            unified.append({
                'source': '支付宝', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': '退款冲销(支付宝)', 'direction': '退款',
                'amount': r['amount'], 'net': r['amount'],
                'method': r['method'], 'counterparty': r['counterparty'],
                'item': r['item'], 'scope': _resolve_expense_scope(cat1), 'remark': r['status']
            })

    # 2. 微信
    for r in wechat:
        if not _in_range(r['date'], start_date, end_date):
            continue
        if r['direction'] == '支出':
            cat1, cat2 = classify_consumption(rules, '微信', r['category'], r['counterparty'], r['item'], r['remark'])
            scope = _resolve_expense_scope(cat1)
            unified.append({
                'source': '微信', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '支出',
                'amount': r['amount'], 'net': -r['amount'],
                'method': r['method'], 'counterparty': r['counterparty'],
                'item': r['item'], 'scope': scope, 'remark': r['status']
            })
        elif r['direction'] == '收入':
            if '退款' in r['status'] or '退还' in r['status']:
                if r['counterparty'] == '/' and '转账' in r['item']:
                    # 微信转账退回不计入真实消费，避免产生负数消费项拉偏占比
                    unified.append({
                        'source': '微信', 'date': r['date'], 'month': r['month'],
                        'cat1': '零星转账退回', 'cat2': '微信转账退回', 'direction': '收入',
                        'amount': r['amount'], 'net': r['amount'],
                        'method': r['method'], 'counterparty': r['counterparty'],
                        'item': r['item'], 'scope': '其他收入', 'remark': r['status']
                    })
                else:
                    cat1, _ = classify_consumption(rules, '微信', r['category'], r['counterparty'], r['item'], r['remark'])
                    unified.append({
                        'source': '微信', 'date': r['date'], 'month': r['month'],
                        'cat1': cat1, 'cat2': '退款冲销(微信)', 'direction': '退款',
                        'amount': r['amount'], 'net': r['amount'],
                        'method': r['method'], 'counterparty': r['counterparty'],
                        'item': r['item'], 'scope': _resolve_expense_scope(cat1), 'remark': r['status']
                    })
            elif _match_person(r['counterparty'], fam_people):
                fam_name = _match_person(r['counterparty'], fam_people)
                unified.append({
                    'source': '微信', 'date': r['date'], 'month': r['month'],
                    'cat1': '亲友往来(互转)', 'cat2': fam_name, 'direction': '收入',
                    'amount': r['amount'], 'net': r['amount'],
                    'method': r['method'], 'counterparty': r['counterparty'],
                    'item': r['item'], 'scope': '亲友互转', 'remark': r['status']
                })
            elif _match_person(r['counterparty'], sunk_people):
                sunk_name = _match_person(r['counterparty'], sunk_people)
                unified.append({
                    'source': '微信', 'date': r['date'], 'month': r['month'],
                    'cat1': '沉没成本-亲友转出', 'cat2': sunk_name, 'direction': '收入',
                    'amount': r['amount'], 'net': r['amount'],
                    'method': r['method'], 'counterparty': r['counterparty'],
                    'item': r['item'], 'scope': '沉没成本(亲友转出)', 'remark': r['status']
                })
            elif '太保' in r['counterparty'] or '车险' in r['counterparty']:
                unified.append({
                    'source': '微信', 'date': r['date'], 'month': r['month'],
                    'cat1': '用车与车险', 'cat2': '车险返现冲销', 'direction': '退款',
                    'amount': r['amount'], 'net': r['amount'],
                    'method': r['method'], 'counterparty': r['counterparty'],
                    'item': r['item'], 'scope': '真实消费', 'remark': r['status']
                })
            else:
                unified.append({
                    'source': '微信', 'date': r['date'], 'month': r['month'],
                    'cat1': '其他零星收入', 'cat2': '微信收款/红包', 'direction': '收入',
                    'amount': r['amount'], 'net': r['amount'],
                    'method': r['method'], 'counterparty': r['counterparty'],
                    'item': r['item'], 'scope': '其他收入', 'remark': r['status']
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
        cat1, cat2 = classify_consumption(rules, '招行信用卡', r['section'], r['desc'], r['desc'], r['orig'])
        is_refund = r['amount'] < 0
        if is_refund:
            cat2 = '退款冲销(信用卡)'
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
            'scope': '真实消费',
            'remark': f"账单期:{r['stmt_ym']}(未走微/支直刷)"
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

        # 刚性债务偿还（个贷月供 / e招贷还本付息 / 车贷融资租赁月供）
        if (
            s in debt_cfg.get('cmb_summaries', [])
            or any(k in cp for k in debt_cfg.get('cmb_counterparties', []))
        ):
            if s in ('个贷交易', '归还个人资产贷款', '个贷还本金', '个贷还利息'):
                cat2 = '招行个贷/e招贷还本付息' if s != '个贷交易' else '招行个贷月供'
            else:
                cat2 = f'车贷/分期月供({cp[:12]})'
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

        # 投资理财申赎 / 银证 / 基金 / 受托理财 / 厦门银行存管
        if (
            s in inv_cfg['cmb_summaries']
            or any(k in cp for k in inv_cfg['cmb_counterparties'])
        ):
            if '银证' in s:
                cat2 = '银证转账(股票/ETF)'
            elif s in ('申购', '赎回', '受托理财申购', '受托理财赎回', '受托理财还本'):
                cat2 = '银行理财/受托理财申赎'
            elif '厦门银行' in cp or '同城翼龙' in cp:
                cat2 = '互联网理财/存管(厦门银行·翼龙)'
            else:
                cat2 = '基金/小金库'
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
                'cat1': '投资与理财', 'cat2': '定期/大额存单/结构性存款',
                'direction': '还本' if amt > 0 else '存入',
                'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '投资理财变动', 'remark': ''
            })
            continue

        # 其他收入（结息/鼓励金/保险理赔/公积金提取/生育津贴/现金管理汇入/饭卡提现等）
        other_inc_cps = rules.get('other_income_counterparties', [])
        if (
            s in other_inc_summaries
            or (amt > 0 and any(k in cp for k in other_inc_cps))
            or (('保险' in cp or '公积金' in cp or '医疗保险' in cp or '待处理现金管理业务' in cp) and amt > 0)
        ):
            if '公积金' in cp:
                cat2 = '公积金提取'
            elif '医疗保险' in cp or s == '代发养老金':
                cat2 = '生育津贴/医保基金发放'
            elif any(k in cp for k in other_inc_cps):
                cat2 = '饭卡余额提现/其他退费'
            elif '保险' in cp:
                cat2 = '保险理赔/退费'
            elif '待处理现金管理业务' in cp:
                cat2 = '现金管理/补贴汇入'
            else:
                cat2 = '利息/鼓励金/理财分红'
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '其他收入', 'cat2': cat2,
                'direction': '收入', 'amount': amt, 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '其他收入', 'remark': ''
            })
            continue

        # 信用还款（防重标记，不计入消费）
        if (
            s in repay_cfg['cmb_summaries']
            or any(k in cp for k in repay_cfg['cmb_counterparties'])
            or cp in repay_cfg['exact_counterparties']
        ):
            unified.append({
                'source': bank_name, 'date': r['date'], 'month': r['month'],
                'cat1': '信用还款(防重标记)',
                'cat2': s if s in repay_cfg['cmb_summaries'] else cp[:12],
                'direction': '还款', 'amount': abs(amt), 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '信用还款(明细已展开)',
                'remark': '避免与微/支/信用卡账单重复计算'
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
            cat1, cat2 = classify_consumption(rules, bank_name, s, cp, s)
            unified.append({
                'source': f'{bank_name}(直连)', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': cat2, 'direction': '支出',
                'amount': -amt, 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': _resolve_expense_scope(cat1), 'remark': '未走微/支的银行直连消费'
            })
        else:
            if cp == '微信转账':
                continue
            cat1, _ = classify_consumption(rules, bank_name, s, cp, s)
            unified.append({
                'source': f'{bank_name}(直连)', 'date': r['date'], 'month': r['month'],
                'cat1': cat1, 'cat2': f'退款冲销({bank_name}直连)', 'direction': '退款',
                'amount': amt, 'net': amt,
                'method': card_label, 'counterparty': cp, 'item': s,
                'scope': '真实消费', 'remark': ''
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
            if 'remark' in ov:
                u['remark'] = ov['remark']

    unified.sort(key=lambda x: (x['date'], x['source']), reverse=True)
    cc_stats['cmb_deduped_with_ap_wx'] = cmb_deduped_cnt
    return unified, cc_stats


def export_csv(unified, out_path):
    """导出 13 列标准 UTF-8 BOM 明细账 CSV，便于 Excel 直接筛选透视。"""
    with open(out_path, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([
            '记账日期', '月份', '账单来源', '归属口径', '一级分类', '二级分类',
            '收支方向', '金额(元)', '净影响(元)', '支付/收款渠道', '交易对方', '商品/摘要', '备注'
        ])
        for u in unified:
            writer.writerow([
                u['date'], u['month'], u['source'], u['scope'], u['cat1'], u['cat2'],
                u['direction'], f"{u['amount']:.2f}", f"{u['net']:.2f}",
                u['method'], u['counterparty'], u['item'], u['remark']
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
    for u in unified:
        if u['scope'] == '真实消费':
            cons_by_cat[u['cat1']]['count'] += 1
            cons_by_cat[u['cat1']]['net_expense'] += -u['net']
    total_cons = sum(v['net_expense'] for v in cons_by_cat.values())

    months = sorted(set(u['month'] for u in unified))
    monthly = []
    for m in months:
        inc = sum(u['net'] for u in unified if u['month'] == m and u['scope'] == '主业收入')
        debt = sum(-u['net'] for u in unified if u['month'] == m and u['scope'] == '债务偿还')
        cons = sum(-u['net'] for u in unified if u['month'] == m and u['scope'] == '真实消费')
        sunk = sum(-u['net'] for u in unified if u['month'] == m and u['scope'] == '沉没成本(亲友转出)')
        inv_net = sum(-u['net'] for u in unified if u['month'] == m and u['scope'] == '投资理财变动')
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
