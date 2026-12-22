// Package assets carries the files every uikit library needs. It sits in the repository root because
// go:embed cannot reach upwards; the library itself is in go/uikit.
package assets

import "embed"

//go:embed web themes schema
var FS embed.FS
