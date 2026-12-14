#!/usr/bin/env python3
"""Local SQLite + Markdown (Obsidian) health data manager."""
import argparse
import datetime
import json
import os
import re
import sqlite3
import statistics
import sys
from pathlib import Path

DEFAULT_DATA_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = DEFAULT_DATA_ROOT / "数据" / "health.db"
DEFAULT_BACKUP_DIR = DEFAULT_DATA_ROOT / "_备份归档" / "数据库备份"
DEFAULT_DASHBOARD = DEFAULT_DATA_ROOT / "健康总览.md"
DEFAULT_HTML_DASHBOARD = DEFAULT_DATA_ROOT / "健康看板.html"
DEFAULT_LOGS_DIR = DEFAULT_DATA_ROOT / "每日流水"
DEFAULT_CHART_DIR = DEFAULT_DATA_ROOT / "信息记录" / "体重趋势图"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    value TEXT,
    unit TEXT,
    source TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS daily_metrics (
    date TEXT PRIMARY KEY,
    weight_kg REAL,
    weight_condition TEXT,
    waist_cm REAL,
    steps INTEGER,
    water_ml REAL,
    training_summary TEXT,
    conclusion TEXT,
    completeness TEXT,
    source TEXT,
    status TEXT DEFAULT '有效'
);

CREATE TABLE IF NOT EXISTS meals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    meal_type TEXT,
    food_name TEXT,
    portion TEXT,
    notes TEXT,
    kcal REAL,
    protein_g REAL,
    carbs_g REAL,
    fat_g REAL,
    is_plan TEXT,
    is_completed TEXT,
    issue TEXT,
    next_adjustment TEXT,
    source TEXT,
    image_path TEXT,
    meal_card TEXT,
    daily_card TEXT,
    record_id TEXT,
    status TEXT DEFAULT '有效'
);
CREATE INDEX IF NOT EXISTS idx_meals_date ON meals(date);

CREATE TABLE IF NOT EXISTS sleep_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT,
    date TEXT NOT NULL,
    sleep_type TEXT,
    duration_min REAL,
    duration_h REAL,
    score REAL,
    sleep_start TEXT,
    sleep_end TEXT,
    wake_time_user TEXT,
    daytime_feel TEXT,
    timezone TEXT,
    deep_min REAL,
    light_min REAL,
    rem_min REAL,
    awake_min REAL,
    avg_hr REAL,
    notes TEXT,
    analysis TEXT,
    source TEXT,
    screenshot TEXT,
    status TEXT DEFAULT '有效'
);
CREATE INDEX IF NOT EXISTS idx_sleep_date ON sleep_logs(date);

CREATE TABLE IF NOT EXISTS workouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    workout_type TEXT,
    summary TEXT,
    exercises_json TEXT,
    duration_min REAL,
    cardio_notes TEXT,
    est_kcal REAL,
    status TEXT DEFAULT '已完成',
    source TEXT
);
CREATE INDEX IF NOT EXISTS idx_workouts_date ON workouts(date);

CREATE TABLE IF NOT EXISTS health_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    event_type TEXT NOT NULL,
    item TEXT,
    detail TEXT,
    status TEXT DEFAULT '有效',
    source TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_date ON health_events(date);

CREATE TABLE IF NOT EXISTS legacy_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sheet_name TEXT NOT NULL,
    row_num INTEGER,
    content_json TEXT
);
"""


def now_str():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S%z")


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.executescript(SCHEMA_SQL)
    # Seamless schema migration for recovery metrics
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(daily_metrics)").fetchall()}
    for col, ctype in (("resting_hr", "REAL"), ("avg_hr", "REAL"), ("avg_stress", "REAL")):
        if col not in cols:
            conn.execute(f"ALTER TABLE daily_metrics ADD COLUMN {col} {ctype}")
    # Seamless schema migration for sugar & sodium in meals
    mcols = {r["name"] for r in conn.execute("PRAGMA table_info(meals)").fetchall()}
    for col, ctype in (("added_sugar_g", "REAL"), ("natural_sugar_g", "REAL"), ("sodium_mg", "REAL")):
        if col not in mcols:
            conn.execute(f"ALTER TABLE meals ADD COLUMN {col} {ctype}")
    return conn


def rolling_backup(db_path: Path, backup_dir: Path = DEFAULT_BACKUP_DIR, keep_recent: int = 5):
    """Online SQLite backup with retention: keep last N backups + last snapshot of each past month."""
    if not db_path.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = backup_dir / f"health_{ts}.db"
    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(dst))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    # Apply retention policy
    pat = re.compile(r"^health_(\d{8})_(\d{6})\.db$")
    files = []
    for p in sorted(backup_dir.iterdir()):
        m = pat.match(p.name)
        if m and p.is_file():
            files.append((m.group(1), m.group(2), p))
    files.sort(key=lambda x: (x[0], x[1]))

    keep = set()
    # Keep last N
    for _, _, p in files[-keep_recent:]:
        keep.add(p)
    # Keep last snapshot of each month
    by_month = {}
    for ymd, hms, p in files:
        by_month[ymd[:6]] = p
    for p in by_month.values():
        keep.add(p)

    removed = []
    for _, _, p in files:
        if p not in keep:
            p.unlink(missing_ok=True)
            removed.append(p.name)
    return {"backup_path": str(dst), "kept": len(keep), "removed": removed}


def to_float(v):
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def to_int(v):
    f = to_float(v)
    return int(round(f)) if f is not None else None


def to_date_str(v):
    if v is None:
        return None
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, datetime.date):
        return v.strftime("%Y-%m-%d")
    s = str(v).strip()
    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return None


def to_text(v):
    if v is None:
        return None
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, datetime.date):
        return v.strftime("%Y-%m-%d")
    s = str(v).strip()
    return s if s else None


def migrate_excel(db_path: Path, excel_path: Path):
    import openpyxl

    wb = openpyxl.load_workbook(str(excel_path), data_only=True)
    conn = connect(db_path)
    try:
        # Clear tables for clean idempotent migration
        for tbl in ("settings", "daily_metrics", "meals", "sleep_logs", "workouts", "health_events", "legacy_notes"):
            conn.execute(f"DELETE FROM {tbl}")

        # 1. Settings
        setting_map = {
            ("年龄", "岁"): "age_years",
            ("身高", "cm"): "height_cm",
            ("当前体重", "kg"): "current_weight_kg",
            ("目标体重", "kg"): "target_weight_kg",
            ("阶段目标", "kg"): "stage_weight_kg",
            ("时区", None): "timezone",
            ("每日能量目标下限", "kcal/天"): "kcal_target_min",
            ("每日能量目标上限", "kcal/天"): "kcal_target_max",
            ("每日蛋白目标下限", "g/天"): "protein_target_min",
            ("每日蛋白目标上限", "g/天"): "protein_target_max",
            ("生理性别", None): "sex",
        }
        ws_set = wb["设置与口径"]
        for r in ws_set.iter_rows(min_row=4, values_only=True):
            label = to_text(r[0])
            val = to_text(r[1])
            unit = to_text(r[2])
            src = to_text(r[3])
            if not label or val is None:
                continue
            key = setting_map.get((label, unit))
            if not key:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, label, value, unit, source, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (key, label, val, unit, src, now_str()),
            )
        # Add birth_date explicitly from profile
        conn.execute(
            "INSERT OR REPLACE INTO settings(key, label, value, unit, source, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("birth_date", "出生日期", "2004-03-11", None, "个人档案确认，2026-10-14", now_str()),
        )

        # 2. Daily metrics + extract workout & doxycycline/health events
        ws_d = wb["每日记录"]
        daily_count = 0
        weight_count = 0
        workout_count = 0
        event_count = 0
        for r in ws_d.iter_rows(min_row=4, values_only=True):
            d = to_date_str(r[0])
            if not d:
                continue
            wt = to_float(r[2])
            steps = to_int(r[20])
            conclusion = to_text(r[21])
            water = to_float(r[22])
            train = to_text(r[23])
            cond = to_text(r[24])
            comp = to_text(r[25])
            src = to_text(r[26])
            conn.execute(
                """INSERT OR REPLACE INTO daily_metrics
                (date, weight_kg, weight_condition, waist_cm, steps, water_ml, training_summary, conclusion, completeness, source, status)
                VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, '有效')""",
                (d, wt, cond, steps, water, train, conclusion, comp, src),
            )
            daily_count += 1
            if wt is not None:
                weight_count += 1

            # Extract workouts when training_summary exists and is not purely rest/unreported
            if train and not any(k in train for k in ("休息日，未做力量训练", "截至17:22未报告训练", "训练情况未确认")):
                status = "已完成"
                if any(k in train for k in ("未记为已完成", "未确认力量训练", "建议休息", "待确认")):
                    status = "未确认/仅记录"
                wtype = "力量训练" if any(k in train for k in ("力量", "练胸", "胸日", "练背", "背部", "练腿", "腿部", "练肩", "肩部", "健身")) else "日常活动/步行"
                conn.execute(
                    """INSERT INTO workouts(date, workout_type, summary, exercises_json, duration_min, cardio_notes, est_kcal, status, source)
                    VALUES (?, ?, ?, NULL, NULL, NULL, NULL, ?, ?)""",
                    (d, wtype, train, status, "从旧Excel每日记录迁移"),
                )
                workout_count += 1

            # Extract medication / health events from legacy Excel notes (generic keywords)
            combined_text = " ".join(x for x in (conclusion, comp) if x)
            if any(kw in combined_text for kw in ("服药", "用药", "停药", "处方")):
                parts = [seg.strip() for seg in re.split(r"[。\n；;]", combined_text) if any(kw in seg for kw in ("服药", "用药", "停药", "处方"))]
                detail = "；".join(dict.fromkeys(parts))
                conn.execute(
                    """INSERT INTO health_events(date, event_type, item, detail, status, source)
                    VALUES (?, '用药', '用药记录', ?, '有效', '从旧Excel每日记录迁移')""",
                    (d, detail),
                )
                event_count += 1

        # 3. Meals
        ws_f = wb["饮食明细"]
        meal_count = 0
        for r in ws_f.iter_rows(min_row=4, values_only=True):
            d = to_date_str(r[0])
            if not d:
                continue
            conn.execute(
                """INSERT INTO meals
                (date, meal_type, food_name, portion, notes, kcal, protein_g, carbs_g, fat_g,
                 is_plan, is_completed, issue, next_adjustment, source, image_path, meal_card, daily_card, record_id, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    d, to_text(r[1]), to_text(r[2]), to_text(r[3]), to_text(r[4]),
                    to_float(r[5]), to_float(r[6]), to_float(r[7]), to_float(r[8]),
                    to_text(r[9]), to_text(r[10]), to_text(r[11]), to_text(r[12]),
                    to_text(r[13]), to_text(r[14]), to_text(r[15]), to_text(r[16]),
                    to_text(r[17]), to_text(r[18]) or "有效",
                ),
            )
            meal_count += 1

        # 4. Sleep logs
        ws_s = wb["睡眠记录"]
        sleep_count = 0
        for r in ws_s.iter_rows(min_row=4, values_only=True):
            d = to_date_str(r[1])
            if not d:
                continue
            dur_min = to_float(r[3])
            dur_h = to_float(r[4])
            if dur_h is None and dur_min is not None:
                dur_h = round(dur_min / 60.0, 2)
            conn.execute(
                """INSERT INTO sleep_logs
                (record_id, date, sleep_type, duration_min, duration_h, score, sleep_start, sleep_end,
                 wake_time_user, daytime_feel, timezone, deep_min, light_min, rem_min, awake_min, avg_hr,
                 notes, analysis, source, screenshot, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    to_text(r[0]), d, to_text(r[2]), dur_min, dur_h, to_float(r[5]),
                    to_text(r[6]), to_text(r[7]), to_text(r[8]), to_text(r[9]), to_text(r[10]),
                    to_float(r[19]), to_float(r[21]), to_float(r[23]), to_float(r[16]), to_float(r[25]),
                    to_text(r[30]), to_text(r[31]), to_text(r[32]), to_text(r[33]), to_text(r[34]) or "有效",
                ),
            )
            sleep_count += 1

        # 5. Legacy notes (历史备注, 历史参考, 训练计划)
        legacy_count = 0
        for sname in ("历史备注", "历史参考", "训练计划"):
            if sname not in wb.sheetnames:
                continue
            ws_l = wb[sname]
            for idx, r in enumerate(ws_l.iter_rows(min_row=3, values_only=True), start=3):
                if any(x is not None for x in r):
                    payload = [to_text(x) if not isinstance(x, (int, float)) else x for x in r]
                    conn.execute(
                        "INSERT INTO legacy_notes(sheet_name, row_num, content_json) VALUES (?, ?, ?)",
                        (sname, idx, json.dumps(payload, ensure_ascii=False)),
                    )
                    legacy_count += 1

        conn.commit()

        # Verify summary
        first_w = conn.execute("SELECT date, weight_kg FROM daily_metrics WHERE weight_kg IS NOT NULL ORDER BY date ASC LIMIT 1").fetchone()
        last_w = conn.execute("SELECT date, weight_kg FROM daily_metrics WHERE weight_kg IS NOT NULL ORDER BY date DESC LIMIT 1").fetchone()
        return {
            "status": "migrated",
            "db": str(db_path),
            "daily_rows": daily_count,
            "weight_points": weight_count,
            "first_weight": dict(first_w) if first_w else None,
            "latest_weight": dict(last_w) if last_w else None,
            "change_kg": round(last_w["weight_kg"] - first_w["weight_kg"], 2) if (first_w and last_w) else None,
            "meals_rows": meal_count,
            "sleep_rows": sleep_count,
            "workouts_rows": workout_count,
            "health_events_rows": event_count,
            "legacy_notes_rows": legacy_count,
        }
    finally:
        wb.close()
        conn.close()


def effective_meals_by_day(conn, start_date=None, end_date=None):
    q = """
    SELECT date,
           ROUND(SUM(COALESCE(kcal, 0)), 1) AS total_kcal,
           ROUND(SUM(COALESCE(protein_g, 0)), 1) AS total_protein,
           CASE WHEN COUNT(added_sugar_g) > 0 THEN ROUND(SUM(COALESCE(added_sugar_g, 0)), 1) ELSE NULL END AS total_added_sugar,
           CASE WHEN COUNT(natural_sugar_g) > 0 THEN ROUND(SUM(COALESCE(natural_sugar_g, 0)), 1) ELSE NULL END AS total_natural_sugar,
           CASE WHEN COUNT(sodium_mg) > 0 THEN ROUND(SUM(COALESCE(sodium_mg, 0)), 0) ELSE NULL END AS total_sodium,
           COUNT(*) AS items
    FROM meals
    WHERE (status IS NULL OR status NOT IN ('撤销', '无效', '作废', '已作废', '未吃', '未喝'))
      AND (is_completed IS NULL OR is_completed NOT IN ('否', 'False', '未完成'))
      AND NOT (is_plan IN ('是', 'True') AND (is_completed IS NULL OR is_completed NOT IN ('是', 'True', '已完成', '已吃')))
    """
    params = []
    if start_date:
        q += " AND date >= ?"
        params.append(start_date)
    if end_date:
        q += " AND date <= ?"
        params.append(end_date)
    q += " GROUP BY date ORDER BY date"
    return {row["date"]: dict(row) for row in conn.execute(q, params).fetchall()}


def get_settings_dict(conn):
    return {row["key"]: dict(row) for row in conn.execute("SELECT * FROM settings").fetchall()}


def render_monthly_logs(conn, logs_dir: Path = DEFAULT_LOGS_DIR):
    """Render full daily text records, meals, sleep, and events into monthly Obsidian Markdown pages."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    daily_rows = conn.execute("SELECT * FROM daily_metrics ORDER BY date DESC").fetchall()
    meals_rows = conn.execute(
        "SELECT * FROM meals WHERE (status IS NULL OR status NOT IN ('撤销', '无效', '作废', '已作废')) ORDER BY date DESC, id ASC"
    ).fetchall()
    sleep_rows = conn.execute("SELECT * FROM sleep_logs WHERE status = '有效' ORDER BY date DESC, id ASC").fetchall()
    event_rows = conn.execute("SELECT * FROM health_events WHERE status = '有效' ORDER BY date DESC, id ASC").fetchall()

    meals_by_day = {}
    for m in meals_rows:
        meals_by_day.setdefault(m["date"], []).append(m)
    sleep_by_day = {}
    for s in sleep_rows:
        sleep_by_day.setdefault(s["date"], []).append(s)
    events_by_day = {}
    for e in event_rows:
        events_by_day.setdefault(e["date"], []).append(e)

    by_month = {}
    for r in daily_rows:
        ym = r["date"][:7]
        by_month.setdefault(ym, []).append(r)

    months = sorted(by_month.keys(), reverse=True)
    for ym in months:
        rows = by_month[ym]
        lines = [
            f"# 每日健康流水（{ym}）",
            "",
            f"> 自动生成自 `数据/health.db`（共 {len(rows)} 天记录，最新日期在最上方）。**本页为只读归档视图，勿手动编辑。**",
            "",
        ]
        for r in rows:
            d = r["date"]
            wt = f"{r['weight_kg']:.2f} kg" if r["weight_kg"] is not None else "未记录"
            waist = f" | 腰围：{r['waist_cm']:.1f} cm" if r["waist_cm"] is not None else ""
            day_meals = meals_by_day.get(d, [])
            eff_kcal = sum(
                (m["kcal"] or 0.0) for m in day_meals
                if (m["is_completed"] or "") not in ("否", "False", "未完成")
                and not ((m["is_plan"] or "") in ("是", "True") and (m["is_completed"] or "") not in ("是", "True", "已完成", "已吃"))
            )
            eff_prot = sum(
                (m["protein_g"] or 0.0) for m in day_meals
                if (m["is_completed"] or "") not in ("否", "False", "未完成")
                and not ((m["is_plan"] or "") in ("是", "True") and (m["is_completed"] or "") not in ("是", "True", "已完成", "已吃"))
            )
            lines.append(f"## {d}")
            lines.append("")
            lines.append(f"- **体重**：{wt}{waist}" + (f"（{r['weight_condition']}）" if r["weight_condition"] else ""))
            if day_meals:
                lines.append(f"- **已记饮食合计**：{eff_kcal:.0f} kcal / 蛋白质 {eff_prot:.1f} g（共 {len(day_meals)} 条明细）")
            if r["steps"] is not None:
                lines.append(f"- **步数**：{r['steps']}")
            if r["training_summary"]:
                lines.append(f"- **训练与活动**：{r['training_summary'].replace(chr(10), ' ')}")
            for sl in sleep_by_day.get(d, []):
                dur = f"{sl['duration_h']:.2f} h" if sl["duration_h"] is not None else "—"
                span = f"（{sl['sleep_start']} → {sl['sleep_end']}）" if sl["sleep_start"] and sl["sleep_end"] else ""
                lines.append(f"- **睡眠**：{dur}{span}")
            for ev in events_by_day.get(d, []):
                lines.append(f"- **{ev['event_type']}（{ev['item']}）**：{ev['detail']}")
            if r["conclusion"]:
                lines.append(f"- **当日小结与反馈**：{r['conclusion'].replace(chr(10), ' ')}")
            if r["completeness"]:
                lines.append(f"- **记录完整度**：{r['completeness'].replace(chr(10), ' ')}")

            if day_meals:
                lines.extend([
                    "",
                    "| 餐次 | 食物/饮品 | 份量 | 热量 (kcal) | 蛋白 (g) | 备注 |",
                    "| --- | --- | --- | --- | --- | --- |",
                ])
                for m in day_meals:
                    mt = (m["meal_type"] or "—").replace("|", "/")
                    fn = (m["food_name"] or "—").replace("|", "/").replace("\n", " ")
                    pt = (m["portion"] or "—").replace("|", "/").replace("\n", " ")
                    kc = f"{m['kcal']:.0f}" if m["kcal"] is not None else "—"
                    pr = f"{m['protein_g']:.1f}" if m["protein_g"] is not None else "—"
                    nt = (m["notes"] or "").replace("|", "/").replace("\n", " ")
                    if (m["is_completed"] or "") in ("否", "False", "未完成"):
                        nt = f"[未完成] {nt}".strip()
                    lines.append(f"| {mt} | {fn} | {pt} | {kc} | {pr} | {nt} |")
            lines.extend(["", "---", ""])

        (logs_dir / f"{ym}.md").write_text("\n".join(lines), encoding="utf-8")
    return months


def render_dashboard(db_path: Path, dashboard_path: Path = DEFAULT_DASHBOARD, chart_dir: Path = DEFAULT_CHART_DIR):
    conn = connect(db_path)
    try:
        s = get_settings_dict(conn)
        weights = conn.execute(
            "SELECT date, weight_kg, weight_condition, waist_cm FROM daily_metrics WHERE weight_kg IS NOT NULL AND status = '有效' ORDER BY date ASC"
        ).fetchall()
        first = weights[0] if weights else None
        latest = weights[-1] if weights else None
        prev = weights[-2] if len(weights) >= 2 else None

        stage_kg = to_float(s.get("stage_weight_kg", {}).get("value"))
        target_kg = to_float(s.get("target_weight_kg", {}).get("value"))
        kcal_min = s.get("kcal_target_min", {}).get("value")
        kcal_max = s.get("kcal_target_max", {}).get("value")
        prot_min = s.get("protein_target_min", {}).get("value")
        prot_max = s.get("protein_target_max", {}).get("value")

        # Latest chart
        latest_chart_rel = None
        if chart_dir.exists():
            pngs = sorted(chart_dir.glob("体重变化趋势_*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
            if pngs:
                latest_chart_rel = os.path.relpath(pngs[0], dashboard_path.parent).replace("\\", "/")

        # Recent 7-day vs prev 7-day calendar averages
        def window_avg(end_d: datetime.date, days_back_start: int, days_back_end: int):
            s_d = (end_d - datetime.timedelta(days=days_back_start)).isoformat()
            e_d = (end_d - datetime.timedelta(days=days_back_end)).isoformat()
            vals = [w["weight_kg"] for w in weights if s_d <= w["date"] <= e_d]
            return (round(statistics.mean(vals), 2), len(vals), s_d, e_d) if vals else (None, 0, s_d, e_d)

        latest_date = datetime.date.fromisoformat(latest["date"]) if latest else datetime.date.today()
        avg7, n7, s7, e7 = window_avg(latest_date, 6, 0)
        avg7_prev, n7_prev, s7p, e7p = window_avg(latest_date, 13, 7)

        meals_map = effective_meals_by_day(conn)
        sleep_map = {
            r["date"]: r["duration_h"]
            for r in conn.execute("SELECT date, duration_h FROM sleep_logs WHERE status = '有效'").fetchall()
        }
        recent_days = conn.execute(
            "SELECT * FROM daily_metrics ORDER BY date DESC LIMIT 14"
        ).fetchall()
        recent_events = conn.execute(
            "SELECT * FROM health_events WHERE status = '有效' ORDER BY date DESC, id DESC LIMIT 10"
        ).fetchall()

        lines = [
            "# 健康管理总览",
            "",
            f"> 自动生成自本地数据库 `数据/health.db`（更新时间：{now_str()}）。**本页为只读看板，勿手动修改数据。**",
            "",
            "## 核心指标与目标进度",
            "",
            "| 指标 | 当前数值 | 说明 |",
            "| --- | --- | --- |",
        ]
        if latest and first:
            net_chg = round(latest["weight_kg"] - first["weight_kg"], 2)
            diff_prev = round(latest["weight_kg"] - prev["weight_kg"], 2) if prev else None
            lines.append(f"| **最新体重** | **{latest['weight_kg']:.2f} kg** | {latest['date']}（较前次 {diff_prev:+.2f} kg） |" if diff_prev is not None else f"| **最新体重** | **{latest['weight_kg']:.2f} kg** | {latest['date']} |")
            lines.append(f"| **累计变化** | **{net_chg:+.2f} kg** | {first['date']} ({first['weight_kg']:.2f} kg) → {latest['date']}，共 {len(weights)} 次有效记录 |")
        if stage_kg is not None and latest:
            gap_stage = round(latest["weight_kg"] - stage_kg, 2)
            stage_txt = f"已达到此体重里程碑（低于阶段目标 {abs(gap_stage):.2f} kg）" if gap_stage <= 0 else f"还差 {gap_stage:.2f} kg"
            lines.append(f"| **阶段目标** | {stage_kg:.2f} kg | {stage_txt} |")
        if target_kg is not None and latest:
            gap_target = round(latest["weight_kg"] - target_kg, 2)
            target_txt = "已达到此体重里程碑" if gap_target <= 0 else f"还差 {gap_target:.2f} kg"
            lines.append(f"| **最终目标** | {target_kg:.2f} kg | {target_txt} |")
        if avg7 is not None:
            w_cmp = f"，较前 7 日均重（{avg7_prev:.2f} kg，{n7_prev}/7 天）变化 **{avg7 - avg7_prev:+.2f} kg**" if avg7_prev is not None else ""
            lines.append(f"| **近 7 日均重** | {avg7:.2f} kg | {s7} 至 {e7}（覆盖 {n7}/7 天）{w_cmp} |")
        if kcal_min:
            kcal_disp = f"{kcal_min} kcal/天" if kcal_min == kcal_max else f"{kcal_min}–{kcal_max} kcal/天"
            lines.append(f"| **每日热量目标** | {kcal_disp} | 来源：`settings`（唯一数值源） |")
        if prot_min:
            prot_disp = f"{prot_min}–{prot_max} g/天" if prot_max and prot_max != prot_min else f"{prot_min} g/天"
            lines.append(f"| **每日蛋白目标** | {prot_disp} | 来源：`settings`（唯一数值源） |")

        lines.append("")
        if latest_chart_rel:
            lines.extend([
                "## 最新体重趋势图",
                "",
                f"![最新体重趋势图]({latest_chart_rel})",
                "",
            ])

        lines.extend([
            "## 最近 14 天记录流水",
            "",
            "| 日期 | 体重 (kg) | 腰围 (cm) | 已记热量 (kcal) | 已记蛋白 (g) | 睡眠 (h) | 训练摘要 |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ])
        for row in recent_days:
            d = row["date"]
            wt = f"{row['weight_kg']:.2f}" if row["weight_kg"] is not None else "—"
            waist = f"{row['waist_cm']:.1f}" if row["waist_cm"] is not None else "—"
            m = meals_map.get(d)
            kcal = f"{m['total_kcal']:.0f}" if m else "—"
            prot = f"{m['total_protein']:.1f}" if m else "—"
            sl = f"{sleep_map[d]:.2f}" if d in sleep_map and sleep_map[d] is not None else "—"
            tr = (row["training_summary"] or "—").replace("|", "/").replace("\n", " ")
            if len(tr) > 36:
                tr = tr[:36] + "…"
            lines.append(f"| {d} | {wt} | {waist} | {kcal} | {prot} | {sl} | {tr} |")

        if recent_events:
            lines.extend([
                "",
                "## 最近用药与健康事件",
                "",
                "| 日期 | 类型 | 项目 | 详情 |",
                "| --- | --- | --- | --- |",
            ])
            for ev in recent_events:
                det = (ev["detail"] or "").replace("|", "/").replace("\n", " ")
                lines.append(f"| {ev['date']} | {ev['event_type']} | {ev['item'] or ''} | {det} |")

        months = render_monthly_logs(conn)
        month_links = " · ".join(f"[[每日流水/{ym}|{ym}]]" for ym in months)
        lines.extend([
            "",
            "## 完整每日文字与饮食流水（按月归档）",
            "",
            month_links,
            "",
            "## 知识库导航",
            "",
            "- [[个人档案]]",
            "- [[训练计划]]",
            "- [[健康事件与用药记录]]",
            "- 阶段复盘见 `复盘报告/` 目录",
            "",
        ])

        dashboard_path.write_text("\n".join(lines), encoding="utf-8")
        html_res = render_html_dashboard(db_path, DEFAULT_HTML_DASHBOARD)
        return {"status": "rendered", "path": str(dashboard_path), "html_path": html_res["path"], "monthly_logs": months}
    finally:
        conn.close()


def render_html_dashboard(db_path: Path, html_path: Path = DEFAULT_HTML_DASHBOARD):
    """Generate a self-contained, offline interactive HTML dashboard from health.db."""
    conn = connect(db_path)
    try:
        s = get_settings_dict(conn)
        meals_map = effective_meals_by_day(conn)
        sleep_map = {}
        for r in conn.execute("SELECT date, duration_h, score, sleep_start, sleep_end FROM sleep_logs WHERE status = '有效'").fetchall():
            sleep_map[r["date"]] = {
                "h": r["duration_h"],
                "score": r["score"],
                "span": f"{r['sleep_start']} → {r['sleep_end']}" if r["sleep_start"] and r["sleep_end"] else "",
            }
        meals_detail_map = {}
        for r in conn.execute(
            "SELECT date, meal_type, food_name, portion, kcal, protein_g, added_sugar_g, natural_sugar_g, sodium_mg, notes, is_completed FROM meals "
            "WHERE (status IS NULL OR status NOT IN ('撤销', '无效', '作废', '已作废')) ORDER BY date ASC, id ASC"
        ).fetchall():
            meals_detail_map.setdefault(r["date"], []).append({
                "type": r["meal_type"] or "—",
                "food": r["food_name"] or "—",
                "portion": r["portion"] or "—",
                "kcal": r["kcal"],
                "prot": r["protein_g"],
                "added_sugar": r["added_sugar_g"],
                "natural_sugar": r["natural_sugar_g"],
                "sodium": r["sodium_mg"],
                "notes": r["notes"] or "",
                "done": (r["is_completed"] or "") not in ("否", "False", "未完成"),
            })
        workouts_map = {}
        for r in conn.execute("SELECT date, workout_type, summary, status FROM workouts").fetchall():
            if r["workout_type"] == "力量训练" and r["status"] == "已完成":
                workouts_map[r["date"]] = r["summary"] or "力量训练"
        events_map = {}
        for r in conn.execute("SELECT date, event_type, item, detail FROM health_events WHERE status = '有效'").fetchall():
            events_map.setdefault(r["date"], []).append(f"{r['item']}: {r['detail']}")

        rows = conn.execute("SELECT * FROM daily_metrics ORDER BY date ASC").fetchall()
        records = []
        for r in rows:
            d = r["date"]
            m = meals_map.get(d)
            sl = sleep_map.get(d)
            records.append({
                "date": d,
                "weight": r["weight_kg"],
                "waist": r["waist_cm"],
                "kcal": m["total_kcal"] if m else None,
                "protein": m["total_protein"] if m else None,
                "added_sugar": m["total_added_sugar"] if m else None,
                "natural_sugar": m["total_natural_sugar"] if m else None,
                "sodium": m["total_sodium"] if m else None,
                "meal_items": m["items"] if m else 0,
                "meals": meals_detail_map.get(d, []),
                "sleep_h": sl["h"] if sl else None,
                "sleep_score": sl["score"] if sl else None,
                "sleep_span": sl["span"] if sl else "",
                "steps": r["steps"],
                "rhr": r["resting_hr"],
                "avg_hr": r["avg_hr"],
                "stress": r["avg_stress"],
                "strength": d in workouts_map,
                "training": r["training_summary"] or "",
                "conclusion": r["conclusion"] or "",
                "condition": r["weight_condition"] or "",
                "completeness": r["completeness"] or "",
                "events": " | ".join(events_map.get(d, [])),
            })

        # Compute 7-day calendar rolling weight average for each weight point
        wt_by_date = {x["date"]: x["weight"] for x in records if x["weight"] is not None}
        for rec in records:
            if rec["weight"] is None:
                rec["ma7"] = None
                continue
            dt = datetime.date.fromisoformat(rec["date"])
            win = []
            for k in range(7):
                dk = (dt - datetime.timedelta(days=k)).isoformat()
                if dk in wt_by_date:
                    win.append(wt_by_date[dk])
            rec["ma7"] = round(sum(win) / len(win), 2) if len(win) >= 2 else None

        payload = {
            "generated_at": now_str(),
            "settings": {
                "stage_kg": to_float(s.get("stage_weight_kg", {}).get("value")),
                "target_kg": to_float(s.get("target_weight_kg", {}).get("value")),
                "kcal_target": to_float(s.get("kcal_target_min", {}).get("value")),
                "protein_min": to_float(s.get("protein_target_min", {}).get("value")),
                "protein_max": to_float(s.get("protein_target_max", {}).get("value")),
                "height_cm": to_float(s.get("height_cm", {}).get("value")),
            },
            "records": records,
        }
        data_json = json.dumps(payload, ensure_ascii=False)
        html_text = HTML_DASHBOARD_TEMPLATE.replace("__DATA_JSON__", data_json)
        html_path.write_text(html_text, encoding="utf-8")
        return {"status": "rendered_html", "path": str(html_path), "records": len(records)}
    finally:
        conn.close()


HTML_DASHBOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>个人健康数据看板 · SQLite 本地离线版</title>
<style>
  :root {
    --bg: #f6f8fa; --card: #ffffff; --ink: #1d2734; --muted: #667382;
    --line: #e4e9ef; --down: #007b83; --up: #c56a38; --gold: #9c741a;
    --accent: #2563eb; --ma: #6366f1; --pill-bg: #eef2f6; --shadow: 0 2px 10px rgba(29,39,52,.05);
  }
  [data-theme="dark"] {
    --bg: #0f141a; --card: #171e26; --ink: #e8edf2; --muted: #8b98a6;
    --line: #27313d; --down: #2dd4bf; --up: #fb923c; --gold: #eab308;
    --accent: #60a5fa; --ma: #a5b4fc; --pill-bg: #222c37; --shadow: 0 2px 12px rgba(0,0,0,.35);
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
         background: var(--bg); color: var(--ink); line-height: 1.5; }
  .wrap { max-width: 1280px; margin: 0 auto; padding: 24px 20px 48px; }
  .topbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; }
  .title h1 { margin: 0; font-size: 22px; font-weight: 700; letter-spacing: -0.2px; }
  .title .sub { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .seg { display: inline-flex; background: var(--pill-bg); padding: 3px; border-radius: 10px; gap: 2px; }
  .seg button, .btn {
    border: none; background: transparent; color: var(--muted); padding: 6px 12px;
    border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer; transition: .15s;
  }
  .seg button.active { background: var(--card); color: var(--ink); box-shadow: 0 1px 4px rgba(0,0,0,.08); }
  .btn { background: var(--card); color: var(--ink); border: 1px solid var(--line); }
  .btn:hover { border-color: var(--accent); }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; margin-bottom: 18px; }
  .kpi { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 16px 18px; box-shadow: var(--shadow); }
  .kpi .label { font-size: 12px; color: var(--muted); font-weight: 600; }
  .kpi .val { font-size: 26px; font-weight: 700; margin: 4px 0; letter-spacing: -0.5px; }
  .kpi .meta { font-size: 12px; color: var(--muted); }
  .down { color: var(--down); } .up { color: var(--up); } .gold { color: var(--gold); }
  .card { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 18px 20px; margin-bottom: 18px; box-shadow: var(--shadow); position: relative; }
  .card-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 10px; }
  .card-head h2 { margin: 0; font-size: 16px; font-weight: 700; }
  .legend { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; color: var(--muted); align-items: center; }
  .legend-item { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; user-select: none; }
  .dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
  .line-sw { width: 16px; height: 3px; border-radius: 2px; display: inline-block; }
  .chart-box { width: 100%; overflow: hidden; position: relative; }
  svg { display: block; width: 100%; height: auto; }
  .tooltip {
    position: fixed; pointer-events: none; z-index: 99; display: none;
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
    padding: 12px 14px; box-shadow: 0 10px 28px rgba(0,0,0,.16); max-width: 320px; font-size: 12.5px;
  }
  .tooltip .t-date { font-weight: 700; font-size: 13.5px; margin-bottom: 6px; border-bottom: 1px solid var(--line); padding-bottom: 4px; }
  .tooltip .t-row { display: flex; justify-content: space-between; gap: 14px; margin: 3px 0; }
  .tooltip .t-note { margin-top: 6px; padding-top: 6px; border-top: 1px dashed var(--line); color: var(--muted); font-size: 11.5px; }
  .progress { height: 6px; background: var(--pill-bg); border-radius: 99px; overflow: hidden; margin-top: 8px; }
  .progress > div { height: 100%; background: var(--down); border-radius: 99px; }
  .detail-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 14px; }
  .detail-title-wrap { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
  .detail-title-wrap h2 { margin: 0; font-size: 16px; font-weight: 700; }
  .count-pill { font-size: 11.5px; font-weight: 600; color: var(--muted); background: var(--pill-bg); padding: 2px 8px; border-radius: 99px; }
  .detail-hint { font-size: 12px; color: var(--muted); }
  .detail-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .search-box { position: relative; display: inline-flex; align-items: center; }
  .search-box svg { position: absolute; left: 10px; width: 14px; height: 14px; color: var(--muted); pointer-events: none; }
  .search-box input {
    background: var(--bg); color: var(--ink); border: 1px solid var(--line); border-radius: 9px;
    padding: 6px 28px 6px 30px; font-size: 12.5px; width: 220px; max-width: 100%; outline: none; transition: border-color .15s, box-shadow .15s;
  }
  .search-box input:focus { border-color: var(--accent); box-shadow: 0 0 0 3px rgba(37,99,235,.10); }
  .search-clear {
    position: absolute; right: 6px; border: none; background: transparent; color: var(--muted);
    cursor: pointer; font-size: 14px; line-height: 1; padding: 2px 4px; border-radius: 4px; display: none;
  }
  .search-clear.show { display: inline-block; }
  .search-clear:hover { color: var(--ink); background: var(--pill-bg); }
  .tbl-wrap { width: 100%; overflow-x: auto; border: 1px solid var(--line); border-radius: 12px; }
  table.detail-tbl { width: 100%; border-collapse: collapse; font-size: 13px; table-layout: auto; }
  table.detail-tbl th {
    font-size: 11.5px; color: var(--muted); font-weight: 600; background: var(--bg);
    padding: 10px 12px; border-bottom: 1px solid var(--line); text-align: left; white-space: nowrap;
  }
  table.detail-tbl th.num, table.detail-tbl td.num { text-align: right; font-variant-numeric: tabular-nums; }
  table.detail-tbl td { padding: 11px 12px; border-bottom: 1px solid var(--line); vertical-align: middle; }
  table.detail-tbl tbody tr:last-child td { border-bottom: none; }
  tr.day-row { cursor: pointer; transition: background .12s; }
  tr.day-row:hover { background: rgba(99,102,241,.04); }
  [data-theme="dark"] tr.day-row:hover { background: rgba(255,255,255,.03); }
  tr.day-row.open { background: rgba(0,123,131,.05); }
  .date-cell { white-space: nowrap; }
  .date-main { font-weight: 700; font-variant-numeric: tabular-nums; color: var(--ink); }
  .date-wd { font-size: 11px; color: var(--muted); margin-left: 5px; font-weight: 500; }
  .wt-cell { white-space: nowrap; }
  .wt-main { font-weight: 700; font-size: 13.5px; color: var(--ink); }
  .wt-delta { font-size: 11px; font-weight: 600; margin-left: 5px; }
  .wt-sub { font-size: 11px; color: var(--muted); margin-top: 2px; }
  .metric-cell { white-space: nowrap; min-width: 88px; }
  .metric-val { font-weight: 600; color: var(--ink); }
  .metric-unit { font-size: 11px; color: var(--muted); margin-left: 2px; font-weight: 500; }
  .mini-bar { height: 4px; width: 64px; margin-left: auto; margin-top: 4px; background: var(--pill-bg); border-radius: 99px; overflow: hidden; }
  .mini-bar > i { display: block; height: 100%; border-radius: 99px; }
  .empty-val { color: var(--muted); opacity: .55; }
  .event-cell { max-width: 360px; }
  .event-line { display: flex; align-items: center; gap: 7px; min-width: 0; }
  .event-txt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); font-size: 12.5px; }
  .event-txt.strong { color: var(--ink); }
  .act-cell { white-space: nowrap; text-align: right; width: 68px; }
  .row-toggle {
    display: inline-flex; align-items: center; gap: 3px; font-size: 11.5px; font-weight: 600;
    color: var(--muted); background: var(--pill-bg); padding: 3px 8px; border-radius: 7px; transition: .15s;
  }
  tr.day-row:hover .row-toggle { color: var(--ink); }
  tr.day-row.open .row-toggle { background: rgba(0,123,131,.14); color: var(--down); }
  .row-toggle .chev { display: inline-block; font-size: 10px; transition: transform .16s; }
  tr.day-row.open .row-toggle .chev { transform: rotate(180deg); }
  tr.detail-row { display: none; background: var(--bg); }
  tr.detail-row.open { display: table-row; }
  tr.detail-row > td { padding: 0; border-bottom: 1px solid var(--line); }
  .detail-panel { padding: 16px 18px; border-left: 3px solid var(--down); }
  .detail-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 10px; margin-bottom: 14px; }
  .detail-box { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; font-size: 12.5px; }
  .detail-box .d-k { font-size: 11px; font-weight: 700; color: var(--muted); margin-bottom: 4px; letter-spacing: .2px; }
  .detail-box .d-v { color: var(--ink); line-height: 1.55; }
  .meal-sec-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 12px; color: var(--muted); font-weight: 600; }
  .meal-subtbl { width: 100%; border-collapse: collapse; font-size: 12.5px; background: var(--card); border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
  .meal-subtbl th { position: static; background: var(--pill-bg); padding: 7px 10px; font-size: 11.5px; color: var(--muted); font-weight: 600; text-align: left; border-bottom: 1px solid var(--line); }
  .meal-subtbl th.num, .meal-subtbl td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .meal-subtbl td { padding: 7px 10px; border-bottom: 1px solid var(--line); vertical-align: middle; }
  .meal-subtbl tbody tr:last-child td { border-bottom: none; }
  .meal-subtbl tfoot td { background: var(--bg); font-weight: 700; border-top: 1px solid var(--line); padding: 7px 10px; }
  .badge { display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 6px; font-size: 11px; font-weight: 600; white-space: nowrap; flex-shrink: 0; background: var(--pill-bg); color: var(--muted); }
  .badge.str { background: rgba(0,123,131,.14); color: var(--down); }
  .badge.cardio { background: rgba(37,99,235,.12); color: var(--accent); }
  .badge.rest { background: var(--pill-bg); color: var(--muted); }
  .badge.pending { background: rgba(156,116,26,.13); color: var(--gold); }
  .tbl-footer { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-top: 12px; font-size: 12px; color: var(--muted); }
  .tbl-footer-acts { display: flex; gap: 8px; align-items: center; }
  .empty-state { text-align: center; padding: 36px 16px; color: var(--muted); font-size: 13px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div class="title">
      <h1>个人健康交互看板</h1>
      <div class="sub" id="subtitle"></div>
    </div>
    <div class="controls">
      <div class="seg" id="rangeSeg">
        <button data-days="14">近14天</button>
        <button data-days="30">近30天</button>
        <button data-days="60" class="active">近60天</button>
        <button data-days="0">全部历史</button>
      </div>
      <div class="seg" id="axisSeg">
        <button data-axis="observations" class="active">仅记录日期</button>
        <button data-axis="calendar">真实日历</button>
      </div>
      <button class="btn" id="themeBtn">切换暗色</button>
    </div>
  </div>

  <div class="kpis" id="kpiGrid"></div>

  <div class="card">
    <div class="card-head">
      <h2>体重趋势与 7 日均重</h2>
      <div class="legend">
        <span class="legend-item"><span class="line-sw" style="background:var(--down)"></span>较前次下降</span>
        <span class="legend-item"><span class="line-sw" style="background:var(--up)"></span>较前次上升</span>
        <span class="legend-item" id="toggleMa"><span class="line-sw" style="background:var(--ma)"></span>7日均重（点击开关）</span>
        <span class="legend-item"><span class="dot" style="background:var(--down)"></span>力量训练日</span>
      </div>
    </div>
    <div class="chart-box" id="weightChart"></div>
  </div>

  <div class="card">
    <div class="card-head">
      <h2 id="nutTitle">每日热量摄入 vs 目标线</h2>
      <div class="seg" id="nutSeg">
        <button data-metric="kcal" class="active">热量 (kcal)</button>
        <button data-metric="protein">蛋白质 (g)</button>
        <button data-metric="added_sugar">添加糖 (g)</button>
        <button data-metric="sodium">钠 (mg)</button>
      </div>
    </div>
    <div class="chart-box" id="nutChart"></div>
  </div>

  <div class="card">
    <div class="card-head">
      <h2 id="recTitle">恢复与活动：每日睡眠时长 (h)</h2>
      <div class="seg" id="recSeg">
        <button data-metric="sleep" class="active">睡眠 (h)</button>
        <button data-metric="rhr">静息心率 (bpm)</button>
        <button data-metric="stress">压力均值</button>
        <button data-metric="steps">步数</button>
      </div>
    </div>
    <div class="chart-box" id="recChart"></div>
  </div>

  <div class="card">
    <div class="detail-head">
      <div class="detail-title-wrap">
        <h2>区间内每日明细</h2>
        <span class="count-pill" id="detailCount">0 天</span>
        <span class="detail-hint">点击任意一天查看饮食流水与小结</span>
      </div>
      <div class="detail-toolbar">
        <div class="seg" id="trainSeg">
          <button data-train="all" class="active">全部</button>
          <button data-train="str">力量</button>
          <button data-train="cardio">有氧/步行</button>
          <button data-train="pending">待补充</button>
        </div>
        <div class="search-box">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
          <input type="text" id="searchInput" placeholder="搜索食物、训练、日期或备注...">
          <button type="button" class="search-clear" id="searchClear" title="清空搜索">×</button>
        </div>
      </div>
    </div>
    <div class="tbl-wrap">
      <table class="detail-tbl">
        <thead id="detailHead"></thead>
        <tbody id="detailBody"></tbody>
      </table>
    </div>
    <div class="tbl-footer" id="detailFooter"></div>
  </div>
</div>
<div class="tooltip" id="tooltip"></div>

<script>
const DATA = __DATA_JSON__;
const S = DATA.settings;
const ALL = DATA.records;
const WT_ALL = ALL.filter(r => r.weight !== null);

let state = { days: 60, axis: 'observations', showMa: true, nutMetric: 'kcal', recMetric: 'sleep', query: '', trainFilter: 'all', pageSize: 10, openDates: new Set() };

const parseDate = s => new Date(s + 'T00:00:00');
const fmt = (v, d=2) => v == null ? '—' : Number(v).toFixed(d);

function initKPIs() {
  document.getElementById('subtitle').textContent =
    `数据源：本地 SQLite (health.db) · 共 ${WT_ALL.length} 次有效称重 · 更新于 ${DATA.generated_at}`;
  if (!WT_ALL.length) return;
  const first = WT_ALL[0], last = WT_ALL[WT_ALL.length - 1], prev = WT_ALL[WT_ALL.length - 2];
  const net = last.weight - first.weight;
  const diffPrev = prev ? last.weight - prev.weight : 0;
  const targetGap = S.target_kg != null ? last.weight - S.target_kg : null;
  const pct = (S.target_kg != null && first.weight > S.target_kg)
    ? Math.min(100, Math.max(0, (first.weight - last.weight) / (first.weight - S.target_kg) * 100)) : 0;

  // 7d vs prev 7d
  const lastDt = parseDate(last.date);
  const w7 = WT_ALL.filter(r => (lastDt - parseDate(r.date))/86400000 <= 6).map(r => r.weight);
  const w7p = WT_ALL.filter(r => { const dd=(lastDt-parseDate(r.date))/86400000; return dd>=7 && dd<=13; }).map(r => r.weight);
  const avg = a => a.length ? a.reduce((x,y)=>x+y,0)/a.length : null;
  const a7 = avg(w7), a7p = avg(w7p);

  // Recent 14d nutrition (exclude partial < 800 kcal)
  const nut14 = ALL.filter(r => (lastDt - parseDate(r.date))/86400000 <= 13 && r.kcal != null && r.kcal >= 800);
  const avgK = avg(nut14.map(r => r.kcal)), avgP = avg(nut14.map(r => r.protein));

  document.getElementById('kpiGrid').innerHTML = `
    <div class="kpi">
      <div class="label">最新体重 (${last.date})</div>
      <div class="val">${fmt(last.weight)} kg</div>
      <div class="meta">较前次 <b class="${diffPrev<=0?'down':'up'}">${diffPrev>=0?'+':''}${fmt(diffPrev)} kg</b> · 累计 <b class="${net<=0?'down':'up'}">${net>=0?'+':''}${fmt(net)} kg</b></div>
    </div>
    <div class="kpi">
      <div class="label">最终目标进度 (${fmt(S.target_kg)} kg)</div>
      <div class="val">${targetGap != null && targetGap <= 0 ? '已达标' : '还差 ' + fmt(targetGap) + ' kg'}</div>
      <div class="meta">阶段目标 ${fmt(S.stage_kg)} kg ${S.stage_kg != null && last.weight <= S.stage_kg ? '✅ 已达成' : ''}</div>
      <div class="progress"><div style="width:${pct.toFixed(1)}%"></div></div>
    </div>
    <div class="kpi">
      <div class="label">近 7 日均重 (${w7.length}/7天)</div>
      <div class="val">${fmt(a7)} kg</div>
      <div class="meta">${a7p != null ? `较前7日 (${fmt(a7p)}) <b class="${a7-a7p<=0?'down':'up'}">${a7-a7p>=0?'+':''}${fmt(a7-a7p)} kg/周</b>` : '暂无前周对比'}</div>
    </div>
    <div class="kpi">
      <div class="label">近 14 天完整饮食均值 (${nut14.length}天)</div>
      <div class="val">${avgK ? Math.round(avgK) : '—'} <span style="font-size:14px;font-weight:600;color:var(--muted)">kcal</span></div>
      <div class="meta">蛋白均 <b>${fmt(avgP, 1)} g</b> · 目标 ${S.kcal_target || '—'} kcal / ${S.protein_min || '—'}–${S.protein_max || '—'} g</div>
    </div>`;
}

function getFiltered() {
  if (!ALL.length) return [];
  if (state.days === 0) return ALL;
  const lastDt = parseDate(ALL[ALL.length - 1].date);
  return ALL.filter(r => (lastDt - parseDate(r.date)) / 86400000 <= state.days - 1);
}

const tip = document.getElementById('tooltip');
function showTip(e, rec) {
  const rows = [
    `<div class="t-row"><span>实测体重</span><b>${rec.weight != null ? fmt(rec.weight)+' kg' : '未记录'}</b></div>`,
    rec.ma7 != null ? `<div class="t-row"><span>7日均重</span><b>${fmt(rec.ma7)} kg</b></div>` : '',
    rec.waist != null ? `<div class="t-row"><span>腰围</span><b>${fmt(rec.waist,1)} cm</b></div>` : '',
    `<div class="t-row"><span>已记热量 / 蛋白</span><b>${rec.kcal != null ? Math.round(rec.kcal)+' kcal / '+fmt(rec.protein,1)+' g' : '未记录'}</b></div>`,
    (rec.added_sugar != null || rec.natural_sugar != null) ? `<div class="t-row"><span>添加糖 / 天然糖</span><b>${rec.added_sugar != null ? fmt(rec.added_sugar,1)+' g' : '—'} / ${rec.natural_sugar != null ? fmt(rec.natural_sugar,1)+' g' : '—'}</b></div>` : '',
    rec.sodium != null ? `<div class="t-row"><span>已记钠摄入</span><b>${Math.round(rec.sodium)} mg</b></div>` : '',
    rec.sleep_h != null ? `<div class="t-row"><span>睡眠时长</span><b>${fmt(rec.sleep_h)} h${rec.sleep_score != null ? '（'+Math.round(rec.sleep_score)+'分）' : ''}</b></div>` : '',
    rec.rhr != null ? `<div class="t-row"><span>静息 / 日均心率</span><b>${Math.round(rec.rhr)} / ${rec.avg_hr != null ? Math.round(rec.avg_hr) : '—'} bpm</b></div>` : '',
    rec.stress != null ? `<div class="t-row"><span>压力均值</span><b>${Math.round(rec.stress)}</b></div>` : '',
    rec.steps != null ? `<div class="t-row"><span>每日步数</span><b>${rec.steps.toLocaleString()} 步</b></div>` : '',
  ].filter(Boolean).join('');
  const notes = [
    rec.training ? `训练：${rec.training.slice(0, 75)}` : '',
    rec.events ? `事件：${rec.events.slice(0, 75)}` : '',
  ].filter(Boolean).join('<br>');
  tip.innerHTML = `<div class="t-date">${rec.date} ${rec.strength ? '<span class="badge str">力量训练</span>' : ''}</div>${rows}${notes ? `<div class="t-note">${notes}</div>` : ''}`;
  tip.style.display = 'block';
  const x = Math.min(window.innerWidth - 340, e.clientX + 16);
  const y = Math.min(window.innerHeight - 220, e.clientY + 14);
  tip.style.left = Math.max(10, x) + 'px';
  tip.style.top = Math.max(10, y) + 'px';
}
function hideTip() { tip.style.display = 'none'; }

function renderWeightChart(rows) {
  const box = document.getElementById('weightChart');
  const pts = rows.filter(r => r.weight !== null);
  if (!pts.length) { box.innerHTML = '<p style="color:var(--muted)">当前区间无体重记录</p>'; return; }
  const W = 1160, H = 370, pad = { l: 56, r: 28, t: 24, b: 48 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;

  const ws = pts.map(p => p.weight);
  const showStage = S.stage_kg != null && Math.abs(S.stage_kg - ws[ws.length-1]) <= Math.max(5, (Math.max(...ws)-Math.min(...ws))*1.4);
  const yAll = ws.concat(showStage ? [S.stage_kg] : []);
  const minY = Math.min(...yAll) - 0.5, maxY = Math.max(...yAll) + 0.6;
  const yPos = v => pad.t + ih * (1 - (v - minY) / (maxY - minY));

  const t0 = parseDate(pts[0].date).getTime(), t1 = parseDate(pts[pts.length-1].date).getTime();
  const xPos = (p, i) => {
    if (pts.length === 1) return pad.l + iw / 2;
    if (state.axis === 'observations') return pad.l + iw * (i / (pts.length - 1));
    return pad.l + iw * ((parseDate(p.date).getTime() - t0) / Math.max(1, t1 - t0));
  };

  let svg = `<svg viewBox="0 0 ${W} ${H}">`;
  // Y grid
  for (let k = 0; k <= 5; k++) {
    const val = minY + (maxY - minY) * (k / 5);
    const y = yPos(val);
    svg += `<line x1="${pad.l}" y1="${y}" x2="${W-pad.r}" y2="${y}" stroke="var(--line)" stroke-width="1"/>`;
    svg += `<text x="${pad.l-10}" y="${y+4}" text-anchor="end" font-size="11.5" fill="var(--muted)">${val.toFixed(1)}</text>`;
  }
  // Stage goal line
  if (showStage) {
    const sy = yPos(S.stage_kg);
    svg += `<line x1="${pad.l}" y1="${sy}" x2="${W-pad.r}" y2="${sy}" stroke="var(--gold)" stroke-width="1.5" stroke-dasharray="6,4"/>`;
    svg += `<text x="${pad.l+8}" y="${sy-6}" font-size="11.5" font-weight="600" fill="var(--gold)">阶段目标 ${fmt(S.stage_kg)} kg</text>`;
  }
  // Segments
  for (let i = 1; i < pts.length; i++) {
    const c = pts[i].weight <= pts[i-1].weight ? 'var(--down)' : 'var(--up)';
    svg += `<line x1="${xPos(pts[i-1],i-1)}" y1="${yPos(pts[i-1].weight)}" x2="${xPos(pts[i],i)}" y2="${yPos(pts[i].weight)}" stroke="${c}" stroke-width="2.8" stroke-linecap="round"/>`;
  }
  // 7-day MA line
  if (state.showMa) {
    const maPts = pts.map((p, i) => p.ma7 != null ? `${xPos(p,i)},${yPos(p.ma7)}` : null).filter(Boolean);
    if (maPts.length >= 2) {
      svg += `<polyline points="${maPts.join(' ')}" fill="none" stroke="var(--ma)" stroke-width="2" stroke-dasharray="5,4" opacity="0.85"/>`;
    }
  }
  // X labels (smart thinning)
  const step = Math.max(1, Math.ceil(pts.length / 12));
  pts.forEach((p, i) => {
    const x = xPos(p, i), y = yPos(p.weight);
    const c = i === 0 ? 'var(--ink)' : (p.weight <= pts[i-1].weight ? 'var(--down)' : 'var(--up)');
    if (i % step === 0 || i === pts.length - 1) {
      svg += `<text x="${x}" y="${H-16}" text-anchor="middle" font-size="11" fill="var(--muted)">${p.date.slice(5)}</text>`;
    }
    if (p.strength) {
      svg += `<circle cx="${x}" cy="${H-34}" r="3.2" fill="var(--down)" opacity="0.8"/>`;
    }
    const isLast = i === pts.length - 1;
    svg += `<circle cx="${x}" cy="${y}" r="${isLast?6:3.8}" fill="${isLast?'var(--ink)':c}" stroke="var(--card)" stroke-width="${isLast?2:1.2}"/>`;
    if (pts.length <= 24 || isLast || i === 0 || p.weight === Math.min(...ws) || p.weight === Math.max(...ws)) {
      svg += `<text x="${x}" y="${y - (isLast?12:9)}" text-anchor="middle" font-size="${isLast?12.5:10.5}" font-weight="700" fill="var(--ink)">${fmt(p.weight)}</text>`;
    }
    svg += `<rect x="${x-12}" y="${pad.t}" width="24" height="${ih}" fill="transparent" class="hover-pt" data-idx="${i}" style="cursor:pointer"/>`;
  });
  svg += `</svg>`;
  box.innerHTML = svg;
  box.querySelectorAll('.hover-pt').forEach(el => {
    const rec = pts[Number(el.dataset.idx)];
    el.addEventListener('mousemove', e => showTip(e, rec));
    el.addEventListener('mouseleave', hideTip);
  });
}

function renderNutChart(rows) {
  const box = document.getElementById('nutChart');
  const m = state.nutMetric;
  const titles = {
    kcal: '每日热量摄入 vs 目标线',
    protein: '每日蛋白质摄入 vs 目标区间',
    added_sugar: '每日添加糖摄入 (g) vs 25 g 提醒线',
    sodium: '每日钠摄入 (mg) vs 2000 mg 提醒线',
  };
  document.getElementById('nutTitle').textContent = titles[m] || titles.kcal;
  const getter = r => m === 'kcal' ? r.kcal : (m === 'protein' ? r.protein : (m === 'added_sugar' ? r.added_sugar : r.sodium));
  const pts = rows.filter(r => getter(r) != null);
  if (!pts.length) { box.innerHTML = '<p style="color:var(--muted)">当前区间无该项营养记录（糖/钠结构化记录自 2026-11-30 开始）</p>'; return; }
  const W = 1160, H = 250, pad = { l: 56, r: 28, t: 26, b: 36 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;

  const vals = pts.map(getter);
  const refMax = m === 'kcal' ? (S.kcal_target || 1700) : (m === 'protein' ? (S.protein_max || 140) : (m === 'added_sugar' ? 25 : 2000));
  const maxY = Math.max(...vals, refMax) * 1.22;
  const yPos = v => pad.t + ih * (1 - v / maxY);

  let svg = `<svg viewBox="0 0 ${W} ${H}">`;
  for (let k = 0; k <= 4; k++) {
    const val = maxY * (k / 4);
    const y = yPos(val);
    svg += `<line x1="${pad.l}" y1="${y}" x2="${W-pad.r}" y2="${y}" stroke="var(--line)" stroke-width="1"/>`;
    svg += `<text x="${pad.l-10}" y="${y+4}" text-anchor="end" font-size="11" fill="var(--muted)">${Math.round(val)}</text>`;
  }
  if (m === 'kcal' && S.kcal_target) {
    const ty = yPos(S.kcal_target);
    svg += `<line x1="${pad.l}" y1="${ty}" x2="${W-pad.r}" y2="${ty}" stroke="var(--gold)" stroke-width="1.5" stroke-dasharray="6,4"/>`;
    svg += `<text x="${W-pad.r-4}" y="${ty-5}" text-anchor="end" font-size="11" font-weight="600" fill="var(--gold)">目标 ${S.kcal_target} kcal</text>`;
  } else if (m === 'protein' && S.protein_min) {
    const y1 = yPos(S.protein_min), y2 = yPos(S.protein_max || S.protein_min);
    svg += `<rect x="${pad.l}" y="${y2}" width="${iw}" height="${Math.max(2, y1-y2)}" fill="var(--down)" opacity="0.12"/>`;
    svg += `<line x1="${pad.l}" y1="${y1}" x2="${W-pad.r}" y2="${y1}" stroke="var(--down)" stroke-width="1.2" stroke-dasharray="5,4"/>`;
  } else if (m === 'added_sugar') {
    const ty = yPos(25);
    svg += `<line x1="${pad.l}" y1="${ty}" x2="${W-pad.r}" y2="${ty}" stroke="var(--up)" stroke-width="1.4" stroke-dasharray="6,4"/>`;
    svg += `<text x="${W-pad.r-4}" y="${ty-5}" text-anchor="end" font-size="11" font-weight="600" fill="var(--up)">提醒上限 25 g</text>`;
  } else if (m === 'sodium') {
    const ty = yPos(2000);
    svg += `<line x1="${pad.l}" y1="${ty}" x2="${W-pad.r}" y2="${ty}" stroke="var(--up)" stroke-width="1.4" stroke-dasharray="6,4"/>`;
    svg += `<text x="${W-pad.r-4}" y="${ty-5}" text-anchor="end" font-size="11" font-weight="600" fill="var(--up)">提醒线 2000 mg</text>`;
  }
  const bw = Math.max(4, Math.min(28, (iw / pts.length) * 0.65));
  const step = Math.max(1, Math.ceil(pts.length / 12));
  pts.forEach((p, i) => {
    const v = getter(p);
    const x = pad.l + iw * ((i + 0.5) / pts.length);
    const y = yPos(v), h = Math.max(2, pad.t + ih - y);
    let col = 'var(--accent)';
    if (m === 'kcal') col = v < 1400 ? 'var(--up)' : (S.kcal_target && v > S.kcal_target + 250 ? 'var(--gold)' : 'var(--down)');
    else if (m === 'protein') col = (S.protein_min && v >= S.protein_min) ? 'var(--down)' : 'var(--up)';
    else if (m === 'added_sugar') col = v > 25 ? 'var(--up)' : (v > 10 ? 'var(--gold)' : 'var(--down)');
    else if (m === 'sodium') col = v > 2000 ? 'var(--up)' : 'var(--down)';
    svg += `<rect x="${x-bw/2}" y="${y}" width="${bw}" height="${h}" rx="3" fill="${col}" opacity="0.82" class="hover-bar" data-idx="${i}" style="cursor:pointer"/>`;
    if (pts.length <= 15) {
      svg += `<text x="${x}" y="${y-5}" text-anchor="middle" font-size="10.5" font-weight="600" fill="var(--ink)">${m==='added_sugar'?fmt(v,1):Math.round(v)}</text>`;
    }
    if (i % step === 0 || i === pts.length - 1) {
      svg += `<text x="${x}" y="${H-12}" text-anchor="middle" font-size="10.5" fill="var(--muted)">${p.date.slice(5)}</text>`;
    }
  });
  svg += `</svg>`;
  box.innerHTML = svg;
  box.querySelectorAll('.hover-bar').forEach(el => {
    const rec = pts[Number(el.dataset.idx)];
    el.addEventListener('mousemove', e => showTip(e, rec));
    el.addEventListener('mouseleave', hideTip);
  });
}

function renderRecChart(rows) {
  const box = document.getElementById('recChart');
  const m = state.recMetric;
  const titles = {
    sleep: '恢复与活动：每日睡眠时长 (h) vs 7h 基准线',
    rhr: '恢复与活动：静息心率趋势 (bpm)',
    stress: '恢复与活动：每日压力均值',
    steps: '恢复与活动：每日步数 vs 6000 步参考线',
  };
  document.getElementById('recTitle').textContent = titles[m];
  const getter = r => m === 'sleep' ? r.sleep_h : (m === 'rhr' ? r.rhr : (m === 'stress' ? r.stress : r.steps));
  const pts = rows.filter(r => getter(r) != null);
  if (!pts.length) { box.innerHTML = '<p style="color:var(--muted)">当前区间无该项记录</p>'; return; }

  const W = 1160, H = 250, pad = { l: 56, r: 28, t: 26, b: 36 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const vals = pts.map(getter);

  let minY = 0, maxY = Math.max(...vals) * 1.18;
  if (m === 'sleep') maxY = Math.max(9.5, ...vals) * 1.08;
  else if (m === 'rhr') { minY = Math.max(35, Math.min(...vals) - 5); maxY = Math.max(...vals) + 6; }
  else if (m === 'stress') maxY = Math.max(60, ...vals) * 1.15;
  else if (m === 'steps') maxY = Math.max(8000, ...vals) * 1.15;

  const yPos = v => pad.t + ih * (1 - (v - minY) / Math.max(1e-6, maxY - minY));
  let svg = `<svg viewBox="0 0 ${W} ${H}">`;
  for (let k = 0; k <= 4; k++) {
    const val = minY + (maxY - minY) * (k / 4);
    const y = yPos(val);
    svg += `<line x1="${pad.l}" y1="${y}" x2="${W-pad.r}" y2="${y}" stroke="var(--line)" stroke-width="1"/>`;
    svg += `<text x="${pad.l-10}" y="${y+4}" text-anchor="end" font-size="11" fill="var(--muted)">${m==='sleep'?val.toFixed(1):Math.round(val)}</text>`;
  }

  // Reference lines
  if (m === 'sleep') {
    const y7 = yPos(7.0), y6 = yPos(6.0);
    svg += `<line x1="${pad.l}" y1="${y7}" x2="${W-pad.r}" y2="${y7}" stroke="var(--down)" stroke-width="1.4" stroke-dasharray="6,4"/>`;
    svg += `<text x="${W-pad.r-4}" y="${y7-5}" text-anchor="end" font-size="11" font-weight="600" fill="var(--down)">建议基准 7.0 h</text>`;
    svg += `<line x1="${pad.l}" y1="${y6}" x2="${W-pad.r}" y2="${y6}" stroke="var(--up)" stroke-width="1" stroke-dasharray="3,4" opacity="0.7"/>`;
  } else if (m === 'steps') {
    const y6k = yPos(6000);
    svg += `<line x1="${pad.l}" y1="${y6k}" x2="${W-pad.r}" y2="${y6k}" stroke="var(--down)" stroke-width="1.3" stroke-dasharray="6,4"/>`;
    svg += `<text x="${W-pad.r-4}" y="${y6k-5}" text-anchor="end" font-size="11" font-weight="600" fill="var(--down)">6000 步</text>`;
  }

  const step = Math.max(1, Math.ceil(pts.length / 12));
  if (m === 'rhr') {
    const xPos = i => pts.length === 1 ? pad.l + iw/2 : pad.l + iw * (i / (pts.length - 1));
    const poly = pts.map((p, i) => `${xPos(i)},${yPos(getter(p))}`).join(' ');
    svg += `<polyline points="${poly}" fill="none" stroke="var(--accent)" stroke-width="2.4" stroke-linejoin="round"/>`;
    pts.forEach((p, i) => {
      const x = xPos(i), y = yPos(getter(p));
      svg += `<circle cx="${x}" cy="${y}" r="3.8" fill="var(--accent)" stroke="var(--card)" stroke-width="1.2"/>`;
      if (i % step === 0 || i === pts.length - 1) {
        svg += `<text x="${x}" y="${H-12}" text-anchor="middle" font-size="10.5" fill="var(--muted)">${p.date.slice(5)}</text>`;
      }
      svg += `<rect x="${x-10}" y="${pad.t}" width="20" height="${ih}" fill="transparent" class="hover-rec" data-idx="${i}" style="cursor:pointer"/>`;
    });
  } else {
    const bw = Math.max(4, Math.min(26, (iw / pts.length) * 0.65));
    pts.forEach((p, i) => {
      const v = getter(p);
      const x = pad.l + iw * ((i + 0.5) / pts.length);
      const y = yPos(v), h = Math.max(2, pad.t + ih - y);
      let col = 'var(--accent)';
      if (m === 'sleep') col = v < 6.0 ? 'var(--up)' : (v >= 7.0 ? 'var(--down)' : 'var(--gold)');
      else if (m === 'stress') col = v >= 50 ? 'var(--up)' : (v >= 35 ? 'var(--gold)' : 'var(--down)');
      else if (m === 'steps') col = v >= 6000 ? 'var(--down)' : 'var(--up)';
      svg += `<rect x="${x-bw/2}" y="${y}" width="${bw}" height="${h}" rx="3" fill="${col}" opacity="0.82" class="hover-rec" data-idx="${i}" style="cursor:pointer"/>`;
      if (i % step === 0 || i === pts.length - 1) {
        svg += `<text x="${x}" y="${H-12}" text-anchor="middle" font-size="10.5" fill="var(--muted)">${p.date.slice(5)}</text>`;
      }
    });
  }
  svg += `</svg>`;
  box.innerHTML = svg;
  box.querySelectorAll('.hover-rec').forEach(el => {
    const rec = pts[Number(el.dataset.idx)];
    el.addEventListener('mousemove', e => showTip(e, rec));
    el.addEventListener('mouseleave', hideTip);
  });
}

const esc = s => String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const WD_NAMES = ['周日','周一','周二','周三','周四','周五','周六'];

const PREV_WT_MAP = (() => {
  const m = new Map();
  let lastW = null;
  for (const r of ALL) {
    if (r.weight != null) {
      if (lastW != null) m.set(r.date, r.weight - lastW);
      lastW = r.weight;
    }
  }
  return m;
})();

function classifyTraining(r) {
  const raw = (r.training || r.events || '').trim();
  if (r.strength) {
    return { key: 'str', label: '力量', cls: 'str', text: raw };
  }
  if (/休息日/.test(raw)) {
    return { key: 'rest', label: '休息日', cls: 'rest', text: raw };
  }
  if (/步行|跑步|爬楼|散步|骑行|游泳|有氧/.test(raw) && !/未报告|未确认|待补|正在按计划/.test(raw.slice(0, 12))) {
    return { key: 'cardio', label: '有氧/步行', cls: 'cardio', text: raw };
  }
  if (!raw || /未报告|未确认|待补|留空|正在按计划|未记为/.test(raw)) {
    return { key: 'pending', label: '待补充', cls: 'pending', text: raw || '暂无训练或事件记录' };
  }
  return { key: 'other', label: '日常', cls: 'rest', text: raw };
}

function summarizeNote(raw) {
  if (!raw) return '暂无记录';
  let s = raw
    .replace(/（[^）]*未报[^）]*）/g, '')
    .replace(/（[^）]*原计划[^）]*）/g, '')
    .replace(/（[^）]*具体动作[^）]*）/g, '')
    .replace(/\([^)]*未报[^)]*\)/g, '')
    .replace(/[；;]\s*(具体动作|原计划|实际动作|未记为|是否完成|组数重量|消耗未估|未确认力量|未将计划).*$/g, '')
    .replace(/[，,]\s*(完成组次|具体动作|实际动作|组数重量|消耗未估|未记为|待补或留空).*$/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  return s || raw;
}

function renderTable(rows) {
  const q = state.query.trim().toLowerCase();
  const hasWaist = rows.some(r => r.waist != null);
  const hasSleep = rows.some(r => r.sleep_h != null);

  const filtered = rows.slice().reverse().filter(r => {
    const tr = classifyTraining(r);
    if (state.trainFilter !== 'all' && tr.key !== state.trainFilter) return false;
    if (!q) return true;
    const mealTxt = (r.meals || []).map(m => `${m.type} ${m.food} ${m.portion} ${m.notes}`).join(' ');
    return [r.date, r.training, r.events, r.conclusion, r.completeness, tr.label, mealTxt].join(' ').toLowerCase().includes(q);
  });

  document.getElementById('detailCount').textContent = `${filtered.length} 天`;
  const clearBtn = document.getElementById('searchClear');
  if (clearBtn) clearBtn.classList.toggle('show', q.length > 0);

  const cols = [
    { key: 'date', label: '日期', num: false },
    { key: 'weight', label: '体重 / 7日均', num: true },
    ...(hasWaist ? [{ key: 'waist', label: '腰围', num: true }] : []),
    { key: 'kcal', label: '热量', num: true },
    { key: 'protein', label: '蛋白', num: true },
    ...(hasSleep ? [{ key: 'sleep', label: '睡眠', num: true }] : []),
    { key: 'event', label: '训练与动态', num: false },
    { key: 'act', label: '', num: true },
  ];

  document.getElementById('detailHead').innerHTML = `<tr>${cols.map(c => `<th class="${c.num ? 'num' : ''}">${c.label}</th>`).join('')}</tr>`;

  const tbody = document.getElementById('detailBody');
  const footer = document.getElementById('detailFooter');

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="${cols.length}"><div class="empty-state">当前筛选条件下暂无匹配记录</div></td></tr>`;
    footer.innerHTML = '';
    return;
  }

  const shown = filtered.slice(0, state.pageSize);
  const kcalTarget = S.kcal_target || 1700;
  const protMin = S.protein_min || 120;

  tbody.innerHTML = shown.map((r) => {
    const dt = parseDate(r.date);
    const wd = WD_NAMES[dt.getDay()];
    const trInfo = classifyTraining(r);
    const shortTxt = summarizeNote(trInfo.text);
    const diff = PREV_WT_MAP.get(r.date);
    const isOpen = state.openDates.has(r.date);

    let wtHtml = `<span class="empty-val">—</span>`;
    if (r.weight != null) {
      const deltaHtml = diff != null
        ? `<span class="wt-delta ${diff <= 0 ? 'down' : 'up'}">${diff < 0 ? '↓' : (diff > 0 ? '↑' : '·')}${Math.abs(diff).toFixed(2)}</span>`
        : '';
      const maHtml = r.ma7 != null ? `<div class="wt-sub">均 ${fmt(r.ma7)}</div>` : '';
      wtHtml = `<div class="wt-cell"><span class="wt-main">${fmt(r.weight)}</span>${deltaHtml}${maHtml}</div>`;
    }

    let kcalHtml = `<span class="empty-val">—</span>`;
    if (r.kcal != null) {
      const kPct = Math.min(100, Math.max(4, (r.kcal / kcalTarget) * 100));
      const kCol = r.kcal < 1400 ? 'var(--up)' : (r.kcal > kcalTarget + 250 ? 'var(--gold)' : 'var(--down)');
      kcalHtml = `<div class="metric-cell"><span class="metric-val">${Math.round(r.kcal)}</span><span class="metric-unit">kcal</span><div class="mini-bar"><i style="width:${kPct.toFixed(0)}%;background:${kCol}"></i></div></div>`;
    }

    let protHtml = `<span class="empty-val">—</span>`;
    if (r.protein != null) {
      const pPct = Math.min(100, Math.max(4, (r.protein / protMin) * 100));
      const pCol = r.protein >= protMin ? 'var(--down)' : 'var(--up)';
      protHtml = `<div class="metric-cell"><span class="metric-val">${fmt(r.protein, 1)}</span><span class="metric-unit">g</span><div class="mini-bar"><i style="width:${pPct.toFixed(0)}%;background:${pCol}"></i></div></div>`;
    }

    const detailCards = [
      r.training ? `<div class="detail-box"><div class="d-k">训练与活动</div><div class="d-v">${esc(r.training)}</div></div>` : '',
      r.conclusion ? `<div class="detail-box"><div class="d-k">当日小结</div><div class="d-v">${esc(r.conclusion)}</div></div>` : '',
      r.events ? `<div class="detail-box"><div class="d-k">用药与健康事件</div><div class="d-v">${esc(r.events)}</div></div>` : '',
      r.sleep_h != null ? `<div class="detail-box"><div class="d-k">睡眠记录</div><div class="d-v"><b>${fmt(r.sleep_h)} h</b>${r.sleep_score != null ? '（' + Math.round(r.sleep_score) + '分）' : ''}${r.sleep_span ? ' · ' + esc(r.sleep_span) : ''}</div></div>` : '',
      (r.steps != null || r.rhr != null || r.stress != null) ? `<div class="detail-box"><div class="d-k">手环恢复与活动</div><div class="d-v">${[r.steps != null ? '步数 <b>' + r.steps.toLocaleString() + '</b>' : '', r.rhr != null ? '静息心率 <b>' + Math.round(r.rhr) + ' bpm</b>' : '', r.avg_hr != null ? '日均心率 ' + Math.round(r.avg_hr) + ' bpm' : '', r.stress != null ? '压力均值 <b>' + Math.round(r.stress) + '</b>' : ''].filter(Boolean).join(' · ')}</div></div>` : '',
      (r.condition || r.completeness) ? `<div class="detail-box"><div class="d-k">称重与记录状态</div><div class="d-v">${[r.condition, r.completeness].filter(Boolean).map(esc).join(' · ')}</div></div>` : '',
    ].filter(Boolean).join('');

    const mealCount = (r.meals || []).length;
    const mealHtml = mealCount ? `
      <div class="meal-sec-head"><span>饮食流水（共 ${mealCount} 项）</span><span>${r.kcal != null ? Math.round(r.kcal) + ' kcal · ' + fmt(r.protein, 1) + ' g 蛋白' : ''}</span></div>
      <table class="meal-subtbl">
        <thead><tr><th>餐次</th><th>食物 / 饮品</th><th>份量</th><th class="num">热量 kcal</th><th class="num">蛋白 g</th><th>备注</th></tr></thead>
        <tbody>${r.meals.map(m => `
          <tr>
            <td style="white-space:nowrap"><span class="badge">${esc(m.type)}</span></td>
            <td><b>${esc(m.food)}</b>${m.done ? '' : ' <span class="badge pending">未完成</span>'}</td>
            <td style="white-space:nowrap">${esc(m.portion || '—')}</td>
            <td class="num">${m.kcal != null ? Math.round(m.kcal) : '—'}</td>
            <td class="num">${m.prot != null ? fmt(m.prot, 1) : '—'}</td>
            <td style="color:var(--muted)">${esc(m.notes || '')}</td>
          </tr>`).join('')}</tbody>
        <tfoot><tr><td colspan="3">当日合计</td><td class="num">${r.kcal != null ? Math.round(r.kcal) : '—'}</td><td class="num">${r.protein != null ? fmt(r.protein, 1) : '—'}</td><td></td></tr></tfoot>
      </table>` : `<div style="font-size:12.5px;color:var(--muted)">当日暂无饮食明细记录。</div>`;

    return `
      <tr class="day-row ${isOpen ? 'open' : ''}" data-date="${r.date}">
        <td class="date-cell"><span class="date-main">${r.date}</span><span class="date-wd">${wd}</span></td>
        <td class="num">${wtHtml}</td>
        ${hasWaist ? `<td class="num">${r.waist != null ? `<span class="metric-val">${fmt(r.waist,1)}</span><span class="metric-unit">cm</span>` : '<span class="empty-val">—</span>'}</td>` : ''}
        <td class="num">${kcalHtml}</td>
        <td class="num">${protHtml}</td>
        ${hasSleep ? `<td class="num">${r.sleep_h != null ? `<span class="metric-val">${fmt(r.sleep_h)}</span><span class="metric-unit">h</span>` : '<span class="empty-val">—</span>'}</td>` : ''}
        <td class="event-cell" title="${esc(trInfo.text)}">
          <div class="event-line">
            <span class="badge ${trInfo.cls}">${trInfo.label}</span>
            <span class="event-txt ${trInfo.key === 'str' || trInfo.key === 'cardio' ? 'strong' : ''}">${esc(shortTxt)}</span>
          </div>
        </td>
        <td class="act-cell"><span class="row-toggle">${isOpen ? '收起' : '详情'} <span class="chev">▾</span></span></td>
      </tr>
      <tr class="detail-row ${isOpen ? 'open' : ''}" data-det-date="${r.date}">
        <td colspan="${cols.length}">
          <div class="detail-panel">
            ${detailCards ? `<div class="detail-grid">${detailCards}</div>` : ''}
            ${mealHtml}
          </div>
        </td>
      </tr>`;
  }).join('');

  tbody.querySelectorAll('tr.day-row').forEach(tr => {
    tr.addEventListener('click', () => {
      const d = tr.dataset.date;
      const det = tbody.querySelector(`tr.detail-row[data-det-date="${d}"]`);
      const isOpen = tr.classList.toggle('open');
      if (isOpen) state.openDates.add(d); else state.openDates.delete(d);
      if (det) det.classList.toggle('open', isOpen);
      const tog = tr.querySelector('.row-toggle');
      if (tog) tog.innerHTML = `${isOpen ? '收起' : '详情'} <span class="chev">▾</span>`;
    });
  });

  const remain = filtered.length - shown.length;
  footer.innerHTML = `
    <span>当前显示 <b>${shown.length}</b> / ${filtered.length} 天</span>
    <div class="tbl-footer-acts">
      ${remain > 0 ? `<button type="button" class="btn" id="btnLoadMore">加载更多（剩余 ${remain} 天）</button><button type="button" class="btn" id="btnShowAll">展开全部</button>` : ''}
      ${state.pageSize > 10 && filtered.length > 10 ? `<button type="button" class="btn" id="btnCollapse">收起至前10天</button>` : ''}
    </div>`;

  const btnMore = document.getElementById('btnLoadMore');
  if (btnMore) btnMore.addEventListener('click', () => { state.pageSize += 15; renderTable(rows); });
  const btnAll = document.getElementById('btnShowAll');
  if (btnAll) btnAll.addEventListener('click', () => { state.pageSize = filtered.length; renderTable(rows); });
  const btnCol = document.getElementById('btnCollapse');
  if (btnCol) btnCol.addEventListener('click', () => { state.pageSize = 10; renderTable(rows); });
}

function redraw() {
  const rows = getFiltered();
  renderWeightChart(rows);
  renderNutChart(rows);
  renderRecChart(rows);
  renderTable(rows);
}

document.querySelectorAll('#rangeSeg button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('#rangeSeg button').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); state.days = Number(b.dataset.days); state.pageSize = 10; redraw();
}));
document.querySelectorAll('#axisSeg button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('#axisSeg button').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); state.axis = b.dataset.axis; redraw();
}));
document.querySelectorAll('#nutSeg button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('#nutSeg button').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); state.nutMetric = b.dataset.metric; redraw();
}));
document.querySelectorAll('#recSeg button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('#recSeg button').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); state.recMetric = b.dataset.metric; redraw();
}));
document.querySelectorAll('#trainSeg button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('#trainSeg button').forEach(x => x.classList.remove('active'));
  b.classList.add('active'); state.trainFilter = b.dataset.train; state.pageSize = 10; renderTable(getFiltered());
}));
document.getElementById('toggleMa').addEventListener('click', () => { state.showMa = !state.showMa; redraw(); });
document.getElementById('searchInput').addEventListener('input', e => { state.query = e.target.value; state.pageSize = 10; renderTable(getFiltered()); });
document.getElementById('searchClear').addEventListener('click', () => {
  const inp = document.getElementById('searchInput');
  inp.value = ''; state.query = ''; state.pageSize = 10; renderTable(getFiltered()); inp.focus();
});
document.getElementById('themeBtn').addEventListener('click', () => {
  const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  document.documentElement.setAttribute('data-theme', isDark ? 'light' : 'dark');
  document.getElementById('themeBtn').textContent = isDark ? '切换暗色' : '切换亮色';
});

initKPIs();
redraw();
</script>
</body>
</html>
"""


def log_weight(db_path: Path, date_str: str, kg: float, condition: str = None, source: str = "用户报重"):
    rolling_backup(db_path)
    conn = connect(db_path)
    try:
        conn.execute(
            """INSERT INTO daily_metrics(date, weight_kg, weight_condition, source, status)
            VALUES (?, ?, ?, ?, '有效')
            ON CONFLICT(date) DO UPDATE SET
                weight_kg = excluded.weight_kg,
                weight_condition = COALESCE(excluded.weight_condition, daily_metrics.weight_condition),
                source = excluded.source,
                status = '有效'""",
            (date_str, kg, condition, source),
        )
        # Sync current_weight_kg if this is the latest date
        latest = conn.execute("SELECT date, weight_kg FROM daily_metrics WHERE weight_kg IS NOT NULL AND status='有效' ORDER BY date DESC LIMIT 1").fetchone()
        if latest:
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, label, value, unit, source, updated_at) VALUES ('current_weight_kg', '当前体重', ?, 'kg', ?, ?)",
                (str(latest["weight_kg"]), f"{latest['date']}最新实测", now_str()),
            )
        conn.commit()
    finally:
        conn.close()
    render_dashboard(db_path)
    return {"status": "ok", "date": date_str, "weight_kg": kg}


def log_waist(db_path: Path, date_str: str, waist_cm: float, source: str = "用户报腰围"):
    rolling_backup(db_path)
    conn = connect(db_path)
    try:
        conn.execute(
            """INSERT INTO daily_metrics(date, waist_cm, source, status)
            VALUES (?, ?, ?, '有效')
            ON CONFLICT(date) DO UPDATE SET waist_cm = excluded.waist_cm""",
            (date_str, waist_cm, source),
        )
        conn.commit()
    finally:
        conn.close()
    render_dashboard(db_path)
    return {"status": "ok", "date": date_str, "waist_cm": waist_cm}


def log_meal(db_path: Path, date_str: str, meal_type: str, food_name: str, kcal: float, protein_g: float,
             portion: str = None, notes: str = None, carbs_g: float = None, fat_g: float = None,
             added_sugar_g: float = None, natural_sugar_g: float = None, sodium_mg: float = None, source: str = "用户报餐"):
    rolling_backup(db_path)
    conn = connect(db_path)
    try:
        conn.execute(
            """INSERT INTO meals(date, meal_type, food_name, portion, notes, kcal, protein_g, carbs_g, fat_g,
               added_sugar_g, natural_sugar_g, sodium_mg, is_plan, is_completed, source, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '否', '是', ?, '有效')""",
            (date_str, meal_type, food_name, portion, notes, kcal, protein_g, carbs_g, fat_g,
             added_sugar_g, natural_sugar_g, sodium_mg, source),
        )
        conn.commit()
        totals = effective_meals_by_day(conn, date_str, date_str).get(date_str, {"total_kcal": 0, "total_protein": 0, "items": 0})
    finally:
        conn.close()
    render_dashboard(db_path)
    return {"status": "ok", "date": date_str, "day_totals": totals}


def log_workout(db_path: Path, date_str: str, workout_type: str, summary: str, exercises: str = None,
                duration_min: float = None, cardio_notes: str = None, status: str = "已完成", source: str = "用户报训练"):
    rolling_backup(db_path)
    conn = connect(db_path)
    try:
        conn.execute(
            """INSERT INTO workouts(date, workout_type, summary, exercises_json, duration_min, cardio_notes, status, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (date_str, workout_type, summary, exercises, duration_min, cardio_notes, status, source),
        )
        conn.execute(
            """INSERT INTO daily_metrics(date, training_summary, status) VALUES (?, ?, '有效')
            ON CONFLICT(date) DO UPDATE SET training_summary = excluded.training_summary""",
            (date_str, summary),
        )
        conn.commit()
    finally:
        conn.close()
    render_dashboard(db_path)
    return {"status": "ok", "date": date_str, "workout_type": workout_type}


def log_event(db_path: Path, date_str: str, event_type: str, item: str, detail: str, source: str = "用户报告"):
    rolling_backup(db_path)
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO health_events(date, event_type, item, detail, status, source) VALUES (?, ?, ?, ?, '有效', ?)",
            (date_str, event_type, item, detail, source),
        )
        conn.commit()
    finally:
        conn.close()
    render_dashboard(db_path)
    return {"status": "ok", "date": date_str, "event_type": event_type, "item": item}


def set_setting(db_path: Path, key: str, label: str, value: str, unit: str = None, source: str = "用户确认"):
    rolling_backup(db_path)
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO settings(key, label, value, unit, source, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (key, label, value, unit, source, now_str()),
        )
        conn.commit()
    finally:
        conn.close()
    render_dashboard(db_path)
    return {"status": "ok", "key": key, "value": value}


def import_xiaomi(db_path: Path, src_path: Path, start_date: str = "2026-06-23"):
    """Import sleep and steps from Xiaomi Mi Fitness aggregated_fitness_data.csv without overwriting manual records."""
    import csv as _csv

    if src_path.is_dir():
        matches = list(src_path.glob("*aggregated_fitness_data.csv"))
        if not matches:
            raise ValueError(f"目录中未找到 aggregated_fitness_data.csv：{src_path}")
        csv_path = matches[0]
    else:
        csv_path = src_path

    tz = datetime.timezone(datetime.timedelta(hours=8))
    sleep_by_day = {}
    steps_by_day = {}
    hr_by_day = {}
    stress_by_day = {}

    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        for r in _csv.DictReader(f):
            key = r.get("Key")
            if key not in ("sleep", "steps", "heart_rate", "stress"):
                continue
            t_raw = r.get("Time")
            if not t_raw or not str(t_raw).isdigit():
                continue
            d = datetime.datetime.fromtimestamp(int(t_raw), tz).strftime("%Y-%m-%d")
            if d < start_date:
                continue
            try:
                val = json.loads(r["Value"])
            except Exception:
                continue
            sid = r.get("Sid") or "default"
            target_map = {"sleep": sleep_by_day, "steps": steps_by_day, "heart_rate": hr_by_day, "stress": stress_by_day}[key]
            cur = target_map.get(d)
            if cur is None or (sid != "default" and cur[0] == "default"):
                target_map[d] = (sid, val)

    rolling_backup(db_path)
    conn = connect(db_path)
    steps_inserted = 0
    steps_updated = 0
    hr_updated = 0
    stress_updated = 0
    sleep_inserted = 0
    sleep_skipped = 0
    try:
        # 1. Steps, HR, Stress -> daily_metrics (never overwrite weight/waist/training/conclusion)
        all_metric_dates = sorted(set(steps_by_day) | set(hr_by_day) | set(stress_by_day))
        for d in all_metric_dates:
            steps = to_int(steps_by_day[d][1].get("steps")) if d in steps_by_day else None
            if steps is not None and steps <= 0:
                steps = None
            rhr = to_float(hr_by_day[d][1].get("avg_rhr")) if d in hr_by_day else None
            avg_hr = to_float(hr_by_day[d][1].get("avg_hr")) if d in hr_by_day else None
            if rhr == 0: rhr = None
            if avg_hr == 0: avg_hr = None
            stress = to_float(stress_by_day[d][1].get("avg_stress")) if d in stress_by_day else None
            if stress == 0: stress = None

            if steps is None and rhr is None and avg_hr is None and stress is None:
                continue
            existing = conn.execute("SELECT date, steps, resting_hr, avg_hr, avg_stress FROM daily_metrics WHERE date = ?", (d,)).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO daily_metrics(date, steps, resting_hr, avg_hr, avg_stress, source, status) VALUES (?, ?, ?, ?, ?, '小米运动健康导出', '有效')",
                    (d, steps, rhr, avg_hr, stress),
                )
                if steps is not None: steps_inserted += 1
                if rhr is not None or avg_hr is not None: hr_updated += 1
                if stress is not None: stress_updated += 1
            else:
                if steps is not None and existing["steps"] is None:
                    conn.execute("UPDATE daily_metrics SET steps = ? WHERE date = ?", (steps, d))
                    steps_updated += 1
                if (rhr is not None and existing["resting_hr"] is None) or (avg_hr is not None and existing["avg_hr"] is None):
                    conn.execute(
                        "UPDATE daily_metrics SET resting_hr = COALESCE(resting_hr, ?), avg_hr = COALESCE(avg_hr, ?) WHERE date = ?",
                        (rhr, avg_hr, d),
                    )
                    hr_updated += 1
                if stress is not None and existing["avg_stress"] is None:
                    conn.execute("UPDATE daily_metrics SET avg_stress = ? WHERE date = ?", (stress, d))
                    stress_updated += 1

        # 2. Sleep -> sleep_logs (skip dates that already have a valid record)
        existing_sleep_dates = {
            r["date"] for r in conn.execute("SELECT date FROM sleep_logs WHERE status = '有效'").fetchall()
        }
        for d, (_, val) in sorted(sleep_by_day.items()):
            if d in existing_sleep_dates:
                sleep_skipped += 1
                continue
            dur_min = to_float(val.get("total_duration"))
            segs = val.get("segment_details") or []
            seg0 = segs[0] if segs else {}
            if dur_min is None:
                dur_min = to_float(seg0.get("duration"))
            if dur_min is None or dur_min <= 0:
                continue
            dur_h = round(dur_min / 60.0, 2)
            bed_ts = seg0.get("bedtime")
            wake_ts = seg0.get("wake_up_time")
            sleep_start = datetime.datetime.fromtimestamp(int(bed_ts), tz).strftime("%Y-%m-%d %H:%M:%S") if bed_ts else None
            sleep_end = datetime.datetime.fromtimestamp(int(wake_ts), tz).strftime("%Y-%m-%d %H:%M:%S") if wake_ts else None
            score = to_float(val.get("sleep_score"))
            deep_m = to_float(val.get("sleep_deep_duration") or seg0.get("sleep_deep_duration"))
            light_m = to_float(val.get("sleep_light_duration") or seg0.get("sleep_light_duration"))
            rem_m = to_float(val.get("sleep_rem_duration") or seg0.get("sleep_rem_duration"))
            awake_m = to_float(val.get("sleep_awake_duration") or seg0.get("sleep_awake_duration"))
            avg_hr = to_float(val.get("avg_hr") or seg0.get("avg_hr"))
            if avg_hr == 0:
                avg_hr = None
            rec_id = f"SLEEP-MI-{d.replace('-', '')}"
            conn.execute(
                """INSERT INTO sleep_logs
                (record_id, date, sleep_type, duration_min, duration_h, score, sleep_start, sleep_end,
                 timezone, deep_min, light_min, rem_min, awake_min, avg_hr, source, status)
                VALUES (?, ?, '主睡眠', ?, ?, ?, ?, ?, 'Asia/Shanghai', ?, ?, ?, ?, ?, '小米运动健康导出CSV', '有效')""",
                (rec_id, d, dur_min, dur_h, score, sleep_start, sleep_end, deep_m, light_m, rem_m, awake_m, avg_hr),
            )
            sleep_inserted += 1

        conn.commit()
    finally:
        conn.close()

    render_dashboard(db_path)
    return {
        "status": "imported_xiaomi",
        "start_date": start_date,
        "steps_inserted_days": steps_inserted,
        "steps_updated_days": steps_updated,
        "hr_updated_days": hr_updated,
        "stress_updated_days": stress_updated,
        "sleep_inserted_days": sleep_inserted,
        "sleep_skipped_existing": sleep_skipped,
    }


def export_excel(db_path: Path, out_path: Path):
    """On-demand Excel export from SQLite (not maintained as daily source)."""
    import openpyxl

    conn = connect(db_path)
    try:
        wb = openpyxl.Workbook()
        # Sheet 1: 每日记录
        ws = wb.active
        ws.title = "每日记录"
        ws.append(["日期", "体重 kg", "腰围 cm", "已记热量 kcal", "已记蛋白 g", "步数", "训练摘要", "称重条件", "记录完整度"])
        meals_map = effective_meals_by_day(conn)
        for r in conn.execute("SELECT * FROM daily_metrics ORDER BY date ASC").fetchall():
            m = meals_map.get(r["date"], {})
            ws.append([r["date"], r["weight_kg"], r["waist_cm"], m.get("total_kcal"), m.get("total_protein"),
                       r["steps"], r["training_summary"], r["weight_condition"], r["completeness"]])
        # Sheet 2: 饮食明细
        ws2 = wb.create_sheet("饮食明细")
        ws2.append(["日期", "餐次", "食物/饮品", "份量", "热量 kcal", "蛋白 g", "碳水 g", "脂肪 g", "是否完成", "状态", "备注"])
        for r in conn.execute("SELECT * FROM meals ORDER BY date ASC, id ASC").fetchall():
            ws2.append([r["date"], r["meal_type"], r["food_name"], r["portion"], r["kcal"], r["protein_g"],
                        r["carbs_g"], r["fat_g"], r["is_completed"], r["status"], r["notes"]])
        # Sheet 3: 睡眠记录
        ws3 = wb.create_sheet("睡眠记录")
        ws3.append(["日期", "总睡眠 min", "总睡眠 h", "评分", "入睡", "醒来", "备注", "状态"])
        for r in conn.execute("SELECT * FROM sleep_logs ORDER BY date ASC, id ASC").fetchall():
            ws3.append([r["date"], r["duration_min"], r["duration_h"], r["score"], r["sleep_start"], r["sleep_end"], r["notes"], r["status"]])
        # Sheet 4: 设置与口径
        ws4 = wb.create_sheet("设置与口径")
        ws4.append(["键", "项目", "数值", "单位", "来源", "更新时间"])
        for r in conn.execute("SELECT * FROM settings ORDER BY key ASC").fetchall():
            ws4.append([r["key"], r["label"], r["value"], r["unit"], r["source"], r["updated_at"]])

        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(str(out_path))
        return {"status": "exported", "path": str(out_path)}
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_mig = sub.add_parser("migrate-excel")
    p_mig.add_argument("--excel", required=True)

    sub.add_parser("render-dashboard")
    sub.add_parser("render-html")
    sub.add_parser("backup")

    p_w = sub.add_parser("log-weight")
    p_w.add_argument("--date", required=True)
    p_w.add_argument("--kg", type=float, required=True)
    p_w.add_argument("--condition")
    p_w.add_argument("--source", default="用户报重")

    p_wa = sub.add_parser("log-waist")
    p_wa.add_argument("--date", required=True)
    p_wa.add_argument("--cm", type=float, required=True)
    p_wa.add_argument("--source", default="用户报腰围")

    p_m = sub.add_parser("log-meal")
    p_m.add_argument("--date", required=True)
    p_m.add_argument("--meal-type", required=True)
    p_m.add_argument("--food", required=True)
    p_m.add_argument("--kcal", type=float, required=True)
    p_m.add_argument("--protein", type=float, required=True)
    p_m.add_argument("--portion")
    p_m.add_argument("--notes")
    p_m.add_argument("--carbs", type=float)
    p_m.add_argument("--fat", type=float)
    p_m.add_argument("--added-sugar", type=float)
    p_m.add_argument("--natural-sugar", type=float)
    p_m.add_argument("--sodium", type=float)
    p_m.add_argument("--source", default="用户报餐")

    p_wo = sub.add_parser("log-workout")
    p_wo.add_argument("--date", required=True)
    p_wo.add_argument("--type", required=True)
    p_wo.add_argument("--summary", required=True)
    p_wo.add_argument("--exercises")
    p_wo.add_argument("--duration", type=float)
    p_wo.add_argument("--cardio")
    p_wo.add_argument("--status", default="已完成")

    p_ev = sub.add_parser("log-event")
    p_ev.add_argument("--date", required=True)
    p_ev.add_argument("--type", required=True)
    p_ev.add_argument("--item", required=True)
    p_ev.add_argument("--detail", required=True)

    p_st = sub.add_parser("set-setting")
    p_st.add_argument("--key", required=True)
    p_st.add_argument("--label", required=True)
    p_st.add_argument("--value", required=True)
    p_st.add_argument("--unit")
    p_st.add_argument("--source", default="用户确认")

    p_ex = sub.add_parser("export-excel")
    p_ex.add_argument("--out", required=True)

    p_xm = sub.add_parser("import-xiaomi")
    p_xm.add_argument("--src", required=True, help="小米导出解压目录或 aggregated_fitness_data.csv 路径")
    p_xm.add_argument("--start-date", default="2025-01-01")

    args = parser.parse_args()
    db_path = Path(args.db)

    if args.cmd == "migrate-excel":
        res = migrate_excel(db_path, Path(args.excel))
    elif args.cmd == "render-dashboard":
        res = render_dashboard(db_path)
    elif args.cmd == "render-html":
        res = render_html_dashboard(db_path)
    elif args.cmd == "backup":
        res = rolling_backup(db_path)
    elif args.cmd == "log-weight":
        res = log_weight(db_path, args.date, args.kg, args.condition, args.source)
    elif args.cmd == "log-waist":
        res = log_waist(db_path, args.date, args.cm, args.source)
    elif args.cmd == "log-meal":
        res = log_meal(db_path, args.date, args.meal_type, args.food, args.kcal, args.protein,
                       args.portion, args.notes, args.carbs, args.fat,
                       args.added_sugar, args.natural_sugar, args.sodium, args.source)
    elif args.cmd == "log-workout":
        res = log_workout(db_path, args.date, args.type, args.summary, args.exercises, args.duration, args.cardio, args.status)
    elif args.cmd == "log-event":
        res = log_event(db_path, args.date, args.type, args.item, args.detail)
    elif args.cmd == "set-setting":
        res = set_setting(db_path, args.key, args.label, args.value, args.unit, args.source)
    elif args.cmd == "export-excel":
        res = export_excel(db_path, Path(args.out))
    elif args.cmd == "import-xiaomi":
        res = import_xiaomi(db_path, Path(args.src), args.start_date)
    else:
        raise ValueError(f"Unknown command: {args.cmd}")

    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
