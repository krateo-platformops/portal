#!/usr/bin/env python3
"""
lint-jq-syntax: every jq program a chart renders must COMPILE.

WHAT HAPPENED. A filter written `... | def inScope($ns): ...; | (($in.q // "") ...)` (a pipe after a definition: after `def f: body;`
the next expression follows with no pipe) did not compile. Both RESTActions it sat in failed at the first resolve, and the two pages they
feed drew nothing. No lint read the program: the tests that run a filter run it on a developer's machine or a runner AFTER the page logic
is believed right, and a chart whose template only renders (helm template, the schema and key lints) passes with a filter that jq refuses.

WHAT THIS CHECKS. The same programs lint-jq-time reads (it owns the extraction: scripts/lint-jq-time.py `programs()`), on every chart in
helm/ rendered as CI renders it: a RESTAction's spec.filter and each stage's filter, dependsOn.iterator, userAccessFilter expressions and
every `${ ... }` in its strings; every widgetDataTemplate `expression`; every `${ ... }` in the rest of a widget's spec (widgetData,
resourcesRefs, resourcesRefsTemplate). Each is compiled, never run, as the body of a definition: `jq -n -L <modules> 'def x: <program>; null'`.
A leading `include "name";` / `import "name" as n;` is hoisted in front of the definition, and `-L` is snowplow's built-in module directory
(the checkout the installer pins, scripts/snowplow-path.py: SNOWPLOW_SRC, else SNOWPLOW_VERSION, else the pin), the modules the cluster
resolves an `include` to. Without that directory a program that includes is a finding: it is never skipped quietly (--no-modules says so and
counts them instead, for a machine with no network; CI never passes it).

WHAT IT DOES NOT CHECK. jq is not gojq (snowplow runs gojq): this catches syntax a program cannot be parsed with, and an undefined `$var` or
function, which is the whole class that blanks a page; a construct only one of the two engines refuses is for the tests that run the filters.
Variables snowplow binds itself are declared to jq (`$ENV`, `$__loc__`, `$__prog_args` are jq's own); any other `$name` that is not bound in
the program is a finding.

A list kind compared with ONE literal "<Kind>List" is a finding (snowplow names a list from the plural, the API server from the kind: see list_name_problem).

Runs its own controls first: a planted pipe after a definition, an undefined function, an unbalanced parenthesis, and shapes that must pass
(a definition then its body, an include with the module path, a comment).

Uses `helm` and `jq`. Usage: lint-jq-syntax.py [--no-modules] [--list-includes]. Exit code = findings.
LINT_JQ_SYNTAX_REPO=<tree> lints another tree (scripts/test-lint-jq-syntax.py plants defects in a copy).
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--no-modules', '--list-includes'))
import concurrent.futures
import importlib.util
import os
import re
import subprocess
import sys

import _jqprog

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('LINT_JQ_SYNTAX_REPO') or os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')

# lint-jq-time reads the tree named by LINT_JQ_TIME_REPO at import: point it at ours.
os.environ['LINT_JQ_TIME_REPO'] = REPO


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


jqtime = _load('lint_jq_time_for_syntax', 'lint-jq-time.py')

DIRECTIVE = re.compile(r'\A((?:\s*(?:#[^\n]*\n)*\s*(?:include|import)\s+"[^"]*"[^;]*;)+)', re.S)

# The frontend, not snowplow, evaluates the `${ ... }` of a widget's row actions (`actions.navigate[].path`, `actions.rest[]...`): it reads a row's
# fields as bare names (`${ name }`), which is no jq program and compiles nowhere. Every other `${ }` is snowplow's jq.
FRONTEND_TEMPLATES = ('spec.widgetData.actions',)

# What snowplow's gojq has and a stock jq does not: declared so the programs that call them compile. (Their behaviour is not run here.)
SNOWPLOW_BUILTINS = 'def sha256: .;\n'


def wrap(program):
    """The program as the body of a definition, its include/import directives hoisted in front. Compiled, never run."""
    m = DIRECTIVE.match(program)
    head, body = (m.group(1), program[m.end():]) if m else ('', program)
    return f'{head}\n{SNOWPLOW_BUILTINS}def __lint: {body}\n;\nif false then __lint else null end'


def uses_modules(program):
    return bool(DIRECTIVE.match(program))


def compile_error(program, modules):
    """'' when jq compiles it, else jq's first message line."""
    # The program goes to jq as a file: the blueprint-detail filter is past the 128 KiB one argument may have (scripts/_jqprog.py).
    cmd = _jqprog.argv(JQ, wrap(program), '-n', *(['-L', modules] if modules else []))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode == 0:
        return ''
    lines = [x for x in proc.stderr.strip().splitlines() if x.strip()]
    return (lines[0] if lines else f'jq exited {proc.returncode}')[:220]


def controls(modules):
    """A planted defect must fail, a correct shape must compile."""
    problems = []

    def expect(label, program, ok, mods=None):
        err = compile_error(program, modules if mods is None else mods)
        if bool(err) == ok:
            problems.append(f'control {label}: {"it must compile" if ok else "it must NOT compile"}, jq said {err or "nothing"!r}')
    expect('a pipe after a definition (the fault that blanked two pages)', 'def inScope($ns): $ns == "a";\n| (.q // "") as $q | $q', False)
    expect('a definition, then its body', 'def inScope($ns): $ns == "a";\n(.q // "") as $q | inScope($q)', True)
    expect('a definition after a pipe, then its body', '. as $in | def f: 1; $in | f', True)
    expect('an undefined function', '.a | nosuchfunction', False)
    expect('an undefined variable', '.a | $nowhere', False)
    expect('an unbalanced parenthesis', '(.a | length', False)
    expect('a trailing pipe', '.a |', False)
    expect('a comment first', '# a note\n.a', True)
    expect('a string with a ${ in it', '"x ${y}"', True)
    for label, program, want in (('one list literal', '.items | map(select(.kind == "WidgetList"))', True),
                                 ('the kind + "List"', '.kind == ($k + "List")', True),
                                 ('both spellings of a list', '[ "PodsList", "PodList" ] | index(.kind)', False),
                                 ('both spellings, lower case', '(.kind | ascii_downcase) == ($p + "list")', False),
                                 ('a discovery list', '.kind == "APIResourceList"', False)):
        if bool(list_name_problem(program)) != want:
            problems.append(f'control list name, {label}: {"must" if want else "must NOT"} be a finding')
    if modules:
        expect('an include with the module path', 'include "quantity";\n.a', True)
        expect('an include of a module that is not there', 'include "no-such-module";\n.a', False)
    return problems


# A LIST is named by the service that answers it: snowplow makes "PodsList" from the PLURAL (listenvelope.KindFor), the API server says "PodList". A
# program that compares a list's kind with ONE literal "<Kind>List" (or builds it with `+ "List"`) matches only one of the two and is blind under the other:
# the provider row of the Marketplace and the sandbox pod of the onboarding page were both always empty that way. Allowed: what discovery serves
# (APIResourceList, APIGroupList), and a program that names the list in two spellings (the plural one and the kind one).
LIST_LITERAL = re.compile(r'"([A-Z][A-Za-z0-9]*List)"')
LIST_CONCAT = re.compile(r'\+\s*"List"')
DISCOVERY_LISTS = ('APIResourceList', 'APIGroupList', 'APIVersions')


def list_name_problem(program):
    """The reason this program reads a list's kind by one spelling only, or ''."""
    names = {n for n in LIST_LITERAL.findall(program) if n not in DISCOVERY_LISTS}
    if LIST_CONCAT.search(program):
        return 'builds a list kind with `+ "List"` (snowplow names a list from the plural: "WidgetsList", not "WidgetList"): compare both names, in lower case'
    if len(names) == 1:
        return f'compares a list kind with the one literal "{next(iter(names))}" (snowplow names a list from the plural: "PodsList", the API server says "PodList"): accept both names'
    return ''


def modules_dir(no_modules):
    if no_modules:
        return ''
    try:
        return _load('snowplow_path_for_syntax', 'snowplow-path.py').jq_modules()
    except SystemExit as exc:
        raise SystemExit(f'lint-jq-syntax: no snowplow jq modules ({exc}); set SNOWPLOW_SRC to a checkout, or pass --no-modules on a machine with no network')


def collect():
    helm = os.path.join(REPO, 'helm')
    out = []
    for name in sorted(os.listdir(helm)):
        d = os.path.join(helm, name)
        if not os.path.isfile(os.path.join(d, 'Chart.yaml')):
            continue
        for doc in jqtime.render(d, jqtime.EXTRA_VALUES.get(name, [])):
            ident = f'{doc.get("kind", "?")}/{(doc.get("metadata") or {}).get("name", "?")}'
            for where, program in jqtime.programs(doc):
                if where.startswith(FRONTEND_TEMPLATES):
                    continue
                out.append((name, ident, where, program))
    return out


def main():
    args = sys.argv[1:]
    no_modules = '--no-modules' in args
    modules = modules_dir(no_modules)
    bad = controls(modules)
    if bad:
        print('\n'.join(bad))
        print("FAIL: the lint's own controls")
        return len(bad)
    programs = collect()
    seen = {}
    for chart, ident, where, program in programs:
        seen.setdefault(program, []).append((chart, ident, where))
    skipped = []
    todo = []
    for program, places in seen.items():
        if no_modules and uses_modules(program):
            skipped.append(places[0])
        else:
            todo.append(program)
    findings = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for program, err in zip(todo, pool.map(lambda p: compile_error(p, modules), todo)):
            if err:
                charts = sorted({c for c, _, _ in seen[program]})
                chart, ident, where = seen[program][0]
                findings.append(f'{", ".join(charts)}: {ident} {where}: does not compile: {err}')
    if '--list-includes' in args:
        for program, places in seen.items():
            if uses_modules(program):
                print('\t'.join(places[0]))
    for program, places in seen.items():
        why = list_name_problem(program)
        if why:
            chart, ident, where = places[0]
            findings.append(f'{", ".join(sorted({c for c, _, _ in places}))}: {ident} {where}: {why}')
    for f in sorted(findings):
        print(f'FAIL: {f}')
    note = f', {len(skipped)} program(s) with an include NOT compiled (--no-modules)' if skipped else ''
    print(f'{"FAIL" if findings else "ok"}: {len(programs)} jq programs ({len(seen)} distinct) in {len({c for c, _, _, _ in programs})} charts, '
          f'{len(findings)} finding(s){note}')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
