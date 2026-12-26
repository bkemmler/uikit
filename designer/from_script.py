"""A form for an existing PowerShell script: template, state and the functions of the start script.

read() asks read-script.ps1 for the parameters; the script itself is only parsed, never run.
build() makes the window from that. Afterwards everything is an ordinary project of the designer.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

READER = Path(__file__).resolve().parent / "read-script.ps1"
# shortcut: goes by the name alone, better by the type once scripts declare their secrets as [securestring]
SECRET = re.compile(r"pass(word|wort|wd|phrase|code)|kennwort|pwd|secret|geheim|token|credential|connection_?string|"
                    r"(api|access|private|shared|account)_?key", re.IGNORECASE)

# Generated for a form with fields; the start script has $app, On and Start-Target around it.
REMEMBER = """
    # Values of the last run, filled in at the next start and kept as plain text in the file below.
    # Only the fields named here, never put a secret on the list. An empty list, @(), remembers nothing.
    $remember = @(__NAMES__)
    $lastPath = Join-Path $PSScriptRoot '__FILE__'
    $defaults = @{}
    foreach ($field in $app.Get('form').GetEnumerator()) { $defaults["form.$($field.Key)"] = $field.Value }
    if ($remember.Count -and (Test-Path -LiteralPath $lastPath)) {
        try {
            $last = ConvertFrom-Json -InputObject (Get-Content -LiteralPath $lastPath -Raw -Encoding utf8) -AsHashtable -DateKind String
            $values = @{}
            foreach ($key in $remember) {
                if ($defaults.ContainsKey("form.$key") -and $last.Contains($key)) { $values["form.$key"] = $last[$key] }
            }
            if ($values.Count) { $app.Update($values + @{ 'ui.remembered' = $true }) }
        } catch { $app.Log('WARN', "the values of the last run cannot be read, the form starts with its defaults: $($_.Exception.Message)") }
    }

    function Save-LastValue {
        param($app)
        if (-not $remember.Count) { return }
        $form = $app.Get('form')
        $values = [ordered]@{}
        foreach ($key in $remember) { if ($form.Contains($key)) { $values[$key] = $form[$key] } }
        try { ConvertTo-Json -InputObject $values | Set-Content -LiteralPath $lastPath -Encoding utf8 }
        catch { $app.Log('WARN', "the values of this run cannot be remembered: $($_.Exception.Message)") }
    }"""

# Generated for every form, below Get-TargetParameter.
RESULT = r"""
    $script:all = @()        # every row of the last result; the state holds the ones that are shown
    $script:found = @()      # its columns
    $script:partial = ''     # why it is not the whole result; empty: it is

    # The objects of a run in the table "result". Other columns than before: the window is built again with them.
    function Show-Result {
        param($app, $data)
        if (-not $data.Count) { return }   # $maxRows is 0
        $rows = $data['rows']
        $done = $app.Get('run.phase') -eq 'done'
        $number = { $args[0].ToString('N0', [cultureinfo]::InvariantCulture) }
        $script:partial = if (-not $done) { 'The script did not finish.' }
        elseif ($data['total'] -gt $rows.Count) { "Only $(& $number $rows.Count) of $(& $number $data['total']) rows are here." }
        else { '' }
        if ($done -and -not $data['columns'].Count) {   # nothing there any more: the kept result has the names of what is gone
            $kept = Get-Kept $app
            $nr = 0
            if ($kept) { $data['columns'] = @(foreach ($title in $kept['columns']) { $nr++; @{ key = "c$nr"; title = $title; align = 'start' } }) }
            if ($kept -and $kept['formats'] -is [System.Collections.IDictionary]) { $data['formats'] = $kept['formats'] }
        }
        # dates and numbers with decimals appear as the region writes them, see -Region at the top
        foreach ($column in $data['columns']) { if ($data['formats'][$column['key']]) { $column['format'] = $data['formats'][$column['key']] } }
        foreach ($row in $rows) {   # a file in JSON gives 1.50 back as 1.5
            foreach ($key in @($row.Keys)) { if ($row[$key] -is [decimal]) { $row[$key] = [double]$row[$key] } }
        }
        $notes = @(
            if (-not $done) { 'Incomplete: the script did not finish.' }
            if ($data['total'] -gt $rows.Count) { "$(& $number $rows.Count) of $(& $number $data['total']) rows, also in the CSV." }
            elseif ($rows.Count) { "Rows: $(& $number $rows.Count)." }
            else { 'The script returned no objects.' }
            if ($data['omitted'].Count) { "Columns left out: $($data['omitted'] -join ', ')." })
        $table = Find-Element $app.Template['root'] 'result'
        if ($data['columns'].Count -and $table) {
            $describe = { "$($_['key']) $($_['align']) $($_['format']) $($_['title'])" }
            $own, $old = $table['columns'].Where({ $_['key'] -notmatch '^c\d+$' }, 'Split')   # own: columns of the window itself
            if (Compare-Object @($old | ForEach-Object $describe) @($data['columns'] | ForEach-Object $describe) -CaseSensitive) {
                $table['columns'] = @($own) + @(foreach ($column in $data['columns']) { $column + @{ sortable = $true } })
                $app.Set('result.view', @{})   # sorting and widths belong to the old columns
                $app.Load($app.Template)
            }
        }
        $script:all = @($rows)
        if ($data['columns'].Count) { $script:found = @($data['columns']) }
        $app.Set('compare.locked', $(if ($script:partial) { $script:partial } elseif (-not $rows.Count) { 'The result has no rows.' } else { '' }))
        Update-Comparison $app
        $news = @{ 'result.note' = $notes -join ' ' }
        if ($done -and $script:all.Count) { $news['ui.tab'] = 1 }
        $app.Update($news)
    }

    function Update-Row {
        param($app, $sort)
        $rows = $script:all
        if ($app.Get('compare.used') -and $app.Get('compare.changes')) { $rows = @($rows | Where-Object { $_['change'] }) }
        $app.Set('result.rows', @(Get-SortedRow $rows $sort))
    }

    function Find-Element {
        param($node, $id)
        if ($node['id'] -eq $id) { return $node }
        foreach ($child in $node['children']) { Find-Element $child $id }
    }

    function Get-SortedRow {
        param($rows, $sort)
        $key = 'nr'   # the order of the script
        if ($sort -and $sort['dir'] -in 'asc', 'desc') { $key = $sort['key'] }
        $rows | Sort-Object -Property @{ Expression = { $_[$key] }; Descending = $key -ne 'nr' -and $sort['dir'] -eq 'desc' }, @{ Expression = { $_['nr'] } }
    }

    # The call for the console. It asks for passwords and for the parameters in $asked, whose names sound like a secret.
    function Get-CommandText {
        param($params)
        $asked = @(__ASKED__)
        $booleans = @(__BOOLEANS__)   # no switches: they need their value
        $quote = { "'" + [System.Management.Automation.Language.CodeGeneration]::EscapeSingleQuotedStringContent("$($args[0])") + "'" }
        $text = "& $(& $quote ([System.IO.Path]::GetFullPath($targetScript)))"
        foreach ($entry in $params.GetEnumerator()) {
            $value = $entry.Value
            $name = & $quote $entry.Key
            $text += " -$($entry.Key)"
            if ($value -is [securestring]) { $text += " (Read-Host $name -AsSecureString)" }
            elseif ($value -is [pscredential]) { $text += " (Get-Credential -Message $name -UserName $(& $quote $value.UserName))" }
            elseif ($value -is [bool]) { if (-not $value -or $entry.Key -in $booleans) { $text += ":`$$value".ToLowerInvariant() } }
            elseif ($entry.Key -in $asked -and $value -is [array]) { $text += " ((Read-Host '$($entry.Key), separated by commas' -MaskInput) -split '\s*,\s*')" }
            elseif ($entry.Key -in $asked) { $text += " (Read-Host $name -MaskInput)" }
            elseif ($value -is [array] -or $value -is [string]) { $text += " $(@($value | ForEach-Object { & $quote $_ }) -join ', ')" }
            else { $text += " $value" }
        }
        return $text
    }"""

# Generated for every form.
COMPARE = r"""
    # The result kept for comparison, as plain text; written only by the button. Later results are compared with it.
    $keptPath = Join-Path $PSScriptRoot '__FILE__'

    # Reads the file every time: it may lie in a shared folder.
    function Get-Kept {
        param($app)
        $kept = $null
        $saved = ''
        if (Test-Path -LiteralPath $keptPath) {
            try {
                $kept = ConvertFrom-Json -InputObject (Get-Content -LiteralPath $keptPath -Raw -Encoding utf8) -AsHashtable -DateKind String
                if ($kept['key'] -cnotin $kept['columns'] -or @($kept['rows'] | Where-Object { $_ -isnot [System.Collections.IDictionary] }).Count) { throw 'rows or columns are missing' }
                $kept['date'] = ([datetimeoffset]$kept['kept']).ToString('yyyy-MM-dd HH:mm', [cultureinfo]::InvariantCulture)
                $saved = "Kept: $($kept['date']), rows: $(@($kept['rows']).Count), key column: $($kept['key'])."
            } catch {
                $kept = $null
                $saved = 'The kept result cannot be read, see the log file.'
                $app.Log('WARN', "the kept result cannot be read: $($_.Exception.Message)")
            }
        }
        $app.Set('compare.saved', $saved)
        return $kept
    }

    # Why this column cannot tell the rows apart; empty: it can.
    function Test-Key {
        param($column)
        $seen = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
        foreach ($row in $script:all) {
            $value = "$($row[$column['key']])"
            if ($value -eq '') { return "The key column $($column['title']) is empty in row $($row['nr'])." }
            if (-not $seen.Add($value)) { return "The key column $($column['title']) holds $value more than once." }
        }
        return ''
    }

    # What differs from the kept result: column "change" of the rows, plus the rows that are gone.
    function Update-Comparison {
        param($app)
        $script:all = @($script:all | Where-Object { -not $_['gone'] })
        foreach ($row in $script:all) { $row.Remove('change') }
        $news = @{ 'compare.used' = $false; 'compare.note' = '' }
        $kept = Get-Kept $app
        if ($kept) {
            $key = $script:found | Where-Object { $_['title'] -eq $kept['key'] } | Select-Object -First 1
            $reason = if ($script:partial) { $script:partial } elseif (-not $key) { "The key column $($kept['key']) is missing." } else { Test-Key $key }
            if ($reason) { $news['compare.note'] = "Not compared with the result of $($kept['date']). $reason" }
            else { $news = @{ 'compare.used' = $true; 'compare.note' = "Compared with $($kept['date']): $(Compare-Row $kept $key['key'])" } }
        } elseif ($app.Get('compare.saved')) { $news['compare.note'] = "Not compared. $($app.Get('compare.saved'))" }
        $app.Update($news)
        Update-Row $app $app.Get('result.view.sort')
    }

    function Compare-Row {
        param($kept, $key)
        $arrow = [char]0x2192
        $before = [System.Collections.Generic.Dictionary[string, object]]::new([StringComparer]::Ordinal)
        foreach ($row in $kept['rows']) { $before["$($row[$kept['key']])"] = $row }
        $only = @()
        $both = @(foreach ($column in $script:found) {
                $old = $kept['columns'] | Where-Object { $_ -eq $column['title'] } | Select-Object -First 1
                if ($old) { @{ key = $column['key']; title = $column['title']; old = $old } } else { $only += $column['title'] }
            })
        $titles = @($script:found | ForEach-Object { $_['title'] })
        $lost = @($kept['columns'] | Where-Object { $_ -notin $titles })
        $new = $changed = 0
        foreach ($row in $script:all) {
            $old = $null
            if (-not $before.Remove("$($row[$key])", [ref]$old)) { $row['change'] = 'New'; $new++; continue }
            $texts = @(foreach ($column in $both) {
                    $was = "$($old[$column['old']])"
                    $is = "$($row[$column['key']])"
                    if ($was.Equals($is)) { continue }
                    if (-not $was) { $was = '(empty)' }
                    if (-not $is) { $is = '(empty)' }
                    "$($column['title']): $was $arrow $is"
                })
            if ($texts.Count) { $row['change'] = $texts -join '; '; $changed++ }
        }
        $nr = $script:all.Count
        $script:all += @(foreach ($old in $before.Values) {
                $nr++
                $row = @{ nr = $nr; gone = $true; change = 'Removed' }
                foreach ($column in $both) { $row[$column['key']] = $old[$column['old']] }
                $row
            })
        $text = "$new new, $($before.Count) removed, $changed changed."
        if ($only.Count) { $text += " Columns only in this result: $($only -join ', ')." }
        if ($lost.Count) { $text += " Columns only in the kept one: $($lost -join ', ')." }
        return $text
    }

    # The dialog; it proposes the key column of the kept result, otherwise the first one that fits.
    function Show-Comparison {
        param($app)
        $kept = Get-Kept $app
        $news = @{ 'ui.compare' = $true }
        if (-not $app.Get('compare.locked')) {
            $columns = @($script:found | Where-Object { $kept -and $_['title'] -eq $kept['key'] }) + $script:found
            $fit = @($columns | Where-Object { -not (Test-Key $_) } | Select-Object -First 1) + $columns
            $news['compare.key'] = $fit[0]['key']
            $news['compare.keys'] = @($script:found | ForEach-Object { @{ value = $_['key']; label = $_['title'] } })
        }
        $app.Update($news)
    }

    function Save-Comparison {
        param($app)
        if ($app.Get('compare.locked')) { return }   # another window has started the script
        $key = $script:found | Where-Object { $_['key'] -eq $app.Get('compare.key') } | Select-Object -First 1
        $reason = if ($key) { Test-Key $key } else { 'Choose a key column.' }
        if ($reason) { $app.Notify($reason, 'warning'); return }
        $rows = @(foreach ($row in $script:all) {
                if ($row['gone']) { continue }
                $cells = [ordered]@{}
                foreach ($column in $script:found) { $cells[$column['title']] = $row[$column['key']] }
                $cells
            })
        $formats = @{}
        foreach ($column in $script:found) { if ($column['format']) { $formats[$column['key']] = $column['format'] } }
        $kept = [ordered]@{ kept =[datetimeoffset]::Now.ToString('yyyy-MM-ddTHH:mm:sszzz', [cultureinfo]::InvariantCulture)
            key = $key['title']; columns = @($script:found | ForEach-Object { $_['title'] }); formats = $formats; rows = $rows }
        try {   # not straight into the file: a full disk must not cost the result kept before
            ConvertTo-Json -InputObject $kept -Depth 4 | Set-Content -LiteralPath "$keptPath.tmp" -Encoding utf8
            Move-Item -LiteralPath "$keptPath.tmp" -Destination $keptPath -Force
        } catch {
            Remove-Item -LiteralPath "$keptPath.tmp" -ErrorAction SilentlyContinue
            $app.Log('WARN', "the result cannot be kept: $($_.Exception.Message)")
            $app.Notify('The result cannot be kept, see the log file.', 'error')
            return
        }
        $app.Update(@{ 'ui.compare' = $false; 'compare.changes' = $false })
        Update-Comparison $app
    }

    function Remove-Comparison {
        param($app)
        try { if (Test-Path -LiteralPath $keptPath) { Remove-Item -LiteralPath $keptPath } }
        catch {
            $app.Log('WARN', "the kept result cannot be deleted: $($_.Exception.Message)")
            $app.Notify('The kept result cannot be deleted, see the log file.', 'error')
            return
        }
        $app.Set('ui.compare', $false)
        Update-Comparison $app
    }"""

# Generated for a form with a follow-up script. Get-FollowParameter stands above it.
FOLLOW = r"""
    $followMap = [ordered]@{ __MAP__ }   # parameter = field with its column
    $followRequired = @(__REQUIRED__)
    $followBooleans = @(__BOOLEANS__)
    $script:next = $null     # calls waiting for the answer in the dialog
    $script:called = $null   # the follow-up run that is going on

    # Runs in its own process, as a script file: the follow-up script once per ticked row, one after the other.
    $followLoop = {
        param([string]$Path, [System.Collections.IDictionary]$Common, [string]$Calls)
        $folder = (Get-Location).Path
        $list = @(ConvertFrom-Json -InputObject $Calls -AsHashtable -DateKind String)
        $failed = $false
        for ($i = 0; $i -lt $list.Count; $i++) {
            Set-Location -LiteralPath $folder
            $status = "Row $($i + 1) of $($list.Count)"
            Write-Progress -Activity 'Follow-up' -Status $status -PercentComplete (100 * $i / $list.Count)
            Write-Host "--- $status ---"
            $params = @{}
            foreach ($entry in $Common.GetEnumerator()) { $params[$entry.Key] = $entry.Value }
            foreach ($entry in $list[$i]['values'].GetEnumerator()) { $params[$entry.Key] = $entry.Value }
            $reason = ''
            try {
                & $Path @params 2>&1 3>&1 | ForEach-Object {
                    if ($_ -is [System.Management.Automation.WarningRecord]) { Write-Host "WARNING: $_" }
                    elseif ($_ -is [System.Management.Automation.ErrorRecord]) {
                        Write-Host "ERROR: $_"
                        # programs write all sorts of things to stderr, their exit code decides
                        if (-not $reason -and $_.FullyQualifiedErrorId -notlike 'NativeCommandError*') { $reason = "$_" }
                    } else { $_ }
                } | Out-String -Stream | ForEach-Object { Write-Host $_ }
                if (-not $? -and -not $reason) { $reason = "exit code $LASTEXITCODE" }
            } catch {
                Write-Host "ERROR: $_"
                $reason = "$_"
            }
            if ($reason) { $failed = $true }
            [pscustomobject]@{ Nr = $list[$i]['nr']; Reason = $reason -replace '\s+', ' ' }
        }
        Write-Progress -Activity 'Follow-up' -Status $status -PercentComplete 100
        if ($failed) { exit 1 }
    }

    # Which column goes to which parameter: the one of the same name, until the user chooses.
    function Update-Mapping {
        param($app)
        $titles = @($script:found | ForEach-Object { $_['title'] })
        $form = $app.Get('form')
        $news = @{}
        $options = @(
            @{ value = ''; label = $(if ($titles.Count) { '(no column of the same name)' } else { '(column of the same name)' }) }
            @{ value = '-'; label = '(own value)' })
        foreach ($entry in $followMap.GetEnumerator()) {
            $now = $form[$entry.Value]
            if ($titles.Count -and $now -ne '-' -and $now -cnotin $titles) {
                $now = "$(@($titles -eq $entry.Key) | Select-Object -First 1)"
                $news["form.$($entry.Value)"] = $now
            }
            $news["follow.mapped.$($entry.Value)"] = $now -notin '', '-'
            if (-not $titles.Count -and $now -notin '', '-') { $options += @{ value = $now; label = $now } }   # remembered
        }
        $news['follow.columns'] = @($options) + @($titles | ForEach-Object { @{ value = $_; label = $_ } })
        $app.Update($news)
    }

    function Update-Ticked {
        param($app)
        $rows = @($script:all | Where-Object { -not $_['gone'] })
        $app.Set('follow.ticked', "$(@($rows | Where-Object { $_['tick'] }).Count) of $($rows.Count) ticked")
    }

    # Works out the calls. A dry run starts at once, everything else after a question.
    function Start-FollowUp {
        param($app, $secrets)
        $form = $app.Get('form')
        $ticked = @(Get-SortedRow @($script:all | Where-Object { $_['tick'] }) $app.Get('result.view.sort'))
        if (-not $ticked.Count) { $app.Notify('Tick rows under Result first.', 'warning'); return }
        $mapped = @(foreach ($entry in $followMap.GetEnumerator()) {
                foreach ($column in $script:found) {
                    if ($column['title'] -ceq $form[$entry.Value]) { @{ name = $entry.Key; key = $column['key']; title = $column['title'] } }
                }
            })
        if (-not $mapped.Count) { $app.Notify('Choose a column for at least one parameter: otherwise every call would be the same.', 'warning'); return }
        $common = Get-FollowParameter $app $secrets
        $names = @($mapped | ForEach-Object { $_['name'] })
        $missing = @($followRequired | Where-Object { $_ -notin $names -and -not $common.Contains($_) })
        if ($missing.Count) { $app.Notify("Fill in or choose a column: $($missing -join ', ').", 'warning'); return }
        $calls = @(foreach ($row in $ticked) {
                $values = @{}   # an empty cell is left out: then the default of the script counts
                foreach ($target in $mapped) {
                    $value = $row[$target['key']]
                    if ("$value" -eq '') { continue }
                    if ($target['name'] -in $followBooleans) { $value = "$value" -eq 'True' }
                    $values[$target['name']] = $value
                }
                @{ nr = $row['nr']; values = $values }
            })
        $script:next = @{ calls = $calls; common = $common; dry = __DRY__ }
        if ($script:next['dry']) { Invoke-FollowUp $app; return }
        $nr = 0
        $plan = @(foreach ($target in $mapped) {
                $nr++
                $first = @($ticked | Select-Object -First 3 | ForEach-Object { "$($_[$target['key']])" })
                @{ nr = $nr; name = "-$($target['name'])"; column = $target['title']; first = $first -join ' | ' }
            })
        $app.Update(@{ 'follow.plan' = $plan; 'follow.question' = "Calls of the script: $($calls.Count), one per ticked row."; 'ui.follow' = $true })
    }

    function Invoke-FollowUp {
        param($app)
        $next = $script:next
        $script:next = $null
        if (-not $next) { return }
        $path = Join-Path ([System.IO.Path]::GetTempPath()) "$([System.IO.Path]::GetRandomFileName()).ps1"
        Set-Content -LiteralPath $path -Value $followLoop.ToString() -Encoding utf8
        $params = @{ Path = $followScript; Common = $next['common']; Calls = ConvertTo-Json -InputObject $next['calls'] -Depth 5 -Compress }
        if (-not $app.StartRun('run', $path, $params, '', $next['calls'].Count)) { Remove-Item -LiteralPath $path; return }
        $script:called = @{ path = $path; dry = $next['dry']; rows = @{} }
        foreach ($call in $next['calls']) { $script:called['rows'][$call['nr']] = $true }
        $app.Set('ui.tab', 0)
        Save-LastValue $app
    }

    # The outcome per row. Only what a real run has done loses its tick.
    function Show-FollowUp {
        param($app, $data)
        $called = $script:called
        $script:called = $null
        Remove-Item -LiteralPath $called['path'] -ErrorAction SilentlyContinue
        $reasons = @{}
        foreach ($row in $data['rows']) { $reasons["$($row['c1'])"] = "$($row['c2'])" }
        $count = @{ good = 0; bad = 0; none = 0 }
        foreach ($row in $script:all) {
            if (-not $called['rows'].ContainsKey($row['nr'])) { continue }
            $reason = $reasons["$($row['nr'])"]
            if ($null -eq $reason) { $row['status'] = 'No result: the run was stopped'; $count['none']++ }
            elseif ($reason) { $row['status'] = "Failed: $reason"; $count['bad']++ }
            else {
                $row['status'] = if ($called['dry']) { 'Dry run ok' } else { 'Done' }
                if (-not $called['dry']) { $row['tick'] = $false }
                $count['good']++
            }
        }
        $note = "$(if ($called['dry']) { 'Dry run' } else { 'Follow-up' }): $($count['good']) ok, $($count['bad']) failed"
        if ($count['none']) { $note += ", $($count['none']) without a result" }
        Update-Row $app $app.Get('result.view.sort')
        $app.Update(@{ 'follow.used' = $true; 'follow.note' = "$note."; 'ui.tab' = 1 })
        Update-Ticked $app
    }

    Update-Mapping $app"""


# Generated for a form with a field for a file or folder.
BROWSE = r"""

    # The folder view behind "Browse" shows the folders of this computer, so it is off when other computers can open the window.
    $browsable = $app.Address -in '127.0.0.1', 'localhost', '::1'
    $app.Set('browse.allowed', $browsable)
    $script:browse = $null   # the field it is open for: key, kind (file, folder, any) and the folder it shows

    function Show-Browser {
        param($app, $key, $kind)
        if (-not $browsable) { return }
        $name = ''
        $folder = "$($app.Get("form.$key"))".Trim()
        try { if ($folder) { $folder = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($folder) } } catch { $folder = '' }
        if ($folder -and -not [System.IO.Directory]::Exists($folder)) {
            $name = [System.IO.Path]::GetFileName($folder)
            $folder = [System.IO.Path]::GetDirectoryName($folder)
        }
        while ($folder -and -not [System.IO.Directory]::Exists($folder)) { $folder = [System.IO.Path]::GetDirectoryName($folder); $name = '' }
        if (-not $folder) { $folder = $HOME; $name = '' }
        $script:browse = @{ key = $key; kind = $kind; folder = '' }
        $hint = switch ($kind) {
            'file' { 'Click a file, or type the name of a new one.' }
            'folder' { 'Takes the folder that is open, or the one named below.' }
            default { 'Click a file or type a name. Without a name it takes the folder that is open.' }
        }
        $app.Update(@{ 'browse.hint' = $hint; 'ui.browse' = $true })
        Show-Folder $app $folder $name
    }

    # An empty $folder: the drives, above C:\ on Windows.
    function Show-Folder {
        param($app, $folder, $name)
        $limit = 5000
        $note = ''
        $rows = @()
        try {
            if ($folder) {
                $folder = [System.IO.Path]::TrimEndingDirectorySeparator([System.IO.Path]::GetFullPath($folder))
                $onlyFolders = $script:browse.kind -eq 'folder'
                $found = @([System.IO.DirectoryInfo]::new($folder).EnumerateFileSystemInfos() |
                        Where-Object { -not $onlyFolders -or $_ -is [System.IO.DirectoryInfo] } | Select-Object -First ($limit + 1))
                if ($found.Count -gt $limit) { $note = "Only $limit entries are shown. Type the name of another one." }
                $rows = @($found | Select-Object -First $limit | Sort-Object { $_ -isnot [System.IO.DirectoryInfo] }, Name | ForEach-Object {
                        @{ name = $_.Name; kind = $_ -is [System.IO.DirectoryInfo] ? 'Folder' : 'File'; changed = $_.LastWriteTime.ToString('yyyy-MM-dd HH:mm') } })
            } else {
                $rows = @([System.IO.DriveInfo]::GetDrives() | ForEach-Object { @{ name = $_.Name; kind = 'Drive'; changed = '' } })
            }
        } catch { $note = "This folder cannot be read: $($_.Exception.GetBaseException().Message)" }
        if (-not $rows.Count -and -not $note) { $note = 'Nothing in here.' }
        $script:browse.folder = $folder
        $app.Update(@{ 'browse.folder' = $folder ? $folder : 'Drives'; 'browse.rows' = $rows; 'browse.selected' = $null
                'browse.name' = $name; 'browse.note' = $note; 'browse.up' = [bool]$folder -and ($IsWindows -or $folder -ne '/') })
    }

    # A typed name stays when another folder opens, the name of a file from the old folder does not.
    function Open-Folder {
        param($app, $folder)
        $name = "$($app.Get('browse.name'))".Trim()
        if ($script:browse.kind -eq 'folder' -or [System.IO.File]::Exists([System.IO.Path]::Combine($script:browse.folder, $name))) { $name = '' }
        Show-Folder $app $folder $name
    }

    function Save-Choice {
        param($app)
        $kind = $script:browse.kind
        $name = "$($app.Get('browse.name'))".Trim()
        $path = [System.IO.Path]::Combine($script:browse.folder, $name)
        if (-not $path -or ($kind -eq 'file' -and -not $name)) { $app.Notify('Choose an entry or type a name.', 'warning'); return }
        $path = [System.IO.Path]::GetFullPath($path)
        if ($kind -eq 'file' -and [System.IO.Directory]::Exists($path)) { Show-Folder $app $path ''; return }
        if ($kind -eq 'folder' -and [System.IO.File]::Exists($path)) { $app.Notify('This is a file, not a folder.', 'warning'); return }
        $app.Update(@{ "form.$($script:browse.key)" = $path; 'ui.browse' = $false })
        $script:browse = $null
    }"""

IDLE = {"enabled": "{!run.running}"}
NO_RESULT = "There is no result yet."


def path_kind(p):
    """What "Browse" offers for a text field: "file", "folder", "any"; None: it is no path. $Profile is none either."""
    if p["kind"] != "text":
        return None
    found = (re.search(r"(?:^|\.)(File|Directory)Info$", p.get("type", ""), re.IGNORECASE)
             or re.search(r"(Path|File|Folder|Directory|(?:^|_)(?:path|file|folder|directory))$", p["name"]))
    return found and {"path": "any", "file": "file"}.get(found[1].strip("_").lower(), "folder")


class Refused(Exception):
    """Not possible; the text is the reason for the user."""


def read(script):
    pwsh = shutil.which("pwsh")
    if not pwsh:
        raise Refused("PowerShell 7 (pwsh) was not found; how to install it: https://aka.ms/powershell")
    try:
        done = subprocess.run([pwsh, "-NoProfile", "-File", str(READER), "-Path", str(script)], stdin=subprocess.DEVNULL,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    except subprocess.TimeoutExpired:
        raise Refused(f"reading {script.name} took too long") from None
    try:
        info = json.loads(done.stdout)
    except ValueError:
        raise Refused(f"{script.name} cannot be read: {(done.stderr or done.stdout).strip()[-500:]}") from None
    if "error" in info:
        raise Refused(f"{script.name} cannot be used: {info['error']}")
    return info


def parameters(info, chosen):
    """(the parameters that get a field, the names of the others) for one parameter set."""
    fields, omitted = [], []
    for p in info["parameters"]:
        mandatory = p["sets"].get(chosen, p["sets"].get(""))
        if mandatory is None:
            continue  # belongs to another set
        if not re.fullmatch(r"\w+", p["name"]):
            raise Refused(f"the parameter name {p['name']} holds characters that are not supported")
        if p["kind"]:
            fields.append({**p, "mandatory": mandatory})
        elif mandatory:
            raise Refused(f"the parameter {p['name']} is mandatory, and there is no field for its type [{p['type']}]")
        else:
            omitted.append(f"{p['name']} [{p['type']}]")
    return fields, omitted


def summary(info):
    """What the start page shows before anything is made."""
    sets = []
    for name in info["sets"] or [""]:
        try:
            sets.append({"name": name, "omitted": parameters(info, name)[1], "refused": None})
        except Refused as e:
            sets.append({"name": name, "omitted": [], "refused": str(e)})
    return {"sets": sets, "prompts": [f"{p['what']} (line {p['line']})" for p in info["prompts"]]}


def plain(text):
    """Text of a script that the template must not read as a {placeholder} or an @translation."""
    text = re.sub(r"\{(!?[A-Za-z_][A-Za-z0-9_.]*(\|[a-z0-9:]+)?)\}", r"{ \1 }", text)
    return f" {text}" if text.startswith("@") else text


def make_fields(info, chosen, prefix=None):
    """The fields for the parameters and the lines that turn them into $params. prefix: those of a follow-up script,
    where a parameter can also come from a column of the result (mapping: parameter to the field with the column)."""
    fields, _omitted = parameters(info, chosen)
    if info["should_process"] and not any(p["name"].lower() in ("debugmode", "whatif") for p in fields):
        fields.append({"name": "WhatIf", "kind": "switch", "mandatory": False, "options": [], "min": None, "max": None,
                       "default": None, "computed": "", "help": "Dry run: shows what would happen and changes nothing."})
    # -DebugMode if there is one, otherwise -WhatIf
    dry = min((p["name"] for p in fields if p["kind"] == "switch" and p["name"].lower() in ("debugmode", "whatif")),
              key=str.lower, default=None)
    children, form, fixed, passed, checks, remember, secret = [], {}, [], [], [], [], False
    asked = [f"'{p['name']}'" for p in fields if p["kind"] != "switch" and SECRET.search(p["name"])]
    booleans = [f"'{p['name']}'" for p in fields if p["kind"] == "switch" and "switch" not in p.get("type", "switch").lower()]
    mapping, paths, idle = {}, {}, IDLE

    for nr, p in enumerate(fields, 1):
        name, kind, default = p["name"], p["kind"], p["default"]
        key = name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else f"p{nr}"
        if prefix:
            source, key = f"{prefix}map_{key}", f"{prefix}own_{key}"
        ps = f"$params['{name}']"
        get = f"$form['{key}']"
        if name.lower() == "modus" and {"manual", "automatic"} <= {o.lower() for o in p["options"]}:
            fixed.append(f"{ps} = 'Automatic'   # a run in a window cannot ask")
            continue
        label = {"label": plain(name)}
        # "validate" looks at the whole window: a field of the follow-up script must not hold up the first one
        required = {"required": True} if p["mandatory"] and not prefix else {}
        above, lines = len(children), len(passed)
        if kind == "switch" and p["computed"] and name != dry:  # on and off alone would hide what the script does on its own
            kind, p = "choice", {**p, "options": ["True", "False"]}
        if p["kind"] not in ("switch", "password", "credential") and not SECRET.search(name):
            remember.append(f"'{key}'")
        value = f"{{form.{key}}}"
        when = f"if (\"$({get})\" -ne '') {{ {ps} = %s }}"

        if kind == "switch":
            form[key] = True if name == dry else bool(default)
            children.append({"type": "switch", **label, "value": value, **idle})
            passed.append(f"{ps} = [bool]{get}" if default or p["computed"] or p["mandatory"] else f"if ({get}) {{ {ps} = $true }}")
        elif kind in ("select", "choice"):
            form[key] = default or ""
            options = [{"value": o, "label": plain(o)} for o in p["options"]]
            if not default:
                options.insert(0, {"value": "", "label": "(choose)" if p["mandatory"] else "(not set)"})
                if p["mandatory"] and not prefix:
                    checks.append((get, name))
            children.append({"type": "select", **label, "value": value, "options": options, **idle})
            passed.append(when % (f"{get} -eq 'True'" if kind == "choice" else get))
        elif kind in ("password", "credential"):
            secret = True
            hidden = f"secret_{key.lower()}"
            text = f"$secrets['{hidden}']"
            if kind == "credential":
                form[key] = ""
                children.append({"type": "input", "label": plain(f"{name}: user name"), "value": value, **required, **idle})
                label = {"label": plain(f"{name}: password")}
                secure = f"$(if ({text}) {{ ConvertTo-SecureString {text} -AsPlainText -Force }} else {{ [securestring]::new() }})"
                passed.append(when % f"[pscredential]::new({get}, {secure})")
            else:
                passed.append(f"if ({text}) {{ {ps} = ConvertTo-SecureString {text} -AsPlainText -Force }}")
            children.append({"type": "input", "id": hidden, "kind": "password", "secret": True, **label, **required, **idle})
        elif kind == "list":
            form[key] = "\n".join(default or [])
            children.append({"type": "input", "kind": "multiline", "rows": 3, **label, "value": value, **required, **idle})
            passed.append(when % f"[string[]]@({get} -split '\\r?\\n' | Where-Object {{ $_.Trim() }})")
        else:
            form[key] = default if default is not None else None if kind == "number" else ""
            limits = {k: p[k] for k in ("min", "max") if kind == "number" and p[k] is not None and not prefix}
            field = {"type": "input", "kind": kind, **label, "value": value, **limits, **required, **idle}
            if path_kind(p):
                paths[key] = path_kind(p)
                field = {"type": "row", "gap": "s", "align": "end", "children": [
                    {**field, "grow": 1},
                    {"type": "button", "text": "Browse", "tooltip": plain(f"Choose {name}"), "on_click": f"browse.for.{key.lower()}",
                     "visible": "{browse.allowed}", **idle}]}
            children.append(field)
            passed.append(when % get)

        if prefix and name != dry and p["kind"] not in ("password", "credential"):
            mapping[name] = source
            form[source] = ""
            remember.append(f"'{source}'")
            mapped = f"follow.mapped.{source}"
            children[above:] = [{"type": "select", "label": plain(f"{name}: column"), "value": f"{{form.{source}}}",
                                 "options": "{follow.columns}", "on_change": "follow.map", **idle},
                                *({**child, "visible": f"{{!{mapped}}}"} for child in children[above:])]
            passed[lines:] = [f"if (-not $app.Get('{mapped}')) {{ {line} }}" for line in passed[lines:]]

        notes = [p["help"]]
        if prefix and kind == "number" and (p["min"], p["max"]) != (None, None):
            notes.append(" ".join(f"{word} {p[k]}." for word, k in (("At least", "min"), ("At most", "max")) if p[k] is not None))
        if kind == "list":
            notes.append("One value per line." + (f" Allowed: {', '.join(p['options'])}." if p["options"] else ""))
        if p["computed"]:
            notes.append(f"Default: {p['computed']}")
        if any(notes):
            children.append({"type": "text", "style": "muted", "text": plain(" ".join(n for n in notes if n))})

    if info["should_process"]:
        fixed.append("$params['Confirm'] = $false   # a run in a window cannot ask; the window does it before")
    return SimpleNamespace(children=children, form=form, lines=fixed + passed, checks=checks, remember=remember, secret=secret,
                           asked=asked, booleans=booleans, dry=dry, mapping=mapping, paths=paths,
                           required=[f"'{p['name']}'" for p in fields if p["mandatory"]],
                           flags=[f"'{p['name']}'" for p in fields if p["kind"] == "switch"])


def parameter_function(name, made):
    return "\n".join([
        f"    function {name} {{",
        f"        param($app{', $secrets' if made.secret else ''})",
        "        $form = $app.Get('form')",
        "        $params = [ordered]@{}   # an empty field is left out: then the default of the script counts",
        *(f"        {line}" for line in made.lines),
        "        return $params",
        "    }"])


def build(info, chosen, title, script, quoted, follow=None):
    """(template, state, functions) for the script; script: its path as seen from the start script.
    follow: (info, chosen, script) of a second script that runs once per ticked row of the result."""
    first, idle = make_fields(info, chosen), IDLE
    children, form, checks, remember, secret, dry = (first.children, first.form, first.checks, first.remember, first.secret,
                                                     first.dry)
    second = None
    if follow:
        prefix = "next_"
        while any(key.lower().startswith(prefix) for key in form):
            prefix += "_"
        second = make_fields(follow[0], follow[1], prefix)
        follow_name = Path(follow[2]).name
        if not second.mapping:
            raise Refused(f"{follow_name} has no parameter that could take a value of a row")
        form.update(second.form)
        remember += second.remember
    paths = {**first.paths, **(second.paths if second else {})}
    emptied = " The password fields of the window are empty again: fill them in before Start." if secret or second and second.secret else ""
    if not children:
        children.append({"type": "text", "style": "muted", "text": "This script has no parameters."})
    if form:
        children.insert(0, {"type": "text", "style": "muted", "visible": "{ui.remembered}",
                            "text": "Values of the last run. Reset brings back the defaults."})

    def dialog(ident, heading, text, yes, *more):
        return {"type": "dialog", "id": ident, "title": heading, "open": f"{{ui.{ident}}}", "on_close": f"{ident}.no", "children": [
            {"type": "text", "text": text},
            *more,
            {"type": "row", "gap": "s", "children": [
                {"type": "button", "text": yes, "variant": "danger", "on_click": f"{ident}.yes"},
                {"type": "button", "text": "Back", "on_click": f"{ident}.no", "default": True}]}]}

    def when_phase(phase, text):
        return {"type": "text", "text": text, "visible": {"path": "run.phase", "eq": phase}}

    ticking, status, extra_tabs, extra_dialogs = [], [], [], []
    if second:
        ticked = {"type": "text", "text": "{follow.ticked}"}
        ticking = [{"type": "row", "gap": "m", "children": [
            {"type": "button", "text": "Tick shown", "on_click": "tick.shown", "shown": "result", "enabled": "{result.rows}"},
            {"type": "button", "text": "Untick all", "on_click": "tick.none", "enabled": "{result.rows}"},
            ticked, {"type": "text", "text": "{follow.note}", "visible": "{follow.note}"}]}]
        status = [{"key": "tick", "title": "Tick", "edit": "checkbox", "width": 60},
                  {"key": "status", "title": "Follow-up", "sortable": True, "width": 200, "visible": "{follow.used}"}]
        hint = f"Runs {plain(follow_name)} once for every ticked row, one after the other."
        if second.secret:
            hint += " Every button empties the password fields: fill them in last."
        extra_tabs = [{"type": "tab", "title": "Follow-up", "children": [
            {"type": "row", "gap": "s", "children": [
                {"type": "button", "text": "Start follow-up", "variant": "primary", "on_click": "follow.start", **idle}, ticked]},
            {"type": "text", "style": "muted", "text": hint}, *second.children]}]
        extra_dialogs = [{"width": 800, **dialog(
            "follow", f"Run {plain(follow_name)}?", "{follow.question}", "Run",
            {"type": "text", "text": f"{second.dry} is off: the script will make changes." if second.dry
             else "This script has no dry run: whatever it does happens at once."},
            {"type": "table", "label": "Values", "rows": "{follow.plan}", "row_key": "nr", "columns": [
                {"key": "name", "title": "Parameter", "width": 150}, {"key": "column", "title": "Column", "width": 150},
                {"key": "first", "title": "First values", "width": 430}]})}]

    run_area = [
        {"type": "row", "gap": "s", "children": [
            {"type": "button", "text": "Start", "variant": "primary", "on_click": "run.start", "validate": True, **idle},
            *([{"type": "button", "text": "Reset", "on_click": "form.reset", **idle}] if form else []),
            {"type": "button", "text": "Cancel", "variant": "danger", "on_click": "run.cancel", "enabled": "{run.running}"},
            {"type": "button", "text": "Show command", "on_click": "command.show", "validate": True, **idle},
            when_phase("cancelling", "Stopping \u2026"),
            when_phase("done", "Done."),
            when_phase("cancelled", "Cancelled."),
            when_phase("failed", "Failed: see the log."),
            when_phase("stopped", "Stopped. Work may be left half done."),
            {"type": "text", "text": "Exit code: {run.exit_code}", "visible": "{run.exit_code}"}]},
        {"type": "progress", "value": "{run.percent}", "label": "{run.status}"},
        {"type": "tabs", "grow": 1, "value": "{ui.tab}", "children": [
            {"type": "tab", "title": "Log", "children": [
                {"type": "text", "text": "Last output: {run.result}", "visible": "{run.result}"},
                {"type": "table", "id": "log", "label": "Log", "grow": 1, "rows": "{run.log}", "row_key": "nr", "selected": "{run.last}",
                 "columns": [{"key": "line", "title": "Log (last 200 lines)"}]}]},
            {"type": "tab", "title": "Result", "children": [
                {"type": "row", "gap": "s", "children": [
                    {"type": "input", "label": "Filter", "value": "{result.filter}", "live": True, "grow": 1},
                    {"type": "button", "text": "Save as CSV", "csv": "result", "enabled": "{result.rows}"},
                    {"type": "button", "text": "Keep for comparison", "on_click": "compare.open", **idle}]},
                {"type": "text", "style": "muted", "text": "{result.note}", "visible": "{result.note}"},
                {"type": "row", "gap": "m", "visible": "{compare.note}", "children": [
                    {"type": "switch", "label": "Only changes", "value": "{compare.changes}", "on_change": "compare.show",
                     "visible": "{compare.used}"},
                    {"type": "text", "text": "{compare.note}"}]},
                *ticking,
                {"type": "table", "id": "result", "label": "Result", "grow": 1, "rows": "{result.rows}", "row_key": "nr",
                 "filter": "{result.filter}", "view": "{result.view}", "on_sort": "result.sort",
                 **({"on_edit": "result.edit"} if second else {}),
                 "columns": [*status, {"key": "change", "title": "Change", "sortable": True, "width": 200, "visible": "{compare.used}"},
                             {"key": "c1", "title": "Result"}]}]}, *extra_tabs]},
    ]
    dialogs = [dialog("stop", "Stop the script?", "The script is stopped at once. Work may be left half done.", "Stop"),
               {"type": "dialog", "id": "command", "title": "Command", "open": "{ui.command}", "on_close": "command.close", "children": [
                   {"type": "input", "kind": "multiline", "rows": 6, "label": "For the PowerShell console", "value": "{ui.command_text}"},
                   {"type": "text", "style": "muted", "text":
                    "It asks for passwords and for fields whose name sounds like a secret. A secret in any other field stands here in plain text."
                    + emptied},
                   {"type": "button", "text": "Close", "on_click": "command.close", "default": True}]},
               {"type": "dialog", "id": "compare", "title": "Keep for comparison", "open": "{ui.compare}", "on_close": "compare.close", "children": [
                   {"type": "text", "text": "Not possible now. {compare.locked}", "visible": "{compare.locked}"},
                   {"type": "text", "text": "Later results are compared with this one, until you keep another."},
                   {"type": "select", "label": "Key column", "value": "{compare.key}", "options": "{compare.keys}", "enabled": "{!compare.locked}"},
                   {"type": "text", "style": "muted", "text": "It tells the rows apart: filled in every row, no value twice."},
                   {"type": "text", "style": "muted", "text": "All rows go as plain text into a file next to the form."},
                   {"type": "text", "text": "{compare.saved}", "visible": "{compare.saved}"},
                   {"type": "row", "gap": "s", "children": [
                       {"type": "button", "text": "Keep", "variant": "primary", "on_click": "compare.keep", "enabled": "{!compare.locked}"},
                       {"type": "button", "text": "Delete kept result", "variant": "danger", "on_click": "compare.delete", "visible": "{compare.saved}"},
                       {"type": "button", "text": "Back", "on_click": "compare.close", "default": True}]}]}, *extra_dialogs]
    if paths:
        dialogs.append({"type": "dialog", "id": "browse", "title": "Browse", "open": "{ui.browse}", "on_close": "browse.close",
                        "width": 720, "height": 600, "children": [
                            {"type": "row", "gap": "s", "children": [
                                {"type": "button", "text": "Up", "tooltip": "Folder above", "on_click": "browse.up", "enabled": "{browse.up}"},
                                {"type": "button", "text": "Home", "tooltip": "Your home folder", "on_click": "browse.home"},
                                {"type": "text", "text": "{browse.folder}", "grow": 1}]},
                            {"type": "table", "label": "Entries of the folder", "grow": 1, "rows": "{browse.rows}", "row_key": "name",
                             "selected": "{browse.selected}", "on_select": "browse.select", "on_activate": "browse.open", "columns": [
                                 {"key": "name", "title": "Name"}, {"key": "kind", "title": "Kind", "width": 90},
                                 {"key": "changed", "title": "Changed", "width": 160, "format": "datetime"}]},
                            {"type": "text", "style": "muted", "text": "{browse.note}", "visible": "{browse.note}"},
                            {"type": "input", "label": "Name", "value": "{browse.name}"},
                            {"type": "text", "style": "muted", "text": "{browse.hint} A double click opens a folder." + emptied},
                            {"type": "row", "gap": "s", "children": [
                                {"type": "button", "text": "Choose", "variant": "primary", "on_click": "browse.choose", "default": True},
                                {"type": "button", "text": "Back", "on_click": "browse.close"}]}]})
    if dry:
        dialogs.insert(0, dialog("confirm", f"Run without {dry}?", f"{dry} is off: the script will make changes.", "Run"))
    # two panes: however many fields there are, the buttons and the log stay in sight
    template = {"uikit": 1, "root": {"type": "window", "title": title, "padding": "m", "children": [
        {"type": "split", "orientation": "vertical", "ratio": 0.45, "grow": 1, "children": [
            {"type": "column", "gap": "s", "children": children},
            {"type": "column", "gap": "s", "children": run_area}]}, *dialogs]}}
    state = {"form": form,
             "run": {"running": False, "phase": "", "percent": 0, "status": "Not started", "log": [], "last": None,
                     "result": "", "exit_code": None},
             "result": {"rows": [], "note": "Objects the script returns appear here.", "filter": "", "view": {}},
             "compare": {"locked": NO_RESULT, "saved": "", "used": False, "changes": False, "note": "", "key": "", "keys": []},
             "ui": {"tab": 0, "stop": False, "command": False, "command_text": "", "compare": False,
                    **({"confirm": False} if dry else {}), **({"remembered": False} if form else {}),
                    **({"follow": False} if second else {}), **({"browse": False} if paths else {})},
             **({"browse": {"allowed": False, "folder": "", "rows": [], "selected": None, "name": "", "note": "", "hint": "",
                            "up": False}} if paths else {}),
             **({"follow": {"columns": [{"value": "", "label": "(column of the same name)"}], "mapped": dict.fromkeys(second.mapping.values(), False), "used": False,
                            "ticked": "0 of 0 ticked", "note": "", "question": "", "plan": []}} if second else {})}

    run = [f"if (-not {get}) {{ $app.Notify('Choose a value for {name}.', 'warning'); return }}" for get, name in checks]
    if run:
        run.insert(0, "$form = $app.Get('form')")
    show = [*run, f"$params = Get-TargetParameter $app{' $data[' + repr('secrets') + ']' if secret else ''}",
            "$app.Update(@{ 'ui.command_text' = (Get-CommandText $params); 'ui.command' = $true })"]
    if secret:
        run.append("$script:secrets = $data['secrets']   # they come only with this event")
    if dry:
        run.append(f"if ($app.Get('form.{dry}')) {{ Start-Target $app }} else {{ $app.Set('ui.confirm', $true) }}")
    else:
        run.append("Start-Target $app")

    def on(event, *lines):
        return "\n".join([f"    $app.On('{event}', {{", "        param($data, $app)", *(f"        {line}" for line in lines), "    })"])

    forget = ["$script:secrets = @{}"] if secret else []

    def path_lines(variable, path):
        return [f"    ${variable} = '{quoted(path)}'   # seen from the folder of this script; \"Hand over\" packs this file too",
                f"    if (-not [System.IO.Path]::IsPathRooted(${variable})) {{ ${variable} = Join-Path $PSScriptRoot ${variable} }}",
                f"    if (-not (Test-Path -LiteralPath ${variable})) {{ throw \"the script was not found: ${variable}\" }}"]

    cleared = {"'result.rows'": "@()", "'result.note'": "''", "'ui.tab'": "0",
               "'compare.locked'": f"'{NO_RESULT}'", "'compare.used'": "$false", "'compare.note'": "''"}
    if second:
        cleared |= {"'follow.used'": "$false", "'follow.note'": "''", "'follow.ticked'": "'0 of 0 ticked'"}
    code = "\n".join([
        *path_lines("targetScript", script),
        *(path_lines("followScript", follow[2]) if second else []),
        "    # A file your script looks for in its loop, to end in good order. Without one, Cancel stops it at once.",
        "    $cancelFile = ''",
        "    $maxRows = 5000   # objects of the script shown under Result; more make the window slow. 0: they go to the log",
        *(["    $secrets = @{}"] if secret else []),
        *([REMEMBER.replace("__NAMES__", ", ".join(remember)).replace("__FILE__", quoted(f"{title}.last.json"))] if form else []),
        "",
        parameter_function("Get-TargetParameter", first),
        "",
        "    function Start-Target {",
        "        param($app)",
        f"        $params = Get-TargetParameter $app{' $secrets' if secret else ''}",
        *(f"        {line}" for line in forget),
        "        if ($app.StartRun('run', $targetScript, $params, $cancelFile, $maxRows)) {",
        "            $script:all = @()",
        f"            $app.Update(@{{ {'; '.join(f'{path} = {value}' for path, value in cleared.items())} }})",
        *(["            Save-LastValue $app"] if form else []),
        "        }",
        "    }",
        RESULT.replace("__ASKED__", ", ".join(first.asked)).replace("__BOOLEANS__", ", ".join(first.booleans)),
        COMPARE.replace("__FILE__", quoted(f"{title}.compare.json")) + (BROWSE if paths else ""),
        *(["", parameter_function("Get-FollowParameter", second),
           FOLLOW.replace("__MAP__", "; ".join(f"'{name}' = '{field}'" for name, field in second.mapping.items()))
                 .replace("__REQUIRED__", ", ".join(second.required)).replace("__BOOLEANS__", ", ".join(second.flags))
                 .replace("__DRY__", f"[bool]$form['{prefix}own_{second.dry}']" if second.dry else "$false")] if second else [])])
    events = [on("run.start", *run), on("command.show", *show), on("command.close", "$app.Set('ui.command', $false)"),
              on("result.sort", "Update-Row $app $data"),
              on("compare.open", "Show-Comparison $app"), on("compare.close", "$app.Set('ui.compare', $false)"),
              on("compare.show", "Update-Row $app $app.Get('result.view.sort')"),
              on("compare.keep", "Save-Comparison $app"), on("compare.delete", "Remove-Comparison $app")]
    if form:
        events.append(on("form.reset", "$app.Update($defaults + @{ 'ui.remembered' = $false })",
                         "try { if (Test-Path -LiteralPath $lastPath) { Remove-Item -LiteralPath $lastPath } }",
                         "catch { $app.Log('WARN', \"the values of the last run cannot be deleted: $($_.Exception.Message)\") }",
                         *(["Update-Mapping $app"] if second else [])))
    if dry:
        events += [on("confirm.yes", "$app.Set('ui.confirm', $false)", "Start-Target $app"),
                   on("confirm.no", "$app.Set('ui.confirm', $false)", *forget)]
    events += [on("run.cancel", "$app.Set('ui.stop', $true)"),
               on("stop.yes", "$app.Set('ui.stop', $false)", "$null = $app.CancelRun('run')"),
               on("stop.no", "$app.Set('ui.stop', $false)"),
               on("run.ended", "$app.Set('ui.stop', $false)   # nothing left to stop",
                  *(["if ($script:called) { Show-FollowUp $app $data; return }"] if second else []),
                  "Show-Result $app $data",
                  *(["Update-Mapping $app", "Update-Ticked $app"] if second else []))]
    if paths:
        closed = "if (-not $script:browse) { return }"
        inside = "[System.IO.Path]::Combine($script:browse.folder, \"$($data['row_key'])\")"
        events += [
            *(on(f"browse.for.{key.lower()}", f"Show-Browser $app '{key}' '{kind}'") for key, kind in paths.items()),
            on("browse.close", "$app.Set('ui.browse', $false)", "$script:browse = $null"),
            on("browse.up", closed, "Open-Folder $app ([System.IO.Path]::GetDirectoryName($script:browse.folder))"),
            on("browse.home", closed, "Open-Folder $app $HOME"),
            on("browse.select", closed, f"$isFolder = [System.IO.Directory]::Exists({inside})",
               "if ($isFolder -eq ($script:browse.kind -eq 'folder')) { $app.Set('browse.name', $data['row_key']) }"),
            on("browse.open", closed, f"$path = {inside}",
               "if ([System.IO.Directory]::Exists($path)) { Open-Folder $app $path }",
               "else { $app.Set('browse.name', $data['row_key']); Save-Choice $app }"),
            on("browse.choose", closed, "Save-Choice $app")]
    if second:
        events += [
            on("result.edit", "if ($data['key'] -ne 'tick') { return }",
               "$at = [array]::FindIndex([object[]]$app.Get('result.rows'), [Predicate[object]]{ $args[0]['nr'] -eq $data['row_key'] })",
               "if ($at -lt 0) { return }",
               "if ($app.Get(\"result.rows.$at.gone\")) { $app.Notify('This row is only in the kept result.', 'warning'); return }",
               "$app.Set(\"result.rows.$at.tick\", [bool]$data['value'])", "Update-Ticked $app"),
            on("tick.shown", "$shown = [System.Collections.Generic.HashSet[string]]::new([string[]]@($data['shown']))",
               "foreach ($row in $app.Get('result.rows')) { if (-not $row['gone'] -and $shown.Contains(\"$($row['nr'])\")) { $row['tick'] = $true } }",
               "$app.Set('result.rows', @($app.Get('result.rows')))", "Update-Ticked $app"),
            on("tick.none", "foreach ($row in $script:all) { $row['tick'] = $false }",
               "$app.Set('result.rows', @($app.Get('result.rows')))", "Update-Ticked $app"),
            on("follow.map", "Update-Mapping $app"),
            on("follow.start", f"Start-FollowUp $app{' $data[' + repr('secrets') + ']' if second.secret else ''}"),
            on("follow.yes", "$app.Set('ui.follow', $false)", "Invoke-FollowUp $app"),
            on("follow.no", "$app.Set('ui.follow', $false)", "$script:next = $null")]
    return template, state, "\n\n".join([code, *events])
