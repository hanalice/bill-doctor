"""多渠道个人账单解析器（招行/建行借记卡 PDF、招行信用卡 PDF、支付宝 CSV、微信 XLSX）。"""

import csv
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from decimal import Decimal
from pypdf import PdfReader


def _normalize_cjk_spaces(text):
    """消除 pypdf 在中文字符及全角括号折行处插入的多余空格，避免商户关键字匹配失效。"""
    return re.sub(r'(?<=[\u4e00-\u9fff（）])\s+(?=[\u4e00-\u9fff（）])', '', text)


def parse_cmb_pdf(path, known_summaries):
    """解析招商银行借记卡交易流水 PDF，并执行逐笔余额勾稽校验。"""
    reader = PdfReader(path)
    records = []
    tx_re = re.compile(
        r'^(\d{4}-\d{2}-\d{2})\s+(CNY|USD|HKD)\s+(-?[\d,]+\.\d{2})\s+(-?[\d,]+\.\d{2})\s+(.*)$'
    )
    page_num_re = re.compile(r'^\d+/\d+$')
    date_range_re = re.compile(r'^\d{4}-\d{2}-\d{2}\s*--\s*\d{4}-\d{2}-\d{2}$')

    skip_prefixes = (
        '招商银行交易流水', 'Transaction Statement', '户', 'Name',
        '账户类型', 'Account', '申请时间', 'Date', '开 户 行', 'Sub Branch',
        '验 证 码', 'Verification', '记账日期', 'AmountBalance',
        '———', '温馨提示', '1.交易流水验真', '和“明细项”', '2.', '3.'
    )

    current_tx = None
    for page_idx, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ''
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        for line in lines:
            if (
                page_num_re.match(line)
                or date_range_re.match(line)
                or line.startswith(skip_prefixes)
            ):
                continue
            m = tx_re.match(line)
            if m:
                if current_tx:
                    records.append(current_tx)
                date, curr, amt_s, bal_s, rest = m.groups()
                current_tx = {
                    'bank_name': '招商银行',
                    'page': page_idx,
                    'date': date,
                    'month': date[:7],
                    'currency': curr,
                    'amount': Decimal(amt_s.replace(',', '')),
                    'balance': Decimal(bal_s.replace(',', '')),
                    'raw_rest': rest,
                }
            else:
                if current_tx:
                    current_tx['raw_rest'] += line
    if current_tx:
        records.append(current_tx)

    # 按摘要长度倒序匹配，避免短摘要误截断长摘要
    sorted_summaries = sorted(set(known_summaries), key=len, reverse=True)
    unknown_summaries = []
    for r in records:
        rest = _normalize_cjk_spaces(r['raw_rest'])
        matched = False
        for s in sorted_summaries:
            if rest.startswith(s):
                r['summary'] = s
                r['counterparty'] = rest[len(s):].strip()
                matched = True
                break
        if not matched:
            r['summary'] = 'UNKNOWN'
            r['counterparty'] = rest
            unknown_summaries.append(r)

    # 按币种独立逐笔余额勾稽（避免外币结售汇子账户与人民币余额交叉误报）
    mismatches = []
    prev_bal_by_curr = {}
    opening_by_curr = {}
    closing_by_curr = {}
    for i, r in enumerate(records, start=1):
        curr = r['currency']
        if curr not in prev_bal_by_curr:
            opening_by_curr[curr] = r['balance'] - r['amount']
            prev_bal_by_curr[curr] = r['balance']
        else:
            expected = prev_bal_by_curr[curr] + r['amount']
            if expected != r['balance']:
                mismatches.append({
                    'index': i,
                    'page': r['page'],
                    'date': r['date'],
                    'currency': curr,
                    'prev_balance': str(prev_bal_by_curr[curr]),
                    'amount': str(r['amount']),
                    'expected': str(expected),
                    'actual': str(r['balance']),
                })
            prev_bal_by_curr[curr] = r['balance']
        closing_by_curr[curr] = r['balance']

    opening_balance = opening_by_curr.get('CNY', Decimal('0.00'))
    closing_balance = closing_by_curr.get('CNY', Decimal('0.00'))

    reconciliation = {
        'bank': '招商银行',
        'file': os.path.basename(path),
        'total_records': len(records),
        'date_min': records[0]['date'] if records else None,
        'date_max': records[-1]['date'] if records else None,
        'opening_balance': str(opening_balance),
        'closing_balance': str(closing_balance),
        'mismatch_count': len(mismatches),
        'mismatches': mismatches[:20],
    }
    return records, unknown_summaries, reconciliation


def parse_ccb_pdf(path, known_summaries=None):
    """解析中国建设银行个人活期账户全部交易明细 PDF，并执行逐笔余额勾稽校验。"""
    reader = PdfReader(path)
    records = []
    tx_re = re.compile(
        r'^(\d+)\s+(\S+)\s+(\d{8})\s+(-?[\d,]+\.\d{2})\s+(-?[\d,]+\.\d{2})(?:\s+(.*))?$'
    )
    skip_prefixes = (
        '中国建设银行个人活期账户全部交易明细',
        '卡号/账号:',
        '当前时间段收支金额合计',
        '序号 摘要',
        '生成时间：',
        '温馨提示：',
        '- 第',
    )

    card_last4 = None
    first_page_text = (reader.pages[0].extract_text() or '') if reader.pages else ''
    m_acct = re.search(r'卡号/账号:(\d+)', first_page_text)
    if m_acct:
        card_last4 = m_acct.group(1)[-4:]
    card_label = f'建行储蓄卡({card_last4})' if card_last4 else '建行储蓄卡'

    known_set = set(known_summaries or [])
    unknown_summaries = []

    for page_idx, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ''
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(skip_prefixes):
                continue
            m = tx_re.match(line)
            if not m:
                continue
            _, summary, ymd, amt_s, bal_s, rest = m.groups()
            date = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
            raw_rest = (rest or '').strip()
            cleaned = _normalize_cjk_spaces(re.sub(r'^\*+\s*', '', raw_rest)).strip()
            # 建行格式通常为 "对方账号/户名"，优先提取 "/" 后的户名以便与规则词库及亲友名单匹配
            if '/' in cleaned:
                cp = cleaned.split('/', 1)[1].strip() or cleaned
            else:
                cp = cleaned
            cp = re.sub(r'\s+', ' ', cp).strip()
            rec = {
                'bank_name': '建设银行',
                'card_last4': card_last4,
                'card_label': card_label,
                'page': page_idx,
                'date': date,
                'month': date[:7],
                'currency': 'CNY',
                'amount': Decimal(amt_s.replace(',', '')),
                'balance': Decimal(bal_s.replace(',', '')),
                'summary': summary,
                'counterparty': cp,
                'raw_rest': f"{summary} {raw_rest}".strip(),
            }
            if known_set and summary not in known_set:
                unknown_summaries.append(rec)
            records.append(rec)

    # 逐笔余额勾稽校验
    mismatches = []
    prev_bal = None
    opening_balance = Decimal('0.00')
    closing_balance = Decimal('0.00')
    for i, r in enumerate(records, start=1):
        if prev_bal is None:
            opening_balance = r['balance'] - r['amount']
        else:
            expected = prev_bal + r['amount']
            if expected != r['balance']:
                mismatches.append({
                    'index': i,
                    'page': r['page'],
                    'date': r['date'],
                    'currency': 'CNY',
                    'prev_balance': str(prev_bal),
                    'amount': str(r['amount']),
                    'expected': str(expected),
                    'actual': str(r['balance']),
                })
        prev_bal = r['balance']
        closing_balance = r['balance']

    reconciliation = {
        'bank': '建设银行',
        'card_last4': card_last4,
        'file': os.path.basename(path),
        'total_records': len(records),
        'date_min': records[0]['date'] if records else None,
        'date_max': records[-1]['date'] if records else None,
        'opening_balance': str(opening_balance),
        'closing_balance': str(closing_balance),
        'mismatch_count': len(mismatches),
        'mismatches': mismatches[:20],
    }
    return records, unknown_summaries, reconciliation


def parse_bank_debit_pdf(path, known_summaries=None):
    """根据 PDF 首页特征自动识别银行并分派到对应借记卡解析器（支持招行、建行）。"""
    reader = PdfReader(path)
    first_text = (reader.pages[0].extract_text() or '') if reader.pages else ''
    if '招商银行交易流水' in first_text or '招商银行' in os.path.basename(path):
        return parse_cmb_pdf(path, known_summaries or [])
    if '中国建设银行' in first_text or '建设银行' in first_text:
        return parse_ccb_pdf(path, known_summaries or [])
    raise ValueError(f"暂不支持该银行流水 PDF 格式（当前支持招商银行、建设银行）: {path}")


def parse_cc_pdf(path):
    """解析招商银行信用卡月度账单 PDF，返回账单年月及交易记录列表。"""
    m_fn = re.search(r'(\d{4})年(\d{1,2})月信用卡账单\.pdf', os.path.basename(path))
    if not m_fn:
        raise ValueError(f"无法从信用卡账单文件名提取年月: {path}")
    stmt_year, stmt_month = int(m_fn.group(1)), int(m_fn.group(2))
    stmt_ym = f"{stmt_year}-{stmt_month:02d}"

    reader = PdfReader(path)
    full_text = '\n'.join(p.extract_text() or '' for p in reader.pages)

    tx_re = re.compile(
        r'^\s*(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+(.+?)\s+(-?[\d,]+\.\d{2})\s+(\d{4})\s+(-?[\d,]+\.\d{2}.*)$'
    )
    repay_re = re.compile(
        r'^\s*(\d{2}/\d{2})\s+(.+?)\s+(-?[\d,]+\.\d{2})\s+(\d{4})\s+(-?[\d,]+\.\d{2}.*)$'
    )

    section = None
    currency_acct = 'RMB'
    records = []

    for raw_line in full_text.splitlines():
        line = raw_line.replace('\xa0', ' ').strip()
        if not line:
            continue
        line = re.sub(r'^【招商银行信用卡24小时服务热线：400-820-5555】\s*', '', line)
        if '美元账户' in line or 'USD A/C' in line:
            currency_acct = 'USD'
            continue
        if '人民币账户' in line or 'RMB A/C' in line:
            currency_acct = 'RMB'
            continue
        if line in ('还款', '退款', '消费', '费用', '分期', '利息', '调整'):
            section = line
            continue

        m = tx_re.match(line)
        if m:
            t_md, p_md, desc, amt_s, card4, orig = m.groups()
            t_m = int(t_md[:2])
            # 1-2 月账单中出现的 11-12 月消费归属上一年
            t_y = stmt_year - 1 if (stmt_month <= 2 and t_m >= 11) else stmt_year
            t_date = f"{t_y}-{t_md.replace('/', '-')}"
            records.append({
                'stmt_ym': stmt_ym,
                'currency_acct': currency_acct,
                'section': section or '消费',
                'date': t_date,
                'post_md': p_md,
                'month': t_date[:7],
                'desc': desc.strip(),
                'amount': Decimal(amt_s.replace(',', '')),
                'card4': card4,
                'orig': orig.strip(),
            })
            continue

        m2 = repay_re.match(line)
        if m2 and section == '还款':
            p_md, desc, amt_s, card4, orig = m2.groups()
            t_m = int(p_md[:2])
            t_y = stmt_year - 1 if (stmt_month <= 2 and t_m >= 11) else stmt_year
            t_date = f"{t_y}-{p_md.replace('/', '-')}"
            records.append({
                'stmt_ym': stmt_ym,
                'currency_acct': currency_acct,
                'section': '还款',
                'date': t_date,
                'post_md': p_md,
                'month': t_date[:7],
                'desc': desc.strip(),
                'amount': Decimal(amt_s.replace(',', '')),
                'card4': card4,
                'orig': orig.strip(),
            })

    return stmt_ym, records


def parse_alipay_csv(path):
    """解析支付宝交易明细 CSV（自动兼容 gb18030 与 utf-8-sig 编码）。"""
    lines = None
    for enc in ('gb18030', 'utf-8-sig', 'utf-8'):
        try:
            with open(path, 'r', encoding=enc) as f:
                lines = f.readlines()
            break
        except UnicodeDecodeError:
            continue
    if lines is None:
        raise ValueError(f"无法解码支付宝 CSV 文件: {path}")

    header_idx = None
    for i, l in enumerate(lines):
        if l.startswith('交易时间,交易分类'):
            header_idx = i
            break
    if header_idx is None:
        raise ValueError(f"未在支付宝 CSV 中找到表头 '交易时间,交易分类': {path}")

    rows = []
    reader = csv.DictReader(lines[header_idx:])
    for r in reader:
        if not r.get('交易时间'):
            continue
        t = r['交易时间'].strip()
        if not re.match(r'^\d{4}-\d{2}-\d{2}', t):
            continue
        amt_str = (r.get('金额') or '').strip().replace(',', '')
        if not amt_str:
            continue
        rows.append({
            'source': '支付宝',
            'time': t,
            'date': t[:10],
            'month': t[:7],
            'category': (r.get('交易分类') or '').strip(),
            'counterparty': (r.get('交易对方') or '').strip(),
            'item': (r.get('商品说明') or '').strip(),
            'direction': (r.get('收/支') or '').strip(),
            'amount': Decimal(amt_str),
            'method': (r.get('收/付款方式') or '').strip(),
            'status': (r.get('交易状态') or '').strip(),
            'remark': (r.get('备注') or '').strip(),
        })
    return rows


def parse_wechat_xlsx(path):
    """使用标准库解析微信支付账单 XLSX，避免引入额外第三方依赖。"""
    ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    with zipfile.ZipFile(path) as z:
        ss = []
        if 'xl/sharedStrings.xml' in z.namelist():
            root = ET.fromstring(z.read('xl/sharedStrings.xml'))
            for si in root.findall('s:si', ns):
                ss.append(''.join(t.text or '' for t in si.findall('.//s:t', ns)))
        sheet = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
        raw_rows = []
        for row in sheet.findall('.//s:row', ns):
            vals = []
            for c in row.findall('s:c', ns):
                t = c.attrib.get('t')
                v = c.find('s:v', ns)
                is_el = c.find('s:is', ns)
                if t == 's' and v is not None:
                    vals.append(ss[int(v.text)])
                elif t == 'inlineStr' and is_el is not None:
                    vals.append(''.join(x.text or '' for x in is_el.findall('.//s:t', ns)))
                elif v is not None:
                    vals.append(v.text)
                else:
                    vals.append('')
            raw_rows.append(vals)

    header_idx = None
    for i, r in enumerate(raw_rows):
        if r and r[0] == '交易时间':
            header_idx = i
            break
    if header_idx is None:
        raise ValueError(f"未在微信 XLSX 中找到表头 '交易时间': {path}")

    rows = []
    base_dt = datetime(1899, 12, 30)
    for r in raw_rows[header_idx + 1:]:
        if not r or not r[0]:
            continue
        r = r + [''] * max(0, 11 - len(r))
        try:
            dt = base_dt + timedelta(days=float(r[0]))
            t_str = dt.strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            t_str = r[0].strip()
        if not re.match(r'^\d{4}-\d{2}-\d{2}', t_str):
            continue
        amt_s = r[5].strip().replace('¥', '').replace(',', '')
        if not amt_s:
            continue
        rows.append({
            'source': '微信',
            'time': t_str,
            'date': t_str[:10],
            'month': t_str[:7],
            'category': r[1].strip(),
            'counterparty': r[2].strip(),
            'item': r[3].strip(),
            'direction': r[4].strip(),
            'amount': Decimal(amt_s),
            'method': r[6].strip(),
            'status': r[7].strip(),
            'remark': r[10].strip(),
        })
    return rows
