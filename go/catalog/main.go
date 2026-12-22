// uikit catalog in Go: the same template, state and behaviour as catalog/app.py, and the reference for
// how an application uses the Go library. Run it in the repository root:
//
//	go run ./go/catalog               open the catalog in the browser
//	go run ./go/catalog --no-browser  print the address instead (it contains the access token)
//	go run ./go/catalog --port 8765   fixed port instead of a free one
//
// Not here, because the library has no such commands: file dialog and window control of the native renderer.
package main

import (
	"cmp"
	"encoding/json"
	"flag"
	"fmt"
	"log/slog"
	"math/rand/v2"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/bkemmler/uikit/go/uikit"
)

type object = map[string]any

const logRows = 100_000

func main() {
	noBrowser := flag.Bool("no-browser", false, "print the address instead of opening the browser")
	port := flag.Int("port", 0, "port to listen on (default: a free one)")
	verbose := flag.Bool("verbose", false, "debug log")
	flag.Parse()
	if *verbose {
		slog.SetLogLoggerLevel(slog.LevelDebug)
	}
	if err := run(*noBrowser, *port); err != nil {
		fmt.Fprintln(os.Stderr, "catalog:", err)
		os.Exit(1)
	}
}

func run(noBrowser bool, port int) error {
	files := os.DirFS("catalog") // an application of its own would embed its files (go:embed)
	raw, err := os.ReadFile("catalog/state.json")
	if err != nil {
		return fmt.Errorf("%w (start it in the repository root)", err)
	}
	var state object
	if err := json.Unmarshal(raw, &state); err != nil {
		return fmt.Errorf("catalog/state.json: %w", err)
	}
	app, err := uikit.New(uikit.Options{Template: files, Path: "catalog.ui.json", State: state, Port: port, NoBrowser: noBrowser})
	if err != nil {
		return err
	}
	register(app, state["form"])
	return app.Run()
}

func register(app *uikit.App, initialForm any) {
	list := func(path string) []any { l, _ := app.Get(path).([]any); return l }
	text := func(path string) string { s, _ := app.Get(path).(string); return s }
	set := func(path string, value any) func(uikit.Event) {
		return func(uikit.Event) { app.Set(path, value) }
	}

	app.On("about.open", set("ui.about_open", true))
	app.On("about.close", set("ui.about_open", false))
	app.On("about.pin", func(e uikit.Event) { // a secret input: its text arrives only here, never in the state; never log it
		secrets, _ := e.Data["secrets"].(object)
		pin, _ := secrets["pin"].(string)
		level := "warning"
		if pin != "" {
			level = "success"
		}
		app.Notify(level, fmt.Sprintf("PIN received (%d characters); the field is empty again.", len([]rune(pin))))
	})
	app.On("app.quit", func(uikit.Event) { app.Close() })
	app.On("view.toggle_dark", func(uikit.Event) {
		dark := app.Get("ui.dark") != true
		if dark {
			app.SetMode("dark")
		} else {
			app.SetMode("light")
		}
		app.Set("ui.dark", dark) // tick in the menu
	})
	app.On("lang.de", func(uikit.Event) { app.SetLang("de") })
	app.On("lang.en", func(uikit.Event) { app.SetLang("en") })
	app.On("demo.notify", func(uikit.Event) { app.Notify("info", "@msg.hello") })

	app.On("data.reload", func(uikit.Event) {
		devices := list("devices")
		for _, d := range devices {
			d := d.(object)
			d["ms"] = nil
			if d["state"] == "online" {
				d["ms"] = rand.IntN(40) + 1
			}
		}
		app.Update(object{"devices": devices, "status.message": time.Now().Format("reloaded 15:04:05")})
	})
	app.On("device.sort", func(e uikit.Event) {
		key, _ := e.Data["key"].(string)
		dir := e.Data["dir"]
		if dir != "asc" && dir != "desc" {
			key = "id"
		}
		devices := list("devices")
		slices.SortStableFunc(devices, func(a, b any) int {
			order := compare(a.(object)[key], b.(object)[key])
			if dir == "desc" {
				return -order
			}
			return order
		})
		app.Set("devices", devices)
	})
	app.On("device.edit", func(e uikit.Event) { // a cell writes nothing itself: check key and value here, whatever is not stored keeps its old value
		value := e.Data["value"]
		_, isBool := value.(bool)
		_, isText := value.(string)
		key := e.Data["key"]
		if !(key == "watch" && isBool || key == "note" && isText) {
			return
		}
		for i, d := range list("devices") {
			if d := d.(object); d["id"] == e.Data["row_key"] {
				d[key.(string)] = value
				app.Set(fmt.Sprintf("devices.%d", i), d)
			}
		}
	})
	app.On("stat.devices", func(uikit.Event) { app.Set("ui.stat_active", app.Get("ui.stat_active") != true) })
	app.On("device.find", func(uikit.Event) { // live input: selects the first matching device while typing, the table scrolls to it
		find := strings.ToLower(text("ui.find"))
		for _, d := range list("devices") {
			d := d.(object)
			if name, _ := d["name"].(string); find != "" && strings.Contains(strings.ToLower(name), find) {
				app.Set("ui.device", d["id"])
				return
			}
		}
	})
	app.On("devices.export", func(e uikit.Event) {
		var out strings.Builder
		out.WriteString("name;ip;state\r\n")
		for _, d := range list("devices") {
			d := d.(object)
			fmt.Fprintf(&out, "%v;%v;%v\r\n", d["name"], d["ip"], d["state"])
		}
		e.Download("devices.csv", []byte(out.String()))
	})

	// shortcut: the application errors below are English only (the library has no translate call), add one when an app needs it
	app.On("form.save", func(uikit.Event) { // only arrives if the renderer found all inputs valid; a check only the application can make follows
		if text("form.name") == "localhost" {
			app.Set("err.name", "localhost is reserved, choose another name.")
			return
		}
		app.Set("err.name", "")
		app.Notify("success", "@msg.saved")
	})
	app.On("form.kind_changed", func(uikit.Event) {
		message := ""
		if text("form.kind") == "printer" {
			message = "Printers are not monitored yet."
		}
		app.Set("err.kind", message)
	})
	app.On("form.reset", func(e uikit.Event) {
		app.Update(object{"form": initialForm, "err": object{"name": "", "kind": ""}})
		e.Focus("name")
	})
	app.On("form.delete", func(uikit.Event) { app.Notify("warning", "@msg.deleted") })
	app.On("job.step", func(uikit.Event) { // none -> 0 -> 25 ... 100 -> none: shows the indeterminate state too
		pct, running := app.Get("job.pct").(float64)
		switch {
		case !running:
			app.Set("job.pct", 0)
		case pct >= 100:
			app.Set("job.pct", nil)
		default:
			app.Set("job.pct", pct+25)
		}
	})

	registerContacts(app, list)

	app.Rows("log", func(offset, count int, sort *uikit.Sort) (int, any, error) {
		// 100,000 rows that exist only as a formula: the renderer never gets more than it shows
		start := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
		rows := []object{}
		for i := offset; i < min(offset+count, logRows); i++ {
			nr := i + 1
			if sort != nil && sort.Dir == "desc" {
				nr = logRows - i
			}
			rows = append(rows, object{"nr": nr, "text": fmt.Sprintf("log entry %d", nr),
				"time": start.Add(time.Duration(37*nr) * time.Second).Format(time.DateTime)})
		}
		return logRows, rows, nil
	})

	app.On("*", func(e uikit.Event) { // selections, tab changes, ...: just show what arrived
		message := e.Name
		if len(e.Data) > 0 {
			data, _ := json.Marshal(e.Data)
			message += " " + string(data)
		}
		app.Set("status.message", message)
	})
}

func registerContacts(app *uikit.App, list func(string) []any) {
	total := func() {
		sum := 0.0
		for _, c := range list("contacts") {
			amount, _ := c.(object)["amount"].(float64)
			sum += amount
		}
		app.Set("contacts_total", fmt.Sprintf("%.2f", sum))
	}
	// number reads an index the renderer sent; -1 if there is none
	number := func(v any) int {
		if n, ok := v.(float64); ok {
			return int(n)
		}
		return -1
	}
	app.On("contacts.add", func(uikit.Event) { // repeat: a longer list is all it takes, no new template
		app.Set("contacts", append(list("contacts"),
			object{"name": "", "amount": nil, "paid": false, "tab": 0, "phones": []any{}, "invoices": []any{}}))
	})
	app.On("contacts.remove", func(e uikit.Event) { // index: the entry whose button was clicked
		app.Remove(fmt.Sprintf("contacts.%d", number(e.Data["index"])))
		total()
	})
	app.On("contacts.phone_add", func(e uikit.Event) { // button in the outer entry: index is the contact
		path := fmt.Sprintf("contacts.%d.phones", number(e.Data["index"]))
		app.Set(path, append(list(path), object{"number": ""}))
	})
	app.On("contacts.phone_remove", func(e uikit.Event) { // nested repeat: indexes = [contact, phone]
		if at, _ := e.Data["indexes"].([]any); len(at) == 2 {
			app.Remove(fmt.Sprintf("contacts.%d.phones.%d", number(at[0]), number(at[1])))
		}
	})
	// A dialog cannot sit in a repeat entry (R3.56): one shared dialog edits a copy of the entry.
	app.On("contacts.edit", func(e uikit.Event) {
		i := number(e.Data["index"])
		if c, ok := app.Get(fmt.Sprintf("contacts.%d", i)).(object); ok {
			app.Update(object{"edit": object{"index": i, "name": c["name"], "amount": c["amount"]}, "ui.edit_open": true})
		}
	})
	app.On("contacts.edit_save", func(uikit.Event) {
		at := fmt.Sprintf("contacts.%d.", number(app.Get("edit.index")))
		app.Update(object{at + "name": app.Get("edit.name"), at + "amount": app.Get("edit.amount"), "ui.edit_open": false})
		total()
	})
	app.On("contacts.edit_cancel", func(uikit.Event) { app.Set("ui.edit_open", false) })
	app.On("contacts.changed", func(uikit.Event) { total() })
}

// compare orders numbers and texts; an empty value comes last.
func compare(a, b any) int {
	if a == nil || b == nil {
		switch {
		case a == b:
			return 0
		case a == nil:
			return 1
		}
		return -1
	}
	x, okX := a.(float64)
	y, okY := b.(float64)
	if okX && okY {
		return cmp.Compare(x, y)
	}
	return cmp.Compare(fmt.Sprint(a), fmt.Sprint(b))
}
