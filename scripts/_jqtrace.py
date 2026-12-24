#!/usr/bin/env python3
"""_jqtrace — run a test script and record what its jq evaluations of widgetDataTemplate expressions
RESOLVED to. Used by lint-pinned-crds.py; not a test or a lint itself.

    _jqtrace.py <wanted.json> <out.jsonl> <test-script.py> [args…]

<wanted.json> is a JSON list of jq programs (the text inside `${ … }` of a widgetDataTemplate
expression, normalised by normalise()). The test script then runs unchanged, with subprocess.run
wrapped: every jq (or gojq) call whose program equals a wanted one has its stdout appended to
<out.jsonl> as {"program": …, "value": …, "charts": […]}. A call that prints raw text (-r, -j) is not recorded: its stdout is not JSON. The test's own fixtures and its own jq wrapper
decide the input, so this evaluates the expression exactly as that test already does; it models nothing itself.

`charts` names the charts the script had rendered (`helm template <release> <dir>`, by the `name` in that
dir's Chart.yaml, so a copied chart counts too) when it made the call. Two charts may carry the same
expression text over different data; the caller uses `charts` to tell whose value it is.

A program is matched by equality, never by containment, so a test that wraps an expression in another
filter records nothing for it rather than a value the widget would not carry. The only edit tolerated
is the clock pin test-builder-install.py's pin_clock inserts (`def now: <epoch>;`).
"""
import json
import os
import re
import runpy
import subprocess
import sys

# jq options that take values (how many), so their values are not read as the program.
VALUED_N = {'--arg': 2, '--argjson': 2, '--slurpfile': 2, '--rawfile': 2, '-L': 1, '--indent': 1}
CHART_NAME = re.compile(r'^name:\s*["\']?([a-z0-9-]+)', re.M)
CLOCK_PIN = re.compile(r'^def now: [-0-9.e+]+;\n?', re.M)


def normalise(program):
    return CLOCK_PIN.sub('', program).strip()


def jq_program(args):
    """The program text of a jq command line, or None when it cannot be told (no file, no filter)."""
    i = 1
    while i < len(args):
        a = str(args[i])
        if a in ('-f', '--from-file'):
            try:
                with open(args[i + 1], encoding='utf-8') as fh:
                    return fh.read()
            except (OSError, IndexError):
                return None
        if a.startswith('-'):
            i += 1 + VALUED_N.get(a, 0)
            continue
        return a
    return None


def raw_output(args):
    """True when the jq call prints raw text (-r, -j, --raw-output, --join-output, or a short-option group holding r or j, e.g. -cr):
    its stdout is then not JSON, so it says nothing about the value the expression resolves to."""
    for a in map(str, args[1:]):
        if a in ('--raw-output', '--join-output', '--raw-output0'):
            return True
        if a.startswith('-') and not a.startswith('--') and set(a[1:]) & {'r', 'j'}:
            return True
    return False


def charts_of(args):
    """The names of the charts a `helm template` command line renders ([] for any other command)."""
    words = [str(a) for a in args]
    if not words or os.path.basename(words[0]) != 'helm' or 'template' not in words:
        return []
    names = []
    for w in words[1:]:
        try:
            with open(os.path.join(w, 'Chart.yaml'), encoding='utf-8') as fh:
                m = CHART_NAME.search(fh.read())
        except OSError:
            continue
        if m:
            names.append(m.group(1))
    return names


def install(wanted, out_path):
    real = subprocess.run
    charts = []

    def traced(*popenargs, **kwargs):
        args = popenargs[0] if popenargs else kwargs.get('args')
        program = None
        if isinstance(args, (list, tuple)):    # read BEFORE the call too: the copy may be deleted after
            charts.extend(c for c in charts_of(args) if c not in charts)
        if isinstance(args, (list, tuple)) and args and os.path.basename(str(args[0])) in ('jq', 'gojq'):
            program = jq_program(args)         # read BEFORE the call: the test deletes its -f file after
        proc = real(*popenargs, **kwargs)
        if (program is not None and proc.returncode == 0 and normalise(program) in wanted
                and not raw_output(args)):
            lines = [ln for ln in (proc.stdout or '').splitlines() if ln.strip()]
            if len(lines) == 1:
                with open(out_path, 'a', encoding='utf-8') as fh:
                    fh.write(json.dumps({'program': normalise(program), 'value': json.loads(lines[0]),
                                         'charts': charts}) + '\n')
        return proc

    subprocess.run = traced


def main():
    wanted_path, out_path, script, *rest = sys.argv[1:]
    with open(wanted_path, encoding='utf-8') as fh:
        wanted = set(json.load(fh))
    install(wanted, out_path)
    sys.argv = [script, *rest]
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    try:
        runpy.run_path(script, run_name='__main__')
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    return 0


if __name__ == '__main__':
    sys.exit(main())
