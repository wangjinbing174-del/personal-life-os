#!/usr/bin/env python3
"""Initialize synthetic demo data for Personal Life OS (Health + Finance).

100% synthetic data for testing, previews, and screenshots.
Safe to run multiple times; overwrites demo outputs only.
"""
from __future__ import annotations

import csv
import datetime
import json
import subprocess
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEALTH_SCRIPT = ROOT / "01_健康管理" / "脚本" / "health_db.py"
HEALTH_DB = ROOT / "01_健康管理" / "数据" / "health.db"
FINANCE_ROOT = ROOT / "02_财务管理"
DEMO_REPORT = FINANCE_ROOT / "复盘报告" / "demo_2025复盘"


def run_cmd(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        print("STDOUT:", res.stdout)
        print("STDERR:", res.stderr)
        raise SystemExit(f"Command failed ({res.returncode}): {' '.join(cmd)}")


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def seed_health_demo() -> None:
    print("[Health] Seeding synthetic health.db ...")
    if HEALTH_DB.exists():
        HEALTH_DB.unlink()

    # Settings
    settings = [
        ("height_cm", "身高", "175", "cm"),
        ("initial_weight_kg", "初始体重", "72.4", "kg"),
        ("target_weight_kg", "目标体重", "66.0", "kg"),
        ("calorie_target_kcal", "每日热量目标", "1800", "kcal"),
        ("protein_target_g", "每日蛋白目标", "120", "g"),
    ]
    for key, label, value, unit in settings:
        run_cmd([sys.executable, str(HEALTH_SCRIPT), "set-setting", "--key", key, "--label", label, "--value", value, "--unit", unit])

    # 14 days of synthetic weights, meals, workouts
    start_date = datetime.date(2025, 11, 1)
    weights = [72.4, 72.2, 72.0, 71.9, 71.7, 71.8, 71.5, 71.3, 71.2, 71.0, 70.9, 70.7, 70.6, 70.4]
    for i, w in enumerate(weights):
        d = (start_date + datetime.timedelta(days=i)).isoformat()
        run_cmd([sys.executable, str(HEALTH_SCRIPT), "log-weight", "--date", d, "--kg", str(w), "--condition", "晨起空腹"])
        run_cmd([
            sys.executable, str(HEALTH_SCRIPT), "log-meal",
            "--date", d, "--meal-type", "早餐", "--food", "燕麦牛奶+水煮蛋2个+蓝莓",
            "--kcal", "450", "--protein", "28", "--carbs", "52", "--fat", "12",
        ])
        run_cmd([
            sys.executable, str(HEALTH_SCRIPT), "log-meal",
            "--date", d, "--meal-type", "午餐", "--food", "香煎鸡胸肉+杂粮饭+清炒西兰花",
            "--kcal", "680", "--protein", "52", "--carbs", "70", "--fat", "16",
        ])
        run_cmd([
            sys.executable, str(HEALTH_SCRIPT), "log-meal",
            "--date", d, "--meal-type", "晚餐", "--food", "番茄豆腐肥牛汤+生菜",
            "--kcal", "560", "--protein", "38", "--carbs", "34", "--fat", "22",
        ])
        if i % 2 == 0:
            wtype = ["上肢推力量训练", "下肢与核心力量训练", "上肢拉力量训练", "户外慢跑 5km"][(i // 2) % 4]
            run_cmd([
                sys.executable, str(HEALTH_SCRIPT), "log-workout",
                "--date", d, "--type", wtype, "--summary", f"完成{wtype}（45分钟，体感良好）", "--duration", "45",
            ])

    run_cmd([sys.executable, str(HEALTH_SCRIPT), "log-waist", "--date", "2025-11-01", "--cm", "84.0"])
    run_cmd([sys.executable, str(HEALTH_SCRIPT), "log-waist", "--date", "2025-11-14", "--cm", "82.2"])
    run_cmd([
        sys.executable, str(HEALTH_SCRIPT), "log-event",
        "--date", "2025-11-05", "--type", "补剂", "--item", "维生素D3", "--detail", "每日随午餐1粒（示例）",
    ])
    run_cmd([sys.executable, str(HEALTH_SCRIPT), "render-dashboard"])
    print("[Health] Demo health.db, 健康总览.md, 健康看板.html & daily logs ready!")


def seed_finance_demo() -> None:
    print("[Finance] Seeding synthetic 2025 finance demo dataset ...")
    baseline_dir = DEMO_REPORT / "基础口径数据"
    norm_dir = DEMO_REPORT / "审计数据" / "原始归一化"
    baseline_dir.mkdir(parents=True, exist_ok=True)
    norm_dir.mkdir(parents=True, exist_ok=True)

    # Synthetic transactions spanning 2025-01 to 2025-06
    txs = []
    idx = 1

    def add_tx(date: str, time_s: str, source: str, direction: str, amount: str, category: str, counterparty: str, desc: str, pm: str = "银行卡"):
        nonlocal idx
        tid = f"DEMO_{idx:04d}"
        txs.append({
            "id": tid,
            "date": date,
            "time": time_s,
            "source": source,
            "direction": direction,
            "amount": amount,
            "category": category,
            "payment_method": pm,
            "counterparty": counterparty,
            "description": desc,
            "status": "交易成功",
            "transaction_id": f"TXN_{tid}",
            "notes": "合成演示数据",
        })
        idx += 1

    for m in range(1, 7):
        ym = f"2025-{m:02d}"
        # Salary + freelance income
        add_tx(f"{ym}-05", "10:00:00", "ICBC", "income", "12500.00", "兼职与薪资", "示例科技有限公司", "月度工资代发")
        if m in (2, 4, 6):
            add_tx(f"{ym}-18", "15:20:00", "WeChat Pay", "income", "2400.00", "其他收入", "示例客户工作室", "设计项目尾款")
        # Fixed expenses: rent, utilities, telecom
        add_tx(f"{ym}-01", "09:10:00", "Alipay", "expense", "2800.00", "住宿", "示例公寓管理", "月度房租")
        add_tx(f"{ym}-03", "11:00:00", "Alipay", "expense", "245.50", "住宿", "国家电网/水务", "水电物业费")
        add_tx(f"{ym}-06", "08:30:00", "WeChat Pay", "expense", "89.00", "通信", "中国联通", "手机话费充值")
        # Daily living: dining, coffee, groceries, transit
        add_tx(f"{ym}-08", "12:15:00", "WeChat Pay", "expense", "480.00", "餐饮", "美团外卖/餐厅", "日常正餐与外卖汇总")
        add_tx(f"{ym}-10", "14:20:00", "WeChat Pay", "expense", "136.00", "餐饮", "瑞幸咖啡", "咖啡茶饮")
        add_tx(f"{ym}-12", "19:00:00", "Alipay", "expense", "520.00", "购物", "盒马/超市", "日用百货与生鲜食材")
        add_tx(f"{ym}-14", "08:45:00", "Alipay", "expense", "210.00", "交通", "地铁公交出行", "月度公共交通")
        # Growth & tools
        add_tx(f"{ym}-16", "20:00:00", "Alipay", "expense", "168.00", "数字服务", "AI工具与云盘订阅", "月度软件会员订阅")
        add_tx(f"{ym}-20", "18:30:00", "WeChat Pay", "expense", "299.00", "运动健身", "乐刻健身", "健身月卡")
        # Shopping
        add_tx(f"{ym}-22", "21:10:00", "Alipay", "expense", "650.00", "购物", "京东自营", "电商购物日用品")
        # Investment & savings wallet (internal transfer so excluded from living expense)
        add_tx(f"{ym}-10", "10:05:00", "CCB", "expense", "1500.00", "内部转账", "建设银行积金积存", "积金积存定投买入")
        add_tx(f"{ym}-11", "10:10:00", "Alipay", "expense", "1000.00", "内部转账", "支付宝情侣小荷包", "转入共同小荷包")

    # Insurance & travel & one refund
    add_tx("2025-03-02", "09:00:00", "Alipay", "expense", "680.00", "医疗", "众安保险", "年度商业医疗险保费")
    add_tx("2025-05-01", "11:30:00", "Alipay", "expense", "1850.00", "旅游", "携程旅行", "五一短途旅行机酒")
    add_tx("2025-04-25", "16:00:00", "CCB", "income", "500.00", "内部转账", "建设银行积金赎回", "积金赎回测试")

    tx_fields = ["id", "date", "time", "source", "direction", "amount", "category", "payment_method", "counterparty", "description", "status", "transaction_id", "notes"]
    write_csv(norm_dir / "归一化全量交易.csv", tx_fields, txs)
    write_csv(baseline_dir / "清洗后交易明细.csv", tx_fields, txs)
    write_csv(baseline_dir / "去重审计记录.csv", ["id", "action", "reason"], [])
    write_csv(baseline_dir / "退款匹配记录.csv", ["refund_id", "expense_id", "amount", "status"], [])
    write_csv(baseline_dir / "AA分摊冲减记录.csv", ["aa_id", "expense_id", "amount", "status"], [])
    write_csv(baseline_dir / "资产转售核对.csv", ["resale_id", "purchase_id", "amount", "status"], [])
    write_csv(norm_dir / "账单源核对表.csv", ["source_file", "source", "status"], [
        {"source_file": "demo_wechat_2025.csv", "source": "WeChat Pay", "status": "PASS"},
        {"source_file": "demo_alipay_2025.csv", "source": "Alipay", "status": "PASS"},
        {"source_file": "demo_bank_2025.csv", "source": "ICBC", "status": "PASS"},
    ])
    (norm_dir / "账单源文件清单.json").write_text(json.dumps([
        {"source_file": "demo_wechat_2025.csv", "source": "WeChat Pay", "parsed_rows": sum(t["source"] == "WeChat Pay" for t in txs), "header_row": 1},
        {"source_file": "demo_alipay_2025.csv", "source": "Alipay", "parsed_rows": sum(t["source"] == "Alipay" for t in txs), "header_row": 1},
        {"source_file": "demo_bank_2025.csv", "source": "ICBC/CCB", "parsed_rows": sum(t["source"] in {"ICBC", "CCB"} for t in txs), "header_row": 1},
    ], ensure_ascii=False, indent=2), encoding="utf-8")

    # Compute baseline summaries strictly matching verify_analysis.py equations
    gross_exp = Decimal("0.00")
    true_inc = Decimal("0.00")
    cat_map: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    inc_map: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    month_exp: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    month_inc: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))

    for t in txs:
        amt = Decimal(t["amount"])
        m = t["date"][:7]
        if t["category"] == "内部转账":
            continue
        if t["direction"] == "expense":
            gross_exp += amt
            cat_map[t["category"]] += amt
            month_exp[m] += amt
        elif t["direction"] == "income":
            true_inc += amt
            inc_map[t["category"]] += amt
            month_inc[m] += amt

    write_csv(baseline_dir / "基础分类汇总.csv", ["category", "net"], [{"category": k, "net": f"{v:.2f}"} for k, v in sorted(cat_map.items())])
    write_csv(baseline_dir / "基础收入汇总.csv", ["category", "amount"], [{"category": k, "amount": f"{v:.2f}"} for k, v in sorted(inc_map.items())])
    months = sorted(set(month_exp.keys()) | set(month_inc.keys()))
    write_csv(baseline_dir / "基础月度汇总.csv", ["month", "actual_expense", "true_income"], [
        {"month": m, "actual_expense": f"{month_exp[m]:.2f}", "true_income": f"{month_inc[m]:.2f}"} for m in months
    ])

    summary = {
        "period": {"start": "2025-01-01", "end": "2025-06-30"},
        "totals": {
            "gross_expense": float(gross_exp),
            "matched_refunds": 0.0,
            "aa_reimbursements": 0.0,
            "linked_asset_resale": 0.0,
            "actual_expense": float(gross_exp),
            "true_income": float(true_inc),
            "net": float(true_inc - gross_exp),
        },
        "counts": {
            "raw_transactions_in_period": len(txs),
            "unmatched_refunds": 0,
            "dedupe_candidates_kept": 0,
        },
    }
    (baseline_dir / "基础汇总数据.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # Run the full finance review pipeline
    scripts_dir = FINANCE_ROOT / "脚本"
    verify_dir = DEMO_REPORT / "核验报告"
    verify_dir.mkdir(parents=True, exist_ok=True)
    workbook_data = DEMO_REPORT / "审计数据" / "工作簿数据源.json"

    run_cmd([
        sys.executable, str(scripts_dir / "enrich_finance_analysis.py"),
        "--analysis", str(DEMO_REPORT),
        "--rules", str(scripts_dir / "finance_rules.example.json"),
    ])
    run_cmd([
        sys.executable, str(scripts_dir / "verify_analysis.py"),
        "--analysis", str(DEMO_REPORT),
        "--normalization", str(norm_dir),
        "--output", str(verify_dir),
    ])
    run_cmd([
        sys.executable, str(scripts_dir / "prepare_workbook_data.py"),
        "--analysis", str(DEMO_REPORT),
        "--normalization", str(norm_dir),
        "--verification", str(verify_dir),
        "--output", str(workbook_data),
    ])
    run_cmd([
        sys.executable, str(scripts_dir / "build_finance_workbook.py"),
        str(workbook_data), str(DEMO_REPORT),
    ])
    run_cmd([
        sys.executable, str(scripts_dir / "update_finance_overview.py"),
        "--report-dir", str(DEMO_REPORT),
        "--overview", str(FINANCE_ROOT / "财务总览.md"),
    ])
    print("[Finance] Demo pipeline, 勾稽核验, 财务复盘看板.html, Excel & 财务总览.md ready!")


if __name__ == "__main__":
    seed_health_demo()
    seed_finance_demo()
    print("\nAll Personal Life OS demo data initialized & verified successfully!")
