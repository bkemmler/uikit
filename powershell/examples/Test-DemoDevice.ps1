#Requires -Version 7.0

<#
.SYNOPSIS
Pretends to check a list of devices; the long run of the PowerShell catalog.
.DESCRIPTION
An ordinary script that knows nothing of uikit: it reads the devices from a JSON file, reports with
Write-Progress and Write-Host and returns "<online>/<all>". Nothing is contacted or written.
Exit codes: 0 done or cancelled, 1 error.
.PARAMETER StatePath
JSON file with a list "devices" of objects with name and state, e.g. catalog/state.json.
.PARAMETER CancelFile
If this file appears, the script stops before the next device.
.EXAMPLE
pwsh -NoProfile -File powershell/examples/Test-DemoDevice.ps1 -StatePath catalog/state.json
.NOTES
Version 0.1.0
0.1.0 - first version
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$StatePath,
    [string]$CancelFile
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$devices = @((Get-Content -LiteralPath $StatePath -Raw -Encoding utf8 | ConvertFrom-Json).devices)
$online = 0
$done = 0
Start-Sleep -Seconds 1   # no progress yet: the bar shows "duration unknown"
foreach ($device in $devices) {
    if ($CancelFile -and (Test-Path -LiteralPath $CancelFile)) { break }
    $done++
    Write-Progress -Activity 'Check' -Status $device.name -PercentComplete (100 * $done / $devices.Count)
    Write-Host "$($device.name): $($device.state)"
    if ($device.state -eq 'online') { $online++ }
    Start-Sleep -Milliseconds 100
}
"$online/$($devices.Count)"
exit 0
