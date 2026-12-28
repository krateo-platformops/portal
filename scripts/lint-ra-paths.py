#!/usr/bin/env python3
"""
lint-ra-paths — a RESTAction step must not dial a half-built path when its input is missing.

WHAT HAPPENED. snowplow resolves widgets with NO request extras on its Phase-1 walk (snowplow
internal/handlers/dispatchers/phase1_walk.go: "extras=nil at prewarm"), and a page's RESTAction
reads its route params from those extras. A step path like
    ${ "/apis/…/builderpublishes/review-" + ((.name // "") | ltrimstr("p-")) }
turns "no name" into a valid-looking path and dials it: on the demo cluster (portal 1.8.55, snowplow
1.12.21) one pod made 601 GETs of `…/builderpublishes/review-`, 358 of `/apis/none.krateo.io/v1/none`
and 67 of `/api/v1/namespaces//configmaps/-architecture` in 20 minutes, every one a 404 that
continueOnError hid. Changing the fallback value fixes nothing: the step must not RUN.

THE INPUT GATE. snowplow 1.12.21 has one way to skip a step: a `dependsOn.iterator` that yields an
empty array. createRequestOptions builds one request per iterator element and none for an empty
array or a non-array (resolvers/restactions/api/setup.go:43-62; a null upstream is logged at DEBUG,
setup.go:51), and the stage loop skips a stage with no requests (resolve.go:467-472, :1482-1485),
leaving its key absent from the dict. The path, payload and headers are evaluated against the
ELEMENT, not the dict (setup.go:44, :69-81). So a gated step reads:

    - name: claim
      dependsOn:
        name: bp            # the step whose output it reads; "" when it reads only the extras
        iterator: '[ { apiVersion: (.bp.status.apiVersion // ""), … } | select(.apiVersion != "" …) ]'
      path: ${ "/apis/" + .apiVersion + "/…" }

The `//` defaults live in the iterator, where an absent input becomes an empty array; the path only
concatenates fields the iterator guarantees. `dependsOn.name: ""` is a step with no upstream step:
topologicalSort skips an empty name (resolvers/restactions/api/sort.go:21), and the CRD only
requires the key. A step that also needs a prior step's data names that step, which also orders it
(a step with no dependsOn runs in map order against its siblings, sort.go:28).

WHAT THIS CHECKS, on every RESTAction every chart in helm/ renders (portal also with its optional
snowplow SLI page on):
  1. `//` inside a `${ … }` path expression is an error, unless ALLOWED below with its reason.
  2. Each step is evaluated the way snowplow would with NO extras and no upstream output (Phase-1):
     iterator (a non-array or a jq error is zero requests), then the path per element, or once
     against the dict. Any path it would dial is an error if it has an empty segment, a trailing
     slash, a segment that starts or ends with `-` or `.`, a `null` segment, or is a jq error
     string (snowplow dials evalJQ's error text as the path, setup.go:100-102).

  3. THE CALLER'S OWN IDENTITY. snowplow injects the JWT's `username` and `groups` into a RESTAction's input
     for a widget that declares `identityContext` (and strips a client-sent one), so a step may build a
     path from `.username`: the dashboard's per-person layout ConfigMap is
     `…/configmaps/dashboard-\\(.username | sha256 | .[0:16])`. There the missing input is the PREWARM's
     (no identity at all), which rule 2 already covers with no extras. What rule 2 cannot see is the path
     with an identity PRESENT, which is what every real call dials: so every step is also evaluated with an
     injected identity (IDENTITY below) and that path must be well-formed too.
     `sha256` is a snowplow jq builtin (snowplow#1664) that the jq binary lacks; SNOWPLOW_BUILTINS gives
     it, as a shim that, like the builtin, refuses anything but a string (an ungated path over a missing
     username then fails rule 2 instead of hashing the word "null", and the self-test below plants that).

Uses the `jq` binary. Usage: lint-ra-paths.py. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import _chart_values
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
JQ = os.environ.get('JQ', 'jq')

# Charts rendered with extra values, so every RESTAction template is linted.
EXTRA_VALUES = {'observability-page': ['observability.snowplowSli=true'],
                'portal': ['observability.snowplowSli=true']}

# `//` in a path that is safe: the default is a real, complete value and the call is useful without
# the input. (RESTAction glob, step) -> reason.
ALLOWED = {
    ('sp-*', 'q'): 'ClickHouse query window: `.range` defaults to the page\'s own 24h; a query '
                   'parameter, never a path segment',
    ('obs-*', '*'): 'ClickHouse query window and optional filters (`.range`, `.limit`, '
                    '`.serviceName`), each defaulted to the page\'s own default and omitted from '
                    'the SQL when empty; a query parameter, never a path segment',
    ('agents-token-*', '*'): 'ClickHouse query window: `.range` defaults to the page\'s own 24h',
    ('alert-detail', 'incidents'): 'a LIST of the namespace\'s Incidents; the release namespace is '
                                   'the page\'s own default. An iterator gate would opt the stage '
                                   'into snowplow\'s cluster-list collapse (resolvers/restactions/'
                                   'api/cluster_list.go:195) and change how it is served',
    ('incident-detail', 'incidents'): 'a LIST of the namespace\'s Incidents (same collapse reason as '
                                      'alert-detail/incidents)',
    ('incident-detail', 'incidentApplies'): 'a LIST of the namespace\'s IncidentApplies (same collapse '
                                            'reason as alert-detail/incidents)',
    ('agent-detail', 'deployments'): 'a LIST of the namespace\'s Deployments; the release namespace '
                                     'is the page\'s own default (same collapse reason as '
                                     'alert-detail/incidents)',
}


def render(chart_dir, extra):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(chart_dir, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(
            text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        cmd = ['helm', 'template', 'lint', staged, '--namespace', NS] + _chart_values.ci_values_args(staged)
        for kv in extra:
            cmd += ['--set', kv]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f'helm template {chart_dir} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


# The identity snowplow injects for a widget that declares `identityContext: [username, groups]`.
IDENTITY = {'username': 'lint-user', 'groups': ['lint-group']}

# jq builtins snowplow has and the jq binary has not, as defs put in front of a program that names them.
# Each refuses what the builtin refuses, so a path built from an absent value still fails here.
SNOWPLOW_BUILTINS = {
    'sha256': 'def sha256: if type == "string" then "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef" '
              'else error("sha256: not a string") end; ',
}


def with_builtins(program):
    return ''.join(d for name, d in SNOWPLOW_BUILTINS.items() if re.search(rf'\b{name}\b', program)) + program


def jq(program, data):
    """snowplow-shaped evaluation: one value, or ('error', message)."""
    proc = subprocess.run(_jqprog.argv(JQ, with_builtins(program)), input=json.dumps(data), capture_output=True,
                          text=True, check=False)
    if proc.returncode != 0:
        return ('error', proc.stderr.strip())
    outs = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return outs[0] if len(outs) == 1 else ('error', f'{len(outs)} values')


def query(path):
    """The jq inside a `${ … }` path, or None for a literal path."""
    s = (path or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


def allowed(ra, step):
    for (ra_glob, step_glob), reason in ALLOWED.items():
        if fnmatch.fnmatch(ra, ra_glob) and fnmatch.fnmatch(step, step_glob):
            return reason
    return None


def order(steps):
    """snowplow's topologicalSort (sort.go): dependents after the step they name."""
    names = {s['name'] for s in steps}
    done, out = set(), []
    while len(out) < len(steps):
        progressed = False
        for s in steps:
            dep = (s.get('dependsOn') or {}).get('name') or ''
            if s['name'] not in done and (dep == '' or dep in done or dep not in names):
                done.add(s['name'])
                out.append(s)
                progressed = True
        if not progressed:
            raise SystemExit('cyclic dependsOn')
    return out


def dialled(step, data):
    """The paths snowplow would request for this step over `data`."""
    if step.get('access') is not None:
        # An `access` stage (snowplow#1730) asks the RBAC check for the caller and dials nothing: it has no path.
        return []
    expr = query(step.get('path'))
    it = (step.get('dependsOn') or {}).get('iterator')
    if it:
        items = jq(it, data)
        if not isinstance(items, list):
            return []
    else:
        items = [data]
    if expr is None:
        return [step.get('path', '')] * len(items)
    out = []
    for item in items:
        got = jq(expr, item)
        out.append(got[1] if isinstance(got, tuple) else got)
    return out


def malformed(path):
    if not isinstance(path, str):
        return f'not a string: {path!r}'
    base = path.split('?', 1)[0]
    if base == '/':
        return None
    if not base.startswith('/'):
        return 'does not start with / (a jq error string?)'
    if '//' in base:
        return 'empty segment'
    if base.endswith('/'):
        return 'trailing slash'
    for seg in base.strip('/').split('/'):
        if seg == 'null':
            return 'null segment'
        if seg[:1] in '-.' or seg[-1:] in '-.':
            return f'segment {seg!r} starts or ends with - or .'
    return None


def stream_iterator(program):
    """True when an iterator yields a stream (`.items[]`) rather than one array.

    snowplow's IterateValues takes exactly one array: a stream fails the stage with a good upstream,
    and only when there is something to iterate, so an empty fixture never shows it. A `[]` outside
    every bracket, attached to what it iterates, is what makes a stream. Strings and comments are removed
    first."""
    text = re.sub(r'"(?:\\.|[^"\\])*"', '""', re.sub(r'(?m)#.*$', '', program or ''))
    text = re.sub(r'(?s)\bdef\s.*?;\s*(?=(?:def\s|[^;]*$))', '', text) if text.lstrip().startswith('def ') else text
    depth = 0
    for i, ch in enumerate(text):
        # Postfix only: `.a[]` iterates, while `then []` is an empty array.
        if depth == 0 and text.startswith('[]', i) and i and re.match(r'[\w.)\]?]', text[i - 1]):
            return True
        depth += ch in '([{'
        depth -= ch in ')]}'
    return False


STREAMS = ['.a[]', '.a[]?', '.a[] | select(.b)', '(if .a then [{}] else [] end)[]', '. as $x | $x.a[] | .b']
ARRAYS = ['[ .a[]? ]', '(if .a then [{}] else [] end)', '[ .a[] | select(.b) ]', '.a | map(.b)', '. as $x | [ $x.a[] ]',
          '# .a[] is what this was\n[ .a[] ]', '[ "x[]" ]', 'if .a then [] else [ .b[] ] end']


# A per-person path, ungated and gated (the dashboard layout's shape). `dialled` over no extras and over
# IDENTITY must say: the ungated one is a finding with no extras, the gated one is clean on both.
PERSON_PATH = '${ "/api/v1/namespaces/layouts/configmaps/dashboard-\\(.username | sha256 | .[0:16])" }'
PERSON_STEPS = {
    'ungated': {'name': 's', 'path': PERSON_PATH},
    'gated': {'name': 's', 'path': PERSON_PATH,
              'dependsOn': {'name': '', 'iterator': '[ select((.username // "") != "") | { username: .username } ]'}},
    'half-gated': {'name': 's', 'path': PERSON_PATH,
                   'dependsOn': {'name': '', 'iterator': '[ { username: .username } ]'}},
    'short-hash': {'name': 's', 'path': '${ "/api/v1/namespaces/layouts/configmaps/dashboard-" + (.username | ascii_downcase | .[0:0]) }',
                   'dependsOn': {'name': '', 'iterator': '[ select((.username // "") != "") | { username: .username } ]'}},
}


def person_path_selftest():
    """(case, bad-with-no-extras, bad-with-identity), each as the lint would report it."""
    got = {}
    for case, step in PERSON_STEPS.items():
        got[case] = (any(malformed(p) for p in dialled(step, {})), any(malformed(p) for p in dialled(step, IDENTITY)))
    return got


PERSON_WANT = {'ungated': (True, False), 'gated': (False, False), 'half-gated': (True, False), 'short-hash': (False, True)}


def main():
    findings = 0
    wrong = [p for p in STREAMS if not stream_iterator(p)] + [p for p in ARRAYS if stream_iterator(p)]
    if wrong:
        print(f'  FAIL stream_iterator self-test: {wrong}')
        findings += 1
    person = person_path_selftest()
    if person != PERSON_WANT:
        print(f'  FAIL identity self-test: {person} != {PERSON_WANT}')
        findings += 1
    charts = sorted(d for d in os.listdir(os.path.join(REPO, 'helm'))
                    if os.path.isfile(os.path.join(REPO, 'helm', d, 'Chart.yaml')))
    for chart in charts:
        docs = render(os.path.join(REPO, 'helm', chart), EXTRA_VALUES.get(chart, []))
        ras = [d for d in docs if d.get('kind') == 'RESTAction']
        print(f'{chart}: {len(ras)} RESTActions')
        for ra in ras:
            name = ra['metadata']['name']
            steps = ra['spec'].get('api') or []
            for step in steps:
                iterator = (step.get('dependsOn') or {}).get('iterator')
                if stream_iterator(iterator):
                    findings += 1
                    print(f'  FAIL {name}/{step["name"]}: the iterator yields a stream; snowplow takes one array, '
                          f'so wrap it in [ ... ]')
                expr = query(step.get('path'))
                if expr is not None and '//' in expr and not allowed(name, step['name']):
                    findings += 1
                    print(f'  FAIL {name}/{step["name"]}: `//` in the path expression — gate the step '
                          f'on its input instead (see this script\'s docstring)')
                if expr is not None and re.fullmatch(r'\s*\.[A-Za-z_][A-Za-z0-9_.]*\s*', expr):
                    findings += 1
                    print(f'  FAIL {name}/{step["name"]}: the whole path is one value ({expr.strip()}); snowplow takes a value for ONE '
                          f'segment and refuses it when it holds a `/` (#1123): write the path\'s fixed parts as text')
            for step in order(steps):
                if step.get('access') is not None:
                    continue  # an `access` stage (snowplow#1730) has no path: it asks RBAC, it dials nothing
                for path in dialled(step, {}):
                    why = malformed(path)
                    if why:
                        findings += 1
                        print(f'  FAIL {name}/{step["name"]}: with no extras it dials {path!r} ({why})')
                for path in dialled(step, IDENTITY):
                    why = malformed(path)
                    if why:
                        findings += 1
                        print(f'  FAIL {name}/{step["name"]}: with the caller\'s identity injected it dials {path!r} ({why})')
    print('lint-ra-paths:', 'OK' if findings == 0 else f'{findings} finding(s)')
    return findings


if __name__ == '__main__':
    sys.exit(min(main(), 125))
