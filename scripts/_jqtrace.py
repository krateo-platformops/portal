#!/usr/bin/env python3
"""_jqtrace — run a test script and record what its jq evaluations of widgetDataTemplate expressions
RESOLVED to. Used by lint-pinned-crds.py; not a test or a lint itself.

    _jqtrace.py <wanted.json> <out.jsonl> <test-script.py> [args…]

<wanted.json> is a JSON list of jq programs (the text inside `${ … }` of a widgetDataTemplate
expression, normalised by normalise()). The test script then runs unchanged, with subprocess.run
wrapped: every jq (or gojq) call whose program equals a wanted one has its stdout appended to
<out.jsonl> as {"program": …, "value": …}. The test's own fixtures and its own jq wrapper decide the
input, so this evaluates the expression exactly as that test already does; it models nothing itself.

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


def install(wanted, out_path):
    real = subprocess.run

    def traced(*popenargs, **kwargs):
        args = popenargs[0] if popenargs else kwargs.get('args')
        program = None
        if isinstance(args, (list, tuple)) and args and os.path.basename(str(args[0])) in ('jq', 'gojq'):
            program = jq_program(args)         # read BEFORE the call: the test deletes its -f file after
        proc = real(*popenargs, **kwargs)
        if program is not None and proc.returncode == 0 and normalise(program) in wanted:
            lines = [ln for ln in (proc.stdout or '').splitlines() if ln.strip()]
            if len(lines) == 1:
                with open(out_path, 'a', encoding='utf-8') as fh:
                    fh.write(json.dumps({'program': normalise(program), 'value': json.loads(lines[0])}) + '\n')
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
