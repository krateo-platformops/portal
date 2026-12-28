#!/usr/bin/env python3
"""A READ THAT NEVER HAPPENED IS NOT AN ANSWER. snowplow stops a RESTAction when a step cannot start (the Secret holding an outside service's address missing
or unreadable, the API server away): the filter then finds neither the step's answer nor its error. A filter that decides "failed" from the error alone draws
that as "none", "0" or "no changes". This runs EVERY RESTAction of every chart that has a step with an `endpointRef`:

  - with every such step unanswered, and again with every such step answering an empty success;
  - the two must differ (the page can tell "not read" from "there is nothing"), or
  - the RESTAction is listed below with what its unread output says instead, or with why it says nothing either way.

A new RESTAction with an outside read is covered without being listed, and fails here until it tells the two apart. Exit code = failed checks."""
import copy
import glob
import importlib.util
import os
import re
import sys

if __name__ == '__main__':
    import _args
    _args.check()

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

# What the steps BEFORE the outside read found, so that the read is one the page really wants (an access answer, the object the read is about, the page's inputs).
PRIOR = {'id': 'x1', 'name': 'x', 'namespace': 'krateo-system', 'traceId': '0' * 32, 'to': '2.0.0', 'resources': 'rolebindings',
         'recRid': 'r1', 'recPhase': 'intent', 'recTime': '2026-12-26T10:00:00Z',
         'namespaces': [{'name': 'orders', 'created': '2026-01-01T00:00:00Z'}], 'allNamespaces': True, 'createNamespaces': ['orders'], 'gatewayAccess': True,
         'compdef': {'spec': {'chart': {'url': 'oci://example/chart', 'version': '1.0.0'}}}}
# An empty success of each outside read whose shape is not ClickHouse's.
EMPTY = {'upgrade-impact': {'impact': {'added': [], 'removed': [], 'changed': []}}}
NO_ROWS = {'data': [], 'meta': [], 'rows': 0}

# Settings (not switches) without which a chart renders no outside read at all.
SETS = {'groups-page': ['service.endpointName=x', 'service.endpointNamespace=krateo-system']}

# Listed: (what the unread output must say, or None) and why the two outputs may be equal here.
SAYS = {
    'alert-formdef': (lambda o: 'schema-missing' in o['stringSchema'], 'the outside read only suggests names while typing; the form says it cannot be shown'),
    'alert-signal': (None, 'the read is planned from the alert object, which this run has not; its own filter fails on an unanswered series'),
    'blueprint-onboard-render': (None, 'the outside read is a render asked only from the review state, not reached by this run'),
    'blueprint-sandbox-values': (lambda o: o['sandboxValues'] is None, 'no values is said as none read; the caller keeps its own'),
    'composition-events': (lambda o: o['state'] == 'unread', 'says unread'),
    'composition-reconcile-perf': (lambda o: o['read'] is False and bool(o['unreadKey']), 'says unread'),
    'blueprint-render': (lambda o: bool(o['error']), 'says an error'),
    'blueprint-render-draft': (lambda o: bool(o['error']), 'says an error'),
    'controller-render-draft': (lambda o: bool(o['error']), 'says an error'),
    'settings-users': (None, 'the outside read is the last sign-in column, whose cell stays empty when not read (never "none")'),
}

# A REAL empty answer must still say "none" or 0: what each of these outputs says when the read worked and found nothing.
NONE_IS_SAID = {
    'alerts-services': lambda o: o['services'] == [] and o['failed'] is False,
    'audit-record': lambda o: o['peopleRead'] is True,
    'upgrade-impact': lambda o: o['error'] == '' and o['summary'].startswith('No manifest changes'),
    'obs-log-stream': lambda o: o['rows'] == [] and o['failed'] is False and o['emptyText'] == '',
    'obs-reconcile-by-composition': lambda o: o['rows'] == [] and o['failed'] is False,
    'obs-reconcile-metrics': lambda o: o['failed'] is False and o['failures'] == 0 and o['successes'] == 0,
    'obs-reconcile-perf': lambda o: o['failed'] is False and o['n'] == 0,
    'obs-resource-usage-series': lambda o: o['failed'] is False and o['series'] == [],
    'obs-resource-usage': lambda o: o['failed'] is False and o['pods'] == 0 and o['rows'] == [],
    'obs-slo-diagnostics': lambda o: {c['state'] for c in o['charts'].values()} == {'noSamples'},
    'obs-slo-series': lambda o: {c['state'] for c in o['charts'].values()} == {'noSamples'},
    'obs-trace-detail': lambda o: o['state'] == 'missing' and o['failed'] is False,
    'obs-trace-facets': lambda o: o['services'] == [] and o['servicesUnread'] is False and o['usersUnread'] is False,
    'obs-traces': lambda o: o['failed'] is False and o['rows'] == [] and o['emptyText'].startswith('No span'),
    'agents-token-timeseries': lambda o: o['failed'] is False and o['buckets'] == 0 and o['emptyKind'].startswith('none-'),
}


def renders(chart, everything=False):
    """The chart as installed by default AND with every switch that is off by default turned on: an outside read behind a switch is one too."""
    values = yaml.safe_load(open(os.path.join(chart, 'values.yaml'), encoding='utf-8')) or {}

    def off(v, path=''):
        for k, x in v.items():
            if isinstance(x, dict):
                yield from off(x, f'{path}{k}.')
            elif x is False:
                yield path + k

    found, docs_on = {}, []
    for sets in ((), [f'{flag}=true' for flag in off(values)] + SETS.get(os.path.basename(chart), [])):
        docs_on = tbi.render(chart, sets)
        for doc in docs_on:
            if doc.get('kind') == 'RESTAction' and any('endpointRef' in s for s in doc['spec'].get('api') or []):
                found[doc['metadata']['name']] = doc
    return docs_on if everything else [found[n] for n in sorted(found)]


def resolve(ra, answered):
    name = ra['metadata']['name']
    data = copy.deepcopy(PRIOR)
    for step in ra['spec']['api']:
        if 'endpointRef' not in step or not answered:
            continue
        it = (step.get('dependsOn') or {}).get('iterator')
        if it:
            items = tbi.jq(it, data, empty_ok=True)
            if items is tbi.NO_OUTPUT or not items:
                continue
        value = copy.deepcopy(EMPTY.get(name, {}).get(step['name'], NO_ROWS))
        if step.get('filter'):
            value = tbi.jq(step['filter'], {step['name']: value})
        data[step['name']] = value
    out = tbi.jq(ra['spec']['filter'], data)
    if isinstance(out, dict):
        out.pop('window', None)     # a clock reading
    return out


def expr(s):
    s = (s or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else s


def page_reads(docs, name, unread, empty):
    """The page draws the difference: a widget of this RESTAction uses a key that tells the two apart, and no Statistic of it shows a number when unread."""
    widgets = [d for d in docs if ((d.get('spec') or {}).get('apiRef') or {}).get('name') == name]
    if not widgets or not isinstance(unread, dict):
        return True, ''
    keys = [k for k in unread if unread.get(k) != empty.get(k)]
    text = ' '.join(t.get('expression', '') for w in widgets for t in w['spec'].get('widgetDataTemplate') or [])
    if not any(re.search(r'\.' + re.escape(k) + r'\b', text) for k in keys):
        return False, f'no widget reads {keys}, so the page draws it as nothing'
    for w in widgets:
        for t in w['spec'].get('widgetDataTemplate') or []:
            if w['kind'] == 'Statistic' and t['forPath'] == 'value':
                value = tbi.jq(expr(t['expression']), copy.deepcopy(unread))
                if value in (0, '0', None, ''):
                    return False, f"the figure {w['metadata']['name']} shows {value!r} for a read that never happened"
    return True, ''


def charts():
    found = set()
    for path in glob.glob(os.path.join(REPO, 'helm', '*', 'templates', '*.yaml')):
        text = open(path, encoding='utf-8').read()
        if 'kind: RESTAction' in text and 'endpointRef:' in text:
            found.add(path.split('/templates/')[0])
    return sorted(found)


def main():
    failures, seen = [], set()
    for chart in charts():
        found = renders(chart)
        if not found:
            failures.append(f'{os.path.basename(chart)}: its templates have an outside read and no render here shows one (add the value to SETS)')
        chart_docs = renders(chart, everything=True)
        for ra in found:
            if not ra['spec'].get('filter'):
                failures.append(f"{ra['metadata']['name']}: an outside read with no filter, so nothing says whether it happened")
                continue
            name = ra['metadata']['name']
            seen.add(name)
            unread, empty = resolve(ra, False), resolve(ra, True)
            says, why = SAYS.get(name, (None, None))
            if why is None:
                ok, what = unread != empty, 'a read that never happened draws exactly what an empty answer draws'
            else:
                ok, what = says is None or says(unread), f'listed as "{why}", and the unread output no longer says so'
            if ok and why is None:
                ok, what = page_reads(chart_docs, name, unread, empty)
            # The snowplow panels are one shape: an empty success is no rows and no failure.
            if ok and name.startswith('sp-') and not (empty['failed'] is False and empty['rows'] == []):
                ok, what = False, 'an empty answer no longer says "nothing"'
            if ok and name in NONE_IS_SAID and not NONE_IS_SAID[name](empty):
                ok, what = False, 'an empty answer no longer says "none" or 0'
            print(f"[{'PASS' if ok else 'FAIL'}] {os.path.basename(chart)} {name}" + (f' ({why})' if why else ''))
            if not ok:
                failures.append(f'{name}: {what}')
    # the comparison of two versions: a read that was not answered is drawn by the paragraph named by a catalogue key; an answered one is not
    page = renders(os.path.join(REPO, 'helm', 'blueprints-page'), everything=True)
    widget = lambda kind, name: next((d for d in page if d.get('kind') == kind and d['metadata']['name'] == name), {'spec': {}})
    ra = widget('RESTAction', 'upgrade-impact')
    said = widget('Paragraph', 'blueprint-impact-unread')['spec'].get('widgetData') or {}
    items = [expr(t['expression']) for t in widget('Card', 'card-blueprint-detail-impact')['spec']['widgetDataTemplate'] if t['forPath'] == 'items'][0]
    unread, empty = resolve(ra, False), resolve(ra, True)
    got = [(o.get('summaryKey'), tbi.jq(items, copy.deepcopy(o))[0]['resourceRefId']) for o in (unread, empty)]
    ok = got == [('app.blueprints.impact.summary-not-compared', 'blueprint-impact-unread'), (None, 'blueprint-impact-summary')] \
        and said.get('textKey') == 'app.blueprints.impact.summary-not-compared' and said.get('text') == "The two versions couldn’t be compared, so this doesn’t say what changes. The update itself is unaffected." and unread.get('summary') == ''
    print(f"[{'PASS' if ok else 'FAIL'}] blueprints-page upgrade-impact: the unread sentence is drawn with its key, an answered one is not")
    if not ok:
        failures.append(f'upgrade-impact: the unread sentence and its key: {got}, {said.get("textKey")}, {said.get("text")!r} against {unread.get("summary")!r}')
    for name in sorted((set(SAYS) | set(NONE_IS_SAID)) - seen):
        failures.append(f'{name}: listed here and no chart renders it with an outside read')
    for f in failures:
        print('FAIL', f)
    print(f'\n{len(seen) - len(failures)} of {len(seen)} RESTActions with an outside read tell "not read" from "nothing"')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
