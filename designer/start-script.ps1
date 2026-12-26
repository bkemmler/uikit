#Requires -Version 7.5

<#
.SYNOPSIS
Starts the window __NAME__, built with uikit.
.DESCRIPTION
Shows the template next to this script and answers its events. The uikit designer wrote this file
once with a function for every event; from now on it is yours, the designer never changes it.
The window starts with the test data of the designer. End it with Ctrl+C in the console.
Exit codes: 0 ended normally, 1 error, 2 the uikit library was not found.
.PARAMETER NoBrowser
Print the address instead of opening the browser.
.PARAMETER Port
Port to listen on. Default 0: a free one.
.PARAMETER LogPath
Log file. Default: __NAME__.log in the current folder.
.EXAMPLE
pwsh -NoProfile -File ./Start-__NAME__.ps1
.NOTES
Version 0.1.0
0.1.0 - written by the uikit designer
#>
[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [ValidateRange(0, 65535)][int]$Port = 0,
    [string]$LogPath = (Join-Path (Get-Location) '__NAME__.log')
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$library = '__LIBRARY__'   # seen from the folder of this script; adjust it if you move the script
if (-not [System.IO.Path]::IsPathRooted($library)) { $library = Join-Path $PSScriptRoot $library }
if (-not (Test-Path -LiteralPath $library)) {
    Write-Host "ERROR: the uikit library was not found: $library" -ForegroundColor Red
    exit 2
}

try {
    Import-Module $library -Force

    # The data the window starts with. Replace the test data by your own, e.g. $state.items = @(...)
    $state = @{}
    $statePath = Join-Path $PSScriptRoot '__STATE__'
    if (Test-Path -LiteralPath $statePath) {
        $state = ConvertFrom-Json -InputObject (Get-Content -LiteralPath $statePath -Raw -Encoding utf8) -AsHashtable -DateKind String
    }

    # Dates and numbers appear as the computer of the viewer writes them. For a fixed region add e.g. -Region de-DE
    $app = New-UikitApp -Template (Join-Path $PSScriptRoot '__TEMPLATE__') -State $state -Port $Port -LogPath $LogPath

    # One function per event. Useful in there: $app.Get('path'), $app.Set('path', $value),
    # $app.Notify('text', 'success'), $app.Close(). $data holds what the event brings along.

__FUNCTIONS__

    Write-Host 'End with Ctrl+C.'
    $app.Run(-not $NoBrowser)
} catch {
    Write-Host "ERROR: $($_ | Out-String)$($_.ScriptStackTrace)" -ForegroundColor Red
    exit 1
}
exit 0
