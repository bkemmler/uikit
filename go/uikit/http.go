package uikit

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"time"

	assets "github.com/bkemmler/uikit"
)

const (
	downloadTTL = 60 * time.Second
	wsGUID      = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
)

type download struct {
	name    string
	data    []byte
	expires time.Time
}

func randomKey() string {
	raw := make([]byte, 32)
	rand.Read(raw) // never fails (crypto/rand)
	return base64.RawURLEncoding.EncodeToString(raw)
}

func sameText(a, b string) bool { return subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1 }

// ---- downloads ----

// Download offers data as a file in every web window.
func (a *App) Download(name string, data []byte) {
	a.mu.Lock()
	defer a.mu.Unlock()
	for c := range a.conns {
		a.offer(c, name, data)
	}
}

// Download offers data as a file in the window the event came from (web only).
func (e Event) Download(name string, data []byte) {
	a := e.conn.app
	a.mu.Lock()
	defer a.mu.Unlock()
	a.offer(e.conn, name, data)
}

// offer needs a.mu. The link works once and for a short time.
func (a *App) offer(c *conn, name string, data []byte) {
	if c.renderer != "web" {
		a.log.Warn("uikit: download is only possible in the web renderer", "name", name)
		return
	}
	now := time.Now()
	for key, d := range a.downloads {
		if now.After(d.expires) {
			delete(a.downloads, key)
		}
	}
	key := randomKey()
	a.downloads[key] = download{name, data, now.Add(downloadTTL)}
	c.send(textFrame(object{"type": "download", "url": "/download/" + key, "name": name}))
}

func (a *App) serveDownload(w http.ResponseWriter, r *http.Request, key string) {
	if a.allow != nil && !a.allow(r) {
		http.Error(w, "forbidden", http.StatusForbidden)
		return
	}
	a.mu.Lock()
	d, ok := a.downloads[key]
	delete(a.downloads, key)
	a.mu.Unlock()
	if !ok || time.Now().After(d.expires) {
		http.NotFound(w, r)
		return
	}
	kind := mime.TypeByExtension(path.Ext(d.name))
	if kind == "" {
		kind = "application/octet-stream"
	}
	plain := strings.Map(func(c rune) rune {
		if c < 32 || c > 126 || c == '"' || c == '\\' {
			return '_'
		}
		return c
	}, d.name)
	h := w.Header()
	h.Set("Content-Type", kind)
	h.Set("Content-Length", strconv.Itoa(len(d.data)))
	h.Set("Cache-Control", "no-store")
	h.Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s"; filename*=UTF-8''%s`, plain,
		strings.ReplaceAll(url.QueryEscape(d.name), "+", "%20")))
	w.Write(d.data)
}

// ---- server ----

// Handler serves the window for the application's own server. It must be mounted at "/": the page
// connects to /ws and loads from /download/. A proxy in front has to keep the Host header.
func (a *App) Handler() http.Handler { return http.HandlerFunc(a.serveHTTP) }

func (a *App) serveHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Referrer-Policy", "no-referrer")
	if w.Header().Get("Content-Security-Policy") == "" { // the application's own server may set a policy
		w.Header().Set("Content-Security-Policy", "frame-ancestors 'self'")
	}
	if origin := r.Header.Get("Origin"); origin != "" {
		if u, err := url.Parse(origin); err != nil || !strings.EqualFold(u.Host, r.Host) {
			a.log.Warn("uikit: request refused, foreign origin", "origin", origin, "host", r.Host)
			http.Error(w, "forbidden", http.StatusForbidden)
			return
		}
	}
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.Header().Set("Allow", "GET, HEAD")
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	if r.URL.Path == "/ws" {
		a.serveWS(w, r)
		return
	}
	if key, ok := strings.CutPrefix(r.URL.Path, "/download/"); ok {
		a.serveDownload(w, r, key)
		return
	}
	a.serveFile(w, r)
}

func (a *App) serveFile(w http.ResponseWriter, r *http.Request) {
	name := strings.TrimPrefix(r.URL.Path, "/")
	if name == "" {
		name = "index.html"
	}
	if !fs.ValidPath(name) {
		http.NotFound(w, r)
		return
	}
	var data []byte
	var err error
	switch {
	case name == "icon.png" && a.icon != nil:
		data = a.icon
	case name == "manifest.webmanifest" && a.icon != nil && a.token == "" && (a.allow == nil || a.allow(r)):
		data = a.manifest(r)
		w.Header().Set("Content-Type", "application/manifest+json")
	default:
		data, err = fs.ReadFile(assets.FS, "web/"+name)
	}
	if err != nil { // missing, or a folder
		http.NotFound(w, r)
		return
	}
	if name == "index.html" {
		data = a.index(data)
	}
	// Windows takes types from the registry, where these two are sometimes wrong
	switch path.Ext(name) {
	case ".js":
		w.Header().Set("Content-Type", "text/javascript; charset=utf-8")
	case ".css":
		w.Header().Set("Content-Type", "text/css; charset=utf-8")
	}
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("ETag", fmt.Sprintf(`"%x"`, sha256.Sum256(data))) // ServeContent answers 304 if it is unchanged
	http.ServeContent(w, r, name, time.Time{}, bytes.NewReader(data))
}

func (a *App) serveWS(w http.ResponseWriter, r *http.Request) {
	if a.allow != nil && !a.allow(r) {
		http.Error(w, "forbidden", http.StatusForbidden)
		return
	}
	key := r.Header.Get("Sec-WebSocket-Key")
	if key == "" || !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
		http.Error(w, "websocket expected", http.StatusBadRequest)
		return
	}
	if a.isClosed() {
		http.Error(w, "closed", http.StatusServiceUnavailable)
		return
	}
	raw, buf, err := http.NewResponseController(w).Hijack()
	if err != nil {
		a.log.Error("uikit: the server does not allow WebSockets", "error", err)
		http.Error(w, "websocket not possible", http.StatusInternalServerError)
		return
	}
	raw.SetDeadline(time.Time{}) // the timeouts of the application's server are not for this connection
	sum := sha1.Sum([]byte(key + wsGUID))
	c := &conn{app: a, client: randomKey(), req: r, net: raw, in: buf.Reader, out: make(chan []byte, queueLength), done: make(chan struct{})}
	if _, err := fmt.Fprintf(raw, "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"+
		"Sec-WebSocket-Accept: %s\r\n\r\n", base64.StdEncoding.EncodeToString(sum[:])); err != nil {
		raw.Close()
		return
	}
	a.serve(c)
}

// Token is what a renderer has to send, empty with NoToken. Open the page as "/#token=" + Token();
// never write it to a log.
func (a *App) Token() string { return a.token }

// URL is where Start listens, without the token; empty before.
func (a *App) URL() string {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.url
}

// Start listens on Options.Host and Port and returns.
func (a *App) Start() error {
	listener, err := net.Listen("tcp", net.JoinHostPort(a.host, strconv.Itoa(a.port)))
	if err != nil {
		return fmt.Errorf("uikit: %w", err)
	}
	server := &http.Server{Handler: a.Handler(), ReadHeaderTimeout: 10 * time.Second}
	a.mu.Lock()
	if a.server != nil {
		a.mu.Unlock()
		listener.Close()
		return errors.New("uikit: already started")
	}
	a.server = server
	a.url = fmt.Sprintf("http://%s/", net.JoinHostPort(a.host, strconv.Itoa(listener.Addr().(*net.TCPAddr).Port)))
	a.mu.Unlock()
	go func() {
		if err := server.Serve(listener); !errors.Is(err, http.ErrServerClosed) {
			a.log.Error("uikit: server stopped", "error", err)
		}
	}()
	return nil
}

// Run starts, opens the browser and waits until Close or Ctrl+C.
func (a *App) Run() error {
	if err := a.Start(); err != nil {
		return err
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	address := a.URL()
	if a.token != "" {
		address += "#token=" + a.token
	}
	// The address goes to the terminal, never to the log: it contains the token.
	show := func() { fmt.Fprintln(os.Stdout, "Open in the browser:", address) }
	if a.noBrowser {
		show()
	} else {
		go func() {
			if openBrowser(address) != nil {
				show()
			}
		}()
	}
	select {
	case <-ctx.Done():
	case <-a.closed:
	}
	a.Close()
	return nil
}

func openBrowser(address string) error {
	cmd := exec.Command("xdg-open", address)
	switch runtime.GOOS {
	case "windows":
		cmd = exec.Command("rundll32", "url.dll,FileProtocolHandler", address)
	case "darwin":
		cmd = exec.Command("open", address)
	}
	cmd.Stdout, cmd.Stderr = io.Discard, io.Discard
	return cmd.Run()
}

// Close tells all windows that the session ended and stops listening. It can be called from a handler.
func (a *App) Close() {
	a.closeOnce.Do(func() {
		a.mu.Lock()
		close(a.closed) // Run wakes up and then waits here, in its own call of Close
		conns := make([]*conn, 0, len(a.conns))
		for c := range a.conns {
			c.send(textFrame(object{"type": "close"}))
			c.send(frame(opClose, nil))
			conns = append(conns, c)
		}
		server := a.server
		a.mu.Unlock()
		late, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		for _, c := range conns {
			select {
			case <-c.done:
			case <-late.Done():
				c.end()
			}
		}
		if server != nil {
			server.Close()
		}
	})
}

func (a *App) isClosed() bool {
	select {
	case <-a.closed:
		return true
	default:
		return false
	}
}
