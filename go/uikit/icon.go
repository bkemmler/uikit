package uikit

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io/fs"
	"net/http"
	"regexp"
	"strings"
)

var placeholder = regexp.MustCompile(`\{[^{}]*\}`)

// readIcon refuses what browsers would not install.
func readIcon(files fs.FS, name string) ([]byte, uint32, error) {
	data, err := fs.ReadFile(files, name)
	if err != nil {
		return nil, 0, fmt.Errorf("uikit: icon: %w", err)
	}
	if len(data) < 24 || string(data[:8]) != "\x89PNG\r\n\x1a\n" || string(data[12:16]) != "IHDR" {
		return nil, 0, fmt.Errorf("uikit: icon %s: not a PNG file", name)
	}
	width, height := binary.BigEndian.Uint32(data[16:]), binary.BigEndian.Uint32(data[20:])
	if width != height || width < 512 {
		return nil, 0, fmt.Errorf("uikit: icon %s: must be square and at least 512 x 512, not %d x %d", name, width, height)
	}
	return data, width, nil
}

// index puts the icon into index.html. Never a manifest next to an access token: the installed
// application would start without it.
func (a *App) index(page []byte) []byte {
	if a.icon == nil {
		return page
	}
	links := `  <link rel="icon" type="image/png" href="icon.png">` + "\n"
	if a.token == "" {
		links += `  <link rel="apple-touch-icon" href="icon.png">` + "\n" +
			`  <link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials">` + "\n"
	}
	return bytes.Replace(page, []byte("</head>"), []byte(links+"</head>"), 1)
}

func (a *App) manifest(r *http.Request) []byte {
	a.mu.Lock()
	defer a.mu.Unlock()
	root, _ := a.doc["root"].(object)
	title, _ := root["title"].(string)
	if key, ok := strings.CutPrefix(title, "@"); ok {
		title = key
		wanted, _, _ := strings.Cut(r.Header.Get("Accept-Language"), "-")
		wanted, _, _ = strings.Cut(wanted, ",")
		texts, _ := a.langs[a.langFor(strings.ToLower(wanted))].(object)
		if text, ok := texts[key].(string); ok {
			title = text
		}
	}
	name := strings.Trim(placeholder.ReplaceAllString(title, ""), " -–—|:")
	if name == "" {
		name = "uikit"
	}
	theme, _ := a.themeDoc.(object)
	palette := "light"
	if a.mode == "dark" {
		palette = "dark"
	}
	colors, _ := theme[palette].(object)
	raw, _ := json.Marshal(object{ // only strings, cannot fail
		"name": name, "start_url": "/", "scope": "/", "display": "standalone",
		"background_color": colors["background"], "theme_color": colors["primary"],
		"icons": []object{{"src": "icon.png", "sizes": fmt.Sprintf("%dx%d", a.iconSize, a.iconSize), "type": "image/png"}},
	})
	return raw
}
