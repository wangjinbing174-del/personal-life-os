from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import zipfile
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import openpyxl
import pdfplumber
from pypdf import PdfReader


NORMALIZED_FIELDS = [
    "id",
    "date",
    "time",
    "source",
    "direction",
    "amount",
    "transaction_id",
    "related_order_id",
    "account",
    "payment_method",
    "counterparty",
    "description",
    "category_hint",
    "notes",
    "asset_id",
    "travel_id",
    "status",
]


CATEGORY_RULES = [
    ("旅游", ("酒店", "民宿", "景区", "景点", "旅行", "旅游", "机票", "航旅", "携程", "同程", "飞猪")),
    ("住宿", ("房租", "租金", "租房", "公寓", "宿舍", "物业", "水费", "电费", "燃气费", "住宿", "热水", "热浴", "浴室", "洗浴")),
    ("保险保障", ("保险", "保费", "医疗险", "意外险", "财产险", "城镇医疗", "城乡居民医疗", "社会保险")),
    ("医疗", ("医院", "药房", "药店", "诊所", "体检", "医疗", "挂号", "大药房")),
    ("餐饮", ("餐饮", "餐厅", "饭店", "饭馆", "食堂", "外卖", "奶茶", "咖啡", "饮品", "水果", "售货机", "烤肉", "火锅", "烧烤", "面馆", "肯德基", "麦当劳", "瑞幸", "luckin", "蜜雪", "茶颜悦色", "饿了么")),
    ("学习", ("书店", "教材", "课程", "培训", "考试", "报名费", "论文", "打印", "学习", "学费", "大学", "学院", "学校", "赛氪", "竞赛")),
    ("交通", ("地铁", "公交", "打车", "滴滴", "高德", "哈啰", "顺风车", "出租车", "单车", "铁路", "中铁", "12306", "火车", "高铁", "智行", "加油", "停车", "出行")),
    ("娱乐", ("电影", "影院", "猫眼", "游戏", "ktv", "演出", "门票", "酒吧", "电竞", "文娱", "娱乐", "喜马拉雅")),
    ("运动健身", ("健身", "体育馆", "游泳馆", "羽毛球", "篮球场", "瑜伽", "台球")),
    ("个人护理", ("美容", "美发", "理发", "美甲", "洗衣", "洗鞋", "护肤", "按摩")),
    ("物流快递", ("快递", "顺丰", "邮政寄", "菜鸟裹裹", "寄件")),
    ("通信", ("话费", "流量", "宽带", "通信", "运营商", "中国移动", "中国联通", "中国电信")),
    ("数字服务", ("会员", "订阅", "云服务", "软件", "app store", "应用商店", "网盘", "sydney-ai", "ai服务", "liblibai", "resonate technologies", "tamar edge")),
    ("人情往来", ("微信红包", "群红包", "礼物", "礼金", "赠与")),
    ("手续费", ("手续费", "服务费", "利息", "年费", "工本费", "补扣年费")),
    ("购物", ("超市", "便利店", "商场", "淘宝", "天猫", "京东", "拼多多", "购物", "百货", "小商品")),
]


INTERNAL_TRANSFER_WORDS = (
    "零钱提现",
    "零钱充值",
    "零钱通转出",
    "转入零钱通",
    "理财通购买",
    "理财通赎回",
    "余额宝",
    "信用卡还款",
    "花呗还款",
    "借呗还款",
    "美团金融还款",
    "银行还款",
    "小荷包",
)


def clean(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip().strip("\ufeff")


def money(value: object) -> Decimal:
    raw = re.sub(r"[^\d.\-]", "", clean(value))
    if not raw:
        raise ValueError(f"empty amount: {value!r}")
    try:
        return abs(Decimal(raw)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError(f"invalid amount: {value!r}") from exc


def stable_row_id(source_file: str, row_number: int, transaction_id: str) -> str:
    material = f"{source_file}|{row_number}|{transaction_id}"
    return hashlib.sha1(material.encode("utf-8")).hexdigest()[:16]


def category_hint(*parts: str) -> str:
    text = " ".join(clean(part).lower() for part in parts)
    for category, words in CATEGORY_RULES:
        if any(word.lower() in text for word in words):
            return category
    return ""


def is_internal(native_direction: str, *parts: str) -> bool:
    text = " ".join(clean(part).lower() for part in parts)
    return native_direction in {"/", "不计收支", "中性交易", "neutral"} or any(
        word.lower() in text for word in INTERNAL_TRANSFER_WORDS
    )


def is_refund(*parts: str) -> bool:
    text = " ".join(clean(part).lower() for part in parts)
    return any(word in text for word in ("退款", "退货", "退回", "refund"))


def parse_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    raw = clean(value)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    raise ValueError(f"unsupported datetime: {raw!r}")


def decode_csv_bytes(data: bytes) -> tuple[str, str]:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("CSV encoding is not UTF-8 or GB18030")


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def parse_wechat(path: Path) -> tuple[list[dict], dict]:
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet = workbook[workbook.sheetnames[0]]
    header_row = None
    headers = None
    metadata = []
    for row_number, row in enumerate(sheet.iter_rows(values_only=True), start=1):
        values = [clean(value) for value in row]
        if row_number < 18:
            metadata.extend(value for value in values if value)
        if "交易时间" in values and "收/支" in values:
            header_row = row_number
            headers = values
            break
    if not header_row or not headers:
        workbook.close()
        raise ValueError(f"未识别微信表头: {path}")

    positions = {name: headers.index(name) for name in headers if name}
    required = {"交易时间", "交易类型", "交易对方", "商品", "收/支", "金额(元)", "当前状态", "交易单号"}
    missing = required - positions.keys()
    if missing:
        workbook.close()
        raise ValueError(f"微信字段缺失 {sorted(missing)}: {path}")

    rows: list[dict] = []
    native_counts: Counter[str] = Counter()
    native_amounts: Counter[str] = Counter()
    for row_number, row in enumerate(sheet.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1):
        values = [clean(value) for value in row]
        if not any(values):
            continue
        get = lambda key: values[positions[key]] if key in positions and positions[key] < len(values) else ""
        when = parse_datetime(get("交易时间"))
        native_direction = get("收/支")
        amount = money(get("金额(元)"))
        transaction_type = get("交易类型")
        counterparty = get("交易对方")
        description = get("商品")
        payment_method = get("支付方式")
        status = get("当前状态")
        transaction_id = get("交易单号")
        merchant_order_id = get("商户单号")
        memo = get("备注")
        native_counts[native_direction] += 1
        native_amounts[native_direction] += amount

        internal = is_internal(native_direction, transaction_type, description, status)
        refund = is_refund(transaction_type, status, description)
        if internal:
            direction = "income"
            hint = "self_transfer"
        elif refund and native_direction == "收入":
            direction = "refund"
            hint = category_hint(transaction_type, counterparty, description)
        elif native_direction == "支出":
            direction = "expense"
            hint = category_hint(transaction_type, counterparty, description)
        elif native_direction == "收入":
            direction = "income"
            hint = ""
        else:
            direction = "income"
            hint = "self_transfer"
        notes = f"原始分类={transaction_type}; 原始方向={native_direction}"
        if memo and memo != "/":
            notes += f"; 备注={memo}"
        if internal:
            notes += "; internal_transfer=true"
        rows.append(
            {
                "id": stable_row_id(path.name, row_number, transaction_id),
                "date": when.strftime("%Y-%m-%d"),
                "time": when.strftime("%H:%M:%S"),
                "source": "WeChat Pay",
                "direction": direction,
                "amount": f"{amount:.2f}",
                "transaction_id": transaction_id,
                "related_order_id": merchant_order_id if merchant_order_id != "/" else "",
                "account": "",
                "payment_method": "" if payment_method == "/" else payment_method,
                "counterparty": "" if counterparty == "/" else counterparty,
                "description": "" if description == "/" else description,
                "category_hint": hint,
                "notes": notes,
                "asset_id": "",
                "travel_id": "",
                "status": status,
            }
        )
    workbook.close()

    declared = {}
    for item in metadata:
        total_match = re.search(r"共(\d+)笔记录", item)
        if total_match:
            declared["row_count"] = int(total_match.group(1))
        direction_match = re.search(r"(收入|支出|中性交易)：(\d+)笔\s*([\d.]+)元", item)
        if direction_match:
            declared[direction_match.group(1)] = {
                "count": int(direction_match.group(2)),
                "amount": direction_match.group(3),
            }
    reconciliation = {
        "source_file": path.name,
        "source": "WeChat Pay",
        "header_row": header_row,
        "parsed_rows": len(rows),
        "parsed_by_native_direction": dict(native_counts),
        "parsed_amount_by_native_direction": {key: f"{value:.2f}" for key, value in native_amounts.items()},
        "declared": declared,
    }
    return rows, reconciliation


def find_header(rows: list[list[str]]) -> int:
    for index, row in enumerate(rows):
        normalized = {clean(value).replace(" ", "") for value in row}
        if "交易时间" in normalized and any(name in normalized for name in ("收/支", "收支")) and any(
            name in normalized for name in ("金额", "金额(元)")
        ):
            return index
    raise ValueError("未识别支付宝CSV表头")


def first_value(record: dict[str, str], names: tuple[str, ...]) -> str:
    normalized = {clean(key).replace(" ", ""): clean(value) for key, value in record.items()}
    for name in names:
        key = name.replace(" ", "")
        if key in normalized:
            return normalized[key]
    return ""


def parse_alipay(path: Path) -> tuple[list[dict], dict]:
    data = path.read_bytes()
    text, encoding = decode_csv_bytes(data)
    raw_rows = list(csv.reader(text.splitlines()))
    header_index = find_header(raw_rows)
    header = [clean(value) for value in raw_rows[header_index]]
    records = [dict(zip(header, row + [""] * max(0, len(header) - len(row)))) for row in raw_rows[header_index + 1 :] if any(clean(v) for v in row)]

    rows: list[dict] = []
    native_counts: Counter[str] = Counter()
    native_amounts: Counter[str] = Counter()
    for offset, record in enumerate(records, start=header_index + 2):
        time_value = first_value(record, ("交易时间",))
        if not time_value:
            continue
        try:
            when = parse_datetime(time_value)
            amount = money(first_value(record, ("金额", "金额(元)")))
        except ValueError:
            continue
        native_direction = first_value(record, ("收/支", "收支"))
        transaction_type = first_value(record, ("交易分类", "交易类型", "类型"))
        counterparty = first_value(record, ("交易对方", "对方名称", "商户名称"))
        description = first_value(record, ("商品说明", "商品名称", "商品", "摘要"))
        payment_method = first_value(record, ("收/付款方式", "支付方式", "付款方式"))
        status = first_value(record, ("交易状态", "当前状态", "状态"))
        transaction_id = first_value(record, ("交易订单号", "交易单号", "订单号"))
        merchant_order_id = first_value(record, ("商家订单号", "商户单号", "商户订单号"))
        memo = first_value(record, ("备注",))
        account = first_value(record, ("对方账号", "账户", "账号"))
        native_counts[native_direction] += 1
        native_amounts[native_direction] += amount

        internal = is_internal(native_direction, transaction_type, description, status)
        refund = is_refund(transaction_type, status, description)
        if refund and native_direction in {"收入", "不计收支", "/"}:
            direction = "refund"
            hint = category_hint(transaction_type, counterparty, description)
        elif internal:
            # 支付宝会同时导出“支出型内部划转”和“不计收支”的中性记录。
            # 保留原始支出方向，避免把转入小荷包等资金搬运误写成收入。
            direction = "expense" if native_direction == "支出" else "income"
            hint = "self_transfer"
        elif native_direction == "支出":
            direction = "expense"
            hint = category_hint(transaction_type, counterparty, description)
        elif native_direction == "收入":
            direction = "income"
            hint = ""
        else:
            direction = "income"
            hint = "self_transfer"
        notes = f"原始分类={transaction_type}; 原始方向={native_direction}"
        if memo and memo != "/":
            notes += f"; 备注={memo}"
        if internal and not refund:
            notes += "; internal_transfer=true"
        rows.append(
            {
                "id": stable_row_id(path.name, offset, transaction_id),
                "date": when.strftime("%Y-%m-%d"),
                "time": when.strftime("%H:%M:%S"),
                "source": "Alipay",
                "direction": direction,
                "amount": f"{amount:.2f}",
                "transaction_id": transaction_id,
                "related_order_id": merchant_order_id if merchant_order_id != "/" else "",
                "account": account,
                "payment_method": "" if payment_method == "/" else payment_method,
                "counterparty": "" if counterparty == "/" else counterparty,
                "description": "" if description == "/" else description,
                "category_hint": hint,
                "notes": notes,
                "asset_id": "",
                "travel_id": "",
                "status": status,
            }
        )
    return rows, {
        "source_file": path.name,
        "source": "Alipay",
        "encoding": encoding,
        "header_row": header_index + 1,
        "parsed_rows": len(rows),
        "parsed_by_native_direction": dict(native_counts),
        "parsed_amount_by_native_direction": {key: f"{value:.2f}" for key, value in native_amounts.items()},
        "declared": {},
    }


def compact_text(value: object) -> str:
    return re.sub(r"\s+", "", clean(value))


def bank_internal_transfer(
    summary: str,
    description: str,
    counterparty: str,
    owner_name: str,
) -> bool:
    text = " ".join((summary, description, counterparty))
    normalized = compact_text(text).lower()
    counterparty_owner = compact_text(counterparty.split("/")[-1] if "/" in counterparty else counterparty)
    same_owner_transfer = bool(
        owner_name
        and counterparty_owner
        and counterparty_owner == compact_text(owner_name)
    )
    platform_transfer = bool(
        any(name in compact_text(counterparty) for name in ("支付宝", "财付通"))
        and any(word in compact_text(summary) for word in ("提现", "充值", "转账", "银联入账"))
    )
    securities_transfer = bool(
        "证券" in compact_text(counterparty)
        and any(word in compact_text(summary) for word in ("银证", "转账"))
    )
    gold_transfer = any(word in compact_text(summary) for word in ("积金积存", "积金赎回"))
    return same_owner_transfer or platform_transfer or securities_transfer or gold_transfer or any(
        word.lower() in normalized
        for word in (
            "微信零钱充值账户",
            "微信零钱提现",
            "微信转钱提现",
            "信用卡还款",
            "花呗还款",
            "借呗还款",
            "美团金融还款",
            "支付宝-支付宝-还款",
            "还款",
            "现金存入",
            "现金取款",
        )
    )


def parse_icbc_pdf(path: Path) -> tuple[list[dict], dict]:
    password_match = re.search(r"文件密码[：:]\s*(\d{6})", path.name)
    if not password_match:
        raise ValueError(f"工行PDF文件名未包含6位密码: {path}")

    reader = PdfReader(path)
    if reader.is_encrypted and reader.decrypt(password_match.group(1)) == 0:
        raise ValueError(f"工行PDF密码无效: {path}")
    if not reader.pages:
        raise ValueError(f"工行PDF为空: {path}")

    first_text = reader.pages[0].extract_text() or ""
    if "中国工商银行借记账户历史明细" not in compact_text(first_text):
        raise ValueError(f"未识别为工行借记账户历史明细: {path}")

    account_match = re.search(r"卡号\s*(\d{12,})", first_text)
    owner_match = re.search(r"户名\s*[：:]?\s*([^\s]+)", first_text)
    period_match = re.search(
        r"起止日期\s*[：:]\s*(\d{4}-\d{2}-\d{2})\s*[—–-]\s*(\d{4}-\d{2}-\d{2})",
        first_text,
    )
    account_number = account_match.group(1) if account_match else ""
    account_tail = account_number[-4:] if account_number else ""
    owner_name = owner_match.group(1) if owner_match else ""

    record_pattern = re.compile(
        r"^(?P<time>\d{2}:\d{2}:\d{2})\s+"
        r"(?P<account>\d+)\s+"
        r"(?P<deposit>\S+)\s+"
        r"(?P<sequence>\d+)\s+"
        r"(?P<currency>\S+)\s+"
        r"(?P<cash>\S+)\s+"
        r"(?P<summary>.+?)\s+"
        r"(?P<region>\d{4})\s+"
        r"(?P<signed>[+\-][\d,]+\.\d{2})\s+"
        r"(?P<balance>[\d,]+\.\d{2})\s+"
        r"(?P<tail>.+)$"
    )
    date_pattern = re.compile(r"^20\d{2}-\d{2}-\d{2}$")

    parsed_records: list[dict] = []
    page_checks: list[dict] = []
    declared_expense = Decimal("0.00")
    declared_income = Decimal("0.00")
    declared_rows = 0

    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        expense_match = re.search(r"本页支出算术合计[：:]\s*([\d,]+\.\d{2})", text)
        income_match = re.search(r"本页收入算术合计[：:]\s*([\d,]+\.\d{2})", text)
        count_match = re.search(r"本页交易笔数[：:]\s*(\d+)", text)
        if not all((expense_match, income_match, count_match)):
            raise ValueError(f"工行PDF第{page_number}页页脚合计缺失: {path}")

        page_expense = Decimal(expense_match.group(1).replace(",", ""))
        page_income = Decimal(income_match.group(1).replace(",", ""))
        page_count = int(count_match.group(1))
        declared_expense += page_expense
        declared_income += page_income
        declared_rows += page_count

        lines = [line.strip() for line in text.splitlines() if line.strip()]
        page_records: list[dict] = []
        index = 0
        while index < len(lines):
            if not date_pattern.fullmatch(lines[index]):
                index += 1
                continue
            date_raw = lines[index]
            index += 1
            record_lines: list[str] = []
            while index < len(lines):
                if date_pattern.fullmatch(lines[index]) or lines[index].startswith("本页支出算术合计"):
                    break
                record_lines.append(lines[index])
                index += 1
            record_text = " ".join(record_lines)
            match = record_pattern.fullmatch(record_text)
            if not match:
                raise ValueError(
                    f"工行PDF第{page_number}页交易解析失败: {date_raw} {record_text[:160]}"
                )

            tail_parts = match.group("tail").split()
            if len(tail_parts) < 3:
                raise ValueError(f"工行PDF第{page_number}页交易尾部字段缺失: {record_text[:160]}")
            channel = tail_parts[-1]
            counterparty_account = tail_parts[-2]
            counterparty = "".join(tail_parts[:-2])
            signed_amount = Decimal(match.group("signed").replace(",", ""))
            balance = Decimal(match.group("balance").replace(",", ""))
            page_records.append(
                {
                    "page": page_number,
                    "page_row": len(page_records) + 1,
                    "date": date_raw,
                    "time": match.group("time"),
                    "account": match.group("account"),
                    "summary": match.group("summary"),
                    "region": match.group("region"),
                    "signed_amount": signed_amount,
                    "balance": balance,
                    "counterparty": counterparty,
                    "counterparty_account": counterparty_account,
                    "channel": channel,
                }
            )

        actual_expense = sum((-item["signed_amount"] for item in page_records if item["signed_amount"] < 0), Decimal("0.00"))
        actual_income = sum((item["signed_amount"] for item in page_records if item["signed_amount"] > 0), Decimal("0.00"))
        if len(page_records) != page_count or actual_expense != page_expense or actual_income != page_income:
            raise ValueError(
                f"工行PDF第{page_number}页对账失败: "
                f"笔数 {len(page_records)}/{page_count}, "
                f"支出 {actual_expense:.2f}/{page_expense:.2f}, "
                f"收入 {actual_income:.2f}/{page_income:.2f}"
            )
        parsed_records.extend(page_records)
        page_checks.append(
            {
                "page": page_number,
                "rows": page_count,
                "expense": f"{page_expense:.2f}",
                "income": f"{page_income:.2f}",
                "status": "PASS",
            }
        )

    for index in range(1, len(parsed_records)):
        previous = parsed_records[index - 1]
        current = parsed_records[index]
        if current["balance"] - previous["balance"] != current["signed_amount"]:
            raise ValueError(
                f"工行PDF余额连续性失败: 第{current['page']}页第{current['page_row']}笔"
            )

    rows: list[dict] = []
    native_counts: Counter[str] = Counter()
    native_amounts: Counter[str] = Counter()
    for global_index, record in enumerate(parsed_records, start=1):
        signed_amount = record["signed_amount"]
        amount = abs(signed_amount).quantize(Decimal("0.01"))
        native_direction = "收入" if signed_amount > 0 else "支出"
        native_counts[native_direction] += 1
        native_amounts[native_direction] += amount
        summary = record["summary"]
        counterparty = record["counterparty"]
        channel = record["channel"]
        description_text = " ".join((summary, counterparty, channel))
        internal = bank_internal_transfer(summary, channel, counterparty, owner_name)
        refund = signed_amount > 0 and is_refund(summary, counterparty)
        reimbursement = signed_amount > 0 and "报销" in compact_text(description_text)

        if refund:
            direction = "refund"
            hint = category_hint(summary, counterparty, channel)
        elif signed_amount < 0:
            direction = "expense"
            hint = "self_transfer" if internal else category_hint(summary, counterparty, channel)
        else:
            direction = "income"
            if internal:
                hint = "self_transfer"
            elif "工资" in compact_text(description_text) or "批量代付" in compact_text(counterparty):
                hint = "兼职与薪资"
            elif "利息" in compact_text(summary):
                hint = "投资收益"
            else:
                hint = ""

        transaction_id = (
            f"ICBC-{record['date'].replace('-', '')}-{record['time'].replace(':', '')}-"
            f"P{record['page']:02d}R{record['page_row']:02d}"
        )
        notes = (
            f"银行原始摘要={summary}; 原始方向={native_direction}; "
            f"渠道={channel}; 对方账号={record['counterparty_account']}"
        )
        if internal:
            notes += "; internal_transfer=true"
        if reimbursement:
            notes += "; reimbursement=true"
        rows.append(
            {
                "id": stable_row_id(f"中国工商银行:{path.name}", global_index, transaction_id),
                "date": record["date"],
                "time": record["time"],
                "source": "中国工商银行",
                "direction": direction,
                "amount": f"{amount:.2f}",
                "transaction_id": transaction_id,
                "related_order_id": "",
                "account": account_tail,
                "payment_method": f"中国工商银行储蓄卡({account_tail})" if account_tail else "中国工商银行",
                "counterparty": counterparty,
                "description": " - ".join(part for part in (summary, channel) if part),
                "category_hint": hint,
                "notes": notes,
                "asset_id": "",
                "travel_id": "",
                "status": "成功",
            }
        )

    if len(rows) != declared_rows:
        raise ValueError(f"工行PDF总笔数对账失败: {len(rows)}/{declared_rows}")
    if native_amounts["支出"] != declared_expense or native_amounts["收入"] != declared_income:
        raise ValueError(
            f"工行PDF总金额对账失败: "
            f"支出 {native_amounts['支出']:.2f}/{declared_expense:.2f}, "
            f"收入 {native_amounts['收入']:.2f}/{declared_income:.2f}"
        )

    declared = {
        "row_count": declared_rows,
        "支出": {"amount": f"{declared_expense:.2f}"},
        "收入": {"amount": f"{declared_income:.2f}"},
    }
    return rows, {
        "source_file": path.name,
        "source": "中国工商银行",
        "header_row": 1,
        "parsed_rows": len(rows),
        "parsed_by_native_direction": dict(native_counts),
        "parsed_amount_by_native_direction": {key: f"{value:.2f}" for key, value in native_amounts.items()},
        "declared": declared,
        "account_tail": account_tail,
        "owner_name": owner_name,
        "period": list(period_match.groups()) if period_match else [],
        "page_checks": page_checks,
    }


def parse_bank_pdf(path: Path) -> tuple[list[dict], dict]:
    if "工商银行" in path.name:
        return parse_icbc_pdf(path)

    with pdfplumber.open(path) as pdf:
        if not pdf.pages:
            raise ValueError(f"银行PDF为空: {path}")
        first_text = pdf.pages[0].extract_text() or ""
        if "中国建设银行" in first_text:
            bank_name = "中国建设银行"
            bank_code = "CCB"
        elif "中国工商银行" in first_text:
            bank_name = "中国工商银行"
            bank_code = "ICBC"
        else:
            raise ValueError(f"未识别银行PDF机构: {path}")

        account_match = re.search(r"卡号/账号\s*:\s*(\d+)", first_text)
        owner_match = re.search(r"客户名称\s*:\s*([^\s]+)", first_text)
        totals_match = re.search(
            r"总支出\s*[:：]\s*([\d,]+\.\d{2})\s+总收入\s*[:：]\s*([\d,]+\.\d{2})",
            first_text,
        )
        account_tail = account_match.group(1)[-4:] if account_match else ""
        owner_name = owner_match.group(1) if owner_match else ""

        rows: list[dict] = []
        native_counts: Counter[str] = Counter()
        native_amounts: Counter[str] = Counter()
        sequence_numbers: list[int] = []
        for page in pdf.pages:
            tables = page.extract_tables()
            for table in tables:
                if not table or len(table) < 2:
                    continue
                headers = [compact_text(value) for value in table[0]]
                required = {"序号", "摘要", "交易日期", "交易金额", "账户余额", "交易地点/附言", "对方账号与户名"}
                if not required.issubset(set(headers)):
                    continue
                positions = {name: headers.index(name) for name in required}
                for raw in table[1:]:
                    values = [compact_text(value) for value in raw]
                    if not any(values):
                        continue
                    get = lambda key: values[positions[key]] if positions[key] < len(values) else ""
                    sequence = int(get("序号"))
                    summary = get("摘要")
                    date_raw = get("交易日期")
                    signed_amount = Decimal(get("交易金额").replace(",", ""))
                    description = get("交易地点/附言")
                    counterparty = get("对方账号与户名")
                    when = datetime.strptime(date_raw, "%Y%m%d")
                    amount = abs(signed_amount).quantize(Decimal("0.01"))
                    native_direction = "收入" if signed_amount > 0 else "支出"
                    native_counts[native_direction] += 1
                    native_amounts[native_direction] += amount
                    sequence_numbers.append(sequence)

                    internal = bank_internal_transfer(summary, description, counterparty, owner_name)
                    refund = signed_amount > 0 and is_refund(summary, description)
                    reimbursement = signed_amount > 0 and "报销" in compact_text(
                        " ".join((summary, description))
                    )
                    if refund:
                        direction = "refund"
                        hint = category_hint(summary, description, counterparty)
                    elif signed_amount < 0:
                        direction = "expense"
                        hint = "self_transfer" if internal else category_hint(summary, description, counterparty)
                    else:
                        direction = "income"
                        if internal:
                            hint = "self_transfer"
                        elif "工资" in compact_text(" ".join((summary, description))):
                            hint = "兼职与薪资"
                        elif "利息存入" in compact_text(summary):
                            hint = "投资收益"
                        else:
                            hint = ""

                    transaction_id = f"{bank_code}-{date_raw}-{sequence:04d}"
                    notes = f"银行原始摘要={summary}; 原始方向={native_direction}"
                    if internal:
                        notes += "; internal_transfer=true"
                    if reimbursement:
                        notes += "; reimbursement=true"
                    rows.append(
                        {
                            "id": stable_row_id(f"{bank_name}:{path.name}", sequence, transaction_id),
                            "date": when.strftime("%Y-%m-%d"),
                            "time": "",
                            "source": bank_name,
                            "direction": direction,
                            "amount": f"{amount:.2f}",
                            "transaction_id": transaction_id,
                            "related_order_id": "",
                            "account": account_tail,
                            "payment_method": f"{bank_name}储蓄卡({account_tail})" if account_tail else bank_name,
                            "counterparty": counterparty,
                            "description": " - ".join(part for part in (summary, description) if part),
                            "category_hint": hint,
                            "notes": notes,
                            "asset_id": "",
                            "travel_id": "",
                            "status": "成功",
                        }
                    )

    expected_sequence = list(range(1, max(sequence_numbers, default=0) + 1))
    if sorted(sequence_numbers) != expected_sequence:
        raise ValueError(f"银行PDF序号不连续: {path}")
    declared: dict = {"row_count": len(expected_sequence)}
    if totals_match:
        declared["支出"] = {"amount": totals_match.group(1).replace(",", "")}
        declared["收入"] = {"amount": totals_match.group(2).replace(",", "")}
    return rows, {
        "source_file": path.name,
        "source": bank_name,
        "header_row": 1,
        "parsed_rows": len(rows),
        "parsed_by_native_direction": dict(native_counts),
        "parsed_amount_by_native_direction": {key: f"{value:.2f}" for key, value in native_amounts.items()},
        "declared": declared,
        "account_tail": account_tail,
    }


def extract_alipay_zips(source: Path, destination: Path, password: str) -> list[Path]:
    destination.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    for zip_path in sorted(path for path in source.glob("*.zip") if "支付宝" in path.name):
        range_match = re.search(r"(\d{8})-(\d{8})", zip_path.name)
        env_name = f"ALIPAY_PASS_{range_match.group(1)}_{range_match.group(2)}" if range_match else ""
        effective_password = os.environ.get(env_name, "") or password
        if not effective_password:
            raise ValueError(f"{zip_path.name} 缺少对应解压密码")
        password_bytes = effective_password.encode("utf-8")
        with zipfile.ZipFile(zip_path) as archive:
            files = [info for info in archive.infolist() if not info.is_dir()]
            if len(files) != 1 or Path(files[0].filename).suffix.lower() != ".csv":
                raise ValueError(f"{zip_path.name} 应只包含一个CSV，实际为 {[item.filename for item in files]}")
            info = files[0]
            target = (destination / Path(info.filename).name).resolve()
            if destination.resolve() not in target.parents:
                raise ValueError(f"不安全的ZIP条目: {info.filename}")
            try:
                content = archive.read(info, pwd=password_bytes)
            except RuntimeError as exc:
                raise ValueError(f"无法解密 {zip_path.name}：密码错误或缺失") from exc
            target.write_bytes(content)
            extracted.append(target)
    return extracted


def validate_reconciliation(items: list[dict]) -> list[dict]:
    checks = []
    direction_map = {"收入": "收入", "支出": "支出", "中性交易": "/"}
    for item in items:
        declared = item.get("declared", {})
        if "row_count" in declared:
            checks.append(
                {
                    "source_file": item["source_file"],
                    "check": "declared_row_count",
                    "expected": str(declared["row_count"]),
                    "actual": str(item["parsed_rows"]),
                    "status": "PASS" if declared["row_count"] == item["parsed_rows"] else "FAIL",
                }
            )
        for declared_name, native_name in direction_map.items():
            if declared_name not in declared:
                continue
            expected_count = declared[declared_name].get("count")
            expected_amount = Decimal(declared[declared_name]["amount"])
            actual_count = item["parsed_by_native_direction"].get(native_name, 0)
            actual_amount = Decimal(item["parsed_amount_by_native_direction"].get(native_name, "0"))
            if expected_count is not None:
                checks.append(
                    {
                        "source_file": item["source_file"],
                        "check": f"{declared_name}_count",
                        "expected": str(expected_count),
                        "actual": str(actual_count),
                        "status": "PASS" if expected_count == actual_count else "FAIL",
                    }
                )
            checks.append(
                {
                    "source_file": item["source_file"],
                    "check": f"{declared_name}_amount",
                    "expected": f"{expected_amount:.2f}",
                    "actual": f"{actual_amount:.2f}",
                    "status": "PASS" if expected_amount == actual_amount else "FAIL",
                }
            )
    return checks


def normalize_match_text(value: str) -> str:
    return re.sub(r"[\W_]+", "", clean(value).lower(), flags=re.UNICODE)


def refund_status_amount(status: str, expense_amount: Decimal) -> Decimal | None:
    text = clean(status)
    if "已全额退款" in text or "全额退款" in text or "对方已退还" in text or text == "已退还":
        return expense_amount
    match = re.search(r"退款[^\d]*([\d.]+)", text)
    if not match:
        return None
    try:
        return Decimal(match.group(1)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def raw_category_from_notes(notes: str) -> str:
    match = re.search(r"原始分类=([^;]+)", clean(notes))
    return match.group(1).strip() if match else ""


def link_refunds_conservatively(rows: list[dict]) -> list[dict]:
    expenses = [row for row in rows if row["direction"] == "expense"]
    audit = []
    for refund in [row for row in rows if row["direction"] == "refund"]:
        refund_dt = datetime.fromisoformat(f"{refund['date']} {refund['time'] or '00:00:00'}")
        refund_amount = Decimal(refund["amount"])
        refund_label = normalize_match_text(raw_category_from_notes(refund["notes"]).replace("-退款", ""))
        candidates_by_key: dict[str, tuple[int, dict, str]] = {}
        for expense in expenses:
            if expense["source"] != refund["source"]:
                continue
            expense_dt = datetime.fromisoformat(f"{expense['date']} {expense['time'] or '00:00:00'}")
            if expense_dt > refund_dt or (refund_dt - expense_dt).days > 180:
                continue
            expense_amount = Decimal(expense["amount"])
            exact_order = bool(
                refund["related_order_id"]
                and refund["related_order_id"] == expense["related_order_id"]
            )
            exact_party = bool(
                refund["counterparty"]
                and refund["counterparty"] == expense["counterparty"]
            )
            exact_description = bool(
                refund["description"]
                and refund["description"] == expense["description"]
            )
            expense_text = normalize_match_text(
                " ".join((expense["counterparty"], expense["description"], raw_category_from_notes(expense["notes"])))
            )
            label_match = bool(refund_label and len(refund_label) >= 4 and refund_label in expense_text)
            if refund["source"] == "Alipay":
                status_amount = None
                amount_equal = expense_amount == refund_amount
                strong = exact_order or (
                    expense_amount >= refund_amount
                    and (
                        (exact_party and exact_description)
                        or (amount_equal and exact_party)
                        or (amount_equal and exact_description)
                    )
                )
                if not strong:
                    continue
            else:
                status_amount = refund_status_amount(expense["status"], expense_amount)
                if status_amount != refund_amount:
                    continue
                if not exact_order and not (exact_party or exact_description or label_match):
                    continue
            score = 100 if exact_order else 40
            score += 30 if exact_party else 0
            score += 25 if exact_description else 0
            score += 25 if label_match else 0
            score += 15 if expense_amount == refund_amount else 0
            reason = (
                f"status_amount={status_amount if status_amount is not None else 'n/a'}; exact_order={exact_order}; "
                f"exact_party={exact_party}; exact_description={exact_description}; label_match={label_match}"
            )
            key = expense["transaction_id"] or expense["id"]
            previous = candidates_by_key.get(key)
            if previous is None or score > previous[0]:
                candidates_by_key[key] = (score, expense, reason)
        candidates = sorted(candidates_by_key.values(), key=lambda item: item[0], reverse=True)
        if not candidates:
            continue
        top_score, expense, reason = candidates[0]
        if len(candidates) > 1 and candidates[1][0] == top_score:
            continue
        refund["related_order_id"] = expense["transaction_id"] or expense["id"]
        audit.append(
            {
                "refund_id": refund["id"],
                "expense_id": expense["id"],
                "source": refund["source"],
                "refund_date": refund["date"],
                "amount": refund["amount"],
                "reason": reason,
            }
        )
    return audit


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--zip-password", default="")
    parser.add_argument("--wechat-only", action="store_true")
    parser.add_argument("--bank-pdf", action="append", default=[], type=Path)
    args = parser.parse_args()

    args.output.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    reconciliation: list[dict] = []
    for path in sorted(args.source.glob("*.xlsx")):
        parsed, item = parse_wechat(path)
        rows.extend(parsed)
        reconciliation.append(item)

    if not args.wechat_only:
        alipay_csvs = sorted(args.source.glob("支付宝*.csv"))
        if alipay_csvs:
            extracted = alipay_csvs
        else:
            extracted = extract_alipay_zips(args.source, args.output / "extracted", args.zip_password)
        for path in extracted:
            parsed, item = parse_alipay(path)
            rows.extend(parsed)
            reconciliation.append(item)

    for path in args.bank_pdf:
        parsed, item = parse_bank_pdf(path)
        rows.extend(parsed)
        reconciliation.append(item)

    prelinked_refunds = link_refunds_conservatively(rows)
    rows.sort(key=lambda row: (row["date"], row["time"], row["source"], row["id"]))
    write_csv(args.output / "normalized.csv", rows, NORMALIZED_FIELDS)
    write_csv(
        args.output / "prelinked_refunds.csv",
        prelinked_refunds,
        ["refund_id", "expense_id", "source", "refund_date", "amount", "reason"],
    )
    checks = validate_reconciliation(reconciliation)
    write_csv(
        args.output / "source_reconciliation.csv",
        checks,
        ["source_file", "check", "expected", "actual", "status"],
    )
    (args.output / "source_inventory.json").write_text(
        json.dumps(reconciliation, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    summary = {
        "normalized_rows": len(rows),
        "sources": dict(Counter(row["source"] for row in rows)),
        "min_date": min((row["date"] for row in rows), default=""),
        "max_date": max((row["date"] for row in rows), default=""),
        "source_check_failures": sum(check["status"] != "PASS" for check in checks),
        "prelinked_refunds": len(prelinked_refunds),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
