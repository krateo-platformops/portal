#!/usr/bin/env python3
"""
test-jqreads — the jq root-key reader (scripts/_jqreads.py) and the extras-read lint built on it
(scripts/lint-extras-read.py).

Cases: for each jq program and input kind, the exact set of root keys it reads (and the ones it must NOT: a field of
an element, of a piped value, of a key a `+` added). Then the lint's `analyse` on hand-made widgets and
RESTActions. Then MUTATIONS: each of the load-bearing rules is broken in a copy of the source and the cases must
fail, so a rule that stops being enforced cannot pass quietly.

Usage: test-jqreads.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.setrecursionlimit(20000)


def load(path, name, replace=None):
    text = open(path, encoding='utf-8').read()
    if replace:
        for old, new in replace:
            if old not in text:
                raise SystemExit('mutation target not found: %r' % old)
            text = text.replace(old, new, 1)
    mod = types.ModuleType(name)
    mod.__file__ = path
    sys.modules[name] = mod
    sys.path.insert(0, HERE)
    try:
        exec(compile(text, path, 'exec'), mod.__dict__)
    finally:
        sys.path.remove(HERE)
    return mod


JQ_CASES = [
    # (program, input kind, keys read)
    ('.a', 'R', {'a'}),
    ('.a.b.c', 'R', {'a'}),
    ('.a | .b', 'R', {'a'}),
    ('. as $d | $d.b | .c', 'R', {'b'}),
    ('.list | map(.x) | length', 'R', {'list'}),
    ('(.projects // "") as $p | {a: $p, b: .ns}', 'R', {'projects', 'ns'}),
    ('{projects, ns: .ns}', 'R', {'projects', 'ns'}),
    ('"x\\(.name)y"', 'R', {'name'}),
    ('select(.k == "v")', 'R', {'k'}),
    ('.items[] | select(.k)', 'R', {'items'}),
    ('if .a then .b else .c end', 'R', {'a', 'b', 'c'}),
    ('def href($k): "/x?\\($k)=\\(.projects)"; href("a")', 'R', {'projects'}),
    ('def f(g): g | .z; .a | f(.q)', 'R', {'a'}),
    ('def f(g): g | .z; f(.q)', 'R', {'q'}),
    ('.extras.ns', 'P', {'ns'}),
    ('.pods | .extras', 'P', set()),
    ('. as {ns: $n, name: $m} | $n', 'R', {'ns', 'name'}),
    ('$ENV.x | .y', 'R', set()),
    ('has("projects")', 'R', {'projects'}),
    ('.a // .b // "z"', 'R', {'a', 'b'}),
    ('try .a catch .b', 'R', {'a'}),
    ('["a", "b"] | map(. as $k | $x[$k])', 'R', set()),
    ('. as $x | ["a", "b"] | map(. as $k | $x[$k])', 'R', {'a', 'b'}),
    ('. as $in | ("p", "q") as $k | ($in[$k] // "")', 'R', {'p', 'q'}),
    ('. as $in | ["p", "q"][] as $k | ($in[$k] // "")', 'R', {'p', 'q'}),
    ('. as $in | def h($k): ($in[$k] // ""); h("projects") + h("kind")', 'R', {'projects', 'kind'}),
    ('. + {added: 1} | (.added, .cat)', 'R', {'cat'}),
    ('def w: . + {added: 1}; w | (.added, .cat)', 'R', {'cat'}),
    ('.x = 1 | (.x, .y)', 'R', {'y'}),
    ('del(.gone, .gone2) | (.gone, .gone2, .cat)', 'R', {'cat'}),
    ('del(.gone) | (.gone // .cat)', 'R', {'cat'}),
    ('del(.gone) | def f: .gone; f', 'R', set()),
    ('limit(3; .rows[])', 'R', {'rows'}),
    ('include "m"; .a', 'R', {'a'}),
    ('def f: if . > 0 then f else . end; .a | f', 'R', {'a'}),
]
DYNAMIC = [('. as $x | .k as $k | $x[$k]', 'R'), ('keys', 'R'), ('..', 'R'), ('.[]', 'R')]
RESULT_KEYS = [
    ('{a: 1, b: .x}', {'a', 'b'}),
    ('def f: 1; . as $i | {a: 1} | . + {b: 2}', {'a', 'b'}),
    ('{a: 1} | .c = 1', {'a', 'c'}),
    ('if .q then {a: 1} else {b: 2} end', {'a', 'b'}),
    ('{a: 1} as $o | $o + {z: 1}', {'a', 'z'}),
    ('.x', None),
    ('{(.k): 1}', None),
]


def run_jq_cases(J):
    bad = []
    for src, kind, want in JQ_CASES:
        try:
            got = set(J.reads_of(src, getattr(J, kind)).names)
        except Exception as e:  # noqa: BLE001
            bad.append('%s: %s' % (src, e))
            continue
        if got != want:
            bad.append('%s [%s]: reads %s, want %s' % (src, kind, sorted(got), sorted(want)))
    for src, kind in DYNAMIC:
        if not J.reads_of(src, getattr(J, kind)).dynamic:
            bad.append('%s: expected a DYNAMIC read' % src)
    for src, want in RESULT_KEYS:
        got = J.result_keys(src)
        if got != want:
            bad.append('result_keys(%s) = %s, want %s' % (src, got, want))
    return bad


def widget(name, expr, key_extras=None, api=None, kind='Paragraph'):
    spec = {'widgetDataTemplate': [{'forPath': 'text', 'expression': expr}]}
    if key_extras is not None:
        spec['keyExtras'] = key_extras
    if api:
        spec['apiRef'] = api
    return {'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': kind,
            'metadata': {'name': name, 'namespace': 'ns'}, 'spec': spec}


def ra(name, apis, flt):
    return {'apiVersion': 'templates.krateo.io/v1', 'kind': 'RESTAction',
            'metadata': {'name': name, 'namespace': 'ns'}, 'spec': {'api': apis, 'filter': flt}}


def run_lint_cases(L):
    bad = []

    def got(docs):
        f, _ = L.analyse({'c': docs})
        return sorted((x['widget'].split('/')[-1], x['extra']) for x in f)

    cases = [
        ('an undeclared read fails', [widget('w', '${ .projects }')], [('w', 'projects')]),
        ('a declared read passes', [widget('w', '${ .projects }', ['projects'])], []),
        ('a read under a pipe is not a root read', [widget('w', '${ .list | map(.x) }', [], None)],
         [('w', 'list')]),
        ('username needs identityContext or keyExtras', [widget('w', '${ .username }')], [('w', 'username')]),
        ('username declared in identityContext passes', [dict(widget('w', '${ .username }'), spec=dict(
            widget('w', '${ .username }')['spec'], identityContext=['username']))], []),
        ('tz is not covered by identityContext', [dict(widget('w', '${ .tz }'), spec=dict(
            widget('w', '${ .tz }')['spec'], identityContext=['tz']))], [('w', 'tz'), ('w', 'tz')]),
        ('displayName declared in keyExtras passes', [widget('w', '${ .displayName }', ['displayName'])], []),
        ('an object field named displayName is not the viewer extra',
         [widget('w', '${ .spec.displayName // (.items[] | .displayName) }')], [('w', 'spec'), ('w', 'items')][:0] +
         [('w', 'items'), ('w', 'spec')]),
        ('slice is the pagination block', [widget('w', '${ .slice.page }')], []),
        ('inline apiRef extras are the author\'s', [widget('w', '${ .p }', None, {'name': 'r', 'namespace': 'ns',
                                                                                 'extras': {'p': 'x'}}),
                                                  ra('r', [], '{}')], []),
        ('an apiRef result key is not an extra',
         [widget('w', '${ .rows }', [], {'name': 'r', 'namespace': 'ns'}),
          ra('r', [{'name': 'items', 'path': '/x'}], '{rows: .items}')], []),
        ('a read in the RESTAction filter is the widget\'s',
         [widget('w', '${ .rows }', [], {'name': 'r', 'namespace': 'ns'}),
          ra('r', [{'name': 'items', 'path': '/x'}], '. as $in | {rows: ($in.items // [] | map(. + {q: $in.q}))}')],
         [('w', 'q')]),
        ('a stage filter reads extras under .extras',
         [widget('w', '${ .rows }', [], {'name': 'r', 'namespace': 'ns'}),
          ra('r', [{'name': 'items', 'path': '/x', 'filter': '.extras.ns'}], '{rows: .items}')], [('w', 'ns')]),
    ]
    for label, docs, want in cases:
        g = got(docs)
        if g != want:
            bad.append('%s: got %s, want %s' % (label, g, want))
    return bad


def main():
    J = load(os.path.join(HERE, '_jqreads.py'), '_jqreads')
    L = load(os.path.join(HERE, 'lint-extras-read.py'), 'lint_extras_read')
    results = []

    def check(label, problems):
        results.append((label, problems))
        print('[%s] %s' % ('FAIL' if problems else 'PASS', label))
        for p in problems:
            print('        ' + p)

    check('the jq reader reads exactly the root keys of %d programs, flags %d dynamic ones, and gives the result '
          'keys of %d' % (len(JQ_CASES), len(DYNAMIC), len(RESULT_KEYS)), run_jq_cases(J))
    check('the lint finds undeclared reads and spares declared, reserved, inline and result keys',
          run_lint_cases(L))

    jq_path = os.path.join(HERE, '_jqreads.py')
    lint_path = os.path.join(HERE, 'lint-extras-read.py')
    mutations = [
        ('a pipe\'s right side keeps the root as its input', jq_path,
         [("return self.an(n[2], a(n[1]), env, funcs)", "return self.an(n[2], ctx, env, funcs)")], 'jq'),
        ('a map() closure runs on the root, not the elements', jq_path,
         [("for x in args:\n                self.an(x, elem, env, funcs)", "for x in args:\n                self.an(x, ctx, env, funcs)")], 'jq'),
        ('a constant key set is not followed through `[...][] as $k`', jq_path,
         [("return ('S', base[1])", "return O")], 'jq'),
        ('keys added by `+` count as root reads', jq_path,
         [("name not in added(kind)", "True")], 'jq'),
        ('keys removed by del() count as root reads', jq_path,
         [("return ('R+', added(ctx) | top)", "return O")], 'jq'),
        ('a declared extra is still reported', lint_path,
         [("if n in RESERVED or n in declared or n in inline:", "if n in RESERVED or n in inline:")], 'lint'),
        ('a stage name is reported as an extra', lint_path,
         [("if n not in internal and n not in RESERVED:", "if n not in RESERVED:")], 'lint'),
    ]
    for label, path, repl, which in mutations:
        mj = load(jq_path, '_jqreads', repl) if which == 'jq' else J
        sys.modules['_jqreads'] = mj if which == 'jq' else J
        ml = load(lint_path, 'lint_mut', repl) if which == 'lint' else load(lint_path, 'lint_mut')
        problems = run_jq_cases(mj) + run_lint_cases(ml)
        # restore the real reader for the next round
        sys.modules['_jqreads'] = J
        check('mutation killed: ' + label + ' (%d failing)' % len(problems), [] if problems else
              ['the mutation was NOT detected: the rule is not covered'])
    failed = sum(1 for _, p in results if p)
    print('\n%d of %d checks passed' % (len(results) - failed, len(results)))
    return failed


if __name__ == '__main__':
    sys.exit(main())
