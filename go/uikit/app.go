// Package uikit shows a window described by a JSON template in the browser or in the native renderer.
// The application owns the state; the library keeps every connected renderer in sync with it.
//
//	app, err := uikit.New(uikit.Options{Template: files, Path: "main.ui.json", State: state})
//	app.On("task.add", func(e uikit.Event) { app.Set("tasks", tasks) })
//	mux.Handle("/", app.Handler()) // inside the application's own server, or
//	err = app.Run()                // start one, open the browser, wait until Close or Ctrl+C
//
// All methods may be called from any goroutine.
package uikit

import (
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"maps"
	"net/http"
	"path"
	"regexp"
	"runtime/debug"
	"slices"
	"sync"
	"time"

	assets "github.com/bkemmler/uikit"
)

const (
	protocol       = 1
	templateFormat = 1
	maxRows        = 1000 // rows a renderer gets in one answer
)

type object = map[string]any

// Options for New. Template, Path and State are the usual ones.
type Options struct {
	Template fs.FS  // where the template and its language files are, e.g. an embed.FS or os.DirFS(".")
	Path     string // the template inside Template
	Theme    string // theme file inside Template; empty = the default theme
	State    any    // anything that becomes a JSON object; nil = empty
	// Icon is a PNG file inside Template, square, at least 512 x 512: the icon of the browser tab. With
	// NoToken the browser can also install the application, over https or on localhost. Everybody who
	// reaches the port can read the icon.
	Icon string

	// Allow, if set, is asked before a renderer connects, before every message in both directions and
	// before a download. On false the connection ends and the page goes to /login, which the
	// application has to serve. It is called from several goroutines at once, often: keep it fast.
	Allow func(*http.Request) bool
	// NoToken switches the access token off. Then every program on this machine (and everybody who
	// reaches the port) can use the window, unless Allow or the application's own server stops them.
	NoToken bool

	Host      string       // for Start and Run; default 127.0.0.1. There is no TLS: keep it local
	Port      int          // for Start and Run; 0 = any free port
	NoBrowser bool         // Run prints the address instead of opening the browser
	Log       *slog.Logger // default slog.Default()
}

// Event is what a handler gets. Its own Focus, Download and PostMessage reach only the renderer that
// sent it.
type Event struct {
	Name string
	Data map[string]any
	// Client is a random id of the window's connection, the same from uikit.connect to
	// uikit.disconnect; a new one after a reconnect. It says which window it is, not who sits there.
	Client string
	conn   *conn
}

// Sort is the order a paged table asks for; nil if none is set.
type Sort struct {
	Key string `json:"key"`
	Dir string `json:"dir"` // "asc" or "desc"
}

// RowsFunc returns the total number of rows and the ones from offset on, at most count (a slice of
// anything that becomes JSON objects).
type RowsFunc func(offset, count int, sort *Sort) (total int, rows any, err error)

type App struct {
	files     fs.FS
	theme     string
	allow     func(*http.Request) bool
	token     string
	host      string
	port      int
	noBrowser bool
	log       *slog.Logger
	types     map[string]bool
	icon      []byte // PNG, nil without
	iconSize  uint32

	closed    chan struct{}
	closeOnce sync.Once

	mu        sync.Mutex // guards everything below; never held while application code runs
	doc       object
	themeDoc  any
	langs     map[string]any
	writable  []string
	state     any
	lang      string
	region    string
	mode      string
	handlers  map[string]func(Event)
	rows      map[string]RowsFunc
	conns     map[*conn]bool
	downloads map[string]download
	server    *http.Server
	url       string
}

// New reads and checks the template. Nothing is served yet.
func New(o Options) (*App, error) {
	a := &App{
		files: o.Template, theme: o.Theme, allow: o.Allow, host: o.Host, port: o.Port, noBrowser: o.NoBrowser, log: o.Log,
		types: map[string]bool{}, closed: make(chan struct{}), mode: "system",
		handlers: map[string]func(Event){}, rows: map[string]RowsFunc{}, conns: map[*conn]bool{}, downloads: map[string]download{},
	}
	if o.Template == nil {
		return nil, errors.New("uikit: Options.Template is missing")
	}
	if a.host == "" {
		a.host = "127.0.0.1"
	}
	if a.log == nil {
		a.log = slog.Default()
	}
	if !o.NoToken {
		a.token = randomKey()
	} else if a.allow == nil {
		a.log.Warn("uikit: running without access token")
	}
	state, err := normal(o.State)
	if err != nil {
		return nil, fmt.Errorf("uikit: state: %w", err)
	}
	if state == nil {
		state = object{}
	}
	if _, ok := state.(object); !ok {
		return nil, errors.New("uikit: state is not a JSON object")
	}
	a.state = state

	var schema struct {
		Defs map[string]struct {
			Properties struct {
				Type struct{ Const string }
			}
		} `json:"$defs"`
	}
	if err := readJSON(assets.FS, "schema/template.schema.json", &schema); err != nil {
		return nil, err
	}
	for _, def := range schema.Defs {
		if kind := def.Properties.Type.Const; kind != "" {
			a.types[kind] = true
		}
	}
	if err := a.Load(o.Path); err != nil {
		return nil, err
	}
	if o.Icon != "" {
		if a.icon, a.iconSize, err = readIcon(o.Template, o.Icon); err != nil {
			return nil, err
		}
	}
	return a, nil
}

func readJSON(files fs.FS, name string, into any) error {
	raw, err := fs.ReadFile(files, name)
	if err == nil {
		err = json.Unmarshal(raw, into)
	}
	if err != nil {
		return fmt.Errorf("uikit: %s: %w", name, err)
	}
	return nil
}

// Load replaces the template, also while renderers are connected. On an error the old one stays.
func (a *App) Load(name string) error {
	var doc object
	if err := readJSON(a.files, name, &doc); err != nil {
		return err
	}
	if err := checkTemplate(doc, a.types); err != nil {
		return fmt.Errorf("uikit: %s: %w", name, err)
	}
	files, themeFile := a.files, a.theme
	if themeFile == "" {
		files, themeFile = assets.FS, "themes/default.theme.json"
	}
	var theme any
	if err := readJSON(files, themeFile, &theme); err != nil {
		return err
	}
	langs := map[string]any{}
	declared, _ := doc["i18n"].(object)
	for lang, file := range declared {
		rel, _ := file.(string)
		var table any
		if err := readJSON(a.files, path.Join(path.Dir(name), rel), &table); err != nil {
			return err
		}
		langs[lang] = table
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	a.doc, a.themeDoc, a.langs, a.writable = doc, theme, langs, writablePaths(doc)
	a.initAll()
	return nil
}

// ---- application side ----

// On sets the handler of an event; "*" gets every event without its own. Handlers of one window run
// one after the other, so start a goroutine for long work. "uikit.connect" and "uikit.disconnect"
// tell about renderers coming and going.
func (a *App) On(name string, handler func(Event)) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.handlers[name] = handler
}

// Rows sets where a paged table gets its rows from.
func (a *App) Rows(id string, provider RowsFunc) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.rows[id] = provider
}

// Get returns a copy of the value at a dot path, nil if there is none. Like everything from JSON,
// numbers are float64, lists []any and objects map[string]any.
func (a *App) Get(path string) any {
	a.mu.Lock()
	defer a.mu.Unlock()
	v, _ := getPath(a.state, split(path))
	return clone(v)
}

// Set changes one value and shows it everywhere. An error (also logged) means the value is no JSON or
// the path names a list entry that does not exist.
func (a *App) Set(path string, value any) error { return a.Update(object{path: value}) }

// Update changes several values in one step, in the order of their paths; none if one is impossible
// as JSON.
func (a *App) Update(values map[string]any) error {
	paths := slices.Sorted(maps.Keys(values))
	clean := object{}
	for _, p := range paths {
		v, err := normal(values[p])
		if err == nil && p == "" {
			err = errors.New("empty path")
		}
		if err != nil {
			return a.failed(p, err)
		}
		clean[p] = v
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	var ops []object
	var failure error
	for _, p := range paths {
		if _, err := setPath(a.state, split(p), clean[p]); err != nil {
			failure = a.failed(p, err)
			break // what was set before must still reach the renderers
		}
		ops = append(ops, object{"path": p, "value": clean[p]})
	}
	if len(ops) > 0 {
		a.broadcast(object{"type": "patch", "ops": ops}, nil)
	}
	return failure
}

func (a *App) failed(path string, err error) error {
	a.log.Error("uikit: state not changed", "path", path, "error", err)
	return fmt.Errorf("uikit: set %q: %w", path, err)
}

// Remove deletes an object key or a list entry; a missing one is no error.
func (a *App) Remove(path string) {
	if path == "" {
		return
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if _, ok := getPath(a.state, split(path)); ok {
		removePath(a.state, split(path))
		a.broadcast(object{"type": "patch", "ops": []object{{"path": path, "remove": true}}}, nil)
	}
}

// Notify shows a short message; level is info, success, warning or error.
func (a *App) Notify(level, text string) {
	a.toAll(object{"type": "notify", "level": level, "text": text})
}

// NotifyDesktop shows a message of the desktop instead, also while the window is hidden; a click on it
// sends event (without data), "" does nothing. Native program on Linux only, elsewhere it is the short
// message of Notify. The desktop may keep the text in its history and show it on the lock screen.
func (a *App) NotifyDesktop(level, text, event string) {
	msg := object{"type": "notify", "level": level, "text": text, "desktop": true}
	if event != "" {
		msg["event"] = event
	}
	a.toAll(msg)
}

// RefreshRows makes a paged table load again after its data changed.
func (a *App) RefreshRows(id string) {
	a.toAll(object{"type": "rows", "id": id, "reset": true, "offset": 0, "total": 0, "rows": []any{}})
}

// Focus puts the cursor into an element, in every window.
func (a *App) Focus(id string) { a.toAll(object{"type": "focus", "id": id}) }

// Focus puts the cursor into an element of the window the event came from.
func (e Event) Focus(id string) { e.conn.send(textFrame(object{"type": "focus", "id": id})) }

// PostMessage hands a JSON object to the scripts in the page the event came from (window.postMessage),
// e.g. a browser extension (web only). It needs on_message in the template's window; every script in
// that page can read it. An error means that data is no JSON.
func (e Event) PostMessage(data map[string]any) error {
	clean, err := normal(data)
	if err != nil {
		return fmt.Errorf("uikit: post message: %w", err)
	}
	if e.conn.renderer != "web" {
		e.conn.app.log.Warn("uikit: this renderer has no page for a message", "renderer", e.conn.renderer)
		return nil
	}
	e.conn.send(textFrame(object{"type": "message", "data": clean}))
	return nil
}

// SetLang fixes the language for everybody; it must be declared in the template. An empty one goes
// back to the language of each renderer.
func (a *App) SetLang(lang string) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	if _, ok := a.langs[lang]; !ok && lang != "" {
		return fmt.Errorf("uikit: language %q is not declared in the template", lang)
	}
	a.lang = lang
	a.initAll()
	return nil
}

var regionCode = regexp.MustCompile(`^(iso|[a-z]{2,3}(-[A-Z]{2})?)$`)

// SetRegion shows dates and numbers with a format as this region writes them, for everybody, e.g. "de-CH"
// or "iso". An empty one goes back to the region of each browser or system. A region without formats of
// its own (web/regions.js) is shown like "iso".
func (a *App) SetRegion(region string) error {
	if region != "" && !regionCode.MatchString(region) {
		return fmt.Errorf("uikit: %q is no region code such as de-DE", region)
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if region != a.region {
		a.region = region
		a.initAll()
	}
	return nil
}

// SetMode is light, dark or system.
func (a *App) SetMode(mode string) error {
	if mode != "light" && mode != "dark" && mode != "system" {
		return fmt.Errorf("uikit: unknown mode %q", mode)
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	a.mode = mode
	a.initAll()
	return nil
}

// ---- sending; broadcast, initAll and initFor need a.mu ----

func (a *App) broadcast(msg object, skip *conn) {
	if len(a.conns) == 0 {
		return
	}
	f := textFrame(msg)
	for c := range a.conns {
		if c != skip {
			c.send(f)
		}
	}
}

func (a *App) toAll(msg object) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.broadcast(msg, nil)
}

func (a *App) initAll() {
	for c := range a.conns {
		c.send(a.initFor(c))
	}
}

// langFor needs a.mu. It returns the language for somebody who asks for this one.
func (a *App) langFor(wanted string) string {
	fallback, _ := a.doc["default_lang"].(string)
	for _, l := range []string{a.lang, wanted, fallback} {
		if _, ok := a.langs[l]; ok {
			return l
		}
	}
	if fallback == "" {
		return "en"
	}
	return fallback
}

func (a *App) initFor(c *conn) []byte {
	lang := a.langFor(c.lang)
	table := a.langs[lang]
	if table == nil {
		table = object{}
	}
	msg := object{"type": "init", "protocol": protocol, "template": a.doc, "theme": a.themeDoc,
		"mode": a.mode, "lang": lang, "i18n": table, "state": a.state}
	if a.region != "" {
		msg["region"] = a.region
	}
	return textFrame(msg)
}

// ---- receiving ----

type protocolError struct{ code, text string }

func (e *protocolError) Error() string { return e.code + ": " + e.text }

func badMessage(format string, args ...any) error {
	return &protocolError{"bad_message", fmt.Sprintf(format, args...)}
}

// serve runs one connection until it ends.
func (a *App) serve(c *conn) {
	go c.writeLoop()
	ready := false
	defer func() {
		a.mu.Lock()
		delete(a.conns, c)
		a.mu.Unlock()
		c.send(frame(opClose, nil))
		<-c.done
		if ready {
			a.log.Info("uikit: renderer disconnected", "renderer", c.renderer)
			a.handle(c, "uikit.disconnect", object{"renderer": c.renderer})
		}
	}()
	c.net.SetReadDeadline(time.Now().Add(helloTimeout))
	for {
		raw, err := c.read()
		if err == nil && !c.allowed() {
			c.send(errorFrame("logged_out", "login ended"))
			return
		}
		if err == nil {
			var msg object
			if json.Unmarshal(raw, &msg) != nil {
				err = badMessage("not valid JSON")
			} else if kind, ok := msg["type"].(string); !ok {
				err = badMessage("message needs a string field 'type'")
			} else if ready {
				err = a.dispatch(c, kind, msg)
			} else if err = a.hello(c, kind, msg); err == nil {
				ready = true
				c.net.SetReadDeadline(time.Time{})
				data := object{"renderer": c.renderer}
				if geometry, ok := msg["geometry"].(object); ok {
					data["geometry"] = geometry
				}
				a.handle(c, "uikit.connect", data)
			}
		}
		if err == nil {
			continue
		}
		var bad *protocolError
		if !errors.As(err, &bad) { // the connection itself failed or was closed
			return
		}
		a.log.Warn("uikit: message refused", "code", bad.code, "reason", bad.text)
		c.send(errorFrame(bad.code, bad.text))
		if !ready {
			return
		}
	}
}

func (a *App) hello(c *conn, kind string, msg object) error {
	if kind != "hello" {
		return badMessage("the first message must be 'hello'")
	}
	if v, _ := msg["protocol"].(float64); v != protocol {
		return &protocolError{"protocol_mismatch", fmt.Sprintf("application speaks protocol %d", protocol)}
	}
	if token, _ := msg["token"].(string); a.token != "" && !sameText(token, a.token) {
		return &protocolError{"bad_token", "access token is missing or wrong"}
	}
	c.lang, _ = msg["lang"].(string)
	if c.renderer, _ = msg["renderer"].(string); c.renderer != "native" {
		c.renderer = "web"
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.isClosed() {
		return errClosed
	}
	a.log.Info("uikit: renderer connected", "renderer", c.renderer)
	c.send(a.initFor(c))
	a.conns[c] = true
	return nil
}

func (a *App) dispatch(c *conn, kind string, msg object) error {
	switch kind {
	case "change":
		return a.change(c, msg)
	case "event":
		name, _ := msg["name"].(string)
		data, _ := msg["data"].(object)
		switch name {
		case "uikit.logout": // belongs to the login of the Python library
		case "uikit.connect", "uikit.disconnect":
			return badMessage("event '%s' is reserved", name)
		default:
			a.handle(c, name, data)
		}
	case "rows_request":
		return a.sendRows(c, msg)
	case "error":
		a.log.Error("uikit: renderer reports an error", "code", msg["code"], "message", msg["message"])
	default:
		return &protocolError{"unknown_type", fmt.Sprintf("unknown message type '%s'", kind)}
	}
	return nil
}

func (a *App) change(c *conn, msg object) error {
	path, _ := msg["path"].(string)
	value, given := msg["value"]
	a.mu.Lock()
	defer a.mu.Unlock()
	if !given || !mayWrite(path, a.writable, a.state) {
		return badMessage("change to '%v' is not allowed by the template", msg["path"])
	}
	if _, err := setPath(a.state, split(path), value); err != nil {
		return badMessage("change to '%s' failed", path)
	}
	a.broadcast(object{"type": "patch", "ops": []object{{"path": path, "value": value}}}, c)
	return nil
}

func (a *App) handle(c *conn, name string, data object) {
	reserved := name == "uikit.connect" || name == "uikit.disconnect"
	a.mu.Lock()
	handler := a.handlers[name]
	if handler == nil && !reserved {
		handler = a.handlers["*"]
	}
	a.mu.Unlock()
	if handler == nil {
		if !reserved {
			a.log.Warn("uikit: no handler for event", "event", name)
		}
		return
	}
	if data == nil {
		data = object{}
	}
	if err := protect(func() error { handler(Event{Name: name, Data: data, Client: c.client, conn: c}); return nil }); err != nil {
		a.log.Error("uikit: handler failed", "event", name, "error", err)
		c.internalError("handling", name)
	}
}

func (a *App) sendRows(c *conn, msg object) error {
	id, _ := msg["id"].(string)
	a.mu.Lock()
	provider := a.rows[id]
	a.mu.Unlock()
	offset, okOffset := whole(msg, "offset", 0)
	count, okCount := whole(msg, "count", 100)
	if provider == nil || !okOffset || !okCount || offset < 0 {
		return badMessage("invalid rows_request")
	}
	count = min(max(count, 0), maxRows)
	var sort *Sort
	if s, ok := msg["sort"].(object); ok {
		sort = &Sort{}
		sort.Key, _ = s["key"].(string)
		sort.Dir, _ = s["dir"].(string)
	}
	total, rows := 0, any([]any{})
	err := protect(func() error {
		n, list, err := provider(offset, count, sort)
		if err != nil {
			return err
		}
		clean, err := normal(list)
		if err != nil {
			return err
		}
		if clean == nil { // a nil slice
			clean = []any{}
		}
		if _, ok := clean.([]any); !ok {
			return fmt.Errorf("rows are %T, not a list", list)
		}
		total, rows = n, clean
		return nil
	})
	if err != nil {
		a.log.Error("uikit: loading rows failed", "table", id, "error", err)
		c.internalError("loading", id)
	}
	c.send(textFrame(object{"type": "rows", "id": id, "offset": offset, "total": total, "rows": rows}))
	return nil
}

func whole(msg object, key string, missing int) (int, bool) {
	v, given := msg[key]
	if !given {
		return missing, true
	}
	n, ok := v.(float64)
	if !ok || n != float64(int64(n)) || n > 1<<53 || n < -(1<<53) {
		return 0, false
	}
	return int(n), true
}

// protect turns a panic in application code into an error, so one bad handler does not end the program.
func protect(f func() error) (err error) {
	defer func() {
		if r := recover(); r != nil {
			err = fmt.Errorf("panic: %v\n%s", r, debug.Stack())
		}
	}()
	return f()
}

func (c *conn) internalError(what, name string) {
	c.send(textFrame(object{"type": "notify", "level": "error",
		"text": fmt.Sprintf("Internal error while %s '%s'. See the application log.", what, name)}))
}
