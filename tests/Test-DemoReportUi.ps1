#Requires -Version 7.0

<#
.SYNOPSIS
Self-test of the demo GUI for an existing script (powershell/examples/Start-DemoReportUi.ps1).
.DESCRIPTION
Runs without a browser: the GUI functions are dot-sourced, the events are sent straight to the
handlers, and Step picks up the run as in the real GUI. Checks a full dry run (log, progress, CSV,
result) and a cancelled real run (confirmation, pending file). What the library does with scripts
that fail or do not react to a cancel is tested in Test-UikitPowerShell.ps1.
Exit code 0: all checks passed; 1: at least one failed.
.EXAMPLE
pwsh -NoProfile -File tests/Test-DemoReportUi.ps1
.NOTES
Version 0.2.0
0.2.0 - the GUI uses the runs of the library
0.1.0 - first version
#>
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path $PSScriptRoot -Parent
. (Join-Path $root 'powershell' 'examples' 'Start-DemoReportUi.ps1')
$tmp = if ($env:TMPDIR) { $env:TMPDIR } else { [System.IO.Path]::GetTempPath() }
$base = Join-Path $tmp "uikit_demo_ui_$PID"
$app = $null
$script:failed = 0
$script:checks = 0

function Assert-True {
    param([bool]$Condition, [string]$Name)
    $script:checks++
    if (-not $Condition) { $script:failed++; Write-Host "FAIL $Name" -ForegroundColor Red }
}

function Send-Event {
    param($App, [string]$Name)
    $null = & $App.Handlers[$Name] @{} $App
}

function Wait-RunEnd {
    # Steps the application until the run is over: returns every status seen while running.
    param($App, [scriptblock]$While)
    $seen = [System.Collections.Generic.List[string]]::new()
    $end = [DateTime]::UtcNow.AddSeconds(60)
    while ($App.Get('run.running')) {
        if ([DateTime]::UtcNow -gt $end) { throw 'timeout: the run did not end' }
        $App.Step(200)
        $seen.Add($App.Get('run.status'))
        if ($While) { & $While }
    }
    $seen
}

try {
    $app = New-DemoReportUi -LogPath (Join-Path $tmp 'uikit_demo_ui_test.log')
    $null = $app.Start()

    # 1: dry run to the end
    $out1 = Join-Path $base 'dry'
    $app.Update([ordered]@{ 'form.site_url' = 'https://contoso.example/sites/hr'; 'form.output' = $out1; 'form.debug' = $true })
    Send-Event $app 'run.start'
    Assert-True ($app.Get('run.running')) 'dry run: started at once, no confirmation'
    Assert-True (-not $app.Get('ui.confirm')) 'dry run: no confirmation dialog'
    $seen = Wait-RunEnd $app
    Assert-True (@($seen | Where-Object { $_ -like 'Item *' }).Count -gt 0) 'dry run: progress status from Write-Progress arrived'
    Assert-True ($app.Get('run.phase') -eq 'done') "dry run: phase done (got '$($app.Get('run.phase'))', result '$($app.Get('run.result'))')"
    Assert-True ($app.Get('run.percent') -eq 100) 'dry run: 100 percent'
    $lines = @($app.Get('run.log') | ForEach-Object { $_['line'] })
    Assert-True (@($lines | Where-Object { $_ -like '*Item 050: WouldDelete*' }).Count -eq 1) 'dry run: log lines from Write-Host arrived'
    Assert-True ($app.Get('run.last') -eq @($app.Get('run.log'))[-1]['nr']) 'dry run: newest log line selected'
    $csv = @(Get-ChildItem -LiteralPath $out1 -Filter 'DemoReport_hr_*.csv' | Where-Object { $_.Name -notlike '*Pending*' })
    Assert-True ($csv.Count -eq 1) 'dry run: one report CSV'
    if ($csv.Count -eq 1) {
        Assert-True ($app.Get('run.result') -eq $csv[0].FullName) 'dry run: result names the CSV'
        $rows = @(Import-Csv -LiteralPath $csv[0].FullName -Delimiter ';')
        Assert-True ($rows.Count -eq 50 -and $rows[0].Action -eq 'WouldDelete') 'dry run: 50 rows, nothing deleted'
    }
    Assert-True (-not (Test-Path (Join-Path $out1 'DemoReport_hr_Pending.csv'))) 'dry run: no pending file'

    # 2: real run asks first, then is cancelled
    $out2 = Join-Path $base 'real'
    $app.Update([ordered]@{ 'form.output' = $out2; 'form.debug' = $false })
    Send-Event $app 'run.start'
    Assert-True ($app.Get('ui.confirm') -and -not $app.Get('run.running')) 'real run: asks before the start'
    Send-Event $app 'confirm.no'
    Assert-True (-not $app.Get('ui.confirm') -and -not $app.Get('run.running')) 'real run: Back starts nothing'
    Send-Event $app 'run.start'
    Send-Event $app 'confirm.yes'
    Assert-True ($app.Get('run.running')) 'real run: started after Run'
    $null = Wait-RunEnd $app {
        if ($app.Get('run.phase') -eq 'running' -and $app.Get('run.percent') -gt 10) { Send-Event $app 'run.cancel' }
    }
    Assert-True ($app.Get('run.phase') -eq 'cancelled') "cancel: phase cancelled (got '$($app.Get('run.phase'))', result '$($app.Get('run.result'))')"
    $pending = Join-Path $out2 'DemoReport_hr_Pending.csv'
    Assert-True (Test-Path -LiteralPath $pending) 'cancel: pending file written'
    if (Test-Path -LiteralPath $pending) {
        $left = @(Import-Csv -LiteralPath $pending -Delimiter ';').Count
        Assert-True ($left -gt 0 -and $left -lt 50) "cancel: part of the items pending (got $left)"
    }
    Assert-True (-not (Test-Path (Join-Path $out2 'DemoReport.cancel'))) 'cancel: cancel file removed'
    Assert-True ($app.Runs.Count -eq 0) 'cancel: run cleaned up'
} catch {
    $script:failed++
    Write-Host "ERROR: $($_ | Out-String)$($_.ScriptStackTrace)" -ForegroundColor Red
} finally {
    if ($app) { $app.Close() }
    if (Test-Path -LiteralPath $base) { Remove-Item -LiteralPath $base -Recurse -Force }
}

Write-Host "$($script:checks - $script:failed) of $($script:checks) checks passed"
if ($script:failed -gt 0) { exit 1 }
exit 0
