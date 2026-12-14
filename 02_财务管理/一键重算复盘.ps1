param(
    [string]$ReportDir = "",
    [switch]$SkipExcel
)

$ErrorActionPreference = 'Stop'

$financeRoot = $PSScriptRoot
$scriptsDir = Join-Path $financeRoot '脚本'
$reportsRoot = Join-Path $financeRoot '复盘报告'

if (-not $ReportDir) {
    $latest = Get-ChildItem -Path $reportsRoot -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $latest) {
        throw "未在 $reportsRoot 下找到任何复盘报告目录。请先运行 demo 初始化脚本或导入账单。"
    }
    $ReportDir = $latest.FullName
}

$normDir = Join-Path $ReportDir '审计数据\原始归一化'
$verifyDir = Join-Path $ReportDir '核验报告'
$workbookData = Join-Path $ReportDir '审计数据\工作簿数据源.json'
$overridesPath = Join-Path $scriptsDir 'manual_review_overrides.json'
$rulesPath = Join-Path $scriptsDir 'finance_rules.json'
$overviewPath = Join-Path $financeRoot '财务总览.md'

New-Item -ItemType Directory -Path $verifyDir -Force | Out-Null

Write-Host "[1/5] 重算复盘口径与交互看板..." -ForegroundColor Cyan
$enrichArgs = @((Join-Path $scriptsDir 'enrich_finance_analysis.py'), '--analysis', $ReportDir)
if (Test-Path -LiteralPath $overridesPath) {
    $enrichArgs += @('--manual-overrides', $overridesPath)
}
if (Test-Path -LiteralPath $rulesPath) {
    $enrichArgs += @('--rules', $rulesPath)
}
python @enrichArgs | Out-File -FilePath (Join-Path $verifyDir '复盘重算日志.json') -Encoding utf8

Write-Host "[2/5] 执行账目勾稽核验..." -ForegroundColor Cyan
python (Join-Path $scriptsDir 'verify_analysis.py') `
    --analysis $ReportDir `
    --normalization $normDir `
    --output $verifyDir | Select-Object -First 8

Write-Host "[3/5] 生成工作簿数据源..." -ForegroundColor Cyan
python (Join-Path $scriptsDir 'prepare_workbook_data.py') `
    --analysis $ReportDir `
    --normalization $normDir `
    --verification $verifyDir `
    --output $workbookData

if (-not $SkipExcel) {
    Write-Host "[4/5] 重建并校验 Excel 复盘工作簿 (openpyxl)..." -ForegroundColor Cyan
    python (Join-Path $scriptsDir 'build_finance_workbook.py') $workbookData $ReportDir `
        | Out-File -FilePath (Join-Path $verifyDir '工作簿核验结果.json') -Encoding utf8
} else {
    Write-Host "[4/5] 已按参数跳过 Excel 工作簿重建。" -ForegroundColor DarkGray
}

Write-Host "[5/5] 同步刷新 财务总览.md..." -ForegroundColor Cyan
python (Join-Path $scriptsDir 'update_finance_overview.py') `
    --report-dir $ReportDir `
    --overview $overviewPath

Write-Host "完成！全部数据、核验与总览已同步更新：$ReportDir" -ForegroundColor Green
