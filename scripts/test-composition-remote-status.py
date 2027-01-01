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
r = cluster_row('Down', placement=UNR)
check('both known, cluster Down + placement TargetUnreachable: Down stands (it does not contradict the banner)', (r['valueKey'], r['valueParams']), ('app.compositions.cluster.named-state', {'name': 'edge-1', 'state': 'Down'}))
r = cluster_row('Healthy', placement=UNR)
check('both known, cluster Healthy + placement TargetUnreachable: the row says what the banner says, never Healthy', (r['valueKey'], r['valueParams']), ('app.compositions.cluster.named-placement', {'name': 'edge-1', 'state': 'TargetUnreachable'}))
r = cluster_row('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'MirrorFailing', 'message': ''})
check('cluster Healthy + a placement problem that does not say unreachable: the cluster\'s own state first', (r['valueKey'], r['valueParams']), ('app.compositions.cluster.named-state', {'name': 'edge-1', 'state': 'Healthy'}))

# banner and row never contradict each other, for every combination
for conn in ('Healthy', 'Down', 'Unknown'):
    for st in ('', 'Placed', 'TargetUnreachable', 'TargetNotFound', 'TargetNotSeeded', 'MirrorFailing', 'Pending'):
        pl = {'mode': 'Remote', 'target': 'edge-1', 'state': st, 'message': ''} if st else None
        r = cluster_row(conn, placement=pl)
        v = view(answer(conn, placement=pl))
        banner_unreachable = v[4]['titleKey'] in ('app.compositions.placement.title-unreachable', 'app.compositions.placement.cluster-down-title') and v[5]['show']
        row_state = r['valueParams']['state']
        check(f'no contradiction: cluster {conn}, placement {st or "none"}: a banner saying unreachable is never beside Healthy', not (banner_unreachable and row_state == 'Healthy'), True)


# the controller's own message is technical English: never inside a sentence, a row of its own in the Status card
v = view(answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'TargetUnreachable', 'message': 'dial tcp 10.2.0.4:6443: i/o timeout'}))
rows = jq(tpl(COPY, 'items'), {**answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'TargetUnreachable', 'message': 'dial tcp 10.2.0.4:6443: i/o timeout'})})
check('the message is a row of its own (label key, verbatim value, monospace = no valueStyle) after the copied-state line', [(r['labelKey'], r['value'], r.get('valueStyle')) for r in rows],
      [('app.compositions.status.remote-copied', 'Ready', 'text'), ('app.compositions.status.remote-message', 'dial tcp 10.2.0.4:6443: i/o timeout', None)])
check('the sentences carry no message parameter use: the card draws the row when the message exists', 'composition-detail-status-remote-copy' in v[1], True)
rows = jq(tpl(COPY, 'items'), answer('Healthy', placement={'mode': 'Remote', 'target': 'edge-1', 'state': 'TargetUnreachable', 'message': ''}))
check('no message: no message row', [r['labelKey'] for r in rows], ['app.compositions.status.remote-copied'])

# CONTROL: with the old rule (a known Healthy cluster always wins) Healthy + TargetUnreachable draws "Healthy" under a banner that says unreachable
_expr = tpl(BUILT, 'items')
_old = _expr.replace('(($plShown and ($pl.state // "") == "TargetUnreachable") | not)', 'true')
assert _old != _expr
_out = jq(CAT['filter'], {'crds': [dict(CRD, target='edge-1')], 'targets': [{'name': 'edge-1', 'ns': 'krateo-system', 'conn': 'Healthy'}], 'name': 'demo', 'namespace': 'tenant-bob',
        'cds': [{'name': 'bp', 'ns': 'krateo-system', 'target': 'edge-1', 'chart': 'bp', 'chartVersion': '1', 'policy': '', 'upgradeTo': ''}],
        'found': [{'kind': 'K', 'apiVersion': 'composition.krateo.io/v1', 'metadata': {'name': 'demo', 'namespace': 'tenant-bob', 'labels': {'krateo.io/composition-definition-name': 'bp', 'krateo.io/composition-definition-namespace': 'krateo-system'}},
                   'status': {'helmChartVersion': '1', 'placement': UNR}}]})
_r = [r for r in jq(_old, _out) if r['label'] == 'Cluster'][0]
check('CONTROL: the old rule shows Healthy beside the unreachable banner (the test would be red)', _r['valueParams']['state'], 'Healthy')

# CONTROL: a card with the remote branch taken out leaves the card empty, and the test sees it
old = json.loads(json.dumps(CARD))
for t in old['spec']['widgetDataTemplate']:
    if t['forPath'] == 'items':
        t['expression'] = t['expression'].replace('(if $remote then "composition-detail-status-remote", (if ((.placement.untrusted // false) or ((.placement.params.hasMessage // "") == "yes") or ((.placement.mirroredAt // "") != "")) then "composition-detail-status-remote-copy" else empty end) elif $rollout then empty else "composition-detail-status-verdict" end),', '(if $remote or $rollout then empty else "composition-detail-status-verdict" end),')
ctl = view(answer('Healthy'), card=old)[1]
check('CONTROL: without the remote branch the card holds only the incidents (what the pictures showed: an empty card)', ctl, ['composition-incidents'])

# ---- the composition page's six points (combined pictures) ------------------------------------------------------------------------------------------------
# A. a FAILED definitions read on a remote composition: the placement names the cluster, so the row and the page say it; only its health is unreadable
def failed_read(placement, error=True):
    o = {'kind': 'K', 'apiVersion': 'composition.krateo.io/v1', 'metadata': {'name': 'demo', 'namespace': 'tenant-bob', 'labels': {'krateo.io/composition-definition-name': 'bp', 'krateo.io/composition-definition-namespace': 'krateo-system'}},
         'status': {'helmChartVersion': '1', 'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available', 'lastTransitionTime': '2026-12-23T09:40:00Z'}], 'managed': [], **({'placement': placement} if placement else {})}}
    data = {'crds': [], 'targets': [{'name': 'edge-1', 'ns': 'krateo-system', 'conn': 'Healthy'}], 'found': [o], 'name': 'demo', 'namespace': 'tenant-bob', 'cds': [],
            'mayGet': [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': 'ks', 'namespace': 'tenant-bob', 'allowed': True}]}
    if error:
        data['cdsError'] = [{'message': 'the read timed out', 'code': 504}]
    return jq(CAT['filter'], data), jq(RA['filter'], data)


PLACED = {'mode': 'Remote', 'target': 'edge-1', 'state': 'Placed', 'message': '', 'lastMirroredAt': '2026-12-24T08:55:00Z'}
cat_out, det_out = failed_read(PLACED)
row = [r for r in jq(tpl(BUILT, 'items'), cat_out) if r['label'] == 'Cluster'][0]
check('failed read, the placement names the cluster: the row says the cluster and that only its health is unreadable, with the link',
      (row['value'], row['valueKey'], row['valueParams'], row.get('href')), ('edge-1 · Health not readable', 'app.compositions.cluster.named-state', {'name': 'edge-1', 'state': 'Unreadable'}, '/clusters/krateo-system/edge-1'))
check('failed read: the page treats the composition as remote (the notice is drawn, not a local resources section)', (det_out['cluster']['name'], det_out['cluster']['hub'], det_out['cluster']['conn']), ('edge-1', False, 'Unreadable'))
cat_out, det_out = failed_read(None)
row = [r for r in jq(tpl(BUILT, 'items'), cat_out) if r['label'] == 'Cluster'][0]
check('failed read and NO placement: the cluster is not known (a local composition and a remote one of an older core-provider look alike), the row says Not readable', (row['value'], row['valueKey']), ('Not readable', 'app.compositions.pill.not-readable'))
cat_out, det_out = failed_read(PLACED, error=False)
check('CONTROL: no failed read and a definition the caller cannot see: the placement alone does not name the cluster (no claim about its health)', (det_out['cluster']['name'], cat_out['cluster']['name']), ('', ''))

# B. a Ready copy says since when (the headline of the local card), from the copy's Ready condition; anything else keeps the state word
ready_copy = answer('Healthy', conds=[{'type': 'Ready', 'status': 'True', 'reason': 'Available', 'lastTransitionTime': '2026-12-23T09:40:00Z'}, {'type': 'Synced', 'status': 'True', 'reason': 'Reconciled'}])
check('a Ready copy: the sentence with the date and the age as time tokens', (jq(tpl(WORD, 'textKey'), ready_copy), jq(tpl(WORD, 'textParams'), ready_copy)),
      ('app.compositions.rollout.ready-since', {'since': '{date:2026-12-23T09:40:00Z}', 'age': '{age:2026-12-23T09:40:00Z}'}))
down_copy = answer('Down', conds=[{'type': 'Ready', 'status': 'True', 'reason': 'Available', 'lastTransitionTime': '2026-12-23T09:40:00Z'}])
check('a copy that is not a current reading (the pill says Unknown): the state word, never "running since"', (jq(tpl(WORD, 'textKey'), down_copy), jq(tpl(WORD, 'textParams'), down_copy)), ('app.shared.composition-state.unknown', {}))
check('CONTROL: the Ready condition has no time: the state word', jq(tpl(WORD, 'textKey'), answer('Healthy')), 'app.shared.composition-state.healthy')
mirrored = answer('Healthy', placement=PLACED)
check('the last copy is a row of the card whenever the placement says when it was made, not only when the status is stale', ([i['resourceRefId'] for i in jq(tpl(CARD, 'items'), mirrored)], [(r['labelKey'], r['value'], r['format']) for r in jq(tpl(COPY, 'items'), mirrored)]),
      (['composition-detail-status-remote', 'composition-detail-status-remote-copy', 'composition-incidents'], [('app.compositions.built-from.last-mirrored', '2026-12-24T08:55:00Z', 'ago')]))

# C. the remote notice carries its Cluster button as its own action; nothing stands alone under it
NOTICE = named(docs, 'Alert', 'composition-detail-remote-resources')
RES = named(docs, 'Flex', 'composition-detail-resources')
check('the notice has the Cluster button as its action, declared in its refs', (NOTICE['spec']['widgetData']['actions'], [r['id'] for r in NOTICE['spec']['resourcesRefs']['items']]), ([{'resourceRefId': 'composition-detail-cluster'}], ['composition-detail-cluster']))
check('the Resources section of a remote composition is the notice alone', [i['resourceRefId'] for i in jq(tpl(RES, 'items'), answer('Healthy'))], ['composition-detail-remote-resources'])

# D. the Values table on a phone: the current value stays a column, the type and the default fold under the setting
VALS = named(docs, 'Table', 'table-composition-detail-values')
check('the type and the default stack below 480 px; the setting and the current value are columns', {c['valueKey']: c.get('stackBelow') for c in VALS['spec']['widgetData']['columns']}, {'value': None, 'type': 480, 'current': None, 'default': 480})

# E. the Status card is the boxed card in every state: a quiet local composition has its own card with the headline, the evidence and the incidents
SLOT = named(docs, 'Flex', 'composition-detail-status-slot')
QUIET = named(docs, 'Card', 'card-composition-detail-status-quiet')
fine = {'total': 4, 'healthyCount': 4, 'rollout': {'phase': 'ready', 'resources': []}}
check('a simply fine composition: the quiet card; anything else the full card', ([i['resourceRefId'] for i in jq(tpl(SLOT, 'items'), fine)], [i['resourceRefId'] for i in jq(tpl(SLOT, 'items'), {**fine, 'healthyCount': 3})]),
      (['card-composition-detail-status-quiet'], ['card-composition-detail-status']))
check('the quiet card: the headline, the evidence line, the incidents, titled as the full card', ([i['resourceRefId'] for i in QUIET['spec']['widgetData']['items']], QUIET['spec']['widgetData']['titleKey'], CARD['spec']['widgetData']['titleKey']),
      (['composition-detail-rollout-headline', 'composition-detail-status-evidence', 'composition-incidents'], 'app.compositions.status.title', 'app.compositions.status.title'))
check('every ref the slot and the quiet card name is declared', (sorted(r['id'] for r in SLOT['spec']['resourcesRefs']['items']), sorted(r['id'] for r in QUIET['spec']['resourcesRefs']['items'])),
      (['card-composition-detail-status', 'card-composition-detail-status-quiet'], ['composition-detail-rollout-headline', 'composition-detail-status-evidence', 'composition-incidents']))
RH = named(docs, 'Paragraph', 'composition-detail-rollout-headline')
check('one headline style in every state: the rollout headline is bold in the full card and in the quiet card, and so is the remote one',
      ((RH['spec']['widgetData'].get('strong'), RH['spec']['widgetData'].get('type')), (WORD['spec']['widgetData'].get('strong'), WORD['spec']['widgetData'].get('type'))), ((True, None), (True, None)))
check('Built from no longer carries the last copy (the Status card does): no Last mirrored row there', [r['label'] for r in jq(tpl(BUILT, 'items'), cat_out) if r['label'] == 'Last mirrored'], [])
# THE RESOURCES BY NAME: what the controller recorded, never a state; no list when nothing is recorded
RES = named(docs, 'Flex', 'composition-detail-resources')
LIST = named(docs, 'Listy', 'list-composition-detail-remote')
MANAGED = [{'path': '/apis/apps/v1/namespaces/shop/deployments/web'}, {'path': '/api/v1/namespaces/shop'}, {'path': '/apis/rbac.authorization.k8s.io/v1/clusterroles/reader'}]
away = {'cluster': {'name': 'edge-1', 'hub': False}, 'detail': {'status': {'managed': MANAGED}}}
check('remote: where it runs, then its resources by name', [i['resourceRefId'] for i in jq(tpl(RES, 'items'), away)], ['composition-detail-remote-resources', 'card-composition-detail-remote-list'])
check('remote with nothing recorded: only where it runs', [i['resourceRefId'] for i in jq(tpl(RES, 'items'), {**away, 'detail': {'status': {}}})], ['composition-detail-remote-resources'])
check('a namespaced object, a Namespace and a cluster-scoped one', jq(tpl(LIST, 'dataSource'), away),
      [{'name': 'reader', 'resource': 'clusterroles', 'ns': ''}, {'name': 'web', 'resource': 'deployments', 'ns': 'shop'}, {'name': 'shop', 'resource': 'namespaces', 'ns': ''}])
DET = named(docs, 'Descriptions', 'descriptions-composition-detail-details')
changed = lambda **st: [(r['value'], r.get('valueParams')) for r in jq(tpl(DET, 'items'), {'detail': {'status': st}}) if r['labelKey'] == 'app.compositions.details.resources-changed']
check('the last change made more resources: both numbers', changed(managedChildrenCount=14, previousManagedCount=12), [('14, before 12', {'now': 14, 'before': 12})])
check('the same number, the first install, or an unrecorded count: no row', [changed(managedChildrenCount=14, previousManagedCount=14), changed(managedChildrenCount=14, previousManagedCount=0), changed(managedChildrenCount=14)], [[], [], []])
for f in failures:
    print('FAIL', f)
print(f'test-composition-remote-status: {len(failures)} failure(s)')
sys.exit(len(failures))
