#!/usr/bin/env python3
"""The composition detail page for a composition that runs on ANOTHER cluster: the Status card always says the state, and the banner is in the catalog's words.

A composition on a remote cluster has no rollout, counts or problems drawn here (they would be statements about resources that are not where they look), and the
Status card used to be empty: only its title. It now says the state, with the SAME word the header pill prints (Ready; Unknown while the status is not a current
reading), and, when it is not a current reading, that it is the last status copied from the cluster. The banner under the header (the placement's state or an
unreachable cluster) had English literals only; it now carries catalog keys and parameters.

Runs the real final filter of composition-detail over a composition on a cluster that is Healthy, Down and Unknown, and over each state status.placement can name,
then the header pill, the card's items, the two paragraphs and the Alert over each. CONTROLS: the same cases over a card with no remote branch are red (the items
are empty), and every case compares the card's KEY with the pill's key, not only the words. Usage: test-composition-remote-status.py. Exit code = failures.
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
CHART = os.path.join(REPO, 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-composition'], capture_output=True, text=True)
        if proc.returncode:
            raise SystemExit('helm template failed: ' + proc.stderr[-600:])
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        p = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True)
    finally:
        os.unlink(path)
    if p.returncode:
        raise SystemExit('jq failed: ' + p.stderr[:600])
    return json.loads(p.stdout)


def named(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)


def tpl(doc, path):
    e = [t['expression'] for t in doc['spec'].get('widgetDataTemplate', []) if t['forPath'] == path]
    return e[-1].strip()[2:-1] if e else None


docs = render()
RA = named(docs, 'RESTAction', 'composition-detail')['spec']
HEADER = named(docs, 'PageHeader', 'composition-detail-page-header')
CARD = named(docs, 'Card', 'card-composition-detail-status')
WORD = named(docs, 'Paragraph', 'composition-detail-status-remote')
COPY = named(docs, 'Descriptions', 'descriptions-composition-detail-status-remote-copy')
BUILT = named(docs, 'Descriptions', 'descriptions-composition-detail-built-from')
CAT = named(docs, 'RESTAction', 'composition-detail-catalog')['spec']
ALERT = named(docs, 'Alert', 'composition-detail-cluster-down')

CRD = {'plural': 'ks', 'version': 'v1', 'kind': 'K', 'group': 'composition.krateo.io', 'cdName': 'bp', 'cdNamespace': 'krateo-system'}


def answer(conn, placement=None, conds=None, wh=None):
    st = {'conditions': conds or [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}, {'type': 'Synced', 'status': 'True', 'reason': 'Reconciled'}], 'managed': []}
    if placement:
        st['placement'] = placement
    if wh is not None:
        st['workloadHealthy'] = wh
    o = {'kind': 'K', 'apiVersion': 'composition.krateo.io/v1', 'metadata': {'name': 'demo', 'namespace': 'tenant-bob', 'creationTimestamp': '2026-11-01T10:00:00Z',
         'labels': {'krateo.io/composition-definition-name': 'bp', 'krateo.io/composition-definition-namespace': 'krateo-system'}}, 'status': st}
    data = {'crds': [dict(CRD, target='edge-1')], 'targets': [{'name': 'edge-1', 'ns': 'krateo-system', 'conn': conn}], 'found': [o], 'name': 'demo', 'namespace': 'tenant-bob',
            'cds': [{'name': 'bp', 'ns': 'krateo-system', 'target': 'edge-1', 'chart': 'bp', 'chartVersion': '1', 'policy': '', 'upgradeTo': ''}],
            'mayGet': [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': 'ks', 'namespace': 'tenant-bob', 'allowed': True}]}
    return jq(RA['filter'], data)


def view(out, card=CARD):
    header = jq(tpl(HEADER, 'tags'), out)
    items = [i['resourceRefId'] for i in jq(tpl(card, 'items'), out)]
    word_key = jq(tpl(WORD, 'textKey'), out)
    note = [(i['label'], i['labelKey'], i['value'], i.get('valueKey', '')) for i in jq(tpl(COPY, 'items'), out)]
    alert = {p: jq(tpl(ALERT, p), out) for p in ('titleKey', 'titleParams', 'descriptionKey', 'descriptionParams')}
    return header[0], items, word_key, note, alert, out['placement']


failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


healthy = view(answer('Healthy'))
check('ready: the card holds the state paragraph and no caveat', healthy[1], ['composition-detail-status-remote', 'composition-incidents'])
check('ready: the card says the pill\'s key (Ready, the shared key)', (healthy[2], healthy[0]['labelKey']), ('app.shared.composition-state.healthy', 'app.shared.composition-state.healthy'))
check('ready: no banner', healthy[5]['show'], False)

down = view(answer('Down'))
check('not reachable: the pill says Unknown and the card the same key', (down[0]['label'], down[0]['labelKey'], down[2]), ('Unknown', 'app.shared.composition-state.unknown', 'app.shared.composition-state.unknown'))
check('not reachable: the card says the LAST COPIED state (Ready, the ladder over the copy, shared key), the pill stays Unknown', (down[1], down[3]), (['composition-detail-status-remote', 'composition-detail-status-remote-copy', 'composition-incidents'],
      [('Last copied status', 'app.compositions.status.remote-copied', 'Ready', 'app.shared.composition-state.healthy')]))
nr = view(answer('Down', conds=[{'type': 'Synced', 'status': 'True', 'reason': 'Reconciled'}]))
check('a copy with no Ready condition: no copied-state line', nr[3], [])
bad = view(answer('Down', conds=[{'type': 'Ready', 'status': 'False', 'reason': 'ReconcileError'}, {'type': 'Synced', 'status': 'True', 'reason': 'Reconciled'}]))
check('the copy was Not ready: the line says Not ready while the pill says Unknown', (bad[0]['label'], bad[3][0][2:]), ('Unknown', ('Not ready', 'app.shared.composition-state.failed')))
check('not reachable: the banner is the catalog\'s (keys and the cluster as a parameter)', (down[4]['titleKey'], down[4]['descriptionKey'], down[4]['titleParams']['cluster'], down[4]['titleParams']['named']),
      ('app.compositions.placement.cluster-down-title', 'app.compositions.placement.cluster-down-text', 'edge-1', 'yes'))

unknown = view(answer('Unknown'))
check('cluster state unknown: the card says what the header says, no caveat (the status is not known to be stale)', (unknown[2], unknown[0]['labelKey'], unknown[1]),
      (unknown[0]['labelKey'], unknown[0]['labelKey'], ['composition-detail-status-remote', 'composition-incidents']))

for state, tk in (('TargetUnreachable', 'unreachable'), ('TargetNotFound', 'not-found'), ('TargetNotSeeded', 'not-seeded'), ('MirrorFailing', 'mirror-failing')):
    v = view(answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': state, 'message': 'dial tcp timeout'}))
    check(f'placement {state}: pill Unknown, card the same key, the note, the banner keys with the cluster and the message',
          (v[0]['labelKey'], v[2], 'composition-detail-status-remote-copy' in v[1] and v[3][0][3] == 'app.shared.composition-state.healthy' and v[3][1][1] == 'app.compositions.status.remote-message', v[4]['titleKey'], v[4]['descriptionKey'], v[4]['descriptionParams']),
          ('app.shared.composition-state.unknown', 'app.shared.composition-state.unknown', True, 'app.compositions.placement.title-' + tk, 'app.compositions.placement.text-' + tk,
           {'cluster': 'edge-1', 'state': state, 'message': 'dial tcp timeout', 'hasMessage': 'yes'}))
v = view(answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'MirrorFailing', 'message': ''}))
check('placement without a message says so for the sentence', v[4]['descriptionParams']['hasMessage'], 'no')
v = view(answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'Pending', 'message': 'waiting'}))
check('a state with no copy of its own (Pending) says its name and the controller\'s message through the generic keys', (v[4]['titleKey'], v[4]['descriptionKey'], v[4]['descriptionParams']['state'], v[4]['descriptionParams']['message']),
      ('app.compositions.placement.title-state', 'app.compositions.placement.text-state', 'Pending', 'waiting'))
v = view(answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'Placed', 'message': ''}))
check('Placed is quiet: the card says the state, no caveat, no banner', (v[1], v[5]['show']), (['composition-detail-status-remote', 'composition-detail-status-remote-copy'][:1] + ['composition-incidents'], False))
v = view(answer('Healthy', conds=[{'type': 'Ready', 'status': 'False', 'reason': 'ReconcileError'}, {'type': 'Synced', 'status': 'True', 'reason': 'Reconciled'}]))
check('a not-ready composition on a trusted cluster: the card key is the header\'s (Not ready)', (v[2], v[0]['labelKey']), ('app.shared.composition-state.failed', 'app.shared.composition-state.failed'))
v = view(answer('Healthy', wh=False))
check('Ready with an unhealthy workload: Degraded in both', (v[2], v[0]['labelKey']), ('app.shared.composition-state.degraded', 'app.shared.composition-state.degraded'))

def cluster_row(conn, placement=None):
    a = answer('Healthy', placement=placement)
    data = {'crds': [dict(CRD, target='edge-1')], 'targets': [{'name': 'edge-1', 'ns': 'krateo-system', 'conn': conn}], 'found': [], 'name': 'demo', 'namespace': 'tenant-bob',
            'cds': [{'name': 'bp', 'ns': 'krateo-system', 'target': 'edge-1', 'chart': 'bp', 'chartVersion': '1', 'policy': '', 'upgradeTo': ''}]}
    o = {'kind': 'K', 'apiVersion': 'composition.krateo.io/v1', 'metadata': {'name': 'demo', 'namespace': 'tenant-bob', 'labels': {'krateo.io/composition-definition-name': 'bp', 'krateo.io/composition-definition-namespace': 'krateo-system'}},
         'status': {'helmChartVersion': '1', **({'placement': placement} if placement else {})}}
    data['found'] = [o]
    out = jq(CAT['filter'], data)
    return [r for r in jq(tpl(BUILT, 'items'), out) if r['label'] == 'Cluster'][0]


for conn in ('Healthy', 'Down', 'Unknown'):
    r = cluster_row(conn)
    check(f'Built from, Cluster row with the connection {conn}: the catalog key with the cluster and the state as parameters (no English word glued to a name)', (r['valueKey'], r['valueParams']),
          ('app.compositions.cluster.named-state', {'name': 'edge-1', 'state': conn}))
UNR = {'mode': 'Remote', 'target': 'edge-1', 'state': 'TargetUnreachable', 'message': ''}
r = cluster_row('Unknown', placement=UNR)
check('Built from, Cluster row with a placement problem and the cluster\'s own state NOT read: the placement key with its state', (r['valueKey'], r['valueParams']), ('app.compositions.cluster.named-placement', {'name': 'edge-1', 'state': 'TargetUnreachable'}))
for conn in ('Down', 'Healthy'):
    r = cluster_row(conn, placement=UNR)
    check(f'Built from, Cluster row with BOTH known (cluster {conn}, placement TargetUnreachable): the cluster\'s own state wins, one word per thing', (r['valueKey'], r['valueParams']), ('app.compositions.cluster.named-state', {'name': 'edge-1', 'state': conn}))

# the controller's own message is technical English: never inside a sentence, a row of its own in the Status card
v = view(answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'TargetUnreachable', 'message': 'dial tcp 10.2.0.4:6443: i/o timeout'}))
rows = jq(tpl(COPY, 'items'), {**answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'TargetUnreachable', 'message': 'dial tcp 10.2.0.4:6443: i/o timeout'})})
check('the message is a row of its own (label key, verbatim value, monospace = no valueStyle) after the copied-state line', [(r['labelKey'], r['value'], r.get('valueStyle')) for r in rows],
      [('app.compositions.status.remote-copied', 'Ready', 'text'), ('app.compositions.status.remote-message', 'dial tcp 10.2.0.4:6443: i/o timeout', None)])
check('the sentences carry no message parameter use: the card draws the row when the message exists', 'composition-detail-status-remote-copy' in v[1], True)
rows = jq(tpl(COPY, 'items'), answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'TargetUnreachable', 'message': ''}))
check('no message: no message row', [r['labelKey'] for r in rows], ['app.compositions.status.remote-copied'])

# CONTROL: a card with the remote branch taken out leaves the card empty, and the test sees it
old = json.loads(json.dumps(CARD))
for t in old['spec']['widgetDataTemplate']:
    if t['forPath'] == 'items':
        t['expression'] = t['expression'].replace('(if $remote then "composition-detail-status-remote", (if ((.placement.untrusted // false) or ((.placement.params.hasMessage // "") == "yes")) then "composition-detail-status-remote-copy" else empty end) elif $rollout then empty else "composition-detail-status-verdict" end),', '(if $remote or $rollout then empty else "composition-detail-status-verdict" end),')
ctl = view(answer('Healthy'), card=old)[1]
check('CONTROL: without the remote branch the card holds only the incidents (what the pictures showed: an empty card)', ctl, ['composition-incidents'])
for f in failures:
    print('FAIL', f)
print(f'test-composition-remote-status: {len(failures)} failure(s)')
sys.exit(len(failures))
