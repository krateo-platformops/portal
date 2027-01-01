#!/usr/bin/env python3
"""The declared gate (record rules 30 to 40): its strings against the examples the guard is tested with, then Register and Approve over the page's own jq.

scripts/fixtures/gate-examples.json is a copy of blueprint-rollout/tests/gate-examples.json (krateo-selfservice-blueprint), the exact record values
for chart.gate, chart.groups and chart.resource (null = the key is absent). This runs the `blueprint.gateDefs` jq of helm/blueprint-onboarding-page/templates/_onboard-gate.tpl over the MODEL each
example was built from and compares the strings byte for byte; the model is read back out of the example itself (the string parsed), then SHUFFLED
(capabilities, operations and verbs reversed) so the sort is what produces the order, never the input.

Usage: test-blueprint-gate.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(HERE, '..', 'helm', 'blueprint-onboarding-page', 'templates', '_onboard-gate.tpl')
EX = json.load(open(os.path.join(HERE, 'fixtures', 'gate-examples.json'), encoding='utf-8'))['examples']
JQ = os.environ.get('JQ', 'jq')
failures = []


def defs():
    m = re.search(r'\{\{- define "blueprint.gateDefs" -\}\}\n(.*?)\{\{- end \}\}', open(TPL, encoding='utf-8').read(), re.S)
    return m.group(1)


def jq(program, data):
    p = subprocess.run([JQ, '-c', defs() + program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def shuffled(gate):
    out = []
    for c in reversed(gate):
        c = json.loads(json.dumps(c))
        c['operations'] = [dict(o, verbs=list(reversed(o['verbs']))) for o in reversed(c['operations'])]
        c['covers'] = [dict(v, verbs=list(reversed(v['verbs']))) for v in reversed(c['covers'])]
        out.append(c)
    return out


for name, ex in EX.items():
    if not ex.get('chart.gate'):
        continue
    model = json.loads(ex['chart.gate'])
    check(f'{name}: the gate string is the example, byte for byte', jq('gateString(.)', model), ex['chart.gate'])
    check(f'{name}: and the same from a shuffled model', jq('gateString(.)', shuffled(model)), ex['chart.gate'])
    if ex.get('chart.groups'):
        groups = json.loads(ex['chart.groups'])
        check(f'{name}: the groups string is the example', jq('groupsString(.)', list(reversed(groups))), ex['chart.groups'])
    check(f'{name}: no spaces anywhere outside the values', ' ' not in re.sub(r'"(?:[^"\\]|\\.)*"', '""', ex['chart.gate']), True)
# Code point order is byte order for valid UTF-8: an upper-case name before a lower-case one, a non-ASCII one after both.
names = ['é', 'a', 'Z']
got = json.loads(jq('gateString(.)', [{'capability': n, 'acr': 'x', 'label': 'l', 'operations': [], 'covers': []} for n in names]))
check('capabilities sort by bytes (Z, a, é)', [c['capability'] for c in got], sorted(names, key=lambda s: s.encode('utf-8')))
check('and that is code point order', sorted(names, key=lambda s: s.encode('utf-8')), sorted(names))

# --- the page over the chart's own jq: Register (the resolve answer to the pin and the payload), the refusals, Approve (the payload and the view).
LEVELS = {'urn:krateo:loa:2': {'acr': 'loa2', 'group': 'step-up'}}


def render(levels=None):
    repo = os.path.dirname(HERE)
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(os.path.join(repo, 'helm', 'blueprint-onboarding-page'), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        txt = open(meta).read().replace('CHART_VERSION', '0.0.1')
        open(meta, 'w').write(txt)
        done = subprocess.run(['helm', 'template', 'rel', dst], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(done.stdout) if d}


def plain(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


def tpl(doc, data, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path:
            e = t['expression'].strip()
            return plain(e[2:-1], data)
    raise KeyError(path)


DOCS = render(LEVELS)
RR = DOCS[('RESTAction', 'blueprint-onboard-render')]
REG = DOCS[('Form', 'blueprint-register-form')]
APF = DOCS[('Form', 'blueprint-approve-form')]
URL = 'oci://registry.example.com/charts/blueprint-a'
DIGEST = 'sha256:' + '4f6c0b7e' * 8


def values_of(gate):
    """The chart's default values a gate was declared in: capabilities[].gate {label, operations}, the rules the covers."""
    caps = []
    for c in gate:
        caps.append({'name': c['capability'], 'title': 't', 'enforcement': 'acr', 'requiresAcr': c['acr'],
                     'gate': {'label': c['label'], 'operations': c['operations']},
                     'rules': [{'apiGroups': v['groups'], 'resources': v['resources'], 'verbs': v['verbs']} for v in c['covers']]})
    return {'blueprintContract': {'capabilities': caps}} if caps else {}


def resolve_answer(ex, gate, answer_has_crds=True):
    r = {'metadata': {'name': 'blueprint-a', 'version': '0.3.1', 'annotations': {}}, 'values': values_of(gate), 'valuesSchema': {'type': 'object'}, 'sandboxValuesStatus': 'none', 'digest': DIGEST}
    if answer_has_crds:
        r['plural'] = ex.get('chart.resource') or 'openstacks'
        r['crds'] = [{'group': g.split('/')[0], 'plural': g.split('/')[1], 'kind': 'K', 'scope': 'Namespaced', 'versions': ['v1']} for g in json.loads(ex.get('chart.groups') or '[]')]
        r['crds'].append({'group': 'composition.krateo.io', 'plural': r['plural'], 'kind': 'K', 'scope': 'Namespaced', 'versions': ['v1']})
    return r


def reg_data(st):
    v = tpl(REG, st, 'actions.rest[0].payloadToOverride[0].value')
    return plain(v.strip()[2:-1], {'json': {'contractV2': False}})


def register_state(r):
    return plain(RR['spec']['filter'], {'username': 'admin-a', 'url': URL, 'version': '0.3.1', 'resolve': r, 'approverSettings': {'kind': 'ConfigMap', 'data': {'gatedActionLevels': json.dumps(list(LEVELS))}}})


for name, ex in EX.items():
    if 'approved.gate' in ex:
        continue
    gate = json.loads(ex['chart.gate']) if ex.get('chart.gate') else []
    st = register_state(resolve_answer(ex, gate))
    pin = st['pin']
    check(f'{name}: Register pins the gate string of the example', pin.get('gate'), ex.get('chart.gate') or '')
    check(f'{name}: and the resource', pin.get('resource'), ex.get('chart.resource') or '')
    check(f'{name}: and the groups', pin.get('groups'), ex.get('chart.groups') or '')
    data = reg_data(st)
    for k in ('chart.gate', 'chart.resource', 'chart.groups'):
        if ex.get(k):
            check(f'{name}: the payload carries {k}, the example', data.get(k), ex[k])
        else:
            check(f'{name}: the payload has no {k} key at all', k in data, False)
    # a render service that answers without plural or crds (an older one)
    old = register_state(resolve_answer(ex, gate, answer_has_crds=False))
    if gate:
        check(f'{name}: an older render service with a gated chart: refused, nothing pinned', (old['state'], old['pin']), ('failed', None))
        check(f'{name}: the sentence says the service is older', 'older version' in old['failure']['summary'], True)
    else:
        check(f'{name}: an older render service with a chart that has no gate registers as before', (old['state'], 'chart.gate' in reg_data(old)), ('resolved', False))

# the refusals: each rule the page checks first, one sentence
base = EX['severalCapabilities']
bgate = json.loads(base['chart.gate'])


# the platform's levels could not be read: the note names only the level NUMBERS, never the raw technical name; a level that is not in the known form is left out, and no number means no note
def unread_pin(acrs):
    g = copy.deepcopy(json.loads(base['chart.gate']))
    for c, a in zip(g, acrs):
        c['acr'] = a
    return plain(RR['spec']['filter'], {'username': 'admin-a', 'url': URL, 'version': '0.3.1', 'resolve': resolve_answer(base, g)})['pin'] or {}


two = unread_pin(['urn:krateo:loa:3', 'urn:krateo:loa:2']).get('gateNote') or {}
check('levels unread: the note names the level numbers, ascending, as digits', (two.get('params'), two.get('key')), ({'levels': '2, 3'}, 'app.blueprint-onboarding.register.gate-levels-unknown'))
check('levels unread: the English sentence names no raw level', two.get('text', '').startswith('Whether sign-in level 2, 3 is set up') and 'urn:' not in two.get('text', ''), True)
check('levels unread, a level not in the known form beside a known one: only the number', (unread_pin(['urn:krateo:loa:2', 'custom-level']).get('gateNote') or {}).get('params'), {'levels': '2'})
check('levels unread, no level in the known form: no note rather than the raw name', unread_pin(['custom-a', 'custom-b']).get('gateNote'), None)


def refused(mutate, ex=base, levels=None):
    g = copy.deepcopy(json.loads(ex['chart.gate']))
    e = dict(ex)
    mutate(g, e)
    st = register_state(resolve_answer(e, g))
    return (st['state'], (st.get('failure') or {}).get('summary', ''))


def case(label, mutate, words):
    state, summary = refused(mutate)
    check(f'refused: {label}', state, 'failed')
    check(f'refused: {label}: the sentence says it ({summary[:90]!r})', all(w in summary for w in words), True)


case('a label with a semicolon (rule 30)', lambda g, e: g[0].__setitem__('label', 'a;b'), ['label'])
case('a label of 161 characters (rule 30)', lambda g, e: g[0].__setitem__('label', 'x' * 161), ['label'])
case('a label with a double quote', lambda g, e: g[0].__setitem__('label', 'say "no"'), ['label'])
case('a label with a backslash', lambda g, e: g[0].__setitem__('label', 'a\\b'), ['label'])
case('a label with a line break', lambda g, e: g[0].__setitem__('label', 'a\nb'), ['label'])
case('the core group (rule 32)', lambda g, e: (g[0]['operations'].__setitem__(0, {'group': '', 'resource': 'secrets', 'verbs': ['delete']})), ['core group'])
case('rbac.authorization.k8s.io (rule 32)', lambda g, e: g[0]['operations'].__setitem__(0, {'group': 'rbac.authorization.k8s.io', 'resource': 'roles', 'verbs': ['delete']}), ['rbac.authorization.k8s.io'])
case('a star in a resource (rule 32)', lambda g, e: g[0]['operations'].__setitem__(0, {'group': 'composition.krateo.io', 'resource': '*', 'verbs': ['delete']}), ['*'])
case('a read verb (rule 33)', lambda g, e: g[0]['operations'][0].__setitem__('verbs', ['get']), ['only the verbs'])
case('a level the platform does not have (rule 34)', lambda g, e: g[0].__setitem__('acr', 'urn:x:loa:9'), ['is not set up on this platform'])
case('another blueprint kind (rule 35)', lambda g, e: g[0]['operations'].__setitem__(0, {'group': 'composition.krateo.io', 'resource': 'otherthings', 'verbs': ['delete']}), ['neither its own kind'])
case('a CRD the chart does not ship (rule 35)', lambda g, e: g[0]['operations'].__setitem__(0, {'group': 'stranger.example.io', 'resource': 'things', 'verbs': ['delete']}), ['neither its own kind'])
case('an operation the capability does not grant (rule 39)', lambda g, e: g[0]['covers'].__setitem__(0, {'groups': ['composition.krateo.io'], 'resources': ['openstacks'], 'verbs': ['get']}), ['does not grant'])
case('a resource that is not lower case (rule 40)', lambda g, e: e.__setitem__('chart.resource', 'OpenStacks'), ['lowercase letters and digits'])
# a gate on a subresource of the own kind is allowed; a star cover covers it; the same group with another plural is another kind
ok = lambda m, ex=base: refused(m, ex)[0]  # noqa: E731
check('allowed: a subresource of the own kind covered by <resource>/*', ok(lambda g, e: (g[0]['operations'].__setitem__(0, {'group': 'composition.krateo.io', 'resource': 'openstacks/status', 'verbs': ['patch']}), g[0]['covers'].__setitem__(0, {'groups': ['composition.krateo.io'], 'resources': ['openstacks/*'], 'verbs': ['*']}))), 'resolved')
# this portal knows no level at all
no_levels = plain(RR['spec']['filter'], {'username': 'admin-a', 'url': URL, 'version': '0.3.1', 'resolve': resolve_answer(base, bgate), 'approverSettings': {'kind': 'ConfigMap', 'data': {'gatedActionLevels': '[]'}}})
check('no level set up on this portal: refused with the sentence naming the level', (no_levels['state'], 'is not set up on this platform' in no_levels['failure']['summary']), ('failed', True))

# --- Approve: the payload carries the record's gate, groups and resource, or null for a removal
A = importlib.util.module_from_spec(importlib.util.spec_from_file_location('approve_t', os.path.join(HERE, 'test-blueprint-approve.py')))
A.__spec__.loader.exec_module(A)
A_FORM = A.DOCS[('Form', 'blueprint-approve-form')]
A_FACTS = A.DOCS[('Descriptions', 'blueprint-approve-facts')]


def approval(extra=None, approved=None):
    return A.state(record=A.rec(extra=extra, approved=approved))


def appr(extra=None, approved=None):
    s = approval(extra, approved)
    return s, A.tpl(A_FORM, s, 'actions.rest[0].payload')['data']


sev = {k: v for k, v in EX['severalCapabilities'].items()}
s, data = appr(extra=sev)
for k in ('chart.gate', 'chart.resource', 'chart.groups'):
    check(f'Approve writes approved.{k[6:]}, byte for byte the record', data.get('approved.' + k[6:]), sev[k])
none_s, data = appr()
check('Approve with no gate on either side: none of the three keys', [k for k in data if k.startswith('approved.') and k.split('.')[1] in ('gate', 'groups', 'resource')], [])
nv = EX['newVersionWithoutGate']
s, data = appr(extra={}, approved={'approved.version': '1.4.2', 'approved.digest': A.D1, 'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z', 'approved.metering': 'host', 'approved.gate': nv['approved.gate'], 'approved.resource': nv['approved.resource']})
check('a new version without a gate after an approval with one: approved.gate and approved.resource are null (a merge-patch delete)', (data.get('approved.gate', 'ABSENT'), data.get('approved.resource', 'ABSENT'), 'approved.groups' in data), (None, None, False))
d = s['approval']['gateDiff']
d = s['approval']['gateDiff']
GTAB = A.DOCS[('Table', 'blueprint-gate-table')]
K = 'app.blueprint-onboarding.approve.'
gs, _ = appr(extra=sev)
rows2 = A.tpl(GTAB, gs, 'dataSource')
check('first submission, no approved version: the table has no "compared" column and no row carries one', (A.tpl(GTAB, gs, 'columns') and [c['valueKey'] for c in A.tpl(GTAB, gs, 'columns')], all(c['valueKey'] != 'diff' for r in rows2 for c in r)), (['action', 'confirm', 'protects', 'grants'], True))
check('the removed gate is a "Removed" row in the compared column', [c['stringValueKey'] for r in A.tpl(GTAB, s, 'dataSource') for c in r if c['valueKey'] == 'diff'], [K + 'gate-diff-removed'] * len(A.tpl(GTAB, s, 'dataSource')))
check('the view says the gate was removed, as weakening', (d['weakened'], [x['label'] for x in d['shown']]), (True, ['Removed']))
s2, _ = appr(extra=sev, approved={'approved.version': '1.4.2', 'approved.digest': A.D1, 'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z', 'approved.metering': 'host', 'approved.gate': sev['chart.gate'], 'approved.resource': sev['chart.resource'], 'approved.groups': sev['chart.groups']})
check('the same gate as approved: no difference box', s2['approval']['gateDiff'], None)
g2 = json.loads(sev['chart.gate']); g2[0]['operations'][0]['verbs'] = ['delete', 'patch']
g2s = jq('gateString(.)', g2)
s3, _ = appr(extra={**sev, 'chart.gate': g2s}, approved={'approved.version': '1.4.2', 'approved.digest': A.D1, 'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z', 'approved.metering': 'host', 'approved.gate': sev['chart.gate'], 'approved.resource': sev['chart.resource'], 'approved.groups': sev['chart.groups']})
check('a changed operation: the view says Changed', [x['label'] for x in s3['approval']['gateDiff']['shown']], ['Changed'])


# --- New version: the critical actions the new chart declares are written with the submission, and Approve compares them with the approved ones
NEWD = 'sha256:' + '9a1d3c5f' * 8
APPROVED = {'approved.version': '1.4.2', 'approved.digest': A.D1, 'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z', 'approved.metering': 'host',
            'approved.gate': sev['chart.gate'], 'approved.resource': sev['chart.resource'], 'approved.groups': sev['chart.groups']}
THREE = ('chart.gate', 'chart.resource', 'chart.groups')


NVF_ = DOCS[('Alert', 'blueprint-newversion-failed')]
refs_gate = lambda st: [x['resourceRefId'] for x in A.tpl(A.DOCS[('Card', 'blueprint-onboard-approve')], st, 'items') if x['resourceRefId'].startswith('blueprint-gate-')]  # noqa: E731


def new_version(gate, answer_has_crds=True, mutate=None):
    rec = A.rec(extra=sev, approved=APPROVED)
    rec['data']['chart.url'] = URL
    r = resolve_answer(sev, gate, answer_has_crds)
    r['digest'] = NEWD
    if mutate:
        mutate(r)
    out = plain(RR['spec']['filter'], {'username': 'admin-a', 'name': rec['metadata']['name'][len('blueprint-record-'):], 'version': '9.9.9', 'record': rec, 'resolveUpdate': r,
                                       'approverSettings': {'kind': 'ConfigMap', 'data': {'gatedActionLevels': json.dumps(list(LEVELS))}}})
    return rec, out['update']


def approve_after(rec, submit):
    data = {k: v for k, v in {**rec['data'], **submit}.items() if v is not None}
    st = A.state(record=dict(rec, data=data), settings={'approverGroups': '["admins"]'})
    return [c['stringValueKey'] for r in A.tpl(GTAB, st, 'dataSource') for c in r if c['valueKey'] == 'diff' and c.get('stringValueKey')]  # an action's further rows carry an empty cell


same = json.loads(sev['chart.gate'])
rec, up = new_version(same)
check('new version with the same critical actions: the three keys are written, byte for byte', [up['submit'].get(k, 'ABSENT') for k in THREE], [sev[k] for k in THREE])
tags = approve_after(rec, up['submit'])
check('and Approve then shows them Unchanged, none Removed', (bool(tags), set(tags)), (True, {K + 'gate-diff-same'}))
changed = json.loads(sev['chart.gate'])
changed[0]['operations'][0]['verbs'] = ['delete', 'patch']
changed[0]['covers'][0]['verbs'] = ['delete', 'get', 'list', 'patch']
rec, up = new_version(changed)
tags = approve_after(rec, up['submit'])
check('new version with a changed action: Approve shows Changed, none Removed', (K + 'gate-diff-changed' in tags, K + 'gate-diff-removed' in tags), (True, False))
rec, up = new_version([], mutate=lambda r: r.update(crds=[]))
check('new version whose chart declares no critical actions: the three keys are written null', [up['submit'].get(k, 'ABSENT') for k in THREE], [None, None, None])
check('and Approve then shows them as Removed', set(approve_after(rec, up['submit'])), {K + 'gate-diff-removed'})


# --- a version without critical actions says so (rule 74): `[]` where the guard wants it said (its settings carry the key activeRules), the key removed where the guard is older, nothing sent where the settings
#     could not be read. The whole line: approve, withdraw, approve, declare again.
UNREAD_KEY = 'app.blueprint-onboarding.newversion.no-actions-unread'
APPR = {'approverGroups': '["admins"]', 'gatedActionLevels': json.dumps(list(LEVELS))}
OLDGUARD, NEWGUARD = APPR, {**APPR, 'activeRules': '[]'}


def submit_on(settings, gate, data=None, digest=NEWD, version='9.9.9', error=None):
    """-> (the record's data before, `update`): New version over a record holding `data` (default: an approved version with critical actions)."""
    rec = A.rec(extra=sev, approved=APPROVED)
    if data is not None:
        rec['data'] = data
    rec['data']['chart.url'] = URL
    r = resolve_answer(sev, gate)
    r['digest'] = digest
    d = {'username': 'admin-a', 'name': rec['metadata']['name'][len('blueprint-record-'):], 'version': version, 'record': rec, 'resolveUpdate': r}
    if settings is not None:
        d['approverSettings'] = {'kind': 'ConfigMap', 'data': settings}
    if error is not None:
        d['approverSettingsError'] = error
    return rec['data'], plain(RR['spec']['filter'], d)['update']


def merged(data, patch):
    return {k: v for k, v in {**data, **patch}.items() if v is not None}


def approve_on(data, settings):
    st = A.state(record=A.CMAP(data) | {'metadata': {'name': 'blueprint-record-' + A.NAME, 'namespace': A.RECORDS}}, settings=settings)
    return st, A.tpl(A_FORM, st, 'actions.rest[0].payload')['data']


NAMES3 = ('gate', 'resource', 'groups')
rows_of = lambda st: [c['stringValueKey'] for r in A.tpl(GTAB, st, 'dataSource') for c in r if c['valueKey'] == 'diff' and c.get('stringValueKey')]  # noqa: E731
for label, settings, said in (('a guard with rule 74', NEWGUARD, '[]'), ('an earlier guard', OLDGUARD, None)):
    before, up = submit_on(settings, [])
    check(f'{label}, a version without critical actions: chart.gate says so, resource and groups go', (up['state'], [up['submit'].get(k, 'ABSENT') for k in THREE]), ('resolved', [said, None, None]))
    data = merged(before, up['submit'])
    st, pay = approve_on(data, settings)
    check(f'{label}, Approve shows the actions as Removed and does not say the version declares any', (set(rows_of(st)), st['approval']['declaredGate']['declared'], st['approval']['declaredGate']['warn']['removed'] > 0), ({K + 'gate-diff-removed'}, False, True))
    check(f'{label}, Approve carries what the submission says', [pay.get('approved.' + n, 'ABSENT') for n in NAMES3], [said, None, None])
    data = merged(data, pay)
    st, _ = approve_on(merged(data, {'chart.version': '9.9.10', 'chart.digest': 'sha256:' + '7b' * 32}), settings)
    check(f'{label}, once approved: no row, no warning, no difference', (rows_of(st), st['approval']['gateDiff'], refs_gate(st)), ([], None, []))
    _, up = submit_on(settings, [], data=dict(data), digest='sha256:' + '8c' * 32, version='9.9.11')
    check(f'{label}, one more version without: none was approved, so the key is not there', up['submit'].get('chart.gate'), None)
    _, up = submit_on(settings, same, data=dict(data), digest='sha256:' + '8c' * 32, version='9.9.11')
    check(f'{label}, a version that declares them again: written as declared', [up['submit'].get(k) for k in THREE], [sev[k] for k in THREE])
    st, pay = approve_on(merged(data, up['submit']), settings)
    check(f'{label}, and Approve shows them as New', (set(rows_of(st)), pay['approved.gate']), ({K + 'gate-diff-added'}, sev['chart.gate']))
FORBID = [{'code': 403, 'message': 'forbidden'}]
for label, error in (('the settings are refused to the caller', FORBID), ('the settings did not answer', [{'message': 'connection refused'}])):
    _, up = submit_on(None, [], error=error)
    f = up['failure'] or {}
    check(f'{label}: nothing to submit, and the page says why, by key', (up['state'], up['submit'], f.get('summaryKey'), tpl(NVF_, {'update': up}, 'descriptionKey'), tpl(NVF_, {'update': up}, 'details')), ('failed', None, UNREAD_KEY, UNREAD_KEY, ''))
    _, up = submit_on(None, same, error=error)
    check(f'{label}, but the version declares its actions: submitted', (up['state'], up['submit']['chart.gate']), ('resolved', sev['chart.gate']))
    _, up = submit_on(None, [], data={k: v for k, v in A.rec(approved={k: v for k, v in APPROVED.items() if k.split('.')[1] not in NAMES3})['data'].items()}, error=error)
    check(f'{label}, but no action was approved: submitted, without the key', (up['state'], 'chart.gate' in up['submit']), ('resolved', False))
    _, up = submit_on(None, [], digest=A.D1, error=error)
    check(f'{label}, the digest already submitted: still "nothing to submit"', up['state'], 'same')
bad = copy.deepcopy(same)
bad[0]['label'] = 'a;b'
rec, up = new_version(bad)
f = up['failure'] or {}
check('new version with a bad declaration: nothing to submit, the existing words and key', (up['state'], up['submit'], f.get('title'), f.get('summaryKey')),
      ('failed', None, 'The chart declares a gate that is not valid', 'app.blueprint-onboarding.refuse.gate-label'))
NVF = DOCS[('Alert', 'blueprint-newversion-failed')]
check('the failed line says the refusal by its key, with its params', (tpl(NVF, {'update': up}, 'descriptionKey'), tpl(NVF, {'update': up}, 'descriptionParams')), ('app.blueprint-onboarding.refuse.gate-label', f.get('summaryParams')))
rec, up = new_version(same, answer_has_crds=False)
check('new version, an older render service: refused, nothing to submit', (up['state'], up['submit'], (up['failure'] or {}).get('summaryKey')), ('failed', None, 'app.blueprint-onboarding.refuse.gate-service-old'))


# What the person reads on the failed line: the alert's text in their language when the catalog has its key, else the English beside it, then the details
CATALOG = {
    'en': {'app.blueprint-onboarding.newversion.failed-body': 'Nothing was submitted. Check the version, then try again.',
           'app.blueprint-onboarding.refuse.title-gate': 'The chart declares a gate that is not valid'},
    'it': {'app.blueprint-onboarding.newversion.failed-body': 'Non è stato inviato nulla. Controlla la versione e riprova.',
           'app.blueprint-onboarding.refuse.title-gate': 'Il chart dichiara un gate non valido'},
}


def person(up, lang):
    data = {'update': up}
    key = tpl(NVF, data, 'descriptionKey')
    return (CATALOG[lang].get(key) or tpl(NVF, data, 'description'), tpl(NVF, data, 'details'))


def lookup_failed():
    rec = A.rec(extra=sev, approved=APPROVED)
    rec['data']['chart.url'] = URL
    out = plain(RR['spec']['filter'], {'username': 'admin-a', 'name': rec['metadata']['name'][len('blueprint-record-'):], 'version': '9.9.9', 'record': rec,
                                       'resolveUpdateError': [{'message': 'connection refused'}]})
    return out['update']


check('the alert has no static key to cover the computed text', 'descriptionKey' in NVF['spec']['widgetData'], False)
refused = new_version(same, mutate=lambda r: r['values']['blueprintContract'].__setitem__('capabilities', 'x'))[1]
novalues = new_version(same, mutate=lambda r: r.pop('values'))[1]
for lang, generic, gate in (('en', CATALOG['en']['app.blueprint-onboarding.newversion.failed-body'], 'The chart declares a gate that is not valid'),
                            ('it', CATALOG['it']['app.blueprint-onboarding.newversion.failed-body'], 'Il chart dichiara un gate non valido')):
    read = [person(refused, lang), person(novalues, lang), person(lookup_failed(), lang)]
    check(f'{lang}, a bad declaration: its own sentence', read[0][0], gate)
    check(f'{lang}, unreadable values: the general line, then why', (read[1][0], "values couldn't be read" in read[1][1]), (generic, True))
    check(f'{lang}, the look-up failed: the general line, then why', (read[2][0], read[2][1].startswith('The chart could not be resolved: ') and "values couldn't be read" not in read[2][1]), (generic, True))
    print(f'READ {lang}: ' + ' | '.join(f'{d} [{x}]' for d, x in read))
    check(f'{lang}: three different things to read', len(set(read)), 3)
rec, up = new_version([], mutate=lambda r: r.update(values={}, crds=[]))
check('values {} and no gate: New version is resolved, with the new digest to submit', (up['state'], up['submit'].get('chart.digest')), ('resolved', NEWD))


# A declaration that cannot be read is refused
def unreadable(label, mutate, key=None):
    rec, up = new_version(same, mutate=mutate)
    check(f'new version, {label}: nothing is submitted', (up['state'], up['submit']), ('failed', None))
    if key:
        check(f'new version, {label}: the sentence', (up['failure'] or {}).get('summaryKey'), key)


BADKEY = 'app.blueprint-onboarding.refuse.title-gate'
unreadable('no values in the answer', lambda r: r.pop('values'))
unreadable('values cut off (a string)', lambda r: r.__setitem__('values', '{"blueprintContract":'))
unreadable('values null', lambda r: r.__setitem__('values', None))
rec, up = new_version(same, mutate=lambda r: r.pop('values'))
check('values not in the answer: the words say what to do', (up['failure'] or {}).get('detail'), "The chart's values couldn't be read, so nothing was submitted. Try again; if it stays like this, check the chart's values.yaml.")
rec, up = new_version(same, mutate=lambda r: r.__setitem__('values', {}))
check('an empty values object is a chart that declares nothing: submitted, the three keys null', (up['state'], [up['submit'].get(k, 'ABSENT') for k in THREE]), ('resolved', [None, None, None]))


def levels_unread(settings):
    rec = A.rec(extra=sev, approved=APPROVED)
    rec['data']['chart.url'] = URL
    r = resolve_answer(sev, same)
    r['digest'] = NEWD
    d = {'username': 'admin-a', 'name': rec['metadata']['name'][len('blueprint-record-'):], 'version': '9.9.9', 'record': rec, 'resolveUpdate': r}
    if settings is not None:
        d['approverSettings'] = settings
    return plain(RR['spec']['filter'], d)['update']


for label, settings in (('not read', None), ('without levels', {'kind': 'ConfigMap', 'data': {}}), ('levels not a list', {'kind': 'ConfigMap', 'data': {'gatedActionLevels': '{'}})):
    up = levels_unread(settings)
    check(f'approver settings {label}: as at Register, the level is not checked here and the critical actions are written (the guard checks the level)', (up['state'], up['submit'].get('chart.gate')), ('resolved', sev['chart.gate']))
BAD = {'blueprintContract is a string': {'blueprintContract': 'x'}, 'capabilities is a map': {'blueprintContract': {'capabilities': {'a': 1}}},
       'a capability is a string': {'blueprintContract': {'capabilities': ['a']}}, 'gate is a string': {'blueprintContract': {'capabilities': [{'name': 'a', 'gate': 'x'}]}},
       'operations is a map': {'blueprintContract': {'capabilities': [{'name': 'a', 'gate': {'label': 'l', 'operations': {}}}]}},
       'one operation is a string': {'blueprintContract': {'capabilities': [{'name': 'a', 'gate': {'label': 'l', 'operations': ['x']}}]}}}
for label, values in BAD.items():
    unreadable(label, lambda r, v=values: r.__setitem__('values', v), BADKEY)
    r = resolve_answer(sev, same)
    r['values'] = values
    st = register_state(r)
    check(f'Register, {label}: refused, nothing pinned', (st['state'], st['pin'], (st.get('failure') or {}).get('summaryKey')), ('failed', None, BADKEY))
r = resolve_answer(sev, same)
del r['values']
st = register_state(r)
check('Register, no values in the answer: refused, nothing pinned', (st['state'], st['pin']), ('failed', None))

# chart.groups only when an action names a kind the chart ships; Register and New version agree
own = copy.deepcopy(same)
for c in own:
    c['operations'] = [o for o in c['operations'] if o['group'] == 'composition.krateo.io'] or c['operations'][:1]
rec, up = new_version(own)
check('new version, no action names a shipped kind: chart.groups is removed', up['submit'].get('chart.groups', 'ABSENT'), None)
st = register_state(resolve_answer(sev, own))
check('Register, the same: no chart.groups', ('chart.groups' in reg_data(st), st['pin']['gate'] != ''), (False, True))

# Approve after New version writes approved.gate byte for byte the chart.gate that was submitted
rec, up = new_version(changed)
data = {k: v for k, v in {**rec['data'], **up['submit']}.items() if v is not None}
payload = A.tpl(A_FORM, A.state(record=dict(rec, data=data), settings={'approverGroups': '["admins"]'}), 'actions.rest[0].payload')['data']
check('approved.gate is chart.gate, byte for byte', (payload.get('approved.gate'), payload.get('approved.gate') != sev['chart.gate']), (up['submit']['chart.gate'], True))
check('the submission says who: chart.by is the caller (chart.at is stamped by the Form)', up['submit']['chart.by'], 'admin-a')


# --- the Critical actions table (Approve): one row per action AND per protected resource, the heading counts ACTIONS, the exceptions are tags
GHEAD = A.DOCS[('Paragraph', 'blueprint-gate-title')]
GWARN = A.DOCS[('Alert', 'blueprint-gate-warn')]
GCARD = A.DOCS[('Card', 'blueprint-onboard-approve')]
L2, L3 = 'urn:krateo:loa:2', 'urn:krateo:loa:3'


def gate_state(gate, levels='UNREAD', approved_gate=None):
    ex = {**sev, 'chart.gate': jq('gateString(.)', gate)}
    ap = None
    if approved_gate is not None:
        ap = {'approved.version': '1.4.2', 'approved.digest': 'sha256:' + '9a' * 32, 'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z', 'approved.metering': 'host', 'approved.gate': jq('gateString(.)', approved_gate), 'approved.resource': sev['chart.resource'], 'approved.groups': sev['chart.groups']}
    st = {'approverGroups': '["admins"]'}
    if levels != 'UNREAD':
        st['gatedActionLevels'] = json.dumps(levels)
    return A.state(record=A.rec(extra=ex, approved=ap), settings=st)


def cap(name, acr, resources):
    return {'capability': name, 'acr': acr, 'label': 'Label of ' + name, 'operations': [{'group': 'composition.krateo.io', 'resource': r, 'verbs': ['delete']} for r in resources],
            'covers': [{'groups': ['composition.krateo.io'], 'resources': [r], 'verbs': ['delete', 'get']} for r in resources]}


def cells(row):
    return {c['valueKey']: c for c in row}


def refs(st):
    return [x['resourceRefId'] for x in A.tpl(GCARD, st, 'items') if x['resourceRefId'].startswith('blueprint-gate-')]


two = gate_state([cap('alpha', L2, ['openstacks', 'openstacks/status'])], levels=[L2], approved_gate=[cap('alpha', L2, ['openstacks', 'openstacks/status'])])
rows = A.tpl(GTAB, two, 'dataSource')
check('one action with two protected resources: two rows, the action named once', ([r[0]['stringValue'] for r in map(list, rows)], len(rows)), (['Label of alpha', ''], 2))
check('one action with two protected resources: the heading counts ACTIONS (1), not rows (2)', A.tpl(GHEAD, two, 'textParams'), {'count': 1})
check('the same gate as approved, levels set up: an "Unchanged" tag and no tag on the level, no warning', (cells(rows[0])['diff']['stringValueKey'], cells(rows[0])['confirm'].get('kind'), refs(two)), (K + 'gate-diff-same', 'jsonSchemaType', ['blueprint-gate-title', 'blueprint-gate-table']))
check('the level reads "Level 2" by key, kind n', (cells(rows[0])['confirm']['stringValueKey'], cells(rows[0])['confirm']['stringValueParams']), (K + 'gate-level', {'kind': 'n', 'value': '2'}))
unread = gate_state([cap('alpha', L2, ['openstacks'])], levels='UNREAD')
r0 = cells(A.tpl(GTAB, unread, 'dataSource')[0])['confirm']
check('levels unread: a gray tag "cannot be checked", and ONE yellow notice that says so', (r0['kind'], r0['color'], r0['stringValueKey'], refs(unread)[0], A.tpl(GWARN, unread, 'descriptionParams')['unknown']), ('tag', 'gray', K + 'gate-level-unknown', 'blueprint-gate-warn', 1))
notset = gate_state([cap('alpha', L3, ['openstacks'])], levels=[L2])
r0 = cells(A.tpl(GTAB, notset, 'dataSource')[0])['confirm']
check('level not set up: an orange tag, the notice counts it', (r0['kind'], r0['color'], r0['stringValueKey'], A.tpl(GWARN, notset, 'descriptionParams')['unset']), ('tag', 'orange', K + 'gate-level-unset', 1))
nonloa = gate_state([cap('alpha', 'urn:example:strong', ['openstacks'])], levels=['urn:example:strong'])
r0 = cells(A.tpl(GTAB, nonloa, 'dataSource')[0])
check('a level that does not end in :loa:<n>: the identifier as it is, kind id, and no level code under the action', (r0['confirm']['stringValueParams'], r0['action'].get('secondaryText')), ({'kind': 'id', 'value': 'urn:example:strong'}, 'alpha'))
check('the weight is the same for every level: no level cell carries a second text', [('secondaryText' in cells(r)['confirm']) for r in A.tpl(GTAB, notset, 'dataSource') + A.tpl(GTAB, nonloa, 'dataSource')], [False, False])
none = A.state(record=A.rec(extra={}), settings={'approverGroups': '["admins"]'})
check('no critical actions at all: no heading, no table, no notice', (refs(none), A.tpl(GHEAD, none, 'textParams')), ([], {'count': 0}))
first = gate_state([cap('alpha', L2, ['openstacks'])], levels=[L2])
check('first version ever: no compared column and no diff cell; nothing is called New or Unchanged', ([c['valueKey'] for c in A.tpl(GTAB, first, 'columns')], [list(cells(r)) for r in A.tpl(GTAB, first, 'dataSource')]), (['action', 'confirm', 'protects', 'grants'], [['action', 'confirm', 'protects', 'grants']]))

# the roles allow every operation: say what IS protected (the short list), never a long list that gets cut; named verbs stay a list
allw = cap('alpha', L2, ['openstacks']); allw['covers'] = [{'groups': ['composition.krateo.io'], 'resources': ['openstacks'], 'verbs': ['*']}]
r_all = cells(A.tpl(GTAB, gate_state([allw], levels=[L2]), 'dataSource')[0])['grants']
check('roles allow every operation: "everything except <what is protected>", by key', (r_all['secondaryTextKey'], r_all['secondaryTextParams']['delete'], r_all['secondaryText']), (K + 'gate-open-except', '1', 'Not protected: everything except delete'))
named = cap('alpha', L2, ['openstacks']); named['covers'] = [{'groups': ['composition.krateo.io'], 'resources': ['openstacks'], 'verbs': ['delete', 'patch', 'update']}]
r_nm = cells(A.tpl(GTAB, gate_state([named], levels=[L2]), 'dataSource')[0])['grants']
check('roles allow named writes the gate does not protect: they stay a list, by key', (r_nm['secondaryTextKey'], r_nm['secondaryText']), (K + 'gate-open', 'Not protected: update, patch'))


# --- every refusal has a key that is in the request (fixtures/blueprint-refuse-keys.json is the table of keys request 156), and its params are complete
KEYS = json.load(open(os.path.join(HERE, 'fixtures', 'blueprint-refuse-keys.json'), encoding='utf-8'))
PRE = 'app.blueprint-onboarding.refuse.'
seen = {}


def refusal_of(values=None, resolve_mut=None, gate_ex=base):
    gate = copy.deepcopy(json.loads(gate_ex['chart.gate']))
    r = resolve_answer(gate_ex, gate)
    if values is not None:
        r['values'] = values
    if resolve_mut:
        resolve_mut(r)
    st = register_state(r)
    f = st.get('failure') or {}
    return st['state'], f


def usage_values(metrics, serviceContract=None):
    v = {'blueprintContract': {'usage': {'metrics': metrics}}}
    if serviceContract:
        v['serviceContract'] = serviceContract
    return v


def take(label, values=None, resolve_mut=None, ex=base):
    state, f = refusal_of(values, resolve_mut, ex)
    check(f'key: {label}: refused', state, 'failed')
    k = f.get('summaryKey')
    check(f'key: {label}: the failure has a key and the title has one', (bool(k), bool(f.get('titleKey'))), (True, True))
    if not k:
        return
    seen[k] = f.get('summaryParams')
    check(f'key: {label}: {k} is in the request', k in KEYS, True)
    if k in KEYS:
        want = set(KEYS[k]['params'])
        check(f'key: {label}: the params are the ones the request lists', set((f.get('summaryParams') or {}).keys()), want)
        for lang in ('en', 'it'):
            used = set(re.findall(r'\{(\w+)[,}]', KEYS[k][lang]))
            check(f'key: {label}: the {lang} text uses only listed params, and all of them', used, want)


def met(r):
    r['metadata']['annotations'] = {'krateo.io/metering': 'bogus'}


m1 = {'name': 'a.b', 'unit': 'GiB', 'kind': 'gauge'}
take('metering', resolve_mut=met)
take('usage: not a list', values={'blueprintContract': {'usage': {'metrics': 'x'}}})
take('usage: not an object', values=usage_values(['x']))
take('usage: name required', values=usage_values([{'unit': 'GiB', 'kind': 'gauge'}]))
take('usage: name format', values=usage_values([{'name': 'Bad Name', 'unit': 'GiB', 'kind': 'gauge'}]))
take('usage: unit required', values=usage_values([{'name': 'a.b', 'kind': 'gauge'}]))
take('usage: kind invalid', values=usage_values([{'name': 'a.b', 'unit': 'GiB', 'kind': 'x'}]))
take('usage: none', values=usage_values([]))
take('usage: too many', values=usage_values([{'name': f'm{i}', 'unit': 'GiB', 'kind': 'gauge'} for i in range(201)]))
take('usage: name too long', values=usage_values([{'name': 'a' * 129, 'unit': 'GiB', 'kind': 'gauge'}]))
take('usage: unit format', values=usage_values([{'name': 'a.b', 'unit': 'bad unit!', 'kind': 'gauge'}]))
take('usage: name twice', values=usage_values([m1, dict(m1)]))
take('usage: both contracts', values=usage_values([m1], serviceContract={'usage': {'metrics': [m1]}}))
take('gate: older render service', resolve_mut=lambda r: (r.pop('plural'), r.pop('crds')))
take('gate: resource format', resolve_mut=lambda r: r.__setitem__('plural', 'OpenStacks'))
take('gate: groups count', resolve_mut=lambda r: r['crds'].extend({'group': f'g{i}.example.io', 'plural': 'things'} for i in range(101)))


def gmut(fn):
    def run(r):
        g = copy.deepcopy(json.loads(base['chart.gate']))
        fn(g)
        r['values'] = values_of(g)
    return run


take('gate: capabilities count', resolve_mut=gmut(lambda g: g.extend({**copy.deepcopy(g[0]), 'capability': f'c{i}'} for i in range(60))))
take('gate: unnamed capability', resolve_mut=gmut(lambda g: g[0].__setitem__('capability', '')))
take('gate: label', resolve_mut=gmut(lambda g: g[0].__setitem__('label', 'a;b')))
take('gate: level', resolve_mut=gmut(lambda g: g[0].__setitem__('acr', 'urn:x:loa:9')))
take('gate: no operations', resolve_mut=gmut(lambda g: g[0].__setitem__('operations', [])))
take('gate: operation twice', resolve_mut=gmut(lambda g: g[0]['operations'].append(dict(g[0]['operations'][0]))))
take('gate: no covers', resolve_mut=gmut(lambda g: g[0].__setitem__('covers', [])))
take('gate: forbidden group', resolve_mut=gmut(lambda g: g[0]['operations'].__setitem__(0, {'group': '', 'resource': 'secrets', 'verbs': ['delete']})))
take('gate: a declaration that cannot be read', resolve_mut=lambda r: r['values']['blueprintContract'].__setitem__('capabilities', 'x'))
take('gate: no verbs', resolve_mut=gmut(lambda g: g[0]['operations'][0].__setitem__('verbs', [])))
take('gate: illegal verb', resolve_mut=gmut(lambda g: g[0]['operations'][0].__setitem__('verbs', ['get'])))
take('gate: outside', resolve_mut=gmut(lambda g: g[0]['operations'].__setitem__(0, {'group': 'stranger.example.io', 'resource': 'things', 'verbs': ['delete']})))
take('gate: uncovered', resolve_mut=gmut(lambda g: g[0]['covers'].__setitem__(0, {'groups': ['composition.krateo.io'], 'resources': ['openstacks'], 'verbs': ['get']})))
check('every refusal key of the request is reached by a case (none unused, none missing)', sorted(set(k for k in KEYS if k.startswith(PRE)) - set(seen) - {PRE + 'title-metering', PRE + 'title-usage', PRE + 'title-cannot-register', PRE + 'title-gate'}), [])
check('the three titles are keys of the request', all(PRE + t in KEYS for t in ('title-metering', 'title-usage', 'title-cannot-register')), True)

# the keys the chart emits (the chart-keys fixture pins them) and the request agree both ways, for the refusals and the words of the two boxes
CK = json.load(open(os.path.join(HERE, 'fixtures', 'chart-keys', 'blueprint-onboarding-page.json'), encoding='utf-8'))['emitted']
emitted = {k for v in CK.values() for k in v}
check('every key of the request is one the chart emits', sorted(set(KEYS) - emitted), [])
check('every refuse.* key the chart emits is in the request', sorted(k for k in emitted if k.startswith(PRE) and k not in KEYS), [])

print(f'{"FAILED" if failures else "ok"}: blueprint gate strings ({len(failures)} failure(s))')
for f in failures:
    print('  ' + f)
sys.exit(1 if failures else 0)
