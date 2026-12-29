// jqrun runs jq programs with snowplow's own jq (internal/support/jq.Compile: the gojq fork snowplow pins,
// its builtins and module loader) on a given input, for scripts/test-detail-merge-one-entry.py.
//
// Like snowplow-jqcompile it is not built in this repo: the script overlays it into a snowplow checkout as
// go/snowplow/zz_portal_jqrun_main.go (`go build -overlay`), because the jq package is internal.
//
// Protocol: one JSON object per line on stdin, {"program": <jq program>, "input": <value>}; one JSON object per
// line on stdout: {"outputs": [<every value the program yields>]} or {"error": <snowplow's own error text>}.
// With "cpu": true in the request the answer also has "cpu": the processor seconds this process spent on running the program
// (not on reading the input): the time of a busy machine's other work is not in it.
package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"io"
	"os"
	"syscall"

	"github.com/krateo-platformops/snowplow/internal/support/jq"
)

func main() {
	in := bufio.NewReaderSize(os.Stdin, 1<<26)
	out := json.NewEncoder(os.Stdout)
	for {
		line, err := in.ReadBytes('\n')
		if len(bytes.TrimSpace(line)) > 0 {
			_ = out.Encode(run(line))
		}
		if err == io.EOF {
			return
		}
		if err != nil {
			os.Exit(1)
		}
	}
}

func run(line []byte) map[string]any {
	var req struct {
		Program string `json:"program"`
		Input   any    `json:"input"`
		CPU     bool   `json:"cpu"`
	}
	if err := json.Unmarshal(line, &req); err != nil {
		return map[string]any{"error": "bad request: " + err.Error()}
	}
	code, err := jq.Compile(req.Program)
	if err != nil {
		return map[string]any{"error": "compile: " + err.Error()}
	}
	began := cpuSeconds()
	outs := []any{}
	iter := code.Run(req.Input)
	for {
		v, ok := iter.Next()
		if !ok {
			break
		}
		if e, isErr := v.(error); isErr {
			return map[string]any{"error": "run: " + e.Error()}
		}
		outs = append(outs, v)
	}
	if req.CPU {
		return map[string]any{"outputs": outs, "cpu": cpuSeconds() - began}
	}
	return map[string]any{"outputs": outs}
}

func cpuSeconds() float64 {
	var u syscall.Rusage
	if err := syscall.Getrusage(syscall.RUSAGE_SELF, &u); err != nil {
		panic(err)
	}
	return float64(u.Utime.Nano()+u.Stime.Nano()) / 1e9
}
