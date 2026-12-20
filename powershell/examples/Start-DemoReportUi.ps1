#Requires -Version 7.0

<#
.SYNOPSIS
Browser GUI for Get-DemoReport.ps1: a start form, progress, live log and result, built with uikit.
.DESCRIPTION
Example of a GUI for an existing script that stays unchanged: the form collects the parameters,
Start runs the script with Start-Job in its own process (always -Modus Automatic: a job cannot
ask), and a loop around the uikit application picks up its log lines (information and error
stream) and its Write-Progress records. Without debug mode the GUI asks once before the start.
Cancel creates DemoReport.cancel in the output folder; the script stops after the current item
and writes its pending file. If it has not ended 10 s later, the job is stopped hard.
End the GUI with Ctrl+C in the console; a running job is stopped then.
Exit codes: 0 ended normally, 1 error.
.PARAMETER NoBrowser
Print the address instead of opening the browser.
.PARAMETER Port
Port to listen on. Default 0: a free one.
.PARAMETER LogPath
Log file of the GUI. Default: DemoReportUi.log in the current folder. The script writes its own log.
.EXAMPLE
pwsh -NoProfile -File powershell/examples/Start-DemoReportUi.ps1
.NOTES
Version 0.1.0
0.1.0 - first version
Dot-source it to get the functions without starting the GUI (the self-test does that).
#>
[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [ValidateRange(0, 65535)][int]$Port = 0,
    [string]$LogPath = (Join-Path (Get-Location) 'DemoReportUi.log')
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Import-Module (Join-Path (Split-Path $PSScriptRoot -Parent) 'uikit') -Force
$script:ReportScript = Join-Path $PSScriptRoot 'Get-DemoReport.ps1'
$script:MaxLogLines = 200
$script:CancelGraceSeconds = 10
$script:Run = $null   # the running job and what was read from it so far

function Write-Log {
    # One line to the console and to the GUI's log file.
    param([Parameter(Mandatory)][string]$Message, [ValidateSet('INFO', 'WARN', 'ERROR')][string]$Level = 'INFO', [string]$Path)
    $line = '{0} [{1}] demo-report-ui: {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    Write-Host $line -ForegroundColor (@{ INFO = 'Gray'; WARN = 'Yellow'; ERROR = 'Red' }[$Level])
    if ($Path) { Add-Content -LiteralPath $Path -Value $line -Encoding utf8 }
}

function New-DemoReportUi {
    # The uikit application with its handlers; nothing is started yet.
    param([int]$Port = 0, [string]$LogPath)
    $state = @{
        form = @{ site_url = ''; debug = $true; output = (Get-Location).Path }
        run = @{ running = $false; percent = 0; status = 'Not started'; log = @(); last = $null; result = '' }
        ui = @{ confirm = $false }
    }
    $app = New-UikitApp -Template (Join-Path $PSScriptRoot 'demo-report.ui.json') -State $state -Port $Port -LogPath $LogPath
    $app.On('run.start', {
            param($data, $app)
            if ($app.Get('form.debug')) { Start-DemoReportJob $app } else { $app.Set('ui.confirm', $true) }
        })
    $app.On('confirm.yes', { param($data, $app) $app.Set('ui.confirm', $false); Start-DemoReportJob $app })
    $app.On('confirm.no', { param($data, $app) $app.Set('ui.confirm', $false) })
    $app.On('run.cancel', { param($data, $app) Stop-DemoReportJob $app })
    $app
}

function Add-DemoReportLog {
    param($App, [string[]]$Lines)
    if ($Lines.Count -eq 0) { return }
    $log = [System.Collections.Generic.List[object]]::new()
    foreach ($row in @($App.Get('run.log'))) { $log.Add($row) }
    $nr = if ($log.Count -gt 0) { $log[$log.Count - 1]['nr'] } else { 0 }
    foreach ($line in $Lines) { $nr++; $log.Add(@{ nr = $nr; line = $line }) }
    if ($log.Count -gt $script:MaxLogLines) { $log.RemoveRange(0, $log.Count - $script:MaxLogLines) }
    $App.Update([ordered]@{ 'run.log' = @($log); 'run.last' = $nr })   # selecting the newest line scrolls it into view
}

function Start-DemoReportJob {
    param($App)
    if ($null -ne $script:Run) { return }
    $folder = $App.Get('form.output')
    $cancel = Join-Path $folder 'DemoReport.cancel'
    if (Test-Path -LiteralPath $cancel) { Remove-Item -LiteralPath $cancel }
    $params = @{ SiteUrl = $App.Get('form.site_url'); Modus = 'Automatic'; DebugMode = [bool]$App.Get('form.debug'); OutputFolder = $folder }
    $job = Start-Job -ArgumentList $script:ReportScript, $params -ScriptBlock {
        param($path, $params)
        $out = & $path @params
        [pscustomobject]@{ Report = @($out)[-1]; ExitCode = $LASTEXITCODE }
    }
    $script:Run = @{ Job = $job; Info = 0; Errors = 0; Cancel = $cancel; CancelAt = $null }
    $App.Update([ordered]@{ 'run.running' = $true; 'run.percent' = 0; 'run.status' = 'Starting'; 'run.log' = @(); 'run.last' = $null; 'run.result' = '' })
    Write-Log "started $($script:ReportScript) for $($params.SiteUrl), DebugMode $($params.DebugMode)" -Path $App.LogPath
}

function Stop-DemoReportJob {
    param($App)
    if ($null -eq $script:Run -or $null -ne $script:Run.CancelAt) { return }
    $null = New-Item -ItemType File -Path $script:Run.Cancel -Force
    $script:Run.CancelAt = [DateTime]::UtcNow
    $App.Set('run.status', 'Cancelling after the current item')
    Write-Log 'cancel requested' -Path $App.LogPath
}

function Update-DemoReportRun {
    # Called after every Step: copies new log lines and progress into the state, ends the run.
    param($App)
    if ($null -eq $script:Run) { return }
    $job = $script:Run.Job
    $child = $job.ChildJobs[0]
    $lines = [System.Collections.Generic.List[string]]::new()
    for (; $script:Run.Info -lt $child.Information.Count; $script:Run.Info++) { $lines.Add("$($child.Information[$script:Run.Info].MessageData)") }
    for (; $script:Run.Errors -lt $child.Error.Count; $script:Run.Errors++) { $lines.Add("ERROR: $($child.Error[$script:Run.Errors])") }
    Add-DemoReportLog $App $lines
    if ($child.Progress.Count -gt 0) {
        $last = $child.Progress[$child.Progress.Count - 1]
        if ($last.RecordType -ne 'Completed' -and $null -eq $script:Run.CancelAt) {
            $App.Update([ordered]@{ 'run.percent' = [Math]::Max(0, $last.PercentComplete); 'run.status' = $last.StatusDescription })
        }
    }
    if ($job.State -eq 'Running' -and $null -ne $script:Run.CancelAt -and
        ([DateTime]::UtcNow - $script:Run.CancelAt).TotalSeconds -gt $script:CancelGraceSeconds) {
        Write-Log "no reaction to the cancel file after $($script:CancelGraceSeconds) s: stopping the job" -Level WARN -Path $App.LogPath
        Stop-Job -Job $job
    }
    if ($job.State -notin 'Completed', 'Failed', 'Stopped') { return }

    $outcome = $null
    try { $outcome = @(Receive-Job -Job $job -ErrorAction Stop)[-1] } catch { Add-DemoReportLog $App @("ERROR: $($_.Exception.Message)") }
    $cancelled = $null -ne $script:Run.CancelAt
    $percent = $App.Get('run.percent')
    if ($job.State -eq 'Stopped') {
        $status, $result = 'Stopped', 'Stopped hard after cancel; the pending file may be missing.'
    } elseif ($null -eq $outcome) {
        $status, $result = 'Failed', 'Failed: see the log.'
    } elseif ($outcome.ExitCode -ne 0) {
        $status, $result = 'Failed', "Failed with exit code $($outcome.ExitCode): see the log."
    } elseif ($cancelled) {
        $status, $result = 'Cancelled', "Cancelled. Report so far: $($outcome.Report). What is left is in the pending file."
    } else {
        $status, $result, $percent = 'Done', "Done. Report: $($outcome.Report)", 100
    }
    Remove-Job -Job $job -Force
    $script:Run = $null
    $App.Update([ordered]@{ 'run.running' = $false; 'run.percent' = $percent; 'run.status' = $status; 'run.result' = $result })
    Write-Log "run ended: $result" -Path $App.LogPath
}

if ($MyInvocation.InvocationName -eq '.') { return }   # dot-sourced: functions only

$app = $null
try {
    $app = New-DemoReportUi -Port $Port -LogPath $LogPath
    $null = $app.Start()
    $full = "$($app.Url)#token=$($app.Token)"
    $opened = $false
    if (-not $NoBrowser) {
        try { Start-Process $full; $opened = $true } catch { Write-Log "cannot open the browser: $($_.Exception.Message)" -Level WARN -Path $LogPath }
    }
    if (-not $opened) { Write-Host "Open in the browser: $full" }   # not via the log: the address contains the token
    Write-Host 'End with Ctrl+C.'
    while (-not $app.Stopped) {
        $app.Step(200)
        Update-DemoReportRun $app
    }
} catch {
    Write-Host "ERROR: $($_ | Out-String)$($_.ScriptStackTrace)" -ForegroundColor Red
    exit 1
} finally {
    if ($null -ne $script:Run) { Stop-Job -Job $script:Run.Job; Remove-Job -Job $script:Run.Job -Force }
    if ($null -ne $app) { $app.Close() }
}
exit 0
