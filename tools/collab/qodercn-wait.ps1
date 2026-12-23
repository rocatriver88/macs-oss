# Run by the QoderCN dispatcher (组长) session as a background job:
#   Bash tool, run_in_background=true:  pwsh -NoProfile -File "<install_dir>/qodercn-wait.ps1"
# Exits (waking the idle session) when watch.py drops notice-<batch>.txt; moving the file into delivered\
# is the delivery receipt the watcher reads. waiter-started.txt enables watchdog checks.
# Default DataDir resolves from sibling config.json (data_dir) when present, otherwise $PSScriptRoot.
param([string]$DataDir = '')
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$explicitDataDir = $DataDir
if (-not $DataDir) {
    $cfgPath = Join-Path $PSScriptRoot 'config.json'
    if (Test-Path $cfgPath) {
        try {
            $cfg = Get-Content -LiteralPath $cfgPath -Raw -Encoding utf8 | ConvertFrom-Json
            if ($cfg.data_dir) {
                $DataDir = [Environment]::ExpandEnvironmentVariables([string]$cfg.data_dir)
                if (-not [IO.Path]::IsPathRooted($DataDir)) {
                    $DataDir = Join-Path $PSScriptRoot $DataDir
                }
            }
        } catch {}
    }
    if (-not $DataDir) { $DataDir = $PSScriptRoot }
}
$D = Join-Path $DataDir 'qodercn'
New-Item -ItemType Directory -Force (Join-Path $D 'delivered') | Out-Null
$pidFile = Join-Path $D 'waiter.pid'
$old = if (Test-Path $pidFile) { (Get-Content $pidFile -Raw).Trim() } else { '' }
$running = if ($old -and $old -ne "$PID") { Get-Process -Id $old -ErrorAction SilentlyContinue } else { $null }
if ($running -and $running.ProcessName -in 'pwsh', 'powershell') {
    "已有等待进程 pid $old 在运行，本次不重复启动。这不是通知：不用处理，也不要再起等待程序，直接结束本轮。"
    exit 0
}
Set-Content -Path $pidFile -Value $PID -NoNewline -Encoding utf8
Set-Content -Path (Join-Path $D 'waiter-started.txt') -Value (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') -NoNewline -Encoding utf8
while ($true) {
    $files = @(Get-ChildItem -Path $D -File | Where-Object Name -like 'notice-*.txt' | Sort-Object Name)
    if ($files.Count) { break }
    Start-Sleep -Seconds 2
}
foreach ($f in $files) {
    $dest = Join-Path $D "delivered\$($f.Name)"
    Move-Item -LiteralPath $f.FullName -Destination $dest -Force
    Get-Content -LiteralPath $dest -Raw -Encoding utf8
}
Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
$dataDirArg = if ($explicitDataDir) { " -DataDir '$([Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent($explicitDataDir))'" } else { '' }
"（监听程序通知；处理完后按开工说明重新起等待程序：Bash 工具 run_in_background=true 运行 pwsh -NoProfile -File `"$PSCommandPath`"$dataDirArg）"
