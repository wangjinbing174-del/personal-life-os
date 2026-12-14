from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path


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
    parser.add_argument("--analysis", required=True, type=Path)
    parser.add_argument("--normalization", required=True, type=Path)
    parser.add_argument("--verification", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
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
    cleaned = read_csv(pick_existing(baseline_dir, "清洗后交易明细.csv", "cleaned_transactions.csv"))
    detailed_analysis = read_csv(pick_existing(refined_dir, "完整复盘明细.csv", "detailed_transactions.csv"))
    habits = json.loads(pick_existing(refined_dir, "复盘汇总数据.json", "detailed_summary.json").read_text(encoding="utf-8"))
    refunds = read_csv(pick_existing(baseline_dir, "退款匹配记录.csv", "refund_matches.csv"))
    dedupe = read_csv(pick_existing(baseline_dir, "去重审计记录.csv", "dedupe_audit.csv"))
    aa = read_csv(pick_existing(baseline_dir, "AA分摊冲减记录.csv", "aa_offsets.csv"))
    source_checks = read_csv(pick_existing(args.normalization, "账单源核对表.csv", "source_reconciliation.csv"))
    verification = json.loads(pick_existing(args.verification, "勾稽核验结果.json", "verification.json").read_text(encoding="utf-8"))

    refund_summary = []
    for status in ("matched", "unmatched"):
        selected = [row for row in refunds if row["status"] == status]
        refund_summary.append(
            {
                "status": status,
                "count": len(selected),
                "amount": float(sum((Decimal(row["amount"]) for row in selected), Decimal("0.00"))),
            }
        )
    dedupe_summary = [
        {"action": action, "count": count}
        for action, count in Counter(row["action"] for row in dedupe).most_common()
    ]
    source_row_summary = []
    inventory = json.loads(pick_existing(args.normalization, "账单源文件清单.json", "source_inventory.json").read_text(encoding="utf-8"))
    for item in inventory:
        source_row_summary.append(
            {
                "source_file": item["source_file"],
                "source": item["source"],
                "parsed_rows": item["parsed_rows"],
                "header_row": item["header_row"],
            }
        )
    detailed = []
    direction_names = {"expense": "支出", "income": "收入", "refund": "退款"}
    detail_source = detailed_analysis or cleaned
    for row in detail_source:
        detailed.append(
            {
                "date": row["date"],
                "time": row["time"],
                "source": row["source"],
                "direction": direction_names.get(row["direction"], row["direction"]),
                "amount": float(row["amount"]),
                "flow_type": row.get("flow_type", ""),
                "review_group": row.get("review_group", ""),
                "category": row.get("review_category", row.get("category", "")),
                "subcategory": row.get("subcategory", ""),
                "original_category": row.get("original_category", row.get("category", "")),
                "confidence": row.get("confidence", ""),
                "expense_contribution": float(row.get("expense_contribution", "0") or 0),
                "income_contribution": float(row.get("income_contribution", "0") or 0),
                "payment_method": row["payment_method"],
                "counterparty": row["counterparty"],
                "description": row["description"],
                "status": row["status"],
                "transaction_id": row["transaction_id"],
                "notes": row["notes"],
                "manual_purpose": row.get("manual_purpose", ""),
                "manual_provenance": row.get("manual_provenance", ""),
                "manual_note": row.get("manual_note", ""),
                "manual_treatment": row.get("manual_treatment", ""),
            }
        )
    payload = {
        "summary": summary,
        "monthly": read_csv(pick_existing(baseline_dir, "基础月度汇总.csv", "monthly_summary.csv")),
        "categories": read_csv(pick_existing(baseline_dir, "基础分类汇总.csv", "category_summary.csv")),
        "incomes": read_csv(pick_existing(baseline_dir, "基础收入汇总.csv", "income_summary.csv")),
        "refund_summary": refund_summary,
        "dedupe_summary": dedupe_summary,
        "aa_summary": {
            "count": len(aa),
            "amount": float(sum((Decimal(row["amount"]) for row in aa), Decimal("0.00"))),
            "unallocated_count": sum(row["status"] == "unallocated" for row in aa),
        },
        "source_rows": source_row_summary,
        "source_checks": source_checks,
        "verification": verification,
        "habits": habits,
        "details": detailed,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"output": str(args.output), "detail_rows": len(detailed)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
