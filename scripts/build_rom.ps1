<#
.SYNOPSIS
    使用 Cololight 官方 coloXtool.exe 将 plugin/play_xiaozhi_pc.clx 编译打包为 COLO PLAY 可加载的 .rom 文件。
.DESCRIPTION
    工具查找顺序：
      1. 参数 -ToolPath 或环境变量 COLOX_TOOL
      2. 仓库本地 tools/coloXtool_win32/coloXtool.exe
      3. VS Code clx-language 插件内置模拟器
    如未找到且指定了 -Download，则自动从官方 x.cololight.com 下载 Windows x64 工具包到 tools/。
.EXAMPLE
    .\scripts\build_rom.ps1 -Download
    .\scripts\build_rom.ps1 -ToolPath "C:\path\to\coloXtool.exe"
#>
[CmdletBinding()]
param(
    [string]$ToolPath = "",
    [string]$OutFile = "",
    [switch]$Download
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$pluginDir = Join-Path $repoRoot "plugin"
$distDir = Join-Path $repoRoot "dist"
if (-not $OutFile) {
    $OutFile = Join-Path $distDir "play_xiaozhi_pc.rom"
}

$officialZipUrl = "https://x.cololight.com/mweb/docs/downloads/coloXtool_win32-20261127.zip"
$localToolDir = Join-Path $repoRoot "tools\coloXtool_win32"
$localToolExe = Join-Path $localToolDir "coloXtool.exe"

function Resolve-ColoXTool {
    if ($ToolPath -and (Test-Path $ToolPath)) { return (Resolve-Path $ToolPath).Path }
    if ($env:COLOX_TOOL -and (Test-Path $env:COLOX_TOOL)) { return (Resolve-Path $env:COLOX_TOOL).Path }
    if (Test-Path $localToolExe) { return $localToolExe }

    # 尝试从已安装的 VS Code clx-language 插件中查找
    $vsExtDir = Join-Path $env:USERPROFILE ".vscode\extensions"
    if (Test-Path $vsExtDir) {
        $found = Get-ChildItem -Path $vsExtDir -Filter "coloX*.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

$exe = Resolve-ColoXTool
if (-not $exe -and $Download) {
    Write-Host "[下载] 正在从 Cololight 官方文档站拉取 coloXtool (Windows x64)..." -ForegroundColor Cyan
    $toolsRoot = Join-Path $repoRoot "tools"
    New-Item -ItemType Directory -Force -Path $toolsRoot | Out-Null
    $zipPath = Join-Path $toolsRoot "coloXtool_win32.zip"
    Invoke-WebRequest -Uri $officialZipUrl -OutFile $zipPath
    Expand-Archive -Path $zipPath -DestinationPath $toolsRoot -Force
    Remove-Item -Path $zipPath -Force -ErrorAction SilentlyContinue
    $exe = Resolve-ColoXTool
}

if (-not $exe) {
    Write-Host "[错误] 未找到官方编译器 coloXtool.exe。" -ForegroundColor Red
    Write-Host "请任选以下一种方式：" -ForegroundColor Yellow
    Write-Host "  1) 运行 .\scripts\build_rom.ps1 -Download 自动下载官方工具包到 tools/"
    Write-Host "  2) 手动从 https://x.cololight.com/mweb/docs/examples/ 下载 Windows 工具并解压到 tools\coloXtool_win32\"
    Write-Host "  3) 在 VS Code 安装 clx-language 插件后直接打开 plugin\play_xiaozhi_pc.clx 按 F5 生成 .rom"
    exit 1
}

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutFile) | Out-Null

# coloXtool 要求 -d 目录带尾斜杠
$romDirArg = $pluginDir.TrimEnd('\', '/') + "\"
Write-Host "[编译] 使用编译器: $exe" -ForegroundColor Cyan
& $exe -d $romDirArg -r "play_xiaozhi_pc.clx" -b $OutFile
if ($LASTEXITCODE -ne 0) {
    throw "coloXtool 编译失败，退出码: $LASTEXITCODE"
}

# 清理 coloXtool 在源目录顺带生成的同名 .clx.rom 临时文件
$sidecarRom = Join-Path $pluginDir "play_xiaozhi_pc.clx.rom"
if (Test-Path $sidecarRom) {
    Remove-Item -Path $sidecarRom -Force -ErrorAction SilentlyContinue
}

if (-not (Test-Path $OutFile)) {
    throw "未生成输出文件: $OutFile"
}

$info = Get-Item $OutFile
$sizeKb = [Math]::Round($info.Length / 1024.0, 2)
Write-Host "[成功] 已生成 ROM: $($info.FullName) ($($info.Length) bytes / $sizeKb KB，coloX-4 上限约 74 KB)" -ForegroundColor Green
if ($info.Length -gt 74 * 1024) {
    Write-Warning "ROM 大小已超过 coloX-4 (~74 KB) 建议上限，请精简资源或切换为 coloX-16。"
}
