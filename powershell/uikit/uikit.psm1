#Requires -Version 7.0
# uikit application library for PowerShell 7 (Linux, macOS, Windows). No other module needed.
#
# The application owns the state; renderers (web page or the native display program) connect
# over WebSocket and speak the protocol in docs/protocol.md. Same scope as python/uikit/app.py.
#
#     Import-Module ./powershell/uikit
#     $app = New-UikitApp -Template main.ui.json -State @{ count = 0 }
#     $app.On('count.up', { param($data, $app) $app.Set('count', $app.Get('count') + 1) })
#     $app.Run()
#
# Version 0.10.0
# 0.10.0 - region for dates and numbers: -Region, SetRegion; long runs: formats of the columns
# 0.9.0 - long runs: StartRun hands objects of the script over as table rows, if asked to
# 0.8.0 - long runs: output and warnings of the script are in the log too
# 0.7.1 - unchanged files of the page are not sent again (ETag, status 304)
# 0.7.0 - foreign pages cannot show the window in a frame; FrameAncestors names exceptions
# 0.6.4 - the log line 'stopped' says how long each part of Close() took
# 0.6.3 - Close() ends as soon as all renderers have answered, after one second at the latest
# 0.6.2 - Close() waits until the renderers have read the end (Windows)
# 0.6.1 - an '<area>.ended' handler may call Close(); no new run starts while the application ends
# 0.6.0 - long runs: a handler named '<area>.ended' is called when a run is over
# 0.5.0 - icon (browser tab, installable without token), NotifyDesktop
# 0.4.0 - the renderer may write view (column widths, sorting, divider position)
# 0.3.0 - long runs: StartRun and CancelRun run an unchanged script in its own process
# 0.2.0 - inputs inside repeat reach the application, also in nested lists
# 0.1.0 - first version: template check, state, events, paged rows, web files, native start

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:Root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$script:Protocol = 1
$script:MaxMessage = 1MB   # renderer messages are small; anything bigger is refused
$script:MaxRows = 1000
$script:SendTimeoutMs = 5000
$script:RunLines = 200          # log lines of a long run kept in the state
$script:RunColumns = 30         # columns of the table made from the objects of a long run
$script:RunGraceSeconds = 10    # a cancelled run gets this long before it is stopped hard
$script:Mime = @{ '.html' = 'text/html'; '.js' = 'text/javascript'; '.css' = 'text/css'; '.json' = 'application/json'
    '.svg' = 'image/svg+xml'; '.png' = 'image/png'; '.woff2' = 'font/woff2'; '.md' = 'text/markdown' }

function Write-Log {
    # One line to the console and, if a path is given, to the log file.
    param(
        [Parameter(Mandatory)][string]$Message,
        [ValidateSet('INFO', 'WARN', 'ERROR')][string]$Level = 'INFO',
        [string]$Path
    )
    $line = '{0} [{1}] uikit: {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    $color = @{ INFO = 'Gray'; WARN = 'Yellow'; ERROR = 'Red' }[$Level]
    Write-Host $line -ForegroundColor $color
    if ($Path) { Add-Content -LiteralPath $Path -Value $line -Encoding utf8 }
}

function ConvertFrom-UikitJson {
    # -DateKind String: a text that looks like a date must stay text. -NoEnumerate: arrays stay arrays.
    param([Parameter(Mandatory)][string]$Json)
    ConvertFrom-Json -InputObject $Json -AsHashtable -Depth 100 -DateKind String -NoEnumerate
}

function Test-UikitType {
    param($Value, [string]$Type)
    switch ($Type) {
        'object' { return $Value -is [System.Collections.IDictionary] }
        'array' { return $Value -is [System.Collections.IList] }
        'string' { return $Value -is [string] }
        'boolean' { return $Value -is [bool] }
        'null' { return $null -eq $Value }
        'number' { return $Value -is [long] -or $Value -is [int] -or $Value -is [double] -or $Value -is [decimal] }
        'integer' { return $Value -is [long] -or $Value -is [int] -or ($Value -is [double] -and [Math]::Floor($Value) -eq $Value) }
    }
    return $false
}

# shortcut: own validator for exactly the keywords our two schemas use, a port of validate() in
# python/uikit/check.py (same messages). Test-Json is not used: it tries every branch of the
# recursive oneOf and needs about 25 seconds for the catalog template. Keep both in step.
function Test-UikitSchema {
    # Returns the problems (strings) of a value against a schema node; nothing if it is valid.
    param($Schema, $Value, $Root, [string]$Path = 'root')
    if ($Schema.Contains('$ref')) {
        $target = $Root
        foreach ($part in $Schema['$ref'].Substring(2).Split('/')) { $target = $target[$part] }
        Test-UikitSchema -Schema $target -Value $Value -Root $Root -Path $Path
    }
    if ($Schema.Contains('type')) {
        $types = @($Schema['type'])
        if (-not ($types | Where-Object { Test-UikitType -Value $Value -Type $_ })) {
            $shown = ConvertTo-Json -InputObject $Value -Compress -Depth 2 -WarningAction SilentlyContinue
            if ($shown.Length -gt 40) { $shown = $shown.Substring(0, 40) }
            "${Path}: expected $($types -join ' or '), got $shown"
            return
        }
    }
    if ($Schema.Contains('const')) {
        $const = $Schema['const']
        if (-not ($Value -is $const.GetType() -and $Value -ceq $const)) { "${Path}: must be $(ConvertTo-Json -InputObject $const -Compress)" }
    }
    if ($Schema.Contains('enum')) {
        $same = @($Schema['enum'] | Where-Object { $null -ne $_ -and $Value -is $_.GetType() -and $_ -ceq $Value })
        if ($same.Count -eq 0) { "${Path}: must be one of $($Schema['enum'] -join ', ')" }
    }
    if ($Value -is [string] -and $Schema.Contains('pattern') -and $Value -cnotmatch $Schema['pattern']) {
        "${Path}: '$Value' does not match $($Schema['pattern'])"
    }
    if (Test-UikitType -Value $Value -Type 'number') {
        if ($Schema.Contains('minimum') -and $Value -lt $Schema['minimum']) { "${Path}: $Value is below $($Schema['minimum'])" }
        if ($Schema.Contains('maximum') -and $Value -gt $Schema['maximum']) { "${Path}: $Value is above $($Schema['maximum'])" }
    }
    if ($Value -is [System.Collections.IDictionary]) {
        $props = @{}
        if ($Schema.Contains('properties')) { $props = $Schema['properties'] }
        if ($Schema.Contains('required')) {
            foreach ($name in $Schema['required']) { if (-not $Value.Contains($name)) { "${Path}: missing property '$name'" } }
        }
        $extra = $true
        if ($Schema.Contains('additionalProperties')) { $extra = $Schema['additionalProperties'] }
        foreach ($entry in $Value.GetEnumerator()) {
            if ($props.Contains($entry.Key)) { Test-UikitSchema -Schema $props[$entry.Key] -Value $entry.Value -Root $Root -Path "$Path.$($entry.Key)" }
            elseif ($extra -is [System.Collections.IDictionary]) { Test-UikitSchema -Schema $extra -Value $entry.Value -Root $Root -Path "$Path.$($entry.Key)" }
            elseif ($extra -eq $false) { "${Path}: unknown property '$($entry.Key)'" }
        }
    } elseif ($Value -is [System.Collections.IList]) {
        if ($Schema.Contains('minItems') -and $Value.Count -lt $Schema['minItems']) { "${Path}: needs at least $($Schema['minItems']) entries" }
        if ($Schema.Contains('maxItems') -and $Value.Count -gt $Schema['maxItems']) { "${Path}: at most $($Schema['maxItems']) entries allowed" }
        if ($Schema.Contains('items')) {
            for ($i = 0; $i -lt $Value.Count; $i++) { Test-UikitSchema -Schema $Schema['items'] -Value $Value[$i] -Root $Root -Path "$Path[$i]" }
        }
    }
    if ($Schema.Contains('anyOf')) {
        $close = [System.Collections.Generic.List[object]]::new()
        $fits = $false
        foreach ($branch in $Schema['anyOf']) {
            $found = @(Test-UikitSchema -Schema $branch -Value $Value -Root $Root -Path $Path)
            if ($found.Count -eq 0) { $fits = $true; break }
            # show details only if exactly one form fits the kind of value given
            if (-not ($found.Count -eq 1 -and $found[0].StartsWith("${Path}: expected"))) { $close.Add($found) }
        }
        if (-not $fits) {
            if ($close.Count -eq 1) { $close[0] } else { "${Path}: matches none of the allowed forms" }
        }
    }
    if ($Schema.Contains('oneOf')) {
        # only the discriminated form is supported: every branch has a constant "type"
        $kind = $null
        if ($Value -is [System.Collections.IDictionary]) { $kind = $Value['type'] }
        $match = $null
        foreach ($branch in $Schema['oneOf']) {
            if ($branch.Contains('$ref')) {
                $target = $Root
                foreach ($part in $branch['$ref'].Substring(2).Split('/')) { $target = $target[$part] }
                $branch = $target
            }
            if ($kind -is [string] -and $branch['properties']['type']['const'] -ceq $kind) { $match = $branch; break }
        }
        if ($null -eq $match) { "${Path}: unknown element type $(ConvertTo-Json -InputObject $kind -Compress -Depth 2 -WarningAction SilentlyContinue) here" }
        else { Test-UikitSchema -Schema $match -Value $Value -Root $Root -Path $Path }
    }
}

function Test-UikitJson {
    # Returns the problems (strings) of a JSON text against a schema file; nothing if it is valid.
    param([Parameter(Mandatory)][string]$Json, [Parameter(Mandatory)][string]$SchemaFile)
    $value = $null
    try { $value = ConvertFrom-UikitJson -Json $Json } catch { "not valid JSON: $($_.Exception.Message)"; return }
    $schema = ConvertFrom-UikitJson -Json (Get-Content -LiteralPath $SchemaFile -Raw -Encoding utf8)
    Test-UikitSchema -Schema $schema -Value $value -Root $schema
}

function Get-UikitElement {
    # Every element below (and including) this one with its path, like check.elements in Python.
    param([Parameter(Mandatory)]$Element, [string]$Path = 'root')
    [pscustomobject]@{ Element = $Element; Path = $Path }
    if ($Element -is [System.Collections.IDictionary] -and $Element.Contains('children')) {
        $i = 0
        foreach ($child in $Element['children']) {
            Get-UikitElement -Element $child -Path "$Path.children[$i]"
            $i++
        }
    }
}

function Get-UikitWritablePath {
    # State paths the renderer may change: bindings in the properties value, selected, open, view
    # (not in display-only elements such as progress).
    param($Node, [string]$Key)
    if ($Node -is [System.Collections.IDictionary]) {
        if ($Node['type'] -ceq 'progress') { return }
        if ($Node['type'] -ceq 'repeat') {
            # {.x} inside -> 'list.*.x', * = index of an existing entry
            $base = '.*'
            if ($Node['items'] -cne '{.}') { $base = $Node['items'].Substring(1, $Node['items'].Length - 2) + '.*' }
            foreach ($path in @(Get-UikitWritablePath -Node $Node['children'])) {
                if ($path -ceq '.') { $base } elseif ($path.StartsWith('.')) { $base + $path } else { $path }
            }
            return
        }
        foreach ($entry in $Node.GetEnumerator()) { Get-UikitWritablePath -Node $entry.Value -Key $entry.Key }
    } elseif ($Node -is [string]) {
        if ($Key -cin 'value', 'selected', 'open', 'view' -and $Node.Length -gt 2 -and $Node.StartsWith('{')) {
            $Node.Substring(1, $Node.Length - 2)
        }
    } elseif ($Node -is [System.Collections.IList]) {
        foreach ($item in $Node) { Get-UikitWritablePath -Node $item -Key $Key }
    }
}

function Find-UikitNative {
    <#
    .SYNOPSIS
    Path of the native display program, or nothing if it is not found.
    .DESCRIPTION
    Looks at the environment variable UIKIT_NATIVE, then at the build folder of this framework
    (native/target/release), then at PATH.
    .EXAMPLE
    Find-UikitNative
    #>
    [CmdletBinding()]
    param()
    $name = if ($IsWindows) { 'uikit-native.exe' } else { 'uikit-native' }
    $inPath = Get-Command -Name 'uikit-native' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $candidates = @($env:UIKIT_NATIVE, (Join-Path $script:Root 'native' 'target' 'release' $name))
    if ($inPath) { $candidates += $inPath.Source }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $candidate }
    }
}

class UikitProtocolError : System.Exception {
    [string]$Code
    UikitProtocolError([string]$code, [string]$message) : base($message) { $this.Code = $code }
}

class UikitConnection {
    [System.Net.WebSockets.WebSocket]$Socket
    [byte[]]$Buffer = [byte[]]::new(65536)
    [System.IO.MemoryStream]$Data = [System.IO.MemoryStream]::new()
    [object]$Task   # the pending receive
    [string]$Lang
    [bool]$Ready    # hello accepted
}

# One application window: template + state + event handlers. Create it with New-UikitApp.
# Everything runs in the calling thread: Run() (or your own loop around Step()) reads the
# messages of the renderers and calls the handlers.
class UikitApp {
    [string]$TemplatePath
    [string]$ThemePath
    [System.Collections.IDictionary]$State = @{}
    [string]$Mode = 'system'
    [string]$Lang
    [string]$Region = ''
    [string]$Address = '127.0.0.1'
    [int]$Port
    [string]$Token
    [string]$FrameAncestors = "'self'"   # who may show the page in a frame, as in Content-Security-Policy
    [string]$Renderer = 'web'
    [string]$LogPath
    [string]$Url
    [System.Collections.IDictionary]$Template
    [object]$Theme
    [System.Collections.IDictionary]$I18n = @{}
    hidden [System.Collections.Generic.Dictionary[string, scriptblock]]$Handlers = [System.Collections.Generic.Dictionary[string, scriptblock]]::new()
    hidden [System.Collections.Generic.Dictionary[string, scriptblock]]$RowProviders = [System.Collections.Generic.Dictionary[string, scriptblock]]::new()
    hidden [System.Collections.Generic.HashSet[string]]$Writable = [System.Collections.Generic.HashSet[string]]::new()
    hidden [System.Collections.Generic.List[UikitConnection]]$Conns = [System.Collections.Generic.List[UikitConnection]]::new()
    hidden [System.Net.HttpListener]$Listener
    hidden [object]$ContextTask
    hidden [bool]$Stopped
    hidden [byte[]]$Icon
    hidden [long]$IconSize
    hidden [System.Collections.Generic.Dictionary[string, hashtable]]$Runs = [System.Collections.Generic.Dictionary[string, hashtable]]::new()

    hidden [void] Log([string]$level, [string]$text) {
        Write-Log -Level $level -Message $text -Path $this.LogPath
    }

    # ---- template, theme, languages ---------------------------------------------------

    [void] Load() { $this.Load($null) }

    # (Re)read template, theme and language files; throws if they are invalid. $doc: use this
    # template (hashtable) instead of the file, e.g. a form built at run time; language files
    # are still found relative to the template path.
    [void] Load([System.Collections.IDictionary]$doc) {
        $schemaFile = Join-Path $script:Root 'schema' 'template.schema.json'
        $json = ''
        if ($null -eq $doc) { $json = Get-Content -LiteralPath $this.TemplatePath -Raw -Encoding utf8 }
        else { $json = ConvertTo-Json -InputObject $doc -Depth 100 }
        $problems = @(Test-UikitJson -Json $json -SchemaFile $schemaFile)
        $parsed = $null
        if ($problems.Count -eq 0) {
            $parsed = ConvertFrom-UikitJson -Json $json
            if ($this.Renderer -eq 'native') {
                $schema = ConvertFrom-UikitJson -Json (Get-Content -LiteralPath $schemaFile -Raw -Encoding utf8)
                $webOnly = @($schema['$defs'].Values | Where-Object { $_.Contains('x-target') -and $_['x-target'] -eq 'web' } |
                        ForEach-Object { $_['properties']['type']['const'] })
                $problems = @(Get-UikitElement -Element $parsed['root'] | Where-Object { $_.Element['type'] -cin $webOnly } |
                        ForEach-Object { "$($_.Path): element '$($_.Element['type'])' is web only" })
            }
        }
        if ($problems.Count -gt 0) { throw "$($this.TemplatePath): $($problems -join '; ')" }

        $themeJson = Get-Content -LiteralPath $this.ThemePath -Raw -Encoding utf8
        $problems = @(Test-UikitJson -Json $themeJson -SchemaFile (Join-Path $script:Root 'schema' 'theme.schema.json'))
        if ($problems.Count -gt 0) { throw "$($this.ThemePath): $($problems -join '; ')" }

        $languages = [ordered]@{}
        if ($parsed.Contains('i18n')) {
            foreach ($entry in $parsed['i18n'].GetEnumerator()) {
                $file = Join-Path (Split-Path $this.TemplatePath -Parent) $entry.Value
                $languages[$entry.Key] = ConvertFrom-UikitJson -Json (Get-Content -LiteralPath $file -Raw -Encoding utf8)
            }
        }
        $paths = [System.Collections.Generic.HashSet[string]]::new()
        foreach ($path in @(Get-UikitWritablePath -Node $parsed['root'])) { $null = $paths.Add($path) }

        $this.Template = $parsed
        $this.Theme = ConvertFrom-UikitJson -Json $themeJson
        $this.I18n = $languages
        $this.Writable = $paths
        $this.Reinit()
    }

    hidden [string] LangFor([string]$wanted) {
        $default = $this.Template['default_lang']
        foreach ($code in @($this.Lang, $wanted, $default)) {
            if ($code -and $this.I18n.Contains($code)) { return $code }
        }
        if ($default) { return $default }
        return 'en'
    }

    hidden [object] InitMessage([UikitConnection]$conn) {
        $code = $this.LangFor($conn.Lang)
        $texts = @{}
        if ($this.I18n.Contains($code)) { $texts = $this.I18n[$code] }
        $message = [ordered]@{ type = 'init'; protocol = $script:Protocol; template = $this.Template; theme = $this.Theme
            mode = $this.Mode; lang = $code; i18n = $texts; state = $this.State }
        if ($this.Region) { $message['region'] = $this.Region }
        return $message
    }

    hidden [void] Reinit() {
        foreach ($conn in $this.Conns.ToArray()) {
            if ($conn.Ready) { $this.Send($conn, $this.InitMessage($conn)) }
        }
    }

    # Switch all connected renderers to this language.
    [void] SetLang([string]$lang) {
        if (-not $this.I18n.Contains($lang)) { throw "language '$lang' is not declared in the template" }
        $this.Lang = $lang
        $this.Reinit()
    }

    # Dates and numbers with a format as this region writes them, 'de-CH' or 'iso'; '': as each
    # browser or system says. A region without formats of its own (web/regions.js) is shown like 'iso'.
    [void] SetRegion([string]$region) {
        if ($region -and $region -cnotmatch '^(iso|[a-z]{2,3}(-[A-Z]{2})?)$') { throw "region must be a code such as 'de-DE' or 'iso', not '$region'" }
        if ($region -ceq $this.Region) { return }
        $this.Region = $region
        $this.Reinit()
    }

    [void] SetMode([string]$mode) {
        if ($mode -cnotin 'light', 'dark', 'system') { throw 'mode must be light, dark or system' }
        $this.Mode = $mode
        $this.Reinit()
    }

    # ---- state ------------------------------------------------------------------------
    # The state is made of hashtables and arrays (what ConvertFrom-Json -AsHashtable gives).
    # Paths are dot paths: 'form.name', 'devices.0.state'.

    static [object] GetPath([object]$state, [string]$path, [object]$default) {
        $cur = $state
        if ($path) {
            foreach ($seg in $path.Split('.')) {
                if ($cur -is [System.Collections.IDictionary]) {
                    if (-not $cur.Contains($seg)) { return $default }
                    $cur = $cur[$seg]
                } elseif ($cur -is [System.Collections.IList] -and $seg -match '^\d+$' -and [int]$seg -lt $cur.Count) {
                    $cur = $cur[[int]$seg]
                } else { return $default }
            }
        }
        return $cur
    }

    # Set value at a dot path; missing parent objects are created.
    static [void] SetPath([object]$state, [string]$path, [object]$value) {
        if (-not $path) { throw 'empty path' }
        $segs = $path.Split('.')
        $cur = $state
        for ($i = 0; $i -lt $segs.Length - 1; $i++) {
            $seg = $segs[$i]
            if ($cur -is [System.Collections.IDictionary]) {
                $next = $null
                if ($cur.Contains($seg)) { $next = $cur[$seg] }
                if ($next -isnot [System.Collections.IDictionary] -and $next -isnot [System.Collections.IList]) {
                    $next = @{}
                    $cur[$seg] = $next
                }
                $cur = $next
            } else { $cur = $cur[[int]$seg] }
        }
        $last = $segs[$segs.Length - 1]
        if ($cur -is [System.Collections.IDictionary]) { $cur[$last] = $value } else { $cur[[int]$last] = $value }
    }

    static [void] RemovePath([object]$state, [string]$path) {
        $cut = $path.LastIndexOf('.')
        $last = $path.Substring($cut + 1)
        $parentPath = ''
        if ($cut -gt 0) { $parentPath = $path.Substring(0, $cut) }
        $parent = [UikitApp]::GetPath($state, $parentPath, $null)
        if ($parent -is [System.Collections.IDictionary]) { $parent.Remove($last) }
        elseif ($parent -is [System.Collections.IList] -and $last -match '^\d+$' -and [int]$last -lt $parent.Count) {
            if (-not $parent.IsFixedSize) { $parent.RemoveAt([int]$last); return }
            # a PowerShell array cannot shrink: put a shorter one in its place
            $rest = [System.Collections.Generic.List[object]]::new()
            for ($i = 0; $i -lt $parent.Count; $i++) { if ($i -ne [int]$last) { $rest.Add($parent[$i]) } }
            [UikitApp]::SetPath($state, $parentPath, $rest.ToArray())
        }
    }

    [object] Get([string]$path) { return [UikitApp]::GetPath($this.State, $path, $null) }
    [object] Get([string]$path, [object]$default) { return [UikitApp]::GetPath($this.State, $path, $default) }

    # Set a state value and send the change to all renderers.
    [void] Set([string]$path, [object]$value) {
        [UikitApp]::SetPath($this.State, $path, $value)
        $this.Broadcast(@{ type = 'patch'; ops = @(@{ path = $path; value = $value }) }, $null)
    }

    # Set several state values in one patch: @{ path = value; ... }
    [void] Update([System.Collections.IDictionary]$values) {
        $ops = [System.Collections.Generic.List[object]]::new()
        foreach ($entry in $values.GetEnumerator()) {
            [UikitApp]::SetPath($this.State, $entry.Key, $entry.Value)
            $ops.Add(@{ path = $entry.Key; value = $entry.Value })
        }
        $this.Broadcast(@{ type = 'patch'; ops = $ops.ToArray() }, $null)
    }

    [void] Remove([string]$path) {
        [UikitApp]::RemovePath($this.State, $path)
        $this.Broadcast(@{ type = 'patch'; ops = @(@{ path = $path; remove = $true }) }, $null)
    }

    # Show a short message (toast) in all renderers. level: info, success, warning, error.
    [void] Notify([string]$text) { $this.Notify($text, 'info') }
    [void] Notify([string]$text, [string]$level) {
        $this.Broadcast(@{ type = 'notify'; level = $level; text = $text }, $null)
    }
    [void] Notify([string]$text, [string]$level, [double]$timeout) {
        $this.Broadcast(@{ type = 'notify'; level = $level; text = $text; timeout = $timeout }, $null)
    }

    # The same as a message of the desktop, also while the window is hidden; a click on it sends
    # the event $onClick (without data), '' does nothing. Native program on Linux only, elsewhere a toast.
    # The desktop may keep the text in its history and show it on the lock screen.
    [void] NotifyDesktop([string]$text, [string]$level, [string]$onClick) {
        $msg = @{ type = 'notify'; level = $level; text = $text; desktop = $true }
        if ($onClick) { $msg['event'] = $onClick }
        $this.Broadcast($msg, $null)
    }

    # Tell renderers that the rows of a paged table changed; they request them again.
    [void] RefreshRows([string]$tableId) {
        $this.Broadcast(@{ type = 'rows'; id = $tableId; reset = $true; offset = 0; total = 0; rows = @() }, $null)
    }

    # ---- long runs --------------------------------------------------------------------

    [bool] StartRun([string]$area, [string]$scriptPath, [System.Collections.IDictionary]$params) {
        return $this.StartRun($area, $scriptPath, $params, '')
    }

    # Run a script in its own process and show it in the state below $area: running, phase
    # (running, cancelling, done, cancelled, failed, stopped), percent and status (Write-Progress),
    # log (last 200 lines of Write-Host, output, warnings and errors, @{ nr; line }), last (nr of the newest),
    # result (last output of the script or the error that ended it) and exit_code. $cancelFile: a
    # file the script looks for in its loop; CancelRun creates it. Returns $false and does nothing
    # if a run in this area is still going or the application is ending. Call it from a handler:
    # before Run() nothing catches Ctrl+C, which would then kill the script and leave pwsh hanging.
    [bool] StartRun([string]$area, [string]$scriptPath, [System.Collections.IDictionary]$params, [string]$cancelFile) {
        return $this.StartRun($area, $scriptPath, $params, $cancelFile, 0)
    }

    # $maxRows > 0: objects with properties do not go to the log. The handler '<area>.ended' gets them
    # in $data, also those of a run that failed: rows (at most $maxRows; @{ nr; c1; c2 ... }, numbers stay
    # numbers, dates become sortable text), columns (key, title, align for a table element; at most 30),
    # formats (c1 = 'date', 'datetime' or 'number': the "format" for that column, if it holds nothing else),
    # omitted (names of the properties beyond that) and total (number of objects; after a hard stop only
    # those that arrived).
    [bool] StartRun([string]$area, [string]$scriptPath, [System.Collections.IDictionary]$params, [string]$cancelFile, [int]$maxRows) {
        if (-not $area) { throw 'area must not be empty' }
        # Stopped: Close() waits for all runs, a new one from an '.ended' handler would hold it up
        if ($this.Stopped -or $this.Runs.ContainsKey($area)) { return $false }
        $file = (Resolve-Path -LiteralPath $scriptPath).ProviderPath
        if ($cancelFile) {
            $cancelFile = [System.IO.Path]::GetFullPath($cancelFile, (Get-Location -PSProvider FileSystem).ProviderPath)
            if (Test-Path -LiteralPath $cancelFile) { Remove-Item -LiteralPath $cancelFile }   # left over from an earlier run
        }
        if ($null -eq $params) { $params = @{} }
        # Not Start-Job: a job whose process dies stays 'Running' and keeps pwsh from ending.
        $process = [System.Management.Automation.Runspaces.PowerShellProcessInstance]::new()
        $space = [runspacefactory]::CreateOutOfProcessRunspace([System.Management.Automation.Runspaces.TypeTable]::LoadDefaultTypeFiles(), $process)
        $space.Open()
        $shell = [powershell]::Create()
        $shell.Runspace = $space
        $null = $shell.AddScript({
                param($folder, $path, $params, $maxRows)
                Set-Location -LiteralPath $folder
                $PSStyle.OutputRendering = 'PlainText'   # no colour codes in the log
                $last = [object[]]::new(1)
                if (-not $maxRows) {
                    # as log lines already here, so that they keep their order with Write-Host
                    & $path @params 3>&1 | ForEach-Object {
                        if ($_ -is [System.Management.Automation.WarningRecord]) { Write-Host "WARNING: $_" } else { $last[0] = $_; $_ }
                    } | Out-String -Stream | ForEach-Object { Write-Host $_ }
                    # $? is false after 'exit <not 0>'; $LASTEXITCODE alone may come from a program the script called
                    $code = if ($?) { 0 } else { [int]$LASTEXITCODE }
                    return [pscustomobject]@{ Result = "$($last[0])"; ExitCode = $code }
                }

                # The same, but an object with properties leaves as one flat array: name, value, name, value ...
                $total = @(0)
                $invariant = [cultureinfo]::InvariantCulture
                $text = { Out-String -Stream | ForEach-Object { Write-Host $_ } }.GetSteppablePipeline()
                $text.Begin($true)
                & $path @params 3>&1 | ForEach-Object {
                    if ($_ -is [System.Management.Automation.WarningRecord]) { Write-Host "WARNING: $_"; return }
                    $properties = @()
                    if ($null -ne $_ -and $_ -isnot [ValueType] -and $_ -isnot [System.Collections.IEnumerable] -and
                        $_ -isnot [System.Management.Automation.ErrorRecord] -and $_ -isnot [System.Management.Automation.InformationRecord] -and
                        $_ -isnot [System.Management.Automation.InformationalRecord] -and
                        $_.PSObject.BaseObject.GetType().Namespace -ne 'Microsoft.PowerShell.Commands.Internal.Format') {   # Format-Table
                        $shown = $_.PSStandardMembers.DefaultDisplayPropertySet.ReferencedPropertyNames
                        $properties = @(if ($shown) { foreach ($name in $shown) { $_.PSObject.Properties[$name] } } else { $_.PSObject.Properties })
                    }
                    if ($properties.Count -eq 0) { $last[0] = $_; $text.Process($_); return }
                    $total[0]++
                    if ($total[0] -gt $maxRows) { return }
                    $row = [System.Collections.Generic.List[object]]::new()
                    foreach ($property in $properties) {
                        $value = $null
                        try {
                            $value = $property.Value
                            if ($null -eq $value) { }
                            elseif ($value -is [string]) { $value = "$value" }   # without what Get-Content and others attach to it
                            elseif ($value -is [DateTime] -or $value -is [DateTimeOffset]) { $value = $value.ToString('yyyy-MM-dd HH:mm:ss', $invariant) }
                            elseif ($value -is [DateOnly]) { $value = $value.ToString('yyyy-MM-dd', $invariant) }
                            elseif ($value -is [ValueType]) {
                                # numbers stay numbers as far as the page can hold them exactly (2^53)
                                $number = $value -isnot [enum] -and [int][Type]::GetTypeCode($value.GetType()) -in 5..15 -and
                                    [Math]::Abs([double]$value) -le 9007199254740992
                                if (-not $number) { $value = "$value" }
                            } elseif ($value -is [System.Collections.IDictionary]) {
                                $value = "@{$(@(foreach ($entry in $value.GetEnumerator()) { "$($entry.Key)=$($entry.Value)" }) -join '; ')}"
                            } elseif ($value -is [System.Collections.IEnumerable]) { $value = @(foreach ($entry in $value) { "$entry" }) -join ', ' }
                            else { $value = "$value" }
                        } catch { $value = $null }   # a property that cannot be read is empty, as in the console
                        $row.Add($property.Name)
                        $row.Add($value)
                    }
                    , $row.ToArray()
                }
                $code = if ($?) { 0 } else { [int]$LASTEXITCODE }
                $text.End()
                [pscustomobject]@{ Result = "$($last[0])"; ExitCode = $code; Total = $total[0] }
            }.ToString()).AddArgument((Get-Location -PSProvider FileSystem).ProviderPath).AddArgument($file).AddArgument($params).AddArgument($maxRows)
        $nothing = [System.Management.Automation.PSDataCollection[psobject]]::new()
        $nothing.Complete()
        $output = [System.Management.Automation.PSDataCollection[psobject]]::new()
        $this.Runs[$area] = @{ Process = $process; Space = $space; Shell = $shell; Output = $output; Handle = $shell.BeginInvoke($nothing, $output)
            CancelFile = $cancelFile; StopAt = $null; KillAt = $null; Info = 0; Errors = 0; Progress = 0
            Nr = 0; Log = [System.Collections.Generic.List[object]]::new(); MaxRows = $maxRows }
        $this.Update([ordered]@{ "$area.running" = $true; "$area.phase" = 'running'; "$area.percent" = $null; "$area.status" = ''
                "$area.log" = @(); "$area.last" = $null; "$area.result" = ''; "$area.exit_code" = $null })
        $this.Log('INFO', "run ${area}: started $file")
        return $true
    }

    # Stop the run in this area: create its cancel file and stop it hard if it has not ended
    # 10 s later; without a cancel file at once. Returns $false if nothing runs there.
    [bool] CancelRun([string]$area) {
        if (-not $this.Runs.ContainsKey($area)) { return $false }
        $run = $this.Runs[$area]
        if ($null -ne $run.StopAt) { return $true }
        $run.StopAt = [DateTime]::UtcNow
        if ($run.CancelFile) {
            try {
                $null = New-Item -ItemType File -Path $run.CancelFile -Force
                $run.StopAt = $run.StopAt.AddSeconds($script:RunGraceSeconds)
            } catch { $this.Log('ERROR', "run ${area}: cannot create $($run.CancelFile), stopping it hard: $($_.Exception.Message)") }
        }
        $this.Set("$area.phase", 'cancelling')
        $this.Log('INFO', "run ${area}: cancel requested")
        return $true
    }

    # Copy new log lines and progress of all runs into the state; end those that are over.
    hidden [void] PollRuns() {
        foreach ($area in @($this.Runs.Keys)) {
            if (-not $this.Runs.ContainsKey($area)) { continue }   # an '.ended' handler called Close()
            $run = $this.Runs[$area]
            # before reading, so that nothing written last is lost
            $dead = $run.Process.Process.HasExited -and -not $run.Handle.IsCompleted
            $ended = $dead -or $run.Handle.IsCompleted
            if (-not $ended -and $null -ne $run.KillAt -and [DateTime]::UtcNow -ge $run.KillAt) {
                $run.Process.Process.Kill($true)
            } elseif (-not $ended -and $null -eq $run.KillAt -and $null -ne $run.StopAt -and [DateTime]::UtcNow -ge $run.StopAt) {
                $this.Log('WARN', "run ${area}: stopping it hard")
                $null = $run.Shell.BeginStop($null, $null)   # its finally blocks still run
                $run.KillAt = [DateTime]::UtcNow.AddSeconds(2)
            }
            $streams = $run.Shell.Streams
            $news = [ordered]@{}
            $lines = [System.Collections.Generic.List[string]]::new()
            for (; $run.Info -lt $streams.Information.Count; $run.Info++) { $lines.Add("$($streams.Information[$run.Info].MessageData)") }
            for (; $run.Errors -lt $streams.Error.Count; $run.Errors++) { $lines.Add("ERROR: $($streams.Error[$run.Errors])") }
            $reason = ''
            $end = $run.Shell.InvocationStateInfo
            if ($dead) { $reason = 'the process of the script has ended unexpectedly' }
            elseif ($ended -and "$($end.State)" -eq 'Failed' -and $null -ne $end.Reason) { $reason = $end.Reason.Message }
            if ($reason) { $lines.Add("ERROR: $reason") }
            if ($lines.Count -gt 0) {
                foreach ($line in $lines) { $run.Nr++; $run.Log.Add(@{ nr = $run.Nr; line = $line }) }
                if ($run.Log.Count -gt $script:RunLines) { $run.Log.RemoveRange(0, $run.Log.Count - $script:RunLines) }
                $news["$area.log"] = $run.Log.ToArray()
                $news["$area.last"] = $run.Nr   # selecting the newest line scrolls it into view
            }
            $count = $streams.Progress.Count
            if ($count -gt $run.Progress) {
                $run.Progress = $count
                $record = $streams.Progress[$count - 1]
                if ($record.RecordType -ne 'Completed') {
                    $news["$area.percent"] = $null
                    if ($record.PercentComplete -ge 0) { $news["$area.percent"] = $record.PercentComplete }
                    $news["$area.status"] = $record.StatusDescription
                }
            }
            $data = @{}
            if ($ended) {
                $outcome = $null
                if ($run.Output.Count -gt 0) { $outcome = $run.Output[$run.Output.Count - 1] }
                if ($outcome -is [System.Collections.IList]) { $outcome = $null }   # a row: the script did not get to its end
                if ($run.MaxRows -gt 0) {
                    $data = [UikitApp]::RunTable($run.Output.ReadAll())
                    if ($null -ne $outcome) { $data['total'] = $outcome.Total }
                }
                $phase = 'done'
                if ("$($end.State)" -eq 'Stopped' -or ($dead -and $null -ne $run.StopAt)) { $phase = 'stopped' }
                elseif ($null -eq $outcome -or $outcome.ExitCode -ne 0) { $phase = 'failed' }
                elseif ($null -ne $run.StopAt) { $phase = 'cancelled' }
                $news["$area.running"] = $false
                $news["$area.phase"] = $phase
                $news["$area.result"] = $reason
                if ($null -ne $outcome) {
                    $news["$area.result"] = $outcome.Result
                    $news["$area.exit_code"] = $outcome.ExitCode
                }
                # without a number the bar would go on moving after the end
                $percent = $this.Get("$area.percent")
                if ($news.Contains("$area.percent")) { $percent = $news["$area.percent"] }
                if ($phase -eq 'done') { $percent = 100 } elseif ($null -eq $percent) { $percent = 0 }
                $news["$area.percent"] = $percent
                $null = $this.Runs.Remove($area)
                $run.Space.CloseAsync()   # ends the process; needed for a dead one too, or pwsh would not end
                if ($null -ne $run.StopAt -and $run.CancelFile -and (Test-Path -LiteralPath $run.CancelFile)) {
                    # left there it would cancel the next run from the console
                    Remove-Item -LiteralPath $run.CancelFile -ErrorAction SilentlyContinue
                }
                $this.Log('INFO', "run ${area}: $phase, exit code $($news["$area.exit_code"])")
            }
            if ($news.Count -gt 0) { $this.Update($news) }
            if ($ended -and $this.Handlers.ContainsKey("$area.ended")) {
                $handler = $this.Handlers["$area.ended"]
                try { $null = & $handler $data $this }
                catch { $this.Log('ERROR', "handler for '$area.ended' failed: $($_ | Out-String)$($_.ScriptStackTrace)") }
            }
        }
    }

    # The flat arrays (name, value, name, value ...) of a run as rows and columns of a table.
    hidden static [hashtable] RunTable([object]$entries) {
        $known = [System.Collections.Generic.Dictionary[string, object]]::new([StringComparer]::OrdinalIgnoreCase)
        $columns = [System.Collections.Generic.List[object]]::new()
        $omitted = [System.Collections.Generic.List[string]]::new()
        $rows = [System.Collections.Generic.List[object]]::new()
        $kinds = @{}   # 'c1 date': column c1 holds a date
        foreach ($entry in $entries) {
            if ($entry -isnot [System.Collections.IList]) { continue }   # the outcome
            $row = @{ nr = $rows.Count + 1 }
            for ($i = 0; $i -lt $entry.Count; $i += 2) {
                $name = [string]$entry[$i]
                $value = $entry[$i + 1]
                $column = $null
                if (-not $known.TryGetValue($name, [ref]$column)) {
                    if ($columns.Count -lt $script:RunColumns) {
                        # the template must not read the name as a {placeholder} or an @translation
                        $title = ($name -replace '\{(!?[A-Za-z_][A-Za-z0-9_.]*(\|[a-z0-9:]+)?)\}', '{ $1 }') -replace '^@', ' @'
                        $column = @{ key = "c$($columns.Count + 1)"; title = $title; align = '' }
                        $columns.Add($column)
                    } else { $omitted.Add($name) }
                    $known[$name] = $column
                }
                if ($null -eq $column) { continue }
                $row[$column.key] = $value
                if ($null -eq $value) { continue }
                if ($value -is [string]) { $column.align = 'start' } elseif (-not $column.align) { $column.align = 'end' }
                $kind = if ($value -isnot [string]) { $value % 1 ? 'number' : 'whole' }
                elseif ($value -match '^\d{4}-\d\d-\d\d( \d\d:\d\d:\d\d)?$') { $value.Length -eq 10 ? 'date' : 'datetime' }
                else { 'text' }
                $kinds["$($column.key) $kind"] = $true
            }
            $rows.Add($row)
        }
        $formats = @{}
        foreach ($column in $columns) {
            if (-not $column.align) { $column.align = 'start' }
            # Whole numbers alone have no format: they may be a port or a year.
            $found = @('text', 'date', 'datetime', 'number', 'whole' | Where-Object { $kinds.ContainsKey("$($column.key) $_") })
            if (($found -join ' ') -in 'date', 'datetime', 'number', 'number whole') { $formats[$column.key] = $found[0] }
        }
        return @{ rows = $rows.ToArray(); columns = $columns.ToArray(); formats = $formats; omitted = $omitted.ToArray(); total = $rows.Count }
    }

    # ---- handlers ---------------------------------------------------------------------

    # Handler for an event name from the template: { param($data, $app) ... }.
    # '*' catches the rest; that handler is called as { param($name, $data, $app) ... }.
    [void] On([string]$name, [scriptblock]$handler) { $this.Handlers[$name] = $handler }

    # Provider for a paged table: { param($offset, $count, $sort) ... @{ total = ...; rows = @(...) } }.
    # $sort is $null or @{ key = ...; dir = 'asc' | 'desc' }.
    [void] Rows([string]$tableId, [scriptblock]$provider) { $this.RowProviders[$tableId] = $provider }

    # ---- connections ------------------------------------------------------------------

    hidden [void] Send([UikitConnection]$conn, [object]$msg) {
        try {
            $bytes = [System.Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $msg -Depth 100 -Compress))
            $task = $conn.Socket.SendAsync([System.ArraySegment[byte]]::new($bytes), [System.Net.WebSockets.WebSocketMessageType]::Text,
                $true, [System.Threading.CancellationToken]::None)
            # a renderer that does not read must not block the application for ever
            if (-not $task.Wait($script:SendTimeoutMs)) { throw 'send timed out' }
        } catch {
            $this.Log('WARN', "send failed, dropping connection: $($_.Exception.Message)")
            $this.Drop($conn)
        }
    }

    hidden [void] Broadcast([object]$msg, [UikitConnection]$skip) {
        foreach ($conn in $this.Conns.ToArray()) {
            if ($conn.Ready -and $conn -ne $skip) { $this.Send($conn, $msg) }
        }
    }

    hidden [void] Drop([UikitConnection]$conn) {
        if (-not $this.Conns.Remove($conn)) { return }
        try {
            if ($conn.Socket.State -eq [System.Net.WebSockets.WebSocketState]::Open) {
                $null = $conn.Socket.CloseOutputAsync([System.Net.WebSockets.WebSocketCloseStatus]::NormalClosure, [NullString]::Value,
                    [System.Threading.CancellationToken]::None).Wait(1000)
            }
            $conn.Socket.Dispose()
        } catch {
            $this.Log('WARN', "closing a connection failed: $($_.Exception.Message)")
        }
        if ($conn.Ready) { $this.Log('INFO', 'renderer disconnected') }
    }

    hidden [void] Hello([UikitConnection]$conn, [System.Collections.IDictionary]$msg) {
        if ($msg['type'] -cne 'hello') { throw [UikitProtocolError]::new('bad_message', 'first message must be hello') }
        $version = $msg['protocol']
        if (-not (($version -is [long] -or $version -is [int]) -and $version -eq $script:Protocol)) {
            throw [UikitProtocolError]::new('protocol_mismatch', "renderer speaks $version, application speaks $($script:Protocol)")
        }
        if ($this.Token) {
            $given = [System.Text.Encoding]::UTF8.GetBytes([string]$msg['token'])
            $wanted = [System.Text.Encoding]::UTF8.GetBytes($this.Token)
            if (-not [System.Security.Cryptography.CryptographicOperations]::FixedTimeEquals($given, $wanted)) {
                throw [UikitProtocolError]::new('bad_token', 'access token missing or wrong')
            }
        }
        if ($msg['lang'] -is [string]) { $conn.Lang = $msg['lang'] }
        $conn.Ready = $true
        $this.Send($conn, $this.InitMessage($conn))
        $name = '?'
        if ($msg['renderer'] -is [string]) { $name = $msg['renderer'] }
        $this.Log('INFO', "renderer connected ($name)")
    }

    # Is a renderer's change to path allowed? Each * in an allowed path (repeat, one per level)
    # stands for the index of an entry that exists in the state. Same rule as may_write in Python.
    hidden [bool] MayWrite([string]$path) {
        $segs = $path.Split('.')
        foreach ($allowed in $this.Writable) {
            $parts = $allowed.Split('.')
            $fits = $parts.Length -eq $segs.Length
            for ($i = 0; $fits -and $i -lt $parts.Length; $i++) {
                if ($parts[$i] -cne '*') { $fits = $parts[$i] -ceq $segs[$i]; continue }
                $entries = [UikitApp]::GetPath($this.State, ($segs[0..($i - 1)] -join '.'), $null)
                $fits = $entries -is [System.Collections.IList] -and $segs[$i] -match '^[0-9]{1,9}\z' -and [int]$segs[$i] -lt $entries.Count
            }
            if ($fits) { return $true }
        }
        return $false
    }

    hidden [void] Dispatch([UikitConnection]$conn, [System.Collections.IDictionary]$msg) {
        $kind = $msg['type']
        if ($kind -ceq 'change') {
            $path = $msg['path']
            if ($path -isnot [string] -or -not $this.MayWrite($path) -or -not $msg.Contains('value')) {
                throw [UikitProtocolError]::new('bad_message', "change to '$path' is not allowed by the template")
            }
            [UikitApp]::SetPath($this.State, $path, $msg['value'])
            $this.Broadcast(@{ type = 'patch'; ops = @(@{ path = $path; value = $msg['value'] }) }, $conn)
        } elseif ($kind -ceq 'event') {
            $name = $msg['name']
            $data = $msg['data']
            if ($data -isnot [System.Collections.IDictionary]) { $data = @{} }
            try {
                if ($name -is [string] -and $this.Handlers.ContainsKey($name)) {
                    $handler = $this.Handlers[$name]
                    $null = & $handler $data $this
                } elseif ($this.Handlers.ContainsKey('*')) {
                    $handler = $this.Handlers['*']
                    $null = & $handler $name $data $this
                } else { $this.Log('WARN', "no handler for event '$name'") }
            } catch {
                # the details stay in the log; the renderer only learns that something failed
                $this.Log('ERROR', "handler for event '$name' failed: $($_ | Out-String)$($_.ScriptStackTrace)")
                $this.Send($conn, @{ type = 'notify'; level = 'error'
                        text = "Internal error while handling '$name'. See the application log." })
            }
        } elseif ($kind -ceq 'rows_request') {
            $tableId = $msg['id']
            $offset = 0
            $count = 100
            if ($msg.Contains('offset')) { $offset = $msg['offset'] }
            if ($msg.Contains('count')) { $count = $msg['count'] }
            if ($tableId -isnot [string] -or -not $this.RowProviders.ContainsKey($tableId) -or $offset -isnot [long] -or
                $count -isnot [long] -or $offset -lt 0) {
                throw [UikitProtocolError]::new('bad_message', "rows_request for '$tableId' cannot be answered")
            }
            $sort = $null
            if ($msg['sort'] -is [System.Collections.IDictionary]) { $sort = $msg['sort'] }
            $total = 0
            $rows = @()
            try {
                $provider = $this.RowProviders[$tableId]
                $result = & $provider $offset ([Math]::Max(0, [Math]::Min($count, $script:MaxRows))) $sort
                if ($result -isnot [System.Collections.IDictionary] -or -not $result.Contains('total') -or -not $result.Contains('rows')) {
                    throw 'the provider must return @{ total = ...; rows = @(...) }'
                }
                $total = $result['total']
                $rows = @($result['rows'])
            } catch {
                $this.Log('ERROR', "rows provider for '$tableId' failed: $($_ | Out-String)$($_.ScriptStackTrace)")
                $total = 0
                $rows = @()
                $this.Send($conn, @{ type = 'notify'; level = 'error'
                        text = "Internal error while loading '$tableId'. See the application log." })
            }
            $this.Send($conn, [ordered]@{ type = 'rows'; id = $tableId; offset = $offset; total = $total; rows = $rows })
        } elseif ($kind -ceq 'error') {
            $this.Log('ERROR', "renderer reports $($msg['code']): $($msg['message'])")
        } else {
            $this.Send($conn, @{ type = 'error'; code = 'unknown_type'; message = "unknown message type '$kind'" })
        }
    }

    hidden [void] HandleReceive([UikitConnection]$conn) {
        if (-not $conn.Task.IsCompletedSuccessfully) { $this.Drop($conn); return }
        $result = $conn.Task.Result
        if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) { $this.Drop($conn); return }
        try {
            if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Binary) {
                throw [UikitProtocolError]::new('bad_message', 'binary frames are not supported')
            }
            $conn.Data.Write($conn.Buffer, 0, $result.Count)
            if ($conn.Data.Length -gt $script:MaxMessage) {
                $conn.Ready = $false   # ends the connection below
                throw [UikitProtocolError]::new('bad_message', 'message too large')
            }
            if ($result.EndOfMessage) {
                $text = [System.Text.Encoding]::UTF8.GetString($conn.Data.ToArray())
                $conn.Data.SetLength(0)
                $msg = $null
                try { $msg = ConvertFrom-UikitJson -Json $text } catch { throw [UikitProtocolError]::new('bad_message', 'not valid JSON') }
                if ($msg -isnot [System.Collections.IDictionary] -or $msg['type'] -isnot [string]) {
                    throw [UikitProtocolError]::new('bad_message', "message needs a string field 'type'")
                }
                if ($conn.Ready) { $this.Dispatch($conn, $msg) } else { $this.Hello($conn, $msg) }
            }
        } catch {
            $problem = $_.Exception
            while ($null -ne $problem -and $problem -isnot [UikitProtocolError]) { $problem = $problem.InnerException }
            if ($null -eq $problem) {
                # not the renderer's fault: keep the application alive, end this connection
                $this.Log('ERROR', "message handling failed: $($_ | Out-String)$($_.ScriptStackTrace)")
                $this.Drop($conn)
                return
            }
            $this.Log('WARN', "protocol error $($problem.Code): $($problem.Message)")
            $this.Send($conn, @{ type = 'error'; code = $problem.Code; message = $problem.Message })
            if (-not $conn.Ready -or $problem.Code -in 'protocol_mismatch', 'bad_token') { $this.Drop($conn); return }
        }
        if ($this.Conns.Contains($conn)) {
            $conn.Task = $conn.Socket.ReceiveAsync([System.ArraySegment[byte]]::new($conn.Buffer), [System.Threading.CancellationToken]::None)
        }
    }

    # ---- server -----------------------------------------------------------------------

    hidden [void] Respond([System.Net.HttpListenerResponse]$res, [int]$status, [string]$type, [byte[]]$body) {
        $res.StatusCode = $status
        $res.Headers['Cache-Control'] = 'no-cache'
        $res.Headers['X-Content-Type-Options'] = 'nosniff'
        $res.Headers['Referrer-Policy'] = 'no-referrer'
        $res.Headers['Content-Security-Policy'] = "frame-ancestors $($this.FrameAncestors)"
        if ($body) {
            $res.ContentType = $type
            $res.ContentLength64 = $body.Length
            $res.OutputStream.Write($body, 0, $body.Length)
        }
        $res.Close()
    }

    # A file of the page. The browser keeps it and names its ETag next time; unchanged means 304, no body.
    hidden [void] SendFile([System.Net.HttpListenerContext]$ctx, [string]$type, [byte[]]$body) {
        $sha = [System.Security.Cryptography.SHA256]::Create()
        $etag = '"' + [Convert]::ToBase64String($sha.ComputeHash($body)) + '"'
        $sha.Dispose()
        $ctx.Response.Headers['ETag'] = $etag
        # Contains: the header may be a list, and proxies that compress turn the value into W/"..."
        if ("$($ctx.Request.Headers['If-None-Match'])".Contains($etag)) { $this.Respond($ctx.Response, 304, '', $null); return }
        $this.Respond($ctx.Response, 200, $type, $body)
    }

    # Read the icon; throws if browsers would not install it.
    hidden [void] LoadIcon([string]$path) {
        $data = [System.IO.File]::ReadAllBytes($path)
        if ($data.Length -lt 24 -or [Convert]::ToHexString($data, 0, 8) -ne '89504E470D0A1A0A' -or
            [System.Text.Encoding]::ASCII.GetString($data, 12, 4) -cne 'IHDR') { throw "icon ${path}: not a PNG file" }
        $width = [Convert]::ToInt64([Convert]::ToHexString($data, 16, 4), 16)
        $height = [Convert]::ToInt64([Convert]::ToHexString($data, 20, 4), 16)
        if ($width -ne $height -or $width -lt 512) { throw "icon ${path}: must be square and at least 512 x 512, not $width x $height" }
        $this.Icon = $data
        $this.IconSize = $width
    }

    # index.html with the icon. Never a manifest next to an access token: the installed
    # application would start without it.
    hidden [byte[]] Index([byte[]]$page) {
        if (-not $this.IconSize) { return $page }
        $links = "  <link rel=`"icon`" type=`"image/png`" href=`"icon.png`">`n"
        if (-not $this.Token) {
            $links += "  <link rel=`"apple-touch-icon`" href=`"icon.png`">`n" +
                "  <link rel=`"manifest`" href=`"manifest.webmanifest`" crossorigin=`"use-credentials`">`n"
        }
        return [System.Text.Encoding]::UTF8.GetBytes([System.Text.Encoding]::UTF8.GetString($page).Replace('</head>', "$links</head>"))
    }

    hidden [byte[]] Manifest([string]$accept) {
        $title = [string]$this.Template['root']['title']
        if ($title.StartsWith('@')) {
            $title = $title.Substring(1)
            $code = $this.LangFor(("$accept" -split '[-,;]')[0].ToLowerInvariant())
            if ($this.I18n.Contains($code) -and $this.I18n[$code].Contains($title)) { $title = $this.I18n[$code][$title] }
        }
        $name = ($title -replace '\{[^{}]*\}', '').Trim([char[]]@(' ', '-', '|', ':', [char]0x2013, [char]0x2014))
        if (-not $name) { $name = 'uikit' }
        $palette = if ($this.Mode -eq 'dark') { 'dark' } else { 'light' }
        $colors = $this.Theme[$palette]
        return [System.Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -Compress -Depth 5 -InputObject ([ordered]@{
                        name = $name; start_url = '/'; scope = '/'; display = 'standalone'
                        background_color = $colors['background']; theme_color = $colors['primary']
                        icons = @(@{ src = 'icon.png'; sizes = "$($this.IconSize)x$($this.IconSize)"; type = 'image/png' }) })))
    }

    hidden [void] HandleHttp([System.Net.HttpListenerContext]$ctx) {
        $req = $ctx.Request
        $res = $ctx.Response
        try {
            $path = $req.Url.AbsolutePath
            if ($path -ceq '/ws') {
                # a page from another site must not be able to talk to this application
                $origin = $req.Headers['Origin']
                $site = $null
                if ($origin -and (-not [uri]::TryCreate($origin, [System.UriKind]::Absolute, [ref]$site) -or
                        $site.Authority -ne $req.Headers['Host'])) {
                    $this.Log('WARN', "websocket refused: origin $origin does not match host $($req.Headers['Host'])")
                    $this.Respond($res, 403, '', $null)
                    return
                }
                if (-not $req.IsWebSocketRequest) { $this.Respond($res, 400, '', $null); return }
                $conn = [UikitConnection]::new()
                $conn.Socket = $ctx.AcceptWebSocketAsync([NullString]::Value).GetAwaiter().GetResult().WebSocket
                $conn.Task = $conn.Socket.ReceiveAsync([System.ArraySegment[byte]]::new($conn.Buffer), [System.Threading.CancellationToken]::None)
                $this.Conns.Add($conn)
                return
            }
            if ($req.HttpMethod -ne 'GET') { $this.Respond($res, 405, '', $null); return }
            if ($this.IconSize -and $path -ceq '/icon.png') { $this.SendFile($ctx, 'image/png', $this.Icon); return }
            if ($this.IconSize -and -not $this.Token -and $path -ceq '/manifest.webmanifest') {
                $this.Respond($res, 200, 'application/manifest+json', $this.Manifest($req.Headers['Accept-Language']))
                return
            }
            # only files below web/ are served
            $webDir = [System.IO.Path]::GetFullPath((Join-Path $script:Root 'web'))
            $rel = [uri]::UnescapeDataString($path).TrimStart('/')
            if (-not $rel) { $rel = 'index.html' }
            $file = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($webDir, $rel))
            if (-not $file.StartsWith($webDir + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::Ordinal) -or
                -not [System.IO.File]::Exists($file)) {
                $this.Respond($res, 404, '', $null)
                return
            }
            $type = $script:Mime[[System.IO.Path]::GetExtension($file).ToLowerInvariant()]
            if (-not $type) { $type = 'application/octet-stream' }
            $body = [System.IO.File]::ReadAllBytes($file)
            if ($rel -ceq 'index.html') { $body = $this.Index($body) }
            $this.SendFile($ctx, $type, $body)
        } catch {
            $this.Log('WARN', "http request failed: $($_.Exception.Message)")
            try { $res.Abort() } catch { $null = $_ }
        }
    }

    # Start listening; returns the URL (without token). Nothing is answered until Step() or Run() runs.
    [string] Start() {
        if ($this.Port -eq 0) {
            # shortcut: HttpListener cannot pick a free port itself, so one is asked from the system
            # and released again; another program could take it in between. Pass -Port if that matters.
            $probe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
            $probe.Start()
            $this.Port = $probe.LocalEndpoint.Port
            $probe.Stop()
        }
        # Windows may refuse 127.0.0.1 without administrator rights but allows localhost
        $names = @($this.Address)
        if ($this.Address -eq '127.0.0.1') { $names += 'localhost' }
        $failure = $null
        foreach ($name in $names) {
            $candidate = [System.Net.HttpListener]::new()
            $candidate.Prefixes.Add("http://${name}:$($this.Port)/")
            try {
                $candidate.Start()
                $this.Listener = $candidate
                $shown = $name
                if ($name -in '*', '+') { $shown = '127.0.0.1' }
                $this.Url = "http://${shown}:$($this.Port)/"
                break
            } catch {
                $failure = $_
                $this.Log('WARN', "cannot listen on ${name}:$($this.Port): $($_.Exception.Message)")
            }
        }
        if ($null -eq $this.Listener) { throw $failure }
        $this.Stopped = $false
        $this.ContextTask = $this.Listener.GetContextAsync()
        $this.Log('INFO', "listening on $($this.Url)")
        return $this.Url
    }

    # Handle what arrived: wait at most $timeoutMs for the first request or message. Also picks
    # up what long runs wrote since the last call.
    [void] Step([int]$timeoutMs) {
        $this.PollRuns()
        if ($null -eq $this.Listener) { return }
        $tasks = [System.Collections.Generic.List[System.Threading.Tasks.Task]]::new()
        $tasks.Add($this.ContextTask)
        foreach ($conn in $this.Conns) { $tasks.Add($conn.Task) }
        if ([System.Threading.Tasks.Task]::WaitAny($tasks.ToArray(), $timeoutMs) -lt 0) { return }
        if ($this.ContextTask.IsCompleted) {
            $done = $this.ContextTask
            if ($done.IsCompletedSuccessfully) {
                $this.ContextTask = $this.Listener.GetContextAsync()
                $this.HandleHttp($done.Result)
            } else {
                $this.Log('ERROR', "listening ended: $($done.Exception.GetBaseException().Message)")
                $this.Close()
                return
            }
        }
        foreach ($conn in $this.Conns.ToArray()) {
            if ($this.Conns.Contains($conn) -and $conn.Task.IsCompleted) { $this.HandleReceive($conn) }
        }
    }

    # Open this application in the native display program (Start() must have run).
    # The caller watches the returned process; Run() does that itself.
    [System.Diagnostics.Process] OpenNative() {
        $exe = Find-UikitNative
        if (-not $exe) {
            throw ("native display program not found. Build it with 'cargo build --release --manifest-path " +
                "native/Cargo.toml' or set UIKIT_NATIVE to its path.")
        }
        # address and token go through the environment, not the command line (visible in ps)
        $start = [System.Diagnostics.ProcessStartInfo]::new($exe)
        $start.UseShellExecute = $false
        $start.Environment['UIKIT_URL'] = $this.Url
        $start.Environment['UIKIT_TOKEN'] = $this.Token
        return [System.Diagnostics.Process]::Start($start)
    }

    [void] Run() { $this.Run($true) }

    # Start, open the browser or the native window (local use) and block until Close(),
    # Ctrl+C or, with the native renderer, until its window is closed.
    [void] Run([bool]$openBrowser) {
        $null = $this.Start()
        $keys = $false
        try {
            $full = $this.Url
            if ($this.Token) { $full += "#token=$($this.Token)" }
            $window = $null
            if ($this.Renderer -eq 'native') { $window = $this.OpenNative() }
            else {
                $opened = $false
                if ($openBrowser -and $this.Token) {
                    try { Start-Process $full; $opened = $true } catch { $this.Log('WARN', "cannot open the browser: $($_.Exception.Message)") }
                }
                # not via the log: the address contains the token
                if (-not $opened) { Write-Host "Open in the browser: $full" }
            }
            while (-not $this.Stopped) {
                # The terminal sends Ctrl+C to the process of a run too, which would die without
                # cleaning up. So read it as a key while a run is going, and cancel properly.
                # shortcut: not with redirected input or an own loop around Step(), there the script
                # still dies at once; read the key in Step() if someone needs that.
                if (-not [Console]::IsInputRedirected -and $keys -ne ($this.Runs.Count -gt 0)) {
                    $keys = -not $keys
                    [Console]::TreatControlCAsInput = $keys
                }
                while ($keys -and [Console]::KeyAvailable) {
                    $key = [Console]::ReadKey($true)
                    if ($key.Key -eq 'C' -and $key.Modifiers -eq 'Control') { $this.Stopped = $true }
                }
                $this.Step(200)
                if ($null -ne $window -and $window.HasExited) {
                    $level = 'INFO'
                    if ($window.ExitCode -ne 0) { $level = 'ERROR' }
                    $this.Log($level, "native window ended with exit code $($window.ExitCode)")
                    break
                }
            }
        } finally {
            $this.Close()
            if ($keys) { [Console]::TreatControlCAsInput = $false }
        }
    }

    # End the session: cancel long runs (they are stopped hard after 10 s), tell the renderers
    # and stop listening.
    [void] Close() {
        $this.Stopped = $true
        foreach ($area in @($this.Runs.Keys)) { $null = $this.CancelRun($area) }
        while ($this.Runs.Count -gt 0) {
            $this.PollRuns()
            Start-Sleep -Milliseconds 50
        }
        $total = [System.Diagnostics.Stopwatch]::StartNew()
        $this.Broadcast(@{ type = 'close' }, $null)
        $told = $total.ElapsedMilliseconds
        # Wait shortly until the renderers have answered the end of the connection: on Windows,
        # stopping the listener discards what they have not read yet.
        $wait = [System.Diagnostics.Stopwatch]::StartNew()
        foreach ($conn in $this.Conns.ToArray()) {
            try {
                $null = $conn.Socket.CloseOutputAsync([System.Net.WebSockets.WebSocketCloseStatus]::NormalClosure, [NullString]::Value,
                    [System.Threading.CancellationToken]::None)
                # called by a handler: the message that led here has been read, nothing is waiting for the next one
                if ($conn.Task.IsCompleted) {
                    $conn.Task = $conn.Socket.ReceiveAsync([System.ArraySegment[byte]]::new($conn.Buffer), [System.Threading.CancellationToken]::None)
                }
            } catch { $this.Log('INFO', "ending a connection: $($_.Exception.Message)") }   # already gone
        }
        while ($wait.ElapsedMilliseconds -lt 1000 -and
            @($this.Conns | Where-Object { $_.Socket.State -notin 'Closed', 'Aborted' }).Count -gt 0) {
            Start-Sleep -Milliseconds 10
        }
        $answered = $total.ElapsedMilliseconds
        $states = @($this.Conns | ForEach-Object { $_.Socket.State }) -join ' '
        foreach ($conn in $this.Conns.ToArray()) { $this.Drop($conn) }
        $dropped = $total.ElapsedMilliseconds
        if ($null -ne $this.Listener) {
            try { $this.Listener.Stop(); $this.Listener.Close() } catch { $this.Log('WARN', "stopping failed: $($_.Exception.Message)") }
            $this.Listener = $null
            $this.Log('INFO', ("stopped (ms: renderers told {0}, answered {1} [{2}], dropped {3}, listener closed {4})" -f
                $told, $answered, $states, $dropped, $total.ElapsedMilliseconds))
        }
    }
}

function New-UikitApp {
    <#
    .SYNOPSIS
    Creates a uikit application: one window made of a template, a state and event handlers.
    .DESCRIPTION
    Reads and checks the template (against schema/template.schema.json), the theme and the language
    files and returns the application object. Nothing listens yet; call Run() on the result.

    Methods of the returned object:
      Get(path [, default])           read a state value ('form.name', 'devices.0.state')
      Set(path, value)                set a state value and send it to all renderers
      Update(@{ path = value; ... })  set several values in one message
      Remove(path)                    remove a state value
      Notify(text [, level [, timeout]])  short message (toast); level info, success, warning, error
      NotifyDesktop(text, level, event)  message of the desktop, also while the window is hidden; a
                                      click sends event ('' = nothing). Native on Linux only, else a toast
      On(name, { param($data, $app) ... })          handler for an event name from the template;
                                                    name '*' catches the rest: { param($name, $data, $app) ... }
      Rows(tableId, { param($offset, $count, $sort) ... })  provider for a paged table; returns
                                                    @{ total = <count of all rows>; rows = @(...) }
      RefreshRows(tableId)            paged rows changed; renderers request them again
      StartRun(area, scriptPath, params [, cancelFile])  run an unchanged script in its own process
                                      and show progress, log and result in the state below area;
                                      $false if one is still running there; a handler named
                                      '<area>.ended' is called when it is over
      CancelRun(area)                 create the cancel file, stop hard after 10 s (without a
                                      cancel file at once)
      SetLang(lang), SetMode(mode)    switch language or light/dark/system for all renderers
      SetRegion(region)               how dates and numbers with a format are written: 'de-DE',
                                      'iso', '' = as each browser or system says
      Load([document])                read template, theme and language files again
      Run([openBrowser])              start, open browser or native window, block until Close() or Ctrl+C
      Start(), Step(timeoutMs), Close()  the same in pieces, for an own loop
      OpenNative()                    start the native display program; returns the process

    Everything runs in the calling thread; handlers are called from Run() or Step().
    The state must consist of hashtables and arrays (ConvertFrom-Json -AsHashtable gives that).
    The full template check (translation keys, bindings, table rules) is tools/uikit_check.py.
    .PARAMETER Template
    Path of the template file (*.ui.json). With -Document the file need not exist; language files
    are still found relative to this path.
    .PARAMETER State
    Initial state (hashtable). The application changes it with Set(), Update() and Remove().
    .PARAMETER Theme
    Path of a theme file. Default: themes/default.theme.json of the framework.
    .PARAMETER Mode
    light, dark or system (default).
    .PARAMETER Lang
    Fixed language code. Default: what the renderer asks for, else default_lang of the template.
    .PARAMETER Region
    Fixed region for dates and numbers with a format, e.g. de-DE or iso. Default: the one of the
    browser or the system.
    .PARAMETER Address
    Where to listen. Default 127.0.0.1 (this computer only). '*' listens on all addresses, for use
    behind a reverse proxy that does TLS and login.
    .PARAMETER Port
    Port to listen on. Default 0: a free one.
    .PARAMETER NoToken
    No access token. Only behind a reverse proxy that does TLS and login.
    .PARAMETER Renderer
    web (browser, default) or native (Run() opens the native display program instead). Fixed per
    project. native refuses templates with web-only elements.
    .PARAMETER Document
    Use this template (hashtable) instead of reading the file, e.g. a form built at run time.
    .PARAMETER LogPath
    Log file. Default: none, log lines only go to the console. The access token is never logged.
    .PARAMETER Icon
    PNG file, square, at least 512 x 512: the icon of the browser tab. With -NoToken the browser can
    also install the application, over https or on localhost. Web only; everybody who reaches the
    port can read the icon.
    .EXAMPLE
    $app = New-UikitApp -Template ./main.ui.json -State @{ count = 0 }
    $app.On('count.up', { param($data, $app) $app.Set('count', $app.Get('count') + 1) })
    $app.Run()
    .EXAMPLE
    $state = Get-Content -Raw ./state.json | ConvertFrom-Json -AsHashtable -DateKind String
    $app = New-UikitApp -Template ./main.ui.json -State $state -Renderer native -LogPath ./app.log
    $app.Run()
    #>
    [CmdletBinding()]
    [OutputType([UikitApp])]
    param(
        [Parameter(Mandatory)][string]$Template,
        [System.Collections.IDictionary]$State = @{},
        [string]$Theme,
        [ValidateSet('light', 'dark', 'system')][string]$Mode = 'system',
        [string]$Lang,
        [string]$Region,
        [string]$Address = '127.0.0.1',
        [ValidateRange(0, 65535)][int]$Port = 0,
        [switch]$NoToken,
        [ValidateSet('web', 'native')][string]$Renderer = 'web',
        [System.Collections.IDictionary]$Document,
        [string]$LogPath,
        [string]$Icon
    )
    $app = [UikitApp]::new()
    if ($Icon) { $app.LoadIcon($PSCmdlet.GetUnresolvedProviderPathFromPSPath($Icon)) }
    $app.TemplatePath = $PSCmdlet.GetUnresolvedProviderPathFromPSPath($Template)
    $app.ThemePath = if ($Theme) { $PSCmdlet.GetUnresolvedProviderPathFromPSPath($Theme) }
    else { Join-Path $script:Root 'themes' 'default.theme.json' }
    if ($LogPath) { $app.LogPath = $PSCmdlet.GetUnresolvedProviderPathFromPSPath($LogPath) }
    $app.State = $State
    $app.Mode = $Mode
    $app.Lang = $Lang
    $app.SetRegion($Region)
    $app.Address = $Address
    $app.Port = $Port
    $app.Renderer = $Renderer
    if ($NoToken) {
        if ($Address -in '127.0.0.1', 'localhost') { Write-Log -Level WARN -Message "running without access token on $Address" -Path $app.LogPath }
    } else {
        $bytes = [byte[]]::new(32)
        [System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
        $app.Token = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    }
    $app.Load($Document)
    $app
}

Export-ModuleMember -Function New-UikitApp, Find-UikitNative
