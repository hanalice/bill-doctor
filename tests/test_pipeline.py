"""Bill Doctor 核心流水线单元测试（仅使用 Python 标准库 unittest）。"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from finance_pipeline.engine import (  # noqa: E402
    VALID_RECORD_TIERS,
    classify_consumption,
    classify_consumption_detail,
    export_csv,
    load_rules,
    merge_four_way,
    summarize,
    validate_rules,
)
from finance_pipeline.recurring import (  # noqa: E402
    build_finance_summary,
    compute_90d_cashflow_guard,
    compute_burn_baseline,
    detect_recurring_bills,
)
from finance_pipeline.parsers import PdfReader, _normalize_cjk_spaces, parse_alipay_csv  # noqa: E402
import compare_years  # noqa: E402
import build_dashboard  # noqa: E402
import run_analysis  # noqa: E402


class TestBillDoctorPipeline(unittest.TestCase):
    """验证规则继承、账单解析、跨账单去重、人工覆写、幂等合并与端到端生成。"""

    def setUp(self) -> None:
        self.demo_dir = REPO_ROOT / "examples" / "demo-2025"
        self.demo_rules = self.demo_dir / "rules.demo.json"
        self.demo_alipay = self.demo_dir / "支付宝交易明细_2025示例.csv"

    def test_pypdf_reader_available(self) -> None:
        """确认 PDF 解析器已切换为活跃维护的 pypdf.PdfReader。"""
        self.assertIsNotNone(PdfReader)
        self.assertIn("pypdf", PdfReader.__module__)

    def test_normalize_cjk_spaces(self) -> None:
        """验证消除 pypdf 抽取中文及全角括号间多余空格的回归逻辑。"""
        self.assertEqual(_normalize_cjk_spaces("示例有限公 司（北京） 权责利 息"), "示例有限公司（北京）权责利息")
        self.assertEqual(_normalize_cjk_spaces("Apple Store 消费"), "Apple Store 消费")

    def test_load_rules_extends_base(self) -> None:
        """验证 extends: base 继承基座分类词库且不泄露基座隐私字段。"""
        rules = load_rules(str(self.demo_rules))
        self.assertEqual(rules["owner"]["name"], "示例用户")
        self.assertEqual(rules["owner"]["debit_card_last4"], "0000")
        self.assertNotIn("extends", rules)
        # 基座消费规则应已继承
        cat1_list = [r["cat1"] for r in rules.get("consumption_rules", [])]
        self.assertIn("餐饮与生鲜", cat1_list)
        self.assertIn("居家与水电通信", cat1_list)

    def test_parse_alipay_demo_csv(self) -> None:
        """验证支付宝示例 CSV 解析条数与 Decimal 精度。"""
        rows = parse_alipay_csv(str(self.demo_alipay))
        self.assertEqual(len(rows), 21)
        self.assertEqual(rows[0]["amount"], Decimal("18000.00"))
        self.assertEqual(rows[1]["counterparty"], "星巴克咖啡")

    def test_manual_override_and_family_transfer(self) -> None:
        """验证单笔 manual_overrides 覆写与亲友互转口径隔离。"""
        rules = load_rules(str(self.demo_rules))
        alipay_rows = parse_alipay_csv(str(self.demo_alipay))
        unified, _ = merge_four_way([], alipay_rows, [], {}, rules)

        override_hits = [r for r in unified if r["cat2"] == "人工覆写示例-外设升级"]
        self.assertEqual(len(override_hits), 1)
        self.assertEqual(override_hits[0]["cat1"], "数码家电")
        self.assertEqual(override_hits[0]["net"], Decimal("-1200.00"))

        family_hits = [r for r in unified if r["scope"] == "亲友互转"]
        self.assertEqual(len(family_hits), 1)
        self.assertEqual(family_hits[0]["amount"], Decimal("2000.00"))

        stats = summarize(unified, {}, [], {}, "2025-01-01", "2025-06-30")
        self.assertEqual(stats["overview_by_scope"]["真实消费"]["count"], 14)
        self.assertEqual(Decimal(stats["overview_by_scope"]["真实消费"]["net"]), Decimal("-26827.00"))

    def test_cross_bill_dedup_cmb_and_alipay(self) -> None:
        """验证招行借记卡快捷支付扣款与支付宝同日同额支出自动去重，不双算。"""
        rules = load_rules(str(self.demo_rules))
        cmb_rows = [
            {
                "date": "2025-05-01",
                "month": "2025-05",
                "currency": "CNY",
                "amount": Decimal("-88.00"),
                "balance": Decimal("9912.00"),
                "summary": "银联快捷支付",
                "counterparty": "支付宝-星巴克",
            }
        ]
        alipay_rows = [
            {
                "source": "支付宝",
                "time": "2025-05-01 12:00:00",
                "date": "2025-05-01",
                "month": "2025-05",
                "category": "餐饮美食",
                "counterparty": "星巴克咖啡",
                "item": "咖啡",
                "direction": "支出",
                "amount": Decimal("88.00"),
                "method": "招商银行储蓄卡(0000)",
                "status": "交易成功",
                "remark": "",
            }
        ]
        unified, cc_stats = merge_four_way(cmb_rows, alipay_rows, [], {}, rules)
        real_spend = [r for r in unified if r["scope"] == "真实消费"]
        self.assertEqual(len(real_spend), 1)
        self.assertEqual(real_spend[0]["amount"], Decimal("88.00"))
        self.assertEqual(cc_stats["cmb_deduped_with_ap_wx"], 1)

    def test_multi_debit_cards_and_ccb_income_routing(self) -> None:
        """验证多张借记卡去重、建行公司入账主业收入识别及本人他行互转隔离。"""
        rules = load_rules(str(self.demo_rules))
        rules["owner"]["debit_cards"] = [
            {"last4": "0000", "label": "招行储蓄卡(0000)"},
            {"last4": "5678", "label": "建行储蓄卡(5678)"},
        ]
        bank_rows = [
            {
                "bank_name": "建设银行",
                "card_last4": "5678",
                "card_label": "建行储蓄卡(5678)",
                "date": "2025-05-10",
                "month": "2025-05",
                "currency": "CNY",
                "amount": Decimal("12000.00"),
                "balance": Decimal("22000.00"),
                "summary": "代理付款",
                "counterparty": "示例科技有限公司",
            },
            {
                "bank_name": "建设银行",
                "card_last4": "5678",
                "card_label": "建行储蓄卡(5678)",
                "date": "2025-05-11",
                "month": "2025-05",
                "currency": "CNY",
                "amount": Decimal("5000.00"),
                "balance": Decimal("27000.00"),
                "summary": "电子汇入",
                "counterparty": "示例用户",
            },
            {
                "bank_name": "建设银行",
                "card_last4": "5678",
                "card_label": "建行储蓄卡(5678)",
                "date": "2025-05-12",
                "month": "2025-05",
                "currency": "CNY",
                "amount": Decimal("-66.00"),
                "balance": Decimal("26934.00"),
                "summary": "消费",
                "counterparty": "支付宝-咖啡",
            },
        ]
        alipay_rows = [
            {
                "source": "支付宝",
                "time": "2025-05-12 09:30:00",
                "date": "2025-05-12",
                "month": "2025-05",
                "category": "餐饮美食",
                "counterparty": "星巴克咖啡",
                "item": "美式",
                "direction": "支出",
                "amount": Decimal("66.00"),
                "method": "建设银行储蓄卡(5678)",
                "status": "交易成功",
                "remark": "",
            }
        ]
        unified, cc_stats = merge_four_way(bank_rows, alipay_rows, [], {}, rules)
        primary = [r for r in unified if r["scope"] == "主业收入"]
        internal = [r for r in unified if r["scope"] == "内部互转"]
        real_spend = [r for r in unified if r["scope"] == "真实消费"]
        self.assertEqual(len(primary), 1)
        self.assertEqual(primary[0]["source"], "建设银行")
        self.assertEqual(len(internal), 1)
        self.assertEqual(internal[0]["cat2"], "本人他行互转")
        self.assertEqual(len(real_spend), 1)
        self.assertEqual(cc_stats["cmb_deduped_with_ap_wx"], 1)

    def test_merge_with_existing_idempotent(self) -> None:
        """验证区间幂等合并：保留区间外旧记录、精准替换区间内新记录。"""
        existing = [
            {"date": "2025-01-10", "source": "支付宝", "amount": Decimal("100.00")},
            {"date": "2025-04-05", "source": "支付宝", "amount": Decimal("200.00")},
        ]
        new_rows = [
            {"date": "2025-04-05", "source": "支付宝", "amount": Decimal("250.00")},
            {"date": "2025-05-01", "source": "支付宝", "amount": Decimal("300.00")},
        ]
        merged, kept_cnt, replaced = run_analysis._merge_with_existing(
            existing, new_rows, start_date="2025-04-01", end_date="2025-06-30"
        )
        self.assertEqual(kept_cnt, 1)
        self.assertEqual(replaced, 1)
        self.assertEqual(len(merged), 3)
        # 按日期降序排列
        self.assertEqual([r["amount"] for r in merged], [Decimal("300.00"), Decimal("250.00"), Decimal("100.00")])

    def test_end_to_end_demo_cli_and_dashboard(self) -> None:
        """端到端验证 Demo 样例通过 CLI 生成 15 列 CSV 与离线 HTML 看板。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_csv = Path(tmpdir) / "合并财务明细账_2025.csv"
            out_html = Path(tmpdir) / "finance_dashboard.html"

            r1 = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "run_analysis.py"),
                    "--bill-dir",
                    str(self.demo_dir),
                    "--config",
                    str(self.demo_rules),
                    "--start-date",
                    "2025-01-01",
                    "--end-date",
                    "2025-06-30",
                    "--out-csv",
                    str(out_csv),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r1.returncode, 0, msg=r1.stderr)
            self.assertTrue(out_csv.exists())

            r2 = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "build_dashboard.py"),
                    "--root",
                    tmpdir,
                    "--out",
                    str(out_html),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r2.returncode, 0, msg=r2.stderr)
            self.assertTrue(out_html.exists())
            html_content = out_html.read_text(encoding="utf-8")
            self.assertIn("2025", html_content)

    def test_category_collision_guards_and_tax_transfer_isolation(self) -> None:
        """执行 tests/fixtures/classification_cases.json 全量分类验收与规则覆盖率门禁。"""
        rules = load_rules(str(REPO_ROOT / "config" / "rules.example.json"))
        fixture_path = REPO_ROOT / "tests" / "fixtures" / "classification_cases.json"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))

        covered_hits = set()
        for case in fixture["hit_cases"]:
            cat1, cat2, tier, _ = classify_consumption_detail(
                rules, case["source"], case["category"], case["counterparty"], case["item"]
            )
            self.assertEqual(cat1, case["expect_cat1"], msg=f"case {case['id']} cat1 mismatch")
            if "expect_cat2" in case:
                self.assertEqual(cat2, case["expect_cat2"], msg=f"case {case['id']} cat2 mismatch")
                covered_hits.add((cat1, cat2))
            if "expect_tier" in case:
                self.assertEqual(tier, case["expect_tier"], msg=f"case {case['id']} tier mismatch")

        covered_excls = set()
        for case in fixture["exclude_cases"]:
            cat1, cat2, tier, _ = classify_consumption_detail(
                rules, case["source"], case["category"], case["counterparty"], case["item"]
            )
            self.assertEqual(cat1, case["expect_cat1"], msg=f"exclude case {case['id']} cat1 mismatch")
            self.assertEqual(cat2, case["expect_cat2"], msg=f"exclude case {case['id']} cat2 mismatch")
            self.assertEqual(tier, case["expect_tier"], msg=f"exclude case {case['id']} tier mismatch")
            covered_excls.add(tuple(case["excluded_rule"]))

        # CI 强制覆盖率检查：每条底座消费规则至少 1 条命中用例，含 exclude_keywords 的规则至少 1 条排除用例
        for r in rules["consumption_rules"]:
            pair = (r["cat1"], r["cat2"])
            self.assertIn(pair, covered_hits, msg=f"底座规则 {pair} 缺少命中验收用例")
            if r.get("exclude_keywords"):
                self.assertIn(pair, covered_excls, msg=f"底座规则 {pair} 配置了 exclude_keywords 但缺少排除验收用例")

    def test_financial_spec_acceptance_suite(self) -> None:
        """覆盖规格 §8.2 全部流程、信用覆盖、退款归位、大件、税费 FCF、旧账本兼容与不变量验收。"""
        rules = load_rules(str(self.demo_rules))

        # #9 & #10: 太平洋人寿保单退费 -> 其他收入/保险理赔；微信转账退回 -> 其他收入/转账退回
        wechat = [
            {
                "date": "2025-03-10", "month": "2025-03", "category": "其他",
                "counterparty": "太平洋人寿", "item": "保单退费", "direction": "收入",
                "amount": Decimal("1200.00"), "method": "零钱", "status": "已存入零钱", "remark": "",
            },
            {
                "date": "2025-03-16", "month": "2025-03", "category": "转账",
                "counterparty": "/", "item": "转账-对方未收退回", "direction": "收入",
                "amount": Decimal("1800.00"), "method": "零钱", "status": "已全额退还", "remark": "",
            },
        ]
        # #13 退款归位 + #14 电脑 8000 一次性大件 + #15 托育 20000 recurring 非大件 + #16 补税 2500
        alipay = [
            {
                "date": "2025-03-01", "month": "2025-03", "category": "购物",
                "counterparty": "优衣库", "item": "春季服饰外套", "direction": "支出",
                "amount": Decimal("600.00"), "method": "余额", "status": "交易成功", "remark": "",
            },
            {
                "date": "2025-03-02", "month": "2025-03", "category": "退款",
                "counterparty": "优衣库", "item": "春季服饰外套", "direction": "不计收支",
                "amount": Decimal("600.00"), "method": "余额", "status": "退款成功", "remark": "",
            },
            {
                "date": "2025-03-05", "month": "2025-03", "category": "购物",
                "counterparty": "Apple Store", "item": "MacBook 电脑", "direction": "支出",
                "amount": Decimal("8000.00"), "method": "余额", "status": "交易成功", "remark": "",
            },
            {
                "date": "2025-03-06", "month": "2025-03", "category": "教育",
                "counterparty": "某某幼儿园", "item": "年度托育学费", "direction": "支出",
                "amount": Decimal("20000.00"), "method": "余额", "status": "交易成功", "remark": "",
            },
            {
                "date": "2025-03-15", "month": "2025-03", "category": "公共服务",
                "counterparty": "国家税务总局", "item": "个人所得税年度汇算补税", "direction": "支出",
                "amount": Decimal("2500.00"), "method": "余额", "status": "交易成功", "remark": "",
            },
        ]
        # #11 招行信用卡已覆盖 vs #12 工行信用卡未导入
        cmb = [
            {
                "date": "2025-03-05", "month": "2025-03", "currency": "CNY",
                "amount": Decimal("50000.00"), "balance": Decimal("50000.00"),
                "summary": "工资", "counterparty": "示例科技", "bank_name": "招商银行", "card_last4": "0000",
            },
            {
                "date": "2025-03-20", "month": "2025-03", "currency": "CNY",
                "amount": Decimal("-3000.00"), "balance": Decimal("47000.00"),
                "summary": "信用卡还款", "counterparty": "招商银行信用卡", "bank_name": "招商银行", "card_last4": "0000",
            },
            {
                "date": "2025-03-22", "month": "2025-03", "currency": "CNY",
                "amount": Decimal("-5000.00"), "balance": Decimal("42000.00"),
                "summary": "转账汇款", "counterparty": "工商银行信用卡", "bank_name": "招商银行", "card_last4": "0000",
            },
        ]
        cc_all = [
            {
                "stmt_ym": "2025-03", "section": "消费", "date": "2025-03-08", "month": "2025-03",
                "desc": "星巴克咖啡", "amount": Decimal("40.00"), "card4": "8888", "orig": "40.00",
            }
        ]
        unified, cc_stats = merge_four_way(cmb, alipay, wechat, cc_all, rules, "2025-01-01", "2025-12-31")

        # 校验 #9 & #10
        self.assertTrue(any(u["scope"] == "其他收入" and u["cat1"] == "其他收入" and u["cat2"] == "保险理赔" for u in unified))
        self.assertTrue(any(u["scope"] == "其他收入" and u["cat1"] == "其他收入" and u["cat2"] == "转账退回" for u in unified))

        # 校验 #11 & #12
        self.assertTrue(any(u["scope"] == "信用还款(明细已展开)" and u["counterparty"] == "招商银行信用卡" for u in unified))
        uncov_rows = [u for u in unified if u["cat2"] == "他行信用卡还款(明细未导入)"]
        self.assertEqual(len(uncov_rows), 1)
        self.assertEqual(uncov_rows[0]["scope"], "真实消费")
        self.assertEqual(uncov_rows[0]["tier"], "未分层")
        self.assertEqual(uncov_rows[0]["one_off"], "否")
        self.assertEqual(len(cc_stats["uncovered_credit_repayments"]), 1)

        # 校验 #13 退款归位
        cloth_rows = [u for u in unified if u["cat1"] == "日用网购与休闲" and u["cat2"] == "服饰与美妆"]
        self.assertEqual(len(cloth_rows), 2)
        self.assertEqual(sum(u["net"] for u in cloth_rows), Decimal("0"))
        self.assertEqual({u["tier"] for u in cloth_rows}, {"弹性品质"})

        # 校验 #14 & #15 一次性大件
        mac = next(u for u in unified if "MacBook" in u["item"])
        self.assertEqual(mac["one_off"], "是")
        tuition = next(u for u in unified if "托育" in u["item"])
        self.assertEqual(tuition["one_off"], "否")

        # 校验 #20 全局不变量
        for u in unified:
            if u["scope"] == "真实消费":
                self.assertIn(u["tier"], VALID_RECORD_TIERS)
                if u["tier"] == "未分层":
                    self.assertEqual(u["cat1"], "其他日常消费")

        # 校验 #16 税费扣除 FCF 但不影响安全跑道日常月均 & #17 13列旧账本回查兼容
        with tempfile.TemporaryDirectory() as tmpdir:
            csv15 = Path(tmpdir) / "合并财务明细账_2025.csv"
            export_csv(unified, str(csv15))
            p15 = compare_years._analyze_single_csv("2025", str(csv15), rules=rules)
            self.assertEqual(p15["tax_out"], Decimal("2500.00"))
            self.assertEqual(p15["one_off_cons"], Decimal("8000.00"))
            self.assertEqual(
                p15["household_fcf"],
                p15["total_revenue"] - p15["cons_out"] - p15["debt_out"] - p15["sunk_out"] - Decimal("2500.00"),
            )

            # 剥离最后 2 列构造 13 列旧账本，验证 compare_years 与 build_dashboard 均能回查补全
            csv13 = Path(tmpdir) / "合并财务明细账_2024.csv"
            with open(csv15, "r", encoding="utf-8-sig") as fin, open(csv13, "w", encoding="utf-8-sig", newline="") as fout:
                reader = csv.reader(fin)
                writer = csv.writer(fout)
                for row in reader:
                    writer.writerow(row[:13])
            p13 = compare_years._analyze_single_csv("2024", str(csv13), rules=rules)
            self.assertEqual(p13["cons_by_tier"], p15["cons_by_tier"])
            self.assertEqual(p13["one_off_cons"], p15["one_off_cons"])
            d13 = build_dashboard._aggregate_year("2024", str(csv13), rules=rules)
            self.assertEqual(d13["tax"], 2500.0)
            self.assertEqual(d13["oneOffCons"], 8000.0)

        # 校验 #18 仅写 cat1 追加至该 cat1 首条规则
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "rules.custom.json"
            cfg_path.write_text(json.dumps({
                "extends": "base",
                "consumption_rules": [{"cat1": "餐饮与生鲜", "keywords": ["楼下专属水果店"]}],
            }, ensure_ascii=False), encoding="utf-8")
            merged = load_rules(str(cfg_path))
            first_food = next(r for r in merged["consumption_rules"] if r["cat1"] == "餐饮与生鲜")
            self.assertIn("楼下专属水果店", first_food["keywords"])

        # 校验 #19 合并后重复 (cat1, cat2) 加载报错
        dup_rules = {
            "consumption_rules": [
                {"cat1": "餐饮与生鲜", "cat2": "咖啡茶饮", "tier": "弹性品质", "keywords": ["A"]},
                {"cat1": "餐饮与生鲜", "cat2": "咖啡茶饮", "tier": "弹性品质", "keywords": ["B"]},
            ]
        }
        with self.assertRaises(ValueError):
            validate_rules(dup_rules)

    def test_recurring_bills_detection_and_no_double_counting(self) -> None:
        """验证月付/季付/年付自动挖掘与防重复扣减勾稽守恒。"""
        records = []
        # 1. 月付房贷月供（12 期，基础刚需，不可暂停）
        for m in range(1, 13):
            records.append({
                "date": f"2025-{m:02d}-10", "month": f"2025-{m:02d}",
                "source": "招商银行", "scope": "债务偿还",
                "cat1": "刚性债务偿还", "cat2": "房贷月供",
                "direction": "支出", "amount": Decimal("5000.00"), "net": Decimal("-5000.00"),
                "counterparty": "招商银行个贷", "item": "住房按揭贷款还款",
                "tier": "", "one_off": "否",
            })
        # 2. 月付可暂停数字订阅（6 期，弹性品质，可暂停）
        for m in range(1, 7):
            records.append({
                "date": f"2025-{m:02d}-05", "month": f"2025-{m:02d}",
                "source": "支付宝", "scope": "真实消费",
                "cat1": "数字订阅与会员", "cat2": "软件与云服务",
                "direction": "支出", "amount": Decimal("68.00"), "net": Decimal("-68.00"),
                "counterparty": "支付宝-云盘会员(001)", "item": "自动续费",
                "tier": "弹性品质", "one_off": "否",
            })
        # 3. 季付物业费（4 期：1/4/7/10 月，基础刚需，不可暂停）
        for m in (1, 4, 7, 10):
            records.append({
                "date": f"2025-{m:02d}-12", "month": f"2025-{m:02d}",
                "source": "微信", "scope": "真实消费",
                "cat1": "居家与水电通信", "cat2": "物业水电燃气",
                "direction": "支出", "amount": Decimal("900.00"), "net": Decimal("-900.00"),
                "counterparty": "阳光物业服务", "item": "季度物业费",
                "tier": "基础刚需", "one_off": "否",
            })
        # 4. 年付商业医疗险（2025-04 单年 1 期 >=500 元，契约保障，不可暂停）
        records.append({
            "date": "2025-04-15", "month": "2025-04",
            "source": "支付宝", "scope": "真实消费",
            "cat1": "人身保险", "cat2": "健康险",
            "direction": "支出", "amount": Decimal("3600.00"), "net": Decimal("-3600.00"),
            "counterparty": "示例人寿保险", "item": "百万医疗险续保",
            "tier": "契约保障", "one_off": "否",
        })
        # 5. 日常浮动刚需（每月生鲜买菜 1200 元，不同商户/金额波动，不应被误识为固定账单）
        for m in range(1, 13):
            records.append({
                "date": f"2025-{m:02d}-18", "month": f"2025-{m:02d}",
                "source": "微信", "scope": "真实消费",
                "cat1": "餐饮与生鲜", "cat2": "生鲜买菜",
                "direction": "支出", "amount": Decimal(str(900 + (m % 4) * 200)),
                "net": Decimal(str(-(900 + (m % 4) * 200))),
                "counterparty": f"菜市场商户{m}", "item": "买菜",
                "tier": "基础刚需", "one_off": "否",
            })
        # 6. 一次性大件（应进入 one_off_outliers，不计入日常浮动刚需）
        records.append({
            "date": "2025-06-18", "month": "2025-06",
            "source": "支付宝", "scope": "真实消费",
            "cat1": "日用网购与休闲", "cat2": "数码家电",
            "direction": "支出", "amount": Decimal("8000.00"), "net": Decimal("-8000.00"),
            "counterparty": "Apple Store", "item": "MacBook",
            "tier": "弹性品质", "one_off": "是",
        })

        bills, matched = detect_recurring_bills(records)
        by_name = {b["name"]: b for b in bills}
        self.assertIn("房贷月供", by_name)
        self.assertEqual(by_name["房贷月供"]["cycle"], "monthly")
        self.assertFalse(by_name["房贷月供"]["cancellable"])
        self.assertEqual(by_name["房贷月供"]["evidence_count"], 12)

        self.assertIn("云盘会员", by_name)
        self.assertEqual(by_name["云盘会员"]["cycle"], "monthly")
        self.assertTrue(by_name["云盘会员"]["cancellable"])

        self.assertIn("阳光物业服务", by_name)
        self.assertEqual(by_name["阳光物业服务"]["cycle"], "quarterly")
        self.assertEqual(by_name["阳光物业服务"]["due_months"], [1, 4, 7, 10])
        self.assertFalse(by_name["阳光物业服务"]["cancellable"])

        self.assertIn("示例人寿保险", by_name)
        self.assertEqual(by_name["示例人寿保险"]["cycle"], "yearly")
        self.assertEqual(by_name["示例人寿保险"]["due_months"], [4])
        self.assertFalse(by_name["示例人寿保险"]["cancellable"])

        # 防重复扣减与勾稽守恒：12个月满期下 日常浮动刚需 + 月化周期刚需 == 原刚性月均
        baseline, recon = compute_burn_baseline(records, bills, matched, month_count=12)
        self.assertEqual(baseline["monthly_floating_rigid_burn"], 1200.0)
        self.assertEqual(baseline["monthly_recurring_rigid_burn"], 5600.0)  # 5000 + 900/3 + 3600/12
        self.assertEqual(baseline["monthly_cancellable_subscriptions"], 68.0)
        self.assertAlmostEqual(
            baseline["monthly_floating_rigid_burn"] + recon["matched_rigid_hist_monthly"],
            recon["orig_monthly_rigid_burn"],
            places=2,
        )
        self.assertAlmostEqual(
            baseline["monthly_floating_rigid_burn"] + baseline["monthly_recurring_rigid_burn"],
            recon["orig_monthly_rigid_burn"],
            places=2,
        )

    def test_finance_summary_schema_and_90d_guard(self) -> None:
        """验证 finance_summary.json schema 1.0 与 90 天防断流测算（含缺省现金与红灯预警）。"""
        summary = {
            "schema_version": "1.0",
            "generated_at": "2026-12-17",
            "period": {"start": "2026-01-01", "end": "2026-03-31", "months": 3},
            "ending_balance": {
                "known_bank_balance": 12000.0,
                "source": "招商银行借记卡流水期末勾稽余额",
                "note": "仅含已导入借记卡，不含未导入理财/现金账户",
            },
            "burn_baseline": {
                "monthly_floating_rigid_burn": 2000.0,
                "monthly_recurring_rigid_burn": 4300.0,
                "monthly_cancellable_subscriptions": 100.0,
            },
            "recurring_bills": [
                {
                    "name": "房贷月供", "amount": 4000.0, "cycle": "monthly",
                    "due_months": list(range(1, 13)), "due_day_est": 10,
                    "category": "房贷月供", "rigidity": "基础刚需",
                    "cancellable": False, "confidence": "high", "evidence_count": 3,
                },
                {
                    "name": "商业医疗险", "amount": 3600.0, "cycle": "yearly",
                    "due_months": [4], "due_day_est": 15,
                    "category": "人身保险", "rigidity": "契约保障",
                    "cancellable": False, "confidence": "medium", "evidence_count": 1,
                },
                {
                    "name": "视频与AI会员", "amount": 100.0, "cycle": "monthly",
                    "due_months": list(range(1, 13)), "due_day_est": 5,
                    "category": "数字订阅与会员", "rigidity": "弹性品质",
                    "cancellable": True, "confidence": "high", "evidence_count": 3,
                },
            ],
            "one_off_outliers": [],
        }

        # 0. 不传 start_month 时默认取当前系统月（不沿用旧账单 period.end）
        from datetime import date
        g_default = compute_90d_cashflow_guard(summary, current_cash=None)
        self.assertEqual(g_default["start_month"], date.today().strftime("%Y-%m"))
        self.assertIn("2026-01-01 ~ 2026-03-31", g_default["formula_note"])

        # 1. 未传 current_cash：不报错，返回 missing_cash，但仍列出到期大额账单与可暂停订阅
        g_missing = compute_90d_cashflow_guard(summary, current_cash=None, start_month="2026-04")
        self.assertEqual(g_missing["status"], "missing_cash")
        self.assertIsNone(g_missing["min_balance"])
        self.assertEqual(g_missing["start_month"], "2026-04")
        self.assertEqual(g_missing["end_month"], "2026-06")
        self.assertEqual(g_missing["cancellable_monthly_saving"], 100.0)
        self.assertTrue(any(b["name"] == "商业医疗险" and b["month"] == "2026-04" for b in g_missing["upcoming_major_bills"]))

        # 2. 传入现金 20000：4月出9700(余10300)，5月出6100(余4200)，6月出6100(余-1900) -> 红灯
        g_low = compute_90d_cashflow_guard(summary, current_cash=20000.0, start_month="2026-04")
        self.assertEqual(g_low["status"], "red_alert")
        self.assertTrue(g_low["red_alert"])
        self.assertEqual(g_low["min_balance_month"], "2026-06")
        self.assertEqual(g_low["min_balance"], -1900.0)

        # 3. 传入充足现金 50000：安全绿灯
        g_ok = compute_90d_cashflow_guard(summary, current_cash=50000.0, start_month="2026-04")
        self.assertEqual(g_ok["status"], "ok")
        self.assertFalse(g_ok["red_alert"])
        self.assertEqual(g_ok["min_balance"], 28100.0)

    def test_cli_and_dashboard_finance_summary_and_guard_compat(self) -> None:
        """端到端验证 run_analysis 输出 finance_summary.json 且 build_dashboard 在有无 --current-cash 下均正常。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_csv = Path(tmpdir) / "合并财务明细账_2025.csv"
            out_fs = Path(tmpdir) / "finance_summary.json"
            out_html_no_cash = Path(tmpdir) / "dashboard_no_cash.html"
            out_html_with_cash = Path(tmpdir) / "dashboard_with_cash.html"

            r1 = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "run_analysis.py"),
                    "--bill-dir", str(self.demo_dir),
                    "--config", str(self.demo_rules),
                    "--start-date", "2025-01-01",
                    "--end-date", "2025-06-30",
                    "--out-csv", str(out_csv),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r1.returncode, 0, msg=r1.stderr)
            self.assertTrue(out_fs.exists())
            fs_data = json.loads(out_fs.read_text(encoding="utf-8"))
            self.assertEqual(fs_data["schema_version"], "1.0")
            for k in ("period", "ending_balance", "burn_baseline", "recurring_bills", "one_off_outliers"):
                self.assertIn(k, fs_data)

            # 不传 --current-cash 正常出看板
            r2 = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "build_dashboard.py"),
                    "--root", tmpdir, "--out", str(out_html_no_cash),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r2.returncode, 0, msg=r2.stderr)
            html_no_cash = out_html_no_cash.read_text(encoding="utf-8")
            self.assertIn("panel-guard-90d", html_no_cash)
            self.assertIn("missing_cash", html_no_cash)

            # 传入 --current-cash 正常出看板并写入测算值
            r3 = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "build_dashboard.py"),
                    "--root", tmpdir, "--out", str(out_html_with_cash),
                    "--current-cash", "15000",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r3.returncode, 0, msg=r3.stderr)
            html_with_cash = out_html_with_cash.read_text(encoding="utf-8")
            self.assertIn("red_alert", html_with_cash)

    def test_empty_records_summarize_and_missing_bill_dir_guard(self):
        """验证空记录调用 summarize 不触发 float.quantize 崩溃，且 --bill-dir 不存在时提前报错且不覆盖已有 CSV。"""
        summary = summarize(
            [],
            cmb_recon={'file': None, 'total_records': 0, 'opening_balance': '0.00', 'closing_balance': '0.00', 'mismatch_count': 0, 'mismatches': [], 'accounts': []},
            unknown_summaries=[],
            cc_stats={'uncovered_credit_repayments': []},
            start_date='2025-01-01',
            end_date='2025-12-31',
        )
        self.assertEqual(summary['core_metrics']['real_consumption'], '0')
        self.assertEqual(summary['core_metrics']['monthly_avg_consumption'], '0.00')
        self.assertEqual(summary['core_metrics']['monthly_avg_recurring_consumption'], '0.00')

        with tempfile.TemporaryDirectory() as tmpdir:
            out_csv = Path(tmpdir) / "existing.csv"
            out_csv.write_text("keep-me\n", encoding="utf-8")
            missing_dir = Path(tmpdir) / "not-exist-dir"
            r = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "run_analysis.py"),
                    "--bill-dir", str(missing_dir),
                    "--config", str(self.demo_rules),
                    "--out-csv", str(out_csv),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("账单目录不存在", r.stderr)
            self.assertEqual(out_csv.read_text(encoding="utf-8"), "keep-me\n")

    def test_finance_summary_monotonic_and_stale_guard(self) -> None:
        """验证 run_analysis 不被历史年份静默倒退覆盖，且 build_dashboard 自动识别过期摘要并回退重算。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            out_csv = tmp / "合并财务明细账_2025.csv"
            fs_path = tmp / "finance_summary.json"
            newer_summary = {
                "schema_version": "1.0",
                "generated_at": "2026-12-01",
                "period": {"start": "2026-01-01", "end": "2026-11-30", "months": 11},
                "ending_balance": {"known_bank_balance": 9999.0, "source": "test", "note": ""},
                "burn_baseline": {
                    "monthly_floating_rigid_burn": 1000.0,
                    "monthly_recurring_rigid_burn": 2000.0,
                    "monthly_cancellable_subscriptions": 0.0,
                },
                "recurring_bills": [],
                "one_off_outliers": [],
            }
            fs_path.write_text(json.dumps(newer_summary, ensure_ascii=False), encoding="utf-8")

            # 1. 默认输出路径下补跑 2025 年，不应覆盖已有 2026-11-30 的 finance_summary.json
            r1 = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "run_analysis.py"),
                    "--bill-dir", str(self.demo_dir),
                    "--config", str(self.demo_rules),
                    "--start-date", "2025-01-01",
                    "--end-date", "2025-12-31",
                    "--out-csv", str(out_csv),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r1.returncode, 0, msg=r1.stderr)
            self.assertIn("保留现有", r1.stdout)
            kept = json.loads(fs_path.read_text(encoding="utf-8"))
            self.assertEqual(kept["period"]["end"], "2026-11-30")

            # 2. 放入过期的 2024 年 finance_summary.json，build_dashboard 应自动回退至最新 2025 CSV 重算
            stale_summary = dict(newer_summary)
            stale_summary["period"] = {"start": "2024-01-01", "end": "2024-12-31", "months": 12}
            fs_path.write_text(json.dumps(stale_summary, ensure_ascii=False), encoding="utf-8")
            out_html = tmp / "finance_dashboard.html"
            r2 = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "build_dashboard.py"),
                    "--root", str(tmp),
                    "--out", str(out_html),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r2.returncode, 0, msg=r2.stderr)
            self.assertIn("已过期", r2.stdout)
            html = out_html.read_text(encoding="utf-8")
            self.assertNotIn('"end": "2024-12-31"', html)
            self.assertIn("2025-", html)

    def test_multiple_loans_same_cat2_grouped_separately(self) -> None:
        """验证同一二级类目（消费贷与分期）下多笔不同贷款账号会被拆分为独立的周期账单。"""
        records = []
        loans = [
            ("6121000000000001", Decimal("8500.00"), range(1, 12)),
            ("6121000000000002", Decimal("2600.00"), range(5, 12)),
            ("6121000000000003", Decimal("1740.00"), range(5, 12)),
        ]
        for acct, amt, months in loans:
            for m in months:
                records.append({
                    "date": f"2026-{m:02d}-15", "month": f"2026-{m:02d}",
                    "source": "招商银行", "scope": "债务偿还",
                    "cat1": "刚性债务偿还", "cat2": "消费贷与分期",
                    "direction": "支出", "amount": amt, "net": -amt,
                    "counterparty": f"招商银行股份有限公司 {acct}", "item": "个贷交易",
                    "tier": "", "one_off": "否",
                })

        bills, matched = detect_recurring_bills(records)
        by_name = {b["name"]: b for b in bills}
        self.assertEqual(len(bills), 3)
        self.assertEqual(by_name["消费贷与分期(0001)"]["amount"], 8500.0)
        self.assertEqual(by_name["消费贷与分期(0001)"]["evidence_count"], 11)
        self.assertEqual(by_name["消费贷与分期(0002)"]["amount"], 2600.0)
        self.assertEqual(by_name["消费贷与分期(0002)"]["evidence_count"], 7)
        self.assertEqual(by_name["消费贷与分期(0003)"]["amount"], 1740.0)
        self.assertEqual(by_name["消费贷与分期(0003)"]["evidence_count"], 7)
        self.assertEqual(len(matched), len(records))

    def test_settled_recurring_excluded_from_90d_guard(self) -> None:
        """验证 settled_recurring 配置保留历史流水且不污染浮动刚需，同时从未来 90 天预测中剔除已结清贷款。"""
        records = []
        for m in range(1, 12):
            records.append({
                "date": f"2026-{m:02d}-11", "month": f"2026-{m:02d}",
                "source": "招商银行", "scope": "债务偿还",
                "cat1": "刚性债务偿还", "cat2": "消费贷与分期",
                "direction": "支出", "amount": Decimal("8500.00"), "net": Decimal("-8500.00"),
                "counterparty": "招商银行股份有限公司 6121000000000001", "item": "个贷交易",
                "tier": "", "one_off": "否",
            })
        for m in range(5, 12):
            records.append({
                "date": f"2026-{m:02d}-11", "month": f"2026-{m:02d}",
                "source": "招商银行", "scope": "债务偿还",
                "cat1": "刚性债务偿还", "cat2": "消费贷与分期",
                "direction": "支出", "amount": Decimal("2600.00"), "net": Decimal("-2600.00"),
                "counterparty": "招商银行股份有限公司 6121000000000002", "item": "个贷交易",
                "tier": "", "one_off": "否",
            })

        summary = build_finance_summary(
            records,
            settled_recurring=[{"name": "消费贷与分期(0001)", "end_month": "2026-11", "note": "2026-11 已结清"}],
        )
        # 已结清贷款不回流到日常浮动刚需池
        self.assertEqual(summary["burn_baseline"]["monthly_floating_rigid_burn"], 0.0)
        by_name = {b["name"]: b for b in summary["recurring_bills"]}
        self.assertEqual(by_name["消费贷与分期(0001)"]["end_month"], "2026-11")
        self.assertEqual(by_name["消费贷与分期(0001)"]["settled_note"], "2026-11 已结清")

        guard = compute_90d_cashflow_guard(summary, current_cash=30000, start_month="2026-12")
        upcoming_names = {b["name"] for b in guard["upcoming_major_bills"]}
        self.assertNotIn("消费贷与分期(0001)", upcoming_names)
        self.assertIn("消费贷与分期(0002)", upcoming_names)
        self.assertEqual(guard["one_month_rigid_burn"], 2600.0)
        self.assertEqual(guard["monthly_projection"][0]["recurring_due_total"], 2600.0)


if __name__ == "__main__":
    unittest.main()
