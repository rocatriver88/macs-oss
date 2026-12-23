# Run by the on-duty first-mate (大副) session as a background PowerShell task:
#   pwsh -NoProfile -File "<install_dir>\first-mate-wait.ps1" -SessionId <own local_... session ID>
# Registers the session ID (watch.py delivers only while it equals the on-duty first mate in the duty issue),
# then exits (waking the session) when watch.py drops notice-<batch>.txt addressed to this session;
# moving the file into delivered\ is the delivery receipt the watcher reads.
# Default DataDir resolves from sibling config.json (data_dir) when present, otherwise $PSScriptRoot.
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9_-]{1,100}$')][string]$SessionId,
    [string]$DataDir = ''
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
$D = Join-Path $DataDir 'first-mate'
$pidFile = Join-Path $D 'waiter.pid'
$sessionFile = Join-Path $D 'session.txt'
$onDutyFile = Join-Path $D 'on-duty.txt'
$strictUtf8 = [Text.UTF8Encoding]::new($false, $true)

function Exit-IfOffDuty {
    if (-not (Test-Path -LiteralPath $onDutyFile)) { return }
    try {
        $rawBytes = [IO.File]::ReadAllBytes($onDutyFile)
        if ($rawBytes -contains 0) { return }
        if ($rawBytes.Length -ge 3 -and $rawBytes[0] -eq 0xEF -and $rawBytes[1] -eq 0xBB -and $rawBytes[2] -eq 0xBF) {
            $rawText = $strictUtf8.GetString($rawBytes, 3, $rawBytes.Length - 3)
        } else {
            $rawText = $strictUtf8.GetString($rawBytes)
        }
        if ($rawText.IndexOf([char]0xFFFD) -ge 0) { return }
    } catch {
        # Corrupted encoding: do not treat unreadable bytes as a valid identity.
        return
    }
    $dutyLines = @($rawText -split "`r?`n")
    $dutySession = if ($dutyLines.Count -ge 1) { ([string]$dutyLines[0]).Trim() } else { '' }
    if ($dutySession -notmatch '^[A-Za-z0-9_-]{1,100}$') { return }
    if ($dutySession -ne $SessionId) {
        $dutyWho = if ($dutyLines.Count -ge 2 -and ([string]$dutyLines[1]).Trim()) { ([string]$dutyLines[1]).Trim() } else { $dutySession }
        if ((Test-Path -LiteralPath $pidFile) -and ((Get-Content -LiteralPath $pidFile -Raw -ErrorAction SilentlyContinue) -replace '\s','') -eq "$PID") {
            Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
        }
        "已改由 $dutyWho 在岗，不要处理任何单，等交接"
        exit 0
    }
}

function Test-NoticeForSelf([string]$Path) {
    try {
        $lines = @(Get-Content -LiteralPath $Path -Encoding utf8 -ErrorAction Stop)
    } catch {
        return $false
    }
    $recipient = ''
    foreach ($line in $lines) {
        $trimmed = ([string]$line).Trim()
        if ($trimmed.StartsWith('收件大副：')) {
            $recipient = $trimmed.Substring('收件大副：'.Length).Trim()
        }
    }
    if (-not $recipient) { return $true }
    return ($recipient -eq $SessionId)
}

Exit-IfOffDuty
New-Item -ItemType Directory -Force (Join-Path $D 'delivered') | Out-Null
$old = if (Test-Path $pidFile) { (Get-Content $pidFile -Raw).Trim() } else { '' }
if ($old -and $old -ne "$PID" -and (Get-Process -Id $old -ErrorAction SilentlyContinue)) {
    $owner = if (Test-Path $sessionFile) { (Get-Content $sessionFile -Raw).Trim() } else { '-' }
    "已有等待进程 pid $old 在运行（登记会话 $owner），本次不重复启动。"
    exit 0
}
Set-Content -Path $sessionFile -Value $SessionId -NoNewline -Encoding utf8
Set-Content -Path $pidFile -Value $PID -NoNewline -Encoding utf8
if ($env:CLAUDE_CODE_SESSION_ID) {
    Set-Content -Path (Join-Path $D 'owner.txt') -Value $env:CLAUDE_CODE_SESSION_ID -NoNewline -Encoding utf8
}
while ($true) {
    Exit-IfOffDuty
    $files = @(Get-ChildItem -Path $D -File | Where-Object { $_.Name -like 'notice-*.txt' -and (Test-NoticeForSelf $_.FullName) } | Sort-Object Name)
    if ($files.Count) { break }
    Start-Sleep -Seconds 5
}
$taken = 0
foreach ($f in $files) {
    Exit-IfOffDuty
    if (-not (Test-Path -LiteralPath $f.FullName) -or -not (Test-NoticeForSelf $f.FullName)) { continue }
    $dest = Join-Path $D "delivered\$($f.Name)"
    Move-Item -LiteralPath $f.FullName -Destination $dest -Force
    Get-Content -LiteralPath $dest -Raw -Encoding utf8
    $taken++
}
Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
if ($taken -gt 0) {
    $dataDirArg = if ($explicitDataDir) { " -DataDir '$([Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent($explicitDataDir))'" } else { '' }
    "（监听程序通知；处理完后用后台任务重新运行：pwsh -NoProfile -File `"$PSCommandPath`" -SessionId $SessionId$dataDirArg）"
}
