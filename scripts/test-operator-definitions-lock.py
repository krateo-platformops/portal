#!/usr/bin/env python3
"""Creating an operator waits for its definitions, and registering it does not (the blueprint page and its create form).

An operator declares the kinds it needs (krateo.io/requires-crd) and the chart that provides them (krateo.io/definitions-chart). Registering its
chart works without them; CREATING the operator refuses. So the blueprint page's Create and the create form are locked, and only when a read says
clearly missing or partial; a kind the caller may not read locks nothing; found, or no declaration, locks nothing. A rule for every chart.
It runs the chart's own jq (blueprint-detail and blueprint-formdef) and their widgets' templates. BLUEPRINTS_CHART=<dir> is the control.
Uses `helm` and `jq`. Exit code = failures.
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

import _jqprog

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict)}


def jq(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:600])
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


def c(type_, status, reason='', message=''):
    return {'type': type_, 'status': status, 'reason': reason, 'message': message}


HEALTHY = [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), c('ControllerActive', 'True', 'Available'),
           c('SchemaFullyEnforced', 'Unknown', 'SchemaInferred')]


def cd(conds, version='1.3.0'):
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': 'shop', 'namespace': 'krateo-system', 'creationTimestamp': '2026-12-01T00:00:00Z'},
            'spec': {'chart': {'repo': 'shop', 'version': version}},
            'status': {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop', 'resource': 'shops', 'conditions': conds}}


def comp(name, ready, synced='True', reason='Available'):
    return {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop',
            'metadata': {'name': name, 'namespace': 'shop', 'creationTimestamp': '2026-12-02T00:00:00Z'},
            'status': {'conditions': [c('Ready', ready, reason), c('Synced', synced, 'ReconcileSuccess')]}}



ANN = {'krateo.io/kind': 'operator', 'krateo.io/requires-crd': 'buckets.s3.example.io,policies.s3.example.io', 'krateo.io/definitions-chart': 'acme-s3-crds'}
OPS = {'entries': {'s3-chart': [{'name': 's3-chart', 'version': '1.0.0', 'annotations': ANN}],
                   'acme-s3-crds': [{'name': 'acme-s3-crds', 'version': '1.0.0', 'annotations': {'krateo.io/kind': 'definitions'}}]}}


def crd(name):
    return {'metadata': {'name': name}, 'status': {'conditions': [{'type': 'Established', 'status': 'True'}]}}


def main():
    docs = render(CHART)
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    detail = docs[('RESTAction', 'blueprint-detail')]['spec']['filter']
    formdef = docs[('RESTAction', 'blueprint-formdef')]['spec']['filter']
    cdoc = cd(HEALTHY)
    cdoc['spec']['chart']['repo'] = 's3-chart'
    cdoc['spec']['chart']['version'] = '1.0.0'
    crdobj = {'spec': {'versions': [{'name': 'v1-3-0', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'properties': {}}}}}}]}}

    def both(found=(), err=None, ops=OPS):
        base = {'name': 'shop', 'namespace': 'krateo-system', 'compdef': cdoc, 'operators': ops, 'defCrds': [crd(n) for n in found],
                'catalog': {'entries': {}}, 'comps': {'items': []}}
        if err is not None:
            base['defCrdsError'] = err
        d = jq(detail, base)
        f = jq(formdef, dict(base, username='u', crd=crdobj))
        return d, f

    cases = [('nothing found: missing, locked', (), None, 'missing', True),
             ('some found: partial, locked', ('buckets.s3.example.io',), None, 'partial', True),
             ('all found: not locked', ('buckets.s3.example.io', 'policies.s3.example.io'), None, 'found', False),
             ('a refused read: unchecked, NOT locked', (), {'code': 403, 'message': 'forbidden'}, 'unchecked', False),
             ('only not-found errors: missing, locked', (), [{'code': 404}, {'code': 404}], 'missing', True)]
    for label, found, err, state, lock in cases:
        d, f = both(found, err)
        check(label + ': page', (d['definitions']['state'], d['definitions']['lock'], d['verdict']['createBlocked']), (state, lock, lock))
        check(label + ': form', (f['definitions']['state'], f['definitions']['lock']), (state, lock))
    d, f = both(())
    check('the definitions chart has a page: the link goes to it', (d['definitions']['pack'], d['definitions']['packId']), ('acme-s3-crds', 'acme-s3-crds'))
    d, _ = both((), ops={'entries': {'s3-chart': OPS['entries']['s3-chart']}})
    check('no page for the definitions chart: locked, no link', (d['definitions']['lock'], d['definitions']['packId']), (True, ''))
    plain = {'entries': {'s3-chart': [{'name': 's3-chart', 'version': '1.0.0', 'annotations': {'krateo.io/kind': 'operator'}}]}}
    d, f = both((), ops=plain)
    check('no declaration: nothing locked, whatever is missing', (d['definitions']['state'], d['definitions']['lock'], d['verdict']['createBlocked'], f['definitions']['lock']), ('none', False, False, False))
    d, f = both((), ops={'entries': {}})
    check('the chart is not in the operators index: nothing locked', (d['definitions']['lock'], f['definitions']['lock']), (False, False))
    # An older registered version is judged by ITS entry, not the newest.
    older = {'entries': {'s3-chart': [{'name': 's3-chart', 'version': '2.0.0', 'annotations': dict(ANN, **{'krateo.io/requires-crd': 'other.s3.example.io'})},
                                      {'name': 's3-chart', 'version': '1.0.0', 'annotations': ANN}], 'acme-s3-crds': OPS['entries']['acme-s3-crds']}}
    d, _ = both(('buckets.s3.example.io', 'policies.s3.example.io'), ops=older)
    check('the registered version decides, not the newest', d['definitions']['state'], 'found')

    # --- the widgets ---
    d, f = both(())
    btn = docs[('Button', 'blueprint-detail-create')]
    check('Create is disabled with the definitions reason', (jq(expr(btn, 'disabled'), d), jq(expr(btn, 'disabledReasonKey'), d)),
          (True, 'app.blueprints.detail.create-blocked-definitions'))
    d_ok, _ = both(('buckets.s3.example.io', 'policies.s3.example.io'))
    check('a healthy but locked blueprint does not say it can create now', (d['verdict']['titleKey'], d['verdict']['type']), ('app.blueprints.detail.verdict-definitions', 'warning'))
    check('found: the verdict is the plain healthy one', (d_ok['verdict']['titleKey'], d_ok['verdict']['type']), ('app.blueprints.detail.verdict-ready', 'success'))
    check('Create stays enabled when found', jq(expr(btn, 'disabled'), d_ok), False)
    d_un, _ = both((), {'code': 403, 'message': 'forbidden'})
    check('unread definitions: the health line does not say it can create now, and says what could not be checked, and nothing is disabled by a guess',
          (d_un['verdict']['titleKey'], d_un['verdict']['type'], d_un['verdict']['createBlocked']), ('app.blueprints.detail.verdict-definitions-unchecked', 'info', False))
    page = docs[('Flex', 'page-blueprint-detail')]
    mounted = [i['resourceRefId'] for i in jq(expr(page, 'items'), d)]
    check('the page mounts the notice when locked', 'alert-blueprint-detail-definitions' in mounted, True)
    check('the page mounts nothing when found', 'alert-blueprint-detail-definitions' in [i['resourceRefId'] for i in jq(expr(page, 'items'), d_ok)], False)
    alert = docs[('Alert', 'alert-blueprint-detail-definitions')]
    rows = jq(expr(alert, 'rowItems'), d)
    check('the notice says only what to install first, as a link to the definitions chart (the operator is registered already: no "registering works" sentence)',
          ([r.get('href') for r in rows], [r['textKey'] for r in rows], rows[0]['textParams']), (['/marketplace/acme-s3-crds'], ['app.blueprints.definitions.install-first'], {'pack': 'acme-s3-crds'}))
    check('the notice title follows partial/missing', (jq(expr(alert, 'titleKey'), d), jq(expr(alert, 'titleKey'), both(('buckets.s3.example.io',))[0])),
          ('app.blueprints.definitions.title-missing', 'app.blueprints.definitions.title-partial'))
    nolink = jq(expr(alert, 'rowItems'), both((), ops={'entries': {'s3-chart': OPS['entries']['s3-chart']}})[0])
    check('the notice links only when the catalog has a page, then as one plain line that says only what to install first', (len(nolink), 'href' in nolink[0], nolink[0]['textKey']), (1, False, 'app.blueprints.definitions.install-first'))
    form = docs[('Form', 'blueprint-create')]
    # The form's submit reads the formdef's `definitions` beside `noNamespace`; the test platform has no namespaces, so noNamespace is true
    # there. Hold it false, to see what the definitions alone do.
    found_f = both(('buckets.s3.example.io', 'policies.s3.example.io'))[1]
    only = lambda fd: jq(expr(form, 'submitDisabled'), {'noNamespace': False, 'definitions': fd['definitions']})
    check('the create form is locked too (a direct link does not get around it)', (only(f), only(found_f)), (True, False))
    create_page = docs[('Flex', 'page-blueprint-create')]
    calert = docs[('Alert', 'alert-blueprint-create-definitions')]
    check('the create form\'s notice says only what to install first too', [r['textKey'] for r in jq(expr(calert, 'rowItems'), f)], ['app.blueprints.definitions.install-first'])
    # The page roots must be able to hold the notice at all: bound to the RESTAction that carries `definitions`, and allowing alerts.
    check('the create page is bound to the formdef and allows alerts',
          ((create_page['spec'].get('apiRef') or {}).get('name'), 'alerts' in create_page['spec']['widgetData']['allowedResources']), ('blueprint-formdef', True))
    check('the detail page allows alerts', 'alerts' in page['spec']['widgetData']['allowedResources'], True)
    check('every ref the pages name is declared',
          (all(r in [x['id'] for x in create_page['spec']['resourcesRefs']['items']] for r in ('alert-blueprint-create-definitions',)),
           all(r in [x['id'] for x in page['spec']['resourcesRefs']['items']] for r in ('alert-blueprint-detail-definitions',))), (True, True))
    check('the create page mounts the notice when locked',
          ('alert-blueprint-create-definitions' in [i['resourceRefId'] for i in jq(expr(create_page, 'items'), f)],
           'alert-blueprint-create-definitions' in [i['resourceRefId'] for i in jq(expr(create_page, 'items'), both(('buckets.s3.example.io', 'policies.s3.example.io'))[1])]), (True, False))
    # Registering is not locked: the Marketplace install form is another chart and reads none of this.
    print(f'\n{"FAIL" if bad else "PASS"}: {len(bad)} failed')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
