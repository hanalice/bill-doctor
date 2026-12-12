"""Bill Doctor 核心流水线单元测试（仅使用 Python 标准库 unittest）。"""

from __future__ import annotations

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

from finance_pipeline.engine import classify_consumption, load_rules, merge_four_way, summarize  # noqa: E402
from finance_pipeline.parsers import PdfReader, _normalize_cjk_spaces, parse_alipay_csv  # noqa: E402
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
        """端到端验证 Demo 样例通过 CLI 生成 13 列 CSV 与离线 HTML 看板。"""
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
        """回归验证防误吸排除词、新增人身保险/人情与宴请、税费与政务隔离及微信转账退回不产生负消费。"""
        rules = load_rules(str(self.demo_rules))

        # 1. 个税补税不再被居家水电误吸，而是进入非消费口径「税费与政务」
        cat1, _ = classify_consumption(rules, "支付宝", "公共服务", "国家税务总局", "个人所得税年度汇算补税")
        self.assertEqual(cat1, "税费与政务")

        # 2. 宴会酒店归入「人情与宴请」而非「旅行与酒店」
        cat1, _ = classify_consumption(rules, "支付宝", "酒店旅游", "百鸿金棠宴会酒店", "宝宝周岁宴席")
        self.assertEqual(cat1, "人情与宴请")

        # 3. 重疾险/百万医疗归入「人身保险」而非「用车与车险」
        cat1, _ = classify_consumption(rules, "支付宝", "保险", "平安人寿保险", "商业险-重疾险年缴")
        self.assertEqual(cat1, "人身保险")

        # 4. 云南白药牙膏与医院停车场不被「医疗健康」误吸
        cat1, _ = classify_consumption(rules, "支付宝", "日用百货", "京东自营", "云南白药牙膏家庭装")
        self.assertEqual(cat1, "日用网购与休闲")
        cat1, _ = classify_consumption(rules, "微信", "商户消费", "市人民医院停车场", "停车缴费")
        self.assertEqual(cat1, "用车与车险")

        # 5. 端到端验证：个税补税落入 scope=税费与政务，微信转账退回落入 scope=其他收入（不产生负数真实消费）
        alipay = [
            {
                "date": "2025-03-15",
                "month": "2025-03",
                "category": "公共服务",
                "counterparty": "国家税务总局",
                "item": "个人所得税年度汇算补税",
                "direction": "支出",
                "amount": Decimal("2500.00"),
                "method": "余额",
                "status": "交易成功",
                "remark": "",
            }
        ]
        wechat = [
            {
                "date": "2025-03-16",
                "month": "2025-03",
                "category": "转账",
                "counterparty": "/",
                "item": "转账-对方未收退回",
                "direction": "收入",
                "amount": Decimal("1800.00"),
                "method": "零钱",
                "status": "已全额退还",
                "remark": "",
            }
        ]
        unified, _ = merge_four_way([], alipay, wechat, [], rules, "2025-01-01", "2025-12-31")
        tax_rows = [u for u in unified if u["scope"] == "税费与政务"]
        self.assertEqual(len(tax_rows), 1)
        self.assertEqual(tax_rows[0]["net"], Decimal("-2500.00"))
        real_cons = [u for u in unified if u["scope"] == "真实消费"]
        self.assertEqual(len(real_cons), 0)
        other_in = [u for u in unified if u["scope"] == "其他收入" and u["cat1"] == "零星转账退回"]
        self.assertEqual(len(other_in), 1)


if __name__ == "__main__":
    unittest.main()
