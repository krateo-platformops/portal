#!/usr/bin/env python3
"""
lint-extras-read: every request extra a widget reads is declared in its spec.keyExtras.

WHY. Snowplow drops every request extra a widget does not declare in `keyExtras`, before the widget's templates
or its apiRef RESTAction run (snowplow #1793). A widget whose template reads `.projects` without declaring
`projects` then renders as though the page carried no project scope, with no error. This lint finds those reads
in the rendered charts, before they ship.

WHAT IT READS, per widget (every widget kind, every chart under helm/, rendered with `helm template`):
  * spec.widgetDataTemplate[].expression            input: the widget data source (R)
  * spec.resourcesRefsTemplate[] iterator, template input R; template fields: the iterated element when an
                                                     iterator is given (nothing to read), else R
  * the apiRef RESTAction (looked up by namespace/name among the rendered charts):
      spec.filter                                    input: the dict (R)
      api[].filter                                   input: {extras, <stage>, slice} (P): `.extras.k` is extra k
      api[].path / payload / headers / endpointRef.name / userAccessFilter fields, dependsOn.iterator,
      userAccessFilter.resourcesFrom                 input: the dict (R); of an iterator step, its elements
A `${ ... }` span is a jq program; the iterator and resourcesFrom may also be bare jq.

A key read at the root of the widget data source is a REQUEST EXTRA unless it is: a key the apiRef's result
carries (the literal keys of the RESTAction's spec.filter output, or its stage names, errorKeys and `slice` when
it has no filter), an inline extra the author supplies (spec.apiRef.extras, spec.resourcesRefsTemplateExtras), or
the pagination block `slice`. The viewer-context keys are extras like any other, with their own declaration:
`username` and `groups` need spec.identityContext or keyExtras, `displayName` and `tz` need keyExtras (snowplow
strips them otherwise); an identityContext entry other than username/groups is ineffective and reported. In a RESTAction a root key is a request extra unless it is a stage
name, an errorKey or `slice`.

HOW IT TELLS A REQUEST EXTRA FROM A TEMPLATE-LOCAL READ (scripts/_jqreads.py). It parses the jq program and
tracks what each sub-expression's INPUT is. `.a | .b` reads `a` only (`.b` is a field of a's value); `map(.x)`
reads nothing of the root (it runs on elements); `. as $d | $d.b` reads `b`; `select(.k)`, `if .k`, `.a // .b`,
`{k}`, `"\\(.k)"` read the root because they run on the same input. A closure parameter is analysed where it is
used, a `def` at each call site. A read it cannot attribute to a name (`.[$k]`, `keys`, `to_entries`, `..`) is
printed as DYNAMIC and does not fail the lint; scripts/test-jqreads.py holds the cases and proves them by mutation.

ALLOWED. scripts/fixtures/extras-read.json: {"allowUndeclared": {"<Kind>/<namespace>/<name>": {"<extra>":
"<reason>"}}}. An entry needs a written reason and is refused when it no longer matches a read. An entry for a
RESTAction (`RESTAction/<namespace>/<name>`) allows an extra that ONLY that RESTAction's own programs read, for
every widget that reads it: a shared definition that reads a key some of its RESTActions do not produce.

USAGE: lint-extras-read.py [--list] [--json] [--chart NAME] [--set KEY=VAL[,KEY=VAL]]
  --set renders with those helm values, so a value switch cannot hide a stage or a widget: CI runs the
  default values and then the switches on (observability.reconcileTracing, observability.snowplowSli).
  --list   print every finding grouped by chart and exit 0 (an inventory, no gate)
  --json   with --list: machine-readable
Exit code = findings (without --list).
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--list', '--json'), valued=('--chart', '--set'))
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _jqreads as J  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HELM_DIR = os.environ.get('HELM_DIR', os.path.join(HERE, '..', 'helm'))
FIXTURE = os.path.join(HERE, 'fixtures', 'extras-read.json')
WIDGET_GROUP = 'widgets.templates.krateo.io'
# Resolver-written keys, never request extras: the pagination block `slice` (api/resolve.go; the other reserved
# dict keys are the RESTAction's own stage names and errorKeys). The viewer-context keys are NOT reserved: snowplow
# strips them unless the widget declares them (resolve.go sanitizeUndeclaredViewerContextExtras): `username` and
# `groups` through spec.identityContext or keyExtras, `displayName` and `tz` through keyExtras only
# (GetIdentityContext honours only username and groups, widgets.go).
RESERVED = {'slice'}
IDENTITY_KEYS = ('username', 'groups')
DEFAULT_ERROR_KEY = 'error'  # snowplow restactions/api reserved_extras.go defaultErrorKey


HELM_SET = []  # KEY=VAL pairs from --set


def chart_set(chart_dir):
    """The --set pairs this chart declares (a chart's values.schema.json refuses a key it doesn't have)."""
    try:
        top = set(re.findall(r'^([A-Za-z0-9_-]+):', open(os.path.join(chart_dir, 'values.yaml')).read(), re.M))
    except OSError:
        return []
    keep = [kv for kv in HELM_SET if kv.split('.')[0] in top]
    return ['--set', ','.join(keep)] if keep else []


def render(chart_dir):
    with tempfile.TemporaryDirectory(prefix='lint-extras-read-') as tmp:
        c = os.path.join(tmp, os.path.basename(chart_dir.rstrip('/')))
        shutil.copytree(chart_dir, c)
        p = os.path.join(c, 'Chart.yaml')
        with open(p) as f:
            t = f.read()
        with open(p, 'w') as f:
            f.write(t.replace('CHART_VERSION', '0.0.0-dev'))
        out = subprocess.run(['helm', 'template', 'lint-extras-read', c, '--namespace', 'krateo-system'] + chart_set(chart_dir),
                             capture_output=True, text=True)
        if out.returncode != 0:
            return None, out.stderr.strip().splitlines()[-1] if out.stderr.strip() else 'helm template failed'
        docs = []
        for chunk in out.stdout.split('\n---\n'):
            d = yaml.safe_load(chunk)
            if isinstance(d, dict):
                m = re.search(r'^# Source: (\S+)', chunk, re.M)
                d['__source__'] = os.path.join(chart_dir, *m.group(1).split('/')[1:]) if m else None
                docs.append(d)
        return docs, None


def spans(s):
    """The jq programs of a string: every `${ ... }` span (brace counted like jqutil.MaybeQuery), in order."""
    out, i = [], 0
    while True:
        a = s.find('${', i)
        if a < 0:
            return out
        j, depth = a + 2, 1
        while j < len(s):
            if s[j] == '{':
                depth += 1
            elif s[j] == '}':
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if depth:
            return out
        out.append(s[a + 2:j].strip())
        i = j + 1


def programs(s, bare=False):
    if not isinstance(s, str) or not s.strip():
        return []
    if bare:
        # a bare jq program (a filter, an iterator, resourcesFrom), optionally wrapped as one `${ ... }`; a `${`
        # inside the program is text in a jq string, not a template
        st = s.strip()
        sp = spans(st)
        if st.startswith('${') and len(sp) == 1 and st.endswith('}'):
            return sp
        return [st]
    return spans(s)


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings(v)


class Site:
    def __init__(self, where, kind, src):
        self.where, self.kind, self.src = where, kind, src


def widget_sites(w):
    spec = w.get('spec') or {}
    out = []
    for i, it in enumerate(spec.get('widgetDataTemplate') or []):
        for p in programs((it or {}).get('expression')):
            out.append(Site('widgetDataTemplate[%d] %s' % (i, (it or {}).get('forPath', '')), J.R, p))
    for i, it in enumerate(spec.get('resourcesRefsTemplate') or []):
        it = it or {}
        iterated = bool(programs(it.get('iterator'), bare=True))
        for p in programs(it.get('iterator'), bare=True):
            out.append(Site('resourcesRefsTemplate[%d].iterator' % i, J.R, p))
        tmpl = {k: v for k, v in it.items() if k != 'iterator'}
        for s in strings(tmpl):
            for p in programs(s):
                out.append(Site('resourcesRefsTemplate[%d].template' % i, J.O if iterated else J.R, p))
    return out


def ra_model(ra):
    spec = ra.get('spec') or {}
    api = spec.get('api') or []
    stages = set()
    for a in api:
        stages.add(a.get('name'))
        stages.add(a.get('errorKey') or DEFAULT_ERROR_KEY)
    internal = {x for x in stages if x} | {'slice'}
    # A stage a template renders only under a values switch is absent from the default render, but the filter
    # that reads it is not an extra read: take every `name:` / `errorKey:` the template text declares.
    src = ra.get('__source__')
    if src and os.path.exists(src):
        text = open(src, encoding='utf-8').read()
        internal |= set(re.findall(r'^\s*-?\s*name:\s*([A-Za-z_][A-Za-z0-9_]*)\s*$', text, re.M))
        internal |= set(re.findall(r'^\s*errorKey:\s*([A-Za-z_][A-Za-z0-9_]*)\s*$', text, re.M))
    sites = []
    for p in programs(spec.get('filter'), bare=True):
        sites.append(Site('filter', J.R, p))
    for a in api:
        nm = a.get('name')
        dep = a.get('dependsOn') or {}
        iterated = bool(dep.get('iterator'))
        for p in programs(a.get('filter'), bare=True):
            sites.append(Site('api[%s].filter' % nm, J.P, p))
        for p in programs(dep.get('iterator'), bare=True):
            sites.append(Site('api[%s].dependsOn.iterator' % nm, J.R, p))
        uaf = a.get('userAccessFilter') or {}
        for p in programs(uaf.get('resourcesFrom'), bare=True):
            sites.append(Site('api[%s].userAccessFilter.resourcesFrom' % nm, J.R, p))
        fields = [a.get('path'), a.get('payload'), (a.get('endpointRef') or {}).get('name')]
        fields += list(a.get('headers') or [])
        fields += [uaf.get(k) for k in ('verb', 'group', 'resource', 'namespace', 'name')]
        for s in fields:
            for p in programs(s):
                sites.append(Site('api[%s].request' % nm, J.O if iterated else J.R, p))
    return internal, sites


def result_keys(ra):
    """Keys the apiRef result (the widget data source) carries from the RESTAction, or None if unknown."""
    spec = ra.get('spec') or {}
    f = spec.get('filter')
    internal = {a.get('name') for a in spec.get('api') or []} | {a.get('errorKey') or DEFAULT_ERROR_KEY
                                                                  for a in spec.get('api') or []}
    if not isinstance(f, str) or not f.strip():
        return internal | {'slice'}
    src = programs(f, bare=True)[0]
    try:
        ks = J.result_keys(src)
    except J.JqError:
        return None
    return None if ks is None else ks | {'slice'}


def analyse(docs_by_chart):
    ras = {}
    for ch, docs in docs_by_chart.items():
        for d in docs:
            if d.get('kind') == 'RESTAction' and str(d.get('apiVersion', '')).startswith('templates.krateo.io'):
                m = d.get('metadata') or {}
                ras[(m.get('namespace') or 'krateo-system', m.get('name'))] = d
    ra_cache = {}

    def ra_reads(key):
        if key in ra_cache:
            return ra_cache[key]
        ra = ras[key]
        internal, sites = ra_model(ra)
        names, dyn, errs = {}, [], []
        for s in sites:
            try:
                r = J.reads_of(s.src, s.kind)
            except J.JqError as e:
                errs.append('%s: %s' % (s.where, e))
                continue
            for n in r.names:
                if n not in internal and n not in RESERVED:
                    names.setdefault(n, []).append('RESTAction %s/%s %s' % (key[0], key[1], s.where))
            for d in r.dynamic:
                dyn.append('RESTAction %s/%s %s: %s' % (key[0], key[1], s.where, d))
        ra_cache[key] = (names, dyn, errs)
        return ra_cache[key]

    ra_notes = {}
    findings = []   # one per (widget, extra)
    infos = []      # things it could not decide
    for ch, docs in docs_by_chart.items():
        for w in docs:
            if not str(w.get('apiVersion', '')).startswith(WIDGET_GROUP):
                continue
            m = w.get('metadata') or {}
            ident = '%s/%s/%s' % (w.get('kind'), m.get('namespace') or 'krateo-system', m.get('name'))
            spec = w.get('spec') or {}
            declared = set(spec.get('keyExtras') or [])
            api = spec.get('apiRef') or {}
            inline = set((api.get('extras') or {}).keys()) | set((spec.get('resourcesRefsTemplateExtras') or {}).keys())
            carried = set()
            ra_key = None
            if api.get('name'):
                ra_key = (api.get('namespace') or 'krateo-system', api['name'])
                if '${' in ra_key[1] or '${' in ra_key[0]:
                    infos.append((ch, ident, 'apiRef is templated; the RESTAction is not analysed'))
                    ra_key = None
                elif ra_key not in ras:
                    infos.append((ch, ident, 'apiRef %s/%s is not in any chart; its reads are not analysed'
                                  % ra_key))
                    ra_key = None
            ra_result = None
            if ra_key:
                ra_result = result_keys(ras[ra_key])
                carried = ra_result if ra_result is not None else set()
            reads = {}   # extra -> [where]
            for s in widget_sites(w):
                try:
                    r = J.reads_of(s.src, s.kind)
                except J.JqError as e:
                    infos.append((ch, ident, 'cannot parse %s: %s' % (s.where, e)))
                    continue
                for n in r.names:
                    if n in carried:
                        continue
                    if ra_key and ra_result is None and n not in RESERVED:
                        infos.append((ch, ident, '%s reads `.%s`; the RESTAction %s/%s result keys are unknown, '
                                      'so it may be a result key or an extra' % (s.where, n, ra_key[0], ra_key[1])))
                        continue
                    reads.setdefault(n, []).append(s.where)
                for d in r.dynamic:
                    infos.append((ch, ident, '%s: DYNAMIC read: %s' % (s.where, d)))
            if ra_key:
                names, dyn, errs = ra_reads(ra_key)
                for n, wh in names.items():
                    reads.setdefault(n, []).extend(wh[:1])
                for d in dyn:
                    ra_notes.setdefault(ra_key, [])
                    if d not in ra_notes[ra_key]:
                        ra_notes[ra_key].append(d)
                for e in errs:
                    msg = 'cannot parse %s' % e
                    if msg not in ra_notes.setdefault(ra_key, []):
                        ra_notes[ra_key].append(msg)
            identity = set(spec.get('identityContext') or [])
            for n, wh in sorted(reads.items()):
                if n in RESERVED or n in declared or n in inline:
                    continue
                if n in IDENTITY_KEYS and n in identity:
                    continue
                findings.append({'chart': ch, 'widget': ident, 'extra': n, 'where': sorted(set(wh)),
                                 'declared': sorted(declared)})
            for e in sorted(identity - set(IDENTITY_KEYS)):
                findings.append({'chart': ch, 'widget': ident, 'extra': e,
                                 'where': ['spec.identityContext entry is ineffective: only username and groups '
                                           'are honoured'], 'declared': sorted(declared)})
    for key, notes in sorted(ra_notes.items()):
        for n in notes:
            infos.append(('RESTAction', 'RESTAction/%s/%s' % key, n))
    return findings, infos


def load_allow():
    if not os.path.exists(FIXTURE):
        return {}
    return (json.load(open(FIXTURE)) or {}).get('allowUndeclared') or {}


def main():
    args = sys.argv[1:]
    only = args[args.index('--chart') + 1] if '--chart' in args else None
    if '--set' in args:
        HELM_SET.extend(args[args.index('--set') + 1].split(','))
    docs = {}
    problems = []
    for c in sorted(glob.glob(os.path.join(HELM_DIR, '*/Chart.yaml'))):
        name = os.path.basename(os.path.dirname(c))
        d, err = render(os.path.dirname(c))
        if d is None:
            problems.append('%s: helm template failed: %s' % (name, err))
            continue
        docs[name] = d
    findings, infos = analyse(docs)
    if only:
        findings = [f for f in findings if f['chart'] == only]
        infos = [i for i in infos if i[0] == only]
    allow = load_allow()
    used = set()
    left = []
    for f in findings:
        owner = f['widget']
        reason = (allow.get(owner) or {}).get(f['extra'])
        if reason is None:
            # every place that reads it is the RESTAction's own program: the RESTAction's entry covers it
            ras_ = {re.match(r'RESTAction (\S+?)/(\S+) ', w) for w in f['where']}
            if len(ras_) == 1 and None not in ras_:
                m_ = ras_.pop()
                owner = 'RESTAction/%s/%s' % (m_.group(1), m_.group(2))
                reason = (allow.get(owner) or {}).get(f['extra'])
        if reason is not None:
            used.add((owner, f['extra']))
            if not str(reason).strip():
                problems.append('%s: allowUndeclared %s has no reason' % (owner, f['extra']))
            continue
        left.append(f)
    if not only:
        for w, d in allow.items():
            for e in d:
                if (w, e) not in used:
                    problems.append('allowUndeclared %s %s matches no read (stale)' % (w, e))
    if '--list' in args:
        if '--json' in args:
            print(json.dumps({'findings': findings, 'cannotDecide': [
                {'chart': a, 'widget': b, 'why': c} for a, b, c in infos], 'problems': problems}, indent=1))
            return 0
        bychart = {}
        for f in findings:
            bychart.setdefault(f['chart'], []).append(f)
        for ch in sorted(bychart):
            print('== %s' % ch)
            for f in bychart[ch]:
                print('  %s reads `%s` (keyExtras %s) in %s' % (f['widget'], f['extra'], f['declared'] or '[]',
                                                               '; '.join(f['where'])))
        print('\n%d undeclared reads in %d widgets, %d charts. %d reads it cannot decide.'
              % (len(findings), len({f['widget'] for f in findings}), len(bychart), len(infos)))
        for a, b, c in infos:
            print('  cannot decide [%s] %s: %s' % (a, b, c))
        for p in problems:
            print('  problem:', p)
        return 0
    for f in left:
        print('FAIL %s [%s]: reads request extra `%s` but spec.keyExtras (%s) does not declare it; read in %s'
              % (f['widget'], f['chart'], f['extra'], ', '.join(f['declared']) or 'empty', '; '.join(f['where'])))
    for p in problems:
        print('FAIL', p)
    print('lint-extras-read: %d widgets with undeclared extra reads, %d charts, %d reads it cannot decide'
          % (len({f['widget'] for f in left}), len(docs), len(infos)))
    return len(left) + len(problems)


if __name__ == '__main__':
    import threading
    sys.setrecursionlimit(60000)
    threading.stack_size(512 * 1024 * 1024)
    box = []
    th = threading.Thread(target=lambda: box.append(main()))
    th.start()
    th.join()
    sys.exit(box[0] if box else 1)
