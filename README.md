# Personal Life OS（个人生活操作系统）

> **Local-First（本地优先）+ Obsidian + SQLite + AI Agent** 驱动的个人管理开源模板。  
> 用极简的“口头同步”方式，把 **健康管理 · 财务管理 · 自我管理** 三大生活支柱统一在一个可审计、可可视化、完全私密的本地知识库中。

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB.svg)](https://www.python.org/)
[![Obsidian Compatible](https://img.shields.io/badge/Obsidian-Compatible-7C3AED.svg)](https://obsidian.md/)

---

## 效果预览（内置虚拟数据一键渲染）

### 01 · 个人健康交互看板（SQLite 驱动）
![个人健康交互看板预览](docs/health-dashboard-preview.png)

### 02 · 个人财务习惯复盘看板（26 项勾稽核验通过）
![个人财务复盘看板预览](docs/finance-dashboard-preview.png)

---

## 为什么做这个项目？

很多个人管理工具失败的原因只有两个：**记录负担太重**，以及**数据割裂在十几个 App 里无法跨维度复盘**。

本项目的核心设计哲学是：
1. **Local-First 与隐私绝对自主**：所有数据以 SQLite、CSV 和纯 Markdown 存在你自己的硬盘里，不上传云端。
2. **AI-Native 零负担记录**：通过根目录的 [`AGENTS.md`](AGENTS.md) 约束 AI 助手（Antigravity / Claude Code / Codex / Cursor 等），你只需在聊天中随口说一句（如“午饭吃了鸡胸肉饭，今天精力 4 分，晚上没刷手机”），AI 会自动调用脚本入库、归档并刷新看板。
3. **工程级数据严谨度**：健康数据由 SQLite 单一事实源驱动自动生成视图；财务复盘具备基础口径/复盘口径分层、**26 项全自动勾稽核验**、交互式 HTML 看板与多工作表 Excel 自动构建。

---

## 三大支柱架构

```text
personal-life-os/
├── AGENTS.md                        # AI Agent 协作与分流规范
├── 个人总览.md                       # Obsidian 统一总入口
├── scripts/
│   └── init_demo.py                 # 一键生成虚拟示例数据并跑通全管线
│
├── 01_健康管理/                      # 【支柱一】SQLite 驱动的个人健康系统
│   ├── 脚本/health_db.py            # 核心 CLI（体重/饮食/训练/用药/小米导入/看板渲染）
│   ├── 体重图设置.json               # 体重趋势图参数配置
│   ├── 个人档案.md / 训练计划.md / 健康事件与用药记录.md
│   ├── 健康总览.md                   # 自动生成的 Obsidian 健康总览
│   ├── 健康看板.html                 # 自动生成的本地交互式健康看板
│   └── 每日流水/                     # 自动生成的按月每日流水
│
├── 02_财务管理/                      # 【支柱二】可审计的本地财务复盘管线
│   ├── 一键重算复盘.ps1              # 5 步全自动复盘管线（重算→核验→看板→Excel→总览）
│   ├── 财务总览.md                   # 自动同步核心指标 + 手动维护五资金池预算
│   ├── 原始账单/                     # 放微信/支付宝/银行导出账单（已 .gitignore）
│   ├── 复盘报告/                     # 分层审计报告、交互式 HTML 看板与 Excel 工作簿
│   └── 脚本/
│       ├── normalize_bills.py       # 多平台账单归一化与清洗去重
│       ├── enrich_finance_analysis.py # 复盘口径重算 + 交互式财务看板生成
│       ├── verify_analysis.py       # 26 项全自动账目勾稽核验
│       ├── prepare_workbook_data.py # 工作簿数据源汇总
│       ├── build_finance_workbook.py # 纯 Python (openpyxl) 生成 10 表 Excel 工作簿
│       ├── update_finance_overview.py # 自动更新 财务总览.md 数据区
│       ├── finance_rules.example.json # 自定义小荷包/固定收款方规则模板
│       └── manual_review_overrides.example.json # 人工用途补充模板
│
└── 03_自我管理/                      # 【支柱三】纯 Markdown 极简反思系统
    ├── 自我管理总览.md               # 习惯追踪与口头同步分流规则
    ├── 个人原则与目标.md             # 亲身验证的个人原则沉淀
    ├── 每日记录/                     # 按月极简流水（精力/情绪/推进/打卡）
    ├── 灵感与输入/                   # 书影音与灵感碎片
    ├── 阶段复盘/                     # 健康×财务×自我 跨板块月度复盘模板
    └── AI对我的评价/                 # 定期让 AI 做客观第三方画像的归档模板
```

---

## 快速上手（3 分钟体验 Demo）

### 1. 环境准备
- Python **3.10+**（核心管线仅依赖标准库）
- 可选安装 `openpyxl`（用于生成 Excel 财务复盘工作簿）：
  ```bash
  pip install -r requirements.txt
  ```

### 2. 一键初始化虚拟示例数据
运行演示脚本，会自动生成 100% 虚拟的示例健康数据与 2025 上半年示例财务数据，并跑通全部看板与核验：

```bash
python scripts/init_demo.py
```

运行完成后，你可以直接打开查看效果：
- 用 **Obsidian** 打开本仓库根目录，从 `个人总览.md` 开始浏览；
- 用浏览器直接打开 `01_健康管理/健康看板.html` 查看健康交互看板；
- 用浏览器直接打开 `02_财务管理/复盘报告/demo_2025复盘/交互看板/财务复盘看板.html` 查看财务复盘看板；
- 用 Excel 打开 `02_财务管理/复盘报告/demo_2025复盘/个人财务习惯复盘.xlsx` 查看 10 张工作表的复盘工作簿。

---

## 开始记录你自己的真实数据

1. **健康管理**：
   - 删除演示库 `01_健康管理/数据/health.db`，按需填写 `个人档案.md` 与 `训练计划.md`。
   - 直接通过 CLI 或让 AI 助手调用 `health_db.py` 记录：
     ```bash
     python 01_健康管理/脚本/health_db.py log-weight --date 2026-01-01 --kg 70.5 --condition 晨起空腹
     python 01_健康管理/脚本/health_db.py log-meal --date 2026-01-01 --meal-type 午餐 --food "鸡胸肉米饭" --kcal 650 --protein 48
     python 01_健康管理/脚本/health_db.py render-dashboard
     ```
2. **财务管理**：
   - 复制 `02_财务管理/脚本/finance_rules.example.json` 为 `finance_rules.json`，按个人情况配置小荷包关键词与固定收款方归类。
   - 将微信/支付宝/银行导出的账单放入 `02_财务管理/原始账单/`，运行 `normalize_bills.py` 清洗后，执行 `02_财务管理/一键重算复盘.ps1`（加 `-SkipExcel` 可跳过 Excel 生成实现秒级快跑）。
3. **搭配 AI Agent 使用**：
   - 将本目录作为工作区在支持 `AGENTS.md` 的 AI 编程/代理工具中打开，AI 会自动读取 [`AGENTS.md`](AGENTS.md) 的协作规则，帮助你完成日常报餐、报重、精力打卡与月度跨板块复盘。

---

## 隐私与安全说明

本仓库内置了隐私优先的 [`.gitignore`](.gitignore)，默认忽略以下所有敏感文件，避免误提交到公开仓库：
- `01_健康管理/数据/*.db`、`每次饮食照片/`、`_备份归档/`、`手环记录信息/`
- `02_财务管理/原始账单/`、`finance_rules.json`、`manual_review_overrides.json`、非 demo 复盘报告

> 如果你 Fork 本仓库用于私人同步，请务必将仓库设为 **Private（私有）**。

---

## License

本项目采用 [MIT License](LICENSE) 开源，欢迎 Star、Fork 与二次定制。
