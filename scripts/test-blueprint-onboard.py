#!/usr/bin/env python3
"""/blueprints/onboard, step 1 (Register), over the chart's OWN jq. Admin-only; resolves a chart's digest through the render service.

WHAT IT PINS, because each is a way the page could mislead or register something it should not:
  - The blueprint is named after the chart URL's last segment (tag stripped) and must be a lowercase DNS-style name.
  - The PIN's digest comes ONLY from the render service's answer, never from what was typed. No digest, no pin: the chart is not registered.
  - A chart that cannot be resolved is data: it stays in step 1 and nothing is registered. A private registry is named as unsupported
    (the render service pulls anonymously) and the service's own words are shown verbatim in the details.
  - Only an OCI reference with a plain version is sent to the render service, only when there is no record yet (a registered blueprint is
    not pulled again on every view).
  - Register writes the record `blueprint-record-<name>` in the records namespace, a POST of a ConfigMap carrying chart.url, chart.version,
    chart.digest and registered.by; `registered.by` is the caller's username EXACTLY as the dict gave it (no trimming, no case change) because
    acmp's guard compares it with the admission user. `registered.at` is stamped at click time. Register is offered only for a resolved chart
    and a caller with a username; the page offers nothing it cannot back (no Continue to validate: step 2 does not exist yet).
  - The page is admin-only by RBAC (own namespace, the admins group is the only reader).
WHAT THIS CANNOT TEST: the render service, the apiserver, acmp's record guard, and how the frontend draws a Form with no field.
Usage: test-blueprint-onboard.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(os.path.join(REPO, 'helm', 'blueprint-onboarding-page'), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'rel', dst], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(done.stdout) if d}


def at(d, *path):
    """d[path...] or None: a missing piece is a failed assertion, never a crash."""
    for k in path:
        d = d.get(k) if isinstance(d, dict) else None
    return d


def jq(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


def expr(e):
    e = e.strip()
    assert e.startswith('${') and e.endswith('}'), e
    return e[2:-1]


def tpl(doc, data, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path:
            return jq(expr(t['expression']), data)
    raise KeyError(path)


DOCS = render()
RA = DOCS[('RESTAction', 'blueprint-onboard-state')]
STAGES = {s['name']: s for s in RA['spec']['api']}
URL = 'oci://registry.example.com/charts/blueprint-a'
DIGEST = 'sha256:' + '4f6c0b7e' * 8
RECORDS = 'krateo-blueprint-records'


def state(extras=None, resolve=None, record=None, resolve_error=None, username='admin-a'):
    d = dict(extras or {})
    d['username'] = username
    if record is not None:
        d['record'] = record
    if resolve is not None:
        d['resolve'] = resolve
    if resolve_error is not None:
        d['resolveError'] = resolve_error
    return jq(RA['spec']['filter'], d)


def record(name='blueprint-a', digest=DIGEST):
    return {'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-record-{name}', 'namespace': RECORDS},
            'data': {'chart.url': URL, 'chart.version': '0.3.1', 'chart.digest': digest, 'registered.by': 'admin-a', 'registered.at': '2026-12-03T14:02:00Z'}}


OK = {'objects': [{'kind': 'ConfigMap'}], 'valuesSchema': {'type': 'object'}, 'digest': DIGEST}


def main():
    # --- the name, and the states
    check('nothing typed: the form', state({})['state'], 'form')
    s = state({'url': URL, 'version': '0.3.1'}, resolve=OK)
    check('resolved: the name is the last segment, the pin carries the digest the service gave', (s['state'], s['name'], s['pin']), ('resolved', 'blueprint-a', {'url': URL, 'version': '0.3.1', 'digest': DIGEST}))
    check('a tag in the URL is not part of the name', state({'url': URL + ':0.3.1', 'version': '0.3.1'}, resolve=OK)['name'], 'blueprint-a')
    check('?name= wins', state({'name': 'other-name', 'url': URL, 'version': '0.3.1'}, resolve=OK)['name'], 'other-name')
    for label, url in (('uppercase', 'oci://r.example.com/charts/Blueprint_A'), ('underscore', 'oci://r.example.com/charts/blueprint_a')):
        s = state({'url': url, 'version': '1.0.0'}, resolve=OK)
        check(f'a name that is not lowercase DNS-style ({label}) is refused', (s['state'], at(s, 'failure', 'title')), ('failed', 'The chart name is not a valid blueprint name'))
    s = state({'url': 'https://charts.example.com/blueprint-a', 'version': '1.0.0'})
    check('only OCI charts: refused, with the reason (their digest pins the version)', (s['state'], at(s, 'failure', 'title'), at(s, 'failure', 'summary')),
          ('failed', 'Only OCI charts can be registered', 'Only OCI charts can be registered: their digest pins the version. The chart URL must start with oci://.'))
    for kind, u in (('a .tgz', 'https://charts.example.com/blueprint-a-1.0.0.tgz'), ('a helm repo', 'https://charts.example.com')):
        check(f'{kind} is never sent to the render service', jq(STAGES['resolve']['dependsOn']['iterator'], {'url': u, 'version': '1.0.0'}), [])
    check('a version is needed', state({'url': URL, 'version': ''})['failure']['title'], 'A chart URL and a version are needed')

    # --- the digest is the service's, never typed
    s = state({'url': URL, 'version': 'sha256:abc'}, resolve={'objects': []})
    check('no digest from the service: not resolved, not pinnable, whatever was typed', (s['state'], at(s, 'failure', 'title'), s['pin']), ('failed', 'The chart has no digest to pin', None))
    s = state({'url': URL, 'version': '0.3.1'}, resolve={'digest': 'not-from-typed-input'})
    check('the pin is exactly the service digest', at(s, 'pin', 'digest'), 'not-from-typed-input')

    # --- a chart that cannot be resolved
    s = state({'url': URL, 'version': '0.3.9'}, resolve={'error': f'{URL}:0.3.9: not found'})
    check('a 200-with-error answer: failed, generic, nothing registered', (s['state'], at(s, 'failure', 'private'), at(s, 'failure', 'summary'), at(s, 'failure', 'detail')),
          ('failed', False, 'Nothing was registered. Check the URL and the version, then register again.', f'{URL}:0.3.9: not found'))
    for msg in ('pull oci://r/x: GET "https://r/v2/x/manifests/1": unauthorized: authentication required', 'denied: requested access to the resource is denied', 'HTTP 403 forbidden', 'unexpected status 401'):
        s = state({'url': URL, 'version': '0.3.1'}, resolve={'error': msg})
        check(f'private registry named: {msg[:30]}', (s['state'], at(s, 'failure', 'private'), at(s, 'failure', 'summary'), at(s, 'failure', 'detail')),
              ('failed', True, "Private registries aren't supported yet. Only charts in a public registry can be registered. Nothing was registered.", msg))
    s = state({'url': URL, 'version': '0.3.1'}, resolve_error=[{'message': 'connection refused'}])
    check('the stage itself failing is the same failure', (s['state'], at(s, 'failure', 'detail')), ('failed', 'connection refused'))

    # --- a record means registered; the chart is not pulled again
    s = state({'name': 'blueprint-a'}, record=record())
    check('a record: registered, with its pin and who and when', (s['state'], s['pin'], s['registered']),
          ('registered', {'url': URL, 'version': '0.3.1', 'digest': DIGEST}, {'by': 'admin-a', 'at': '2026-12-03T14:02:00Z'}))
    check('a record of another blueprint is not this one', state({'name': 'blueprint-a'}, record=record('blueprint-b'))['state'], 'form')
    it = STAGES['resolve']['dependsOn']['iterator']
    check('resolve runs for a typed OCI chart with no record', jq(it, {'url': URL, 'version': '0.3.1'}), [{'url': URL, 'version': '0.3.1'}])
    check('resolve does not run when a record exists', jq(it, {'url': URL, 'version': '0.3.1', 'record': record()}), [])
    for label, d in (('not OCI', {'url': 'https://x/y', 'version': '1'}), ('no version', {'url': URL}), ('a version with a space', {'url': URL, 'version': '1 2'}), ('nothing', {})):
        check(f'resolve does not run: {label}', jq(it, d), [])
    check('the render service is called by its shared endpoint, as a POST of the chart', (STAGES['resolve']['endpointRef']['name'], STAGES['resolve']['path'], STAGES['resolve']['verb']), ('blueprint-render-endpoint', '/render', 'POST'))
    check('resolve keeps going past a failure', STAGES['resolve'].get('continueOnError'), True)
    check('the payload names the chart', json.loads(jq(expr(STAGES['resolve']['payload']), {'url': URL, 'version': '0.3.1'})), {'chart': {'url': URL, 'version': '0.3.1'}})
    rit = STAGES['record']['dependsOn']['iterator']
    check('the record is read by a LITERAL core path, so the admin read role is derived from it (configmaps, already granted by adminGroupReadAccess)', (STAGES['record']['path'], 'fetchable' in json.dumps(STAGES['record'])),
          ('${ "/api/v1/namespaces/krateo-blueprint-records/configmaps/blueprint-record-" + .name }', False))
    chart_meta = yaml.safe_load(open(os.path.join(REPO, 'helm', 'blueprint-onboarding-page', 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1'))['annotations']
    portal_meta = yaml.safe_load(open(os.path.join(REPO, 'helm', 'portal', 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1').replace('SOURCE_REF', 'x').replace('APP_VERSION', '0'))['annotations']
    check('the render-service floor that returns the digest is declared (blueprint-render-service >= 0.6.0)', chart_meta.get('krateo.io/requires-blueprint-render-service'), '>= 0.6.0')
    check('the blueprint-rollout floor is on the page chart that needs it, never on the portal', (chart_meta.get('krateo.io/requires-blueprint-rollout'), 'krateo.io/requires-blueprint-rollout' in portal_meta), ('>= 0.2.86', False))
    check('the record is read by name, only for a valid name', (len(jq(rit, {'name': 'blueprint-a'})), jq(rit, {'name': 'Bad Name'}), jq(rit, {})), (1, [], []))

    # --- the widgets per state
    card = DOCS[('Card', 'blueprint-onboard-register')]
    ids = lambda st: [i['resourceRefId'] for i in tpl(card, st, 'items')]  # noqa: E731
    check('form', ids(state({})), ['blueprint-resolve-form'])
    check('failed: the failure and the inputs again', ids(state({'url': URL, 'version': '9'}, resolve={'error': 'x'})), ['blueprint-onboard-failed', 'blueprint-resolve-form'])
    check('resolved: the pin and Register', ids(state({'url': URL, 'version': '0.3.1'}, resolve=OK)), ['blueprint-onboard-pin', 'blueprint-register-form'])
    check('registered: the result and the pin, and nothing to continue to', ids(state({'name': 'blueprint-a'}, record=record())), ['blueprint-onboard-registered', 'blueprint-onboard-pin'])
    rail = DOCS[('Steps', 'blueprint-onboard-rail')]
    st = lambda s: [i['status'] for i in tpl(rail, s, 'items')]  # noqa: E731
    check('rail: registered', st(state({'name': 'blueprint-a'}, record=record())), ['finish', 'wait', 'wait', 'wait', 'wait'])
    check('rail: failed', st(state({'url': URL, 'version': '9'}, resolve={'error': 'x'}))[0], 'error')
    check('rail: typing', st(state({}))[0], 'process')
    fail = DOCS[('Alert', 'blueprint-onboard-failed')]
    fs = state({'url': URL, 'version': '0.3.9'}, resolve={'error': 'unauthorized'})
    check('the failure alert says private and shows the details', (tpl(fail, fs, 'description'), tpl(fail, fs, 'rows')),
          ("Private registries aren't supported yet. Only charts in a public registry can be registered. Nothing was registered.", [{'label': 'Details', 'value': 'unauthorized'}]))
    pin = DOCS[('Descriptions', 'blueprint-onboard-pin')]
    items = tpl(pin, state({'name': 'blueprint-a'}, record=record()), 'items')
    check('the pin shows the digest and who registered it, the time as a browser token', ([i['label'] for i in items], items[2]['value'], items[3]['value']),
          (['Chart', 'Version', 'Digest', 'Registered'], DIGEST, '{moment:2026-12-03T14:02:00Z} by admin-a'))

    # --- the resolve form opens the page with the chart in the address; it writes nothing
    rf = DOCS[('Form', 'blueprint-resolve-form')]
    act = rf['spec']['widgetData']['actions']['rest'][0]
    check('it only reads (a GET of the state RESTAction) and navigates', (rf['spec']['resourcesRefs']['items'][0]['verb'], rf['spec']['resourcesRefs']['items'][0]['name']), ('GET', 'blueprint-onboard-state'))
    check('the address carries name, url and version', jq(expr(act['onSuccessNavigateTo']), {'json': {'url': URL + ':0.3.1', 'version': '0.3.1'}}),
          '/blueprints/onboard?name=blueprint-a&url=oci%3A%2F%2Fregistry.example.com%2Fcharts%2Fblueprint-a%3A0.3.1&version=0.3.1')

    # --- Register: the record, exactly
    rg = DOCS[('Form', 'blueprint-register-form')]
    rs = state({'url': URL, 'version': '0.3.1'}, resolve=OK, username='Admin.User@Example')
    pay = tpl(rg, rs, 'actions.rest[0].payload')
    check('the record: kind, name, namespace', (pay['kind'], pay['metadata']), ('ConfigMap', {'name': 'blueprint-record-blueprint-a', 'namespace': RECORDS}))
    check('the record: the pin and who registered it, byte for byte', pay['data'], {'chart.url': URL, 'chart.version': '0.3.1', 'chart.digest': DIGEST, 'registered.by': 'Admin.User@Example'})
    over = rg['spec']['widgetData']['actions']['rest'][0].get('payloadToOverride') or []
    stamp = next((o for o in over if o.get('name') == 'data["registered.at"]'), None)
    stamped = jq(expr(stamp['value']), {'json': {}}) if stamp else None
    check('registered.at is stamped at click time: present, and an ISO time', (stamp is not None, re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', stamped or '') is not None), (True, True))
    check('after Register the page shows the record', jq(expr(rg['spec']['widgetData']['actions']['rest'][0]['onSuccessNavigateTo']), {'json': pay}), '/blueprints/onboard?name=blueprint-a')
    ref = rg['spec']['resourcesRefsTemplate'][0]
    check('Register is a POST of a ConfigMap into the records namespace', (ref['template']['verb'], ref['template']['resource'], ref['template']['namespace']), ('POST', 'configmaps', RECORDS))
    offered = lambda s: jq(expr(ref['iterator']), s)  # noqa: E731
    check('Register is offered only for a resolved chart and a caller with a username', (len(offered(rs)), offered(state({'url': URL, 'version': '0.3.1'}, resolve=OK, username='')), offered(state({}))), (1, [], []))

    # --- admin-only by RBAC, and nothing it cannot back
    roles = [k for k in DOCS if k[0] == 'RoleBinding']
    check('the only reader is the admins group, in the page namespace', [(DOCS[k]['subjects'][0]['name'], DOCS[k]['metadata']['namespace']) for k in roles], [('admins', 'krateo-blueprint-onboarding')])
    page = DOCS[('Flex', 'page-blueprint-onboard')]
    check('route: a hidden one-segment route with the chart in its extras', (page['metadata']['annotations']['krateo.io/nav-path'], page['spec']['keyExtras'], 'krateo.io/nav-label' in page['metadata']['annotations']),
          ('/blueprints/onboard', ['name', 'url', 'version'], False))
    check('no button on the page (the way back is the breadcrumb; no dead Continue)', [k for k in DOCS if k[0] == 'Button'], [])

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-onboard: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
