<#
.SYNOPSIS
    停止正在运行的 mcp_hub 后台进程，并卸载开机自启配置与防火墙规则（不会删除 config.json）。
#>
[CmdletBinding()]
param()

$procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    ($_.Name -ieq "python.exe" -or $_.Name -ieq "pythonw.exe") -and
    $_.CommandLine -and
    ($_.CommandLine -match 'mcp_hub\.py' -or $_.CommandLine -match 'pc_power_agent\.py')
}
foreach ($p in $procs) {
    try {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
        Write-Host "[OK] 已停止后台进程: $($p.Name) (PID=$($p.ProcessId))" -ForegroundColor Green
    } catch {}
}

foreach ($taskName in @("ColoPlayXiaozhiMcpHub", "ColoPlayXiaozhiPowerAgent")) {
    try {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction Stop
        Write-Host "[OK] 已移除计划任务: $taskName" -ForegroundColor Green
    } catch {
        Write-Host "[跳过] 未找到计划任务: $taskName" -ForegroundColor DarkGray
    }

    $startupVbs = Join-Path ([Environment]::GetFolderPath("Startup")) "$taskName.vbs"
    if (Test-Path $startupVbs) {
        Remove-Item -Path $startupVbs -Force
        Write-Host "[OK] 已移除启动目录脚本: $startupVbs" -ForegroundColor Green
    }
}

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if ($isAdmin) {
    Get-NetFirewallRule -DisplayName "ColoPlay Xiaozhi *" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host "[OK] 已清理防火墙规则" -ForegroundColor Green
} else {
    Write-Host "[提示] 若曾添加过防火墙规则，请以管理员权限移除 DisplayName 为 'ColoPlay Xiaozhi *' 的规则。" -ForegroundColor Yellow
}
