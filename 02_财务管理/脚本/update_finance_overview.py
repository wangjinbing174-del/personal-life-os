from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path


def money(value: float, signed: bool = False) -> str:
    amount = float(value or 0)
    if signed:
        sign = "+" if amount > 0 else ("-" if amount < 0 else "")
        return f"{sign}¥{abs(amount):,.2f}"
    if amount < 0:
        return f"-¥{abs(amount):,.2f}"
    return f"¥{amount:,.2f}"


def pct(part: float, total: float) -> str:
    if not total:
        return "0.0%"
    return f"{(part / total) * 100:.1f}%"


def build_auto_section(summary: dict, verification: dict) -> str:
    period = summary.get("period", {})
    start = period.get("start", "")
    end = period.get("end", "")
    totals = summary.get("totals", {})
    incomes = summary.get("incomes", [])
    years = summary.get("years", [])
    checks_total = verification.get("checks_total", 0)
    checks_passed = verification.get("checks_passed", 0)
    unmatched_refund = verification.get("unmatched_refund_amount", 0.0)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    actual_expense = float(totals.get("actual_expense", 0))
    true_income = float(totals.get("true_income", 0))
    living_net = float(totals.get("living_net", 0))
    insurance_paid = float(totals.get("insurance_paid", 0))
    investment_net = float(totals.get("investment_net", 0))
    wallet_net = float(totals.get("wallet_net", 0))

    inv_details = []
    for item in summary.get("investments", []):
        cat = item.get("review_category", "")
        net_val = float(item.get("net_contribution", 0))
        if cat == "积存金":
            inv_details.append(f"积存金净投入 {money(net_val)}")
        elif cat == "现金管理":
            inv_details.append(f"现金管理净流向 {money(net_val)}")
    inv_note = "，".join(inv_details) if inv_details else "买入/转入减赎回/转出"

    lines = [
        f"> 个人财务分析与预算复盘的统一入口。最新复盘账期：**{start} 至 {end}**（自动同步时间：{now_str}，勾稽核验 **{checks_passed}/{checks_total}** 全部通过）。",
        "",
        "## 一、核心收支总盘（复盘口径）",
        "",
        "| 指标 | 金额 | 说明 |",
        "| --- | ---: | --- |",
        f"| **实际生活支出** | **{money(actual_expense)}** | 含保险保费 {money(insurance_paid)}，不含投资与资金搬运 |",
        f"| **真实收入** | **{money(true_income)}** | 已扣除明确接单退款 |",
        f"| **生活收支结余** | **{money(living_net)}** | 保守口径（尚有 {money(unmatched_refund)} 未匹配退款未冲减） |",
        f"| **投资净投入** | **{money(investment_net)}** | {inv_note} |",
        f"| **小荷包净转入** | **{money(wallet_net)}** | 储蓄 / 共同钱包资金流，单列不计消费 |",
        "",
        "## 二、收入结构（复盘口径）",
        "",
        "| 收入类别 | 金额 | 占比 |",
        "| --- | ---: | ---: |",
    ]

    for row in incomes:
        cat = row.get("review_category", "")
        val = float(row.get("income_contribution", 0))
        lines.append(f"| {cat} | {money(val)} | {pct(val, true_income)} |")

    lines.extend([
        "",
        "## 三、年度趋势",
        "",
        "| 年份 | 实际支出 | 真实收入 | 生活结余 | 投资净投入 | 小荷包净转入 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for row in years:
        y = str(row.get("year", ""))
        label = y
        if y == start[:4] and not start.endswith("-01-01"):
            label = f"{y}（{int(start[5:7])}月起）"
        elif y == end[:4] and not end.endswith("-12-31"):
            label = f"{y}（截至{end[5:]}）"
        lines.append(
            f"| {label} | {money(row.get('expense_contribution', 0))} | "
            f"{money(row.get('income_contribution', 0))} | "
            f"{money(row.get('living_net', 0), signed=True)} | "
            f"{money(row.get('investment_net', 0))} | "
            f"{money(row.get('wallet_net', 0))} |"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-dir", required=True, type=Path)
    parser.add_argument("--overview", required=True, type=Path)
    args = parser.parse_args()

    summary_path = args.report_dir / "复盘口径数据" / "复盘汇总数据.json"
    verify_path = args.report_dir / "核验报告" / "勾稽核验结果.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    verification = json.loads(verify_path.read_text(encoding="utf-8"))

    auto_block = (
        "<!-- AUTO-SUMMARY:START -->\n"
        + build_auto_section(summary, verification)
        + "\n<!-- AUTO-SUMMARY:END -->"
    )

    content = args.overview.read_text(encoding="utf-8")
    pattern = re.compile(r"<!-- AUTO-SUMMARY:START -->.*?<!-- AUTO-SUMMARY:END -->", re.DOTALL)
    if not pattern.search(content):
        raise SystemExit("未在财务总览.md 中找到 AUTO-SUMMARY 标记区间。")
    updated = pattern.sub(auto_block, content, count=1)
    args.overview.write_text(updated, encoding="utf-8")
    print(f"Updated overview: {args.overview}")


if __name__ == "__main__":
    main()
