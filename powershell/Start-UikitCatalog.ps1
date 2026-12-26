#Requires -Version 7.0

<#
.SYNOPSIS
The uikit catalog, driven by the PowerShell library instead of the Python one.
.DESCRIPTION
Shows every element of the framework (catalog/catalog.ui.json) with the same behaviour as
catalog/app.py. Use it to see the PowerShell library at work and as an example of its use.
Exit codes: 0 closed normally, 2 native display program missing, 1 other errors.
.PARAMETER Native
Open the native display program instead of the browser (tabs with web-only elements are left out).
.PARAMETER NoBrowser
Print the address instead of opening the browser.
.PARAMETER Port
Port to listen on. Default 0: a free one.
.PARAMETER LogPath
Log file. Default: uikit-catalog.log in the current folder.
.EXAMPLE
pwsh -NoProfile -File powershell/Start-UikitCatalog.ps1
.EXAMPLE
pwsh -NoProfile -File powershell/Start-UikitCatalog.ps1 -Native
.NOTES
Version 0.5.0
0.5.0 - menu for the region of dates and numbers (region.*)
0.4.0 - button that resets column widths, sorting and splitter position (view.reset)
0.3.0 - check run with Start and Cancel (job.start, job.cancel) instead of job.step
0.2.0 - editable cells in the devices table (device.edit)
0.1.0 - first version
#>
[CmdletBinding()]
param(
    [switch]$Native,
    [switch]$NoBrowser,
    [ValidateRange(0, 65535)][int]$Port = 0,
    [string]$LogPath = (Join-Path (Get-Location) 'uikit-catalog.log')
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path $PSScriptRoot -Parent
$catalog = Join-Path $root 'catalog'
$logRows = 100000
$logStart = [datetime]::new(2026, 1, 1)
Import-Module (Join-Path $PSScriptRoot 'uikit') -Force

function Read-JsonFile {
    param([Parameter(Mandatory)][string]$Path)
    ConvertFrom-Json -InputObject (Get-Content -LiteralPath $Path -Raw -Encoding utf8) -AsHashtable -DateKind String
}

function Test-WebOnly {
    # True if this element or one below it only exists in the web renderer.
    param($Element, [string[]]$Types)
    if ($Element['type'] -cin $Types) { return $true }
    if ($Element.Contains('children')) {
        foreach ($child in $Element['children']) { if (Test-WebOnly -Element $child -Types $Types) { return $true } }
    }
    return $false
}

function Remove-WebOnlyTab {
    param($Element, [string[]]$Types)
    if (-not $Element.Contains('children')) { return }
    if ($Element['type'] -ceq 'tabs') {
        $Element['children'] = @($Element['children'] | Where-Object { -not (Test-WebOnly -Element $_ -Types $Types) })
    }
    foreach ($child in $Element['children']) { Remove-WebOnlyTab -Element $child -Types $Types }
}

$statePath = Join-Path $catalog 'state.json'
$cancelFile = Join-Path ([System.IO.Path]::GetTempPath()) "uikit-catalog-$PID.cancel"
$document = $null
$renderer = 'web'
if ($Native) {
    $renderer = 'native'
    $document = Read-JsonFile (Join-Path $catalog 'catalog.ui.json')
    $schema = Read-JsonFile (Join-Path $root 'schema' 'template.schema.json')
    $webOnly = @($schema['$defs'].Values | Where-Object { $_.Contains('x-target') -and $_['x-target'] -eq 'web' } |
            ForEach-Object { $_['properties']['type']['const'] })
    Remove-WebOnlyTab -Element $document['root'] -Types $webOnly
}

try {
    $app = New-UikitApp -Template (Join-Path $catalog 'catalog.ui.json') -State (Read-JsonFile $statePath) -Port $Port `
        -Renderer $renderer -Document $document -LogPath $LogPath

    $app.On('about.open', { param($data, $app) $app.Set('ui.about_open', $true) })
    $app.On('about.close', { param($data, $app) $app.Set('ui.about_open', $false) })
    $app.On('app.quit', { param($data, $app) $app.Close() })
    $app.On('view.toggle_dark', { param($data, $app) $app.SetMode($(if ($app.Mode -eq 'dark') { 'light' } else { 'dark' })) })
    $app.On('lang.de', { param($data, $app) $app.SetLang('de') })
    $app.On('lang.en', { param($data, $app) $app.SetLang('en') })
    $app.On('region.device', { param($data, $app) $app.SetRegion('') })
    $app.On('region.de', { param($data, $app) $app.SetRegion('de-DE') })
    $app.On('region.ch', { param($data, $app) $app.SetRegion('de-CH') })
    $app.On('region.us', { param($data, $app) $app.SetRegion('en-US') })
    $app.On('region.iso', { param($data, $app) $app.SetRegion('iso') })
    $app.On('demo.notify', { param($data, $app) $app.Notify('@msg.hello', 'info') })
    $app.On('form.save', { param($data, $app) $app.Notify('@msg.saved', 'success') })   # only arrives if all inputs are valid
    $app.On('form.delete', { param($data, $app) $app.Notify('@msg.deleted', 'warning') })
    $app.On('form.reset', { param($data, $app) $app.Set('form', (Read-JsonFile $statePath)['form']) })
    $app.On('data.reload', {
            param($data, $app)
            $devices = $app.Get('devices')
            foreach ($device in $devices) { $device['ms'] = if ($device['state'] -eq 'online') { Get-Random -Minimum 1 -Maximum 41 } else { $null } }
            $app.Update([ordered]@{ devices = $devices; 'status.message' = "reloaded $(Get-Date -Format 'HH:mm:ss')" })
        })
    $app.On('device.sort', {
            param($data, $app)
            $key = if ($data['dir'] -in 'asc', 'desc') { $data['key'] } else { 'id' }
            $sorted = @($app.Get('devices') | Sort-Object -Property { $_[$key] } -Descending:($data['dir'] -eq 'desc'))
            $app.Set('devices', $sorted)
        })
    $app.On('view.reset', {   # the window sends no on_sort for this: put the rows back as well
            param($data, $app)
            $app.Update([ordered]@{ 'me.view' = @{}; devices = @($app.Get('devices') | Sort-Object -Property { $_['id'] }) })
        })
    $app.On('device.edit', {  # a cell writes nothing itself: check key and value here, whatever is not stored keeps its old value
            param($data, $app)
            $key, $value = $data['key'], $data['value']
            if (-not (($key -ceq 'watch' -and $value -is [bool]) -or ($key -ceq 'note' -and $value -is [string]))) { return }
            $devices = $app.Get('devices')
            foreach ($device in $devices) { if ($device['id'] -eq $data['row_key']) { $device[$key] = $value } }
            $app.Set('devices', $devices)
        })
    # a long run: the script knows nothing of uikit and runs in its own process
    $app.On('job.start', {
            param($data, $app)
            $params = @{ StatePath = $statePath; CancelFile = $cancelFile }
            $null = $app.StartRun('job', (Join-Path $PSScriptRoot 'examples' 'Test-DemoDevice.ps1'), $params, $cancelFile)
        })
    $app.On('job.cancel', { param($data, $app) $null = $app.CancelRun('job') })
    # 100,000 rows that exist only as a formula: the renderer never gets more than it shows
    $app.Rows('log', {
            param($offset, $count, $sort)
            $descending = $null -ne $sort -and $sort['dir'] -eq 'desc'
            $rows = [System.Collections.Generic.List[object]]::new()
            for ($i = $offset; $i -lt [Math]::Min($offset + $count, $logRows); $i++) {
                $nr = if ($descending) { $logRows - $i } else { $i + 1 }
                $rows.Add([ordered]@{ nr = $nr; time = $logStart.AddSeconds(37 * $nr).ToString('yyyy-MM-dd HH:mm:ss'); text = "log entry $nr" })
            }
            @{ total = $logRows; rows = $rows }
        })
    # selections, tab changes, ...: just show what arrived
    $app.On('*', {
            param($name, $data, $app)
            $app.Set('status.message', $(if ($data.Count -gt 0) { "$name $(ConvertTo-Json -InputObject $data -Compress)" } else { $name }))
        })

    $app.Run(-not $NoBrowser)
} catch {
    Write-Host "ERROR: $($_ | Out-String)$($_.ScriptStackTrace)" -ForegroundColor Red
    if ("$_" -match 'native display program not found') { exit 2 }
    exit 1
}
exit 0
