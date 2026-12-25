"""A form for an existing PowerShell script: template, state and the functions of the start script.

read() asks read-script.ps1 for the parameters; the script itself is only parsed, never run.
build() makes the window from that. Afterwards everything is an ordinary project of the designer.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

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
    text = re.sub(r"\{(!?[A-Za-z_][A-Za-z0-9_.]*)\}", r"{ \1 }", text)
    return f" {text}" if text.startswith("@") else text


def build(info, chosen, title, script, quoted):
    """(template, state, functions) for the script; script: its path as seen from the start script."""
    fields, _omitted = parameters(info, chosen)
    if info["should_process"] and not any(p["name"].lower() in ("debugmode", "whatif") for p in fields):
        fields.append({"name": "WhatIf", "kind": "switch", "mandatory": False, "options": [], "min": None, "max": None,
                       "default": None, "computed": "", "help": "Dry run: shows what would happen and changes nothing."})
    # -DebugMode if there is one, otherwise -WhatIf
    dry = min((p["name"] for p in fields if p["kind"] == "switch" and p["name"].lower() in ("debugmode", "whatif")),
              key=str.lower, default=None)
    children, form, fixed, passed, checks, remember, secret = [], {}, [], [], [], [], False
    idle = {"enabled": "{!run.running}"}

    for nr, p in enumerate(fields, 1):
        name, kind, default = p["name"], p["kind"], p["default"]
        key = name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else f"p{nr}"
        ps = f"$params['{name}']"
        get = f"$form['{key}']"
        if name.lower() == "modus" and {"manual", "automatic"} <= {o.lower() for o in p["options"]}:
            fixed.append(f"{ps} = 'Automatic'   # a run in a window cannot ask")
            continue
        label = {"label": plain(name)}
        required = {"required": True} if p["mandatory"] else {}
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
                if p["mandatory"]:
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
            limits = {k: p[k] for k in ("min", "max") if kind == "number" and p[k] is not None}
            children.append({"type": "input", "kind": kind, **label, "value": value, **limits, **required, **idle})
            passed.append(when % get)

        notes = [p["help"]]
        if kind == "list":
            notes.append("One value per line." + (f" Allowed: {', '.join(p['options'])}." if p["options"] else ""))
        if p["computed"]:
            notes.append(f"Default: {p['computed']}")
        if any(notes):
            children.append({"type": "text", "style": "muted", "text": plain(" ".join(n for n in notes if n))})

    if not children:
        children.append({"type": "text", "style": "muted", "text": "This script has no parameters."})
    if form:
        children.insert(0, {"type": "text", "style": "muted", "visible": "{ui.remembered}",
                            "text": "Values of the last run. Reset brings back the defaults."})
    if info["should_process"]:
        fixed.append("$params['Confirm'] = $false   # a run in a window cannot ask; the window does it before")

    def dialog(ident, heading, text, yes):
        return {"type": "dialog", "id": ident, "title": heading, "open": f"{{ui.{ident}}}", "on_close": f"{ident}.no", "children": [
            {"type": "text", "text": text},
            {"type": "row", "gap": "s", "children": [
                {"type": "button", "text": yes, "variant": "danger", "on_click": f"{ident}.yes"},
                {"type": "button", "text": "Back", "on_click": f"{ident}.no", "default": True}]}]}

    def when_phase(phase, text):
        return {"type": "text", "text": text, "visible": {"path": "run.phase", "eq": phase}}

    run_area = [
        {"type": "row", "gap": "s", "children": [
            {"type": "button", "text": "Start", "variant": "primary", "on_click": "run.start", "validate": True, **idle},
            *([{"type": "button", "text": "Reset", "on_click": "form.reset", **idle}] if form else []),
            {"type": "button", "text": "Cancel", "variant": "danger", "on_click": "run.cancel", "enabled": "{run.running}"}]},
        {"type": "progress", "value": "{run.percent}", "label": "{run.status}"},
        when_phase("cancelling", "Stopping \u2026"),
        when_phase("done", "Done."),
        when_phase("cancelled", "Cancelled."),
        when_phase("failed", "Failed: see the log."),
        when_phase("stopped", "Stopped. Work may be left half done."),
        {"type": "text", "text": "Result: {run.result}", "visible": "{run.result}"},
        {"type": "text", "text": "Exit code: {run.exit_code}", "visible": "{run.exit_code}"},
        {"type": "table", "id": "log", "label": "Log", "grow": 1, "rows": "{run.log}", "row_key": "nr", "selected": "{run.last}",
         "columns": [{"key": "line", "title": "Log (last 200 lines)"}]},
    ]
    dialogs = [dialog("stop", "Stop the script?", "The script is stopped at once. Work may be left half done.", "Stop")]
    if dry:
        dialogs.insert(0, dialog("confirm", f"Run without {dry}?", f"{dry} is off: the script will make changes.", "Run"))
    # two panes: however many fields there are, the buttons and the log stay in sight
    template = {"uikit": 1, "root": {"type": "window", "title": title, "padding": "m", "children": [
        {"type": "split", "orientation": "vertical", "ratio": 0.55, "grow": 1, "children": [
            {"type": "column", "gap": "s", "children": children},
            {"type": "column", "gap": "s", "children": run_area}]}, *dialogs]}}
    state = {"form": form,
             "run": {"running": False, "phase": "", "percent": 0, "status": "Not started", "log": [], "last": None,
                     "result": "", "exit_code": None},
             "ui": {"stop": False, **({"confirm": False} if dry else {}), **({"remembered": False} if form else {})}}

    run = [f"if (-not {get}) {{ $app.Notify('Choose a value for {name}.', 'warning'); return }}" for get, name in checks]
    if run:
        run.insert(0, "$form = $app.Get('form')")
    if secret:
        run.append("$script:secrets = $data['secrets']   # they come only with this event")
    if dry:
        run.append(f"if ($app.Get('form.{dry}')) {{ Start-Target $app }} else {{ $app.Set('ui.confirm', $true) }}")
    else:
        run.append("Start-Target $app")

    def on(event, *lines):
        return "\n".join([f"    $app.On('{event}', {{", "        param($data, $app)", *(f"        {line}" for line in lines), "    })"])

    forget = ["$script:secrets = @{}"] if secret else []
    code = "\n".join([
        f"    $targetScript = '{quoted(script)}'   # seen from the folder of this script; \"Hand over\" packs this file too",
        "    if (-not [System.IO.Path]::IsPathRooted($targetScript)) { $targetScript = Join-Path $PSScriptRoot $targetScript }",
        "    if (-not (Test-Path -LiteralPath $targetScript)) { throw \"the script was not found: $targetScript\" }",
        "    # A file your script looks for in its loop, to end in good order. Without one, Cancel stops it at once.",
        "    $cancelFile = ''",
        *(["    $secrets = @{}"] if secret else []),
        *([REMEMBER.replace("__NAMES__", ", ".join(remember)).replace("__FILE__", quoted(f"{title}.last.json"))] if form else []),
        "",
        "    function Start-Target {",
        "        param($app)",
        "        $form = $app.Get('form')",
        "        $params = @{}   # an empty field is left out: then the default of the script counts",
        *(f"        {line}" for line in fixed + passed),
        *(f"        {line}" for line in forget),
        "        if ($app.StartRun('run', $targetScript, $params, $cancelFile)) { Save-LastValue $app }" if form
        else "        $null = $app.StartRun('run', $targetScript, $params, $cancelFile)",
        "    }"])
    events = [on("run.start", *run)]
    if form:
        events.append(on("form.reset", "$app.Update($defaults + @{ 'ui.remembered' = $false })",
                         "try { if (Test-Path -LiteralPath $lastPath) { Remove-Item -LiteralPath $lastPath } }",
                         "catch { $app.Log('WARN', \"the values of the last run cannot be deleted: $($_.Exception.Message)\") }"))
    if dry:
        events += [on("confirm.yes", "$app.Set('ui.confirm', $false)", "Start-Target $app"),
                   on("confirm.no", "$app.Set('ui.confirm', $false)", *forget)]
    events += [on("run.cancel", "$app.Set('ui.stop', $true)"),
               on("stop.yes", "$app.Set('ui.stop', $false)", "$null = $app.CancelRun('run')"),
               on("stop.no", "$app.Set('ui.stop', $false)"),
               on("run.ended", "$app.Set('ui.stop', $false)   # nothing left to stop")]
    return template, state, "\n\n".join([code, *events])
