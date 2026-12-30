param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$probe = 'import sys; sys.exit(sys.version_info < (3, 12))'

function Test-DemoPython {
    param([string]$Executable, [string[]]$Options = @())
    try {
        & $Executable @Options -c $probe 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

try {
    Write-Host '[1/3] 检查 Python 和项目虚拟环境...'
    if (-not (Test-Path -LiteralPath $python)) {
        if (Test-DemoPython 'py' @('-3')) {
            & py -3 -m venv .venv
        } elseif (Test-DemoPython 'python') {
            & python -m venv .venv
        } elseif (Get-Command uv -ErrorAction SilentlyContinue) {
            & uv venv --seed --python 3.12 .venv
        } else {
            throw '请安装 Python 3.12 或更高版本，勾选 Add Python to PATH 后重新启动。'
        }
        if ($LASTEXITCODE -ne 0) { throw '创建虚拟环境失败，请检查目录写入权限和 Python 安装。' }
    }
    if (-not (Test-DemoPython $python)) {
        throw '现有 .venv 无法使用。请将 .venv 改名备份后重新运行。'
    }

    Write-Host '[2/3] 检查依赖，首次安装需要联网...'
    & $python -m pip --version
    if ($LASTEXITCODE -ne 0) {
        & $python -m ensurepip --upgrade
        if ($LASTEXITCODE -ne 0) { throw '无法安装 pip，请检查 Python 安装。' }
    }
    & $python -m pip install --disable-pip-version-check --quiet -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw '依赖安装失败，请检查网络连接和上方 pip 提示后重试。' }
    & $python -B -c 'import app, streamlit, mesa, scipy'
    if ($LASTEXITCODE -ne 0) { throw '应用加载失败，请检查解压后的文件和依赖是否完整。' }
    if ($CheckOnly) { Write-Host '[3/3] 启动环境检查通过。'; exit 0 }
    Write-Host '[3/3] 启动自习室仿真系统，请保持窗口开启。按 Ctrl+C 停止。'
    & $python -m streamlit run app.py --server.address=127.0.0.1 --browser.serverAddress=localhost
    exit $LASTEXITCODE
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
