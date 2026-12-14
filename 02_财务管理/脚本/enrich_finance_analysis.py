from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path


ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def dec(value: object) -> Decimal:
    return Decimal(str(value or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


def num(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def compact(*values: object) -> str:
    return re.sub(r"[\W_]+", "", " ".join(str(value or "").lower() for value in values))


def contains(text: str, *words: str) -> bool:
    return any(compact(word) in text for word in words)


INSURANCE_WORDS = (
    "保险", "保费", "医疗险", "意外险", "财产险", "城镇医疗", "城乡居民医疗", "社会保险"
)


def insurance_kind(row: dict) -> tuple[str, str] | None:
    text = compact(row.get("counterparty"), row.get("description"), row.get("notes"))
    if contains(text, "城镇医疗", "城乡居民医疗", "社会保险", "医保"):
        return "社会医疗保险", "高"
    if contains(text, "意外医疗险", "医疗险", "众安保险"):
        return "商业医疗/意外险", "高"
    if contains(text, "财产保险"):
        return "财产保险", "高"
    if contains(text, "保险", "保费"):
        return "其他保险", "高"
    if contains(text, "税务交易流水") and dec(row.get("amount")) == Decimal("400.00"):
        return "疑似社会保险（待确认）", "中"
    return None


def investment_kind(row: dict) -> tuple[str, str, str] | None:
    """Return product, action, confidence for strong investment/asset evidence."""
    text = compact(row.get("counterparty"), row.get("description"), row.get("notes"))
    direction = row.get("direction", "")
    if contains(text, "积金积存"):
        return "积存金", "买入", "高"
    if contains(text, "积金赎回"):
        return "积存金", "赎回", "高"
    if contains(text, "银证转账") or (contains(text, "证券") and direction == "expense"):
        return "证券账户", "转入", "高"
    if contains(text, "银证") and direction == "income":
        return "证券账户", "转出", "高"
    if contains(text, "理财通购买", "转入零钱通", "余额宝转入"):
        return "现金管理", "转入", "高"
    if contains(text, "理财通赎回", "零钱通转出", "余额宝转出"):
        return "现金管理", "转出", "高"
    if direction == "income" and contains(text, "出手", "便宜出", "几乎全新", "银条", "妙控键盘", "手写笔"):
        product = "贵金属实物" if contains(text, "银条") else "二手物品"
        return product, "转售回款", "中"
    return None


DEFAULT_RULES = {
    "wallet_rules": {
        "shared_wallet_keywords": ["情侣小荷包", "共同小荷包", "家庭小荷包"],
        "goal_savings_keywords": ["目标储蓄", "旅行基金", "买车基金", "心愿储蓄"],
    },
    "income_counterparty_rules": [],
}


def load_rules(path: Path | None) -> dict:
    if path and path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "wallet_rules": data.get("wallet_rules", DEFAULT_RULES["wallet_rules"]),
            "income_counterparty_rules": data.get("income_counterparty_rules", []),
        }
    return DEFAULT_RULES


def wallet_kind(row: dict, rules: dict) -> tuple[str, str] | None:
    text = compact(row.get("counterparty"), row.get("description"), row.get("notes"))
    if not contains(text, "小荷包"):
        return None
    action = "转入" if row.get("direction") == "expense" else "转出"
    wallet_cfg = rules.get("wallet_rules", {})
    shared_kw = wallet_cfg.get("shared_wallet_keywords") or ["情侣小荷包", "共同小荷包"]
    goal_kw = wallet_cfg.get("goal_savings_keywords") or ["目标储蓄"]
    if shared_kw and contains(text, *shared_kw):
        return "共同钱包", action
    if goal_kw and contains(text, *goal_kw):
        return "目标储蓄", action
    return "个人小荷包", action


def detailed_expense_category(row: dict) -> tuple[str, str, str, str]:
    """Return category, subcategory, review group, confidence."""
    text = compact(row.get("counterparty"), row.get("description"), row.get("notes"))
    original = row.get("category") or "其他"
    insurance = insurance_kind(row)
    if insurance:
        return "保险保障", insurance[0], "健康与保障", insurance[1]

    if contains(text, "学费") and contains(text, "住宿费"):
        return "学习", "学杂费（含住宿）", "成长投入", "高"
    if contains(text, "学费"):
        return "学习", "学费", "成长投入", "高"
    if contains(text, "一卡通充值"):
        return "校园生活", "校园卡充值（去向待细分）", "日常生活", "中"
    if contains(text, "课程", "培训", "辅导", "私教", "考试", "报名费", "竞赛"):
        return "学习", "课程与培训", "成长投入", "高"
    if contains(text, "教材", "书店", "图书", "论文", "打印", "文印"):
        return "学习", "书籍教材与文印", "成长投入", "高"

    if contains(text, "房租", "租房", "公寓", "租金"):
        return "住宿", "房租", "固定与必要支出", "高"
    if contains(text, "宿舍", "住宿费"):
        return "住宿", "校内住宿", "固定与必要支出", "高"
    if contains(text, "物业", "水费", "电费", "燃气", "热水", "浴室"):
        return "住宿", "水电物业", "固定与必要支出", "高"

    if contains(text, "住院"):
        return "医疗", "住院", "健康与保障", "高"
    if contains(text, "口腔", "牙科"):
        return "医疗", "口腔", "健康与保障", "高"
    if contains(text, "药房", "药店", "大药房", "买药"):
        return "医疗", "药品", "健康与保障", "高"
    if contains(text, "医院", "诊所", "挂号", "体检", "医疗"):
        return "医疗", "门诊与检查", "健康与保障", "高"

    if contains(text, "12306", "铁路", "中铁", "火车", "高铁"):
        return "交通", "铁路出行", "日常生活", "高"
    if contains(text, "滴滴", "高德打车", "出租车", "顺风车"):
        return "交通", "网约车/出租车", "日常生活", "高"
    if contains(text, "地铁", "公交", "单车", "哈啰"):
        return "交通", "公共交通/骑行", "日常生活", "高"
    if contains(text, "加油", "停车"):
        return "交通", "用车", "日常生活", "高"

    if contains(text, "咖啡", "奶茶", "饮品", "瑞幸", "luckin", "蜜雪"):
        return "餐饮", "咖啡茶饮", "日常生活", "高"
    if contains(text, "水果", "售货机", "便利店", "超市"):
        return "餐饮", "零食水果与便利消费", "日常生活", "中"
    if contains(text, "外卖", "餐饮", "餐厅", "饭店", "饭馆", "食堂", "火锅", "烧烤", "面馆", "肯德基", "麦当劳", "饿了么", "美团"):
        return "餐饮", "正餐与外卖", "日常生活", "中"

    if contains(text, "会员", "订阅", "云服务", "软件", "网盘", "liblibai", "resonatetechnologies", "tamaredge", "sydneyai"):
        return "数字服务", "软件与订阅", "成长与工具", "高"
    if contains(text, "话费", "流量", "宽带", "中国联通", "中国移动", "中国电信"):
        return "通信", "话费与网络", "固定与必要支出", "高"
    if contains(text, "快递", "顺丰", "菜鸟裹裹", "寄件"):
        return "物流快递", "快递寄送", "日常生活", "高"
    if contains(text, "健身", "体育馆", "游泳馆", "瑜伽", "羽毛球", "篮球场", "台球"):
        return "运动健身", "运动与健身", "体验与休闲", "高"
    if contains(text, "美容", "美发", "理发", "美甲", "洗衣", "洗鞋", "护肤", "按摩"):
        return "个人护理", "护理与形象", "日常生活", "高"

    if contains(text, "电影", "影院", "猫眼", "游戏", "ktv", "演出", "酒吧", "电竞"):
        return "娱乐", "影音游戏与演出", "体验与休闲", "高"
    if original == "旅游" or contains(text, "景区", "旅行", "旅游", "机票", "航旅", "携程", "同程", "飞猪"):
        return "旅游", "旅行消费", "体验与休闲", "高"

    if contains(text, "淘宝", "天猫", "京东", "拼多多"):
        return "购物", "电商购物", "购物消费", "高"
    if contains(text, "超市", "商场", "百货", "购物"):
        return "购物", "日用百货", "购物消费", "中"
    if contains(text, "数码", "电器", "手机", "电脑", "平板", "相机"):
        return "购物", "数码电器", "购物消费", "中"

    if contains(text, "红包", "礼金", "礼物", "赠与", "恭贺", "生日快乐", "元旦快乐"):
        return "人情往来", "红包礼金与赠与", "人情与家庭", "高"
    if contains(text, "妈妈", "爸爸", "父母", "家人"):
        return "人情往来", "家庭支持", "人情与家庭", "中"
    if contains(text, "转账备注微信转账", "收款方备注二维码收款") and original in {"其他", "人情往来"}:
        return "个人转账", "用途待确认", "待确认", "中"

    if original == "手续费":
        return "手续费", "金融与服务手续费", "固定与必要支出", "高"
    if original in {"餐饮", "交通", "购物", "学习", "住宿", "娱乐", "医疗", "旅游", "通信", "数字服务", "人情往来", "运动健身", "个人护理", "物流快递"}:
        group = {
            "餐饮": "日常生活", "交通": "日常生活", "购物": "购物消费", "学习": "成长投入",
            "住宿": "固定与必要支出", "娱乐": "体验与休闲", "医疗": "健康与保障",
            "旅游": "体验与休闲", "通信": "固定与必要支出", "数字服务": "成长与工具",
            "人情往来": "人情与家庭", "运动健身": "体验与休闲", "个人护理": "日常生活",
            "物流快递": "日常生活",
        }[original]
        return original, "其他" + original, group, "中"
    return "其他", "用途待确认", "待确认", "低"


def income_category(row: dict, rules: dict) -> tuple[str, str]:
    text = compact(row.get("counterparty"), row.get("description"), row.get("notes"))
    src = str(row.get("source", ""))
    party = str(row.get("counterparty", "")).strip()
    for rule in rules.get("income_counterparty_rules", []):
        rule_src = str(rule.get("source") or "")
        if rule_src and rule_src != src:
            continue
        target = str(rule.get("counterparty") or "").strip()
        if not target:
            continue
        match_type = str(rule.get("match_type") or "contains").lower()
        matched = (party == target) if match_type == "exact" else (target in party)
        if matched:
            return str(rule.get("category") or "其他收入"), str(rule.get("confidence") or "高")
    if insurance_kind(row):
        return "保险理赔/补偿", "高"
    if contains(text, "工资", "薪资", "批量代付", "兼职", "劳务", "实习"):
        return "工资与劳务", "高"
    if contains(text, "奖学金", "助学金", "补助", "津贴"):
        return "奖助与补贴", "高"
    if contains(text, "利息", "收益发放", "结息", "分红"):
        return "利息与投资收益", "高"
    if contains(text, "红包", "礼金", "赠与", "生活费", "家庭支持", "妈妈", "爸爸", "父母"):
        return "礼金与家庭支持", "中"
    original = row.get("category") or "其他收入"
    if original == "兼职与薪资":
        return "工资与劳务", "高"
    if original == "投资收益":
        return "利息与投资收益", "高"
    if original == "礼金与赠与":
        return "礼金与家庭支持", "中"
    return "其他收入（待确认）", "低"


def manual_expense_category(override: dict) -> tuple[str, str, str, str, str]:
    """Classify a free-form user purpose.

    Returns category, subcategory, review group, confidence and accounting treatment.
    User wording is the strongest evidence; automatically propagated wording remains auditable.
    """
    purpose_raw = str(override.get("purpose") or "").strip()
    text = compact(purpose_raw)
    provenance = override.get("provenance") or "user"
    note = str(override.get("note") or "")
    confidence = "高" if provenance == "user" or "高置信度" in note else "中"

    def hit(*words: str) -> bool:
        return contains(text, *words)

    if hit("接单退", "稿费退", "客户退款"):
        return "接单收入冲减", "客户退款", "收入调整", confidence, "income_refund"
    if hit("替别人收", "帮助老师收", "帮老师收", "代替老师收", "代收代付", "代收的钱", "转交别人的钱"):
        return "代收代付", "转出代收款", "资金管理", confidence, "pass_through"
    if hit("转到自己的", "自己的银行卡", "本人账户", "自己账户", "资金搬运", "不是消费"):
        return "内部转账", "本人账户划转", "资金管理", confidence, "internal_transfer"

    if hit("保险", "保费", "医保"):
        return "保险保障", "保险缴费", "健康与保障", confidence, "expense"
    if hit("积存金", "黄金", "理财", "证券", "基金"):
        return "投资理财", "投资买入", "资产配置", confidence, "investment"
    if hit("培训", "就业辅导", "设计比赛", "比赛报名", "参赛费", "报名设计", "考试", "考驾照", "学车", "补考费", "课程", "学习"):
        return "学习", "培训考试与竞赛", "成长投入", confidence, "expense"
    if hit("打印", "文印", "复印", "教材", "书籍"):
        return "学习", "书籍教材与文印", "成长投入", confidence, "expense"
    if hit("房租", "租房", "住宿", "定金"):
        return "住宿", "房租与租房定金", "固定与必要支出", confidence, "expense"
    if hit("宿舍水", "热水", "水费", "电费", "物业"):
        return "住宿", "水电物业", "固定与必要支出", confidence, "expense"
    if hit("医院", "看病", "药", "眼镜", "体检", "医疗", "牙"):
        return "医疗", "医疗与健康用品", "健康与保障", confidence, "expense"
    if hit("飞机票", "机票", "火车", "高铁", "地铁", "公交", "校园公交", "共享单车", "骑行", "打车", "机场交通", "交通费", "租共享单车"):
        return "交通", "公共交通与出行", "日常生活", confidence, "expense"
    if hit("旅游", "旅行", "景区"):
        return "旅游", "旅行消费", "体验与休闲", confidence, "expense"
    if hit("奶茶", "茶饮", "咖啡"):
        return "餐饮", "咖啡茶饮", "日常生活", confidence, "expense"
    if hit("吃饭", "聚餐", "餐饮", "正餐", "外卖"):
        return "餐饮", "正餐与外卖", "日常生活", confidence, "expense"
    if hit("零食", "水果", "榴莲", "面包", "烘焙", "牛奶", "便利店", "食品"):
        return "餐饮", "零食水果与便利消费", "日常生活", confidence, "expense"
    if hit("超市"):
        return "购物", "超市购物", "购物消费", confidence, "expense"
    if hit("淘宝", "京东", "拼多多", "抖音买", "小红书电商", "电商平台购物", "衣服", "羽绒服", "电子锁", "首饰", "日用品", "购物"):
        return "购物", "电商与日用购物", "购物消费", confidence, "expense"
    if hit("会员", "订阅", "软件", "设计工具", "网盘", "视频", "音乐", "求职"):
        return "数字服务", "软件与会员订阅", "成长与工具", confidence, "expense"
    if hit("电话费", "话费", "流量", "宽带", "联通", "移动", "电信"):
        return "通信", "话费与网络", "固定与必要支出", confidence, "expense"
    if hit("快递", "寄件"):
        return "物流快递", "快递寄送", "日常生活", confidence, "expense"
    if hit("健身", "运动", "keep", "徒步", "球馆", "游泳"):
        return "运动健身", "运动与户外", "体验与休闲", confidence, "expense"
    if hit("洗衣", "理发", "拍写真", "摄影", "美发", "护理"):
        return "个人护理", "护理与形象", "日常生活", confidence, "expense"
    if hit("电影", "游戏", "彩票", "娱乐", "手工diy"):
        return "娱乐", "影音游戏与休闲", "体验与休闲", confidence, "expense"
    if hit("给我爸", "给我妈", "给父母", "礼物", "红包", "人情"):
        return "人情往来", "家庭礼物与人情", "人情与家庭", confidence, "expense"
    if hit("捐款", "寺庙"):
        return "公益捐赠", "捐赠", "人情与家庭", confidence, "expense"
    if hit("找人帮忙", "解决问题", "服务费"):
        return "生活服务", "有偿服务", "日常生活", confidence, "expense"
    if hit("消费的钱", "用途不清楚", "不记得"):
        return "其他", "用途仍待确认", "待确认", "低", "expense"
    return "其他", purpose_raw or "用途仍待确认", "待确认", "低", "expense"


def pick_existing(directory: Path, *names: str) -> Path:
    for name in names:
        candidate = directory / name
        if candidate.exists():
            return candidate
    return directory / names[0]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--analysis", required=True, type=Path)
    parser.add_argument("--manual-overrides", type=Path)
    parser.add_argument("--rules", type=Path)
    args = parser.parse_args()
    default_rules_path = Path(__file__).resolve().parent / "finance_rules.json"
    rules = load_rules(args.rules or (default_rules_path if default_rules_path.exists() else None))
    root = args.analysis
    if (root / "基础口径数据").exists():
        baseline_dir = root / "基础口径数据"
    elif (root / "baseline" / "summary.json").exists():
        baseline_dir = root / "baseline"
    else:
        baseline_dir = root
    refined_dir = root / "复盘口径数据"
    refined_dir.mkdir(parents=True, exist_ok=True)

    summary = json.loads(pick_existing(baseline_dir, "基础汇总数据.json", "summary.json").read_text(encoding="utf-8"))
    rows = read_csv(pick_existing(baseline_dir, "清洗后交易明细.csv", "cleaned_transactions.csv"))
    refunds = read_csv(pick_existing(baseline_dir, "退款匹配记录.csv", "refund_matches.csv"))
    aa_rows = read_csv(pick_existing(baseline_dir, "AA分摊冲减记录.csv", "aa_offsets.csv"))
    resale_rows = read_csv(pick_existing(baseline_dir, "资产转售核对.csv", "asset_resale_audit.csv"))

    override_records: list[dict] = []
    if args.manual_overrides and args.manual_overrides.exists():
        override_payload = json.loads(args.manual_overrides.read_text(encoding="utf-8"))
        override_records = override_payload.get("records", override_payload) if isinstance(override_payload, dict) else override_payload
    overrides_by_transaction_id = {
        str(item.get("transaction_id")): item
        for item in override_records
        if item.get("transaction_id")
    }

    by_id = {row["id"]: row for row in rows}
    matched_refunds = {row["refund_id"]: row for row in refunds if row.get("status") == "matched"}
    unmatched_refunds = {row["refund_id"]: row for row in refunds if row.get("status") != "matched"}
    aa_by_id = {row["aa_id"]: row for row in aa_rows}
    linked_resales = {row["resale_id"]: row for row in resale_rows if row.get("status") == "linked"}

    expense_class: dict[str, tuple[str, str, str, str]] = {}
    manual_class: dict[str, tuple[str, str, str, str, str]] = {}
    for row in rows:
        if row.get("direction") == "expense" and row.get("category") != "内部转账":
            override = overrides_by_transaction_id.get(str(row.get("transaction_id", "")))
            if override:
                manual_class[row["id"]] = manual_expense_category(override)
                expense_class[row["id"]] = manual_class[row["id"]][:4]
            else:
                expense_class[row["id"]] = detailed_expense_category(row)

    detailed: list[dict] = []
    investment_transactions: list[dict] = []
    insurance_transactions: list[dict] = []
    wallet_transactions: list[dict] = []

    for row in rows:
        amount = dec(row.get("amount"))
        direction = row.get("direction", "")
        original = row.get("category") or ""
        flow_type = "其他"
        category = original or "其他"
        subcategory = ""
        review_group = ""
        confidence = "高"
        expense_contribution = ZERO
        income_contribution = ZERO
        investment_outflow = ZERO
        investment_inflow = ZERO
        insurance_outflow = ZERO
        insurance_inflow = ZERO
        wallet_outflow = ZERO
        wallet_inflow = ZERO
        asset_recovery = ZERO
        manual_override = overrides_by_transaction_id.get(str(row.get("transaction_id", "")))
        manual_purpose = str((manual_override or {}).get("purpose") or "")
        manual_provenance = str((manual_override or {}).get("provenance") or "")
        manual_note = str((manual_override or {}).get("note") or "")
        manual_treatment = ""

        investment = investment_kind(row)
        wallet = wallet_kind(row, rules)
        if investment:
            product, action, confidence = investment
            flow_type = "投资资金流" if action != "转售回款" else "资产转售回款"
            category = product
            subcategory = action
            review_group = "资产配置"
            if action == "转售回款":
                asset_recovery = amount
                # 无 asset_id 的转售按 Skill 保守口径仍保留在真实收入；明确的中性交易继续排除。
                if original != "内部转账" and direction == "income":
                    income_contribution = amount
            else:
                # 支付宝/微信的中性理财记录可能不提供可靠收支方向，优先使用动作语义。
                if action in {"买入", "转入"}:
                    investment_outflow = amount
                else:
                    investment_inflow = amount
                investment_transactions.append({
                    "date": row["date"], "time": row.get("time", ""), "product": product,
                    "action": action, "amount": num(amount), "direction": direction,
                    "source": row.get("source", ""), "confidence": confidence,
                    "description": row.get("description", ""),
                })
        elif wallet:
            wallet_name, action = wallet
            flow_type = "储蓄/共同钱包"
            category = wallet_name
            subcategory = action
            review_group = "资金管理"
            confidence = "高"
            if direction == "expense":
                wallet_outflow = amount
            else:
                wallet_inflow = amount
            wallet_transactions.append({
                "date": row["date"], "wallet": wallet_name, "action": action,
                "amount": num(amount), "direction": direction, "source": row.get("source", ""),
            })
        elif row["id"] in matched_refunds:
            match = matched_refunds[row["id"]]
            expense = by_id.get(match.get("expense_id", ""), {})
            if expense.get("id", "") in expense_class:
                category, subcategory, review_group, confidence = expense_class[expense["id"]]
                flow_type = "消费退款"
                # 部分退款或累计退款超过原支出时，以分析器实际核销金额为准。
                expense_contribution = -dec(match.get("amount"))
            else:
                category, subcategory, review_group, confidence = "内部资金退款", "原交易已排除", "资金管理", "中"
                flow_type = "内部划转关联退款"
        elif row["id"] in unmatched_refunds:
            flow_type = "未匹配退款"
            category = "未匹配退款"
            subcategory = "原消费未确认"
            review_group = "待确认"
            confidence = "低"
        elif row["id"] in aa_by_id:
            audit = aa_by_id[row["id"]]
            expense = by_id.get(audit.get("expense_id", ""), {})
            category, subcategory, review_group, confidence = expense_class.get(
                expense.get("id", ""), ("未分配AA冲减", "分摊/报销未分配", "消费补回", "中")
            )
            flow_type = "AA/报销补回"
            expense_contribution = -amount
        elif row["id"] in linked_resales:
            audit = linked_resales[row["id"]]
            expense = by_id.get(audit.get("purchase_id", ""), {})
            category, subcategory, review_group, confidence = expense_class.get(
                expense.get("id", ""), ("资产转售", "原购买待确认", "资产配置", "中")
            )
            flow_type = "资产转售冲减"
            expense_contribution = -amount
        elif direction == "expense" and original != "内部转账":
            category, subcategory, review_group, confidence = expense_class[row["id"]]
            manual_treatment = manual_class.get(row["id"], ("", "", "", "", "expense"))[4]
            effective_amount = dec((manual_override or {}).get("own_amount") or amount)
            if manual_treatment == "income_refund":
                flow_type = "接单收入退款"
                income_contribution = -effective_amount
            elif manual_treatment == "pass_through":
                flow_type = "代收代付"
            elif manual_treatment == "internal_transfer":
                flow_type = "资金搬运"
            elif manual_treatment == "investment":
                flow_type = "投资资金流"
                investment_outflow = effective_amount
            else:
                flow_type = "保障支出" if category == "保险保障" else "生活消费"
                expense_contribution = effective_amount
            if category == "保险保障" and expense_contribution:
                insurance_outflow = amount
        elif direction == "income" and original != "内部转账" and original != "AA/报销补回":
            category, confidence = income_category(row, rules)
            subcategory = category
            review_group = "收入"
            flow_type = "保险理赔/补偿" if category == "保险理赔/补偿" else "真实收入"
            income_contribution = amount
            if category == "保险理赔/补偿":
                insurance_inflow = amount
        elif original == "内部转账":
            text = compact(row.get("counterparty"), row.get("description"), row.get("notes"))
            flow_type = "债务偿还" if direction == "expense" and contains(text, "还款") else "资金搬运"
            if flow_type == "债务偿还":
                category, subcategory = "债务偿还", "信用卡/平台还款"
            elif contains(text, "提现", "充值", "银联入账", "现金存入", "现金取款"):
                category, subcategory = "账户间划转", "银行卡与支付平台"
            else:
                category, subcategory = "内部转账", "其他资金搬运"
            review_group = "资金管理"
            confidence = "中"
        elif direction == "refund":
            flow_type = "未匹配退款"
            category, subcategory, review_group, confidence = "未匹配退款", "原消费未确认", "待确认", "低"

        if insurance_outflow or insurance_inflow:
            insurance_transactions.append({
                "date": row["date"], "direction": direction, "amount": num(amount),
                "type": subcategory if insurance_outflow else "保险理赔/补偿",
                "source": row.get("source", ""), "confidence": confidence,
                "counterparty": row.get("counterparty", ""), "description": row.get("description", ""),
            })

        detailed.append({
            "id": row["id"], "date": row["date"], "time": row.get("time", ""),
            "year": row["date"][:4], "month": row["date"][:7], "source": row.get("source", ""),
            "direction": direction, "amount": num(amount), "flow_type": flow_type,
            "review_category": category, "subcategory": subcategory,
            "review_group": review_group, "original_category": original, "confidence": confidence,
            "expense_contribution": num(expense_contribution), "income_contribution": num(income_contribution),
            "investment_outflow": num(investment_outflow), "investment_inflow": num(investment_inflow),
            "insurance_outflow": num(insurance_outflow), "insurance_inflow": num(insurance_inflow),
            "wallet_outflow": num(wallet_outflow), "wallet_inflow": num(wallet_inflow),
            "asset_recovery": num(asset_recovery),
            "payment_method": row.get("payment_method", ""), "counterparty": row.get("counterparty", ""),
            "description": row.get("description", ""), "status": row.get("status", ""),
            "transaction_id": row.get("transaction_id", ""), "notes": row.get("notes", ""),
            "manual_purpose": manual_purpose, "manual_provenance": manual_provenance,
            "manual_note": manual_note, "manual_treatment": manual_treatment,
        })

    def aggregate(records: list[dict], keys: tuple[str, ...], value_fields: tuple[str, ...]) -> list[dict]:
        grouped: dict[tuple[str, ...], dict[str, Decimal | str | int]] = {}
        for record in records:
            key = tuple(str(record.get(name, "")) for name in keys)
            if key not in grouped:
                grouped[key] = {name: key[index] for index, name in enumerate(keys)}
                grouped[key]["count"] = 0
                for field in value_fields:
                    grouped[key][field] = ZERO
            grouped[key]["count"] = int(grouped[key]["count"]) + 1
            for field in value_fields:
                grouped[key][field] = Decimal(str(grouped[key][field])) + dec(record.get(field))
        result = []
        for item in grouped.values():
            output = dict(item)
            for field in value_fields:
                output[field] = num(Decimal(str(output[field])))
            result.append(output)
        return result

    categories = aggregate(detailed, ("review_category",), ("expense_contribution",))
    categories.sort(key=lambda item: item["expense_contribution"], reverse=True)
    subcategories = aggregate(detailed, ("review_category", "subcategory"), ("expense_contribution",))
    subcategories.sort(key=lambda item: item["expense_contribution"], reverse=True)
    groups = aggregate(detailed, ("review_group",), ("expense_contribution",))
    groups.sort(key=lambda item: item["expense_contribution"], reverse=True)
    incomes = aggregate(detailed, ("review_category",), ("income_contribution",))
    incomes = [row for row in incomes if row["income_contribution"] != 0]
    incomes.sort(key=lambda item: item["income_contribution"], reverse=True)

    years = aggregate(
        detailed, ("year",),
        ("expense_contribution", "income_contribution", "investment_outflow", "investment_inflow", "insurance_outflow", "insurance_inflow", "wallet_outflow", "wallet_inflow", "asset_recovery"),
    )
    for item in years:
        item["living_net"] = round(item["income_contribution"] - item["expense_contribution"], 2)
        item["investment_net"] = round(item["investment_outflow"] - item["investment_inflow"], 2)
        item["wallet_net"] = round(item["wallet_outflow"] - item["wallet_inflow"], 2)
    years.sort(key=lambda item: item["year"])

    monthly = aggregate(
        detailed, ("month",),
        ("expense_contribution", "income_contribution", "investment_outflow", "investment_inflow", "insurance_outflow", "wallet_outflow", "wallet_inflow"),
    )
    for item in monthly:
        item["living_net"] = round(item["income_contribution"] - item["expense_contribution"], 2)
    monthly.sort(key=lambda item: item["month"])

    investments = aggregate(
        detailed, ("review_category",), ("investment_outflow", "investment_inflow")
    )
    investments = [row for row in investments if row["investment_outflow"] or row["investment_inflow"]]
    for item in investments:
        item["net_contribution"] = round(item["investment_outflow"] - item["investment_inflow"], 2)
    investments.sort(key=lambda item: abs(item["net_contribution"]), reverse=True)

    insurance_summary = aggregate(
        detailed, ("subcategory",), ("insurance_outflow", "insurance_inflow")
    )
    insurance_summary = [row for row in insurance_summary if row["insurance_outflow"] or row["insurance_inflow"]]
    insurance_summary.sort(key=lambda item: item["insurance_outflow"] + item["insurance_inflow"], reverse=True)

    wallets = aggregate(detailed, ("review_category",), ("wallet_outflow", "wallet_inflow"))
    wallets = [row for row in wallets if row["wallet_outflow"] or row["wallet_inflow"]]
    for item in wallets:
        item["net_transfer_in"] = round(item["wallet_outflow"] - item["wallet_inflow"], 2)
    wallets.sort(key=lambda item: abs(item["net_transfer_in"]), reverse=True)

    merchant_map: dict[str, dict] = {}
    for record in detailed:
        amount = dec(record["expense_contribution"])
        party = record.get("counterparty", "") or "未提供交易对方"
        if amount <= 0:
            continue
        item = merchant_map.setdefault(party, {"counterparty": party, "count": 0, "net_expense": ZERO, "top_category": defaultdict(Decimal)})
        item["count"] += 1
        item["net_expense"] += amount
        item["top_category"][record["review_category"]] += amount
    merchants = []
    for item in merchant_map.values():
        top_category = max(item["top_category"].items(), key=lambda pair: pair[1])[0]
        merchants.append({
            "counterparty": item["counterparty"], "count": item["count"],
            "net_expense": num(item["net_expense"]), "top_category": top_category,
        })
    merchants.sort(key=lambda item: item["net_expense"], reverse=True)

    review_items = [
        {
            "date": row["date"], "amount": row["amount"], "source": row["source"],
            "review_category": row["review_category"], "subcategory": row["subcategory"],
            "counterparty": row["counterparty"], "description": row["description"],
            "confidence": row["confidence"],
        }
        for row in detailed
        if row["expense_contribution"] > 0 and row["review_group"] == "待确认"
    ]
    review_items.sort(key=lambda item: item["amount"], reverse=True)

    totals = {
        "actual_expense": num(sum((dec(row["expense_contribution"]) for row in detailed), ZERO)),
        "true_income": num(sum((dec(row["income_contribution"]) for row in detailed), ZERO)),
        "insurance_paid": num(sum((dec(row["insurance_outflow"]) for row in detailed), ZERO)),
        "insurance_received": num(sum((dec(row["insurance_inflow"]) for row in detailed), ZERO)),
        "investment_outflow": num(sum((dec(row["investment_outflow"]) for row in detailed), ZERO)),
        "investment_inflow": num(sum((dec(row["investment_inflow"]) for row in detailed), ZERO)),
        "wallet_outflow": num(sum((dec(row["wallet_outflow"]) for row in detailed), ZERO)),
        "wallet_inflow": num(sum((dec(row["wallet_inflow"]) for row in detailed), ZERO)),
        "asset_recovery": num(sum((dec(row["asset_recovery"]) for row in detailed), ZERO)),
    }
    totals["living_expense_ex_insurance"] = round(totals["actual_expense"] - totals["insurance_paid"], 2)
    totals["living_net"] = round(totals["true_income"] - totals["actual_expense"], 2)
    totals["investment_net"] = round(totals["investment_outflow"] - totals["investment_inflow"], 2)
    totals["wallet_net"] = round(totals["wallet_outflow"] - totals["wallet_inflow"], 2)

    baseline_expense = dec(summary["totals"]["actual_expense"])
    baseline_income = dec(summary["totals"]["true_income"])
    manual_expense_adjustment = sum(
        (dec(row["expense_contribution"]) - dec(row["amount"]) for row in detailed
         if row.get("manual_purpose") and row.get("direction") == "expense" and row.get("original_category") != "内部转账"),
        ZERO,
    )
    manual_income_adjustment = sum(
        (dec(row["income_contribution"]) for row in detailed if row.get("manual_treatment") == "income_refund"),
        ZERO,
    )
    expected_expense = baseline_expense + manual_expense_adjustment
    expected_income = baseline_income + manual_income_adjustment
    expense_difference = dec(totals["actual_expense"]) - expected_expense
    income_difference = dec(totals["true_income"]) - expected_income
    inv_outflow_total = num(sum((dec(row["investment_outflow"]) for row in detailed), ZERO))
    inv_inflow_total = num(sum((dec(row["investment_inflow"]) for row in detailed), ZERO))
    inv_net_expected = round(inv_outflow_total - inv_inflow_total, 2)
    inv_net_actual = round(sum(row["net_contribution"] for row in investments), 2)
    checks = [
        {"check": "人工补充后详细支出与调整口径一致", "expected": num(expected_expense), "actual": totals["actual_expense"], "difference": num(expense_difference), "status": "PASS" if expense_difference == ZERO else "FAIL"},
        {"check": "退款调整后真实收入一致", "expected": num(expected_income), "actual": totals["true_income"], "difference": num(income_difference), "status": "PASS" if income_difference == ZERO else "FAIL"},
        {"check": "投资净投入勾稽一致", "expected": inv_net_expected, "actual": inv_net_actual, "difference": round(inv_net_actual - inv_net_expected, 2), "status": "PASS" if inv_net_actual == inv_net_expected else "FAIL"},
        {"check": "人工补充交易全部匹配", "expected": len(override_records), "actual": sum(bool(row.get("manual_purpose")) for row in detailed), "difference": len(override_records) - sum(bool(row.get("manual_purpose")) for row in detailed), "status": "PASS" if len(override_records) == sum(bool(row.get("manual_purpose")) for row in detailed) else "FAIL"},
    ]

    totals.update({
        "baseline_actual_expense": num(baseline_expense),
        "baseline_true_income": num(baseline_income),
        "manual_expense_adjustment": num(manual_expense_adjustment),
        "manual_income_adjustment": num(manual_income_adjustment),
        "manual_override_count": len(override_records),
        "manual_user_count": sum(item.get("provenance") == "user" for item in override_records),
        "manual_auto_count": sum(item.get("provenance") == "auto" for item in override_records),
        "pending_review_count": len(review_items),
        "pending_review_amount": num(sum((dec(item["amount"]) for item in review_items), ZERO)),
    })

    payload = {
        "period": summary["period"], "totals": totals, "years": years, "monthly": monthly,
        "categories": categories, "subcategories": subcategories, "groups": groups,
        "incomes": incomes, "investments": investments, "investment_transactions": investment_transactions,
        "insurance": insurance_summary, "insurance_transactions": insurance_transactions,
        "wallets": wallets, "wallet_transactions": wallet_transactions,
        "merchants": merchants[:100], "review_items": review_items, "checks": checks,
        "notes": [
            "生活消费与保障支出计入实际支出；投资买入、赎回和账户划转不计入消费或真实收入。",
            "小荷包转入转出作为储蓄/共同钱包资金流单列，不再作为人情消费或礼金收入。",
            "税务局400元缴费按金额和交易特征列为疑似社会保险，保留中等置信度并进入待复核范围。",
            "个人转账缺少用途证据时归入用途待确认，不擅自判断为礼物、借款或本人账户转账。",
            f"已纳入{len(override_records)}笔人工用途补充（本人填写{sum(item.get('provenance') == 'user' for item in override_records)}笔、按交易对方自动补全{sum(item.get('provenance') == 'auto' for item in override_records)}笔）。",
            *[str(r.get("note")) for r in rules.get("income_counterparty_rules", []) if r.get("note")],
            "明确标注为代收代付或本人账户划转的支出从生活消费剔除，仍保留在完整明细中供审计。",
        ],
    }

    write_csv(refined_dir / "分类支出汇总.csv", list(categories[0].keys()) if categories else [], categories)
    write_csv(refined_dir / "收入来源汇总.csv", list(incomes[0].keys()) if incomes else [], incomes)
    write_csv(refined_dir / "月度收支汇总.csv", list(monthly[0].keys()) if monthly else [], monthly)
    write_csv(refined_dir / "完整复盘明细.csv", list(detailed[0].keys()) if detailed else [], detailed)
    write_csv(refined_dir / "年度复盘汇总.csv", list(years[0].keys()) if years else [], years)
    write_csv(refined_dir / "二级分类支出汇总.csv", list(subcategories[0].keys()) if subcategories else [], subcategories)
    write_csv(refined_dir / "投资理财汇总.csv", list(investments[0].keys()) if investments else [], investments)
    write_csv(refined_dir / "保险保障汇总.csv", list(insurance_summary[0].keys()) if insurance_summary else [], insurance_summary)
    write_csv(refined_dir / "待确认支出清单.csv", list(review_items[0].keys()) if review_items else [], review_items)
    (refined_dir / "复盘汇总数据.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 网页只嵌入聚合与脱敏字段，不含姓名、交易号、账号、原始备注或商户明细。
    # The browser artifact receives only yearly/category aggregates. This keeps it private-safe
    # and compact while preserving every chart and year filter used by the dashboard.
    public_rows = aggregate(
        detailed,
        ("year", "review_category", "subcategory", "review_group"),
        ("expense_contribution", "income_contribution", "investment_outflow", "investment_inflow",
         "insurance_outflow", "insurance_inflow", "wallet_outflow", "wallet_inflow", "asset_recovery"),
    )
    dashboard_data = {
        "period": payload["period"], "totals": totals, "years": years, "categories": categories,
        "subcategories": subcategories, "groups": groups, "incomes": incomes,
        "investments": investments, "insurance": insurance_summary, "wallets": wallets,
        "rows": public_rows, "notes": payload["notes"],
    }
    html = build_dashboard(dashboard_data)
    dashboard = root / "交互看板"
    dashboard.mkdir(exist_ok=True)
    (dashboard / "财务复盘看板.html").write_text(html, encoding="utf-8")
    print(json.dumps({"totals": totals, "checks": checks, "dashboard": str(dashboard / "财务复盘看板.html")}, ensure_ascii=False, indent=2))


def build_dashboard(data: dict) -> str:
    embedded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    template = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>个人财务习惯复盘</title>
<style>
:root{--bg:#f4f6f8;--card:#fff;--ink:#183153;--muted:#667085;--line:#e2e8f0;--blue:#2f75b5;--teal:#2f8f83;--green:#4f8f46;--amber:#c67b2c;--purple:#7760a8;--red:#b54747}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 system-ui,-apple-system,"Microsoft YaHei",sans-serif}main{max-width:1320px;margin:auto;padding:24px}
.hero{display:flex;justify-content:space-between;gap:18px;align-items:end;margin-bottom:16px}h1{margin:0;font-size:28px}.sub,.muted{color:var(--muted)}select{padding:8px 12px;border:1px solid var(--line);border-radius:9px;background:#fff}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:14px}.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;box-shadow:0 3px 14px #1831530a}.kpi{grid-column:span 2}.half{grid-column:span 6}.third{grid-column:span 4}.full{grid-column:1/-1}.value{font-size:24px;font-weight:750;margin-top:4px}.label{color:var(--muted)}h2{font-size:17px;margin:0 0 12px}.barrow{display:grid;grid-template-columns:minmax(105px,1.1fr) 2fr 100px;gap:9px;align-items:center;margin:8px 0}.track{height:10px;background:#edf1f5;border-radius:99px;overflow:hidden}.fill{height:100%;border-radius:99px}.num{text-align:right;font-variant-numeric:tabular-nums}table{width:100%;border-collapse:collapse}th,td{padding:9px 8px;border-bottom:1px solid var(--line);text-align:left}th{color:var(--muted);font-weight:650}.scroll{max-height:440px;overflow:auto}.pill{display:inline-block;padding:2px 8px;border-radius:99px;background:#eef4fb;color:var(--blue)}.note{background:#f8fafc;border-left:4px solid var(--teal);padding:10px 12px;margin:8px 0}.neg{color:var(--red)}.pos{color:var(--green)}
@media(max-width:900px){.kpi,.third,.half{grid-column:1/-1}.hero{align-items:flex-start;flex-direction:column}.barrow{grid-template-columns:95px 1fr 86px}}
</style></head><body><main>
<div class="hero"><div><h1>个人财务习惯复盘</h1><div class="sub" id="period"></div></div><label>查看年份 <select id="year"></select></label></div>
<div class="grid">
<section class="card kpi"><div class="label">实际生活支出</div><div class="value" id="expense"></div><div class="muted">含保险，不含投资和资金搬运</div></section>
<section class="card kpi"><div class="label">真实收入</div><div class="value" id="income"></div><div class="muted">不含退款、小荷包和账户划转</div></section>
<section class="card kpi"><div class="label">生活收支结余</div><div class="value" id="net"></div><div class="muted">真实收入减实际生活支出</div></section>
<section class="card kpi"><div class="label">保险保费</div><div class="value" id="insurance"></div><div class="muted">保障支出，已包含在生活支出</div></section>
<section class="card kpi"><div class="label">投资净投入</div><div class="value" id="investment"></div><div class="muted">买入/转入减赎回/转出</div></section>
<section class="card kpi"><div class="label">小荷包净转入</div><div class="value" id="wallet"></div><div class="muted">储蓄/共同钱包资金流</div></section>
<section class="card half"><h2>钱花在哪些生活领域</h2><div id="groups"></div></section>
<section class="card half"><h2>详细支出分类</h2><div id="categories"></div></section>
<section class="card third"><h2>投资与资产资金流</h2><div id="investments"></div></section>
<section class="card third"><h2>保险保障</h2><div id="insuranceTable"></div></section>
<section class="card third"><h2>储蓄与共同钱包</h2><div id="wallets"></div></section>
<section class="card full"><h2>二级分类明细</h2><div class="scroll"><table><thead><tr><th>一级分类</th><th>二级分类</th><th class="num">净支出</th><th class="num">交易/调整数</th></tr></thead><tbody id="subcategories"></tbody></table></div></section>
<section class="card full"><h2>年度复盘</h2><div class="scroll"><table><thead><tr><th>年份</th><th class="num">实际支出</th><th class="num">真实收入</th><th class="num">生活结余</th><th class="num">保费</th><th class="num">投资净投入</th><th class="num">小荷包净转入</th></tr></thead><tbody id="years"></tbody></table></div></section>
<section class="card full"><h2>口径说明</h2><div id="notes"></div></section>
</div></main><script>
const DATA=__DATA__; const $=id=>document.getElementById(id); const money=n=>'¥'+Number(n||0).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const sum=(rows,key)=>rows.reduce((a,b)=>a+Number(b[key]||0),0); const group=(rows,key,val)=>{const m={};for(const r of rows)m[r[key]]=(m[r[key]]||0)+Number(r[val]||0);return m};
const colors=['#2f75b5','#2f8f83','#7760a8','#c67b2c','#4f8f46','#8f6b53','#b54747','#5f7f9c'];
function bars(id,items,key){const x=items.filter(r=>Math.abs(Number(r[key]||0))>.004).sort((a,b)=>Math.abs(b[key])-Math.abs(a[key])).slice(0,10);const max=Math.max(...x.map(r=>Math.abs(r[key])),1);$(id).innerHTML=x.map((r,i)=>`<div class="barrow"><span>${r.label}</span><span class="track"><span class="fill" style="display:block;width:${Math.abs(r[key])/max*100}%;background:${colors[i%colors.length]}"></span></span><span class="num">${money(r[key])}</span></div>`).join('')||'<div class="muted">该范围没有数据</div>'}
function render(){const y=$('year').value;const rows=y==='all'?DATA.rows:DATA.rows.filter(r=>r.year===y);const expense=sum(rows,'expense_contribution'),income=sum(rows,'income_contribution'),ins=sum(rows,'insurance_outflow'),inv=sum(rows,'investment_outflow')-sum(rows,'investment_inflow'),wallet=sum(rows,'wallet_outflow')-sum(rows,'wallet_inflow');
$('expense').textContent=money(expense);$('income').textContent=money(income);$('net').textContent=money(income-expense);$('net').className='value '+(income-expense<0?'neg':'pos');$('insurance').textContent=money(ins);$('investment').textContent=money(inv);$('wallet').textContent=money(wallet);
const g=group(rows,'review_group','expense_contribution');bars('groups',Object.entries(g).map(([label,value])=>({label,value})),'value');const c=group(rows,'review_category','expense_contribution');bars('categories',Object.entries(c).map(([label,value])=>({label,value})),'value');
const invMap={};for(const r of rows){if(!r.investment_outflow&&!r.investment_inflow)continue;const k=r.review_category;invMap[k]=(invMap[k]||0)+Number(r.investment_outflow)-Number(r.investment_inflow)}bars('investments',Object.entries(invMap).map(([label,value])=>({label,value})),'value');
const insMap=group(rows,'subcategory','insurance_outflow');bars('insuranceTable',Object.entries(insMap).filter(([,v])=>v).map(([label,value])=>({label,value})),'value');const wMap={};for(const r of rows){if(!r.wallet_outflow&&!r.wallet_inflow)continue;wMap[r.review_category]=(wMap[r.review_category]||0)+Number(r.wallet_outflow)-Number(r.wallet_inflow)}bars('wallets',Object.entries(wMap).map(([label,value])=>({label,value})),'value');
const sub={};for(const r of rows){if(!r.expense_contribution)continue;const k=r.review_category+'\u0000'+r.subcategory;if(!sub[k])sub[k]={category:r.review_category,subcategory:r.subcategory,value:0,count:0};sub[k].value+=Number(r.expense_contribution);sub[k].count+=Number(r.count||1)} $('subcategories').innerHTML=Object.values(sub).sort((a,b)=>b.value-a.value).map(r=>`<tr><td>${r.category}</td><td>${r.subcategory}</td><td class="num">${money(r.value)}</td><td class="num">${r.count}</td></tr>`).join('');}
$('period').textContent=`账期：${DATA.period.start} 至 ${DATA.period.end}｜人民币｜本地私密分析`;const years=[...new Set(DATA.rows.map(r=>r.year))].sort();$('year').innerHTML='<option value="all">全部年份</option>'+years.map(y=>`<option>${y}</option>`).join('');$('year').addEventListener('change',render);
$('years').innerHTML=DATA.years.map(r=>`<tr><td>${r.year}</td><td class="num">${money(r.expense_contribution)}</td><td class="num">${money(r.income_contribution)}</td><td class="num ${r.living_net<0?'neg':'pos'}">${money(r.living_net)}</td><td class="num">${money(r.insurance_outflow)}</td><td class="num">${money(r.investment_net)}</td><td class="num">${money(r.wallet_net)}</td></tr>`).join('');$('notes').innerHTML=DATA.notes.map(n=>`<div class="note">${n}</div>`).join('');render();
</script></body></html>'''
    return template.replace("__DATA__", embedded)


if __name__ == "__main__":
    main()
