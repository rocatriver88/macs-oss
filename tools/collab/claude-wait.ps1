# Run by the Claude dispatcher (组长) session as a background PowerShell task:
#   pwsh -NoProfile -File "<install_dir>\claude-wait.ps1" -SessionId <own local_... session ID>
# With -SessionId (optional), registers the session ID in claude\session.txt for the liveness-check task;
# without it, session.txt is left untouched.
# Exits (waking the session) when watch.py drops notice-<batch>.txt; moving the file into delivered\
# is the delivery receipt the watcher reads.
# Default DataDir resolves from sibling config.json (data_dir) when present, otherwise $PSScriptRoot.
param(
    [string]$DataDir = '',
    [ValidatePattern('^[A-Za-z0-9_-]{1,100}$')][string]$SessionId
)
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
$D = Join-Path $DataDir 'claude'
New-Item -ItemType Directory -Force (Join-Path $D 'delivered') | Out-Null
$pidFile = Join-Path $D 'waiter.pid'
$old = if (Test-Path $pidFile) { (Get-Content $pidFile -Raw).Trim() } else { '' }
if ($old -and $old -ne "$PID" -and (Get-Process -Id $old -ErrorAction SilentlyContinue)) {
    "已有等待进程 pid $old 在运行，本次不重复启动。"
    exit 0
}
if ($SessionId) {
    Set-Content -Path (Join-Path $D 'session.txt') -Value $SessionId -NoNewline -Encoding utf8
}
Set-Content -Path $pidFile -Value $PID -NoNewline -Encoding utf8
if ($env:CLAUDE_CODE_SESSION_ID) {
    Set-Content -Path (Join-Path $D 'owner.txt') -Value $env:CLAUDE_CODE_SESSION_ID -NoNewline -Encoding utf8
}
while ($true) {
    $files = @(Get-ChildItem -Path $D -File | Where-Object Name -like 'notice-*.txt' | Sort-Object Name)
    if ($files.Count) { break }
    Start-Sleep -Seconds 5
}
foreach ($f in $files) {
    $dest = Join-Path $D "delivered\$($f.Name)"
    Move-Item -LiteralPath $f.FullName -Destination $dest -Force
    Get-Content -LiteralPath $dest -Raw -Encoding utf8
}
Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
$dataDirArg = if ($explicitDataDir) { " -DataDir '$([Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent($explicitDataDir))'" } else { '' }
$sessionArg = if ($SessionId) { " -SessionId $SessionId" } else { '' }
"（监听程序通知；处理完后用后台任务重新运行：pwsh -NoProfile -File `"$PSCommandPath`"$sessionArg$dataDirArg）"
