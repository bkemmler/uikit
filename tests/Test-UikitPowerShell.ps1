#Requires -Version 7.0

<#
.SYNOPSIS
Self-test of the PowerShell library (powershell/uikit): round trip with a WebSocket client.
.DESCRIPTION
Runs in one process without a browser: the application is stepped in this thread, the test
client (.NET ClientWebSocket, raw TCP for HTTP) waits in between. Needs nothing but PowerShell 7.
Exit code 0: all checks passed; 1: at least one failed.
.EXAMPLE
pwsh -NoProfile -File tests/Test-UikitPowerShell.ps1
.NOTES
Version 0.6.2
0.6.2 - the time check of Close counts only its own waiting
0.6.1 - Close waits for the renderers; refusals by Windows itself
0.6.0 - handler for the end of a run
0.5.0 - icon, NotifyDesktop
0.4.0 - view: what the user arranged in a table or split
0.3.0 - long runs: end, failure, cancel, hard stop, Close during a run
0.2.0 - inputs inside repeat, one and two levels
0.1.0 - first version
#>
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = Split-Path $PSScriptRoot -Parent
Import-Module (Join-Path $root 'powershell' 'uikit') -Force
$catalog = Join-Path $root 'catalog'
$template = Join-Path $catalog 'catalog.ui.json'
$tmp = if ($env:TMPDIR) { $env:TMPDIR } else { [System.IO.Path]::GetTempPath() }
$logFile = Join-Path $tmp 'uikit_ps_test.log'
$none = [System.Threading.CancellationToken]::None
$script:failed = 0
$script:checks = 0
$script:app = $null

function Assert-Equal {
    param($Actual, $Expected, [string]$Name)
    $script:checks++
    $a = ConvertTo-Json -InputObject $Actual -Depth 20 -Compress
    $e = ConvertTo-Json -InputObject $Expected -Depth 20 -Compress
    if ($a -cne $e) {
        $script:failed++
        Write-Host "FAIL $Name`n     got      $a`n     expected $e" -ForegroundColor Red
    }
}

function Wait-Task {
    # Step the application until the client's task is done.
    param([System.Threading.Tasks.Task]$Task)
    $end = [DateTime]::UtcNow.AddSeconds(10)
    while (-not $Task.IsCompleted) {
        if ([DateTime]::UtcNow -gt $end) { throw 'timeout while waiting for the application' }
        $script:app.Step(20)
    }
}

function New-State {
    ConvertFrom-Json -InputObject (Get-Content -LiteralPath (Join-Path $catalog 'state.json') -Raw) -AsHashtable -DateKind String
}

function Start-TestApp {
    if ($script:app) { $script:app.Close() }
    if (Test-Path -LiteralPath $logFile) { Remove-Item -LiteralPath $logFile }
    $script:app = New-UikitApp -Template $template -State (New-State) -LogPath $logFile
    $null = $script:app.Start()
}

function Connect-Client {
    # Returns the client socket; .State is not Open if the application refused it.
    param([string]$Origin)
    $client = [System.Net.WebSockets.ClientWebSocket]::new()
    if ($Origin) { $client.Options.SetRequestHeader('Origin', $Origin) }
    Wait-Task ($client.ConnectAsync([uri]"ws://127.0.0.1:$($script:app.Port)/ws", $none))
    $client
}

function Send-Message {
    param($Client, $Message)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $Message -Depth 20 -Compress))
    Wait-Task ($Client.SendAsync([System.ArraySegment[byte]]::new($bytes), 'Text', $true, $none))
}

function Receive-Message {
    param($Client)
    $buffer = [byte[]]::new(65536)
    $data = [System.IO.MemoryStream]::new()
    while ($true) {
        $task = $Client.ReceiveAsync([System.ArraySegment[byte]]::new($buffer), $none)
        Wait-Task $task
        if (-not $task.IsCompletedSuccessfully -or $task.Result.MessageType -ne 'Text') { return @{ type = '_closed' } }
        $data.Write($buffer, 0, $task.Result.Count)
        if ($task.Result.EndOfMessage) { break }
    }
    ConvertFrom-Json -InputObject ([System.Text.Encoding]::UTF8.GetString($data.ToArray())) -AsHashtable -DateKind String -NoEnumerate
}

function Connect-Renderer {
    # A client that said hello; returns client and init message.
    param([hashtable]$Extra = @{})
    $client = Connect-Client
    Send-Message $client (@{ type = 'hello'; protocol = 1; renderer = 'web'; token = $script:app.Token } + $Extra)
    $init = Receive-Message $client
    Assert-Equal $init['type'] 'init' 'hello is answered with init'
    @{ Client = $client; Init = $init }
}

function Get-Http {
    # Raw request, so that '..' in the path reaches the application as written.
    param([string]$Path, [string]$Known = '')
    $tcp = [System.Net.Sockets.TcpClient]::new('127.0.0.1', $script:app.Port)
    try {
        $stream = $tcp.GetStream()
        $request = [System.Text.Encoding]::ASCII.GetBytes("GET $Path HTTP/1.1`r`nHost: 127.0.0.1:$($script:app.Port)`r`nIf-None-Match: $Known`r`nConnection: close`r`n`r`n")
        $stream.Write($request, 0, $request.Length)
        $buffer = [byte[]]::new(8192)
        $task = $stream.ReadAsync($buffer, 0, $buffer.Length)
        Wait-Task $task
        $head = [System.Text.Encoding]::ASCII.GetString($buffer, 0, $task.Result)
        $type = if ($head -match '(?im)^Content-Type: *(\S+)') { $Matches[1] } else { '' }
        @{ Status = [int]($head -split ' ')[1]; Type = $type; Head = $head }
    } finally { $tcp.Dispose() }
}

try {
    # ---- hello ------------------------------------------------------------------------
    Start-TestApp
    $r = Connect-Renderer
    $init = $r.Init
    Assert-Equal @($init['protocol'], $init['template']['uikit'], $init['mode'], $init['lang']) @(1, 1, 'system', 'en') 'init carries protocol, template, mode, language'
    Assert-Equal $init['state']['form']['name'] 'nas01' 'init carries the state'
    Assert-Equal $init['state']['form']['date'] '2026-12-19' 'a date in the state stays text'
    Assert-Equal ($init['theme'] -is [System.Collections.IDictionary]) $true 'init carries the theme'
    Assert-Equal ($init['i18n'].Count -gt 0) $true 'init carries the texts'
    Assert-Equal $init['state']['sites'].Count 2 'arrays in the state stay arrays'
    Assert-Equal (Connect-Renderer @{ lang = 'de' }).Init['lang'] 'de' 'language of the renderer is used'
    Assert-Equal (Connect-Renderer @{ lang = 'xx' }).Init['lang'] 'en' 'unknown language falls back to the default'

    foreach ($token in 'wrong', $null) {
        $c = Connect-Client
        Send-Message $c @{ type = 'hello'; protocol = 1; token = $token }
        Assert-Equal (Receive-Message $c)['code'] 'bad_token' "token '$token' is refused"
        Assert-Equal (Receive-Message $c)['type'] '_closed' 'connection is closed after a bad token'
    }
    $c = Connect-Client
    Send-Message $c @{ type = 'hello'; protocol = 2; token = $script:app.Token }
    Assert-Equal (Receive-Message $c)['code'] 'protocol_mismatch' 'other protocol version is refused'
    $c = Connect-Client
    Send-Message $c @{ type = 'event'; name = 'form.save' }
    Assert-Equal (Receive-Message $c)['code'] 'bad_message' 'nothing works before hello'
    Assert-Equal (Receive-Message $c)['type'] '_closed' 'connection is closed after a wrong first message'
    $c = Connect-Client
    Wait-Task ($c.SendAsync([System.ArraySegment[byte]]::new([System.Text.Encoding]::UTF8.GetBytes('{nope')), 'Text', $true, $none))
    Assert-Equal (Receive-Message $c)['code'] 'bad_message' 'broken JSON is refused'
    Assert-Equal (Get-Content -LiteralPath $logFile -Raw).Contains($script:app.Token) $false 'the token is not in the log'
    Assert-Equal ((Get-Content -LiteralPath $logFile -Raw) -match 'renderer connected \(web\)') $true 'connections are in the log'

    # ---- change -----------------------------------------------------------------------
    Start-TestApp
    $a = (Connect-Renderer).Client
    $b = (Connect-Renderer).Client
    Send-Message $a @{ type = 'change'; path = 'form.name'; value = 'nas02' }
    $msg = Receive-Message $b
    Assert-Equal @($msg['type'], $msg['ops'].Count, $msg['ops'][0]['path'], $msg['ops'][0]['value']) @('patch', 1, 'form.name', 'nas02') 'a change reaches the other renderer'
    Assert-Equal $script:app.Get('form.name') 'nas02' 'a change updates the state'
    Send-Message $a @{ type = 'change'; path = 'version'; value = 'x' }
    Assert-Equal (Receive-Message $a)['code'] 'bad_message' 'a change outside the input bindings is refused (and the sender got no patch before)'
    Assert-Equal $script:app.Get('version') '0.1.0' 'the refused change did not touch the state'
    Send-Message $a @{ type = 'change'; path = 'me.view.devices'; value = @{ widths = @{ ip = 90 } } }
    Assert-Equal (Receive-Message $b)['ops'][0]['path'] 'me.view.devices' 'what the user arranged reaches the other renderer'
    Assert-Equal $script:app.Get('me.view.devices.widths.ip') 90 'what the user arranged is in the state'
    Send-Message $a @{ type = 'blink' }
    Assert-Equal (Receive-Message $a)['code'] 'unknown_type' 'unknown message type is reported, connection stays'

    # ---- events -----------------------------------------------------------------------
    Start-TestApp
    $seen = [System.Collections.Generic.List[object]]::new()
    $script:app.On('device.open', { param($data, $app) $seen.Add($data['row_key']); $app.Set('status.message', 'opened') })
    $script:app.On('*', { param($name, $data, $app) $seen.Add($name) })
    $script:app.On('form.save', { param($data, $app) throw 'secret detail' })
    $c = (Connect-Renderer).Client
    Send-Message $c @{ type = 'event'; name = 'device.open'; source = 'devices'; data = @{ row_key = 2 } }
    $op = (Receive-Message $c)['ops'][0]
    Assert-Equal @($op['path'], $op['value']) @('status.message', 'opened') 'handler runs and Set sends a patch'
    Send-Message $c @{ type = 'event'; name = 'tab.changed' }
    Send-Message $c @{ type = 'event'; name = 'form.save' }
    $msg = Receive-Message $c
    Assert-Equal @($msg['type'], $msg['level']) @('notify', 'error') 'a failing handler is reported to the renderer'
    Assert-Equal $msg['text'].Contains('secret') $false 'the renderer gets no details of the failure'
    Assert-Equal (Get-Content -LiteralPath $logFile -Raw).Contains('secret detail') $true 'the log has the details of the failure'
    Assert-Equal $seen.ToArray() @(2, 'tab.changed') 'named handler and * handler were called'
    $script:app.Remove('form.notes')
    $op = (Receive-Message $c)['ops'][0]
    Assert-Equal @($op['path'], $op['remove']) @('form.notes', $true) 'Remove sends a patch'
    $script:app.Update([ordered]@{ 'form.port' = 22; 'a.b.c' = @(1) })
    $ops = (Receive-Message $c)['ops']
    Assert-Equal @($ops[0]['path'], $ops[0]['value'], $ops[1]['path'], ($ops[1]['value'] -is [array])) @('form.port', 22, 'a.b.c', $true) 'Update sends one patch, a one-element array stays an array'
    Assert-Equal $script:app.Get('a.b.c.0') 1 'Update creates missing parents'
    $before = $script:app.Get('devices').Count
    $script:app.Remove('devices.0')
    Assert-Equal @($script:app.Get('devices').Count, $script:app.Get('devices.0.id')) @(($before - 1), 2) 'Remove takes an entry out of an array'
    Assert-Equal $script:app.Get('nope.x', 'fallback') 'fallback' 'Get returns the default for a missing path'

    # ---- rows -------------------------------------------------------------------------
    $null = Receive-Message $c   # patch of Remove
    $calls = [System.Collections.Generic.List[object]]::new()
    $script:app.Rows('log', {
            param($offset, $count, $sort)
            $calls.Add(@($offset, $count, $sort))
            $rows = [System.Collections.Generic.List[object]]::new()
            for ($i = 0; $i -lt $count; $i++) { $rows.Add(@{ nr = $offset + $i }) }
            @{ total = 5000; rows = $rows }
        })
    Send-Message $c @{ type = 'rows_request'; id = 'log'; offset = 200; count = 3; sort = @{ key = 'nr'; dir = 'desc' } }
    $msg = Receive-Message $c
    Assert-Equal @($msg['type'], $msg['id'], $msg['offset'], $msg['total'], $msg['rows'].Count, $msg['rows'][2]['nr']) @('rows', 'log', 200, 5000, 3, 202) 'rows_request is answered by the provider'
    Assert-Equal @($calls[0][0], $calls[0][1], $calls[0][2]['dir']) @(200, 3, 'desc') 'the provider gets offset, count and sort'
    Send-Message $c @{ type = 'rows_request'; id = 'log'; offset = 0; count = 1000000000 }
    Assert-Equal (Receive-Message $c)['rows'].Count 1000 'a renderer cannot ask for everything at once'
    Send-Message $c @{ type = 'rows_request'; id = 'log'; offset = 0; count = 1 }
    Assert-Equal ((Receive-Message $c)['rows'] -is [array]) $true 'one row is still a list'
    Send-Message $c @{ type = 'rows_request'; id = 'nope'; offset = 0; count = 1 }
    Assert-Equal (Receive-Message $c)['code'] 'bad_message' 'rows_request for an unknown table is refused'

    # ---- notify, language, mode, close ------------------------------------------------
    $script:app.Notify('@msg.hello', 'success', 2)
    $msg = Receive-Message $c
    Assert-Equal @($msg['type'], $msg['level'], $msg['text'], $msg['timeout']) @('notify', 'success', '@msg.hello', 2.0) 'Notify reaches the renderer'
    $script:app.NotifyDesktop('done', 'info', 'show')
    $msg = Receive-Message $c
    Assert-Equal @($msg['type'], $msg['text'], $msg['desktop'], $msg['event']) @('notify', 'done', $true, 'show') 'NotifyDesktop reaches the renderer'
    $script:app.NotifyDesktop('done', 'info', '')
    Assert-Equal (Receive-Message $c).Contains('event') $false 'without an event a click does nothing'
    $script:app.SetLang('de')
    $msg = Receive-Message $c
    Assert-Equal @($msg['lang'], $msg.Contains('region')) @('de', $false) 'SetLang sends init again, without a region as long as none is chosen'
    $script:app.SetRegion('de-CH')
    Assert-Equal (Receive-Message $c)['region'] 'de-CH' 'SetRegion sends init again'
    $script:app.SetRegion('de-CH')   # nothing new, nothing sent
    $script:app.SetRegion('')
    Assert-Equal (Receive-Message $c).Contains('region') $false 'an empty region: the one of the renderer'
    $refused = $false
    try { $script:app.SetRegion('de_DE') } catch { $refused = $true }
    Assert-Equal $refused $true 'what is no region code is refused'
    $script:app.SetMode('dark')
    Assert-Equal (Receive-Message $c)['mode'] 'dark' 'SetMode sends init again'
    $script:app.RefreshRows('log')
    Assert-Equal (Receive-Message $c)['reset'] $true 'RefreshRows reaches the renderer'
    # like a real renderer, the client is already reading when the application ends
    $buffer = [byte[]]::new(1024)
    $task = $c.ReceiveAsync([System.ArraySegment[byte]]::new($buffer), $none)
    $script:app.Close()
    Wait-Task $task
    $text = if ($task.IsCompletedSuccessfully) { [System.Text.Encoding]::UTF8.GetString($buffer, 0, $task.Result.Count) } else { "$($task.Exception)" }
    Assert-Equal $text '{"type":"close"}' 'Close tells the renderer'

    # a handler that ends the application, and a renderer that answers: no waiting for the time limit
    Start-TestApp
    $script:app.On('app.quit', { param($data, $app) $watch = [System.Diagnostics.Stopwatch]::StartNew(); $app.Close(); $script:closing = $watch.ElapsedMilliseconds })
    $c = (Connect-Renderer).Client
    Send-Message $c @{ type = 'event'; name = 'app.quit' }
    $task = $c.ReceiveAsync([System.ArraySegment[byte]]::new($buffer), $none)
    $answer = $c.CloseOutputAsync('NormalClosure', '', $none)
    Wait-Task $task
    Wait-Task $answer
    Assert-Equal ([System.Text.Encoding]::UTF8.GetString($buffer, 0, $task.Result.Count)) '{"type":"close"}' 'Close in a handler tells the renderer'
    # Only the own waiting counts (it ends after 1000 ms at the latest): Windows itself takes about 1.5 s more to
    # close a listener after a renderer has answered. The whole must just not hang.
    $line = "$(Get-Content -LiteralPath $logFile -Tail 1)"
    Assert-Equal ($line -match 'answered (\d+) \[Closed\]' -and [int]$Matches[1] -lt 900) $true "Close does not wait longer than the renderer needs: $line"
    Assert-Equal ($script:closing -lt 5000) $true "Close does not hang (took $($script:closing) ms): $line"

    # ---- web files and origin ---------------------------------------------------------
    Start-TestApp
    $index = Get-Http '/'
    Assert-Equal @($index.Status, $index.Type) @(200, 'text/html') 'the start page is served'
    Assert-Equal ($index.Head -match '(?im)^X-Content-Type-Options: *nosniff') $true 'answers carry the security headers'
    Assert-Equal ($index.Head -match "(?im)^Content-Security-Policy: *frame-ancestors 'self'") $true 'foreign pages cannot show the window in a frame'
    $etag = if ($index.Head -match '(?im)^ETag: *(\S+)') { $Matches[1] } else { 'none' }
    $again = Get-Http '/' -Known "`"other`", W/$etag"
    Assert-Equal @($again.Status, ($again.Head -match '\r\n\r\n$'), ($again.Head -match '(?im)^Content-Security-Policy:')) @(304, $true, $true) 'an unchanged page is not sent again'
    Assert-Equal (Get-Http '/' -Known '"other"').Status 200 'a changed page is sent'
    Assert-Equal (Get-Http '/core.js').Type 'text/javascript' 'scripts have the right type'
    Assert-Equal (Get-Http '/vendor/webawesome/components/button/button.js').Status 200 'vendor files are served'
    foreach ($path in '/../python/uikit/app.py', '/../catalog/state.json', '/%2e%2e/README.md', '/..%2fREADME.md', '/nope.js', '/vendor') {
        # any refusal is right: Windows itself answers '..' before the request reaches the application
        $status = (Get-Http $path).Status
        Assert-Equal ($status -ge 400 -and $status -lt 500) $true "nothing outside web/ is served: $path (status $status)"
    }
    Assert-Equal (Connect-Client -Origin 'http://evil.example').State.ToString() 'Closed' 'websocket from another site is refused'
    Assert-Equal (Connect-Client -Origin "http://127.0.0.1:$($script:app.Port)").State.ToString() 'Open' 'websocket from the own page is accepted'
    $script:app.Close()

    # ---- icon -------------------------------------------------------------------------
    $iconFile = Join-Path $tmp 'uikit_ps_icon.png'
    $titled = @{ uikit = 1; root = @{ type = 'window'; title = 'Files - {name}'; children = @(@{ type = 'text'; text = 'x' }) } }
    $setIcon = { param([byte[]]$Size) [System.IO.File]::WriteAllBytes($iconFile, [byte[]](@(137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82) + $Size)) }
    foreach ($size in @(0, 0, 1, 0, 0, 0, 1, 0), @(0, 0, 4, 0, 0, 0, 2, 0), @(0)) {
        & $setIcon $size
        $problem = ''
        try { $null = New-UikitApp -Template $template -Document $titled -Icon $iconFile } catch { $problem = $_.Exception.Message }
        Assert-Equal ($problem -like '*icon*') $true "an icon that cannot be installed is refused: $size"
    }
    & $setIcon @(0, 0, 2, 0, 0, 0, 2, 0)
    foreach ($open in $false, $true) {
        $script:app = New-UikitApp -Template $template -Document $titled -State @{ name = 'x' } -Icon $iconFile -NoToken:$open
        $null = $script:app.Start()
        Assert-Equal @((Get-Http '/icon.png').Type, (Get-Http '/manifest.webmanifest').Status) @('image/png', $(if ($open) { 200 } else { 404 })) "icon and manifest, without token: $open"
        $page = [System.Text.Encoding]::UTF8.GetString($script:app.Index([System.IO.File]::ReadAllBytes((Join-Path $root 'web' 'index.html'))))
        Assert-Equal @($page.Contains('rel="icon"'), $page.Contains('rel="manifest"')) @($true, $open) "links in the page, without token: $open"
        $script:app.Close()
    }
    $manifest = ConvertFrom-Json -AsHashtable ([System.Text.Encoding]::UTF8.GetString($script:app.Manifest('de-DE,de;q=0.9')))
    Assert-Equal @($manifest['name'], $manifest['theme_color'], $manifest['icons'][0]['sizes']) @('Files', '#2563eb', '512x512') 'the manifest names title, colour and size'
    Remove-Item -LiteralPath $iconFile

    # ---- templates --------------------------------------------------------------------
    $doc = ConvertFrom-Json -InputObject (Get-Content -LiteralPath $template -Raw) -AsHashtable -DateKind String
    $problem = ''
    try { $null = New-UikitApp -Template $template -Renderer native } catch { $problem = $_.Exception.Message }
    Assert-Equal ($problem -match "element 'chart' is web only") $true 'native refuses web-only elements'
    $doc['root']['children'] += @{ type = 'blink' }
    $problem = ''
    try { $null = New-UikitApp -Template $template -Document $doc } catch { $problem = $_.Exception.Message }
    Assert-Equal ($problem.Length -gt 0) $true 'an invalid template is refused at start'
    $small = @{ uikit = 1; root = @{ type = 'window'; title = 'Small'; children = @(@{ type = 'input'; id = 'n'; label = 'Name'; value = '{name}' }) } }
    $script:app = New-UikitApp -Template (Join-Path $tmp 'not-there.ui.json') -Document $small -State @{ name = 'x' } -Renderer native -NoToken
    $null = $script:app.Start()
    $c = Connect-Client
    Send-Message $c @{ type = 'hello'; protocol = 1; renderer = 'native' }
    Assert-Equal (Receive-Message $c)['template']['root']['title'] 'Small' 'a template built at run time works, also without token'
    Send-Message $c @{ type = 'change'; path = 'name'; value = 'y' }
    Send-Message $c @{ type = 'blink' }
    $null = Receive-Message $c
    Assert-Equal $script:app.Get('name') 'y' 'its input binding is writable'
    $script:app.Close()

    # ---- repeat -----------------------------------------------------------------------
    $input_ = { param($id, $value) @{ type = 'input'; id = $id; label = 'Name'; value = $value } }
    $lists = @{ uikit = 1; root = @{ type = 'window'; title = 'Lists'; children = @(
                @{ type = 'repeat'; items = '{a}'; children = @(@{ type = 'column'; children = @(
                                (& $input_ 'n' '{.name}'), (& $input_ 'q' '{q}'),
                                @{ type = 'repeat'; items = '{.b}'; children = @(& $input_ 'x' '{.x}') },
                                @{ type = 'repeat'; items = '{.c}'; children = @(
                                        @{ type = 'repeat'; items = '{.}'; children = @(& $input_ 'v' '{.}') }) }) }) }) } }
    $state = @{ q = ''; a = @(@{ name = 'one'; b = @(@{ x = '1' }); c = @(, @('p', 'q')) }, @{ name = 'two'; b = @(); c = @() }) }
    $script:app = New-UikitApp -Template (Join-Path $tmp 'not-there.ui.json') -Document $lists -State $state -NoToken
    $null = $script:app.Start()
    $c = (Connect-Renderer).Client
    foreach ($path in 'q', 'a.1.name', 'a.0.b.0.x', 'a.0.c.0.1') {
        Send-Message $c @{ type = 'change'; path = $path; value = 'new' }
        Send-Message $c @{ type = 'blink' }
        Assert-Equal (Receive-Message $c)['code'] 'unknown_type' "input in a list may change '$path'"
        Assert-Equal $script:app.Get($path) 'new' "the state has the change of '$path'"
    }
    foreach ($path in 'a.2.name', 'a.x.name', 'a.-1.name', 'a.*.name', 'a.99999999999.name', 'a.0', 'a.0.other',
        'a.0.b.1.x', 'a.1.b.0.x', 'a.0.b.*.x', 'a.0.b.0.y', 'a.0.c.0.2') {
        Send-Message $c @{ type = 'change'; path = $path; value = 'bad' }
        Assert-Equal (Receive-Message $c)['code'] 'bad_message' "no entry or not an input: '$path' is refused"
    }
    Assert-Equal ((ConvertTo-Json -InputObject $script:app.State -Depth 20).Contains('bad')) $false 'refused changes did not touch the state'
    $script:app.Close()

    # ---- long runs --------------------------------------------------------------------
    $folder = Join-Path $tmp "uikit_ps_runs_$PID"
    $null = New-Item -ItemType Directory -Path $folder -Force
    $scripts = @{
        good = 'param([int]$Count) foreach ($i in 1..$Count) { Write-Host "line $i" }
            Write-Progress -Activity a -Status half -PercentComplete 50; Start-Sleep -Milliseconds 600
            Write-Error soft -ErrorAction Continue; "first"; "report.csv"; exit 0'
        output = 'Write-Host one; "two"; Write-Warning three; [pscustomobject]@{ Name = "four"; Size = 5 }; "x" * 300; 6'
        code = 'Write-Progress -Activity a -Status "how long?"; "partial.csv"; exit 3'
        throws = 'throw "no connection"'
        polite = 'param($File) Write-Host ready; while (-not (Test-Path -LiteralPath $File)) { Start-Sleep -Milliseconds 50 }; "part.csv"'
        deaf = 'Write-Host ready; try { Start-Sleep -Seconds 120 } finally { Set-Content -LiteralPath "$PSCommandPath.pending" -Value left }'
        stuck = 'Write-Host ready; try { Start-Sleep -Seconds 120 } finally { [System.Threading.Thread]::Sleep(120000) }'
        dies = 'Stop-Process -Id $PID -Force'
        objects = '"before"; [pscustomobject]@{ Name = "a"; Size = 10; When = [datetime]"2026-12-25 14:30:00"; "{x}" = 1, 2 }
            Write-Warning careful; [pscustomobject]@{ name = "b"; Size = 9.5; Extra = @{ k = "v" }; Big = [long]::MaxValue }
            Get-Item -LiteralPath $PSCommandPath; @{ hash = 1 }; "x" | Format-Table; "after"; [pscustomobject]@{ Name = "beyond" }'
        wide = '$o = [ordered]@{}; foreach ($i in 1..32) { $o["p$i"] = $i }; [pscustomobject]$o; throw "broke"'
        endless = '[pscustomobject]@{ A = 1 }; Write-Host ready; Start-Sleep -Seconds 120'
    }
    foreach ($name in $scripts.Keys) { Set-Content -LiteralPath (Join-Path $folder "$name.ps1") -Value $scripts[$name] }
    $path = { param($name) Join-Path $folder "$name.ps1" }
    $cancel = Join-Path $folder 'stop.cancel'
    $doc = @{ uikit = 1; root = @{ type = 'window'; title = 'Runs'; children = @(@{ type = 'text'; text = '{run.phase}' }) } }
    $script:app = New-UikitApp -Template (Join-Path $tmp 'not-there.ui.json') -Document $doc -State @{ run = @{ folder = 'own' } } -LogPath $logFile
    $script:app.On('run.ended', { param($data, $app) $app.Set('seen', "$($app.Get('run.phase')) $($app.Get('run.running'))") })
    $script:app.On('jobs.code.ended', { param($data, $app) throw 'broken handler' })
    $null = $script:app.Start()

    function Wait-State {
        # Step the application until the state value is there; returns the seconds it took.
        param([string]$Path, $Value)
        $watch = [System.Diagnostics.Stopwatch]::StartNew()
        while ($script:app.Get($Path) -cne $Value) {
            if ($watch.Elapsed.TotalSeconds -gt 30) { throw "timeout: $Path is '$($script:app.Get($Path))', not '$Value'" }
            $script:app.Step(50)
        }
        $watch.Elapsed.TotalSeconds
    }

    $c = (Connect-Renderer).Client
    # all at once: runs in different areas do not disturb each other, and the hard stop takes 10 s
    Assert-Equal $script:app.StartRun('run', (& $path 'good'), @{ Count = 250 }) $true 'a run starts'
    Assert-Equal (Receive-Message $c)['ops'][0]['path'] 'run.running' 'the renderer sees the start'
    Assert-Equal $script:app.StartRun('run', (& $path 'good'), @{ Count = 1 }) $false 'a second start in the same area is refused'
    foreach ($name in 'code', 'throws', 'dies', 'output') { $null = $script:app.StartRun("jobs.$name", (& $path $name), @{}) }
    $null = $script:app.StartRun('jobs.deaf', (& $path 'deaf'), @{}, $cancel)
    $null = $script:app.StartRun('jobs.nofile', (& $path 'deaf'), $null)
    $null = $script:app.StartRun('jobs.stuck', (& $path 'stuck'), $null)
    foreach ($name in 'deaf', 'nofile', 'stuck') { $null = Wait-State "jobs.$name.last" 1 }
    $null = $script:app.CancelRun('jobs.stuck')
    Assert-Equal $script:app.CancelRun('jobs.deaf') $true 'a run can be cancelled'
    Assert-Equal @($script:app.Get('jobs.deaf.phase'), (Test-Path -LiteralPath $cancel)) @('cancelling', $true) 'cancelling creates the cancel file'
    $deaf = [System.Diagnostics.Stopwatch]::StartNew()
    $null = $script:app.CancelRun('jobs.nofile')
    Assert-Equal ((Wait-State 'jobs.nofile.phase' 'stopped') -lt 5) $true 'without a cancel file a run is stopped at once'
    Assert-Equal (Test-Path -LiteralPath "$(& $path 'deaf').pending") $true 'its finally block still ran'
    $null = Wait-State 'jobs.stuck.phase' 'stopped'
    Assert-Equal ($deaf.Elapsed.TotalSeconds -lt 8) $true 'a script stuck in its finally block is killed'

    $null = Wait-State 'run.running' $false
    $run = $script:app.Get('run')
    Assert-Equal @($run['phase'], $run['percent'], $run['status'], $run['result'], $run['exit_code'], $run['folder']) @('done', 100, 'half', 'report.csv', 0, 'own') 'end of a good run'
    Assert-Equal $script:app.Get('seen') 'done False' 'the handler run.ended sees the final state'
    Assert-Equal @($run['log'].Count, $run['last'], $run['log'][199]['nr'], $run['log'][198]['line']) @(200, 253, 253, 'report.csv') 'the last 200 log lines, newest last'
    Assert-Equal @($run['log'] | Where-Object { $_['line'] -like 'ERROR: *soft' }).Count 1 'errors of the script are in the log'
    $null = Wait-State 'jobs.output.running' $false
    $lines = @($script:app.Get('jobs.output.log') | ForEach-Object { "$($_['line'])".Trim() } | Where-Object { $_ })
    Assert-Equal $lines @('one', 'two', 'WARNING: three', 'Name Size', '---- ----', 'four    5', ('x' * 300), '6') 'output and warnings are in the log, in order'
    Assert-Equal $script:app.Get('jobs.output.result') '6' 'the result stays the last output'

    # objects as rows, on request
    $script:tables = @{}
    foreach ($name in 'objects', 'wide', 'endless') {
        $script:app.On("jobs.$name.ended", { param($data, $app) $script:tables[$name] = $data }.GetNewClosure())
        $null = $script:app.StartRun("jobs.$name", (& $path $name), [ordered]@{}, '', 3)
    }
    $null = Wait-State 'jobs.endless.last' 1
    $null = $script:app.CancelRun('jobs.endless')
    foreach ($name in 'objects', 'wide', 'endless') { $null = Wait-State "jobs.$name.running" $false }
    $table = $script:tables['objects']
    Assert-Equal @($table['columns'] | ForEach-Object { "$($_['key']) $($_['title']) $($_['align'])" }) @('c1 Name start', 'c2 Size end',
        'c3 When start', 'c4 { x } start', 'c5 Extra start', 'c6 Big start', 'c7 LastWriteTime start', 'c8 Length end') 'columns: all properties in order, of a file those the console shows'
    Assert-Equal @($table['formats'].Keys | Sort-Object | ForEach-Object { "$_ $($table['formats'][$_])" }) @('c2 number', 'c3 datetime', 'c7 datetime') 'formats: dates and numbers with decimals, whole numbers none'
    Assert-Equal @($table['rows'][0]['c1'], $table['rows'][0]['c2'], $table['rows'][0]['c3'],$table['rows'][0]['c4']) @('a', 10, '2026-12-25 14:30:00', '1, 2') 'values of the first row'
    Assert-Equal @($table['rows'][1]['c1'], $table['rows'][1]['c2'], $table['rows'][1]['c5'], $table['rows'][1]['c6']) @('b', 9.5, '@{k=v}', '9223372036854775807') 'values of the second row'
    Assert-Equal @($table['rows'].Count, $table['rows'][2]['nr'], $table['rows'][2]['c1'], $table['total'], $table['omitted'].Count) @(3, 3, 'objects.ps1', 4, 0) 'no more rows than asked for, and the number of all'
    $lines = @($script:app.Get('jobs.objects.log') | ForEach-Object { "$($_['line'])".Trim() } | Where-Object { $_ })
    Assert-Equal @($lines[0], ($lines -contains 'WARNING: careful'), ($lines -contains 'hash 1' -or ($lines -match '^hash\s+1$').Count -eq 1), $lines[-1], ($lines -match 'beyond').Count) @('before', $true, $true, 'after', 0) 'texts and dictionaries stay in the log'
    Assert-Equal @($script:app.Get('jobs.objects.result'), $script:app.Get('jobs.objects.phase')) @('after', 'done') 'the result is the last text'
    $table = $script:tables['wide']
    Assert-Equal @($script:app.Get('jobs.wide.phase'), $table['columns'].Count, "$($table['omitted'])", $table['rows'][0]['c30'], $table['total']) @('failed', 30, 'p31 p32', 30, 1) 'at most 30 columns; a failed run keeps its rows'
    Assert-Equal @($script:app.Get('jobs.endless.phase'), $script:tables['endless']['rows'].Count, $script:app.Get('jobs.endless.exit_code')) @('stopped', 1, $null) 'a stopped run keeps its rows'

    $null = Wait-State 'jobs.code.running' $false
    $run = $script:app.Get('jobs.code')
    Assert-Equal @($run['phase'], $run['percent'], $run['status'], $run['result'], $run['exit_code']) @('failed', 0, 'how long?', 'partial.csv', 3) 'exit code not 0: failed'
    Assert-Equal ((Get-Content -LiteralPath $logFile -Raw) -match "handler for 'jobs\.code\.ended' failed:[\s\S]*broken handler") $true 'an error in an ended handler is in the log'
    $null = Wait-State 'jobs.throws.running' $false
    $run = $script:app.Get('jobs.throws')
    Assert-Equal @($run['phase'], $run['result'], $run['exit_code'], $run['log'][0]['line']) @('failed', 'no connection', $null, 'ERROR: no connection') 'a script that throws: failed with its message'
    $null = Wait-State 'jobs.dies.running' $false
    Assert-Equal $script:app.Get('jobs.dies.phase') 'failed' 'a script whose process is killed: failed'

    $null = Wait-State 'jobs.deaf.phase' 'stopped'
    Assert-Equal ($deaf.Elapsed.TotalSeconds -ge 10 -and $deaf.Elapsed.TotalSeconds -lt 15) $true "a script that ignores the cancel file is stopped after 10 s (took $($deaf.Elapsed.TotalSeconds))"
    Assert-Equal (Test-Path -LiteralPath $cancel) $false 'the cancel file is gone after the run'
    Assert-Equal $script:app.CancelRun('jobs.deaf') $false 'nothing to cancel after the end'

    Set-Content -LiteralPath $cancel -Value ''   # left over: must not cancel the new run
    $null = $script:app.StartRun('run', (& $path 'polite'), @{ File = $cancel }, $cancel)
    $null = Wait-State 'run.last' 1
    Assert-Equal @($script:app.Get('run.phase'), (Test-Path -LiteralPath $cancel)) @('running', $false) 'a cancel file left over is removed before the start'
    $null = $script:app.CancelRun('run')
    $null = Wait-State 'run.running' $false
    Assert-Equal @($script:app.Get('run.phase'), $script:app.Get('run.result')) @('cancelled', 'part.csv') 'a script that sees the cancel file ends as cancelled'

    $null = $script:app.StartRun('run', (& $path 'polite'), @{ File = $cancel }, $cancel)
    $null = Wait-State 'run.last' 1
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $script:app.Close()
    Assert-Equal @($script:app.Get('run.phase'), ($watch.Elapsed.TotalSeconds -lt 5)) @('cancelled', $true) 'Close cancels a run and waits for it'
    Assert-Equal $script:app.Runs.Count 0 'no run is left'

    # ended handlers while the application ends
    $script:app.On('run.ended', { param($data, $app) $app.Set('seen', "restarted $($app.StartRun('next', (& $path 'deaf'), $null))") })
    $null = $script:app.Start()
    $null = $script:app.StartRun('run', (& $path 'deaf'), $null)
    $script:app.Close()
    Assert-Equal @($script:app.Get('seen'), $script:app.Runs.Count) @('restarted False', 0) 'no new run while closing'

    foreach ($area in 'run', 'other') { $script:app.On("$area.ended", { param($data, $app) $app.Close() }) }
    $null = $script:app.Start()
    foreach ($area in 'run', 'other') { $null = $script:app.StartRun($area, (& $path 'code'), $null) }
    foreach ($run in @($script:app.Runs.Values)) { $null = $run.Handle.AsyncWaitHandle.WaitOne(30000) }   # both are over in the same step
    $script:app.Step(50)
    Assert-Equal @($script:app.Runs.Count, $script:app.Get('run.phase'), $script:app.Get('other.phase')) @(0, 'failed', 'failed') 'an ended handler may call Close'
} finally {
    if ($script:app) { $script:app.Close() }
    if ((Test-Path variable:folder) -and (Test-Path -LiteralPath $folder)) { Remove-Item -LiteralPath $folder -Recurse -Force }
}

Write-Host "$($script:checks) checks, $($script:failed) failed"
if ($script:failed -gt 0) { exit 1 }
exit 0
