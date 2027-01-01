#!/usr/bin/env python3
"""A composition's placement on a remote cluster, and the blueprint's "Deployed on" card, over the charts' own jq.

core-provider 2.13.155 writes status.placement on the hub Composition of a remote definition:
{mode: Remote, target, state, message, lastMirroredAt}. This renders helm/portal (compositions-list),
helm/compositions-page (composition-detail and its widgets) and helm/blueprints-page (blueprint-detail) and runs the
real programs, so a test never holds a copy of the jq it checks.

WHAT IT PINS
  - ONE reading for every surface (portal.placementDefs): the /compositions rows and cards, the table cell and the
    composition detail (header pill, Alert, Metadata row) say the same thing about the same state.
  - Placed is quiet, however old lastMirroredAt is: there is NO stale verdict (a RESTAction result that reads `now` freezes
    in snowplow's cache: lazy L1 TTL of 3600 s, no resync). The age is the browser's: the ISO time passes through to a
    Descriptions item (format ago) in the Metadata card (the header has no subtitle since 2026-12-04). TargetNotFound, TargetUnreachable,
    TargetNotSeeded and MirrorFailing each have a plain label and a sentence, then the message verbatim. Pending and AnnotationIgnored are declared and not written
    yet: the state's name and the message, no special copy, and the status is not touched.
  - Placement ABSENT (an older core-provider, or a composition that runs here) falls back to the target's connection,
    exactly as before: a Down cluster speaks, a Healthy one does not, the hub is quiet. A local composition carries no
    placement and is never given one.
  - When placement is present it wins: a fresh Placed row on a target the probe reads Down is quiet.
  - "Deployed on": the definitions of this blueprint's chart (the origin and the Deploy to clusters copies), each with its
    cluster (the hub, or a link to /clusters/{namespace}/{name}), the target's health as every picker reads it, and the
    count of its compositions; a count that could not be read is not 0; the card is drawn only when it says something.
  - Deploy to clusters' confirm copy says the results are listed on Deployed on.

WHAT THIS CANNOT TEST: snowplow's own resolution and the userAccessFilter. The stages are resolved here the way
snowplow resolves them (a step's response under its name, its filter over the whole dictionary, an iterator once per
element), so a stage that reads a key its predecessor has not written fails here.

Usage: test-remote-placement.py [--crds DIR | --floor]. RD_HELM=<path> points it at another tree's helm directory (the control:
the pre-change chart must fail it). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import datetime
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
HELM = os.environ.get('RD_HELM') or os.path.join(REPO, 'helm')


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')
NOW = datetime.datetime(2026, 12, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)
tbi.CLOCK = NOW.timestamp()


def ts(seconds_ago):
    return (NOW - datetime.timedelta(seconds=seconds_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def expr(s):
    s = (s or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


def placement(state, msg='', mirrored_ago=60, target='prod-eu'):
    p = {'mode': 'Remote', 'target': target, 'state': state, 'observedGeneration': 3}
    if msg:
        p['message'] = msg
    if mirrored_ago is not None:
        p['lastMirroredAt'] = ts(mirrored_ago)
    return p


# --------------------------------------------------------------------------------------------------------------
# /compositions: rows, cards, table
# --------------------------------------------------------------------------------------------------------------
KX = ['projects', 'namespace', 'scope', 'status', 'kind', 'cluster', 'q', 'view']


def item(name, cd, pl=None, cd_ns='team-a', ready='True', reason='Available'):
    """A composition as allCompositions' stage filter leaves it (the shape compositions-list's final filter reads)."""
    it = {'uid': 'uid-' + name, 'name': name, 'ns': 'team-a', 'ts': ts(86400), 'kind': 'PaymentsApi', 'av': 'composition.krateo.io/v1-0-0',
          'conditions': [{'type': 'Ready', 'status': ready, 'reason': reason, 'message': 'upstream said ' + name},
                         {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}],
          'evaluated': None, 'managed': None, 'unreadable': None, 'wh': None, 'whMsg': '', 'platform': False, 'cd': cd, 'cdNs': cd_ns}
    if pl is not None:
        it['placement'] = pl
    return it


CDS = [{'name': 'hub-bp', 'ns': 'team-a', 'target': ''}, {'name': 'eu-bp', 'ns': 'team-a', 'target': 'prod-eu'},
       {'name': 'us-bp', 'ns': 'team-a', 'target': 'prod-us'}]
TARGETS = [{'name': 'prod-eu', 'ns': 'team-a', 'conn': 'Healthy'}, {'name': 'prod-us', 'ns': 'team-a', 'conn': 'Down'}]
MSG = 'mirror write to prod-eu: forbidden'


def listing(chart, items, extras=None):
    ra = chart.get('RESTAction', 'compositions-list')
    data = dict(extras or {'status': 'all'})
    data.update({'allCompositions': items, 'cds': CDS, 'targets': TARGETS})
    return tbi.jq(ra['spec']['filter'], data)


def rowof(out, name):
    return [i for i in out['list'] if i['name'] == name][0]


def check_each_state_in_the_list(chart):
    f = []
    items = [item('placed', 'eu-bp', placement('Placed', mirrored_ago=120)),
             item('stale', 'eu-bp', placement('Placed', mirrored_ago=22 * 60)),
             item('stale-edge', 'eu-bp', placement('Placed', mirrored_ago=15 * 60 + 1)),
             item('ancient', 'eu-bp', placement('Placed', mirrored_ago=30 * 86400)),
             item('fresh-edge', 'eu-bp', placement('Placed', mirrored_ago=15 * 60 - 1)),
             item('nomirror', 'eu-bp', placement('Placed', mirrored_ago=None)),
             item('notfound', 'eu-bp', placement('TargetNotFound', 'no KubernetesTarget prod-eu in team-a')),
             item('unreach', 'eu-bp', placement('TargetUnreachable', 'dial tcp: i/o timeout')),
             item('unseeded', 'eu-bp', placement('TargetNotSeeded', 'CDC not running')),
             item('failing', 'eu-bp', placement('MirrorFailing', MSG)),
             item('pending', 'eu-bp', placement('Pending', 'waiting for the seed')),
             item('ignored', 'eu-bp', placement('AnnotationIgnored', 'krateo.io/target is ignored under a local definition')),
             item('weird', 'eu-bp', placement('SomethingNew')),
             item('absent-healthy', 'eu-bp'), item('absent-down', 'us-bp'), item('local', 'hub-bp')]
    out = listing(chart, items)
    # (cluster, clusterDown, statusUntrusted, railState, placeLabel, placeText)
    want = {
        'placed': ('prod-eu', False, False, 'healthy', '', ''),
        'stale': ('prod-eu', False, False, 'healthy', '', ''),
        'stale-edge': ('prod-eu', False, False, 'healthy', '', ''),
        'fresh-edge': ('prod-eu', False, False, 'healthy', '', ''),
        'ancient': ('prod-eu', False, False, 'healthy', '', ''),
        'nomirror': ('prod-eu', False, False, 'healthy', '', ''),
        'notfound': ('prod-eu', False, True, 'unknown', 'Cluster not found',
                     'prod-eu is not registered as a cluster on this platform. no KubernetesTarget prod-eu in team-a'),
        'unreach': ('prod-eu', True, True, 'unknown', 'Cluster unreachable',
                    'prod-eu cannot be reached, so this status may be out of date. dial tcp: i/o timeout'),
        'unseeded': ('prod-eu', False, True, 'unknown', 'Blueprint not on cluster',
                     'This blueprint has not been installed on prod-eu yet. CDC not running'),
        'failing': ('prod-eu', False, True, 'unknown', 'Copy to cluster failing',
                    'This platform cannot copy the composition to prod-eu, so this status may be out of date. ' + MSG),
        'pending': ('prod-eu', False, False, 'healthy', 'Pending', 'Pending: waiting for the seed'),
        'ignored': ('prod-eu', False, False, 'healthy', 'AnnotationIgnored',
                    'AnnotationIgnored: krateo.io/target is ignored under a local definition'),
        'weird': ('prod-eu', False, False, 'healthy', 'SomethingNew', 'SomethingNew.'),
        # ABSENT: the target's connection, as before (P1).
        'absent-healthy': ('prod-eu', False, False, 'healthy', '', ''),
        'absent-down': ('prod-us', True, True, 'unknown', '', ''),
        # LOCAL: the hub, nothing to say.
        'local': ('This platform', False, False, 'healthy', '', ''),
    }
    for name, w in want.items():
        r = rowof(out, name)
        expect(f, name, (r['cluster'], r['clusterDown'], r['statusUntrusted'], r['railState'], r['placeLabel'], r['placeText']), w)
    rows = {r['name']: r for r in out['rows']}
    expect(f, 'an old Placed is quiet: no label, no sentence, the real description', (rows['ancient']['foot'].startswith('team-a · on prod-eu · '), rows['ancient']['description']), (True, ''))
    expect(f, 'unreachable: the foot keeps "Down"', rows['unreach']['foot'].startswith('team-a · on prod-eu (Down) · '), True)
    expect(f, 'pending: the foot names the state', rows['pending']['foot'].startswith('team-a · on prod-eu (Pending) · '), True)
    expect(f, 'placed: the foot is quiet', rows['placed']['foot'].startswith('team-a · on prod-eu · '), True)
    expect(f, 'the local row has no "on"', ' on ' in rows['local']['foot'], False)
    expect(f, 'no-copy states leave the description alone (this row is Ready: nothing to say)', rows['pending']['description'], '')
    # The exception-only counts: untrusted rows are Unknown, never Needs attention, whatever the copy said.
    bad = listing(chart, [item('s', 'eu-bp', placement('Placed', mirrored_ago=3600), ready='False', reason='Unavailable')], {'status': 'attention'})
    expect(f, 'an old Placed NotReady copy is read as it says (no stale verdict): it needs attention', [i['name'] for i in bad['filtered']], ['s'])
    unreach = listing(chart, [item('u', 'eu-bp', placement('TargetUnreachable'), ready='False', reason='Unavailable')], {'status': 'attention'})
    expect(f, 'an unreachable copy is not NotReady, and is not in Needs attention', [i['name'] for i in unreach['filtered']], [])
    return f


def check_placement_wins_over_the_connection(chart):
    f = []
    # A fresh Placed copy on a target the probe reads Down: the composition's own placement is quiet, so it is.
    out = listing(chart, [item('fresh-on-down', 'us-bp', placement('Placed', mirrored_ago=60, target='prod-us'))])
    r = rowof(out, 'fresh-on-down')
    expect(f, 'placement present: not overridden by the connection', (r['clusterDown'], r['statusUntrusted'], r['railState'], r['placeShow']), (False, False, 'healthy', False))
    # TargetUnreachable on a target whose probe still reads Healthy: the placement is the news.
    r = rowof(listing(chart, [item('unreach-on-healthy', 'eu-bp', placement('TargetUnreachable'))]), 'unreach-on-healthy')
    expect(f, 'placement present: unreachable wins over a Healthy probe', (r['clusterDown'], r['statusUntrusted'], r['railState']), (True, True, 'unknown'))
    # The owner cannot be read by the caller: the placement names a target, but a target is not an owner, so no cluster is attributed from it;
    # the status is still untrusted, which is the placement's own news. An unlabelled composition says its owner is not recorded.
    r = rowof(listing(chart, [item('hidden-bp', 'secret-bp', placement('MirrorFailing', target='edge-milan'))]), 'hidden-bp')
    expect(f, 'no readable blueprint: no cluster from the placement, the status still untrusted', (r['cluster'], r['clusterHub'], r['ownerKnown'], r['statusUntrusted']), ('', False, True, True))
    r = rowof(listing(chart, [dict(item('unowned', '', placement('Placed', target='edge-milan')), cdNs='')]), 'unowned')
    expect(f, 'no labels: no cluster, owner not recorded', (r['cluster'], r['clusterHub'], r['ownerKnown']), ('', False, False))
    r = rowof(listing(chart, [item('hidden-plain', 'secret-bp')]), 'hidden-plain')
    expect(f, 'no readable blueprint and no placement: still blank, never the hub', (r['cluster'], r['clusterHub']), ('', False))
    return f


def check_the_table_cell_and_the_status_pill(chart):
    f = []
    out = listing(chart, [item('stale', 'eu-bp', placement('Placed', mirrored_ago=30 * 60)), item('placed', 'eu-bp', placement('Placed')),
                          item('failing', 'eu-bp', placement('MirrorFailing', MSG)), item('pending', 'eu-bp', placement('Pending')),
                          item('absent-down', 'us-bp'), item('local', 'hub-bp'), dict(item('unowned', ''), cdNs='')])
    rows = tbi.jq(chart.expression('Table', 'compositions-table', 'dataSource'), out)
    tbi.resolved_widget(chart, 'Table', 'compositions-table', out, {}, 'compositions table (placement)')
    cells = {r[0]['stringValue']: {c['valueKey']: c for c in r} for r in rows}
    cluster = lambda n: (cells[n]['cluster']['kind'], cells[n]['cluster']['stringValue'], cells[n]['cluster'].get('color'))
    status = lambda n: [(p['type'], p['color']) for p in __import__('json').loads(cells[n]['status']['stringValue'])]
    expect(f, 'an old Placed: a green tag, quiet', cluster('stale'), ('tag', 'prod-eu', 'green'))
    expect(f, 'an old Placed: the conditions, not an Unknown pill', status('stale'), [('Ready', 'green'), ('Synced', 'green')])
    expect(f, 'placed: a green tag, nothing added', cluster('placed'), ('tag', 'prod-eu', 'green'))
    expect(f, 'placed: the conditions', status('placed'), [('Ready', 'green'), ('Synced', 'green')])
    expect(f, 'a problem state: a red tag naming it', cluster('failing'), ('tag', 'prod-eu · Copy to cluster failing', 'red'))
    expect(f, 'a state with no copy: a gray tag naming the state, conditions kept', (cluster('pending'), status('pending')),
           (('tag', 'prod-eu · Pending', 'gray'), [('Ready', 'green'), ('Synced', 'green')]))
    expect(f, 'no placement, Down target: as before, a red tag and an Unknown pill', (cluster('absent-down'), status('absent-down')),
           (('tag', 'prod-us', 'red'), [('Unknown', 'gray')]))
    expect(f, 'local: plain text', cluster('local'), ('jsonSchemaType', 'This platform', None))
    expect(f, 'no owner labels: said, never a cluster', cluster('unowned'), ('jsonSchemaType', 'Owner not recorded yet', None))
    return f


# --------------------------------------------------------------------------------------------------------------
# Composition detail
# --------------------------------------------------------------------------------------------------------------
BASE_CD = {'plural': 'ks', 'version': 'v1', 'kind': 'K', 'group': 'composition.krateo.io', 'cdName': 'bp', 'cdNamespace': 'krateo-system'}


def detail_out(chart, target='prod-eu', conn='Healthy', pl=None, ready=True):
    live = {'kind': 'K', 'apiVersion': 'composition.krateo.io/v1',
            'metadata': {'name': 'demo', 'namespace': 'tenant-bob', 'creationTimestamp': ts(86400),
                         'labels': {'krateo.io/composition-definition-name': 'bp', 'krateo.io/composition-definition-namespace': 'krateo-system'}},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True' if ready else 'False', 'reason': 'Available' if ready else 'Unavailable'}]}}
    if pl is not None:
        live['status']['placement'] = pl
    data = {'crds': [dict(BASE_CD, target=target)], 'targets': [{'name': target, 'ns': 'krateo-system', 'conn': conn}] if target else [],
            'found': [live], 'name': 'demo', 'namespace': 'tenant-bob'}
    return tbi.jq(chart.get('RESTAction', 'composition-detail')['spec']['filter'], data)


def surface(chart, out):
    """What the detail page draws: (the header pill, the page's items, the Alert's title/text/type, the Metadata Cluster row)."""
    pill = tbi.jq(chart.expression('PageHeader', 'composition-detail-page-header', 'tags'), out)
    page = [i['resourceRefId'] for i in tbi.jq(chart.expression('Flex', 'page-composition-detail', 'items'), out)]
    alert = None
    if 'composition-detail-cluster-down' in page:
        alert = (out['placement']['title'], out['placement']['text'], tbi.jq(chart.expression('Alert', 'composition-detail-cluster-down', 'type'), out))   # the sentence the RESTAction says; the Alert shows it through catalog keys (test-composition-remote-status)
    meta = [i['value'] for i in tbi.jq(chart.expression('Descriptions', 'descriptions-composition-detail-built-from', 'items'), out) if i['label'] == 'Cluster']
    return pill[0]['label'], 'composition-detail-cluster-down' in page, alert, meta


def check_the_detail_says_the_same(chart):
    f = []
    cases = {
        'placed': (placement('Placed', mirrored_ago=90), ('Ready', False, None, ['prod-eu · Healthy'])),
        'old placed': (placement('Placed', mirrored_ago=40 * 60), ('Ready', False, None, ['prod-eu · Healthy'])),
        'notfound': (placement('TargetNotFound', 'gone'),
                     ('Unknown', True, ('Cluster not found', 'prod-eu is not registered as a cluster on this platform. gone', 'warning'), ['prod-eu · Cluster not found'])),
        'unreachable': (placement('TargetUnreachable', 'i/o timeout'),
                        ('Unknown', True, ('Cluster unreachable', 'prod-eu cannot be reached, so this status may be out of date. i/o timeout', 'warning'), ['prod-eu · Cluster unreachable'])),
        'unseeded': (placement('TargetNotSeeded'),
                     ('Unknown', True, ('Blueprint not on cluster', 'This blueprint has not been installed on prod-eu yet.', 'warning'), ['prod-eu · Blueprint not on cluster'])),
        'failing': (placement('MirrorFailing', MSG),
                    ('Unknown', True, ('Copy to cluster failing', 'This platform cannot copy the composition to prod-eu, so this status may be out of date. ' + MSG, 'warning'),
                     ['prod-eu · Copy to cluster failing'])),
        'pending': (placement('Pending', 'seeding'), ('Ready', True, ('Pending', 'Pending: seeding', 'info'), ['prod-eu · Pending'])),
        'ignored': (placement('AnnotationIgnored'), ('Ready', True, ('AnnotationIgnored', 'AnnotationIgnored.', 'info'), ['prod-eu · AnnotationIgnored'])),
    }
    for name, (pl, want) in cases.items():
        out = detail_out(chart, pl=pl)
        expect(f, name, surface(chart, out), want)
        if want[1]:
            tbi.resolved_widget(chart, 'Alert', 'composition-detail-cluster-down', out, {'name': 'demo', 'namespace': 'tenant-bob'}, f'placement Alert ({name})')
    # ABSENT: the connection, in the words the page always used.
    expect(f, 'absent, Healthy: quiet', surface(chart, detail_out(chart)), ('Ready', False, None, ['prod-eu · Healthy']))
    expect(f, 'absent, Down: the old warning, the old pill',
           surface(chart, detail_out(chart, target='prod-us', conn='Down')),
           ('Unknown', True, ('prod-us is unreachable', 'This status was copied from the cluster before it went down and may be out of date.', 'warning'), ['prod-us · Down']))
    # LOCAL: no placement, the hub, nothing.
    expect(f, 'local: the hub, quiet', surface(chart, detail_out(chart, target='', conn='')), ('Ready', False, None, ['This platform']))
    # PLACEMENT WINS: fresh Placed on a Down probe is quiet, and the Metadata row keeps the connection's word.
    expect(f, 'placement present beats the connection', surface(chart, detail_out(chart, target='prod-us', conn='Down', pl=placement('Placed', target='prod-us'))),
           ('Ready', False, None, ['prod-us · Down']))
    # The time is the browser's: a Descriptions item with format ago and the ISO time, only while core-provider wrote one.
    items = lambda out: tbi.jq(chart.expression('Descriptions', 'descriptions-composition-detail-status-remote-copy', 'items'), out)
    last = lambda out: [i for i in items(out) if i['label'] == 'Last mirrored']
    expect(f, 'Last mirrored: the ISO time, written ago in the browser', last(detail_out(chart, pl=placement('Placed', mirrored_ago=90))),
           [{'label': 'Last mirrored', 'labelKey': 'app.compositions.built-from.last-mirrored', 'value': ts(90), 'format': 'ago', 'valueStyle': 'text'}])
    expect(f, 'Last mirrored: not drawn without a placement, or without a time', (last(detail_out(chart)), last(detail_out(chart, pl=placement('Placed', mirrored_ago=None)))), ([], []))
    page = chart.get('Flex', 'page-composition-detail')
    expect(f, 'the Alert the page can mount is declared', 'composition-detail-cluster-down' in {r['id'] for r in page['spec']['resourcesRefs']['items']}, True)
    return f


def check_a_remote_composition_draws_no_figures_derived_from_its_resources(chart):
    """The resources of a remote composition are on its cluster; this platform reads none of them. The Resources tab says where they are
    (one info Alert and the link to the cluster), and the Status card draws no verdict, rail, counts or problems built from that read."""
    f = []
    ids = lambda kind, name, out: [i['resourceRefId'] for i in tbi.jq(chart.expression(kind, name, 'items'), out)]
    local_tab = ['composition-detail-architecture-row', 'card-composition-detail-resources-graph', 'card-composition-detail-relations']
    derived = ['composition-detail-rollout', 'composition-detail-status-verdict', 'list-composition-detail-problems']
    # A Ready composition's card is the rollout block (headline, evidence, bar, stages) and the problems: the verdict and the rail step aside.
    local_derived = ['composition-detail-rollout', 'list-composition-detail-problems']
    for label, out, tab, status_has in (('remote', detail_out(chart), ['composition-detail-remote-resources'], False),
                                        ('remote on a Down cluster', detail_out(chart, target='prod-us', conn='Down'), ['composition-detail-remote-resources'], False),
                                        ('local', detail_out(chart, target='', conn=''), local_tab, True)):
        expect(f, f'{label}: the Resources tab', ids('Flex', 'composition-detail-resources', out), tab)
        got = ids('Card', 'card-composition-detail-status', out)
        expect(f, f'{label}: the Status card draws the figures derived from the resources read', [i for i in derived if i in got], local_derived if status_has else [])
        expect(f, f'{label}: the Status card keeps the incidents', 'composition-incidents' in got, True)
        expect(f, f'{label}: the status slot heads the left column (no Resources or Reconcile panel repeating it)', [i['resourceRefId'] for i in chart.get('Flex', 'composition-detail-main')['spec']['widgetData']['items']][:1],
               ['composition-detail-status-slot'])
    out = detail_out(chart)
    alert = (tbi.jq(chart.expression('Alert', 'composition-detail-remote-resources', 'titleKey'), out), tbi.jq(chart.expression('Alert', 'composition-detail-remote-resources', 'titleParams'), out),
             chart.get('Alert', 'composition-detail-remote-resources')['spec']['widgetData']['type'])
    expect(f, 'the Alert says where they are, by catalog key with the cluster as its parameter', alert, ('app.compositions.detail.remote-title', {'cluster': 'prod-eu'}, 'info'))
    tbi.resolved_widget(chart, 'Alert', 'composition-detail-remote-resources', out, {'name': 'demo', 'namespace': 'tenant-bob'}, 'remote resources Alert')
    notice = chart.get('Alert', 'composition-detail-remote-resources')['spec']
    expect(f, 'the way to the cluster page is the notice\'s own action, not a card of its own in the tab', (notice['widgetData'].get('actions'), [r['id'] for r in notice['resourcesRefs']['items']]),
           ([{'resourceRefId': 'composition-detail-cluster'}], ['composition-detail-cluster']))
    button = chart.get('Button', 'composition-detail-cluster')['spec']
    expect(f, 'that action is the Button to the cluster page: its label key, and its target from the server-built cluster href', (button['widgetData'].get('labelKey'), 'cluster.href' in str(button['widgetDataTemplate'])), ('app.compositions.detail.view-cluster', True))
    expect(f, 'the Resources tab lists no card of its own for it', 'composition-detail-cluster' in str(chart.get('Flex', 'composition-detail-resources')['spec']), False)
    page = chart.get('Flex', 'composition-detail-resources')
    expect(f, 'the tab can mount what it names', sorted(r['id'] for r in page['spec']['resourcesRefs']['items']), sorted(['composition-detail-remote-resources', 'card-composition-detail-remote-list', 'composition-detail-architecture-row', 'card-composition-detail-resources-graph', 'card-composition-detail-relations']))
    return f


def two_definitions_out(chart, labels=True, crds_has_b=False, pl=None):
    """A composition of definition bp-b (cluster-b, Down) when bp-a (cluster-a, Healthy) serves the SAME kind. bp-a is read first."""
    live = {'kind': 'K', 'apiVersion': 'composition.krateo.io/v1',
            'metadata': {'name': 'demo', 'namespace': 'tenant-bob', 'creationTimestamp': ts(86400),
                         'labels': ({'krateo.io/composition-definition-name': 'bp-b', 'krateo.io/composition-definition-namespace': 'krateo-system'} if labels else {})},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}}
    if pl is not None:
        live['status']['placement'] = pl
    crds = [dict(BASE_CD, cdName='bp-a', target='cluster-a')] + ([dict(BASE_CD, cdName='bp-b', target='cluster-b')] if crds_has_b else [])
    data = {'crds': crds, 'cds': [{'name': 'bp-a', 'ns': 'krateo-system', 'target': 'cluster-a'}, {'name': 'bp-b', 'ns': 'krateo-system', 'target': 'cluster-b'}],
            'targets': [{'name': 'cluster-a', 'ns': 'krateo-system', 'conn': 'Healthy'}, {'name': 'cluster-b', 'ns': 'krateo-system', 'conn': 'Down'}],
            'found': [live], 'name': 'demo', 'namespace': 'tenant-bob'}
    return tbi.jq(chart.get('RESTAction', 'composition-detail')['spec']['filter'], data)


def check_the_detail_names_the_definition_the_composition_names(chart):
    """Two definitions serve one kind, one local-looking and healthy, one on a Down cluster. The composition's own labels
    name the second; the page must say the second: cluster, banner and blueprint link. The kind alone never decides."""
    f = []
    for label, kw in (('definition missing from the served-kind list', {}), ('definition in both lists', {'crds_has_b': True})):
        out = two_definitions_out(chart, **kw)
        expect(f, f'{label}: cluster', (out['cluster']['name'], out['cluster']['down'], out['cluster']['href']), ('cluster-b', True, '/clusters/krateo-system/cluster-b'))
        expect(f, f'{label}: blueprint', (out['blueprintName'], out['blueprintHref']), ('bp-b', '/blueprints/krateo-system/bp-b'))
        s = surface(chart, out)
        expect(f, f'{label}: pill, banner, Metadata row', (s[0], s[1], s[2] and s[2][0], s[3]), ('Unknown', True, 'cluster-b is unreachable', ['cluster-b \u00b7 Down']))
    # No labels: the owner is not recorded. No blueprint, no cluster, however many definitions serve the kind and whatever the placement
    # names (a target join is unsound: two definitions of one namespace may share a target).
    for label, kw in (('unlabelled, two definitions of the kind', {'crds_has_b': True}), ('unlabelled, exactly one definition serves the kind', {'crds_has_b': False}), ('unlabelled, placement names a target', {'pl': placement('TargetUnreachable', 'i/o timeout', target='cluster-b')})):
        out = two_definitions_out(chart, labels=False, **{'crds_has_b': True, **kw})
        expect(f, f'{label}: no cluster, no blueprint, owner not recorded', (out['cluster']['name'], out['blueprintName'], out['blueprintHref'], out['ownerKnown']), ('', '', '/blueprints', False))
        rows = [i['value'] for i in tbi.jq(chart.expression('Descriptions', 'descriptions-composition-detail-built-from', 'items'), out) if i['label'] == 'Cluster']
        expect(f, f'{label}: no Cluster row (nothing is known, so nothing is said)', rows, [])
        expect(f, f'{label}: View blueprint opens the blueprints index', tbi.jq(chart.expression('Button', 'composition-detail-blueprint', 'actions'), out)['navigate'][0]['path'], '/blueprints')
    return f


# --------------------------------------------------------------------------------------------------------------
# Deployed on
# --------------------------------------------------------------------------------------------------------------
NS = 'krateo-system'


def cdobj(name, target=None, url='oci://ghcr.io/acme/charts/payments-api', repo='', ns=NS, ready='True', reason='Available', kind='PaymentsApi',
          version='v1-4-2'):
    spec = {'chart': {'url': url, 'repo': repo, 'version': '1.4.2'}}
    if target:
        spec['deploy'] = {'targetRef': {'name': target}}
    st = {'conditions': [{'type': 'Ready', 'status': ready, 'reason': reason}, {'type': 'Synced', 'status': 'True', 'reason': 'Observed'}]}
    if kind:
        st.update({'kind': kind, 'resource': kind.lower() + 's', 'apiVersion': 'composition.krateo.io/' + version})
    return {'metadata': {'name': name, 'namespace': ns}, 'spec': spec, 'status': st}


def tgt(name, conn='Healthy', version='v1.36.2', ns=NS, reason=None, msg=''):
    ready = 'True' if conn == 'Healthy' else 'False'
    c = {'type': 'Ready', 'status': ready, 'reason': reason or ('Available' if ready == 'True' else 'Unreachable'), 'lastTransitionTime': ts(600)}
    if msg:
        c['message'] = msg
    return {'metadata': {'name': name, 'namespace': ns}, 'spec': {}, 'status': {'connectionStatus': conn, 'version': version, 'conditions': [c]}}


def comp(name, cd, cd_ns=NS):
    return {'metadata': {'name': name, 'namespace': 'team-a', 'labels': {'krateo.io/composition-definition-name': cd, 'krateo.io/composition-definition-namespace': cd_ns}}}


class Err:
    def __init__(self, value):
        self.value = value


def resolve_blueprint(chart, origin, cds, targets, comps, name=None, ns=NS, errors=None):
    """snowplow's resolution of blueprint-detail for the stages this page adds: the origin (compdef), the definitions
    (peers), the targets, and the compositions per Kind (peerComps, one list per iterator element, by path). A step's
    filter sees the WHOLE dictionary with its own key set to the response. Returns (output, the paths dialled)."""
    ra = chart.get('RESTAction', 'blueprint-detail')
    data = {'namespace': ns, 'name': name if name is not None else origin['metadata']['name']}
    if origin:
        data['compdef'] = copy.deepcopy(origin)
    dialled = []
    for step in ra['spec']['api']:
        n = step['name']
        if n not in ('peers', 'targets', 'peerComps'):
            if errors and n in errors:   # a stage this model does not resolve, only failed (peerCompsShared)
                data.setdefault(step.get('errorKey', 'error'), []).append(errors[n])
            continue
        raw = {'peers': cds, 'targets': targets}.get(n)
        key = step.get('errorKey', 'error')
        if errors and n in errors:
            assert step.get('continueOnError'), f'{n} fails without continueOnError'
            data.setdefault(key, []).append(errors[n])
            continue
        it = (step.get('dependsOn') or {}).get('iterator')
        if it:
            elements = tbi.jq(it, data)
            parts = []
            for el in elements:
                path = tbi.jq(expr(step['path']), el)
                dialled.append(path)
                parts.append(tbi.jq(step['filter'], dict(data, **{n: {'items': comps.get(path, [])}})))
            data[n] = [x for part in parts for x in part]
        else:
            data[n] = tbi.jq(step['filter'], dict(data, **{n: {'items': raw}})) if step.get('filter') else raw
    # The other stages are not what this checks: absent keys are what an unserved step leaves.
    return tbi.jq(ra['spec']['filter'], data), dialled


def rows_of(out):
    return [(r['cluster'], r['href'], r['healthLabel'], r['compositions'], r['name'], r['color']) for r in out['deployedOn']['rows']]


def check_deployed_on_lists_the_definitions_of_this_chart(chart):
    f = []
    origin = cdobj('payments-api')                      # runs on the hub
    cds = [origin, cdobj('payments-api-prod-eu', 'prod-eu'), cdobj('payments-api-prod-us', 'prod-us'),
           cdobj('payments-api-staging', 'staging', ready='False', reason='RemoteChartUnreachable'),
           cdobj('other-chart', 'prod-eu', url='oci://ghcr.io/acme/charts/other'),          # another chart: not listed
           cdobj('payments-api-eu-b', 'prod-eu', ns='other-ns')]                           # same chart, another namespace: listed
    targets = [tgt('prod-eu'), tgt('prod-us', 'Down', msg='target discovery failed: i/o timeout', reason='Unreachable'),
               tgt('staging', version='v1.36.0'), tgt('prod-eu', ns='other-ns')]
    comps = {'/apis/composition.krateo.io/v1-4-2/paymentsapis': [comp('c1', 'payments-api'), comp('c2', 'payments-api'), comp('c3', 'payments-api-prod-us'),
                                                                 comp('c4', 'other-chart'), comp('c5', 'payments-api-eu-b', 'other-ns'), comp('nolabel', '', '')]}
    out, dialled = resolve_blueprint(chart, origin, cds, targets, comps)
    expect(f, 'the hub first, then the clusters by name (then the definition); each with its link, health and count',
           rows_of(out),
           [('This platform (hub)', '', '', 2, 'payments-api', 'green'),
            ('prod-eu', '/clusters/other-ns/prod-eu', 'Healthy', 1, 'payments-api-eu-b', 'green'),
            ('prod-eu', '/clusters/krateo-system/prod-eu', 'Healthy', 0, 'payments-api-prod-eu', 'green'),
            ('prod-us', '/clusters/krateo-system/prod-us', 'Down', 1, 'payments-api-prod-us', 'red'),
            ('staging', '/clusters/krateo-system/staging', 'Healthy', 0, 'payments-api-staging', 'red')])
    expect(f, 'it names no other chart\'s definition', any(r['name'] == 'other-chart' for r in out['deployedOn']['rows']), False)
    expect(f, 'one list per kind and version, the origin\'s included', dialled, ['/apis/composition.krateo.io/v1-4-2/paymentsapis'])
    by = {r['name']: r for r in out['deployedOn']['rows']}
    expect(f, 'a Down target says why, as every picker words it', by['payments-api-prod-us']['detail'],
           'payments-api-prod-us · 1 composition · prod-us is Down: Unreachable')
    # core-provider 2.13.183: a target whose kubeconfig holds no credential of its own is named with its own words; an unknown reason says its message.
    cds3 = [origin, cdobj('payments-api-e', 'e'), cdobj('payments-api-f', 'f')]
    out3, _ = resolve_blueprint(chart, origin, cds3, [tgt('e', 'Down', msg='kubeconfig user gets its credential from exec', reason='CredentialsNotExplicit'),
                                                      tgt('f', 'Down', msg='a reason from the future', reason='SomeFutureReason')], comps)
    by3 = {r['name']: r for r in out3['deployedOn']['rows']}
    expect(f, 'CredentialsNotExplicit and an unknown reason', (by3['payments-api-e']['detail'], by3['payments-api-f']['detail']),
           ('payments-api-e · 0 compositions · e is Down: Credential not in the Secret', 'payments-api-f · 0 compositions · f is Down: a reason from the future'))
    expect(f, 'a not-ready definition says so beside a Healthy target', by['payments-api-staging']['detail'].startswith('payments-api-staging · 0 compositions · not ready: '), True)
    expect(f, 'another namespace is named', by['payments-api-eu-b']['detail'], 'payments-api-eu-b · 1 composition · other-ns')
    expect(f, 'the origin is the current one', [r['name'] for r in out['deployedOn']['rows'] if r['current']], ['payments-api'])
    expect(f, 'the card is drawn', out['deployedOn']['show'], True)
    # The same chart on another version has its own version of the Kind. With conversion None one list, at any served version, returns EVERY stored
    # object of the Kind, whatever version each was written on, so a kind is read ONCE, at its highest version, and the compositions are told apart
    # by the labels they carry (the definition's name and namespace), not by the version they were listed at. A composition with no label counts nowhere.
    v2 = cdobj('payments-api-prod-eu', 'prod-eu', version='v2-0-0')
    stored = [comp('c1', 'payments-api'), comp('c2', 'payments-api'), comp('n1', 'payments-api-prod-eu'), comp('n2', 'payments-api-prod-eu'), comp('nolabel', '', '')]
    comps2 = {'/apis/composition.krateo.io/v1-4-2/paymentsapis': stored, '/apis/composition.krateo.io/v2-0-0/paymentsapis': stored}
    out, dialled = resolve_blueprint(chart, origin, [origin, v2], [tgt('prod-eu')], comps2)
    expect(f, 'a definition on another version is counted by its labels from the one list of the kind', [(r['name'], r['compositions']) for r in out['deployedOn']['rows']],
           [('payments-api', 2), ('payments-api-prod-eu', 2)])
    expect(f, 'the kind is listed once, at its highest version', sorted(dialled), ['/apis/composition.krateo.io/v2-0-0/paymentsapis'])
    return f


def check_deployed_on_degrades_honestly(chart):
    f = []
    origin = cdobj('payments-api', 'prod-eu')
    targets = [tgt('prod-eu')]
    # The caller may list no definitions: the origin is still a row.
    out, _ = resolve_blueprint(chart, origin, [], targets, {})
    expect(f, 'no readable peers: the origin alone', rows_of(out), [('prod-eu', '/clusters/krateo-system/prod-eu', 'Healthy', 0, 'payments-api', 'green')])
    expect(f, 'one remote definition is worth showing', out['deployedOn']['show'], True)
    # A target the caller may not list reads Unknown, and still names its cluster.
    out, _ = resolve_blueprint(chart, origin, [origin], [], {})
    expect(f, 'target not listable: Unknown, gray, named', [(r['cluster'], r['healthLabel'], r['color']) for r in out['deployedOn']['rows']], [('prod-eu', 'Unknown', 'gray')])
    expect(f, 'it says it cannot be read, not that it is down', out['deployedOn']['rows'][0]['detail'], 'payments-api · 0 compositions · prod-eu could not be read, so its health is not known')
    # A composition read that failed is not a 0.
    out, _ = resolve_blueprint(chart, origin, [origin], targets, {}, errors={'peerComps': {'code': 503}})
    expect(f, 'compositions unread: not 0', [(r['compositions'], r['detail']) for r in out['deployedOn']['rows']], [(None, 'payments-api · compositions not read')])
    expect(f, 'and the read failure is said', out['deployedOn']['readFailed'], True)
    # The by-name reads of the compositions shared with the caller are part of the count: when they failed the count may be too low, so it is not given as one.
    out, _ = resolve_blueprint(chart, origin, [origin], targets, {}, errors={'peerCompsShared': {'code': 503}})
    expect(f, 'shared compositions unread: not 0 either', [(r['compositions'], r['detail']) for r in out['deployedOn']['rows']], [(None, 'payments-api · compositions not read')])
    expect(f, 'and that failure is said too', out['deployedOn']['readFailed'], True)
    # A lone local definition adds nothing the page does not say: no card.
    local = cdobj('payments-api')
    out, _ = resolve_blueprint(chart, local, [local], [], {})
    expect(f, 'one local definition: no card', (out['deployedOn']['show'], out['deployedOn']['count']), (False, 1))
    # A chart with neither url nor repo matches only itself.
    bare = cdobj('bare', url='', repo='')
    out, _ = resolve_blueprint(chart, bare, [bare, cdobj('other', url='', repo='')], [], {})
    expect(f, 'no chart identity: itself only', [r['name'] for r in out['deployedOn']['rows']], ['bare'])
    # A repo-installed blueprint matches on its repo.
    r1 = cdobj('a', url='', repo='payments-api')
    out, _ = resolve_blueprint(chart, r1, [r1, cdobj('b', 'prod-eu', url='', repo='payments-api')], targets, {})
    expect(f, 'repo identity', [r['name'] for r in out['deployedOn']['rows']], ['a', 'b'])
    # No origin read (the route names nothing): no rows, no card.
    out, _ = resolve_blueprint(chart, {}, [], [], {}, name='')
    expect(f, 'nothing read: no card', (out['deployedOn']['show'], out['deployedOn']['rows']), (False, []))
    return f


def check_the_card_is_mounted_and_drawn(chart):
    f = []
    origin = cdobj('payments-api')
    cds = [origin, cdobj('payments-api-prod-eu', 'prod-eu')]
    out, _ = resolve_blueprint(chart, origin, cds, [tgt('prod-eu')], {})
    col = tbi.jq(chart.expression('Flex', 'blueprint-detail-col-left', 'items'), out)
    expect(f, 'the column mounts Deployed on after the running compositions, and the Versions card (card-blueprint-detail-info) ends it (the drawing: a page with few inputs has less empty space on the left; no contents card when nothing is recorded)', [i['resourceRefId'] for i in col],
           ['card-blueprint-detail-compositions', 'card-blueprint-detail-deployed-on', 'card-blueprint-controller', 'card-blueprint-detail-info'])
    declared = {r['id'] for r in chart.get('Flex', 'blueprint-detail-col-left')['spec']['resourcesRefs']['items']}
    expect(f, 'the column declares what it can mount', 'card-blueprint-detail-deployed-on' in declared, True)
    one, _ = resolve_blueprint(chart, cdobj('payments-api'), [cdobj('payments-api')], [], {})
    expect(f, 'a lone local definition (the sparse case: evidence shown, no inputs, nothing running): the Conditions card stands on the left, above the controller card and the Versions card, which ends the column', [i['resourceRefId'] for i in tbi.jq(chart.expression('Flex', 'blueprint-detail-col-left', 'items'), one)],
           ['card-blueprint-detail-compositions', 'card-blueprint-detail-conditions', 'card-blueprint-controller', 'card-blueprint-detail-info'])
    expect(f, 'and the right column does not list the Conditions card in that scene', 'card-blueprint-detail-conditions' in [i['resourceRefId'] for i in tbi.jq(chart.expression('Flex', 'blueprint-detail-col-right', 'items'), one)], False)
    card = chart.get('Card', 'card-blueprint-detail-deployed-on')['spec']['widgetData']
    expect(f, 'the card is titled Deployed on', card['title'], 'Deployed on')
    listy = tbi.resolved_widget(chart, 'Listy', 'blueprint-detail-deployed-on', out, {}, 'deployed on')['spec']['widgetData']
    expect(f, 'the Listy gets the rows', [r['name'] for r in listy['dataSource']], ['payments-api', 'payments-api-prod-eu'])
    expect(f, 'a remote row opens its cluster; the hub row has nothing to open', [r['href'] for r in listy['dataSource']], ['', '/clusters/krateo-system/prod-eu'])
    t = listy['itemTemplate']
    expect(f, 'the row is cluster, definition and health', (t['primaryText'], t['subPrimaryText'], t['secondaryText'], t['navigateTo']), ('{cluster}', '{detail}', '{healthLabel}', '{href}'))
    return f


def check_deploy_copy_names_deployed_on(chart):
    f = []
    ra = chart.get('RESTAction', 'fleet-rollout-formdef')
    out = tbi.jq(ra['spec']['filter'], {'name': 'payments-api', 'namespace': NS, 'compdef': cdobj('payments-api', 'prod-eu'), 'targets': [tgt('prod-eu')]})
    text = ' '.join(' '.join(p['text'] for p in n['paragraphs']) for n in out['notices'])
    expect(f, 'the confirm copy says where the results are listed', 'Deployed on' in text, True)
    return f


AGO_JQ = re.compile(r'\\d+\\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hrs?|hours?|d|days?)\\s+ago|just now', re.I)


def walk(v):
    if isinstance(v, dict):
        for x in v.values():
            yield from walk(x)
    elif isinstance(v, list):
        for x in v:
            yield from walk(x)
    elif isinstance(v, str):
        yield v


PLACE_KEYS = ('cluster', 'clusterHub', 'clusterConn', 'clusterDown', 'clusterTone', 'statusUntrusted', 'placeState', 'placeLabel', 'placeText',
              'placeShow', 'railState', 'state', 'assessable', 'rail')


def strip_comments(text):
    return re.sub(r'\{\{/\*.*?\*/\}\}', '', text, flags=re.S)


def check_a_down_row_says_it_once(chart):
    """When the notice over the list already names the Down cluster the page is filtered to, a row on it does not repeat the same
    sentence (the card would be a line taller for nothing). The row keeps the sentence when it says more than the notice (the controller's
    own message), and when no filter names a cluster at all (no notice does). A row on a cluster outside the filter is not listed, so that case does not arise."""
    f = []
    items = [item('quiet', 'eu-bp', placement('TargetUnreachable')), item('said', 'eu-bp', placement('TargetUnreachable', 'dial tcp: i/o timeout')),
             item('healthy-eu', 'eu-bp', placement('Placed', mirrored_ago=60))]
    desc = lambda out: {r['name']: r['description'] for r in out['rows']}
    filtered = listing(chart, items, {'status': 'all', 'cluster': 'prod-eu'})
    expect(f, 'the notice names the cluster: the row with nothing more to say is quiet', (filtered['clusterNotice']['show'], desc(filtered)['quiet']), (True, ''))
    expect(f, 'the controller message is more than the notice says: kept', desc(filtered)['said'] != '', True)
    unfiltered = listing(chart, items)
    expect(f, 'no filter, no notice: the row keeps its sentence', (unfiltered['clusterNotice']['show'], desc(unfiltered)['quiet'] != ''), (False, True))
    return f


def check_no_time_is_formatted_in_jq_or_derived_from_now(chart):
    """snowplow caches a RESTAction's output (a lazy L1 TTL of 3600 s, no resync), so anything a jq `now` computes is frozen
    at the moment it was resolved, and when mirroring stops the Composition stops changing, so a "fresh" verdict would
    never be recomputed. A time reaches the page as an ISO value the browser writes."""
    f = []
    fixtures = [item('old', 'eu-bp', placement('Placed', mirrored_ago=22 * 60)), item('ancient', 'eu-bp', placement('Placed', mirrored_ago=30 * 86400)),
                item('fresh', 'eu-bp', placement('Placed', mirrored_ago=30)), item('failing', 'eu-bp', placement('MirrorFailing', MSG)),
                item('pending', 'eu-bp', placement('Pending', 'seeding')), item('absent-down', 'us-bp'), item('local', 'hub-bp')]
    outs = {'compositions-list': listing(chart, fixtures), 'composition-detail': detail_out(chart, pl=placement('Placed', mirrored_ago=40 * 60))}
    for name, out in outs.items():
        bad = [t for t in walk(out) if AGO_JQ.search(t)]
        expect(f, f'{name}: no jq-formatted age in its output', bad, [])
    # THE CONTROL OF `now`: the same fixtures resolved at a clock a day later must give the same placement answer. A field
    # derived from `now` (a stale flag, an age) would differ.
    def placement_view(clock):
        tbi.CLOCK = clock
        try:
            lst = listing(chart, fixtures)
            det = detail_out(chart, pl=placement('Placed', mirrored_ago=40 * 60))
        finally:
            tbi.CLOCK = NOW.timestamp()
        return ([{k: i.get(k) for k in PLACE_KEYS} for i in lst['list'] if i['name'] in {x['name'] for x in fixtures}],
                [r['description'] for r in lst['rows'] if r['name'] in ('old', 'ancient', 'failing')], det['placement'], det['cluster'])
    expect(f, 'the placement answer does not move with the clock (nothing in it is derived from now)',
           placement_view(NOW.timestamp()) == placement_view(NOW.timestamp() + 86400 * 3), True)
    # The defs and the placement lines of the two RESTActions never read the clock.
    for path in ('portal/templates/_placement.tpl', 'compositions-page/templates/_placement.tpl'):
        text = strip_comments(open(os.path.join(HELM, path), encoding='utf-8').read())
        expect(f, f'{path}: no `now`, no placementAgo, no minutes arithmetic, no stale branch', (bool(re.search(r'\bnow\b', text)), 'placementAgo' in text, '/ 60' in text, 'stale' in text.lower()), (False, False, False, False))
    for ra in ('compositions-list', 'composition-detail'):
        text = strip_comments(open(os.path.join(HELM, 'portal' if ra == 'compositions-list' else 'compositions-page', 'templates', f'restaction.{ra}.yaml'), encoding='utf-8').read())
        expect(f, f'{ra}: placementNote is never given the clock', re.findall(r'placementNote\([^)]*now[^)]*\)', text), [])
    # A Placed composition, however old, draws no Alert and does not touch the pill: the page is as for a quiet one.
    for ago in (60, 22 * 60, 30 * 86400):
        d = surface(chart, detail_out(chart, pl=placement('Placed', mirrored_ago=ago)))
        expect(f, f'Placed, last mirrored {ago} s ago: no Alert, the pill is the status', (d[0], d[1], d[2]), ('Ready', False, None))
    return f


def check_the_age_is_passed_through_as_iso(chart):
    f = []
    iso = ts(40 * 60)
    out = detail_out(chart, pl=placement('Placed', mirrored_ago=40 * 60))
    expect(f, 'the detail carries the ISO time core-provider wrote, not an age', (out['placement']['mirroredAt'], 'ago' in str(out['placement']).lower().replace('{ago:', '')), (iso, False))
    items = tbi.jq(chart.expression('Descriptions', 'descriptions-composition-detail-status-remote-copy', 'items'), out)
    expect(f, 'a Descriptions item with format ago', [i for i in items if i['label'] == 'Last mirrored'], [{'label': 'Last mirrored', 'labelKey': 'app.compositions.built-from.last-mirrored', 'value': iso, 'format': 'ago', 'valueStyle': 'text'}])
    for label, pl in (('no placement', None), ('a placement with no time', placement('Placed', mirrored_ago=None)),
                      ('a time that is not one', dict(placement('Placed'), lastMirroredAt='yesterday }{ago:x'))):
        o = detail_out(chart, pl=pl)
        expect(f, f'{label}: no Last mirrored item', [i for i in tbi.jq(chart.expression('Descriptions', 'descriptions-composition-detail-status-remote-copy', 'items'), o) if i['label'] == 'Last mirrored'], [])
    # The problem states keep their Alerts, and carry the time as an item too.
    out = detail_out(chart, pl=placement('MirrorFailing', MSG, mirrored_ago=7200))
    expect(f, 'MirrorFailing: its Alert, and the age beside it', (surface(chart, out)[1], placement_item(chart, out)), (True, iso_of(7200)))
    # The list does not carry it: the exceptions-only rule.
    lst = listing(chart, [item('x', 'eu-bp', placement('Placed', mirrored_ago=90))])
    expect(f, 'the list has no age anywhere', [t for t in walk(lst) if '{ago:' in t or 'mirroredAt' in t], [])
    return f


def placement_item(chart, out):
    return [i['value'] for i in tbi.jq(chart.expression('Descriptions', 'descriptions-composition-detail-status-remote-copy', 'items'), out) if i['label'] == 'Last mirrored'][0]


def iso_of(seconds):
    return ts(seconds)


CHECKS = [check_a_down_row_says_it_once, check_each_state_in_the_list, check_no_time_is_formatted_in_jq_or_derived_from_now, check_the_age_is_passed_through_as_iso, check_placement_wins_over_the_connection, check_the_table_cell_and_the_status_pill,
          check_the_detail_says_the_same, check_the_detail_names_the_definition_the_composition_names, check_a_remote_composition_draws_no_figures_derived_from_its_resources, check_deployed_on_lists_the_definitions_of_this_chart, check_deployed_on_degrades_honestly,
          check_the_card_is_mounted_and_drawn, check_deploy_copy_names_deployed_on]


def main():
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    if '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('compositions-page', 'blueprints-page')
        print(f'validating against frontend-crds {version}, the floor these charts declare')
    docs = []
    for name in ('portal', 'compositions-page', 'blueprints-page'):
        docs += tbi.render(os.path.join(HELM, name))
    chart = tbi.Chart(docs)
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
