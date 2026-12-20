#Requires -Version 7.0

<#
.SYNOPSIS
Demo report script in the usual shape of a report or clean-up script; example for Start-DemoReportUi.ps1.
.DESCRIPTION
Walks through 50 made-up items of a site, "deletes" each one (only logs it with -DebugMode) and
writes a CSV report. It talks to no service: it only shows the parts a GUI has to cope with -
Write-Log to console and log file, Write-Progress, a cancel file checked in the loop, a pending
file written in finally, and exit codes.
Exit codes: 0 done (also after a cancel, see the pending file), 2 output folder cannot be created,
1 other errors.
.PARAMETER SiteUrl
URL of the site (made up; only used in names and the report).
.PARAMETER Modus
Manual (default): asks once before changing anything. Automatic: no questions (needed in a job or GUI).
.PARAMETER DebugMode
Dry run: logs what would be deleted, changes nothing.
.PARAMETER OutputFolder
Folder for report, log, pending and cancel file. Default: the current folder. Created if missing.
.EXAMPLE
pwsh -NoProfile -File powershell/examples/Get-DemoReport.ps1 -SiteUrl https://contoso.sharepoint.com/sites/hr -DebugMode
.NOTES
Version 0.1.0
0.1.0 - first version
Cancel: create DemoReport.cancel in the output folder; the script stops after the current item.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^https://')][string]$SiteUrl,
    [ValidateSet('Manual', 'Automatic')][string]$Modus = 'Manual',
    [switch]$DebugMode,
    [string]$OutputFolder = (Get-Location).Path
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$site = ($SiteUrl.TrimEnd('/') -split '/')[-1] -replace '[^A-Za-z0-9_-]', '_'
try {
    $OutputFolder = (New-Item -ItemType Directory -Path $OutputFolder -Force).FullName   # full path in log and output
} catch {
    Write-Host "ERROR: cannot create output folder '$OutputFolder': $($_.Exception.Message)" -ForegroundColor Red
    exit 2
}
$logPath = Join-Path $OutputFolder "DemoReport_${site}_Log_$stamp.txt"
$reportPath = Join-Path $OutputFolder "DemoReport_${site}_$stamp.csv"
$pendingPath = Join-Path $OutputFolder "DemoReport_${site}_Pending.csv"
$cancelPath = Join-Path $OutputFolder 'DemoReport.cancel'

function Write-Log {
    # One line to the console (information stream, so a job or GUI sees it) and to the log file.
    param([Parameter(Mandatory)][string]$Message, [ValidateSet('INFO', 'WARN', 'ERROR')][string]$Level = 'INFO')
    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    Write-Host $line -ForegroundColor (@{ INFO = 'Gray'; WARN = 'Yellow'; ERROR = 'Red' }[$Level])
    Add-Content -LiteralPath $logPath -Value $line -Encoding utf8
}

$items = 1..50 | ForEach-Object { [pscustomobject]@{ Id = $_; Name = 'Item {0:000}' -f $_ } }
$rows = [System.Collections.Generic.List[object]]::new()
$done = 0
$exitCode = 0
try {
    Write-Log "Start: $SiteUrl, Modus $Modus, DebugMode $([bool]$DebugMode), output $OutputFolder"
    if ($Modus -eq 'Manual' -and -not $DebugMode) {
        if ((Read-Host "Delete $($items.Count) items on $SiteUrl? (y/n)") -ne 'y') { Write-Log 'Stopped by the user before any change' 'WARN'; exit 0 }
    }
    foreach ($item in $items) {
        if (Test-Path -LiteralPath $cancelPath) { Write-Log "Cancelled after $done of $($items.Count) items" 'WARN'; break }
        Write-Progress -Activity 'Demo report' -Status "$($item.Name) ($($done + 1)/$($items.Count))" -PercentComplete ([int](100 * $done / $items.Count))
        try {
            Start-Sleep -Milliseconds 100   # stands for the real work on one item
            $action = if ($DebugMode) { 'WouldDelete' } else { 'Deleted' }
            $rows.Add([pscustomobject]@{ Id = $item.Id; Name = $item.Name; Action = $action; Status = 'OK'; TimeUtc = (Get-Date).ToUniversalTime().ToString('o') })
            if ($item.Id % 10 -eq 0) { Write-Log "$($item.Name): $action" }
        } catch {
            $rows.Add([pscustomobject]@{ Id = $item.Id; Name = $item.Name; Action = 'None'; Status = "Error: $($_.Exception.Message)"; TimeUtc = (Get-Date).ToUniversalTime().ToString('o') })
            Write-Log "$($item.Name): $($_.Exception.Message)" 'ERROR'
        }
        $done++
    }
    Write-Progress -Activity 'Demo report' -Completed
    $rows | Export-Csv -LiteralPath $reportPath -Encoding utf8BOM -Delimiter ';'
    Write-Log "Report: $reportPath ($($rows.Count) rows)"
    $reportPath   # the only pipeline output: the report path, for callers such as the GUI
} catch {
    Write-Log "Run failed: $($_.Exception.Message)" 'ERROR'
    $exitCode = 1
} finally {
    # also after a cancel or Ctrl+C: what is left goes to the pending file
    # shortcut: the demo does not read it back, a real script resumes from it
    $left = @($items | Select-Object -Skip $done)
    if ($left.Count -gt 0) {
        $left | Export-Csv -LiteralPath $pendingPath -Encoding utf8BOM -Delimiter ';'
        Write-Log "Pending: $($left.Count) items in $pendingPath" 'WARN'
    } elseif (Test-Path -LiteralPath $pendingPath) {
        Remove-Item -LiteralPath $pendingPath
    }
    if (Test-Path -LiteralPath $cancelPath) { Remove-Item -LiteralPath $cancelPath }
}
exit $exitCode
