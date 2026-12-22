package uikit

import (
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"strings"
)

// normal turns any value into what JSON knows: map[string]any, []any, string, float64, bool, nil.
// It also cuts every link to the caller's own maps and slices.
func normal(v any) (any, error) {
	raw, err := json.Marshal(v)
	if err != nil {
		return nil, err
	}
	var out any
	err = json.Unmarshal(raw, &out)
	return out, err
}

func clone(v any) any {
	switch v := v.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for k, item := range v {
			out[k] = clone(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = clone(item)
		}
		return out
	}
	return v
}

func split(path string) []string {
	if path == "" {
		return nil
	}
	return strings.Split(path, ".")
}

// index reads a list index: digits only (no sign), at most nine of them.
func index(seg string) (int, bool) {
	if len(seg) == 0 || len(seg) > 9 || strings.Trim(seg, "0123456789") != "" {
		return 0, false
	}
	i, err := strconv.Atoi(seg)
	return i, err == nil
}

func getPath(node any, segs []string) (any, bool) {
	for _, seg := range segs {
		switch n := node.(type) {
		case map[string]any:
			v, ok := n[seg]
			if !ok {
				return nil, false
			}
			node = v
		case []any:
			i, ok := index(seg)
			if !ok || i >= len(n) {
				return nil, false
			}
			node = n[i]
		default:
			return nil, false
		}
	}
	return node, true
}

// setPath returns node with value at segs; missing parents become objects.
func setPath(node any, segs []string, value any) (any, error) {
	if len(segs) == 0 {
		return value, nil
	}
	if list, ok := node.([]any); ok {
		i, ok := index(segs[0])
		if !ok || i >= len(list) {
			return nil, fmt.Errorf("no list entry %q", segs[0])
		}
		child, err := setPath(list[i], segs[1:], value)
		if err == nil {
			list[i] = child
		}
		return list, err
	}
	m, ok := node.(map[string]any)
	if !ok {
		m = map[string]any{}
	}
	child, err := setPath(m[segs[0]], segs[1:], value)
	if err == nil {
		m[segs[0]] = child
	}
	return m, err
}

// removePath returns node without the entry at segs; a missing one is no error.
func removePath(node any, segs []string) any {
	switch n := node.(type) {
	case map[string]any:
		if child, ok := n[segs[0]]; !ok {
			return n
		} else if len(segs) == 1 {
			delete(n, segs[0])
		} else {
			n[segs[0]] = removePath(child, segs[1:])
		}
	case []any:
		i, ok := index(segs[0])
		if !ok || i >= len(n) {
			return n
		}
		if len(segs) == 1 {
			return slices.Delete(n, i, i+1)
		}
		n[i] = removePath(n[i], segs[1:])
	}
	return node
}

// writablePaths lists the state paths a renderer may change: bindings in value, selected, open and view,
// except in display-only elements (progress). In a repeat, {.x} becomes "list.*.x".
func writablePaths(node any) []string {
	var out []string
	switch n := node.(type) {
	case []any:
		for _, item := range n {
			out = append(out, writablePaths(item)...)
		}
	case map[string]any:
		if n["type"] == "progress" {
			return nil
		}
		if n["type"] == "repeat" {
			items, _ := n["items"].(string)
			base := strings.TrimSuffix(strings.TrimPrefix(items, "{"), "}")
			if base == "." {
				base = ""
			}
			for _, p := range writablePaths(n["children"]) {
				if p == "." {
					p = base + ".*"
				} else if strings.HasPrefix(p, ".") {
					p = base + ".*" + p
				}
				out = append(out, p)
			}
			return out
		}
		for k, v := range n {
			text, isText := v.(string)
			if isText && (k == "value" || k == "selected" || k == "open" || k == "view") {
				if len(text) > 2 && text[0] == '{' {
					out = append(out, text[1:len(text)-1])
				}
			} else {
				out = append(out, writablePaths(v)...)
			}
		}
	}
	return out
}

// mayWrite: each * in an allowed path stands for the index of an entry that exists in state.
func mayWrite(path string, allowed []string, state any) bool {
	segs := split(path)
	return slices.ContainsFunc(allowed, func(pattern string) bool {
		parts := split(pattern)
		if len(segs) == 0 || len(parts) != len(segs) {
			return false
		}
		for i, part := range parts {
			if part != "*" {
				if part != segs[i] {
					return false
				}
				continue
			}
			at, _ := getPath(state, segs[:i])
			list, isList := at.([]any)
			n, isIndex := index(segs[i])
			if !isList || !isIndex || n >= len(list) {
				return false
			}
		}
		return true
	})
}

// checkTemplate looks only at what would break at once: format version and element types.
// The full check is tools/uikit_check.py, meant for build time.
func checkTemplate(doc map[string]any, types map[string]bool) error {
	if v, _ := doc["uikit"].(float64); v != templateFormat {
		return fmt.Errorf("template format %v is not supported, this library knows %d", doc["uikit"], templateFormat)
	}
	root, ok := doc["root"].(map[string]any)
	if !ok {
		return errors.New(`template has no element "root"`)
	}
	return checkElement(root, "root", types)
}

func checkElement(el map[string]any, at string, types map[string]bool) error {
	if kind, _ := el["type"].(string); !types[kind] {
		return fmt.Errorf("%s: unknown element type %q", at, el["type"])
	}
	children, _ := el["children"].([]any)
	for i, c := range children {
		at := fmt.Sprintf("%s.children[%d]", at, i)
		child, ok := c.(map[string]any)
		if !ok {
			return fmt.Errorf("%s is not an element", at)
		}
		if err := checkElement(child, at, types); err != nil {
			return err
		}
	}
	return nil
}
