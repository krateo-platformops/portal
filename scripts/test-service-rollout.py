#!/usr/bin/env python3
"""The step-4 rollout page of /services (S10 W7), over the chart's OWN jq. Raise-only.

Renders helm/services-page and runs the real programs (service-rollout-state's stages and filter, every
widgetDataTemplate, and the expressions a write evaluates at submit).

WHAT IT PINS, because each is a way the page could lie or lose a tenant:
  - The state: stage (no entry is 1), the Stage 2 list, the tenant count, and the last test as "Not tested for <version>"
    once the record changed since the run (tested-rv).
  - A raise is offered only from the stage below, only for a Pass that covers the record as it is now, and never for a
    service whose record could not be read. A raise that is not offered says why.
  - RAISE-ONLY: no widget writes `platform`, no write lowers a stage, and the Stage 2 form re-sends the tenants already on
    the list with the new ones, so no tenant is taken off by it whatever the form holds (a withdraw is not supported yet).
  - Stage 3 is behind a confirm that names the tenant count and the last test; Stage 2 writes at once for the person's own click.
  - Every write goes through the ONE ref (services.rolloutRef): a PATCH of service-rollout, and only with a service.
  - The page says "Withdrawing a service is not supported yet" as soon as the service is past Stage 1, and offers no control.

WHAT THIS CANNOT TEST: whether acmp's A2 policy accepts the write (it is the authority), and the apiserver's RBAC.
Usage: test-service-rollout.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=(), valued=())
import json
import os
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
        dst = os.path.join(tmp, 'services-page')
        shutil.copytree(os.path.join(REPO, 'helm', 'services-page'), dst)
        chart = os.path.join(dst, 'Chart.yaml')
        text = open(chart).read().replace('CHART_VERSION', '0.0.1')
        open(chart, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'services-page', dst], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(done.stdout) if d}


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
RA = DOCS[('RESTAction', 'service-rollout-state')]
STAGES = {s['name']: s for s in RA['spec']['api']}


def rec(rv='100', version='0.3.46'):
    return {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'cmp-service-openstack', 'resourceVersion': rv},
            'data': {'chart.version': version, 'contract.version': 'v1'}}


def state(record='DEFAULT', rollout=None, tenants=3, errors=None, service='openstack'):
    d = dict(errors or {})
    d['service'] = service
    r = rec() if record == 'DEFAULT' else record
    if r is not None:
        d['records'] = r
    d['rollout'] = jq(STAGES['rollout']['filter'], {'rollout': {'data': rollout or {}}})
    d['tenantNamespaces'] = [f't{i}' for i in range(tenants)]
    return jq(RA['spec']['filter'], d)


PASSED = {'openstack.last-test': 'Passed;run1;2026-12-01T09:41:00Z', 'openstack.tested-rv': '100'}


def main():
    # --- the state
    s = state(rollout=PASSED)
    check('stage 1 by default, tested, can raise to 2', (s['stage'], s['tested'], s['canStage2'], s['canStage3'], s['why']), (1, True, True, False, ''))
    check('known, version, total', (s['known'], s['version'], s['total']), (True, '0.3.46', 3))
    s = state(rollout={**PASSED, 'openstack.stage': 'selected', 'openstack.tenants': 'a,b'})
    check('stage 2: the list, and Stage 3 is the raise', (s['stage'], s['tenants'], s['canStage2'], s['canStage3']), (2, ['a', 'b'], False, True))
    s = state(rollout={**PASSED, 'openstack.stage': 'all', 'openstack.tenants': 'a,b'})
    check('stage 3: the Stage 2 list is kept, nothing to raise', (s['stage'], s['tenants'], s['canStage2'], s['canStage3']), (3, ['a', 'b'], False, False))
    check('a tenant list that is junk is empty', state(rollout={'openstack.tenants': ',,'})['tenants'], [])

    # --- a raise needs a Pass that covers the record as it is now
    s = state(rollout={'openstack.last-test': 'Failed;run1;2026-12-01T09:41:00Z', 'openstack.tested-rv': '100'})
    check('failed test: no raise, and why', (s['canStage2'], s['why']), (False, 'Pass a sandbox test for 0.3.46 first (step 3).'))
    s = state(record=rec(rv='101'), rollout=PASSED)
    check('record changed since the run: not tested for it', (s['lastTest']['label'], s['canStage2']), ('Not tested for 0.3.46', False))
    check('never tested', state(rollout={})['lastTest']['label'], 'Never tested')
    s = state(record=None, rollout=PASSED)
    check('record unread: nothing is offered', (s['known'], s['canStage2'], s['canStage3'], s['why']), (False, False, False, 'This service could not be read, so its rollout cannot be changed.'))
    s = state(rollout=PASSED, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]})
    check('rollout unread: nothing is offered', (s['known'], s['canStage2']), (False, False))
    s = state(rollout=PASSED, errors={'rolloutError': [{'code': 404, 'message': 'not found'}]})
    check('rollout 404 is normal', s['known'], True)

    # --- the stages and what they offer
    page = DOCS[('Flex', 'page-service-rollout')]
    ids = lambda st: [i['resourceRefId'] for i in tpl(page, st, 'items')]  # noqa: E731
    check('stage 1 page', ids(state(rollout=PASSED)), ['service-rollout-header', 'service-rollout-stage-1', 'service-rollout-stage-2', 'service-rollout-stage-3'])
    check('a reason is drawn', ids(state(rollout={}))[:2], ['service-rollout-header', 'service-rollout-why'])
    check('past stage 1: the withdraw note, and no control for it', ids(state(rollout={**PASSED, 'openstack.stage': 'selected'}))[-1], 'service-rollout-withdraw-note')
    check('route', (page['metadata']['annotations']['krateo.io/nav-path'], page['spec']['keyExtras']), ('/services/{service}/rollout', ['service']))
    st = lambda n: DOCS[('Card', f'service-rollout-stage-{n}')]  # noqa: E731
    s2 = state(rollout={**PASSED, 'openstack.stage': 'selected', 'openstack.tenants': 'a'})
    check('live / off', [tpl(st(n), s2, 'extra') for n in (1, 2, 3)], ['Live', 'Live', 'Off'])
    check('stage 2 form: from stage 1, and to add more at stage 2', ([i['resourceRefId'] for i in tpl(st(2), state(rollout=PASSED), 'items')], [i['resourceRefId'] for i in tpl(st(2), s2, 'items')]),
          (['service-rollout-form-stage-2'], ['service-rollout-form-stage-2']))
    check('stage 2 form: not from a failed test', tpl(st(2), state(rollout={}), 'items'), [])
    check('stage 2 form: not at stage 3', tpl(st(2), state(rollout={**PASSED, 'openstack.stage': 'all'}), 'items'), [])
    check('stage 3 button: only from stage 2', ([i['resourceRefId'] for i in tpl(st(3), s2, 'items')], tpl(st(3), state(rollout=PASSED), 'items')), (['service-rollout-enable-all'], []))

    # --- the writes, and raise-only
    form = DOCS[('Form', 'service-rollout-form-stage-2')]
    btn = DOCS[('Button', 'service-rollout-enable-all')]
    ov = tpl(form, s2, 'actions.rest[0].payloadToOverride')
    check('form writes stage selected and the tenants', [o['name'] for o in ov], ['data["openstack.stage"]', 'data["openstack.tenants"]'])
    check('form never writes platform or all', ov[0]['value'], 'selected')
    submit = lambda picked, existing_state: jq(expr(tpl(form, existing_state, 'actions.rest[0].payloadToOverride')[1]['value']), {'json': {'tenants': picked}})  # noqa: E731
    check('the tenants already on the list are re-sent with the new ones', submit(['b'], s2), 'a,b')
    check('a tenant left out of the form is not taken off', submit([], s2), 'a')
    check('picked twice, once', submit(['a', 'b'], s2), 'a,b')
    check('from stage 1 there is nothing to keep', submit(['x', 'y'], state(rollout=PASSED)), 'x,y')
    check('form: the person writes at once, the label says what it does', (form['spec']['widgetData']['actions']['rest'][0]['confirmAgentOnly'], tpl(form, state(rollout=PASSED), 'buttonConfig.primary.label'), tpl(form, s2, 'buttonConfig.primary.label')),
          (True, 'Enable Stage 2', 'Add tenants'))
    check('form starts from the list', tpl(form, s2, 'initialValues'), {'tenants': ['a']})
    check('button writes stage all, only', tpl(btn, s2, 'actions.rest[0].payload'), {'data': {'openstack.stage': 'all'}})
    conf = (tpl(btn, state(rollout={**PASSED, 'openstack.stage': 'selected'}, tenants=14), 'actions.rest[0].confirmation.title'),
            tpl(btn, state(rollout={**PASSED, 'openstack.stage': 'selected'}, tenants=14), 'actions.rest[0].confirmation.message'))
    check('stage 3 confirm names the count', conf[0], 'Offer openstack to all 14 tenants?')
    check('stage 3 confirm: today and later, the last test', ("today's and any created later" in conf[1], 'Last test: Passed' in conf[1]), (True, True))
    check('stage 3 always asks (not confirmAgentOnly)', btn['spec']['widgetData']['actions']['rest'][0].get('confirmAgentOnly'), None)
    check('one tenant reads as one', tpl(btn, state(rollout={**PASSED, 'openstack.stage': 'selected'}, tenants=1), 'actions.rest[0].confirmation.title'), 'Offer openstack to all 1 tenant?')

    # --- the page is admin-only by RBAC and has no back button (the breadcrumb is the way back)
    check('no back button', [k for k in DOCS if k[1] == 'service-rollout-back'], [])
    check('the rollout page is in its own namespace, with its own readers', (page['metadata']['namespace'], DOCS[('Role', 'admins-read-services-rollout-pages')]['metadata']['namespace']), ('krateo-services-rollout', 'krateo-services-rollout'))
    check('only admins read it (the tenants group of the list page has no role there)', sorted(k[1] for k in DOCS if k[0] == 'RoleBinding' and DOCS[k]['metadata']['namespace'] == 'krateo-services-rollout'), ['admins-read-services-rollout-pages'])
    check('every rollout widget is in that namespace', sorted({d['metadata']['namespace'] for k, d in DOCS.items() if k[1].startswith('service-rollout') or k[1] == 'page-service-rollout'}), ['krateo-services-rollout'])
    check('the list page is not readable by tenants into the rollout namespace', [k for k in DOCS if k[0] == 'RoleBinding' and 'tenants' in k[1] and DOCS[k]['metadata']['namespace'] == 'krateo-services-rollout'], [])

    # --- one ref, a PATCH of service-rollout, and only with a service
    for d in (form, btn):
        t = d['spec']['resourcesRefsTemplate']
        check(f'{d["metadata"]["name"]}: the one ref', [(x['template']['id'], x['template']['resource'], x['template']['name'], x['template']['verb'], x['iterator']) for x in t],
              [('rollout-cm', 'configmaps', 'service-rollout', 'PATCH', '${ [ select((.service // "") != "") ] }')])
    # nothing in the chart writes `platform` or anything but a raise
    text = json.dumps([d['spec'] for d in DOCS.values() if d['kind'] in ('Form', 'Button', 'Card', 'Flex', 'Alert')])
    check('no widget writes the platform stage', '"platform"' in text or 'stage"]", "value": "platform' in text, False)
    note = DOCS[('Alert', 'service-rollout-withdraw-note')]['spec']['widgetData']
    check('the withdraw sentence', note['title'], 'Withdrawing a service is not supported yet')

    for f in failures:
        print('FAIL', f)
    print(f'test-service-rollout: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
