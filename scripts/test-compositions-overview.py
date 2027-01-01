#!/usr/bin/env python3
"""
test-compositions-overview — /compositions as a dashboard (the /incidents layout, mockup A4), over the
charts' own jq.

WHAT IT GUARDS:
  - a ReconcilePaused composition is Paused: its own state, never counted Ready or healthy (it
    reports Ready=True on purpose, and the old RA counted it healthy);
  - the state chips are the page's filter: Needs attention (NotReady, Degraded,
    Drift; never Paused, decided 2026-11-25) by default, then each state some composition is in, in
    triage order, then All,
    each counted over the scope; ?status= keeps the old values (healthy, failed, degraded, drift,
    pending, paused), any case, several, and `all`;
  - the five figures: NotReady, Degraded, Drift, Paused, Ready (in how many kinds), coloured only
    above 0, "—" and "could not be read" when nothing was read;
  - one card per composition in the state, triage order, the first 48 and a line for the rest; the
    sentence in their place when there is none, or the read failed;
  - the charts: by state, by kind (a row narrows to the kind), needing attention longest (only while
    there are any);
  - a kind or a search a link carries narrows everything and is a removable chip; Clear all keeps
    the scope, the state and the view;
  - ?view=table keeps today's server-paged table, filtered; the view and scope chips keep every
    param; Ask Agentiko keeps every param and names the view;
  - every widget of the page declares the page's filter keys;
  - WHERE EACH COMPOSITION RUNS (remote-deploy J4): its blueprint's targetRef, else "This platform";
    the target's connection read from the target in the CD's own namespace; a blueprint the caller
    cannot read leaves the cluster empty, never "This platform"; a Down cluster makes the status
    Unknown (not Ready, not Needs attention); ?cluster= filters, the chip group follows the facet,
    the warning names a picked Down cluster; the krateo.io/target annotation and every Secret are
    never read;
  - a paused composition never needs attention: not in Needs attention, its count, by kind,
    needing attention longest or Ask Agentiko's list; with only paused ones the default list is
    empty and its sentence points to the Paused chip, saying nothing is wrong;
  - the attention set is written once, portal.compositionStateDefs' compositionNeedsAttention (and
    its byte-identical copies): a second definition anywhere in helm/ fails.
compositions-list lives in helm/portal; the widgets in helm/compositions-page.

Usage: test-compositions-overview.py [--crds DIR]. JQ=gojq runs the same on snowplow's engine.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import datetime
import glob
import json
import importlib.util
import os
import re
import sys
from urllib.parse import parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

NOW = tbi.one_clock('COMPOSITIONS_OVERVIEW_NOW')   # ONE clock for the fixtures, the expectations and the filter's jq `now` (tbi.one_clock; the variable pins it)
KX = ['projects', 'namespace', 'scope', 'status', 'kind', 'cluster', 'q', 'view', 'pick', 'sort', 'order']


def ago(days):
    return (NOW - datetime.timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')


def comp(name, kind, ready='True', reason='Available', synced='True', wh=None, platform=False, days=10, msg='', since=None):
    """A composition as allCompositions' stage filter leaves it; `since` (days) dates its Ready and
    Synced transitions, absent as on a controller that does not set them."""
    at = {'lastTransitionTime': ago(since)} if since is not None else {}
    return {'uid': 'uid-' + name, 'name': name, 'ns': 'team-a', 'ts': ago(days), 'kind': kind,
            'av': 'composition.krateo.io/v1-0-0',
            'conditions': [{'type': 'Ready', 'status': ready, 'reason': reason, 'message': msg, **at},
                           {'type': 'Synced', 'status': synced, 'reason': 'ReconcileSuccess' if synced == 'True' else 'ReconcileError', **at}],
            'evaluated': None, 'managed': None, 'unreadable': None, 'wh': wh, 'whMsg': '', 'platform': platform}


WORK = ([comp(f'pub-{i:02d}', 'BuilderPublish', days=30 - i) for i in range(17)]
        + [comp('event-feedback', 'EventFeedback', reason='AvailablePartialCoverage', days=40)]
        + [comp('acme', 'AcmeFeedback', reason='ReconcilePaused', synced='False', days=38, msg='paused by an operator', since=2)]
        + [comp('orders', 'WebApp', ready='False', reason='Unavailable', msg='Deployment orders has no ready replica', since=0.25)]
        + [comp('web', 'WebApp', wh=False)]
        + [comp('cache', 'Redis', synced='False', since=3.5)]
        + [comp('locked', 'Redis', ready='Unknown', reason='ChildrenForbidden', msg='Composition health is unknown: cannot list pods')]
        + [comp('silent', 'Probe', ready='Unknown', reason='ZeroEvidence')]
        + [comp('new-one', 'Probe', ready='False', reason='Creating')])
PLATFORM = [comp('snowplow', 'Snowplow', platform=True), comp('authn', 'Authn', platform=True)]


def resolve(extras, items=None, err=None, cds=None, targets=None, more=None):
    ra = CH.get('RESTAction', 'compositions-list')
    data = dict(extras)
    data['allCompositions'] = WORK + PLATFORM if items is None else items
    if cds is not None:
        data['cds'] = cds
    if targets is not None:
        data['targets'] = targets
    if err:
        data['allCompositionsError'] = [err]
    data.update(more or {})
    return tbi.jq(ra['spec']['filter'], data)


def w(kind, name, out, extras=None):
    return tbi.resolved_widget(CH, kind, name, out, extras or {}, f'{kind} {name}')['spec']['widgetData']


def items(widget):
    return [i['resourceRefId'] for i in widget['items']]


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def chips(out):
    return [(c['label'], c['count'], c['active']) for c in out['stateChips']]


def check_paused_is_not_ready():
    f = []
    out = resolve({'status': 'all'})
    acme = [i for i in out['list'] if i['name'] == 'acme'][0]
    expect(f, 'ReconcilePaused: state and railState paused', (acme['state'], acme['railState']), ('paused', 'paused'))
    expect(f, 'not counted healthy anywhere', ('acme' in [i['name'] for i in out['list'] if i['state'] == 'healthy']), False)
    stats = {t['title']: t['value'] for t in out['stats']}
    expect(f, 'the figures count it Paused, and Ready without it', (stats['Paused'], stats['Ready']), ('1', '18'))
    expect(f, '?status=healthy does not hold it', 'acme' in [i['name'] for i in resolve({'status': 'healthy'})['filtered']], False)
    return f


def check_state_chips():
    f = []
    out = resolve({})
    expect(f, 'no ?status: Needs attention, and the chips in triage order with their counts', chips(out),
           [('Needs attention', 4, True), ('Not ready', 2, False), ('Degraded', 1, False),
            ('Drift', 1, False), ('Paused', 1, False), ('Unknown', 1, False), ('Pending', 1, False), ('Ready', 18, False), ('All', 25, False)])
    expect(f, 'Needs attention holds the attention states (ChildrenForbidden is failed), not the paused one', sorted(i['name'] for i in out['filtered']),
           ['cache', 'locked', 'orders', 'web'])
    expect(f, 'each chip keeps the scope and the view; in the Full list, whose default is All, Needs attention is the explicit one',
           [c['route'] for c in resolve({'scope': 'all', 'view': 'table', 'projects': 'team-a'})['stateChips']][:2],
           ['/compositions?projects=team-a&scope=all&status=attention&view=table', '/compositions?projects=team-a&scope=all&status=failed&view=table'])
    expect(f, 'in the Summary, Needs attention drops ?status',
           [c['route'] for c in resolve({'scope': 'all', 'projects': 'team-a'})['stateChips']][:2],
           ['/compositions?projects=team-a&scope=all', '/compositions?projects=team-a&scope=all&status=failed'])
    names = lambda out: sorted(i['name'] for i in out['filtered'])
    expect(f, '?status=failed', names(resolve({'status': 'failed'})), ['locked', 'orders'])
    expect(f, '?status=Failed (any case)', names(resolve({'status': 'Failed'})), ['locked', 'orders'])
    expect(f, '?status=drift,degraded (several): no chip is active', (names(resolve({'status': 'drift,degraded'})), [c[0] for c in chips(resolve({'status': 'drift,degraded'})) if c[2]]),
           (['cache', 'web'], []))
    out = resolve({'status': 'all'})
    expect(f, '?status=all: every composition, All active', (len(out['filtered']), [c[0] for c in chips(out) if c[2]]), (len(WORK), ['All']))
    quiet = [c for c in WORK if c['name'].startswith('pub-')]
    expect(f, 'a state with none is left out, Needs attention and All stay', chips(resolve({}, quiet)),
           [('Needs attention', 0, True), ('Ready', 17, False), ('All', 17, False)])
    expect(f, 'the picked state stays at 0', [c for c in chips(resolve({'status': 'paused'}, quiet)) if c[0] == 'Paused'], [('Paused', 0, True)])
    return f


def check_stats_and_empty():
    f = []
    out = resolve({})
    rows = [(t['title'], t['value'], t['detail'], t['tone']) for t in out['stats']]
    expect(f, 'the figures, as drawn (words for people: no Kubernetes condition names such as Synced=False or ReconcilePaused)', rows, [('Not ready', '2', 'of 25', 'failed'), ('Degraded', '1', 'workload or chart unhealthy', 'degraded'),
                                              ('Drift', '1', 'Not in sync with its chart', 'drift'), ('Paused', '1', 'Paused by an administrator', 'paused'),
                                              ('Ready', '18', '2 kinds', 'healthy')])
    expect(f, 'a tile names its title key and, where the caption is a fixed phrase, its detail key; composed captions have none',
           [(t['titleKey'], t.get('detailKey')) for t in out['stats']],
           [('app.compositions.state.failed', 'app.compositions.stats.detail-of'), ('app.compositions.state.degraded', 'app.compositions.stats.detail-degraded'),
            ('app.compositions.state.drift', 'app.compositions.stats.detail-drift'), ('app.compositions.state.paused', 'app.compositions.stats.detail-paused'), ('app.compositions.state.healthy', 'app.compositions.stats.detail-kinds')])
    expect(f, 'every state chip names its key beside its English label',
           [(c['label'], c['labelKey']) for c in out['stateChips']][:3],
           [('Needs attention', 'app.compositions.state.attention'), ('Not ready', 'app.compositions.state.failed'), ('Degraded', 'app.compositions.state.degraded')])
    expect(f, 'the scope chips name theirs',
           [(c['label'], c['labelKey']) for c in w('Listy', 'compositions-scope-chips', out, {})['dataSource']],
           [('My workloads', 'app.compositions.scope.chip-workloads'), ('Platform', 'app.compositions.scope.chip-platform'), ('Everything', 'app.compositions.scope.chip-all')])
    grid = w('Listy', 'compositions-cards', out)['grid']
    expect(f, 'the cards: one column below lg, two side by side at lg and xl (a card is a short block; one per row left the middle of the card empty)', (grid.get('column'), grid.get('lg'), grid.get('xl')), (1, 2, 2))
    one = w('Listy', 'compositions-cards', resolve({'status': 'all'}, WORK[:1]))['grid']
    expect(f, 'a lone card keeps the whole width (a two-column grid would leave the right half empty)', (one.get('lg'), one.get('xl')), (1, 1))
    cmap = w('Listy', 'compositions-cards', out)['itemTemplate']['color']['map']
    look = lambda o: [(t['title'], t['color'], t['highlight']) for t in o['stats']]
    expect(f, 'above 0, each Needs-attention figure wears its state\'s card colour, highlighted; Ready neutral', look(out),
           [('Not ready', cmap['failed'], True), ('Degraded', cmap['degraded'], True), ('Drift', cmap['drift'], True),
            ('Paused', cmap['paused'], True), ('Ready', '', False)])
    three = resolve({}, [comp(f'down-{i}', 'WebApp', ready='False', reason='Unavailable') for i in range(3)])
    expect(f, 'NotReady at 3: red and highlighted', (three['stats'][0]['value'], three['stats'][0]['color'], three['stats'][0]['highlight']), ('3', 'red', True))
    # ONE Degraded, orange (decided 2026-12-05): Ready=True with an unhealthy workload and Ready=False/Degraded (core-provider#828, the chart
    # projecting parts not ready) are the same state: one tile, orange (the attention colour, red stays for failed), in Needs attention, and
    # never Pending or NotReady.
    both = resolve({}, [comp('web', 'WebApp', wh=False), comp('chart', 'WebApp', ready='False', reason='Degraded', msg='cache: 0 of 2 replicas ready'),
                        comp('chart-wh', 'WebApp', ready='False', reason='Degraded', wh=False)])
    tile = next(t for t in both['stats'] if t['title'] == 'Degraded')
    expect(f, 'both kinds of Degraded count in the one tile, orange and highlighted', (tile['value'], tile['color'], tile['highlight']), ('3', 'orange', True))
    expect(f, 'neither kind is NotReady', next(t['value'] for t in both['stats'] if t['title'] == 'Not ready'), '0')
    expect(f, 'every Degraded composition is the degraded state, never pending or failed',
           {i['name']: (i['railState'], i['state']) for i in both['filtered']},
           {'web': ('degraded', 'degraded'), 'chart': ('degraded', 'degraded'), 'chart-wh': ('degraded', 'degraded')})
    expect(f, 'both kinds are in Needs attention', chips(both)[0], ('Needs attention', 3, True))
    expect(f, 'the figures do not follow the state chip', out['stats'], resolve({'status': 'healthy'})['stats'])
    quiet = [c for c in WORK if c['name'].startswith('pub-')]
    out = resolve({}, quiet)
    expect(f, 'quiet: each state still its tone, at 0', [(t['value'], t['tone']) for t in out['stats']][:4],
           [('0', 'failed'), ('0', 'degraded'), ('0', 'drift'), ('0', 'paused')])
    expect(f, 'quiet: a 0 is neutral and plain, never red or orange; Ready too', [(t['color'], t['highlight']) for t in out['stats']],
           [('', False)] * 5)
    expect(f, 'quiet: the sentence in place of the cards', (items(w('Card', 'compositions-list-card', out)), (lambda e: (e['textKey'], e['textParams']))(w('Paragraph', 'compositions-empty', out))),
           (['compositions-state-chips', 'compositions-empty'],
            ('app.compositions.empty.attention', {'scope': 'workloads', 'cause': '', 'paused': 0})))
    # Audit #77: with no composition in the scope there is nothing to count or chart, so the page draws one explained empty
    # state in place of the five zero figures and the two empty panels. It is never drawn for a quiet scope that HAS compositions.
    none = resolve({}, [])
    expect(f, 'none in the scope: header, scope, then one empty state; no figures, no list, no charts', items(w('Flex', 'page-compositions', none)),
           ['compositions-page-header', 'compositions-toolbar', 'compositions-empty-state', 'compositions-empty-actions'])
    expect(f, 'some in the scope, all quiet: the figures and the row stay', items(w('Flex', 'page-compositions', resolve({}, quiet)))[2:],
           ['compositions-main'])
    expect(f, 'a failed read is not "no compositions": the warning in the list card stays', items(w('Flex', 'page-compositions', resolve({}, [], err={'message': 'forbidden'})))[2:],
           ['compositions-main'])
    out = resolve({}, [], err={'message': 'compositiondefinitions is forbidden'})
    empty = w('Paragraph', 'compositions-empty', out)
    expect(f, 'nothing read: said, as a warning', (empty['textKey'], empty['textParams']['cause'], empty['type']),
           ('app.compositions.empty.read-failed-cause', 'denied', 'warning'))
    expect(f, 'nothing read: the figures are "—", never 0, orange and highlighted', {(t['value'], t['detail'], t['color'], t['highlight']) for t in out['stats']},
           {('', 'could not be read', 'orange', True)})
    expect(f, 'nothing read: no slice, no kind', (out['byState'], out['byKind']), ([], []))
    # Not read is never 0: the chips keep their routes and lose their numbers, and the charts (nothing to chart) are left out, the list card taking the width.
    sc = w('Listy', 'compositions-state-chips', out)['dataSource'] + w('Listy', 'compositions-scope-chips', out)['dataSource']
    expect(f, 'nothing read: no chip carries a number (never 0), each still has a route', ({c['count'] for c in sc}, all(c['route'] for c in sc)), ({''}, True))
    expect(f, 'nothing read: the charts are left out and the list card takes the whole width',
           ([(i['resourceRefId'], i['size']) for i in w('Row', 'compositions-main', out)['items']], items(w('Flex', 'compositions-side', out))), ([('compositions-list-card', 24)], []))
    # NOTHING SHARED IS NOT NOTHING THERE (walk, 28 Dec): a caller who may list definitions nowhere (the namespaces they may list them in were read, there are none, cluster-wide is no) and sees no composition.
    nothing = {'cds': [], 'cdListAll': [{'allowed': False}], 'cdReadNamespaces': []}
    nope = resolve({}, [], more=nothing)
    nsc = w('Listy', 'compositions-scope-chips', nope)['dataSource']
    expect(f, 'may list nowhere: the scope chips carry no number (a 0 would claim nothing exists), each keeps its route', ({c['count'] for c in nsc}, all(c['route'] for c in nsc)), ({''}, True))
    na = w('Alert', 'compositions-no-access', nope)
    expect(f, 'may list nowhere: one warning (a failed read\'s sentence, reason denied) and no empty state, no Create / Show platform buttons',
           (na['titleKey'], na['titleParams'], na['type'], items(w('Flex', 'page-compositions', nope))[2:]),
           ('app.compositions.empty.read-failed-reason', {'reason': 'denied'}, 'warning', ['compositions-no-access']))
    # Controls: allowed and empty stays "none here yet"; a failed read says it could not be read; a namespace or cluster-wide yes is not "nowhere".
    for label, more_, want in (('allowed cluster-wide and empty', {**nothing, 'cdListAll': [{'allowed': True}]}, 'app.compositions.empty.title'),
                               ('a namespace is readable', {**nothing, 'cdReadNamespaces': ['team-a']}, 'app.compositions.empty.title'),
                               ('the namespaces could not be read', {'cds': [], 'cdListAll': [{'allowed': False}], 'cdReadNamespacesError': ['boom']}, 'app.compositions.empty.title')):
        o = resolve({}, [], more=more_)
        expect(f, f'CONTROL {label}: stays "no compositions here yet", chips counted, buttons kept (only a clear no counts)',
               (w('Result', 'compositions-empty-state', o)['titleKey'], {c['count'] for c in w('Listy', 'compositions-scope-chips', o)['dataSource']} == {0}, items(w('Flex', 'page-compositions', o))[2:]),
               (want, True, ['compositions-empty-state', 'compositions-empty-actions']))
    # NO ANSWER IS NOT "NONE": empty, nowhere to list, the cluster-wide question unanswered (missing or failed) = the failed-read state: its sentence, chips without a number; rows that came back stay the rows.
    for label, more_ in (('no answer', {'cds': [], 'cdReadNamespaces': []}), ('the question failed', {**nothing, 'cdListAllError': ['boom']}),
                          ('the answer is []', {**nothing, 'cdListAll': []}), ('the answer is {}', {**nothing, 'cdListAll': {}}), ('the answer has no allowed', {**nothing, 'cdListAll': [{'status': 'x'}]})):
        o = resolve({}, [], more=more_)
        e = w('Paragraph', 'compositions-empty', o)
        expect(f, f'{label}: the failed-read state, not "none here yet" and not "not visible"; chips without a number; no empty state',
               (o['failed'], e['textKey'], {c['count'] for c in w('Listy', 'compositions-scope-chips', o)['dataSource']}, items(w('Flex', 'page-compositions', o))[2:], o['noAccess']),
               (True, 'app.compositions.empty.read-failed-cause', {''}, ['compositions-main'], False))
    some = resolve({}, WORK[:2], more={'cds': [], 'cdReadNamespaces': []})
    expect(f, 'no answer but rows came back: the rows, no failed read', (some['failed'], some['readState']), (False, 'ok'))
    failed = resolve({}, [], err={'message': 'compositiondefinitions is forbidden'}, more=nothing)
    expect(f, 'CONTROL a failed read says it could not be read, never "not shared"', (w('Paragraph', 'compositions-empty', failed)['textKey'], items(w('Flex', 'page-compositions', failed))[2:]),
           ('app.compositions.empty.read-failed-cause', ['compositions-main']))
    ok = resolve({}, WORK)
    okc = w('Listy', 'compositions-state-chips', ok)['dataSource'] + w('Listy', 'compositions-scope-chips', ok)['dataSource']
    expect(f, 'CONTROL, read fine: the chips carry their numbers and the charts stay',
           (all(isinstance(c['count'], int) for c in okc), [i['resourceRefId'] for i in w('Row', 'compositions-main', ok)['items']], items(w('Flex', 'compositions-side', ok))[:1]),
           (True, ['compositions-list-card', 'compositions-side'], ['compositions-by-kind-card']))
    return f


def check_filter_count_and_kind():
    f = []
    out = resolve({'status': 'all', 'q': 'web'})
    page = items(w('Flex', 'page-compositions', out, {'status': 'all', 'q': 'web'}))
    expect(f, 'a filter applied: the match count is drawn under the chips', 'compositions-filter-count' in page, True)
    everything = resolve({'status': 'all'})
    expect(f, 'an explicit All chip narrows nothing: matched equals the total, so no match count ("7 of 7 match" says nothing)',
           (everything['matched'] == everything['counts']['all'], 'compositions-filter-count' in items(w('Flex', 'page-compositions', everything, {'status': 'all'}))), (True, False))
    expect(f, 'a narrowing filter: matched is fewer than the total, and the count is drawn', (out['matched'] < out['counts']['all'], 'compositions-filter-count' in page), (True, True))
    expect(f, 'no filter: no match count', 'compositions-filter-count' in items(w('Flex', 'page-compositions', resolve({}))), False)
    expect(f, 'a failed read is not counted', 'compositions-filter-count' in items(w('Flex', 'page-compositions', resolve({'q': 'x'}, [], err={'message': 'forbidden'}))), False)
    cnt = w('Paragraph', 'compositions-filter-count', out)
    expect(f, 'the count is a catalog message with matched over the scope', (cnt['textKey'], cnt['textParams']), ('app.compositions.filter.count', {'matched': out['matched'], 'total': out['counts']['all']}))
    expect(f, 'one noun: the table column says Kind', [(c['title'], c['titleKey']) for c in w('Table', 'compositions-table', out)['columns'] if c['valueKey'] == 'kind'],
           [('Kind', 'app.compositions.table.column-kind')])
    gone = []
    for k, n in (('Listy', 'compositions-stats'), ('PieChart', 'compositions-by-state'), ('Card', 'compositions-by-state-card')):
        try:
            w(k, n, out)
            gone.append(n)
        except LookupError:
            pass
    expect(f, 'the tiles and the donut are gone: the state chips are the one control', gone, [])
    return f


def items_by_name(out):
    return {c['name']: c for c in w('Listy', 'compositions-cards', out)['dataSource']}


def check_failed_card_says_the_reason_in_words():
    f = []
    cards = items_by_name(resolve({'status': 'all'}, items=[
        comp('said', 'Kind', ready='False', reason='Unavailable', msg='Deployment x has no ready replica'),
        comp('silent', 'Kind', ready='False', reason='Unavailable', msg=''),
        comp('odd', 'Kind', ready='False', reason='AReasonNotInTheTable', msg=''),
        comp('paused', 'Kind', ready='True', reason='ReconcilePaused', msg='')]))
    unknown = items_by_name(resolve({'status': 'all'}, items=[
        comp('gone-quiet', 'Kind', ready='Unknown', reason='ObserveFailed', msg='Composition health is unknown: the read failed')]))['gone-quiet']
    expect(f, 'Ready=Unknown with a reason of the table: the page\'s sentence by the reason, never the controller\'s English',
           (unknown['descriptionKey'], 'Composition health' in unknown['description']),
           ('app.shared.reason-composition.ready-unknown-observe-failed', False))
    expect(f, 'a controller message is shown verbatim and carries no catalog key (it is the controller\'s own text)',
           (cards['said']['description'], cards['said']['descriptionKey']), ('Deployment x has no ready replica', ''))
    expect(f, 'no message: the shared next-step sentence for that reason, with its catalog key, never "Ready=False · Unavailable"',
           (cards['silent']['descriptionKey'], cards['silent']['description'] != '' and '=' not in cards['silent']['description']),
           ('app.shared.reason-composition.ready-false-unavailable', True))
    expect(f, 'a reason outside the table keeps the raw condition and has no key (the fallback is only for the unknown)',
           (cards['odd']['description'], cards['odd']['descriptionKey']), ('Ready=False · AReasonNotInTheTable', ''))
    expect(f, 'a paused composition (Ready=True, ReconcilePaused) says what the table says, by key',
           (cards['paused']['descriptionKey'], '=' in cards['paused']['description']), ('app.shared.reason-composition.ready-true-reconcile-paused', False))
    return f


def check_paused_card_says_words():
    f = []
    cards = items_by_name(resolve({'status': 'all'}, items=[comp('stopped', 'Kind', ready='False', reason='ReconcilePaused')]))
    expect(f, 'a paused card the reason table has no row for (Ready=False, ReconcilePaused) says it in words, by catalog key, never "Ready=False · ReconcilePaused"',
           (cards['stopped']['description'], cards['stopped']['descriptionKey']), ('Paused by an administrator', 'app.compositions.stats.detail-paused'))
    return f


def check_cards():
    f = []
    out = resolve({'status': 'all'})
    cards = w('Listy', 'compositions-cards', out)['dataSource']
    expect(f, 'triage order, then kind and name', [c['name'] for c in cards][:8],
           ['locked', 'orders', 'web', 'cache', 'acme', 'silent', 'new-one', 'pub-00'])
    by = {c['name']: c for c in cards}
    expect(f, 'NotReady: the controller\'s message, since its Ready transition',
           (by['orders']['stateLabel'], by['orders']['tone'], by['orders']['description'], by['orders']['foot'].split(' · ')[1].startswith('Not ready since ')),
           ('Not ready', 'failed', 'Deployment orders has no ready replica', True))
    expect(f, 'every card\'s tag is a shared composition-state key, never a plural filter-chip key',
           sorted({(c['tone'], c['stateLabelKey']) for c in cards}),
           sorted({(c['tone'], 'app.shared.composition-state.' + {'healthy': 'healthy', 'failed': 'failed', 'degraded': 'degraded', 'drift': 'drift', 'paused': 'paused',
                                                                  'unknown': 'unknown', 'pending': 'pending'}[c['tone']]) for c in cards}))
    expect(f, 'the card tag is a word in the reader\'s language, the singular one (a card is one composition): its key follows the state',
           (by['orders']['stateLabelKey'], by['web']['stateLabelKey'], by['silent']['stateLabelKey']),
           ('app.shared.composition-state.failed', 'app.shared.composition-state.degraded', 'app.shared.composition-state.unknown'))
    expect(f, 'Degraded: the workload condition, no transition to show', (by['web']['description'], by['web']['foot'].split(' · ')[1].startswith('created ')),
           ('Workload=False · Unhealthy', True))
    expect(f, 'NotReady (ChildrenForbidden): the page\'s sentence by the reason, in the reader\'s language', (by['locked']['description'], by['locked']['descriptionKey']),
           ("An admin lets the composition's controller read its resources.", 'app.shared.reason-composition.ready-unknown-children-forbidden'))
    expect(f, 'Drift: since its Synced transition', by['cache']['foot'].split(' · ')[1].startswith('Drift since '), True)
    expect(f, 'Ready: nothing to explain, no line at all (not a dash)', (by['pub-00']['description'], by['pub-00']['descriptionKey']), ('', ''))
    expect(f, 'the footer is a key with its values apart, the time a moment token', (by['pub-00']['footKey'], by['pub-00']['footParams']['placement'], by['pub-00']['footParams']['state'], by['pub-00']['footParams']['at'].startswith('{moment:')),
           ('app.compositions.card.foot', 'none', 'created', True))
    expect(f, 'a drifted card says since a moment', (by['cache']['footParams']['state'], by['cache']['footParams']['at'].startswith('{moment:')), ('drift', True))
    expect(f, 'a card opens the composition', (by['acme']['routeNs'], by['acme']['routeName']), ('team-a', 'acme'))
    expect(f, 'a card opens the composition of ITS kind (apiVersion and kind in the link, URL-encoded)', by['acme']['route'],
           '/compositions/team-a/acme?apiVersion=composition.krateo.io%2Fv1-0-0&kind=AcmeFeedback')
    expect(f, 'the card navigates to that route verbatim', w('Listy', 'compositions-cards', out)['itemTemplate']['navigateTo'], '{route}')
    many = WORK + [comp(f'down-{i:02d}', 'WebApp', ready='False', reason='Unavailable') for i in range(50)]
    out = resolve({}, many)
    expect(f, 'past 48: the first 48, and a line for the rest',
           (len(out['rows']), out['more'], items(w('Card', 'compositions-list-card', out)), w('Paragraph', 'compositions-more', out)['textParams'], items(w('Flex', 'compositions-more-row', out))),
           (48, 6, ['compositions-state-chips', 'compositions-cards', 'compositions-more-row'], {'shown': 48, 'total': 54}, ['compositions-more', 'compositions-more-link']))
    link = lambda o, ex=None: w('Button', 'compositions-more-link', o, ex)['actions']['navigate'][0]['path']  # noqa: E731
    expect(f, '"48 of N shown" links to the Full list of the same filters (the active state chip\'s route, table view set)',
           (link(out), link(resolve({'status': 'failed', 'scope': 'all'}, many)), link(resolve({'status': 'failed', 'scope': 'all', 'view': 'table'}, many))),
           ('/compositions?view=table', '/compositions?scope=all&status=failed&view=table', '/compositions?scope=all&status=failed&view=table'))
    return f


def check_header_line():
    """The line under the title counts everything the person may see in the chosen namespace and scope (never the rows a status,
    kind, cluster or search filter leaves), says the namespace only when exactly one is chosen, and leaves a part that is 0 out."""
    f = []
    def line(extras, items=None):
        out = resolve(extras, items)
        wd = w('PageHeader', 'compositions-page-header', out, extras)
        return out['headerLine'], wd.get('subtitle'), wd.get('subtitleKey'), wd.get('subtitleParams')
    h, text, key, params = line({})
    expect(f, 'the Workloads scope: 25 compositions, one creating, four need attention (the paused one is not among them)',
           h, {'total': 25, 'creating': 1, 'needs': 4, 'namespace': ''})
    expect(f, 'no namespace chosen: the line by key, its values beside it (no English literal: the counts are data)',
           (text, key, params), ('', 'app.compositions.header.line', h))
    h, text, key, params = line({'projects': 'team-a'})
    expect(f, 'one namespace chosen: it is named', (text, key, params['namespace']), ('', 'app.compositions.header.line-in', 'team-a'))
    expect(f, 'two namespaces chosen: none is named', line({'projects': 'team-a,team-b'})[0]['namespace'], '')
    base = line({})[0]
    for label, extras in (('a status filter', {'status': 'failed'}), ('a kind', {'kind': 'WebApp'}), ('a search, which widens the table to every scope', {'q': 'zzz'}),
                          ('a cluster', {'cluster': 'none'})):
        expect(f, f'{label} does not change the line', line(extras)[0], base)
    expect(f, 'the Platform scope is another scope: its own count', line({'scope': 'platform'})[0]['total'], 2)
    quiet = [c for c in WORK if c['name'].startswith('pub-')]
    h, text, key, params = line({}, quiet)
    expect(f, 'a part that would be 0 is carried as 0 (the catalog message leaves it out of the sentence)', (h['total'], h['creating'], h['needs'], key), (17, 0, 0, 'app.compositions.header.line'))
    expect(f, 'one composition', line({}, quiet[:1])[0]['total'], 1)
    expect(f, 'nothing to count: no key, so no line at all', line({}, [])[2], '')
    return f


def check_charts():
    f = []
    ex = {'projects': 'team-a'}
    out = resolve(ex)
    kinds = w('Listy', 'compositions-by-kind', out)['dataSource']
    expect(f, 'by kind: largest first, the attention count, a row narrows to the kind in every state',
           [(k['name'], k['label'], k['percent'], k['tone'], k['href']) for k in kinds][:3],
           [('BuilderPublish', '17', 100, 'ok', '/compositions?projects=team-a&status=all&kind=BuilderPublish'),
            ('Probe', '2', 11, 'ok', '/compositions?projects=team-a&status=all&kind=Probe'),
            ('Redis', '2 · 2 need attention', 11, 'bad', '/compositions?projects=team-a&status=all&kind=Redis')])
    expect(f, 'needing attention longest: oldest first, Degraded, undated and paused left out',
           [(r['name'], r['why'], r['href']) for r in w('Listy', 'compositions-longest', out)['dataSource']],
           [('cache', 'Drift for {age:' + ago(3.5) + '}', '/compositions/team-a/cache?apiVersion=composition.krateo.io%2Fv1-0-0&kind=Redis'),
            ('orders', 'Not ready for {age:' + ago(0.25) + '}', '/compositions/team-a/orders?apiVersion=composition.krateo.io%2Fv1-0-0&kind=WebApp')])
    expect(f, 'the longest rows name a catalog key, the state and the age as its values (no English state word is built into the sentence)',
           [(r['whyKey'], r['whyParams']['state'], r['whyParams']['age']) for r in w('Listy', 'compositions-longest', out)['dataSource']],
           [('app.compositions.longest.line', 'drift', '{age:' + ago(3.5) + '}'), ('app.compositions.longest.line', 'failed', '{age:' + ago(0.25) + '}')])
    expect(f, 'by kind: a paused composition is named apart, neutral, and is not one that needs attention (CMP-9)',
           [(k['name'], k['label'], k['tone']) for k in kinds if k['name'] in ('AcmeFeedback', 'Redis')],
           [('Redis', '2 · 2 need attention', 'bad'), ('AcmeFeedback', '1 · 1 paused', 'ok')])
    longest = w('Listy', 'compositions-longest', out)
    lmap = longest['itemTemplate']['color'].get('map', {})
    cmap = w('Listy', 'compositions-cards', out)['itemTemplate']['color']['map']
    expect(f, 'needing attention longest: each dot is its state\'s card colour',
           [(r['name'], lmap.get(r.get('tone'), longest['itemTemplate']['color'].get('default'))) for r in longest['dataSource']],
           [('cache', cmap['drift']), ('orders', cmap['failed'])])
    expect(f, 'the dot\'s colour comes from the row', longest['itemTemplate']['color']['value'], '{tone}')
    expect(f, 'the side shows it while there are any', items(w('Flex', 'compositions-side', out)),
           ['compositions-by-kind-card', 'compositions-longest-card'])
    out = resolve(ex, [c for c in WORK if c['name'] != 'cache' and c['name'] != 'acme' and c['name'] != 'orders'])
    expect(f, 'and not without', items(w('Flex', 'compositions-side', out)), ['compositions-by-kind-card'])
    return f


def check_narrowing():
    f = []
    ex = {'scope': 'all', 'kind': 'WebApp'}
    out = resolve(ex)
    expect(f, 'Observability\'s by-controller link (?scope=all&kind=): the kind narrows, in attention by default',
           (sorted(i['name'] for i in out['filtered']), chips(out)[0]), (['orders', 'web'], ('Needs attention', 2, True)))
    expect(f, 'its chip removes it, Clear all keeps scope and state', [(c['label'], c['href']) for c in out['chips']],
           [('Kind: WebApp', '/compositions?scope=all'), ('Clear all', '/compositions?scope=all')])
    expect(f, 'the chips sit under the scope', items(w('Flex', 'page-compositions', out, ex)),
           ['compositions-page-header', 'compositions-toolbar', 'compositions-active-filters', 'compositions-filter-count', 'compositions-main'])
    expect(f, 'no narrowing, no chips row', items(w('Flex', 'page-compositions', resolve({}))),
           ['compositions-page-header', 'compositions-toolbar', 'compositions-main'])
    bar = w('Row', 'compositions-toolbar', resolve({}))
    expect(f, 'the toolbar: the scope left, the search in a quarter (as on /marketplace), stacked when narrow',
           [(i['resourceRefId'], i['size'], i['xs']) for i in bar['items']], [('compositions-scope-group', 18, 24), ('compositions-search-wrap', 6, 24)])
    expect(f, 'the search wrap holds the search', items(w('Flex', 'compositions-search-wrap', resolve({}))), ['compositions-search'])
    search = w('Input', 'compositions-search', resolve({}))
    expect(f, 'the search writes ?q= at the standard size', (search['queryParam'], search['allowClear'], search['size']), ('q', True, 'middle'))
    expect(f, 'and as you type (commitWhileTyping); the placeholder no longer says press Enter', (search['commitWhileTyping'], 'Enter' in search['placeholder'], search['placeholderKey']),
           (True, False, 'app.compositions.toolbar.search-placeholder-live'))
    out = resolve({'q': 'PUB-0', 'status': 'all'})
    expect(f, 'Observability\'s by-kind link (?q=): name or kind, any case; a removable chip',
           (len(out['filtered']), [c['label'] for c in out['chips']]), (10, ['Search: PUB-0', 'Clear all']))
    expect(f, 'the chips are catalog messages with their parts',
           [(c['labelKey'], c.get('labelParams')) for c in out['chips']], [('app.shared.filters.search', {'q': 'PUB-0'}), ('app.shared.filters.clear-all', None)])
    out = resolve({'scope': 'platform', 'status': 'all'})
    expect(f, 'Platform scope: the platform set', sorted(i['name'] for i in out['filtered']), ['authn', 'snowplow'])
    return f


def check_search_looks_everywhere():
    """A search with no scope or state picked looks at Everything in every state (2026-12-04: "snowplow"
    under the default My workloads / Needs attention found nothing). A scope or state picked is kept."""
    f = []
    names = lambda out: sorted(i['name'] for i in out['filtered'])
    out = resolve({'q': 'snow'})
    expect(f, 'a platform composition, healthy, is found from the default view', (names(out), out['scope'], out['status']), (['snowplow'], 'all', 'all'))
    out = resolve({'q': 'web'})
    expect(f, 'name or kind, every state: the degraded web and the failing orders (a WebApp)', names(out), ['orders', 'web'])
    chips_ = w('Listy', 'compositions-scope-chips', out, {'q': 'web'})['dataSource']
    expect(f, 'the scope chips: Everything on, each counting what the search matches',
           [(c['label'], c['count'], c['active']) for c in chips_], [('My workloads', 2, False), ('Platform', 0, False), ('Everything', 2, True)])
    expect(f, 'while searching, My workloads writes its scope (no param would mean Everything)', chips_[0]['route'], '/compositions?scope=workloads&q=web')
    expect(f, 'a scope picked while searching is kept', names(resolve({'q': 'web', 'scope': 'platform'})), [])
    expect(f, 'My workloads picked while searching is kept', names(resolve({'q': 'snow', 'scope': 'workloads'})), [])
    expect(f, 'a state picked while searching is kept', names(resolve({'q': 'web', 'status': 'degraded'})), ['web'])
    expect(f, 'a state picked while searching is kept (none matches)', names(resolve({'q': 'snow', 'status': 'attention'})), [])
    out = resolve({})
    expect(f, 'no search: the defaults are unchanged', (out['scope'], out['status'], [(c['label'], c['count']) for c in w('Listy', 'compositions-scope-chips', out, {})['dataSource']]),
           ('workloads', 'attention', [('My workloads', len(WORK)), ('Platform', len(PLATFORM)), ('Everything', len(WORK) + len(PLATFORM))]))
    expect(f, 'no search: My workloads writes no scope', w('Listy', 'compositions-scope-chips', out, {})['dataSource'][0]['route'], '/compositions')
    return f


def check_table_view():
    f = []
    ex = {'projects': 'team-a', 'status': 'failed,degraded', 'view': 'table'}
    out = resolve(ex)
    expect(f, '?view=table: the table in place of the cards', items(w('Card', 'compositions-list-card', out, ex)),
           ['compositions-state-chips', 'compositions-table'])
    rows = w('Table', 'compositions-table', dict(out, slice={'page': 1, 'perPage': 50, 'offset': 0}), ex)['dataSource']
    expect(f, '?view=table: the server-paged table holds what the state matches', sorted({c['valueKey']: c['stringValue'] for c in r}['name'] for r in rows), ['locked', 'orders', 'web'])
    cells = {{c['valueKey']: c for c in r}['name']['stringValue']: {c['valueKey']: c for c in r} for r in rows}
    expect(f, 'Status changed: the Ready condition\'s own time, relative, with the tooltip key',
           (cells['orders']['statusChanged']['stringValue'] == ago(0.25), cells['orders']['statusChanged'].get('format'), cells['orders']['statusChanged'].get('tooltipKey')),
           (True, 'relative', 'app.compositions.table.column-status-changed-tooltip'))
    expect(f, 'Status changed: a composition whose Ready carries no time shows none, and no tooltip',
           (cells['locked']['statusChanged']['stringValue'], 'tooltipKey' in cells['locked']['statusChanged']), ('', False))
    expect(f, 'Status changed: a composition with no dated condition shows none',
           cells['web']['statusChanged']['stringValue'], '')
    expect(f, 'Status changed: a column after Created', [c['valueKey'] for c in w('Table', 'compositions-table', out, ex)['columns']][-2:], ['age', 'statusChanged'])
    view = w('Segmented', 'compositions-view', out, ex)
    expect(f, 'Summary | Full list: ?view=, Summary when absent (the frontend keeps every other param)',
           (view['queryParam'], [(o['value'], o['label']) for o in view['options']], view['defaultValue']),
           ('view', [('summary', 'Summary'), ('table', 'Full list')], 'summary'))
    expect(f, 'the list answer no longer builds view routes', 'viewChips' in out, False)
    chips_ = w('Listy', 'compositions-scope-chips', out, ex)['dataSource']
    expect(f, 'the scope chips keep every param', [c['route'] for c in chips_],
           ['/compositions?projects=team-a&status=degraded%2Cfailed&view=table', '/compositions?projects=team-a&scope=platform&status=degraded%2Cfailed&view=table',
            '/compositions?projects=team-a&scope=all&status=degraded%2Cfailed&view=table'])
    href = resolve({'projects': 'team-a', 'kind': 'Redis', 'q': 'c'})['askHref']
    path, _, query = href.partition('?')
    params = parse_qs(query)
    expect(f, 'Ask keeps every param, in the page order', [k for k in params], ['projects', 'kind', 'q', 'ask'])
    # A search looks everywhere: no state named (every state), and both scopes.
    expect(f, 'Ask names the view', params['ask'][0].split(':')[0:2],
           ['Review my compositions (Kind', ' Redis; workloads and platform components; namespace team-a; name or type matching "c")'])
    return f


def check_full_list_shows_all():
    f = []
    names = lambda o: sorted(i['name'] for i in o['filtered'])
    # The Summary | Full list Segmented flips ?view and keeps every other param, ?status included.
    def switched(ex):
        sw = {k: v for k, v in ex.items() if k != 'view'}
        if ex.get('view') != 'table':
            sw['view'] = 'table'
        return sw
    out = resolve({'view': 'table'})
    expect(f, 'Full list with no ?status shows every composition', len(out['filtered']), len(WORK))
    expect(f, 'Full list with no ?status: All is the active chip', [c[0] for c in chips(out) if c[2]], ['All'])
    expect(f, 'Full list with no ?status is not a filtered view', out['filteredAny'], False)
    expect(f, 'Full list with nothing failing is not empty', len(resolve({'view': 'table'}, [c for c in WORK if c['name'].startswith('pub-')])['filtered']) > 0, True)
    expect(f, 'Full list with no ?status -> Summary: Needs attention again', names(resolve(switched({'view': 'table'}))), ['cache', 'locked', 'orders', 'web'])
    out = resolve({})
    expect(f, 'Summary with no ?status still defaults to Needs attention', (names(out), [c[0] for c in chips(out) if c[2]]),
           (['cache', 'locked', 'orders', 'web'], ['Needs attention']))
    expect(f, 'Summary with no ?status -> Full list: no ?status, so All', len(resolve(switched({}))['filtered']), len(WORK))
    out = resolve({'view': 'table', 'status': 'failed'})
    expect(f, 'Full list with ?status=failed: the picked state applies, its chip is active',
           (names(out), [c[0] for c in chips(out) if c[2]]), (['locked', 'orders'], ['Not ready']))
    ex = {'view': 'table', 'status': 'failed'}
    expect(f, 'an explicit status is kept across the switch, both ways',
           (names(resolve(switched(ex))), names(resolve(switched(switched(ex))))), (['locked', 'orders'], ['locked', 'orders']))
    out = resolve({'view': 'table', 'status': 'attention'})
    expect(f, 'Full list with ?status=attention: Needs attention applies and is active',
           (names(out), [c[0] for c in chips(out) if c[2]]), (['cache', 'locked', 'orders', 'web'], ['Needs attention']))
    expect(f, 'Full list ?status=attention -> Summary: Needs attention, as the Summary default is',
           names(resolve(switched({'view': 'table', 'status': 'attention'}))), names(resolve({})))
    out = resolve({'status': 'all'})
    expect(f, 'Summary with ?status=all -> Full list: all, as the Full list default is',
           len(resolve(switched({'status': 'all'}))['filtered']), len(WORK))
    out = resolve({'view': 'table'})
    expect(f, 'Full list: the stat tiles route to their state and keep the view',
           [t['route'] for t in out['stats']][:1], ['/compositions?status=failed&view=table'])
    expect(f, 'the cap line counts what the Summary shows, and the Full list from that Summary has that many',
           (resolve({'status': 'all'})['matched'], resolve({'status': 'all', 'view': 'table'})['matched']), (len(WORK), len(WORK)))
    return f


def check_filter_keys():
    f = []
    root = CH.get('Flex', 'page-compositions')
    expect(f, 'the root names them', root['metadata']['annotations'].get('krateo.io/filter-keys'), ','.join(KX))
    for d in CH.docs:
        n = d.get('metadata', {}).get('name', '')
        if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/') and (n.startswith('compositions-') or n == 'page-compositions'):
            missing = [k for k in KX if k not in (d['spec'].get('keyExtras') or [])]
            expect(f, f'{d["kind"]} {n} declares every filter key', missing, [])
    return f


def placed(name, kind, cd, cd_ns='team-a', **kw):
    """A composition carrying the labels core-provider stamps, which is how compositions-list finds its CD."""
    return dict(comp(name, kind, **kw), cd=cd, cdNs=cd_ns)


# Three blueprints, three placements: the hub (no targetRef), prod-eu (Healthy) and prod-us (Down),
# plus edge (its target is not listable by the caller) and a CD in a namespace the caller cannot list.
# A second prod-us in another namespace is Healthy, to show the target is read in the CD's namespace.
CDS = [{'name': 'web-bp', 'ns': 'team-a', 'target': '', 'plural': 'webapps'}, {'name': 'pay-bp', 'ns': 'team-a', 'target': 'prod-eu', 'plural': 'paymentsapis'},
       {'name': 'led-bp', 'ns': 'team-a', 'target': 'prod-us', 'plural': 'paymentsapis'}, {'name': 'edge-bp', 'ns': 'team-a', 'target': 'edge-milan'}]
TARGETS = [{'name': 'prod-eu', 'ns': 'team-a', 'conn': 'Healthy'}, {'name': 'prod-us', 'ns': 'team-a', 'conn': 'Down'},
           {'name': 'prod-us', 'ns': 'other', 'conn': 'Healthy'}]
FLEET = [placed('hub-web', 'WebApp', 'web-bp'), placed('eu-pay', 'PaymentsApi', 'pay-bp'),
         placed('us-ledger', 'PaymentsApi', 'led-bp'), placed('us-checkout', 'PaymentsApi', 'led-bp', ready='False', reason='Unavailable', msg='boom'),
         placed('edge-1', 'EdgeApp', 'edge-bp'), placed('hidden', 'Probe', 'secret-bp'), comp('unlabelled', 'Probe')]


def fleet(extras=None, items=None):
    return resolve(extras or {'status': 'all'}, FLEET if items is None else items, cds=CDS, targets=TARGETS)


def check_cluster_placement():
    f = []
    out = fleet()
    got = {i['name']: (i['cluster'], i['clusterConn'], i['clusterHub'], i['clusterDown']) for i in out['list']}
    expect(f, 'the hub: "This platform", no connection', got['hub-web'], ('This platform', '', True, False))
    expect(f, 'a Healthy target, read in the CD namespace', got['eu-pay'], ('prod-eu', 'Healthy', False, False))
    expect(f, 'a Down target, not the Healthy prod-us of another namespace', got['us-ledger'], ('prod-us', 'Down', False, True))
    # On an unreachable cluster the conditions are the last ones read: neither a Ready nor a Not ready is known. The card's tag says "cannot be
    # assessed" for both, and the filter counts both under Unknown, so a card and its chip agree.
    cards = {c['name']: c for c in w('Listy', 'compositions-cards', out)['dataSource']}
    expect(f, 'unreachable cluster: Ready and Not ready both read cannot be assessed on the card, and Unknown in the filter',
           [(cards[n]['stateLabelKey'], cards[n]['tone']) for n in ('us-ledger', 'us-checkout')],
           [('app.shared.composition-state.unknown', 'unknown')] * 2)
    flags = {c['name']: (c['canPause'], c['canPauseDown']) for c in cards.values()}
    expect(f, 'Pause on a reachable cluster is the plain one, on an unreachable cluster the one that says it waits for the cluster', (flags['eu-pay'], flags['us-ledger']), (('true', 'false'), ('false', 'true')))
    expect(f, 'unreachable cluster: the table rows carry the same state', [r['railState'] for r in out['list'] if r['name'] in ('us-ledger', 'us-checkout')], ['unknown', 'unknown'])
    expect(f, 'a target the caller cannot list reads Unknown, and still names its cluster', got['edge-1'], ('edge-milan', 'Unknown', False, False))
    expect(f, 'a CD the caller cannot list leaves the cluster empty, not "This platform"', got['hidden'], ('', '', False, False))
    expect(f, 'a composition with no CD label leaves it empty too', got['unlabelled'], ('', '', False, False))
    noread = resolve({'status': 'all'}, FLEET)
    expect(f, 'with neither read, no composition is placed (no stage output)', {i['cluster'] for i in noread['list']}, {''})
    return f


def check_down_cluster_is_unknown():
    f = []
    out = fleet()
    by = {i['name']: i for i in out['list']}
    for n in ('us-ledger', 'us-checkout'):
        i = by[n]
        expect(f, f'{n}: Unknown, not what the last copy said', (i['state'], i['railState'], i['assessable']), ('unknown', 'unknown', False))
        expect(f, f'{n}: the rail says why, with no time', (i['rail']['label'], i['rail']['reason']),
               ('Cluster down', 'prod-us is unreachable. This status may be out of date.'))
    expect(f, 'the real conditions are kept for whoever reads them', [c['status'] for c in by['us-checkout']['conditions'] if c['type'] == 'Ready'], ['False'])
    expect(f, 'a NotReady copy on a Down cluster is not NotReady, and Needs attention is 0 (no NotReady chip at all)',
           ([i['name'] for i in out['list'] if i['railState'] == 'failed'], [c for c in chips(out) if c[0] in ('Not ready', 'Needs attention')]),
           ([], [('Needs attention', 0, False)]))
    expect(f, 'the Unknown chip holds both, the Ready chip neither', ([c[1] for c in chips(out) if c[0] == 'Unknown'], [c[1] for c in chips(out) if c[0] == 'Ready']), ([2], [5]))
    expect(f, 'the card says why in place of the frozen message', [r['description'] for r in out['rows'] if r['name'] == 'us-checkout'],
           ['prod-us is unreachable. This status may be out of date.'])
    expect(f, 'not assessable: out of the dashboard Pending figure', out['assessment']['notAssessable'], 2)
    return f


def check_row_links():
    f = []
    out = fleet()
    by = {r['name']: r for r in out['rows']}
    expect(f, 'a row names its blueprint (from the labels the controller stamps), and says so only when the owner is recorded: the menu entry follows it',
           [(by[n]['hasBlueprint'], by[n]['blueprintNs'], by[n]['blueprintName']) for n in ('hub-web', 'unlabelled')],
           [('true', 'team-a', 'web-bp'), ('false', '', '')])
    pg = lambda ex: items(w('Flex', 'page-compositions', fleet(ex), ex))  # noqa: E731
    expect(f, 'the button goes to the notice\'s address', w('Button', 'compositions-cluster-down-open', fleet({'status': 'all', 'cluster': 'prod-us'}), {'status': 'all', 'cluster': 'prod-us'})['actions']['navigate'][0]['path'], '/clusters/team-a/prod-us')
    cards = w('Listy', 'compositions-cards', fleet())
    expect(f, 'the card menu: Open blueprint, shown for a row that has one, to /blueprints/<ns>/<name> filled from the row',
           ([(a['actionId'], a['visibleWhenKey']) for a in cards['itemTemplate']['rowActions'] if a['actionId'] == 'open-blueprint'], cards['actions']['navigate'][0]['path']),
           ([('open-blueprint', 'hasBlueprint')], '/blueprints/${blueprintNs}/${blueprintName}'))
    rest = {a['id']: a for a in cards['actions']['rest']}
    expect(f, 'the menu: Pause on a running row, Resume on a paused one', [(a['actionId'], a['visibleWhenKey']) for a in cards['itemTemplate']['rowActions'] if a['actionId'] in rest],
           [('pause', 'canPause'), ('pause-down', 'canPauseDown'), ('resume', 'canResume')])
    expect(f, 'each action patches the ROW\'s own object (target from the row\'s apiVersion, resource, name, ns), merge-patch, no declared ref',
           [(a['target'], a['headers'], a.get('resourceRefId')) for a in rest.values()],
           [({'verb': 'PATCH', 'apiVersion': '${apiVersion}', 'resource': '${resource}', 'name': '${name}', 'namespace': '${ns}'}, ['Content-Type: application/merge-patch+json'], None)] * 3)
    expect(f, 'Pause is confirmed and names the composition; Resume is not (as on the detail page)',
           ('confirmation' in rest['pause'], rest['pause']['confirmation']['titleParams'], 'confirmation' in rest['resume']), (True, {'name': '${name}'}, False))
    expect(f, 'on an unreachable cluster Pause says it takes effect when the cluster is reachable again; every card button is the default type (no primary)',
           (rest['pause-down']['confirmation']['messageKey'], [a.get('type') for a in cards['itemTemplate']['rowActions']]),
           ('app.compositions.menu.pause-confirm-message-down', ['default'] * 5))
    expect(f, 'the annotation each one writes (the one the detail page writes)', [a['payload']['metadata']['annotations']['krateo.io/paused'] for a in rest.values()], ['true', 'true', 'false'])
    return f


def check_server_sort():
    f = []
    items = [comp('b-ok', 'WebApp', days=5), comp('a-fail', 'WebApp', ready='False', reason='Unavailable', days=30), comp('c-ok', 'WebApp', days=1), comp('d-drift', 'WebApp', synced='False', days=9)]
    names = lambda ex: [i['name'] for i in resolve(dict({'status': 'all', 'view': 'table'}, **ex), items)['filtered']]  # noqa: E731
    expect(f, 'no ?sort: the list keeps the order it had', len(names({})), 4)
    expect(f, 'status ascending: triage order (NotReady, Drift, Ready), then name', names({'sort': 'status', 'order': 'asc'}), ['a-fail', 'd-drift', 'b-ok', 'c-ok'])
    expect(f, 'status descending is its reverse', names({'sort': 'status', 'order': 'desc'}), ['c-ok', 'b-ok', 'd-drift', 'a-fail'])
    expect(f, 'created ascending: oldest first; descending: newest first', (names({'sort': 'created', 'order': 'asc'}), names({'sort': 'created', 'order': 'desc'})),
           (['a-fail', 'd-drift', 'b-ok', 'c-ok'], ['c-ok', 'b-ok', 'd-drift', 'a-fail']))
    expect(f, 'a key or a direction this page does not know is ignored (a link meant for another page)',
           (names({'sort': 'bogus', 'order': 'asc'}) == names({}), names({'sort': 'status', 'order': 'sideways'}) == names({}), names({'sort': 'status'}) == names({})), (True, True, True))
    out = resolve({'status': 'all', 'view': 'table', 'sort': 'status', 'order': 'desc'}, items)
    expect(f, 'the order rides on the answer, and on every state chip\'s route so a chip keeps it', (out['sort'], out['stateChips'][-1]['route']),
           ({'key': 'status', 'order': 'desc'}, '/compositions?view=table&sort=status&order=desc'))
    expect(f, 'the order is the whole set\'s (before the page is sliced): the page slice is of the sorted list',
           [i['name'] for i in resolve({'status': 'all', 'view': 'table', 'sort': 'created', 'order': 'asc'}, items)['filtered']][:2], ['a-fail', 'd-drift'])
    tbl = w('Table', 'compositions-table', resolve({'view': 'table'}, items))
    expect(f, 'the Status and Created columns carry the sortKey the page reads; no other does', {c['valueKey']: c['sortKey'] for c in tbl['columns'] if 'sortKey' in c}, {'status': 'status', 'age': 'created'})
    rows = tbl['dataSource']
    cells = {c['valueKey']: c.get('stringValue') for c in rows[0]} if rows else {}
    expect(f, 'a row carries its write target and menu flags as cells (for the row menu)', [k in cells for k in ('apiVersion', 'resource', 'canPause', 'canPauseDown', 'canResume', 'hasBlueprint', 'blueprintNs', 'blueprintName')], [True] * 8)
    expect(f, 'the table\'s menu: Pause, Resume, Open blueprint, shown by those cells', [(a['actionId'], a.get('visibleWhenKey')) for a in tbl['rowActions']],
           [('pause', 'canPause'), ('pause-down', 'canPauseDown'), ('resume', 'canResume'), ('open-blueprint', 'hasBlueprint'), ('pin', None)])
    return f


def check_row_pin():
    f = []
    want_extras = {'name': 'name', 'namespace': 'ns', 'kind': 'kind', 'apiVersion': 'apiVersion'}
    for kind, name, menu in (('Listy', 'compositions-cards', lambda x: x['itemTemplate']['rowActions']), ('Table', 'compositions-table', lambda x: x['rowActions'])):
        wd = w(kind, name, fleet())
        pin = [a for a in menu(wd) if a['actionId'] == 'pin']
        expect(f, f'{name}: every row\'s menu offers Pin to dashboard (no flag: any composition can be pinned), by catalog key',
               [(a.get('visibleWhenKey'), a['labelKey']) for a in pin], [(None, 'app.compositions.menu.pin')])
        panel = [a for a in wd['actions'].get('openModal', []) if a['id'] == 'pin']
        expect(f, f'{name}: Pin opens the Pin panel (a modal, sized to its content) with the row\'s name, namespace, kind and apiVersion as extras',
               [(a['resourceRefId'], a['size'], a['extras']) for a in panel], [('pin-panel', 'default', want_extras)])
        ref = [r for r in CH.get(kind, name)['spec']['resourcesRefs']['items'] if r['id'] == 'pin-panel']
        expect(f, f'{name}: the panel reference is the composition-pin-panel Flex', [(r['name'], r['resource']) for r in ref], [('composition-pin-panel', 'flexes')])
    return f


def check_row_write_target():
    f = []
    by = {r['name']: r for r in fleet()['rows']}
    expect(f, 'a row carries its own write target: apiVersion, the plural its definition reports, name, namespace',
           (by['hub-web']['apiVersion'].startswith('composition.krateo.io/'), by['hub-web']['resource'], by['hub-web']['name'], by['hub-web']['ns']), (True, 'webapps', 'hub-web', 'team-a'))
    expect(f, 'Pause is offered on a running row that has a target, Resume on a paused one, never both',
           [(by[n]['canPause'], by[n]['canResume']) for n in ('hub-web',)], [('true', 'false')])
    expect(f, 'a row whose definition reports no plural, or has no definition, gets neither: the target is never guessed',
           [(by[n]['resource'], by[n]['canPause'], by[n]['canResume']) for n in ('edge-1', 'unlabelled')], [('', 'false', 'false')] * 2)
    paused = {r['name']: r for r in resolve({'status': 'all'}, [placed('stopped', 'WebApp', 'web-bp', ready='False', reason='ReconcilePaused')], cds=CDS, targets=TARGETS)['rows']}
    expect(f, 'a paused row offers Resume only (the flags are the strings a Listy row action reads)', (paused['stopped']['canPause'], paused['stopped']['canResume']), ('false', 'true'))
    return f


def ask_patch(items, may, broken=()):
    """The three patch stages run as snowplow runs them: each iterator over what is known so far, `may(resource, namespace, name)` the caller's rights.
    Returns the stages' answers and how many questions each one asked."""
    stages = {a['name']: a for a in CH.get('RESTAction', 'compositions-list')['spec']['api']}
    data, asked = {'cds': CDS, 'allCompositions': items, 'sharedCompositions': []}, {}
    for name in ('patchKinds', 'patchPlaces', 'patchNames'):
        questions = tbi.jq(stages[name]['dependsOn']['iterator'], data)
        asked[name] = len(questions)
        if name in broken:
            data[name + 'Error'] = ['boom']
            continue
        data[name] = [{'verb': 'patch', 'group': 'composition.krateo.io', 'resource': q['resource'], 'namespace': q.get('namespace', ''), 'name': q.get('name', ''),
                       'allowed': may(q['resource'], q.get('namespace', ''), q.get('name', ''))} for q in questions]
    return {k: v for k, v in data.items() if k.startswith('patch')}, asked


def check_pause_without_the_right():
    f = []
    P, R = 'app.compositions.pause.denied', 'app.compositions.resume.denied'
    items = FLEET + [placed('stopped', 'WebApp', 'web-bp', ready='False', reason='ReconcilePaused')]

    def reasons(may, broken=()):
        more, asked = ask_patch(items, may, broken)
        out = resolve({'status': 'all'}, items, cds=CDS, targets=TARGETS, more=more)
        return {r['name']: (r['pauseReasonKey'], r['resumeReasonKey']) for r in out['rows']}, asked, out

    got, asked, _ = reasons(lambda r, ns, n: True)
    expect(f, 'the right on every composition: no reason, one question per kind and none after', (set(got.values()), asked), ({('', '')}, {'patchKinds': 2, 'patchPlaces': 0, 'patchNames': 0}))
    got, asked, _ = reasons(lambda r, ns, n: ns == 'team-a')
    expect(f, 'the right in the namespace: no reason, and no question by name', (set(got.values()), asked), ({('', '')}, {'patchKinds': 2, 'patchPlaces': 2, 'patchNames': 0}))
    got, asked, _ = reasons(lambda r, ns, n: n == 'eu-pay')
    expect(f, 'the right on ONE composition: that row is free, the others say why', (got['eu-pay'], got['hub-web'], got['stopped'], got['us-ledger']), (('', ''), (P, R), (P, R), (P, R)))
    expect(f, 'a row nobody can write to anyway (no plural) is never asked about', (asked['patchNames'], got['edge-1'], got['unlabelled']), (5, ('', ''), ('', '')))
    got, asked, out = reasons(lambda r, ns, n: False)
    expect(f, 'no right: the action stays on the row and carries its reason', [(r['canPause'], r['canResume'], r['pauseReasonKey'], r['resumeReasonKey']) for r in out['rows'] if r['name'] in ('hub-web', 'stopped')],
           [(r['canPause'], r['canResume'], P, R) for r in fleet(items=items)['rows'] if r['name'] in ('hub-web', 'stopped')])
    for stage in ('patchKinds', 'patchPlaces', 'patchNames'):
        got, _, _ = reasons(lambda r, ns, n: True, broken=(stage,))
        expect(f, f'{stage} failed and the right is there: no row claims it is missing', set(got.values()), {('', '')})
    got, _, _ = reasons(lambda r, ns, n: False, broken=('patchNames',))
    expect(f, 'the last question failed: not known is not a no', set(got.values()), {('', '')})
    for kind, name, menu in (('Listy', 'compositions-cards', lambda x: x['itemTemplate']['rowActions']), ('Table', 'compositions-table', lambda x: x['rowActions'])):
        wd = w(kind, name, out)
        expect(f, f'{name}: Pause and Resume read their reason from the row', [(a['actionId'], a.get('disabledReasonKeyField')) for a in menu(wd) if a['actionId'] in ('pause', 'pause-down', 'resume')],
               [('pause', 'pauseReasonKey'), ('pause-down', 'pauseReasonKey'), ('resume', 'resumeReasonKey')])
    cells = {c['valueKey']: c.get('stringValue') for c in w('Table', 'compositions-table', out)['dataSource'][0]}
    expect(f, 'the table row carries both reasons as cells', (cells.get('pauseReasonKey'), cells.get('resumeReasonKey')), (P, R))
    return f


def check_cluster_filter_and_chips():
    f = []
    names = lambda out: sorted(i['name'] for i in out['filtered'])
    sc = fleet({'status': 'all', 'cluster': 'prod-us'})['scopeCounts']
    expect(f, 'the Show counts follow the cluster picked (two compositions run on prod-us)', (sc['workloads'], sc['all']), (2, 2))
    card = {c['name']: c for c in fleet({'status': 'all', 'cluster': 'prod-us'})['rows']}['us-ledger']
    expect(f, 'a card on a Down cluster: the reason by key with the cluster, the footer names it Down', (card['descriptionKey'], card['descriptionParams'], card['footParams']['placement'], card['footParams']['cluster']),
           ('app.compositions.card.cluster-down-reason', {'cluster': 'prod-us'}, 'down', 'prod-us'))
    healthy = {c['name']: c for c in fleet({'status': 'all'})['rows']}['eu-pay']
    expect(f, 'a card on a healthy cluster: it is named, with no empty parentheses', (healthy['footParams']['placement'], healthy['footParams']['cluster'], healthy['footParams']['label']), ('named', 'prod-eu', ''))
    expect(f, 'the cluster chips are keyed (All, This platform)', [(c['label'], c.get('labelKey')) for c in fleet({'status': 'all', 'cluster': 'prod-us'})['clusterChips']][:2],
           [('All', 'app.compositions.cluster.all'), ('This platform', 'app.compositions.cluster.this-platform')])
    expect(f, '?cluster=prod-us', names(fleet({'status': 'all', 'cluster': 'prod-us'})), ['us-checkout', 'us-ledger'])
    expect(f, '?cluster= takes several, and the hub by its name', names(fleet({'status': 'all', 'cluster': 'prod-eu,This platform'})), ['eu-pay', 'hub-web'])
    out = fleet()
    expect(f, 'chips: All, This platform first, then the clusters by name; All is on',
           [(c['label'], c['active']) for c in out['clusterChips']],
           [('All', True), ('This platform', False), ('edge-milan', False), ('prod-eu', False), ('prod-us', False)])
    out = fleet({'status': 'all', 'cluster': 'prod-us', 'scope': 'all', 'projects': 'team-a'})
    expect(f, 'a picked cluster is on, All is off',
           [(c['label'], c['active']) for c in out['clusterChips']][:1] + [(c['label'], c['active']) for c in out['clusterChips'] if c['active']],
           [('All', False), ('prod-us', True)])
    routes = {c['label']: c['route'] for c in out['clusterChips']}
    expect(f, 'All clears the cluster and keeps the rest', routes['All'], '/compositions?projects=team-a&scope=all&status=all')
    expect(f, 'the picked chip removes itself', routes['prod-us'], '/compositions?projects=team-a&scope=all&status=all')
    expect(f, 'another chip adds itself to the picked ones', routes['prod-eu'],
           '/compositions?projects=team-a&scope=all&status=all&cluster=prod-us%2Cprod-eu')
    expect(f, 'the state chips keep ?cluster=', [c['route'] for c in out['stateChips']][1],
           '/compositions?projects=team-a&scope=all&status=unknown&cluster=prod-us')
    expect(f, 'a picked cluster is a toolbar chip, not an extra removable one', out['chips'], [])
    expect(f, 'but it counts as a filter (the empty sentence knows)', out['filteredAny'], True)
    only_hub = fleet(items=[FLEET[0], FLEET[5]])
    expect(f, 'on a platform whose compositions all run here the group is not drawn', only_hub['clusterChips'], [])
    expect(f, 'it is drawn while one is picked, so it can be removed',
           [c['label'] for c in fleet({'status': 'all', 'cluster': 'prod-us'}, [FLEET[0], FLEET[5]])['clusterChips']], ['All', 'This platform', 'prod-us'])
    expect(f, 'the cluster joins Ask Agentiko\'s view', 'Cluster: prod-us' in parse_qs(out['askHref'].partition('?')[2])['ask'][0], True)
    return f


def check_cluster_notice():
    f = []
    off = fleet()
    expect(f, 'no cluster picked: no warning', off['clusterNotice'], {'show': False, 'title': '', 'description': '', 'href': ''})
    expect(f, 'a Healthy cluster picked: no warning', fleet({'cluster': 'prod-eu'})['clusterNotice']['show'], False)
    one = fleet({'status': 'all', 'cluster': 'prod-us'})['clusterNotice']
    expect(f, 'a Down cluster picked: frame 10\'s words', one,
           {'show': True, 'href': '/clusters/team-a/prod-us', 'title': 'Filtered to prod-us, which is Down',
            'titleKey': 'app.compositions.filter.cluster-down-title-only', 'titleParams': {'clusters': 'prod-us', 'count': 1},
            'descriptionKey': 'app.compositions.filter.cluster-down-description-only', 'descriptionParams': {'count': 1},
            'description': 'Statuses below were copied before the cluster went down and may be out of date.'})
    mixed = fleet({'status': 'all', 'cluster': 'prod-us,prod-eu'})['clusterNotice']
    expect(f, 'a Down and a Healthy picked: only the Down one is named', (mixed['show'], mixed['title']), (True, 'prod-us is Down'))
    page = w('Flex', 'page-compositions', fleet({'status': 'all', 'cluster': 'prod-us'}))
    expect(f, 'the page draws the warning under the match count, above the list', items(page),
           ['compositions-page-header', 'compositions-toolbar', 'compositions-filter-count', 'compositions-cluster-down', 'compositions-main'])
    expect(f, 'and not otherwise', 'compositions-cluster-down' in items(w('Flex', 'page-compositions', fleet())), False)
    alert = w('Alert', 'compositions-cluster-down', fleet({'status': 'all', 'cluster': 'prod-us'}))
    expect(f, 'the Alert is a warning with the computed words', (alert['type'], alert['title'], alert['description']),
           ('warning', 'Filtered to prod-us, which is Down', 'Statuses below were copied before the cluster went down and may be out of date.'))
    expect(f, 'the Alert carries View cluster, to the Down cluster\'s page', (alert['actions'], w('Button', 'compositions-cluster-down-open', fleet({'status': 'all', 'cluster': 'prod-us'}))['actions']['navigate'][0]['path']),
           ([{'resourceRefId': 'open-cluster'}], '/clusters/team-a/prod-us'))
    expect(f, 'a Down and a Healthy picked: the keys say the Down one only', (mixed['titleKey'], mixed['descriptionKey'], mixed['titleParams']),
           ('app.compositions.filter.cluster-down-title-some', 'app.compositions.filter.cluster-down-description-some', {'clusters': 'prod-us', 'count': 1}))
    expect(f, 'the Alert carries the keys and their values beside the English', [alert[k] for k in ('titleKey', 'titleParams', 'descriptionKey', 'descriptionParams')],
           ['app.compositions.filter.cluster-down-title-only', {'clusters': 'prod-us', 'count': 1}, 'app.compositions.filter.cluster-down-description-only', {'count': 1}])
    expect(f, 'a Down and a Healthy picked: the link is to the Down one', mixed['href'], '/clusters/team-a/prod-us')
    two = resolve({'status': 'all', 'cluster': 'prod-us,edge-milan'}, FLEET, cds=CDS, targets=TARGETS + [{'name': 'edge-milan', 'ns': 'team-a', 'conn': 'Down'}])
    expect(f, 'several Down picked: the alert links the clusters list at its Down chip, not nothing', (two['clusterNotice']['href'], two['clusterNotice']['titleParams']['count']), ('/clusters?health=down', 2))
    bt = w('Button', 'compositions-cluster-down-open-many', two)
    expect(f, 'several Down picked: the Alert draws View clusters, which opens that list', (w('Alert', 'compositions-cluster-down', two)['actions'], bt['label'], bt['labelKey'], bt['actions']['navigate'][0]['path']),
           ([{'resourceRefId': 'open-clusters'}], 'View clusters', 'app.compositions.detail.view-clusters', '/clusters?health=down'))
    one_b = w('Button', 'compositions-cluster-down-open', fleet({'status': 'all', 'cluster': 'prod-us'}))
    expect(f, 'CONTROL: one Down picked: still View cluster, to that cluster', (w('Alert', 'compositions-cluster-down', fleet({'status': 'all', 'cluster': 'prod-us'}))['actions'], one_b['label'], one_b['actions']['navigate'][0]['path']),
           ([{'resourceRefId': 'open-cluster'}], 'View cluster', '/clusters/team-a/prod-us'))
    expect(f, 'no Down cluster picked: no button', w('Alert', 'compositions-cluster-down', fleet({'status': 'all', 'cluster': 'prod-eu'}))['actions'], [])
    group = w('Flex', 'compositions-scope-group', fleet())
    expect(f, 'the toolbar group carries the Cluster chips after the scope', items(group),
           ['compositions-scope-label', 'compositions-scope-chips', 'compositions-cluster-label', 'compositions-cluster-chips'])
    expect(f, 'and not on a platform with one place', items(w('Flex', 'compositions-scope-group', fleet(items=[FLEET[0]]))),
           ['compositions-scope-label', 'compositions-scope-chips'])
    chipw = w('Listy', 'compositions-cluster-chips', fleet())
    expect(f, 'the chip Listy is the scope chips\' shape', (chipw['itemTemplate'], [c['label'] for c in chipw['dataSource']]),
           ({'rowVariant': 'chip', 'primaryText': '{label}', 'navigateTo': '{route}'}, ['All', 'This platform', 'edge-milan', 'prod-eu', 'prod-us']))
    return f


def check_cluster_card_field():
    f = []
    out = fleet()
    foot = {r['name']: r['foot'] for r in out['rows']}
    expect(f, 'a card on a remote cluster names it', foot['eu-pay'].startswith('team-a · on prod-eu · created '), True)
    expect(f, 'a card on a Down cluster says Down, and not "since" a state it cannot know', foot['us-ledger'].startswith('team-a · on prod-us (Down)'), True)
    expect(f, 'a card on this platform is as it was', foot['hub-web'].startswith('team-a · created '), True)
    return f


def check_cluster_reads_nothing_it_must_not():
    f = []
    ra = CH.get('RESTAction', 'compositions-list')['spec']
    api = {s['name']: s for s in ra['api']}
    text = json.dumps(ra['api'])
    expect(f, 'the krateo.io/target annotation is never read (core-provider ignores it under a local CD)', 'krateo.io/target' in text, False)
    expect(f, 'no Secret, no kubeconfig reference', ('secrets' in text.lower(), 'kubeconfig' in text.lower()), (False, False))
    for name, resource in (('cds', 'compositiondefinitions'), ('targets', 'kubernetestargets')):
        step = api[name]
        expect(f, f'{name}: a read as the caller, narrowed per namespace, that degrades',
               (step['verb'], step['userAccessFilter']['resource'], step['userAccessFilter']['namespaceFrom'], step.get('continueOnError'), step.get('errorKey')),
               ('GET', resource, '.metadata.namespace', True, name + 'Error'))
    expect(f, 'targets projects only the verdict', 'status.connectionStatus' in api['targets']['filter'] and '.spec' not in api['targets']['filter'], True)
    expect(f, 'a facet key is no stage or errorKey name', {'cluster'} & ({s['name'] for s in ra['api']} | {s.get('errorKey') for s in ra['api']}), set())
    return f


def check_stat_tiles_route():
    f = []
    extras = {'q': 'e', 'view': 'table', 'scope': 'all', 'projects': 'team-a', 'kind': 'WebApp', 'status': 'drift'}
    out = resolve(extras)
    def chip(state):
        return {c['key']: c['route'] for c in resolve(dict(extras, status=state))['stateChips']}.get(state)
    expect(f, 'each state figure routes as its state chip (q, view, scope, kind, projects kept)',
           [(t['title'], t['route']) for t in out['stats']],
           [(t['title'], chip(t['tone'])) for t in out['stats']])
    expect(f, 'the routes keep every param', out['stats'][0]['route'],
           '/compositions?projects=team-a&scope=all&status=failed&kind=WebApp&q=e&view=table')
    out = resolve({'status': 'drift'}, [WORK[0]])
    expect(f, 'a state at 0 is still a link', [t['route'] for t in out['stats'] if t['title'] == 'Paused'], ['/compositions?status=paused'])
    out = resolve({}, [], err={'message': 'forbidden'})
    expect(f, 'a failed read is never a link', {t['route'] for t in out['stats']}, {''})
    return f


def check_paused_never_needs_attention():
    f = []
    acme = [c for c in WORK if c['name'] == 'acme']
    out = resolve({}, acme)
    expect(f, 'paused only: Needs attention 0 (the default), Paused 1', chips(out), [('Needs attention', 0, True), ('Paused', 1, False), ('All', 1, False)])
    expect(f, 'paused only: the default list is empty', (out['filtered'], out['rows']), ([], []))
    expect(f, 'paused only: the sentence says nothing needs attention and points to the Paused chip',
           (items(w('Card', 'compositions-list-card', out)), w('Paragraph', 'compositions-empty', out)),
           (['compositions-state-chips', 'compositions-empty'],
            {'text': 'No composition is in this state.', 'type': 'secondary',
             'textKey': 'app.compositions.empty.attention', 'textParams': {'scope': 'workloads', 'cause': '', 'paused': 1}}))
    expect(f, 'paused only: the Paused chip holds it', [i['name'] for i in resolve({'status': 'paused'}, acme)['filtered']], ['acme'])
    expect(f, 'paused only: the Paused figure counts it', [t['value'] for t in out['stats'] if t['title'] == 'Paused'], ['1'])
    expect(f, 'paused only: nothing has needed attention longest, the side has no such card',
           (out['longest'], items(w('Flex', 'compositions-side', out))), ([], ['compositions-by-kind-card']))
    expect(f, 'paused only: by kind, neutral and named paused', [(k['name'], k['label'], k['tone']) for k in out['byKind']],
           [('AcmeFeedback', '1 · 1 paused', 'ok')])
    two = acme + [comp('acme-2', 'AcmeFeedback', reason='ReconcileGracefullyPaused')]
    expect(f, 'two paused: counted in the sentence', w('Paragraph', 'compositions-empty', resolve({}, two))['textParams']['paused'], 2)
    mixed = acme + [c for c in WORK if c['name'] in ('orders', 'pub-00')]
    out = resolve({}, mixed)
    expect(f, 'mixed: Needs attention counts the NotReady one only, Paused apart',
           chips(out), [('Needs attention', 1, True), ('Not ready', 1, False), ('Paused', 1, False), ('Ready', 1, False), ('All', 3, False)])
    expect(f, 'mixed: the default list holds the NotReady one', [i['name'] for i in out['filtered']], ['orders'])
    expect(f, 'mixed: by kind, the paused one is not counted as needing attention',
           sorted((k['name'], k['label'], k['tone']) for k in out['byKind']),
           [('AcmeFeedback', '1 · 1 paused', 'ok'), ('BuilderPublish', '1', 'ok'), ('WebApp', '1 · 1 needs attention', 'bad')])
    prompt = parse_qs(resolve({'status': 'all'}, mixed)['askHref'].partition('?')[2])['ask'][0]
    expect(f, 'mixed, all in view: Ask Agentiko lists only the one that needs attention, not the paused one',
           prompt.split('The ones that need attention are: ')[-1].split('. For each')[0],
           '1. WebApp/orders · team-a — failed')
    out = resolve({}, WORK)
    expect(f, 'the full fleet: Needs attention is NotReady (ChildrenForbidden included) + Degraded + Drift',
           [c[1] for c in chips(out) if c[0] in ('Needs attention', 'Not ready', 'Degraded', 'Drift', 'Paused')],
           [4, 2, 1, 1, 1])
    return f


# The attention set, written once: portal.compositionStateDefs' compositionNeedsAttention, in
# helm/portal/templates/_composition-state.tpl and its COPIED FROM copies (test-copied-helpers.py
# keeps those byte-identical). A second definition is a def named for attention, or an IN(...) or an
# `or`-chain of == comparisons naming two or more composition states. _cd-ready-reasons.tpl is a
# blueprint's state (a CompositionDefinition's), not a composition's, and is left out.
ATTN_STATES = r'(?:failed|degraded|drift|paused)'
ATTN_DEF = re.compile(r'\bdef\s+(\w*[aA]ttention\w*)\s*[:(]')
ATTN_IN = re.compile(r'\bIN\(([^)]*)\)')
ATTN_OR = re.compile(r'==\s*"' + ATTN_STATES + r'"\s+or\s+[.\w$]+\s*==\s*"' + ATTN_STATES + r'"')
SHARED_STATE = 'helm/portal/templates/_composition-state.tpl'


def attention_definitions(text):
    hits = [m.group(0) for m in ATTN_DEF.finditer(text)]
    hits += [m.group(0) for m in ATTN_IN.finditer(text) if len(set(re.findall(r'"' + ATTN_STATES + '"', m.group(1)))) >= 2]
    return hits + [m.group(0) for m in ATTN_OR.finditer(text)]


def check_one_attention_definition():
    f = []
    root = os.path.normpath(os.path.join(HERE, '..'))
    shared = open(os.path.join(root, SHARED_STATE), encoding='utf-8').read()
    expect(f, 'the shared definition: the three states, never paused', re.findall(r'def compositionNeedsAttention: [^;]*;', shared),
           ['def compositionNeedsAttention: IN("failed", "degraded", "drift");'])
    seen, copies = 0, 0
    for path in sorted(glob.glob(os.path.join(root, 'helm', '*', 'templates', '*'))):
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        text = open(path, encoding='utf-8').read()
        if os.path.basename(path) == '_cd-ready-reasons.tpl':
            continue
        if rel == SHARED_STATE:
            continue
        if text.startswith('{{/* COPIED FROM ' + SHARED_STATE + ' '):
            copies += 1
            continue
        seen += 1
        for hit in attention_definitions(text):
            f.append(f'{rel}: a second attention set ({hit}); read compositionNeedsAttention from portal.compositionStateDefs')
    expect(f, 'the scan read the templates and the copies', (seen > 100, copies >= 4), (True, True))
    expect(f, 'control: each shape of a second definition is caught, a non-state IN is not',
           [bool(attention_definitions(t)) for t in ('def isAttention: .railState == "x";', 'select(.s | IN("failed", "drift", "paused"))',
                                                     'select(.class == "failed" or .class == "degraded")', 'IN("failed", "Ready")')],
           [True, True, True, False])
    for chart, name in (('portal', 'compositions-list'), ('observability-page', 'obs-reconciliation'), ('dashboard-page', 'dashboard-inbox')):
        program = tbi.Chart(tbi.render(os.path.join(root, 'helm', chart))).get('RESTAction', name)['spec']['filter']
        expect(f, f'{name} reads the shared set', (program.count('def compositionNeedsAttention:'), 'compositionNeedsAttention)' in program), (1, True))
    return f


CHECKS = [check_row_pin, check_failed_card_says_the_reason_in_words, check_paused_card_says_words, check_paused_is_not_ready, check_paused_never_needs_attention, check_one_attention_definition, check_cluster_placement, check_row_links, check_row_write_target, check_pause_without_the_right, check_server_sort, check_down_cluster_is_unknown, check_cluster_filter_and_chips, check_cluster_notice, check_cluster_card_field, check_cluster_reads_nothing_it_must_not, check_state_chips, check_header_line, check_stats_and_empty, check_stat_tiles_route, check_filter_count_and_kind, check_cards, check_charts,
          check_narrowing, check_search_looks_everywhere, check_table_view, check_full_list_shows_all, check_filter_keys]


def main():
    global CH
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    CH = tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'portal')) + tbi.render(os.path.join(HERE, '..', 'helm', 'compositions-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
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
