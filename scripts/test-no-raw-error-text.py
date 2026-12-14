#!/usr/bin/env python3
"""
test-no-raw-error-text — a failed read says WHAT failed in a fixed sentence, never the backend's own text.

WHY. A RESTAction that reads with `continueOnError` + `errorKey` gets the failure back under the
key: snowplow stores the list of what each failing call returned, a Status-shaped object or the
transport error's string. A transport error embeds the whole request (`Get "http://clickhouse:8123/
?query=SELECT ..."`), a Status carries the apiserver's sentence. Interpolating that into a card,
a notice or a figure's caption prints a ~900-character query URL, the internal endpoint name and
the SQL into the page (portal audit #29, #50: P16, P17, X3). The user-facing line is a fixed
sentence per failure class, chosen from the error's code, reason or (for a transport error) its
shape, by `portal.readFailureDefs` (`readCause`); no field of the output carries it, the Ask Agentiko prompts
included: the person sees a prompt in the composer before sending it.

WHAT IT DOES. For EVERY RESTAction of the portal and the page charts that names an errorKey, it runs
the chart's own filter with the errorKeys answering as a failed ClickHouse read would (all of them
at once, then each one alone), and walks the output: no string may carry the raw text, a prompt
included. A filter that does not
evaluate on the fixture is counted and named, not skipped silently; the controls prove the walk
catches a leak.

Usage: test-no-raw-error-text.py. JQ=gojq runs the same on snowplow's engine. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import concurrent.futures
import importlib.util
import json
import os
import re
import sys
from urllib.parse import unquote

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

# snowplow's own jq modules (`include "quantity";`), from the snowplow the installer pins.
_sp = importlib.util.spec_from_file_location('spath', os.path.join(HERE, 'snowplow-path.py'))
spath = importlib.util.module_from_spec(_sp)
_sp.loader.exec_module(spath)
tbi.JQ_LIBS.append(spath.jq_modules())

# What a failed ClickHouse read returns: the query URL, the endpoint name, the SQL.
SENTINELS = ('SENTINEL-SQL', 'SENTINEL-HOST', 'SENTINEL-DIAL')
RAW = ('Get "http://SENTINEL-HOST:8123/?query=SELECT+SENTINEL-SQL+FROM+otel_logs+FORMAT+JSON": '
       'dial tcp SENTINEL-DIAL:8123: connect: connection refused')
FAILURES = [
    ('a transport error string', [RAW]),
    ('a Status object', [{'kind': 'Status', 'code': 500, 'reason': 'InternalError', 'message': RAW}]),
]
def leaks(node, path=''):
    """Every path under which a string carries the raw text ."""
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            out += leaks(v, f'{path}.{k}')
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += leaks(v, f'{path}[{i}]')
    elif isinstance(node, str):
        if any(t in node or t in unquote(node) for t in SENTINELS):
            out.append(f'{path}: {node[:90]!r}')
    return out


def error_keys(ra):
    return [s['errorKey'] for s in ra['spec'].get('api', []) if s.get('errorKey')]


def with_snowplow_builtins(program):
    """snowplow gives a filter `sha256`; jq has none. A stand-in that only has to be a function of its
    input (no filter here reads the digest's bytes), placed after any include lines like pin_clock."""
    if 'sha256' not in program:
        return program
    lines = program.split('\n')
    i = 0
    while i < len(lines) and (not lines[i].strip() or re.match(r'\s*(import|include)\s', lines[i])):
        i += 1
    return '\n'.join(lines[:i] + ['def sha256: tostring | explode | add | tostring;'] + lines[i:])


def run(ra, errors):
    return tbi.jq(with_snowplow_builtins(ra['spec']['filter']), dict(errors))


def sweep(chart):
    """(failures, evaluated, unevaluable) over every RESTAction that names an errorKey."""
    jobs = []
    for doc in chart.docs:
        if doc.get('kind') != 'RESTAction' or not doc['spec'].get('filter'):
            continue
        keys = error_keys(doc)
        if not keys:
            continue
        for label, err in FAILURES:
            for scope, chosen in [('all', keys)] + [(k, [k]) for k in keys if len(keys) > 1]:
                jobs.append((doc, doc['metadata']['name'], f'{label}, {scope}', {k: err for k in chosen}))

    def one(job):
        doc, name, label, errors = job
        try:
            return name, label, run(doc, errors), None
        except ValueError:
            return name, label, {}, None  # the filter answered nothing (a form that fails loudly): no text to leak
        except RuntimeError as e:
            return name, label, None, str(e).splitlines()[0][:100]

    found, evaluated, unevaluable = [], 0, []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for name, label, out, why in pool.map(one, jobs):
            if why is not None:
                unevaluable.append(f'{name} [{label}]: {why}')
                continue
            evaluated += 1
            found += [f'{name} [{label}] {p}' for p in leaks(out)]
    return found, evaluated, unevaluable


def helper_defs():
    """The jq of portal.readFailureDefs, as the source template writes it."""
    with open(os.path.join(HERE, '..', 'helm', 'portal', 'templates', '_read-failure.tpl'), encoding='utf-8') as fh:
        text = fh.read()
    return text.split('{{- define "portal.readFailureDefs" -}}\n', 1)[1].rsplit('{{- end }}', 1)[0]


def status(code, reason='', message='x'):
    return {'kind': 'Status', 'code': code, 'reason': reason, 'message': message}


# What each failure says, chosen from the error's code, reason or (a bare transport string) its shape.
CLASSES = [
    ('a 403 Status', [status(403, 'Forbidden')], 'denied', 'access was denied'),
    ('a 401 by reason alone', [status(0, 'Unauthorized')], 'denied', 'access was denied'),
    ('a 504', [status(504)], 'timeout', 'the read timed out'),
    ('a transport timeout string', ['Get "http://x/?query=SELECT": context deadline exceeded'], 'timeout', 'the read timed out'),
    ('a refused connection string', [RAW], 'unreachable', 'the source could not be reached'),
    ('a 503', [status(503, 'ServiceUnavailable')], 'unreachable', 'the source could not be reached'),
    ('a 404 Status', [status(404, 'NotFound')], 'notfound', 'it was not found'),
    ('a 500 Status', [status(500, 'InternalError', 'boom')], 'failed', 'an unexpected error'),
    ('a bare string', ['boom'], 'failed', 'an unexpected error'),
    ('one denied among several', [status(500), status(403)], 'denied', 'access was denied'),
    ('two keys at once', [[status(404, 'NotFound')], [RAW]], 'unreachable', 'the source could not be reached'),
    ('a quoted code', [{'code': '403', 'message': 'x'}], 'denied', 'access was denied'),
]


def check_classes():
    problems = []
    defs = helper_defs()
    for label, value, kind, cause in CLASSES:
        got = tbi.jq(defs + ' [ readCauseKind, readCause, errCause, readCauseSlug ]', value)
        slug = {'denied': 'denied', 'timeout': 'unreachable', 'unreachable': 'unreachable'}.get(kind, 'unexpected')
        if got != [kind, cause, cause, slug]:
            problems.append(f'readCause: {label} says {got}, want {[kind, cause, cause, slug]}')
    for label, value in (('null', None), ('an empty list', []), ('an empty string', ''), ('a list of empty keys', [[], None])):
        got = tbi.jq(defs + ' errCause', value)
        if got != '':
            problems.append(f'errCause: {label} (the read worked) says {got!r}, want ""')
    for label, value, kind, cause in CLASSES:
        if any(t in cause for t in SENTINELS):
            problems.append(f'readCause: {label}: the sentence carries the raw text')
    return problems


def check_the_named_reads(chart):
    """The reads the audit named, each saying its class where the raw text used to sit."""
    problems = []

    def run(name, errors, extra=None):
        return tbi.jq(chart.get('RESTAction', name)['spec']['filter'], {**(extra or {}), **errors})

    def want(label, got, expected):
        if got != expected:
            problems.append(f'{label}: {got!r}, want {expected!r}')

    unreachable = 'the source could not be reached'
    want('obs-components emptyText', run('obs-components', {'deploymentsError': [RAW]})['emptyText'],
         f'The Deployments could not be read ({unreachable}), so nothing on this tab counts them.')
    want('obs-error-log-digest emptyText', run('obs-error-log-digest', {'digestError': [RAW], 'totError': [RAW]})['emptyText'],
         f'The telemetry could not be read ({unreachable}), so nothing on this tab counts errors.')
    want('obs-reconciliation emptyText', run('obs-reconciliation', {'crdsError': [RAW], 'compsError': [RAW]})['emptyText'],
         f'The compositions could not be read ({unreachable}), so nothing on this tab counts them.')
    want('obs-reconcile-by-controller message', run('obs-reconcile-by-controller', {'bykError': [RAW]})['message'],
         f'The reconcile timings could not be read ({unreachable}).')
    want('agents-token-timeseries emptyText', run('agents-token-timeseries', {'seriesError': [status(403, 'Forbidden', RAW)]})['emptyText'],
         'The token usage could not be read (access was denied).')
    # The translated line: the widget maps the kind to a catalog key, so the kind is the class.
    want('obs-components emptyKind', run('obs-components', {'deploymentsError': [RAW]})['emptyKind'], 'failed-unreachable')
    want('obs-components emptyKind, denied', run('obs-components', {'deploymentsError': [status(403, 'Forbidden')]})['emptyKind'], 'failed-denied')
    want('obs-error-log-digest emptyKind', run('obs-error-log-digest', {'digestError': [status(500)], 'totError': [status(500)]})['emptyKind'], 'failed-unexpected')
    want('obs-reconcile-by-controller kinds', [run('obs-reconcile-by-controller', {'bykError': [RAW]})[k] for k in ('titleKind', 'messageKind')], ['unavailable', 'failed-unreachable'])
    want('agents-token-timeseries emptyKind', run('agents-token-timeseries', {'seriesError': [RAW]})['emptyKind'], 'failed-unreachable')
    return problems


def check_keyed_failures_carry_a_literal(chart):
    """A widget whose computed `<field>Key` names a failure sentence (a `failed-...` kind) must carry a
    non-empty English literal beside it: a frontend that does not know the key shows the literal, and a
    blank card is a failure that says nothing."""
    problems = []
    for doc in chart.docs:
        spec = doc.get('spec') or {}
        for t in spec.get('widgetDataTemplate') or []:
            target = t.get('forPath') or ''
            if not target.endswith('Key') or 'failed-' not in (t.get('expression') or ''):
                continue
            field = target[:-3]
            literal = (spec.get('widgetData') or {}).get(field)
            if not isinstance(literal, str) or not literal.strip():
                problems.append(f"{doc['kind']}/{doc['metadata']['name']}: {target} names a failure sentence but the literal `{field}` beside it is empty or missing")
    return problems


def controls():
    problems = []
    if not leaks({'emptyText': f'could not be read ({RAW})'}):
        problems.append('control: a raw error in a visible string was NOT caught')
    return problems


def main():
    problems = controls() + check_classes()
    docs = tbi.render_portal_and_pages()
    # The RESTActions a values switch gates (reconcile tracing, the snowplow SLI panels) render only
    # with it on; a failing read in one of them prints the same.
    have = {(d.get('kind'), d['metadata']['name']) for d in docs}
    gated = tbi.render(os.path.join(HERE, '..', 'helm', 'observability-page'),
                       ['observability.reconcileTracing=true', 'observability.snowplowSli=true'])
    docs += [d for d in gated if (d.get('kind'), d['metadata']['name']) not in have]
    chart = tbi.Chart(docs)
    problems += check_the_named_reads(chart)
    problems += check_keyed_failures_carry_a_literal(chart)
    found, evaluated, unevaluable = sweep(chart)
    print(f'{evaluated} failing-read runs over the RESTActions that name an errorKey; {len(unevaluable)} did not evaluate on the fixture')
    for u in unevaluable:
        print(f'  [not evaluated] {u}')
    if evaluated == 0:
        problems.append('no RESTAction was evaluated: a check that reads nothing must not pass')
    seen = set()
    for f in found:
        key = re.sub(r' \[[^\]]*\] ', ' ', f).split(':')[0]
        if key in seen:
            continue
        seen.add(key)
        problems.append(f'raw error text reaches the page: {f}')
    for p in problems:
        print(f'[FAIL] {p}')
    if not problems:
        print('[PASS] no failed read prints the backend text')
    return len(problems)


if __name__ == '__main__':
    sys.exit(main())
