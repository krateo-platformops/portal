#!/usr/bin/env python3
"""How a blueprint's controller runs: the values, who set each one, what the settings form writes, and the pool's page.

Runs the chart's own jq (blueprints-page as rendered) over CompositionDefinitions, Deployments and ConfigMaps shaped as core-provider writes them:
  1. THE CARD. A pool member, a controller of its own, scale to zero on (running, stopped, waiting), a profile, a definition that follows another
     one, a remote target, a chart pinned to a digest, and a core-provider that does not report status.controller. The origin of each value is
     the definition, else the applied profile, else the installation; in a pool only the drift check comes from a profile.
  2. WHAT THE CALLER CANNOT READ says so: no Deployment, or a ConfigMap missing, never becomes a number, "none" or the built-in value, while what
     the definition itself says stays known. A count is stated only when every definition may be listed.
  3. THE LOCK: the installation's labels and annotations (Helm, Argo CD, Flux), a clear no from RBAC, a follower; no answer locks nothing.
  4. THE FORM'S PATCH: only the changed keys of spec.controller, a cleared field as null, never a pool beside scaleToZero: true; and which of the
     four confirmations the submit picks.
  5. THE POOL'S PAGE: its members, their values and locks, the figures, and which blueprints may be added.

Uses `helm` and `jq`. Exit code = number of failures.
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
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'blueprints-page')
SYS = 'krateo-system'
failures = []


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('version: CHART_VERSION', 'version: 0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--namespace', 'krateo-blueprints-page', '--set', 'namespace=krateo-blueprints'],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip())
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


DOCS = render()


def get(kind, name):
    return next(d for d in DOCS if d.get('kind') == kind and d['metadata']['name'] == name)


def jq(program, data):
    proc = subprocess.run(_jqprog.argv('jq', program), input=json.dumps(data), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f'jq failed: {proc.stderr.strip()[:600]}')
    out = proc.stdout.strip()
    return json.loads(out) if out else None


def inner(expr):
    expr = expr.strip()
    assert expr.startswith('${') and expr.endswith('}'), expr[:80]
    return expr[2:-1]


def check(name, got, want):
    if got != want:
        failures.append(name)
        print(f'FAIL {name}\n  got  {json.dumps(got, ensure_ascii=False)}\n  want {json.dumps(want, ensure_ascii=False)}')
    else:
        print(f'ok   {name}')


def template(widget, path):
    return next(t['expression'] for t in widget['spec']['widgetDataTemplate'] if t['forPath'] == path)


# ---- a small stand-in for the resolver: each step's iterator decides whether it is called; its answer goes through the step's own filter ----
def resolve(ra, extras, world):
    """world: step name -> answer(item) returning an object, None (not found) or 'denied'."""
    state = dict(extras)
    for step in ra['spec']['api']:
        name = step['name']
        it = (step.get('dependsOn') or {}).get('iterator')
        items = jq(it, state) if it else [None]
        if 'access' in step:
            answers = [world['access'](step['access'], i) for i in items]
            state[name] = [a for a in answers if a is not None]
            continue
        raw = [world[name](i) for i in items]
        bad = [r for r in raw if r in (None, 'denied')]
        good = [r for r in raw if r not in (None, 'denied')]
        if bad:
            state[step['errorKey']] = [{'code': 403, 'reason': 'Forbidden'} if b == 'denied' else {'code': 404, 'reason': 'NotFound'} for b in bad]
        if not good:
            continue
        state[name] = good[0] if len(good) == 1 else good
        if step.get('filter'):
            program = step['filter'].strip()
            out = jq(inner(program) if program.startswith('${') else program, state)
            if out is None:
                state.pop(name)
            else:
                state[name] = out
    return jq(ra['spec']['filter'], state)


def definition(name, controller=None, status=None, ns='demo', chart=None, target=None, labels=None, annotations=None, ready=('True', 'Available')):
    spec = {'chart': chart or {'repo': name, 'url': 'https://charts.example.com', 'version': '1.0.0'}}
    if controller is not None:
        spec['controller'] = controller
    if target:
        spec['deploy'] = {'targetRef': {'name': target}}
    st = {'apiVersion': 'composition.krateo.io/v1-0-0', 'resource': name.replace('-', '') + 's',
          'conditions': [{'type': 'Ready', 'status': ready[0], 'reason': ready[1]}, {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}
    st.update(status or {})
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': name, 'namespace': ns, 'labels': labels or {}, 'annotations': annotations or {}}, 'spec': spec, 'status': st}


def dedicated(name):
    return {'controller': {'mode': 'Dedicated', 'namespace': SYS, 'deployment': name + '-v1-0-0'}}


def pooled(pool):
    return {'controller': {'mode': 'Pool', 'namespace': SYS, 'deployment': 'cdc-pool-' + pool, 'pool': pool}}


def deployment(name, args=(), ready=1):
    return {'metadata': {'name': name, 'namespace': SYS}, 'spec': {'replicas': 1, 'template': {'spec': {'containers': [{
        'name': 'c', 'args': list(args), 'envFrom': [{'configMapRef': {'name': name + '-configmap'}}],
        'resources': {'requests': {'memory': '660Mi'}, 'limits': {'memory': '1Gi'}}}]}}}, 'status': {'readyReplicas': ready}}


SETTINGS = {'COMPOSITION_CONTROLLER_WORKERS': '10', 'COMPOSITION_CONTROLLER_RESYNC_INTERVAL': '1h', 'COMPOSITION_CONTROLLER_HELM_TIMEOUT': '15m',
            'COMPOSITION_CONTROLLER_SATURATION_ENABLED': 'false', 'COMPOSITION_CONTROLLER_POOL_WORKERS': '10', 'SOMETHING_ELSE': 'must not leave the stage'}


def world(defs, args=(), ready=1, deploy=True, config=True, list_all=True, patch=True, profiles=('quiet',), comps=3):
    def by(item):
        return next((d for d in defs if d['metadata']['name'] == item['name'] and d['metadata']['namespace'] == item['namespace']), None)

    def access(a, item):
        if a['verb'] == 'patch':
            allowed = patch(item) if callable(patch) else patch
            ns, name = (item.get('namespace') or item.get('ns')), item['name']
        else:
            allowed, ns, name = list_all, '', ''
        return None if allowed is None else {'verb': a['verb'], 'group': a['group'], 'namespace': ns, 'name': name, 'allowed': allowed}

    return {
        'compdef': by, 'owner': by, 'access': access,
        'deploy': lambda i: deployment(i['deployment'], args, ready) if deploy else 'denied',
        'config': lambda i: {'metadata': {'name': i['name']}, 'data': SETTINGS} if config else 'denied',
        'profiles': lambda _i: None if profiles is None else {'items': [{'metadata': {'name': p}} for p in profiles]},
        'defs': lambda _i: {'items': defs},
        'comps': lambda _i: {'items': [{}] * comps},
    }


CONTROLLER = get('RESTAction', 'blueprint-controller')
POOL = get('RESTAction', 'controller-pool')


def card(name, defs, **kw):
    return resolve(CONTROLLER, {'name': name, 'namespace': 'demo'}, world(defs, **kw))


def line(out, row):
    r = next((x for x in out['rows'] if x['id'] == row), None)
    return None if r is None else [r['value'], r.get('note', ''), r['by']]


# ---- 1. the card ----
quiet = {'appliedControllerProfile': {'name': 'quiet', 'resyncInterval': '30m'}}
dns = definition('dns-provider', {'pool': 'providers', 'workers': 4, 'profile': 'quiet'}, {**pooled('providers'), **quiet})
registry = definition('registry-provider', {'pool': 'providers', 'resyncInterval': '1h'}, pooled('providers'))
mail = definition('mail-provider', {'pool': 'providers', 'workers': 2, 'profile': 'quiet'}, {**pooled('providers'), **quiet}, ready=('False', 'ControllerNotRunning'))
web = definition('web-app', {'scaleToZero': True, 'resyncInterval': '1h'}, {**dedicated('web-app'), 'scaleToZero': {'reason': 'Active', 'replicas': 1}})
plain = definition('plain-app', None, dedicated('plain-app'))
ALL = [dns, registry, mail, web, plain]

out = card('dns-provider', ALL)
check('pool: the rows and their order', [r['id'] for r in out['rows']], ['runs-in', 'workers', 'interval', 'helm', 'memory', 'saturation'])
check('pool: runs in', line(out, 'runs-in'), ['Shared pool providers', 'with 2 other blueprints', 'This blueprint'])
check('pool: the name opens the pool', out['rows'][0]['href'], '/controller-pools/krateo-system/providers')
check('pool: own workers, the pool\'s limit beside them', line(out, 'workers'), ['4', 'at most 10 for the whole pool', 'This blueprint'])
check('pool: the interval of the applied profile', line(out, 'interval'), ['30 minutes', '', 'Profile quiet'])
check('pool: helm', line(out, 'helm'), ['15 minutes per step', '', 'Installation'])
check('pool: memory', line(out, 'memory'), ['660 MiB reserved, 1 GiB at most', 'for the whole pool', 'Pool'])
check('pool: saturation', line(out, 'saturation'), ['Off', 'for the whole pool', 'Installation'])
check('pool: may be changed', out['lock']['textKey'], '')
check('pool: the form knows the pools and their size', out['settings']['pools'], [{'name': 'providers', 'count': 3}])
out = card('registry-provider', ALL)
check('pool: no own workers: the installation\'s', line(out, 'workers'), ['10', 'at most 10 for the whole pool', 'Installation'])
check('pool: own interval beats everything', line(out, 'interval'), ['1 hour', '', 'This blueprint'])

out = card('web-app', ALL)
check('own controller: the rows and their order', [r['id'] for r in out['rows']], ['runs-in', 'scale-to-zero', 'now', 'workers', 'interval', 'saturation'])
check('own controller: runs in', line(out, 'runs-in'), ['A controller of its own', '', 'Installation'])
check('own controller: scale to zero on, the hold-down of ten minutes', line(out, 'scale-to-zero'), ['On', 'stops 10 minutes after the last composition is gone', 'This blueprint'])
check('own controller: now', line(out, 'now'), ['Running', '3 compositions need it', 'Measured'])
check('own controller: an argument beats the ConfigMap', line(card('plain-app', ALL, args=['-workers=7', '-resync-interval=90s']), 'workers'), ['7', '', 'Installation'])
check('own controller: an argument in seconds', line(card('plain-app', ALL, args=['-resync-interval=90s']), 'interval'), ['90 seconds', '', 'Installation'])
check('own controller: compositions not all listed: no count', line(card('web-app', ALL, list_all=False), 'now'), ['Running', '', 'Measured'])
check('own controller: nothing set', [line(card('plain-app', ALL), r) for r in ('scale-to-zero', 'now', 'workers', 'interval')],
      [['Off', '', 'Installation'], None, ['10', '', 'Installation'], ['1 hour', '', 'Installation']])


def zero(st):
    d = definition('web-app', {'scaleToZero': True, 'scaleToZeroHoldDown': '1h30m0s'}, {**dedicated('web-app'), 'scaleToZero': st})
    return card('web-app', [d], ready=0)


check('scaled to zero: stopped', line(zero({'reason': 'Idle', 'replicas': 0}), 'now')[:2], ['Stopped', 'starts again with the next composition'])
check('scaled to zero: the hold-down in its own unit', line(zero({'reason': 'Idle'}), 'scale-to-zero')[1], 'stops 90 minutes after the last composition is gone')
check('scaled to zero: compositions wait', line(zero({'reason': 'Active', 'waitingSince': '2026-01-01T00:00:00Z'}), 'now')[:2], ['Starting', 'compositions wait for it'])
check('scaled to zero: another definition holds it', line(zero({'reason': 'Idle hold', 'heldBy': ['demo/other']}), 'now')[1], 'another blueprint that shares it keeps it running')
check('scaled to zero: not decided yet', line(zero({}), 'now')[:2], ['Not known yet', ''])

prof = definition('prof-app', {'profile': 'slow'}, {**dedicated('prof-app'), 'appliedControllerProfile': {'name': 'slow', 'resyncInterval': '2h', 'helmTimeout': '45m'}})
out = card('prof-app', [prof])
check('profile, own controller: interval and helm come from it', [line(out, 'interval'), line(out, 'helm')], [['2 hours', '', 'Profile slow'], ['45 minutes per step', '', 'Profile slow']])
unresolved = definition('prof-app', {'profile': 'gone'}, dedicated('prof-app'))
check('profile named but not applied: the installation\'s value', line(card('prof-app', [unresolved]), 'interval'), ['1 hour', '', 'Installation'])
res = definition('big-app', {'resources': {'requests': {'memory': '512Mi'}, 'limits': {'memory': '2048Mi'}}}, dedicated('big-app'))
check('own memory', line(card('big-app', [res]), 'memory'), ['512 MiB reserved, 2 GiB at most', '', 'This blueprint'])

pinned = definition('pin-app', {'pool': 'providers'}, dedicated('pin-app'), chart={'repo': 'x', 'url': 'https://c.example.com', 'version': '1.0.0', 'digest': 'sha256:' + 'a' * 64})
out = card('pin-app', [pinned])
check('pinned to a digest: its own controller, and why', line(out, 'runs-in')[:2], ['A controller of its own', 'the pool providers isn’t used while the chart is pinned to a digest'])
check('pinned to a digest: the pool has no effect', [out['settings']['effective'], out['settings']['pinned'], out['settings']['pools']], [False, True, []])

remote = definition('far-app', {'workers': 3}, {**dedicated('far-app'), 'target': {'mode': 'Remote'}}, target='edge')
out = card('far-app', [remote])
check('remote: own values known, the rest not readable, no scale to zero', [line(out, r) for r in ('workers', 'interval', 'scale-to-zero')],
      [['3', '', 'This blueprint'], ['Not readable', '', 'Installation'], None])

lead = definition('lead-app', {'workers': 6}, dedicated('lead-app'), ns='demo')
follower = definition('follow-app', None, {'owner': {'namespace': 'demo', 'name': 'lead-app'}})
out = card('follow-app', [lead, follower])
check('follower: the owner\'s values, named, and locked', [line(out, 'workers'), out['lock']['textKey'], out['lock']['textParams']],
      [['6', '', 'Blueprint lead-app'], 'app.blueprints.controller.lock-follower', {'name': 'lead-app'}])
out = card('follow-app', [follower])
check('follower whose owner cannot be read: nothing guessed', [r['value'] for r in out['rows']], ['Not readable'] * 4)

old = definition('old-app', None, {})
out = card('old-app', [old], profiles=None)
check('an older core-provider: no rows, a sentence, locked, no profile field', [out['reported'], out['rows'], out['lock']['textKey'], out['settings']['profilesServed']],
      [False, [], 'app.blueprints.controller.lock-not-reported', False])
check('the definition cannot be read', [card('dns-provider', [])['rows'], card('dns-provider', [])['lock']['textKey']], [[], 'app.blueprints.controller.lock-unread'])

# The installation's own pools are no place for a blueprint: a pool with one definition of the installation in it is not offered, whatever its name.
helm = {'app.kubernetes.io/managed-by': 'Helm'}
page_a, page_b = (definition(n, {'pool': 'pages'}, pooled('pages'), ns=SYS, labels=helm) for n in ('some-page', 'other-page'))
flux = definition('held-by-flux', {'pool': 'team-pool'}, pooled('team-pool'), labels={'kustomize.toolkit.fluxcd.io/name': 'k'})
guest = definition('guest-app', {'pool': 'pages'}, pooled('pages'))
arriving = definition('arriving', {'pool': 'crds'}, dedicated('arriving'), ns=SYS, labels=helm)
offered = lambda name, defs, **kw: [(p['name'], p['count']) for p in card(name, defs, **kw)['settings']['pools']]  # noqa: E731
check('pools: control, the same pool held by nobody but people is offered', offered('plain-app', ALL + [guest]), [('pages', 1), ('providers', 3)])
check('pools: one of the installation is not offered', offered('plain-app', ALL + [page_a, page_b]), [('providers', 3)])
check('pools: nor with a blueprint of a person in it', offered('plain-app', ALL + [page_a, guest]), [('providers', 3)])
check('pools: nor one held by Flux', offered('plain-app', ALL + [flux]), [('providers', 3)])
check('pools: nor one the installation has named and not yet moved into', offered('plain-app', ALL + [arriving]), [('providers', 3)])
check('pools: the one this blueprint is in stays, as its current choice', offered('guest-app', ALL + [page_a, guest]), [('pages', 2), ('providers', 3)])
check('pools: the same when not every definition may be listed', offered('plain-app', ALL + [page_a], list_all=False), [('providers', None)])

# ---- 2. not readable ----
for label, kw in (('Deployment', {'deploy': False}), ('ConfigMap', {'config': False})):
    out = card('dns-provider', ALL, **kw)
    check(f'no {label}: own and profile values stay known', [line(out, 'workers'), line(out, 'interval')],
          [['4', 'the limit of the whole pool is not readable', 'This blueprint'], ['30 minutes', '', 'Profile quiet']])
    check(f'no {label}: helm and saturation are not readable', [line(out, 'helm')[0], line(out, 'saturation')[0]], ['Not readable'] * 2)
    check(f'no {label}: the form states no number of the installation', [out['settings']['baseWorkers'], out['settings']['poolWorkers']], ['none', 'none'])
check('no Deployment: memory not readable', line(card('dns-provider', ALL, deploy=False), 'memory')[0], 'Not readable')
check('not every definition may be listed: no count of blueprints', [line(card('dns-provider', ALL, list_all=False), 'runs-in')[1], card('dns-provider', ALL, list_all=False)['settings']['pools']],
      ['', [{'name': 'providers', 'count': None}]])

# ---- 3. the lock ----
for label, meta in (('Helm label', {'labels': {'app.kubernetes.io/managed-by': 'Helm'}}), ('Helm annotation', {'annotations': {'meta.helm.sh/release-name': 'r'}}),
                    ('Argo CD', {'annotations': {'argocd.argoproj.io/tracking-id': 'a:b'}}), ('Flux kustomize', {'labels': {'kustomize.toolkit.fluxcd.io/name': 'k'}}),
                    ('Flux helm', {'labels': {'helm.toolkit.fluxcd.io/name': 'h'}})):
    check(f'lock: {label}', card('m', [definition('m', None, dedicated('m'), **meta)])['lock']['textKey'], 'app.blueprints.controller.lock-managed')
check('lock: a clear no', card('dns-provider', ALL, patch=False)['lock']['textKey'], 'app.blueprints.controller.lock-denied')
check('lock: no answer locks nothing', card('dns-provider', ALL, patch=None)['lock']['textKey'], '')

# ---- 4. the form ----
FORM = get('Form', 'blueprint-controller-settings')


def patch_of(out, values):
    program = jq(inner(template(FORM, 'actions.rest[0].payloadToOverride[0].value')), out)
    return jq(inner(program), {'json': values})


def picks(out, values):
    sel = jq(inner(template(FORM, 'submitActionSelector')), out)
    return sel['map'].get(values.get(sel['field'], ''), sel['default'])


base = card('dns-provider', ALL)
opened = jq(inner(template(FORM, 'initialValues')), base)
check('form: opens on the definition\'s own values', opened, {'runsIn': 'pool', 'poolShared': 'pool', 'poolZero': 'no', 'pool': 'providers', 'workers': 4, 'profile': 'quiet'})
seen = opened
check('form: nothing changed, nothing written', patch_of(base, seen), {})
check('form: one field changed', patch_of(base, {**seen, 'workers': 8}), {'workers': 8})
check('form: a cleared field goes', [patch_of(base, {k: v for k, v in seen.items() if k != 'workers'}), patch_of(base, {**seen, 'profile': ''})], [{'workers': None}, {'profile': None}])
check('form: save', picks(base, seen), 'save')
check('form: another pool', [picks(base, {**seen, 'pool': 'other'}), patch_of(base, {**seen, 'pool': 'other'})], ['move-between', {'pool': 'other'}])
out_values = {'runsIn': 'own', 'workers': 4, 'profile': 'quiet', 'scaleToZero': True, 'scaleToZeroHoldDown': '5m'}
check('form: out of the pool, with scale to zero', [picks(base, out_values), patch_of(base, out_values)], ['move-out', {'pool': None, 'scaleToZero': True, 'scaleToZeroHoldDown': '5m'}])
own = card('web-app', ALL)
check('form: into a pool drops scale to zero', [picks(own, {'runsIn': 'pool', 'pool': 'providers', 'resyncInterval': '1h'}), patch_of(own, {'runsIn': 'pool', 'pool': 'providers', 'resyncInterval': '1h'})],
      ['move-in', {'pool': 'providers', 'scaleToZero': None}])
# A value behind a hidden field would be listed in the confirmation as a change nobody made ("Scale to zero: false, none").
own_opened = jq(inner(template(FORM, 'initialValues')), own)
check('form: scale to zero is among the opening values only where it is asked', ['scaleToZero' in opened, own_opened.get('scaleToZero')], [False, True])
left_over = card('dns-provider', [{**d, 'spec': {**d['spec'], 'controller': {**d['spec']['controller'], 'scaleToZeroHoldDown': '5m'}}} if d['metadata']['name'] == 'dns-provider' else d for d in ALL])
left_opened = jq(inner(template(FORM, 'initialValues')), left_over)
check('form: a hold-down left over in a pool is neither listed nor touched', ['scaleToZeroHoldDown' in left_opened, patch_of(left_over, left_opened)], [False, {}])
check('form: scale to zero off', patch_of(own, {'runsIn': 'own', 'resyncInterval': '1h', 'scaleToZero': False}), {'scaleToZero': None})
check('form: a pinned chart never asks to move', picks(card('pin-app', [pinned]), {'runsIn': 'own'}), 'save')
check('form: remote and pinned definitions cannot choose a pool', [jq(inner(template(FORM, 'optionLabels')), card(n, d))[0]['options'][1].get('disabled', False) for n, d in
      (('far-app', [remote]), ('pin-app', [definition('pin-app', None, dedicated('pin-app'), chart=pinned['spec']['chart'])]), ('pin-app', [pinned]), ('web-app', ALL))], [True, True, False, False])
check('form: a platform without profiles keeps one the definition names', patch_of(card('prof-app', [prof], profiles=None), {'runsIn': 'own', 'scaleToZero': False}), {})
check('form: the hidden fields', [jq(inner(template(FORM, 'propertiesToHide')), card(n, d, profiles=p)) for n, d, p in (('far-app', [remote], ('a',)), ('web-app', ALL, None), ('web-app', ALL, ()))],
      [['scaleToZero', 'scaleToZeroHoldDown'], ['profile'], []])
check('form: the locked form has no address to write to', jq(inner(template(FORM, 'actions.rest[0].payload')), card('dns-provider', ALL, patch=False))['metadata'], {'name': '', 'namespace': ''})
for i, action in enumerate(FORM['spec']['widgetData']['actions']['rest']):
    if template(FORM, f'actions.rest[{i}].payloadToOverride[0].value') != template(FORM, 'actions.rest[0].payloadToOverride[0].value') or action['resourceRefId'] != 'patch-definition':
        failures.append(action['id'])
        print(f'FAIL form: {action["id"]} does not send the body the other actions send')
check('form: one write per save, on the definition only', [[p['name'] for p in a['payloadToOverride']] for a in FORM['spec']['widgetData']['actions']['rest']], [['spec.controller']] * 4)

SCHEMA = json.loads(FORM['spec']['widgetData']['stringSchema'])
check('form: the order of the fields', list(SCHEMA['properties']), ['runsIn', 'pool', 'workers', 'resyncInterval', 'profile', 'poolShared', 'poolZero', 'scaleToZero', 'scaleToZeroHoldDown'])
hold = [d['dependsOn']['name'] for d in FORM['spec']['widgetData']['displayingDependencies'] if d['name'] == 'scaleToZeroHoldDown']
check('form: the hold-down is asked only for a controller of its own that scales to zero', sorted(hold), ['runsIn', 'scaleToZero'])
check('form: moving in says that scale to zero is switched off, when it was on', [jq(inner(template(FORM, 'actions.rest[1].confirmation.messageKey')), c).split('.')[-1] for c in (own, base)],
      ['move-in-message-zero', 'move-in-message'])

# ---- 5. the pool's page ----
moving = definition('late-app', {'pool': 'providers'}, dedicated('late-app'))
managed = definition('held-app', {'pool': 'providers'}, pooled('providers'), labels={'app.kubernetes.io/managed-by': 'Helm'})
EVERY = ALL + [moving, managed, pinned, remote]


def page(defs, pool='providers', **kw):
    return resolve(POOL, {'poolNamespace': SYS, 'poolName': pool}, world(defs, **kw))


out = page(EVERY)
check('page: the members', [r['name'] for r in out['rows']], ['dns-provider', 'held-app', 'late-app', 'mail-provider', 'registry-provider'])
rows = {r['name']: r for r in out['rows']}
check('page: a member\'s values and origins', [rows['dns-provider']['workers']['value'], rows['dns-provider']['workers']['by'], rows['dns-provider']['interval']['value'], rows['dns-provider']['interval']['by'], rows['dns-provider']['profile']],
      ['4', 'this blueprint', '30 minutes', 'profile', 'quiet'])
check('page: the installation\'s value', [rows['registry-provider']['workers']['value'], rows['registry-provider']['workers']['by']], ['10', 'installation'])
check('page: one down, the pool up', [rows['mail-provider']['state']['label'], rows['mail-provider']['stateNote']['textKey']], ['Not ready', 'app.blueprints.pool.note-member-down'])
check('page: a pool that is down claims nothing about the others', {r['name']: r for r in page(EVERY, ready=0)['rows']}['mail-provider']['stateNote']['textKey'], 'app.blueprints.pool.note-down')
check('page: one that has not moved yet', rows['late-app']['stateNote']['textKey'], 'app.blueprints.pool.note-moving')
check('page: the installation\'s own is locked', [rows['held-app']['lock']['textKey'], rows['dns-provider']['lock']['textKey']], ['app.blueprints.controller.lock-managed', ''])
check('page: a clear no locks its own row only', [r['lock']['textKey'] for r in page(ALL, patch=lambda i: i['name'] != 'dns-provider')['rows']], ['app.blueprints.controller.lock-denied', '', ''])
check('page: the figures', [t['text'] for t in out['tiles']], ['1 of 1 ready', '5', '10', '660 MiB'])
check('page: the figures nobody let the caller read', [t['text'] for t in page(ALL, deploy=False)['tiles']], ['Not readable', '3', 'Not readable', 'Not readable'])
check('page: no state for a Deployment that was not read', [page(ALL, deploy=False)['state'], page(ALL, ready=0)['state'], out['state']], ['unknown', 'notReady', 'ready'])
check('page: only some definitions listed', [page(ALL, list_all=False)['complete'], 'detail' in page(ALL, list_all=False)['tiles'][1]], [False, True])
check('page: nobody uses the pool, and none the caller can read does', [page(ALL, pool='x')['presence'], page(ALL, pool='x', list_all=False)['presence']], ['gone', 'notKnown'])
check('page: who may join, and why not', {c['name']: c['lock']['textKey'].split('.')[-1] for c in out['candidates']}, {'plain-app': '', 'web-app': '', 'far-app': 'lock-remote', 'pin-app': 'lock-pinned'})
CARD = get('Card', 'card-controller-pool-members')
extra = lambda data: jq(inner(template(CARD, 'extraRefId')), data)  # noqa: E731
check('page: "Add a blueprint" is beside the title of a pool of people', [page(ALL)['held'], extra(page(ALL))], [False, 'controller-pool-add'])
check('page: and not on a pool of the installation, the ones the settings form leaves out', [(p, page(ALL + d, pool=p)['held'], extra(page(ALL + d, pool=p))) for p, d in (('pages', [page_a, guest]), ('team-pool', [flux]), ('crds', [arriving]))],
      [('pages', True, ''), ('team-pool', True, ''), ('crds', True, '')])
check('page: another pool of the installation takes nothing from this one', extra(page(ALL + [page_a])), 'controller-pool-add')
check('page: the card reads the pool', CARD['spec'].get('apiRef', {}).get('name'), 'controller-pool')
ADD = get('Form', 'controller-pool-add')
program = inner(jq(inner(template(ADD, 'actions.rest[0].payloadToOverride[2].value')), out))
check('page: adding one writes the pool, and drops scale to zero where it was on', [jq(program, {'json': {'blueprint': b}}) for b in ('demo/plain-app', 'demo/web-app')],
      [{'pool': 'providers'}, {'pool': 'providers', 'scaleToZero': None}])

# the settings a ConfigMap holds beyond the five are not kept
kept = resolve({'spec': {'api': CONTROLLER['spec']['api'], 'filter': '.config'}}, {'name': 'dns-provider', 'namespace': 'demo'}, world(ALL))
check('only the named settings leave the ConfigMap stage', sorted(json.dumps(kept).count(k) for k in ('SOMETHING_ELSE', 'must not leave')), [0, 0])

print(f'{len(failures)} failure(s)')
sys.exit(min(len(failures), 125))
