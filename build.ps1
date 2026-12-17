<#
.SYNOPSIS
    一键将湖工大校园网助手打包为免安装单文件 Windows .exe
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\build.ps1
#>
$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host '=== 1. 检查 Python 与依赖 ===' -ForegroundColor Cyan
python --version
python -m pip install -r requirements.txt

Write-Host '=== 2. 确保应用图标存在 ===' -ForegroundColor Cyan
$IconPath = Join-Path $Root 'assets\app.ico'
if (-not (Test-Path -LiteralPath $IconPath)) {
    python scripts\make_assets.py
}

Write-Host '=== 3. 运行单元测试 ===' -ForegroundColor Cyan
$env:PYTHONPATH = Join-Path $Root 'src'
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) {
    throw '单元测试未通过，已终止打包'
}

Write-Host '=== 4. 使用 PyInstaller 打包精简单文件 EXE ===' -ForegroundColor Cyan
python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --noconsole `
    --name 'HBUT-Campus-Net' `
    --icon 'assets\app.ico' `
    --version-file 'assets\version_info.txt' `
    --add-data 'assets\app.ico;assets' `
    --paths 'src' `
    --exclude-module numpy `
    --exclude-module pandas `
    --exclude-module matplotlib `
    --exclude-module scipy `
    --exclude-module pytest `
    --exclude-module unittest `
    --exclude-module pydoc `
    run_app.py

if ($LASTEXITCODE -ne 0) {
    throw 'PyInstaller 打包失败'
}

$OutExe = Join-Path $Root 'dist\HBUT-Campus-Net.exe'
$SizeMB = [Math]::Round((Get-Item $OutExe).Length / 1MB, 2)
Write-Host ''
Write-Host "打包完成: $OutExe ($SizeMB MB)" -ForegroundColor Green
