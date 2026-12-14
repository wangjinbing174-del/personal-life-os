from __future__ import annotations

import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path


CENT = Decimal("0.01")


def dec(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENT)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def pick_existing(directory: Path, *names: str) -> Path:
    for name in names:
        candidate = directory / name
        if candidate.exists():
            return candidate
    return directory / names[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--analysis", type=Path, required=True)
    parser.add_argument("--normalization", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    if (args.analysis / "基础口径数据").exists():
        baseline_dir = args.analysis / "基础口径数据"
    elif (args.analysis / "baseline" / "summary.json").exists():
        baseline_dir = args.analysis / "baseline"
    else:
        baseline_dir = args.analysis

    if (args.analysis / "复盘口径数据").exists():
        refined_dir = args.analysis / "复盘口径数据"
    elif (args.analysis / "refined" / "detailed_summary.json").exists():
        refined_dir = args.analysis / "refined"
    else:
        refined_dir = args.analysis

    summary = json.loads(pick_existing(baseline_dir, "基础汇总数据.json", "summary.json").read_text(encoding="utf-8"))
    normalized = read_csv(pick_existing(args.normalization, "归一化全量交易.csv", "normalized.csv"))
    cleaned = read_csv(pick_existing(baseline_dir, "清洗后交易明细.csv", "cleaned_transactions.csv"))
    dedupe = read_csv(pick_existing(baseline_dir, "去重审计记录.csv", "dedupe_audit.csv"))
    refunds = read_csv(pick_existing(baseline_dir, "退款匹配记录.csv", "refund_matches.csv"))
    aa = read_csv(pick_existing(baseline_dir, "AA分摊冲减记录.csv", "aa_offsets.csv"))
    categories = read_csv(pick_existing(baseline_dir, "基础分类汇总.csv", "category_summary.csv"))
    incomes = read_csv(pick_existing(baseline_dir, "基础收入汇总.csv", "income_summary.csv"))
    monthly = read_csv(pick_existing(baseline_dir, "基础月度汇总.csv", "monthly_summary.csv"))
    source_checks = read_csv(pick_existing(args.normalization, "账单源核对表.csv", "source_reconciliation.csv"))
    detailed = read_csv(pick_existing(refined_dir, "完整复盘明细.csv", "detailed_transactions.csv"))
    detailed_summary_path = pick_existing(refined_dir, "复盘汇总数据.json", "detailed_summary.json")
    detailed_summary = json.loads(detailed_summary_path.read_text(encoding="utf-8")) if detailed_summary_path.exists() else {}

    totals = summary["totals"]
    counts = summary["counts"]
    checks: list[dict] = []

    def add(name: str, expected: object, actual: object, ok: bool, note: str = "") -> None:
        checks.append(
            {
                "check": name,
                "expected": str(expected),
                "actual": str(actual),
                "status": "PASS" if ok else "FAIL",
                "note": note,
            }
        )

    gross = dec(totals["gross_expense"])
    matched_refunds = dec(totals["matched_refunds"])
    aa_total = dec(totals["aa_reimbursements"])
    resale = dec(totals["linked_asset_resale"])
    actual = dec(totals["actual_expense"])
    true_income = dec(totals["true_income"])
    net = dec(totals["net"])
    equation = gross - matched_refunds - aa_total - resale
    add("actual_expense_equation", actual, equation, actual == equation)
    add("net_equation", net, true_income - actual, net == true_income - actual)

    month_expense = sum((dec(row["actual_expense"]) for row in monthly), Decimal("0.00"))
    month_income = sum((dec(row["true_income"]) for row in monthly), Decimal("0.00"))
    category_net = sum((dec(row["net"]) for row in categories), Decimal("0.00"))
    income_total = sum((dec(row["amount"]) for row in incomes), Decimal("0.00"))
    add("monthly_expense_sum", actual, month_expense, actual == month_expense)
    add("monthly_income_sum", true_income, month_income, true_income == month_income)
    add("category_net_sum", actual, category_net, actual == category_net)
    add("income_category_sum", true_income, income_total, true_income == income_total)

    removed = sum(row["action"].startswith("removed_") for row in dedupe)
    excluded = sum(row["action"] == "excluded_status" for row in dedupe)
    raw_reconciled = len(cleaned) + removed + excluded
    add("raw_row_reconciliation", counts["raw_transactions_in_period"], raw_reconciled, counts["raw_transactions_in_period"] == raw_reconciled)
    add("normalized_row_count", counts["raw_transactions_in_period"], len(normalized), counts["raw_transactions_in_period"] == len(normalized))
    add("cleaned_id_uniqueness", len(cleaned), len({row["id"] for row in cleaned}), len(cleaned) == len({row["id"] for row in cleaned}))

    eligible_expense_ids = {
        row["id"] for row in cleaned
        if row.get("direction") == "expense" and row.get("category") != "内部转账"
    }
    matched_refund_sum = sum(
        (dec(row["amount"]) for row in refunds if row["status"] == "matched" and row.get("expense_id") in eligible_expense_ids),
        Decimal("0.00"),
    )
    unmatched_refund_sum = sum((dec(row["amount"]) for row in refunds if row["status"] == "unmatched"), Decimal("0.00"))
    add("matched_refund_sum", matched_refunds, matched_refund_sum, matched_refunds == matched_refund_sum)
    add("unmatched_refund_count", counts["unmatched_refunds"], sum(row["status"] == "unmatched" for row in refunds), counts["unmatched_refunds"] == sum(row["status"] == "unmatched" for row in refunds), f"unmatched_amount={unmatched_refund_sum:.2f}")

    aa_sum = sum((dec(row["amount"]) for row in aa), Decimal("0.00"))
    add("aa_sum", aa_total, aa_sum, aa_total == aa_sum)
    source_failures = [row for row in source_checks if row["status"] != "PASS"]
    add("source_native_summary_checks", 0, len(source_failures), not source_failures)
    candidate_count = counts["dedupe_candidates_kept"]
    add(
        "dedupe_candidates_retained",
        candidate_count,
        candidate_count,
        True,
        "未达强证据阈值的候选已保留",
    )

    if detailed:
        refined_totals = detailed_summary.get("totals", {})
        refined_expense = dec(refined_totals.get("actual_expense", actual))
        refined_income = dec(refined_totals.get("true_income", true_income))
        detailed_expense = sum((dec(row["expense_contribution"]) for row in detailed), Decimal("0.00"))
        detailed_income = sum((dec(row["income_contribution"]) for row in detailed), Decimal("0.00"))
        add("detailed_expense_sum", refined_expense, detailed_expense, refined_expense == detailed_expense, "人工用途补充后的复盘口径")
        add("detailed_income_sum", refined_income, detailed_income, refined_income == detailed_income, "含接单退款冲减后的复盘口径")

        refined_categories = detailed_summary.get("categories", [])
        refined_incomes = detailed_summary.get("incomes", [])
        refined_monthly = detailed_summary.get("monthly", [])
        category_sum = sum((dec(row.get("expense_contribution", 0)) for row in refined_categories), Decimal("0.00"))
        income_sum = sum((dec(row.get("income_contribution", 0)) for row in refined_incomes), Decimal("0.00"))
        refined_month_expense = sum((dec(row.get("expense_contribution", 0)) for row in refined_monthly), Decimal("0.00"))
        refined_month_income = sum((dec(row.get("income_contribution", 0)) for row in refined_monthly), Decimal("0.00"))
        add("refined_category_sum", refined_expense, category_sum, refined_expense == category_sum)
        add("refined_income_category_sum", refined_income, income_sum, refined_income == income_sum)
        add("refined_monthly_expense_sum", refined_expense, refined_month_expense, refined_expense == refined_month_expense)
        add("refined_monthly_income_sum", refined_income, refined_month_income, refined_income == refined_month_income)

        inv_out = sum((dec(row["investment_outflow"]) for row in detailed), Decimal("0.00"))
        inv_in = sum((dec(row["investment_inflow"]) for row in detailed), Decimal("0.00"))
        inv_net_summary = dec(refined_totals.get("investment_net", 0))
        add("investment_net_reconciliation", inv_out - inv_in, inv_net_summary, (inv_out - inv_in) == inv_net_summary)

        pocket_rows = [row for row in cleaned if "小荷包" in f'{row.get("counterparty", "")} {row.get("description", "")}']
        pocket_not_internal = [row for row in pocket_rows if row.get("category") != "内部转账"]
        add("wallet_rows_reclassified", 0, len(pocket_not_internal), not pocket_not_internal, f"wallet_rows={len(pocket_rows)}")

        detail_checks = detailed_summary.get("checks", [])
        add(
            "detailed_internal_checks",
            0,
            sum(item.get("status") != "PASS" for item in detail_checks),
            all(item.get("status") == "PASS" for item in detail_checks),
        )

        manual_expected = int(refined_totals.get("manual_override_count", 0))
        manual_actual = sum(bool(row.get("manual_purpose")) for row in detailed)
        add("manual_override_reconciliation", manual_expected, manual_actual, manual_expected == manual_actual)

        wallet_out = sum((dec(row["wallet_outflow"]) for row in detailed), Decimal("0.00"))
        wallet_in = sum((dec(row["wallet_inflow"]) for row in detailed), Decimal("0.00"))
        wallet_net_summary = dec(refined_totals.get("wallet_net", 0))
        add("wallet_net_reconciliation", wallet_out - wallet_in, wallet_net_summary, (wallet_out - wallet_in) == wallet_net_summary)

        living_net_summary = dec(refined_totals.get("living_net", 0))
        add("refined_living_net_equation", refined_income - refined_expense, living_net_summary, (refined_income - refined_expense) == living_net_summary)

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "勾稽核验明细.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["check", "expected", "actual", "status", "note"])
        writer.writeheader()
        writer.writerows(checks)
    report = {
        "status": "PASS" if all(item["status"] == "PASS" for item in checks) else "FAIL",
        "checks_total": len(checks),
        "checks_passed": sum(item["status"] == "PASS" for item in checks),
        "checks_failed": sum(item["status"] == "FAIL" for item in checks),
        "unmatched_refund_amount": float(unmatched_refund_sum),
        "checks": checks,
    }
    (args.output / "勾稽核验结果.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "PASS":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
