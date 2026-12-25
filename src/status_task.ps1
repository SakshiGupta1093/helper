<#
Runs /status (Claude Code, headless), or installs / removes the Windows scheduled task that
runs it every day.

    pwsh -ExecutionPolicy Bypass -File src\status_task.ps1 -Install [-Times 09:00,18:00]
    pwsh -ExecutionPolicy Bypass -File src\status_task.ps1 -Remove
    pwsh -ExecutionPolicy Bypass -File src\status_task.ps1            # one run now

Each run appends Claude's report to tracker\status\STATUS_<date>.md. The task runs only while
the user is signed in to Windows (the Gmail and Notion secrets are in her Credential Manager)
and catches up when a time was missed (laptop off or asleep). The only tools the run may use
are the project's allowed script calls in .claude\settings.json.
#>
param([switch]$Install, [switch]$Remove, [string[]]$Times = @("09:00", "18:00"))
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$TaskName = "helper status (job email)"

if ($Install) {
    $shell = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
    if (-not $shell) { $shell = "powershell.exe" }
    $action = New-ScheduledTaskAction -Execute $shell -WorkingDirectory $Root `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    $triggers = @($Times | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ })
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
    $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
        -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
        -Principal $principal -Force | Out-Null
    Write-Output "Installed '$TaskName': every day at $($Times -join ' and ')."
    return
}
if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Removed '$TaskName'."
    return
}

Set-Location $Root
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$dir = Join-Path $Root "tracker\status"
New-Item -ItemType Directory -Force $dir | Out-Null
$report = Join-Path $dir ("STATUS_{0:yyyy-MM-dd}.md" -f (Get-Date))
$started = Get-Date
$claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
if (-not $claude) { $claude = Join-Path $env:APPDATA "npm\claude.cmd" }
# Only the two scripts /status uses; nothing else may run (no browser, no web, no edits).
$allowed = @(
    "Bash(.venv/Scripts/python src/inbox.py *)", "Bash(.venv/Scripts/python src/notion.py *)",
    "PowerShell(.venv/Scripts/python src/inbox.py *)", "PowerShell(.venv/Scripts/python src/notion.py *)",
    "PowerShell(.venv\Scripts\python src\inbox.py *)", "PowerShell(.venv\Scripts\python src\notion.py *)"
)
try {
    $out = (& $claude -p "/status" --allowedTools @allowed 2>&1 | Out-String).Trim()
} catch {
    $out = "The run failed: $($_.Exception.Message)"
}
# Claude Code's note that the folder's own allow list is ignored until the folder is trusted;
# the run passes its allow list itself, so the note is only noise in the report.
$out = (($out -split "`r?`n") | Where-Object { $_ -notmatch "has not been trusted" }) -join "`n"
if (-not $out.Trim()) { $out = "(no output)" }
Add-Content -Path $report -Encoding utf8 -Value ("`n## Run {0:yyyy-MM-dd HH:mm}`n`n{1}`n" -f $started, $out)
