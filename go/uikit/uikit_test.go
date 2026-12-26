package uikit

import (
	"bufio"
	"bytes"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"reflect"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"testing/fstest"
	"time"
)

const testTemplate = `{"uikit": 1, "i18n": {"en": "i18n/en.json", "de": "i18n/de.json"}, "default_lang": "en",
  "root": {"type": "window", "title": "t", "children": [
    {"type": "input", "id": "name", "label": "n", "value": "{form.name}"},
    {"type": "progress", "value": "{job.pct}"},
    {"type": "repeat", "items": "{rows}", "children": [{"type": "input", "label": "n", "value": "{.name}"}]}]}}`

func files() fstest.MapFS {
	return fstest.MapFS{
		"ui/main.ui.json":  {Data: []byte(testTemplate)},
		"ui/other.ui.json": {Data: []byte(`{"uikit": 1, "root": {"type": "window", "title": "other", "children": []}}`)},
		"ui/bad.ui.json":   {Data: []byte(`{"uikit": 1, "root": {"type": "window", "title": "t", "children": [{"type": "nope"}]}}`)},
		"ui/i18n/en.json":  {Data: []byte(`{"a": "b"}`)},
		"ui/i18n/de.json":  {Data: []byte(`{"a": "c"}`)},
	}
}

type logBuffer struct {
	mu sync.Mutex
	bytes.Buffer
}

func (b *logBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.Buffer.Write(p)
}

func (b *logBuffer) text() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.Buffer.String()
}

func start(t *testing.T, change func(*Options)) (*App, *logBuffer) {
	t.Helper()
	out := &logBuffer{}
	o := Options{Template: files(), Path: "ui/main.ui.json", Log: slog.New(slog.NewTextHandler(out, nil)),
		State: object{"form": object{"name": "nas"}, "job": object{"pct": 1}, "version": "1", "rows": []object{{"name": "a"}}}}
	if change != nil {
		change(&o)
	}
	a, err := New(o)
	if err != nil {
		t.Fatal(err)
	}
	if err := a.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(a.Close)
	return a, out
}

// client is a minimal renderer.
type client struct {
	t   *testing.T
	net net.Conn
	in  *bufio.Reader
}

func address(a *App) string { return strings.TrimSuffix(strings.TrimPrefix(a.URL(), "http://"), "/") }

func dial(t *testing.T, a *App, header string) (*client, int) {
	t.Helper()
	c, err := net.Dial("tcp", address(a))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { c.Close() })
	c.SetDeadline(time.Now().Add(10 * time.Second))
	io.WriteString(c, "GET /ws HTTP/1.1\r\nHost: "+address(a)+"\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"+
		"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"+header+"\r\n")
	in := bufio.NewReader(c)
	resp, err := http.ReadResponse(in, nil)
	if err != nil {
		t.Fatal(err)
	}
	if resp.StatusCode == 101 && resp.Header.Get("Sec-WebSocket-Accept") != "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" { // RFC 6455
		t.Fatal("wrong Sec-WebSocket-Accept")
	}
	return &client{t, c, in}, resp.StatusCode
}

func (c *client) frame(head byte, data []byte) {
	f := frame(0, data)
	f[0] = head
	f[1] |= 0x80
	n := len(f) - len(data)
	mask := []byte{1, 2, 3, 4}
	out := append(slices.Clone(f[:n]), mask...)
	for i, b := range data {
		out = append(out, b^mask[i%4])
	}
	c.net.Write(out)
}

func (c *client) send(msg object) {
	raw, _ := json.Marshal(msg)
	c.frame(0x81, raw)
}

// raw returns opcode and content of the next frame, or -1 at the end.
func (c *client) raw() (int, []byte) {
	head := make([]byte, 2)
	if _, err := io.ReadFull(c.in, head); err != nil {
		var timeout net.Error
		if errors.As(err, &timeout) && timeout.Timeout() {
			c.t.Fatal("nothing received")
		}
		return -1, nil
	}
	size := uint64(head[1])
	if size == 126 {
		var n uint16
		binary.Read(c.in, binary.BigEndian, &n)
		size = uint64(n)
	} else if size == 127 {
		binary.Read(c.in, binary.BigEndian, &size)
	}
	data := make([]byte, size)
	io.ReadFull(c.in, data)
	return int(head[0] & 15), data
}

// recv returns the next message, nil once the connection is closed.
func (c *client) recv() object {
	op, data := c.raw()
	if op != opText {
		return nil
	}
	var msg object
	if err := json.Unmarshal(data, &msg); err != nil {
		c.t.Fatal(err)
	}
	return msg
}

func (c *client) expect(kind string) object {
	c.t.Helper()
	msg := c.recv()
	if msg["type"] != kind {
		c.t.Fatalf("expected %s, got %v", kind, msg)
	}
	return msg
}

// quiet checks that nothing is waiting: the answer to an unknown message must be the next one.
func (c *client) quiet() {
	c.t.Helper()
	c.send(object{"type": "marker"})
	if msg := c.expect("error"); msg["code"] != "unknown_type" {
		c.t.Fatalf("unexpected %v", msg)
	}
}

func hello(a *App) object {
	return object{"type": "hello", "protocol": 1, "renderer": "web", "token": a.Token()}
}

func connect(t *testing.T, a *App) *client {
	t.Helper()
	c, _ := dial(t, a, "")
	c.send(hello(a))
	c.expect("init")
	return c
}

func get(t *testing.T, a *App, path string, header ...string) (*http.Response, string) {
	t.Helper()
	req := httptest.NewRequest("GET", "http://"+address(a)+"/", nil)
	req.URL.Path = path
	for i := 0; i < len(header); i += 2 {
		req.Header.Set(header[i], header[i+1])
	}
	w := httptest.NewRecorder()
	a.Handler().ServeHTTP(w, req)
	return w.Result(), w.Body.String()
}

func parsed(t *testing.T, text string) any {
	t.Helper()
	var v any
	if err := json.Unmarshal([]byte(text), &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func TestPaths(t *testing.T) {
	state := parsed(t, `{"a": [{"b": 1}, {"b": 2}], "s": "x"}`)
	for _, step := range []struct {
		path  string
		value any
		ok    bool
	}{{"a.1.b", 5.0, true}, {"s.deep.er", 1.0, true}, {"new.x", nil, true}, {"a.2", 1.0, false}, {"a.x.b", 1.0, false}} {
		if _, err := setPath(state, split(step.path), step.value); (err == nil) != step.ok {
			t.Errorf("set %s: %v", step.path, err)
		}
	}
	for _, p := range []string{"a.0", "s.deep.er", "a.7", "nope.x", "new.x.y"} {
		removePath(state, split(p))
	}
	if want := parsed(t, `{"a": [{"b": 5}], "s": {"deep": {}}, "new": {"x": null}}`); !reflect.DeepEqual(state, want) {
		t.Errorf("got %v, want %v", state, want)
	}
}

func TestWriteProtection(t *testing.T) {
	for _, c := range []struct {
		name, template, state string
		allowed, good, bad    []string
	}{
		{"progress", `{"type": "column", "children": [{"type": "progress", "value": "{p}"}, {"type": "input", "value": "{q}"},
			{"type": "table", "selected": "{s}", "view": "{v.t}"}]}`, `{}`, []string{"q", "s", "v.t"}, []string{"q", "s", "v.t"}, []string{"p", "", "q.x", "v"}},
		{"repeat", `[{"type": "repeat", "items": "{rows}", "children": [{"type": "input", "value": "{.name}"},
			{"type": "input", "value": "{.}"}, {"type": "input", "value": "{q}"}]}]`, `{"rows": [{"name": "a"}, {"name": "b"}]}`,
			[]string{"q", "rows.*", "rows.*.name"}, []string{"rows.1.name", "rows.0", "q"},
			[]string{"rows.2.name", "rows.x.name", "rows.-1.name", "rows.+1.name", "rows.².name", "rows.*", "rows.1.other", "rows"}},
		{"nested", `[{"type": "repeat", "items": "{a}", "children": [
			{"type": "repeat", "items": "{.b}", "children": [{"type": "input", "value": "{.x}"}]},
			{"type": "repeat", "items": "{.c}", "children": [{"type": "repeat", "items": "{.}", "children": [{"type": "input", "value": "{.}"}]}]}]}]`,
			`{"a": [{"b": [{"x": "1"}], "c": [["p", "q"]]}, {"b": [], "c": []}]}`,
			[]string{"a.*.b.*.x", "a.*.c.*.*"}, []string{"a.0.b.0.x", "a.0.c.0.1"},
			[]string{"a.0.b.1.x", "a.1.b.0.x", "a.2.b.0.x", "a.0.b.x.x", "a.*.b.*.x", "a.0.b.*.x", "a.0.b.0.y", "a.0.b.0", "a.0.c.0.2"}},
	} {
		allowed := writablePaths(parsed(t, c.template))
		slices.Sort(allowed)
		if !slices.Equal(allowed, c.allowed) {
			t.Errorf("%s: writable %v, want %v", c.name, allowed, c.allowed)
		}
		state := parsed(t, c.state)
		for _, p := range c.good {
			if !mayWrite(p, allowed, state) {
				t.Errorf("%s: %q refused", c.name, p)
			}
		}
		for _, p := range c.bad {
			if mayWrite(p, allowed, state) {
				t.Errorf("%s: %q allowed", c.name, p)
			}
		}
	}
}

func TestHandshake(t *testing.T) {
	a, out := start(t, nil)
	for name, c := range map[string]struct {
		msg  object
		code string
	}{
		"missing token": {object{"type": "hello", "protocol": 1}, "bad_token"},
		"wrong token":   {object{"type": "hello", "protocol": 1, "token": a.Token() + "x"}, "bad_token"},
		"protocol":      {object{"type": "hello", "protocol": 2, "token": a.Token()}, "protocol_mismatch"},
		"before hello":  {object{"type": "change", "path": "form.name", "value": "x"}, "bad_message"},
	} {
		conn, _ := dial(t, a, "")
		conn.send(c.msg)
		if msg := conn.expect("error"); msg["code"] != c.code {
			t.Errorf("%s: %v", name, msg)
		}
		if conn.recv() != nil {
			t.Errorf("%s: connection still open", name)
		}
	}
	if a.Get("form.name") != "nas" {
		t.Error("state changed before hello")
	}
	c, _ := dial(t, a, "")
	msg := hello(a)
	msg["lang"] = "de"
	c.send(msg)
	init := c.expect("init")
	if init["lang"] != "de" || init["protocol"] != 1.0 || init["mode"] != "system" || init["i18n"].(object)["a"] != "c" {
		t.Errorf("init: %v", init)
	}
	if strings.Contains(out.text(), a.Token()) {
		t.Error("token in the log")
	}
	if _, status := dial(t, a, "Origin: http://evil.example\r\n"); status != 403 {
		t.Errorf("foreign origin: %d", status)
	}
	if _, status := dial(t, a, "Origin: "+strings.TrimSuffix(a.URL(), "/")+"\r\n"); status != 101 {
		t.Errorf("own origin: %d", status)
	}
}

func TestWebSocketFrames(t *testing.T) {
	a, _ := start(t, nil)
	c := connect(t, a)
	raw := []byte(`{"type": "change", "path": "form.name", "value": "` + strings.Repeat("x", 70000) + `"}`)
	c.frame(0x01, raw[:10]) // in fragments, with a ping between them
	c.frame(0x89, []byte("hi"))
	c.frame(0x80, raw[10:])
	if op, data := c.raw(); op != opPong || string(data) != "hi" {
		t.Fatalf("no pong: %d %s", op, data)
	}
	c.quiet()
	if got, _ := a.Get("form.name").(string); len(got) != 70000 {
		t.Errorf("fragmented message lost: %d", len(got))
	}
	c.frame(0x82, []byte("x"))
	c.expect("error")
	c.frame(0x81, []byte("no json"))
	c.expect("error")
	c.frame(0x88, nil)
	if op, _ := c.raw(); op != opClose {
		t.Error("close not answered")
	}

	c = connect(t, a)
	c.net.Write([]byte{0x81, 2, '{', '}'}) // not masked
	if c.recv() != nil {
		t.Error("unmasked frame accepted")
	}
	c = connect(t, a)
	c.net.Write([]byte{0x81, 0xff, 0, 0, 0, 0, 0, 0x10, 0, 1}) // announces 1 MiB + 1
	if c.recv() != nil {
		t.Error("oversized message accepted")
	}
}

func TestChanges(t *testing.T) {
	a, _ := start(t, nil)
	one, two := connect(t, a), connect(t, a)
	one.send(object{"type": "change", "path": "form.name", "value": "new"})
	op := two.expect("patch")["ops"].([]any)[0].(object)
	if op["path"] != "form.name" || op["value"] != "new" || a.Get("form.name") != "new" {
		t.Errorf("change: %v", op)
	}
	one.quiet() // no echo
	for _, msg := range []object{{"path": "version", "value": "x"}, {"path": "form", "value": "x"}, {"path": "job.pct", "value": 5},
		{"path": "rows.1.name", "value": "x"}, {"path": nil, "value": 1}, {"path": "form.name"}} {
		msg["type"] = "change"
		one.send(msg)
		if one.expect("error")["code"] != "bad_message" {
			t.Errorf("accepted: %v", msg)
		}
	}
	two.quiet()

	type row struct {
		Name string `json:"name"`
	}
	rows := []row{{"a"}, {"b"}}
	if err := a.Update(object{"rows": rows, "version": "2"}); err != nil {
		t.Fatal(err)
	}
	rows[0].Name = "changed later"
	if ops := one.expect("patch")["ops"].([]any); len(ops) != 2 || a.Get("rows.0.name") != "a" {
		t.Errorf("update: %v", ops)
	}
	a.Get("rows").([]any)[0] = nil // a copy
	if a.Get("rows.0.name") != "a" {
		t.Error("Get hands out the state itself")
	}
	a.Remove("rows.0")
	if op := one.expect("patch")["ops"].([]any)[0].(object); op["remove"] != true || a.Get("rows.0.name") != "b" {
		t.Errorf("remove: %v", op)
	}
	if a.Set("version", func() {}) == nil || a.Set("rows.9", 1) == nil || a.Set("", 1) == nil {
		t.Error("impossible Set without error")
	}
	one.quiet()
}

func TestEvents(t *testing.T) {
	a, out := start(t, nil)
	var seen []string
	var mu sync.Mutex
	var clients []string
	note := func(e Event) {
		mu.Lock()
		seen, clients = append(seen, e.Name), append(clients, e.Client)
		mu.Unlock()
	}
	gone := make(chan string, 1)
	a.On("uikit.connect", func(e Event) { note(e); a.Set("geometry", e.Data["geometry"]) })
	a.On("uikit.disconnect", func(e Event) { gone <- e.Client })
	a.On("*", note)
	a.On("fail", func(Event) { panic("secret detail") })
	a.On("caller", func(e Event) {
		e.Focus("name")
		if e.PostMessage(object{"bad": func() {}}) == nil || e.PostMessage(object{"list": []int{1}}) != nil {
			t.Error("PostMessage: error")
		}
		e.Download("ä b.txt", []byte("data"))
	})
	c, _ := dial(t, a, "")
	msg := hello(a)
	msg["geometry"] = object{"width": 5}
	c.send(msg)
	c.expect("init")
	c.expect("patch")
	if a.Get("geometry.width") != 5.0 {
		t.Error("geometry missing")
	}
	other := connect(t, a)
	c.expect("patch")
	other.expect("patch")

	c.send(object{"type": "event", "name": "uikit.connect"})
	c.expect("error")
	c.send(object{"type": "event", "name": "uikit.logout"})
	c.send(object{"type": "event", "name": "any", "data": object{"x": 1}})
	c.send(object{"type": "event", "name": "fail"})
	if text := c.expect("notify")["text"].(string); !strings.Contains(text, "'fail'") || strings.Contains(text, "secret") {
		t.Errorf("notify: %s", text)
	}
	if !strings.Contains(out.text(), "secret detail") {
		t.Error("panic not in the log")
	}
	c.send(object{"type": "event", "name": "caller"})
	if c.expect("focus")["id"] != "name" {
		t.Error("focus")
	}
	if data := c.expect("message")["data"]; !reflect.DeepEqual(data, object{"list": []any{1.0}}) {
		t.Errorf("message: %v", data)
	}
	link := c.expect("download")["url"].(string)
	other.quiet() // all only for the caller
	resp, body := get(t, a, link)
	if body != "data" || resp.Header.Get("Cache-Control") != "no-store" ||
		resp.Header.Get("Content-Disposition") != `attachment; filename="_ b.txt"; filename*=UTF-8''%C3%A4%20b.txt` {
		t.Errorf("download: %q %v", body, resp.Header)
	}
	if resp, _ := get(t, a, link); resp.StatusCode != 404 {
		t.Error("download link works twice")
	}
	mu.Lock()
	if !slices.Equal(seen, []string{"uikit.connect", "uikit.connect", "any"}) {
		t.Errorf("events: %v", seen)
	}
	mine := clients[0]
	if mine == "" || clients[1] == mine || clients[2] != mine {
		t.Error("Client does not tell the windows apart")
	}
	mu.Unlock()
	c.net.Close()
	select {
	case id := <-gone:
		if id != mine {
			t.Error("another Client at uikit.disconnect")
		}
	case <-time.After(5 * time.Second):
		t.Error("no uikit.disconnect")
	}
}

func TestDownloadExpiresAndIsWebOnly(t *testing.T) {
	a, _ := start(t, nil)
	c := connect(t, a)
	a.Download("a.csv", []byte("x"))
	link := c.expect("download")["url"].(string)
	a.mu.Lock()
	for key, d := range a.downloads {
		d.expires = time.Now().Add(-time.Second)
		a.downloads[key] = d
	}
	a.mu.Unlock()
	if resp, _ := get(t, a, link); resp.StatusCode != 404 {
		t.Error("expired link works")
	}
	native, _ := dial(t, a, "")
	msg := hello(a)
	msg["renderer"] = "native"
	native.send(msg)
	native.expect("init")
	a.Download("a.csv", []byte("x"))
	c.expect("download")
	a.On("ask", func(e Event) { e.PostMessage(object{"x": 1}) })
	native.send(object{"type": "event", "name": "ask"})
	native.quiet()
}

func TestRows(t *testing.T) {
	a, _ := start(t, nil)
	var asked int
	a.Rows("log", func(offset, count int, sort *Sort) (int, any, error) {
		asked = count
		if sort != nil && sort.Key == "bad" {
			return 0, nil, errors.New("secret detail")
		}
		return 5, []object{{"nr": offset}}, nil
	})
	a.Rows("none", func(int, int, *Sort) (int, any, error) { return 0, []string(nil), nil })
	c := connect(t, a)
	c.send(object{"type": "rows_request", "id": "log", "offset": 3, "count": 5000})
	if msg := c.expect("rows"); msg["total"] != 5.0 || msg["rows"].([]any)[0].(object)["nr"] != 3.0 || asked != 1000 {
		t.Errorf("rows: %v, asked for %d", msg, asked)
	}
	c.send(object{"type": "rows_request", "id": "none"})
	if msg := c.expect("rows"); msg["rows"] == nil {
		t.Error("nil slice must become an empty list")
	}
	c.send(object{"type": "rows_request", "id": "log", "sort": object{"key": "bad", "dir": "asc"}})
	if text := c.expect("notify")["text"].(string); strings.Contains(text, "secret") {
		t.Error("details shown to the user")
	}
	c.expect("rows")
	for _, msg := range []object{{"id": "nope"}, {"id": "log", "offset": -1}, {"id": "log", "offset": 1.5}, {"id": "log", "count": "5"}} {
		msg["type"] = "rows_request"
		c.send(msg)
		c.expect("error")
	}
	a.RefreshRows("log")
	if c.expect("rows")["reset"] != true {
		t.Error("refresh")
	}
}

func TestStaticFiles(t *testing.T) {
	a, _ := start(t, nil)
	resp, body := get(t, a, "/")
	if resp.StatusCode != 200 || !strings.Contains(body, "uikit.js") || resp.Header.Get("X-Content-Type-Options") != "nosniff" {
		t.Error("start page")
	}
	if got := resp.Header.Get("Content-Security-Policy"); got != "frame-ancestors 'self'" {
		t.Errorf("frames: %q", got)
	}
	etag := resp.Header.Get("ETag")
	again, rest := get(t, a, "/", "If-None-Match", `"other", W/`+etag)
	if etag == "" || again.StatusCode != 304 || rest != "" || again.Header.Get("Content-Security-Policy") == "" {
		t.Errorf("unchanged page: %q, %d, %d bytes", etag, again.StatusCode, len(rest))
	}
	if other, _ := get(t, a, "/", "If-None-Match", `"other"`); other.StatusCode != 200 {
		t.Errorf("changed page: %d", other.StatusCode)
	}
	rec := httptest.NewRecorder()
	rec.Header().Set("Content-Security-Policy", "own")
	a.Handler().ServeHTTP(rec, httptest.NewRequest("GET", "/", nil))
	if got := rec.Header().Get("Content-Security-Policy"); got != "own" {
		t.Errorf("policy of the own server: %q", got)
	}
	if resp, _ := get(t, a, "/uikit.js"); !strings.HasPrefix(resp.Header.Get("Content-Type"), "text/javascript") {
		t.Error("type of scripts")
	}
	for _, p := range []string{"/../go.mod", "/../schema/template.schema.json", "/nope.js", "/vendor", "/vendor/", "//index.html"} {
		if resp, _ := get(t, a, p); resp.StatusCode != 404 {
			t.Errorf("%s: %d", p, resp.StatusCode)
		}
	}
	if resp, _ := get(t, a, "/", "Origin", "http://evil.example"); resp.StatusCode != 403 {
		t.Error("foreign origin")
	}
	if resp, _ := get(t, a, "/ws"); resp.StatusCode != 400 {
		t.Error("/ws without upgrade")
	}
}

func png(width, height uint32) *fstest.MapFile {
	data := []byte("\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
	data = binary.BigEndian.AppendUint32(data, width)
	return &fstest.MapFile{Data: binary.BigEndian.AppendUint32(data, height)}
}

func TestIcon(t *testing.T) {
	fsys := files()
	fsys["ui/main.ui.json"].Data = []byte(strings.Replace(testTemplate, `"title": "t"`, `"title": "@title"`, 1))
	fsys["ui/i18n/de.json"].Data = []byte(`{"title": "Dateien – {form.name}"}`)
	fsys["ok.png"], fsys["small.png"], fsys["wide.png"] = png(512, 512), png(256, 256), png(1024, 512)
	fsys["no.png"] = &fstest.MapFile{Data: []byte("GIF89a")}
	for _, bad := range []string{"small.png", "wide.png", "no.png", "missing.png"} {
		if _, err := New(Options{Template: fsys, Path: "ui/main.ui.json", Icon: bad, Log: slog.New(slog.DiscardHandler)}); err == nil {
			t.Errorf("%s accepted", bad)
		}
	}
	with := func(noToken bool) *App {
		a, _ := start(t, func(o *Options) { o.Template, o.Icon, o.NoToken = fsys, "ok.png", noToken })
		return a
	}
	a := with(false)
	_, page := get(t, a, "/")
	if resp, _ := get(t, a, "/manifest.webmanifest"); resp.StatusCode != 404 || strings.Contains(page, "manifest") ||
		!strings.Contains(page, `rel="icon"`) {
		t.Error("with token: only the tab icon")
	}
	a = with(true)
	if _, page := get(t, a, "/"); !strings.Contains(page, `rel="manifest"`) {
		t.Error("no manifest")
	}
	if resp, body := get(t, a, "/icon.png"); resp.Header.Get("Content-Type") != "image/png" || body != string(fsys["ok.png"].Data) {
		t.Error("icon")
	}
	resp, body := get(t, a, "/manifest.webmanifest", "Accept-Language", "de-DE,de;q=0.9")
	m, _ := parsed(t, body).(object)
	if resp.Header.Get("Content-Type") != "application/manifest+json" || m["name"] != "Dateien" || m["theme_color"] != "#2563eb" ||
		m["icons"].([]any)[0].(object)["sizes"] != "512x512" {
		t.Error(body)
	}
	plain, _ := start(t, func(o *Options) { o.NoToken = true })
	if _, page := get(t, plain, "/"); strings.Contains(page, "icon.png") {
		t.Error("without icon everything stays")
	}
	if resp, _ := get(t, plain, "/manifest.webmanifest"); resp.StatusCode != 404 {
		t.Error("manifest without icon")
	}
}

func TestNotifyDesktop(t *testing.T) {
	a, _ := start(t, nil)
	c := connect(t, a)
	a.NotifyDesktop("info", "done", "show")
	if msg := c.expect("notify"); msg["desktop"] != true || msg["event"] != "show" || msg["text"] != "done" {
		t.Error(msg)
	}
	a.NotifyDesktop("info", "done", "")
	if msg := c.expect("notify"); msg["desktop"] != true || msg["event"] != nil {
		t.Error(msg)
	}
	a.Notify("info", "done")
	if msg := c.expect("notify"); msg["desktop"] != nil {
		t.Error(msg)
	}
}

func TestAllow(t *testing.T) {
	var ok atomic.Bool
	a, _ := start(t, func(o *Options) {
		o.NoToken = true
		o.Allow = func(r *http.Request) bool { return ok.Load() && r.Header.Get("Cookie") == "s=1" }
	})
	if a.Token() != "" {
		t.Error("NoToken")
	}
	if _, status := dial(t, a, "Cookie: s=1\r\n"); status != 403 {
		t.Errorf("not allowed, but %d", status)
	}
	ok.Store(true)
	open := func() *client {
		c, _ := dial(t, a, "Cookie: s=1\r\n")
		c.send(object{"type": "hello", "protocol": 1})
		c.expect("init")
		return c
	}
	out, in := open(), open()
	a.Download("a.txt", []byte("x"))
	link := out.expect("download")["url"].(string)
	in.expect("download")
	ok.Store(false)
	if resp, _ := get(t, a, link, "Cookie", "s=1"); resp.StatusCode != 403 {
		t.Error("download after logout")
	}
	in.send(object{"type": "change", "path": "form.name", "value": "x"}) // renderer to application
	if in.expect("error")["code"] != "logged_out" || in.recv() != nil {
		t.Error("connection lives on")
	}
	if a.Get("form.name") != "nas" {
		t.Error("change after logout")
	}
	a.Set("version", "secret") // application to renderer
	if out.expect("error")["code"] != "logged_out" || out.recv() != nil {
		t.Error("connection lives on")
	}
}

func TestLoadLangMode(t *testing.T) {
	a, _ := start(t, nil)
	c := connect(t, a)
	if a.SetLang("fr") == nil || a.SetMode("blue") == nil {
		t.Error("unknown value accepted")
	}
	a.SetLang("de")
	if m := c.expect("init"); m["lang"] != "de" || m["region"] != nil {
		t.Error("lang")
	}
	if a.SetRegion("de_DE") == nil || a.SetRegion("de-CH") != nil || c.expect("init")["region"] != "de-CH" {
		t.Error("region")
	}
	a.SetRegion("de-CH") // nothing new, nothing sent
	a.SetRegion("")
	if c.expect("init")["region"] != nil {
		t.Error("region of the renderer")
	}
	a.SetMode("dark")
	if c.expect("init")["mode"] != "dark" {
		t.Error("mode")
	}
	if err := a.Load("ui/bad.ui.json"); err == nil || !strings.Contains(err.Error(), "root.children[0]") {
		t.Errorf("bad template: %v", err)
	}
	c.quiet()
	if err := a.Load("ui/other.ui.json"); err != nil {
		t.Fatal(err)
	}
	if c.expect("init")["template"].(object)["root"].(object)["title"] != "other" {
		t.Error("template not swapped")
	}
	c.send(object{"type": "change", "path": "form.name", "value": "x"}) // no longer in the template
	c.expect("error")
}

func TestSlowRendererDoesNotBlock(t *testing.T) {
	a, _ := start(t, nil)
	connect(t, a) // never reads again
	// 30 MB in all: more than queue and socket buffers hold
	big := strings.Repeat("x", 10000)
	done := make(chan bool)
	go func() {
		for range 3 * queueLength {
			a.Set("version", big)
		}
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(20 * time.Second):
		t.Fatal("Set waits for a renderer that does not read")
	}
	for i := 0; i < 500; i++ {
		a.mu.Lock()
		left := len(a.conns)
		a.mu.Unlock()
		if left == 0 {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Error("the slow renderer was not dropped")
}

func TestRunAndClose(t *testing.T) {
	a, err := New(Options{Template: files(), Path: "ui/main.ui.json", NoBrowser: true, NoToken: true, Log: slog.New(slog.DiscardHandler)})
	if err != nil {
		t.Fatal(err)
	}
	a.On("quit", func(Event) { a.Close() })
	ended := make(chan error)
	go func() { ended <- a.Run() }()
	for i := 0; a.URL() == "" && i < 500; i++ {
		time.Sleep(10 * time.Millisecond)
	}
	c := connect(t, a)
	c.send(object{"type": "event", "name": "quit"})
	c.expect("close")
	select {
	case err := <-ended:
		if err != nil {
			t.Error(err)
		}
	case <-time.After(10 * time.Second):
		t.Fatal("Run does not end")
	}
	if _, err := net.Dial("tcp", address(a)); err == nil {
		t.Error("still listening")
	}
}
