#Requires -Version 7.5

<#
.SYNOPSIS
Reads the parameters of a PowerShell script for the uikit designer and writes them as JSON.
.DESCRIPTION
Only the text of the script is parsed; nothing of it is run and the file is not changed.
Output: { error } or { sets, parameters, prompts, should_process }.
Exit codes: 0 read (also with an error in the JSON), 1 the file cannot be read.
.PARAMETER Path
The script to read.
.EXAMPLE
pwsh -NoProfile -File designer/read-script.ps1 -Path ./Get-Report.ps1
.NOTES
Version 0.1.0
0.1.0 - first version
#>
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Path)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

function Get-Constant {
    # @(value) of an expression made of fixed values only, otherwise nothing.
    param($Ast)
    $computed = $Ast.FindAll({ param($node) ($node -is [System.Management.Automation.Language.VariableExpressionAst] -and
                "$($node.VariablePath)" -notin 'true', 'false', 'null') -or $node -is [System.Management.Automation.Language.CommandAst] }, $true)
    if (@($computed).Count -gt 0) { return }
    try { , @(, $Ast.SafeGetValue()) } catch { return }
}

function Test-Flag {
    # Is a named argument such as Mandatory or SupportsShouldProcess set?
    param($Attribute, [string]$Name)
    foreach ($argument in $Attribute.NamedArguments) {
        if ($argument.ArgumentName -ne $Name) { continue }
        if ($argument.ExpressionOmitted) { return $true }
        $value = Get-Constant $argument.Argument
        return $null -ne $value -and [bool]$value[0]
    }
    $false
}

function Get-Kind {
    # The kind of field for a type; '' if there is none.
    param([type]$Type)
    if ($null -eq $Type) { return '' }
    $inner = [Nullable]::GetUnderlyingType($Type)
    if ($inner) { $Type = $inner }
    if ($Type.IsArray) {
        if ((Get-Kind $Type.GetElementType()) -in 'text', 'number', 'date', 'select') { return 'list' }
        return ''
    }
    if ($Type.IsEnum) { return 'select' }
    switch ($Type) {
        { $_ -in [switch], [bool] } { return 'switch' }
        { $_ -in [securestring] } { return 'password' }
        { $_ -in [pscredential] } { return 'credential' }
        { $_ -in [datetime], [DateTimeOffset], [DateOnly] } { return 'date' }
        { $_ -in [byte], [sbyte], [int16], [uint16], [int], [uint], [long], [ulong], [single], [double], [decimal], [bigint] } { return 'number' }
        { $_ -in [string], [object], [char], [uri], [guid], [version], [timespan], [System.IO.FileInfo], [System.IO.DirectoryInfo] } { return 'text' }
    }
    ''
}

$tokens = $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path -LiteralPath $Path).ProviderPath, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) {
    @{ error = "line $($errors[0].Extent.StartLineNumber): $($errors[0].Message)" } | ConvertTo-Json -Compress
    exit 0
}
$needs = $ast.ScriptRequirements
if ($needs -and $needs.RequiredPSEditions -contains 'Desktop' -and $needs.RequiredPSEditions -notcontains 'Core') {
    @{ error = 'it demands Windows PowerShell 5.1 (#Requires -PSEdition Desktop); the window runs scripts with PowerShell 7' } | ConvertTo-Json -Compress
    exit 0
}

$help = $ast.GetHelpContent()
$block = $ast.ParamBlock
$binding = $null
if ($block) { $binding = $block.Attributes | Where-Object { $_.TypeName.Name -in 'CmdletBinding', 'CmdletBindingAttribute' } | Select-Object -First 1 }
$sets = [System.Collections.Generic.List[string]]::new()
if ($binding) {
    foreach ($argument in $binding.NamedArguments) {
        if ($argument.ArgumentName -eq 'DefaultParameterSetName') { $sets.Add("$($argument.Argument.SafeGetValue())") }
    }
}

$parameters = foreach ($parameter in @(if ($block) { $block.Parameters })) {
    $name = $parameter.Name.VariablePath.UserPath
    $constraint = $parameter.Attributes | Where-Object { $_ -is [System.Management.Automation.Language.TypeConstraintAst] } | Select-Object -First 1
    $type = [object]
    $typeName = 'object'
    if ($constraint) {
        $type = $constraint.TypeName.GetReflectionType()
        $typeName = $constraint.TypeName.FullName
    }
    $info = [ordered]@{ name = $name; type = $typeName; kind = (Get-Kind $type); options = @()
        sets = @{}   # set -> mandatory
        min = $null; max = $null; default = $null; computed = ''; help = '' }

    foreach ($attribute in $parameter.Attributes) {
        if ($attribute -isnot [System.Management.Automation.Language.AttributeAst]) { continue }
        $values = @(foreach ($argument in $attribute.PositionalArguments) { $value = Get-Constant $argument; if ($null -ne $value) { $value[0] } })
        switch ($attribute.TypeName.Name -replace 'Attribute$', '') {
            'Parameter' {
                $set = ''   # in every set
                foreach ($argument in $attribute.NamedArguments) {
                    if ($argument.ArgumentName -eq 'ParameterSetName') { $set = "$($argument.Argument.SafeGetValue())" }
                    elseif ($argument.ArgumentName -eq 'HelpMessage') { $info.help = "$((Get-Constant $argument.Argument)?[0])" }
                }
                if ($set -and $set -notin $sets) { $sets.Add($set) }
                $info.sets[$set] = Test-Flag $attribute 'Mandatory'
            }
            'ValidateSet' { $info.options = @($values | ForEach-Object { "$_" }) }
            'ValidateRange' { if ($values.Count -eq 2) { $info.min, $info.max = $values } }
        }
    }
    if ($info.sets.Count -eq 0) { $info.sets[''] = $false }
    if ($info.options.Count -eq 0 -and $info.kind -eq 'select') {
        $inner = [Nullable]::GetUnderlyingType($type)
        $info.options = @([enum]::GetNames(($inner ? $inner : $type)))
    }
    if ($info.options.Count -gt 0 -and $info.kind -in 'text', 'number') { $info.kind = 'select' }

    if ($parameter.DefaultValue) {
        $value = Get-Constant $parameter.DefaultValue
        $usable = $null -ne $value
        if ($usable -and $null -ne $value[0]) {
            $value = $value[0]
            switch ($info.kind) {
                'switch' { $value = [bool]$value }
                'number' { $usable = $value -is [ValueType] -and $value -isnot [bool] }
                'date' { $value = "$value"; $usable = $value -match '^\d{4}-\d\d-\d\d\z' }
                'list' {
                    $value = @($value | ForEach-Object { [string]::Format([cultureinfo]::InvariantCulture, '{0}', $_) })
                    $usable = -not ($value -match '[\r\n]')
                }
                'select' { $value = $info.options | Where-Object { $_ -eq "$value" } | Select-Object -First 1; $usable = $null -ne $value }
                'text' { $value = [string]::Format([cultureinfo]::InvariantCulture, '{0}', $value); $usable = $value -notmatch '[\r\n]' }
                default { $usable = $false }
            }
            if ($usable) { $info.default = $value }
        }
        if (-not $usable) { $info.computed = $parameter.DefaultValue.Extent.Text -replace '\s+', ' ' }
    }

    $text = ''
    if ($help -and $help.Parameters -and $help.Parameters.ContainsKey($name.ToUpperInvariant())) { $text = $help.Parameters[$name.ToUpperInvariant()] }
    if (-not $text -and -not $info.help) {
        # a comment line right above the parameter, as Get-Help reads it
        $line = $parameter.Extent.StartLineNumber - 1
        $above = $tokens | Where-Object { $_.Kind -eq 'Comment' -and $_.Extent.EndLineNumber -eq $line -and
            $_.Extent.StartOffset -gt $block.Extent.StartOffset } | Select-Object -First 1
        if ($above) { $text = $above.Text -replace '^(<#|#+)|#>$', '' }
    }
    if ($text) { $info.help = $text }
    $info.help = ("$($info.help)" -replace '\s+', ' ').Trim()
    $info
}

$asks = 'Read-Host', 'Get-Credential', 'Pause', 'Out-GridView', 'Out-ConsoleGridView'
$prompts = foreach ($node in $ast.FindAll({ $true }, $true)) {
    $what = ''
    if ($node -is [System.Management.Automation.Language.CommandAst]) { $what = $node.GetCommandName() }
    elseif ($node -is [System.Management.Automation.Language.InvokeMemberExpressionAst]) { $what = $node.Member.Extent.Text }
    if ($what -in $asks -or $what -in 'PromptForChoice', 'PromptForCredential', 'ReadLineAsSecureString' -or
        ($what -in 'ReadLine', 'ReadKey' -and $node.Expression.Extent.Text -match 'Console|RawUI|Host')) {
        [ordered]@{ what = $what; line = $node.Extent.StartLineNumber }
    }
}

[ordered]@{
    sets = $sets.ToArray(); parameters = @($parameters); prompts = @($prompts)
    should_process = [bool]($binding -and (Test-Flag $binding 'SupportsShouldProcess'))
} | ConvertTo-Json -Depth 6 -Compress
