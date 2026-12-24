#!/usr/bin/env python3
"""
lint-jq-time — an age or a time judgment must not be computed in jq, where snowplow caches it.

WHAT HAPPENED. snowplow caches a RESTAction's result: a lazy L1 TTL of 3600 s, no resync, and a keep-warm
sweep only every 45 min for rank-1 cells (snowplow, 2026-12-01, from its code). A result that read jq's
`now` is therefore frozen at the moment it was resolved. "created 5m ago" kept saying 5m; "last mirrored"
could not go stale, because when mirroring stops the Composition stops changing and nothing re-resolves it.
The portal's frontend writes a time itself, in the viewer's zone and from the viewer's clock, for any ISO
(RFC 3339) time it is handed (frontend ui/src/utils/dateFormat.ts, components/TimeText):
  - `{ago:<ISO>}`, `{age:<ISO>}`, `{moment:<ISO>}`, `{date:<ISO>}` inside the text of an Alert, Paragraph, Tag,
    PageHeader subtitle, Card extra, or a Listy / Collapse text slot;
  - `format: ago | age | moment | date` on a Descriptions item, a Table cell or a Statistic value;
  and, for a VERDICT, the browser decides from the instants jq sends (frontend 1.8.176, utils/timeSwitch):
  - `{until:<ISO>|text}` / `{from:<ISO>|text}` in any text, colour or icon value: the text while now is before the
    time / from the time on (nestable: `{until:E|Ends {ago:E}}{from:E|Ended}`);
  - `{count:today:<ISO>,<ISO>,...}`: how many of the times fall on the viewer's own day;
  - `showFrom` / `showUntil` on an entry of a Card, Flex, Col or Row's `items`: the entry is there from / until then.
So jq passes the time THROUGH, as the ISO string, and never subtracts it from now.

WHAT THIS CHECKS, on every jq program every chart in helm/ renders (a RESTAction's filters, iterators, paths
payloads and headers, every widgetDataTemplate expression, and every `${ ... }` anywhere in a string of a widget's
spec: widgetData, resourcesRefs, resourcesRefsTemplate):
  1. A string literal that says an age: the word `ago` (outside a `{ago:...}` token and not the bare literal
     "ago" that names a `format`), or `just now`. No allowlist: use the browser's tokens.
  2. jq's `now` itself (not `.now`, `$now`, a key, or text in a string). It is allowed only for a document
     named in scripts/jq-now-allowed.txt, with a category and the reason:
        window      a query or series window ending now (a ClickHouse query, a bucket axis, a "since" cut), or a
                    MEMBERSHIP: which rows a list or chip shows. With only API-server stages the answer is STORED and stands
                    still until an object behind it changes (snowplow#1897 is the design that renews it); with a ClickHouse stage it
                    is not stored. There is no "never cached": #1704 was never merged;
        unique      a value made unique per call (a name suffix), never shown as a time;
        stamp       a time WRITTEN to a resource (restartedAt), not read back as an age;
                    (BOTH are written by the browser at the click: `{now}` / `{unix}` in a literal payloadToOverride value,
                    frontend hooks/buildPayload.ts, or a `${ now }` override of a Form, evaluated at the click. A widget's
                    widgetDataTemplate or resourcesRefsTemplate is computed when snowplow resolves the widget and STORED, so
                    a `now` there is the same for every click: refused unless the category is `window`);
        verdict     a threshold judgment whose answer is shown (expired, overdue, under 48 h, today): move it to the
                    browser with the tokens above; an entry here is a decision not made yet.
     An allowlisted document that no longer reads `now` is an error (the entry is stale), so the list only
     shrinks by deleting entries and only grows by writing one down.

Runs its own controls first: a planted "3m ago", a planted `now - $t`, and the shapes that must NOT be
flagged ({ago:} tokens, "ago" as a format, `.now`, `$now`, a key, `now` inside a string).

Uses the `helm` binary. Usage: lint-jq-time.py [--list]. Exit code = findings. LINT_JQ_TIME_REPO=<tree> lints another
tree (scripts/test-lint-jq-time.py plants defects in a copy).
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--list',))
import os
import re
import shutil
import subprocess
import sys
import _chart_values
import tempfile

import yaml

REPO = os.environ.get('LINT_JQ_TIME_REPO') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
ALLOWED_FILE = os.path.join(REPO, 'scripts', 'jq-now-allowed.txt')
CATEGORIES = ('window', 'unique', 'stamp', 'verdict')
EXTRA_VALUES = {'observability-page': ['observability.snowplowSli=true'], 'portal': ['observability.snowplowSli=true']}

IDENT = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')


def scan(program):
    """(string literals, `now` tokens) of one jq program. A string's `\\( ... )` is code and is scanned as code."""
    literals, nows = [], []

    def code(i, depth):
        # Scans code from i; with depth > 0 it returns at the `)` that closes an interpolation.
        n = len(program)
        paren = 0
        while i < n:
            c = program[i]
            if c == '#':
                while i < n and program[i] != '\n':
                    i += 1
            elif c == '"':
                i = string(i + 1)
            elif c == '(':
                paren += 1
                i += 1
            elif c == ')':
                if depth > 0 and paren == 0:
                    return i + 1
                paren -= 1
                i += 1
            elif c == '$' and i + 1 < n and IDENT.match(program, i + 1):
                i = IDENT.match(program, i + 1).end()
            elif c == '.' and i + 1 < n and IDENT.match(program, i + 1):
                i = IDENT.match(program, i + 1).end()
            elif IDENT.match(program, i):
                m = IDENT.match(program, i)
                if m.group(0) == 'now':
                    k = m.end()
                    while k < n and program[k] in ' \t\n':
                        k += 1
                    if not (k < n and program[k] == ':'):   # `now:` is an object key
                        nows.append(i)
                i = m.end()
            else:
                i += 1
        return i

    def string(i):
        buf = []
        n = len(program)
        while i < n:
            c = program[i]
            if c == '\\' and i + 1 < n and program[i + 1] == '(':
                i = code(i + 2, 1)
            elif c == '\\':
                buf.append(program[i + 1] if i + 1 < n else '')
                i += 2
            elif c == '"':
                literals.append(''.join(buf))
                return i + 1
            else:
                buf.append(c)
                i += 1
        literals.append(''.join(buf))
        return i

    code(0, 0)
    return literals, nows


AGO = re.compile(r'\bago\b', re.I)
JUST_NOW = re.compile(r'\bjust now\b', re.I)
# "just now" after a negated ability in the SAME sentence ("couldn't be read just now", "can't ... just now") says when a read failed, not how
# old something is. A sentence boundary (. ! ?) between the two ends the exemption: "couldn't be read. Updated just now" is an age.
NEGATED = re.compile(r"\b(?:couldn['\u2019]t|could not|can['\u2019]t|cannot|can not)\b", re.I)


def just_now_is_age(text):
    for m in JUST_NOW.finditer(text):
        sentence = re.split(r'[.!?]', text[:m.start()])[-1]
        if not NEGATED.search(sentence):
            return True
    return False
# A catalog key is a name, not text a person reads: app.incidents.cards.opened-ago is not a formatted age.
CATALOG_KEY = re.compile(r'^app(\.[a-z0-9][a-z0-9-]*)+$')
TOKEN = re.compile(r'\{(?:ago|age|moment|date|until|from|count):[^}]*(?:\}|$)')


def age_literals(literals):
    bad = []
    for lit in literals:
        if lit == 'ago' or CATALOG_KEY.match(lit):
            continue
        text = TOKEN.sub('', lit)
        if AGO.search(text) or just_now_is_age(text):
            bad.append(lit)
    return bad


def render(chart_dir, extra):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(chart_dir, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        cmd = ['helm', 'template', 'lint', staged, '--namespace', NS] + _chart_values.ci_values_args(staged)
        for kv in extra:
            cmd += ['--set', kv]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f'helm template {chart_dir} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def embedded(s):
    """Every jq program in one string: the brace-balanced `${ ... }` occurrences, wherever they sit in it.

    The evaluators (plumbing jqutil.MaybeQuery in snowplow, the frontend's own template reader) find a `${` ANYWHERE in
    a string and read to its balancing `}`, so `"/api?since=${ now }"` is a program as much as `"${ now }"` is. An
    unbalanced `${` is read to the end of the string: a lint reads more than the evaluator, never less."""
    out, i = [], 0
    while True:
        start = s.find('${', i)
        if start == -1:
            return out
        start += 2
        depth, end = 1, start
        while end < len(s):
            if s[end] == '{':
                depth += 1
            elif s[end] == '}':
                depth -= 1
                if depth == 0:
                    break
            end += 1
        out.append(s[start:end].strip())
        i = end + 1


def walk(v, path, out, skip=()):
    """Every `${ ... }` program in every string under v. `skip` is a set of paths not to enter."""
    if path in skip:
        return
    if isinstance(v, dict):
        for k, x in v.items():
            walk(x, f'{path}.{k}', out, skip)
    elif isinstance(v, list):
        for i, x in enumerate(v):
            walk(x, f'{path}[{i}]', out, skip)
    elif isinstance(v, str):
        for prog in embedded(v):
            out.append((path, prog))


def programs(doc):
    """(where, program) for every jq program in a rendered document.

    A RESTAction: spec.filter; per stage the raw programs (filter, dependsOn.iterator, userAccessFilter resourcesFrom /
    namespaceFrom / nameFrom) and every `${}` in every other string of the stage (path, payload, headers, endpointRef,
    verb, ...). Anything else, a widget: the `expression` of each widgetDataTemplate entry, and every `${}` in every
    string of the rest of spec (widgetData, resourcesRefs, resourcesRefsTemplate: iterator and the template's id,
    apiVersion, name, namespace, resource, ...), so a key a future widget adds is read too."""
    kind = doc.get('kind', '')
    spec = doc.get('spec') or {}
    out = []
    skip = {'spec.widgetDataTemplate'}
    if kind == 'RESTAction':
        skip |= {'spec.api', 'spec.filter'}
        if isinstance(spec.get('filter'), str):
            out.append(('filter', spec['filter']))
        for n, step in enumerate(spec.get('api') or []):
            name = step.get('name', '?')
            raw = {}
            if isinstance(step.get('filter'), str):
                raw['filter'] = step['filter']
            dep = step.get('dependsOn') or {}
            if isinstance(dep.get('iterator'), str):
                raw['iterator'] = dep['iterator']
            uaf = step.get('userAccessFilter') or {}
            for key in ('resourcesFrom', 'namespaceFrom', 'nameFrom'):
                if isinstance(uaf.get(key), str):
                    raw[f'userAccessFilter.{key}'] = uaf[key]
            for key, prog in raw.items():
                out.append((f'{name}.{key}', prog))
            stage = []
            walk(step, '', stage, skip={'.filter', '.dependsOn.iterator', '.userAccessFilter.resourcesFrom',
                                        '.userAccessFilter.namespaceFrom', '.userAccessFilter.nameFrom'})
            out += [(f'{name}{w}', p) for w, p in stage]
    for entry in spec.get('widgetDataTemplate') or []:
        if isinstance(entry, dict) and isinstance(entry.get('expression'), str):
            where = f'widgetDataTemplate[{entry.get("forPath", "?")}]'
            for prog in embedded(entry['expression']) or [entry['expression']]:
                out.append((where, prog))
    rest = []
    walk(spec, 'spec', rest, skip)
    out += rest
    return [(w, p) for w, p in out if isinstance(p, str)]


def where_is_stored(where):
    """Whether a widget program's result is part of the stored widget answer: a widgetDataTemplate entry or a resourcesRefsTemplate string."""
    return where.startswith('widgetDataTemplate[') or where.startswith('spec.resourcesRefsTemplate')


def load_allowed():
    allowed, problems = {}, []
    if not os.path.exists(ALLOWED_FILE):
        return allowed, [f'{os.path.relpath(ALLOWED_FILE, REPO)} is missing']
    for n, line in enumerate(open(ALLOWED_FILE, encoding='utf-8'), 1):
        line = line.rstrip('\n')
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        parts = line.split(None, 2)
        if len(parts) < 3 or parts[1] not in CATEGORIES:
            problems.append(f'jq-now-allowed.txt:{n}: want `Kind/name category reason`, category one of {", ".join(CATEGORIES)}: {line!r}')
            continue
        allowed[parts[0]] = (parts[1], parts[2])
    return allowed, problems


def lint(docs_by_chart, allowed):
    """(findings, the documents that read `now`, as {Kind/name: [charts]})."""
    findings, used = [], {}
    for chart, docs in docs_by_chart.items():
        for doc in docs:
            ident = f'{doc.get("kind", "?")}/{(doc.get("metadata") or {}).get("name", "?")}'
            for where, program in programs(doc):
                literals, nows = scan(program)
                for lit in age_literals(literals):
                    findings.append(f'{chart}: {ident} {where}: a jq-formatted age, {lit[:70]!r}: pass the ISO time through as {{ago:<ISO>}} or format: ago')
                if nows:
                    used.setdefault(ident, set()).add(chart)
                    if doc.get('kind') != 'RESTAction' and where_is_stored(where) and allowed.get(ident, ('?',))[0] != 'window':
                        findings.append(f'{chart}: {ident} {where}: `now` in a widgetDataTemplate / resourcesRefsTemplate is the moment snowplow resolved the widget, '
                                        f'and that answer is stored: two clicks carry the same value. Write it at the click: `{{now}}` (a time) or `{{unix}}` (whole seconds, '
                                        f'for a name) in a literal payloadToOverride value')
    for ident, charts in sorted(used.items()):
        if ident not in allowed:
            findings.append(f'{", ".join(sorted(charts))}: {ident} reads jq `now`: pass the ISO time through (tokens), or list it in scripts/jq-now-allowed.txt with a category and a reason')
    for ident in sorted(allowed):
        if ident not in used:
            findings.append(f'jq-now-allowed.txt: {ident} no longer reads `now`: delete the entry')
    return findings, used


def controls():
    """A planted defect must be caught, and the shapes that must not be flagged must pass."""
    problems = []

    def check(label, program, want_age, want_now):
        lits, nows = scan(program)
        got = (bool(age_literals(lits)), bool(nows))
        if got != (want_age, want_now):
            problems.append(f'control {label}: got (age, now) = {got}, want {(want_age, want_now)}')
    check('a planted "3m ago"', '(.x | tostring) + "m ago"', True, False)
    check('a planted "just now"', 'if . < 60 then "just now" else "x" end', True, False)
    check('a planted now - $t', '(now - $t) | floor', False, True)
    check('now in an interpolation', '"since \\(now | floor)"', False, True)
    check('now after a pipe', '$x | now', False, True)
    check('an {ago:} token', '"Opened {ago:" + $iso + "}"', False, False)
    check('an {age:} token', '"for {age:" + .at + "}"', False, False)
    check('a {count:today:} token', '"{count:today:" + .createdAt + "} new today"', False, False)
    check('an {until:}/{from:} token', '"{until:" + .end + "|ends}{from:" + .end + "|ended}"', False, False)
    check('an {until:} token holding an {ago:} token', '"{until:" + .end + "|Trial ends {ago:" + .end + "}}"', False, False)
    check('a planted age beside a token still fails', '"{count:today:" + .a + "} new, 3m ago"', True, False)
    check('the bare literal "ago" (a format)', '{valueKey: "x", format: "ago"}', False, False)
    check('.now is a field', '.spans[0].now | tonumber', False, False)
    check('$now is a variable', '$now - 5', False, False)
    check('now as a key', '{now: 1, ago: 2}', False, False)
    check('the word now in a string', '"Firing now, of " + $n', False, False)
    check('a comment', '# created 3m ago, now - x\n.a', False, False)
    check('now() in a SQL string', '"SELECT toUnixTimestamp(now()) AS now"', False, False)
    check('"ago" as a word inside a longer sentence', '"reconciled 5 min ago"', True, False)
    return problems


def main():
    listing = '--list' in sys.argv[1:]
    bad = controls()
    if bad:
        print('\n'.join(bad))
        print('FAIL: the lint\'s own controls')
        return len(bad)
    allowed, problems = load_allowed()
    helm = os.path.join(REPO, 'helm')
    docs_by_chart = {}
    for name in sorted(os.listdir(helm)):
        d = os.path.join(helm, name)
        if os.path.isfile(os.path.join(d, 'Chart.yaml')):
            docs_by_chart[name] = render(d, EXTRA_VALUES.get(name, []))
    findings, used = lint(docs_by_chart, allowed)
    findings = problems + findings
    if listing:
        for ident in sorted(used):
            cat, why = allowed.get(ident, ('?', ''))
            print(f'{ident}\t{cat}\t{", ".join(sorted(used[ident]))}')
    for f in findings:
        print(f'FAIL: {f}')
    total = sum(len(programs(d)) for docs in docs_by_chart.values() for d in docs)
    print(f'{"FAIL" if findings else "ok"}: {total} jq programs in {len(docs_by_chart)} charts, {len(used)} document(s) read `now` '
          f'({len(allowed)} allowed), {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
