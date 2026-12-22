// jqcompile compiles jq programs with snowplow's own compiler (internal/support/jq.Compile: the
// fork of gojq snowplow's go.mod pins, its builtin functions and its module loader), for
// scripts/lint-jq-snowplow.py.
//
// It is not built in this repo: the script overlays it into a snowplow checkout as
// go/snowplow/zz_portal_jqcompile_main.go (`go build -overlay`, built by file name), because the jq
// package is internal. The checkout is never written to.
//
// Protocol: one JSON object per line on stdin, {"program": <jq program>}; one JSON object per line
// on stdout, {"ok": true} or {"error": <snowplow's own error text>}.
package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"io"
	"os"

	"github.com/krateo-platformops/snowplow/internal/support/jq"
)

func main() {
	in := bufio.NewReaderSize(os.Stdin, 1<<20)
	out := json.NewEncoder(os.Stdout)
	for {
		line, err := in.ReadBytes('\n')
		if len(bytes.TrimSpace(line)) > 0 {
			_ = out.Encode(compile(line))
		}
		if err == io.EOF {
			return
		}
		if err != nil {
			os.Exit(1)
		}
	}
}

func compile(line []byte) map[string]any {
	var req struct {
		Program string `json:"program"`
	}
	if err := json.Unmarshal(line, &req); err != nil {
		return map[string]any{"error": "bad request: " + err.Error()}
	}
	if _, err := jq.Compile(req.Program); err != nil {
		return map[string]any{"error": err.Error()}
	}
	return map[string]any{"ok": true}
}
