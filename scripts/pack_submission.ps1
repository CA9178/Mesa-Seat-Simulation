<#
.SYNOPSIS
    按《项目 112 任务书》Table 4 规范一键打包课程提交压缩包，自动排除 .venv/.git 与原始 GB 级缓存。
.EXAMPLE
    .\scripts\pack_submission.ps1 -Name "张三" -StudentId "20230001"
#>
param(
    [Parameter(Mandatory = $true, ParameterSetName = 'Demo')]
    [switch]$Demo,
    [Parameter(Mandatory = $true, ParameterSetName = 'Course')]
    [string]$Name,
    [Parameter(Mandatory = $true, ParameterSetName = 'Course')]
    [string]$StudentId
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$FolderName = if ($Demo) { 'Mesa-Seat-Simulation' } else { "项目112_${Name}_${StudentId}" }
if ($FolderName.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0) { throw '文件名包含非法字符。' }
$StageRoot = Join-Path $env:TEMP ("pack_" + [guid]::NewGuid().ToString("N"))
$StageDir = Join-Path $StageRoot $FolderName
$SourceDir = if ($Demo) { $StageDir } else { Join-Path $StageDir "source" }
$ZipPath = Join-Path $RepoRoot "${FolderName}.zip"

Write-Host "=== 正在检查必备源码与结果文件 ===" -ForegroundColor Cyan
$RequiredPaths = @(
    "README.md",
    "requirements.txt",
    "app.py",
    "train.py",
    "evaluate.py",
    "run_demo.ps1",
    "一键启动.bat",
    ".streamlit\config.toml",
    "pytest.ini",
    "src",
    "assets\fonts\NotoSansCJKsc-Regular.otf",
    "assets\fonts\LICENSE",
    "configs",
    "tests",
    "data_sample",
    "results\summary_descriptive.csv",
    "results\summary_paired.csv",
    "results\charts"
)
foreach ($rel in $RequiredPaths) {
    if (-not (Test-Path (Join-Path $RepoRoot $rel))) {
        Write-Host "错误：缺少必备文件或目录：$rel" -ForegroundColor Red
        exit 1
    }
}

New-Item -ItemType Directory -Force -Path $SourceDir | Out-Null

# 复制轻量源码与关键结果（排除 .venv/.git/__pycache__ 及原始 GB 级尝试文件）
$TopItems = @("README.md", "requirements.txt", "app.py", "train.py", "evaluate.py", "run_demo.ps1", "src", "configs", "tests", "data_sample", "docs", "scripts")
$TopItems += @("一键启动.bat", "pytest.ini", "assets")
New-Item -ItemType Directory -Force -Path (Join-Path $SourceDir '.streamlit') | Out-Null
Copy-Item -LiteralPath '.streamlit\config.toml' -Destination (Join-Path $SourceDir '.streamlit')
foreach ($item in $TopItems) {
    $srcPath = Join-Path $RepoRoot $item
    if (Test-Path $srcPath) {
        Copy-Item -Path $srcPath -Destination (Join-Path $SourceDir $item) -Recurse -Force
    }
}

# 仅打包 results/ 下的轻量汇总表、JSON 报告与高清图表
$ResDst = Join-Path $SourceDir "results"
New-Item -ItemType Directory -Force -Path $ResDst | Out-Null
Get-ChildItem (Join-Path $RepoRoot "results") -File | Where-Object { $_.Extension -in @(".csv", ".json") } | ForEach-Object {
    Copy-Item $_.FullName -Destination (Join-Path $ResDst $_.Name) -Force
}
Copy-Item (Join-Path $RepoRoot "results\charts") -Destination (Join-Path $ResDst "charts") -Recurse -Force

# 清理 __pycache__ 和 .pyc
Get-ChildItem $SourceDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem $SourceDir -Recurse -File -Filter "*.pyc" | Remove-Item -Force -ErrorAction SilentlyContinue

if (Test-Path -LiteralPath $ZipPath) {
    $ZipPath = Join-Path $RepoRoot ("${FolderName}_" + (Get-Date -Format 'yyyyMMdd_HHmmss') + '.zip')
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($StageDir, $ZipPath, [IO.Compression.CompressionLevel]::Optimal, $true)
Remove-Item $StageRoot -Recurse -Force -ErrorAction SilentlyContinue

$SizeMB = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "打包完成：$ZipPath ($SizeMB MB)" -ForegroundColor Green
if (-not $Demo) {
    Write-Host "提示：请按需将个人文档（01~04）与演示视频（demo.mp4）放至压缩包根目录后提交。" -ForegroundColor Yellow
}
