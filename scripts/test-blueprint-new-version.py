#!/usr/bin/env python3
"""/blueprints/onboard for a REGISTERED blueprint with ?version=<another>: submitting a NEW VERSION, over the chart's OWN jq.

WHAT IT PINS
  - The chart is looked at (the render service's /inspect) only when a record exists AND the typed version differs from the record's chart.version; the URL is the record's own
    chart.url, never one typed. No record, no version, or the same version: no call.
  - The comparison is against the APPROVED version (approved.*), not chart.*: usage meters (Removed, then Changed, then Added: the order is the server's) and the metering. Nothing
    approved yet: no rows. A meter in both with another unit or kind is Changed.
  - The write (`update.submit`) carries chart.version, the digest (chart.digest, or chart.archiveDigest for an https chart), chart.by = the caller, the new usage and metering, and
    `null` for every key the record holds that the new chart no longer declares (chart.usage, chart.metering, chart.gate, chart.groups, chart.resource) and for every rejected.* key. A new
    chart that declares critical actions writes chart.gate, chart.resource and chart.groups (test-blueprint-gate.py).
    chart.at is stamped by the Form at click time. Nothing else of the record is sent: chart.url and registered.* are never in it.
  - The digest comes ONLY from the render service's answer. Same digest as the record: nothing to submit. A chart that cannot be resolved, has no digest or declares an invalid
    usage or metering: nothing to submit, and the reason is said.
WHAT THIS CANNOT TEST: the render service, the apiserver, the record guard, and how the frontend draws the widgets.
Usage: test-blueprint-new-version.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import shutil
import subprocess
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


def jq(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


DOCS = render()
RR = DOCS[('RESTAction', 'blueprint-onboard-render')]
RS = DOCS[('RESTAction', 'blueprint-onboard-state')]
STAGE = {s['name']: s for s in RR['spec']['api']}
URL = 'oci://registry.example.com/charts/blueprint-a'
OLD = 'sha256:' + '4f6c0b7e' * 8
NEW = 'sha256:' + '9a1d3c5f' * 8
RECORDS = 'krateo-blueprint-records'


def usage(*meters):
    return '[' + ','.join('{"name":"%s","unit":"%s","kind":"%s"}' % m for m in meters) + ']'


def record(name='blueprint-a', **more):
    data = {'chart.url': URL, 'chart.version': '1.0.0', 'chart.digest': OLD, 'registered.by': 'admin-a', 'registered.at': '2026-12-03T14:02:00Z', 'chart.by': 'admin-a', 'chart.at': '2026-12-03T14:02:00Z',
            'approved.by': 'admin-b', 'approved.at': '2026-12-04T10:00:00Z', 'approved.version': '1.0.0', 'approved.digest': OLD}
    data.update(more)
    return {'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-record-{name}', 'namespace': RECORDS}, 'data': data}


def inspect(digest=NEW, meters=(), metering=None, error=None):
    out = {'metadata': {'name': 'blueprint-a', 'version': '1.1.0', 'annotations': ({'krateo.io/metering': metering} if metering else {})},
           'values': ({'blueprintContract': {'usage': {'metrics': [{'name': n, 'unit': u, 'kind': k} for n, u, k in meters]}}} if meters else {}),
           'valuesSchema': {'type': 'object'}, 'sandboxValuesStatus': 'none'}
    if digest:
        out['digest'] = digest
    if error:
        out['error'] = error
    return out


def state(version='1.1.0', rec='default', resolve=None, resolve_error=None, username='admin-a', name='blueprint-a'):
    d = {'name': name, 'username': username}
    if version is not None:
        d['version'] = version
    if rec == 'default':
        rec = record()
    if rec is not None:
        d['record'] = rec
    if resolve is not None:
        d['resolveUpdate'] = resolve
    if resolve_error is not None:
        d['resolveUpdateError'] = resolve_error
    return jq(RR['spec']['filter'], d)['update']


# --- when the chart is looked at
it = STAGE['resolveUpdate']['dependsOn']['iterator']
def sel(version, rec='default', url=None, name='blueprint-a'):
    d = {'name': name}
    if version is not None:
        d['version'] = version
    r = record() if rec == 'default' else rec
    if r is not None:
        d['record'] = r
    if url is not None:
        d['url'] = url
    return jq(it, d)
check('a record and another version: one call, with the RECORD\'s url', sel('1.1.0'), [{'url': URL, 'version': '1.1.0'}])
check('a typed url is ignored: the record\'s is used', sel('1.1.0', url='oci://evil.example.com/x'), [{'url': URL, 'version': '1.1.0'}])
check('the same version: no call', sel('1.0.0'), [])
check('no version: no call', sel(None), [])
check('no record: no call', sel('1.1.0', rec=None), [])
check('a version that is not a plain version: no call', sel('1.1.0 && x'), [])
check('another blueprint\'s record is not this one\'s', sel('1.1.0', rec=record('blueprint-z')), [])
check('the stage is a render stage (a POST), so the GET-only RESTAction has none of it', ('resolveUpdate' in STAGE, 'resolveUpdate' in {s['name'] for s in RS['spec']['api']}), (True, False))
check('the state RESTAction deletes the render keys, so a caller cannot send an answer', 'resolveUpdate' in RS['spec']['filter'] and 'resolveUpdateError' in RS['spec']['filter'], True)

# --- states
check('no version typed: the update is off', state(None)['state'], 'none')
check('the same version as the record: the update is off', state('1.0.0')['state'], 'none')
check('no record: the update is off', state('1.1.0', rec=None)['state'], 'none')

u = state(resolve=inspect(meters=[('b', 'GiB', 'gauge'), ('c', 'req', 'counter')]), rec=record(**{'approved.usage': usage(('a', 'req', 'counter'), ('b', 'GB', 'gauge')), 'chart.usage': usage(('a', 'req', 'counter'), ('b', 'GB', 'gauge'))}))
check('resolved', (u['state'], u['from'], u['to'], u['digest']), ('resolved', '1.0.0', '1.1.0', NEW))
check('rows: Removed, then Changed, then Added, each with what it was and what it is', [(r['kind'], r['name'], r['was'], r['now']) for r in u['rows']],
      [('Removed', 'a', 'req · counter', None), ('Changed', 'b', 'GB', 'GiB'), ('Added', 'c', None, 'req · counter')])
check('the count', u['count'], 3)
check('the write: version, digest, by, the new usage; the old usage replaced; nothing of url or registered.*',
      u['submit'], {'chart.version': '1.1.0', 'chart.digest': NEW, 'chart.by': 'admin-a', 'chart.usage': usage(('b', 'GiB', 'gauge'), ('c', 'req', 'counter'))})

u = state(resolve=inspect(metering='adapter'), rec=record(**{'chart.usage': usage(('a', 'req', 'counter')), 'chart.metering': 'host', 'chart.gate': '{}', 'chart.groups': 'x', 'chart.resource': 'y',
                                                              'rejected.by': 'g', 'rejected.at': 't', 'rejected.version': '1.0.0', 'rejected.digest': OLD, 'rejected.reason': 'no', 'approved.metering': 'host', 'approved.usage': usage(('a', 'req', 'counter'))}))
check('keys the new chart no longer declares, and every rejected.*, are written null; the metering is the new one',
      u['submit'], {'chart.version': '1.1.0', 'chart.digest': NEW, 'chart.by': 'admin-a', 'chart.metering': 'adapter', 'chart.usage': None, 'chart.gate': None, 'chart.groups': None, 'chart.resource': None,
                    'rejected.by': None, 'rejected.at': None, 'rejected.version': None, 'rejected.digest': None, 'rejected.reason': None})
check('metering changed and a removed meter are rows', [(r['kind'], r['item'], r['was'], r['now']) for r in u['rows']], [('Removed', 'meter', 'req · counter', None), ('Changed', 'metering', 'host', 'adapter')])

u = state(resolve=inspect(), rec=record(**{'chart.usage': None}))
check('a record with no usage and a chart with none: no usage key at all, no null either', {k: v for k, v in u['submit'].items() if k == 'chart.usage'}, {})

u = state(resolve=inspect(), rec=record(**{'approved.digest': '', 'approved.version': ''}))
check('nothing approved yet: no comparison rows, still offered', (u['state'], u['rows'], u['submit'] is not None), ('resolved', [], True))

HTTPS = 'https://charts.example.com/repo/blueprint-a'
u = state(resolve={'metadata': {'name': 'blueprint-a', 'version': '1.1.0', 'annotations': {}}, 'values': {}, 'archiveDigest': 'a' * 64}, rec=record(**{'chart.url': HTTPS, 'chart.archiveDigest': OLD, 'chart.digest': None}))
check('an https chart is pinned by chart.archiveDigest, sha256: added', (u['state'], sorted(k for k in u['submit'] if 'igest' in k), u['submit'].get('chart.archiveDigest')), ('resolved', ['chart.archiveDigest'], 'sha256:' + 'a' * 64))

check('the same digest as the record: nothing to submit', (state(resolve=inspect(digest=OLD))['state'], state(resolve=inspect(digest=OLD))['submit']), ('same', None))
for label, kw in (('the chart service answers an error', {'resolve': inspect(digest=None, error='manifest unknown')}),
                  ('the call failed', {'resolve_error': [{'code': 500, 'message': 'boom'}]}),
                  ('no digest came back', {'resolve': inspect(digest=None)}),
                  ('an invalid metering', {'resolve': inspect(metering='fast')}),
                  ('an invalid usage', {'resolve': inspect(meters=[('A B', 'x', 'gauge')])})):
    u = state(**kw)
    check(f'{label}: failed, nothing to submit, the reason said', (u['state'], u['submit'], bool(u['failure'] and u['failure']['title'])), ('failed', None, True))
check('the failure of the service carries its own words', state(resolve=inspect(digest=None, error='manifest unknown'))['failure']['detail'], 'manifest unknown')
check('no username: nothing to submit (the guard compares chart.by with the user)', state(resolve=inspect(), username='')['submit'], None)
check('the username is sent exactly as the dict has it', state(resolve=inspect(), username=' Admin.A ')['submit']['chart.by'], ' Admin.A ')

# --- the widgets
def widget(kind, name):
    return DOCS[(kind, name)]


def tpl(doc, data, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path:
            return jq(t['expression'].strip()[2:-1], data)
    raise KeyError(path)


def full(**kw):
    d = {'name': 'blueprint-a', 'username': kw.pop('username', 'admin-a'), 'version': kw.pop('version', '1.1.0')}
    rec = kw.pop('rec', None)
    d['record'] = rec if rec is not None else record()
    if 'resolve' in kw:
        d['resolveUpdate'] = kw.pop('resolve')
    if 'resolve_error' in kw:
        d['resolveUpdateError'] = kw.pop('resolve_error')
    return d


FLEX = widget('Flex', 'page-blueprint-onboard')
def placed(d):
    return [i.get('resourceRefId') for i in tpl(FLEX, jq(RS['spec']['filter'], d), 'items')]
check('the page places the new-version card for a registered blueprint and another version (the GET-only state is enough to choose it)',
      'blueprint-onboard-newversion' in placed(full()), True)
check('not for the version the record holds', 'blueprint-onboard-newversion' in placed(full(version='1.0.0')), False)
check('not with no version typed', 'blueprint-onboard-newversion' in placed({'name': 'blueprint-a', 'username': 'admin-a', 'record': record()}), False)

CARD = widget('Card', 'blueprint-onboard-newversion')
def items(**kw):
    return [i['resourceRefId'] for i in tpl(CARD, jq(RR['spec']['filter'], full(**kw)), 'items')]
check('the card with rows: Table, note, Form', items(resolve=inspect(meters=[('a', 'x', 'gauge')]), rec=record(**{'approved.usage': '[]'})), ['blueprint-newversion-rows', 'blueprint-newversion-notcompared', 'blueprint-newversion-note', 'blueprint-newversion-form'])
check('the card with nothing that differs: the not-compared line, note and Form, no empty Table', items(resolve=inspect()), ['blueprint-newversion-notcompared', 'blueprint-newversion-note', 'blueprint-newversion-form'])
check('the card when the chart failed: the failed line only, no Form', items(resolve=inspect(digest=None, error='x')), ['blueprint-newversion-failed'])
check('the card for the same digest: the same line only', items(resolve=inspect(digest=OLD)), ['blueprint-newversion-same'])

# --- what the comparison does not cover, said on the page
NC = widget('Alert', 'blueprint-newversion-notcompared')
ncst = lambda **kw: jq(RR['spec']['filter'], full(**kw))  # noqa: E731
check('the record holds nothing of critical actions, kinds or inputs: all three are named, in the order the sentence selects on', ncst(resolve=inspect())['update']['notCompared'], ['gate', 'kinds', 'inputs'])
check('the sentence\'s parameter is the three initials', tpl(NC, ncst(resolve=inspect()), 'titleParams'), {'which': 'gki'})
check('the record has a key for a part, but its rows are not built: the part stays listed (never read as compared)', ncst(resolve=inspect(), rec=record(**{'approved.resource': '[]', 'approved.inputs': 'x'}))['update']['notCompared'], ['gate', 'kinds', 'inputs'])
check('the approved version HAS a record of its critical actions (Approve compares them): they are not listed here', ncst(resolve=inspect(), rec=record(**{'approved.gate': '[]'}))['update']['notCompared'], ['kinds', 'inputs'])
check('nothing approved: nothing to compare with, no line', ncst(resolve=inspect(), rec=record(**{'approved.digest': '', 'approved.version': '', 'approved.by': ''}))['update']['notCompared'], [])
check('no new version resolved: no line', ncst(resolve=inspect(digest=None, error='x'))['update']['notCompared'], [])
check('the line is an info Alert with its own key', (NC['spec']['widgetData']['type'], NC['spec']['widgetData']['titleKey'].rsplit('.', 1)[1]), ('info', 'not-compared'))
check('the line does not show where the chart failed or the digest is the same', [items(resolve=inspect(digest=None, error='x')), items(resolve=inspect(digest=OLD))], [['blueprint-newversion-failed'], ['blueprint-newversion-same']])
tbn = widget('Table', 'blueprint-newversion-rows')
okn = ncst(resolve=inspect(meters=[('z', 'x', 'gauge')]), rec=record(**{'approved.usage': '[]'}))
check('an added meter carries its billing note as the second line under its name, by key, in the text font (a sentence, not a code value); a changed one does not',
      ([(c.get('secondaryText'), c.get('secondaryTextKey'), c.get('secondaryVariant')) for c in tpl(tbn, okn, 'dataSource')[0] if c['valueKey'] == 'what'],
       [c.get('secondaryText') for c in tpl(tbn, ncst(resolve=inspect(meters=[('a', 'x', 'gauge')]), rec=record(**{'approved.usage': usage(('a', 'y', 'gauge'))})), 'dataSource')[0] if c['valueKey'] == 'what']),
      ([('Billed only once the price list includes it.', 'app.blueprint-onboarding.newversion.meter-added-note', 'note')], [None]))
check('the two value columns stack under the What column on a narrow table (stackBelow), the others never', [(c['valueKey'], c.get('stackBelow')) for c in tpl(tbn, okn, 'columns')], [('kind', None), ('what', None), ('was', 520), ('now', 520)])

FORM = widget('Form', 'blueprint-newversion-form')
ok = jq(RR['spec']['filter'], full(resolve=inspect(meters=[('a', 'x', 'gauge')])))
check('the Form sends the data of update.submit, enabled', (tpl(FORM, ok, 'submitDisabled'), tpl(FORM, ok, 'actions.rest[0].payload')['data']['chart.by']), (False, 'admin-a'))
check('the Form stamps chart.at at click time and sends the merge patch', ([o['name'] for o in FORM['spec']['widgetData']['actions']['rest'][0]['payloadToOverride']], FORM['spec']['widgetData']['actions']['rest'][0]['headers']),
      (['data["chart.at"]'], ['Content-Type: application/merge-patch+json']))
bad = jq(RR['spec']['filter'], full(resolve=inspect(digest=None)))
check('the Form is disabled when there is nothing to submit', tpl(FORM, bad, 'submitDisabled'), True)
tmpl = FORM['spec']['resourcesRefsTemplate'][0]
check('the write goes to the record of this blueprint, and the iterator offers it only with something to submit',
      (tmpl['template']['verb'], jq(tmpl['iterator'].strip()[2:-1], ok) != [], jq(tmpl['iterator'].strip()[2:-1], bad) != []), ('PATCH', True, False))
check('each line has its own type and key', [(widget('Alert', 'blueprint-newversion-' + n)['spec']['widgetData']['type'], widget('Alert', 'blueprint-newversion-' + n)['spec']['widgetData']['titleKey'].rsplit('.', 1)[1]) for n in ('failed', 'same', 'stays')],
      [('error', 'failed-title'), ('warning', 'same-title'), ('info', 'stays')])
check('the failed line carries the service\'s words in its details', tpl(widget('Alert', 'blueprint-newversion-failed'), jq(RR['spec']['filter'], full(resolve=inspect(digest=None, error='manifest unknown'))), 'details').endswith('manifest unknown'), True)
check('the page puts the header, the new version\'s rail and the strip before the card, and the strip only when a version is approved',
      ([placed(full())[k] for k in range(4)], 'blueprint-newversion-stays' in placed(full(rec=record(**{'approved.digest': '', 'approved.version': '', 'approved.by': ''})))),
      (['blueprint-newversion-header', 'blueprint-newversion-rail', 'blueprint-newversion-stays', 'blueprint-onboard-newversion'], False))
check('the old version\'s header and rail are not placed for a new version', [i for i in placed(full()) if i in ('blueprint-onboard-header', 'blueprint-onboard-rail')], [])
hd = widget('PageHeader', 'blueprint-newversion-header'); st = jq(RS['spec']['filter'], full())
check('header: name, approved version, arrow, new version; subtitle params', (tpl(hd, st, 'title'), tpl(hd, st, 'subtitleParams')), ('blueprint-a 1.0.0 → 1.1.0', {'approved': '1.0.0', 'to': '1.1.0'}))
check('header with nothing approved: the submitted version stands first, subtitle says none', (tpl(hd, jq(RS['spec']['filter'], full(rec=record(**{'approved.digest': '', 'approved.version': '', 'approved.by': ''}))), 'title'), tpl(hd, jq(RS['spec']['filter'], full(rec=record(**{'approved.digest': '', 'approved.version': '', 'approved.by': ''}))), 'subtitleParams')['approved']), ('blueprint-a 1.0.0 → 1.1.0', 'none'))
rail = widget('Steps', 'blueprint-newversion-rail')['spec']['widgetData']['items']
check('rail: step 1 is the current one, the rest are open and carry no names or dates', ([i['status'] for i in rail], [i.get('description') for i in rail]), (['process', 'wait', 'wait', 'wait', 'wait'], [None] * 5))
tb = widget('Table', 'blueprint-newversion-rows'); okst = jq(RR['spec']['filter'], full(resolve=inspect(meters=[('a', 'x', 'gauge')]), rec=record(**{'approved.usage': usage(('a', 'y', 'gauge'))})))
check('Table: four columns, the two version columns say which versions', ([c['valueKey'] for c in tpl(tb, okst, 'columns')], [c['titleParams']['version'] for c in tpl(tb, okst, 'columns')[2:]]), (['kind', 'what', 'was', 'now'], ['1.0.0', '1.1.0']))
cells = tpl(tb, okst, 'dataSource')[0]
check('Table: the row is the tag, what, was, now side by side', [(c['valueKey'], c.get('stringValue')) for c in cells], [('kind', 'Changed'), ('what', 'Usage meter a'), ('was', 'y'), ('now', 'x')])
check('Table: an absent side says None, by key', [c['stringValueKey'] for c in tpl(tb, jq(RR['spec']['filter'], full(resolve=inspect(meters=[('z', 'x', 'gauge')]), rec=record(**{'approved.usage': '[]'}))), 'dataSource')[0] if c['valueKey'] == 'was'], ['app.blueprint-onboarding.newversion.none'])
fm = widget('Form', 'blueprint-newversion-form')['spec']['widgetData']
check('the Form: Submit version <new>, Cancel beside it', (tpl(widget('Form', 'blueprint-newversion-form'), ok, 'buttonConfig.primary.labelParams'), fm['buttonConfig']['extraRefIds']), ({'to': '1.1.0'}, ['blueprint-newversion-cancel']))
check('Cancel goes back to the blueprint', tpl(widget('Button', 'blueprint-newversion-cancel'), st, 'actions.navigate[0].path'), '/blueprints/onboard?name=blueprint-a')

if failures:
    print('FAILED: blueprint new version —', len(failures), 'failure(s)')
    for f in failures:
        print(' ', f)
    raise SystemExit(1)
print('ok: blueprint new version (0 failure(s))')
