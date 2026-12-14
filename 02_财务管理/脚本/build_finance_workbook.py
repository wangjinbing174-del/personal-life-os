#!/usr/bin/env python3
"""Build a clean, styled multi-sheet Excel finance review workbook using openpyxl."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

try:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
except ImportError as exc:
    raise SystemExit(
        "Missing dependency: openpyxl. Install with `pip install openpyxl` "
        "or run with -SkipExcel to skip Excel generation."
    ) from exc


HEADER_FILL = PatternFill(start_color="183153", end_color="183153", fill_type="solid")
HEADER_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Microsoft YaHei", size=10, color="1E293B")
TITLE_FONT = Font(name="Microsoft YaHei", size=14, bold=True, color="183153")
SUB_FILL = PatternFill(start_color="EEF4FB", end_color="EEF4FB", fill_type="solid")
MONEY_FMT = "#,##0.00"


def style_table(ws, headers: list[str], rows: list[list], money_cols: set[int] | None = None, start_row: int = 1) -> None:
    money_cols = money_cols or set()
    for col_idx, text in enumerate(headers, 1):
        cell = ws.cell(row=start_row, column=col_idx, value=text)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[start_row].height = 24

    for r_offset, row_vals in enumerate(rows, 1):
        r = start_row + r_offset
        for c_idx, val in enumerate(row_vals, 1):
            cell = ws.cell(row=r, column=c_idx, value=val)
            cell.font = BODY_FONT
            if c_idx in money_cols and isinstance(val, (int, float)):
                cell.number_format = MONEY_FMT
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    for col_idx in range(1, len(headers) + 1):
        col_letter = get_column_letter(col_idx)
        max_len = max(
            (len(str(ws.cell(row=r, column=col_idx).value or "")) for r in range(start_row, start_row + len(rows) + 1)),
            default=10,
        )
        ws.column_dimensions[col_letter].width = min(max(max_len * 1.4 + 4, 12), 42)
    ws.freeze_panes = ws.cell(row=start_row + 1, column=1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build styled finance review Excel workbook.")
    parser.add_argument("data_json", type=Path, help="Path to 工作簿数据源.json")
    parser.add_argument("output_dir", type=Path, help="Output report directory")
    parser.add_argument("--filename", default="个人财务习惯复盘.xlsx", help="Output xlsx filename")
    args = parser.parse_args()

    data = json.loads(args.data_json.read_text(encoding="utf-8"))
    habits = data.get("habits", {})
    totals = habits.get("totals", {})
    period = habits.get("period", {})
    verification = data.get("verification", {})

    wb = openpyxl.Workbook()

    # 1. 总览
    ws = wb.active
    ws.title = "总览"
    ws["A1"] = "个人财务习惯复盘总览"
    ws["A1"].font = TITLE_FONT
    ws["A2"] = f"账期：{period.get('start', '')} 至 {period.get('end', '')} ｜ 勾稽核验：{verification.get('checks_passed', 0)}/{verification.get('checks_total', 0)} 通过"
    ws["A2"].font = BODY_FONT
    kpi_rows = [
        ["实际生活支出", totals.get("actual_expense", 0), "含保险保费，不含投资与资金搬运"],
        ["真实收入", totals.get("true_income", 0), "已扣除明确退款与内部划转"],
        ["生活收支结余", totals.get("living_net", 0), "真实收入减实际生活支出"],
        ["保险保费支出", totals.get("insurance_paid", 0), "保障支出（已包含在生活支出中）"],
        ["投资净投入", totals.get("investment_net", 0), "投资买入/转入减赎回/转出"],
        ["小荷包净转入", totals.get("wallet_net", 0), "储蓄/共同钱包资金流，单列不计消费"],
        ["待确认支出笔数", totals.get("pending_review_count", 0), f"待确认金额：{totals.get('pending_review_amount', 0):,.2f}"],
    ]
    style_table(ws, ["核心指标", "数值（元/笔）", "口径说明"], kpi_rows, money_cols={2}, start_row=4)

    # 2. 年度复盘
    ws_y = wb.create_sheet("年度复盘")
    y_rows = [
        [
            r.get("year", ""),
            r.get("expense_contribution", 0),
            r.get("income_contribution", 0),
            r.get("living_net", 0),
            r.get("insurance_outflow", 0),
            r.get("investment_net", 0),
            r.get("wallet_net", 0),
        ]
        for r in habits.get("years", [])
    ]
    style_table(ws_y, ["年份", "实际支出", "真实收入", "生活结余", "保险保费", "投资净投入", "小荷包净转入"], y_rows, money_cols={2, 3, 4, 5, 6, 7})

    # 3. 月度趋势
    ws_m = wb.create_sheet("月度趋势")
    m_rows = [
        [
            r.get("month", ""),
            r.get("expense_contribution", 0),
            r.get("income_contribution", 0),
            r.get("living_net", 0),
            r.get("investment_outflow", 0),
            r.get("investment_inflow", 0),
        ]
        for r in habits.get("monthly", [])
    ]
    style_table(ws_m, ["月份", "实际支出", "真实收入", "生活结余", "投资流出", "投资流入"], m_rows, money_cols={2, 3, 4, 5, 6})

    # 4. 支出分类
    ws_c = wb.create_sheet("支出分类")
    c_rows = [
        [r.get("review_category", ""), r.get("subcategory", ""), r.get("expense_contribution", 0), r.get("count", 0)]
        for r in habits.get("subcategories", [])
        if abs(float(r.get("expense_contribution", 0) or 0)) > 0.004
    ]
    style_table(ws_c, ["一级分类", "二级分类", "净支出", "笔数"], c_rows, money_cols={3})

    # 5. 收入来源
    ws_i = wb.create_sheet("收入来源")
    i_rows = [
        [r.get("review_category", ""), r.get("income_contribution", 0), r.get("count", 0)]
        for r in habits.get("incomes", [])
    ]
    style_table(ws_i, ["收入类别", "净收入", "笔数"], i_rows, money_cols={2})

    # 6. 投资理财
    ws_inv = wb.create_sheet("投资理财")
    inv_rows = [
        [r.get("review_category", ""), r.get("investment_outflow", 0), r.get("investment_inflow", 0), r.get("net_contribution", 0)]
        for r in habits.get("investments", [])
    ]
    style_table(ws_inv, ["资产类别", "买入/转入", "赎回/转出", "净投入"], inv_rows, money_cols={2, 3, 4})

    # 7. 保险保障
    ws_ins = wb.create_sheet("保险保障")
    ins_rows = [
        [r.get("subcategory", ""), r.get("insurance_outflow", 0), r.get("insurance_inflow", 0)]
        for r in habits.get("insurance", [])
    ]
    style_table(ws_ins, ["险种", "保费支出", "理赔/补偿"], ins_rows, money_cols={2, 3})

    # 8. 待确认项
    ws_rev = wb.create_sheet("待确认项")
    rev_rows = [
        [r.get("date", ""), r.get("amount", 0), r.get("source", ""), r.get("counterparty", ""), r.get("description", ""), r.get("confidence", "")]
        for r in habits.get("review_items", [])
    ]
    style_table(ws_rev, ["日期", "金额", "来源", "交易对方", "商品/说明", "置信度"], rev_rows, money_cols={2})

    # 9. 清洗核验
    ws_aud = wb.create_sheet("清洗核验")
    aud_rows = [
        [c.get("check", ""), c.get("expected", ""), c.get("actual", ""), c.get("status", ""), c.get("note", "")]
        for c in verification.get("checks", [])
    ]
    style_table(ws_aud, ["核验项", "预期值", "实际值", "状态", "备注"], aud_rows)

    # 10. 完整明细
    ws_det = wb.create_sheet("完整明细")
    det_rows = [
        [
            r.get("date", ""),
            r.get("time", ""),
            r.get("source", ""),
            r.get("direction", ""),
            r.get("amount", 0),
            r.get("flow_type", ""),
            r.get("category", ""),
            r.get("subcategory", ""),
            r.get("expense_contribution", 0),
            r.get("income_contribution", 0),
            r.get("counterparty", ""),
            r.get("description", ""),
            r.get("manual_purpose", ""),
        ]
        for r in data.get("details", [])
    ]
    style_table(
        ws_det,
        ["日期", "时间", "来源", "方向", "原金额", "资金流类型", "一级分类", "二级分类", "支出贡献", "收入贡献", "交易对方", "说明", "人工用途"],
        det_rows,
        money_cols={5, 9, 10},
    )

    out_path = args.output_dir / args.filename
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)

    # Self-verify saved workbook
    wb_check = openpyxl.load_workbook(out_path, read_only=True)
    sheet_names = wb_check.sheetnames
    wb_check.close()
    print(json.dumps({"status": "PASS", "output": str(out_path), "sheets": len(sheet_names), "sheet_names": sheet_names}, ensure_ascii=False))


if __name__ == "__main__":
    main()
