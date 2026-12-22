#Requires -Version 7.0

<#
.SYNOPSIS
Browser GUI for Get-DemoReport.ps1: a start form, progress, live log and result, built with uikit.
.DESCRIPTION
Example of a GUI for an existing script that stays unchanged: the form collects the parameters,
Start runs the script in its own process (always -Modus Automatic: such a run cannot ask), and
uikit shows its log lines (information and error stream), its Write-Progress and its exit code.
Without debug mode the GUI asks once before the start. Cancel creates DemoReport.cancel in the
output folder; the script stops after the current item and writes its pending file. If it has not
ended 10 s later, it is stopped hard. End the GUI with Ctrl+C in the console; a running script is
cancelled in the same way first.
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
Version 0.2.0
0.2.0 - uses StartRun and CancelRun of the library instead of own code for the job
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

function New-DemoReportUi {
    # The uikit application with its handlers; nothing is started yet.
    param([int]$Port = 0, [string]$LogPath)
    $state = @{
        form = @{ site_url = ''; debug = $true; output = (Get-Location).Path }
        run = @{ running = $false; phase = ''; percent = 0; status = 'Not started'; log = @(); last = $null; result = ''; exit_code = $null }
        ui = @{ confirm = $false }
    }
    $app = New-UikitApp -Template (Join-Path $PSScriptRoot 'demo-report.ui.json') -State $state -Port $Port -LogPath $LogPath
    $app.On('run.start', {
            param($data, $app)
            if ($app.Get('form.debug')) { Start-DemoReport $app } else { $app.Set('ui.confirm', $true) }
        })
    $app.On('confirm.yes', { param($data, $app) $app.Set('ui.confirm', $false); Start-DemoReport $app })
    $app.On('confirm.no', { param($data, $app) $app.Set('ui.confirm', $false) })
    $app.On('run.cancel', { param($data, $app) $app.CancelRun('run') })
    $app
}

function Start-DemoReport {
    param($App)
    $folder = $App.Get('form.output')
    $params = @{ SiteUrl = $App.Get('form.site_url'); Modus = 'Automatic'; DebugMode = [bool]$App.Get('form.debug'); OutputFolder = $folder }
    $null = $App.StartRun('run', $script:ReportScript, $params, (Join-Path $folder 'DemoReport.cancel'))
}

if ($MyInvocation.InvocationName -eq '.') { return }   # dot-sourced: functions only

try {
    $app = New-DemoReportUi -Port $Port -LogPath $LogPath
    Write-Host 'End with Ctrl+C.'
    $app.Run(-not $NoBrowser)
} catch {
    Write-Host "ERROR: $($_ | Out-String)$($_.ScriptStackTrace)" -ForegroundColor Red
    exit 1
}
exit 0
