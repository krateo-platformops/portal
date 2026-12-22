#!/usr/bin/env python3
"""The shared composition stages (`crds`, `allCompositions`), the same in the portal, dashboard-page and resources-page charts.

Three small facts were added for the dashboard's first composition: the KIND of each definition (so a composition's plural resource is the one
definition that serves its kind and version, exact within a group and version), the time core-provider first saw a composition Ready
(`st.firstReadyTime`) and the chart version it runs (`st.helmChartVersion`). The stages' other output must not change: every key the
answers had is still there with the value it had, and nothing else is new. Each added value is present only when the composition has it, so a
composition that has neither costs no byte more.

Over the three charts' OWN rendered jq. Usage: test-composition-stages-shared.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
CHARTS = ('portal', 'dashboard-page', 'resources-page')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, 'c')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), d], check=True)
        meta = os.path.join(d, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', d], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr)
        return [x for x in yaml.safe_load_all(proc.stdout) if isinstance(x, dict)]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def stages(docs):
    """(the `crds` filter, the `allCompositions` filter or None): the first RESTAction that has both; a chart that only lists the definitions
    (resources-page includes portal.crdsStage and nothing else of the two) has the first one that has `crds`."""
    only = None
    for d in docs:
        if d.get('kind') == 'RESTAction':
            by = {a['name']: a for a in d['spec'].get('api', [])}
            if 'crds' in by and 'allCompositions' in by:
                return by['crds']['filter'], by['allCompositions']['filter']
            if 'crds' in by and only is None:
                only = (by['crds']['filter'], None)
    if only is None:
        raise AssertionError('no RESTAction carries the definitions stage')
    return only


CRDS_IN = {'crds': {'items': [
    {'status': {'resource': 'webapps', 'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'WebApp'}},
    {'status': {'resource': 'webapps', 'apiVersion': 'composition.krateo.io/v1-0-0', 'kind': 'WebApp'}},   # a second definition of the same kind: one entry
    {'status': {'resource': 'dbs', 'apiVersion': 'composition.krateo.io/v1-1-0'}},                          # no kind yet: empty, never absent
    {'status': {'resource': 'nope'}},                                                                       # no served version: left out as before
    {'status': {}}]}}
CRDS_OUT = [{'plural': 'dbs', 'version': 'v1-1-0', 'kind': ''}, {'plural': 'webapps', 'version': 'v1-0-0', 'kind': 'WebApp'}]

OLD_KEYS = ['av', 'cd', 'cdNs', 'conditions', 'evaluated', 'kind', 'managed', 'name', 'ns', 'placement', 'platform', 'st', 'ts', 'uid', 'unreadable', 'wh', 'whMsg']
OLD_ST = ['healthyChildrenCount', 'installFailures', 'installRecovery', 'managedChildrenCount', 'unrefreshedFields', 'url', 'urlLabel']


def item(**status):
    return {'kind': 'WebApp', 'apiVersion': 'composition.krateo.io/v1-0-0',
            'metadata': {'name': 'web', 'namespace': 'alex', 'uid': 'u1', 'creationTimestamp': '2026-12-22T10:00:00Z',
                         'labels': {'krateo.io/composition-definition-name': 'webapp', 'krateo.io/composition-definition-namespace': 'krateo-system'}},
            'status': {'url': 'https://web.example.com', 'managedChildrenCount': 3, 'healthyChildrenCount': 3, **status}}


for chart in CHARTS:
    crds_f, all_f = stages(render(chart))
    check(f'{chart}: the definitions stage keeps {{plural, version}} and adds the kind, once per kind and version', jq(crds_f, CRDS_IN), CRDS_OUT)
    if all_f is None:
        continue
    base = jq(all_f, {'allCompositions': {'items': [item()]}})[0]
    check(f'{chart}: with neither new fact, the composition answers EXACTLY the keys it always did (not a byte more)', (sorted(base), sorted(base['st'])), (OLD_KEYS, OLD_ST))
    both = jq(all_f, {'allCompositions': {'items': [item(firstReadyTime='2026-12-22T10:02:10Z', helmChartVersion='1.4.0')]}})[0]
    check(f'{chart}: the two added facts are st.firstReadyTime and st.helmChartVersion, nothing else is new',
          (sorted(set(both) - set(OLD_KEYS)), sorted(set(both['st']) - set(OLD_ST)), both['st']['firstReadyTime'], both['st']['helmChartVersion']),
          ([], ['firstReadyTime', 'helmChartVersion'], '2026-12-22T10:02:10Z', '1.4.0'))
    rest = {k: v for k, v in both.items() if k != 'st'}
    check(f'{chart}: every old key has the value it had', ({**rest, **{k: both['st'][k] for k in ()}}, {k: v for k, v in both['st'].items() if k in OLD_ST}),
          ({k: v for k, v in base.items() if k != 'st'}, {k: v for k, v in base['st'].items() if k in OLD_ST}))
    check(f'{chart}: CONTROL, an empty time or version is left out, not written as ""', sorted(jq(all_f, {'allCompositions': {'items': [item(firstReadyTime='', helmChartVersion='')]}})[0]['st']), OLD_ST)
    added = len(json.dumps(both['st'], separators=(',', ':'))) - len(json.dumps(base['st'], separators=(',', ':')))
    print(f'{chart}: the two facts add {added} bytes to a composition that has both, 0 to one that has neither; the kind adds {len(json.dumps(CRDS_OUT[1], separators=(",", ":"))) - len(json.dumps({"plural": "webapps", "version": "v1-0-0"}, separators=(",", ":")))} bytes per definition')

# the three charts carry the same stages (the shared helper is copied byte for byte; scripts/test-copied-helpers.py checks the file, this the answer)
outs = {c: [jq(f, d) for f, d in zip([x for x in stages(render(c)) if x is not None], (CRDS_IN, {'allCompositions': {'items': [item(firstReadyTime='2026-12-22T10:02:10Z', helmChartVersion='1.4.0')]}}))] for c in CHARTS}
# resources-page lists the definitions only, so it answers the first of the two
check('the three charts answer alike (resources-page: the definitions stage)', len({json.dumps(v[0], sort_keys=True) for v in outs.values()}) + len({json.dumps(v[1:], sort_keys=True) for v in outs.values() if len(v) > 1}), 2)

for f in failures:
    print(f'FAIL  {f}')
print(f'{"FAILED" if failures else "ok"}: shared composition stages ({len(failures)} failure(s))')
sys.exit(1 if failures else 0)
