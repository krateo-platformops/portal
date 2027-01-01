#!/usr/bin/env python3
"""Two notes on the composition detail page, over the chart's OWN jq.

  1. A resource with no health signal says so on its own row (the Status cell of the resources table): a muted second line under the tag, a Secret's
     own sentence for a Secret and a general one for every other kind. A resource that does report a state carries none.
  2. The Version row of Built from: how many RELEASED versions of the chart lie between the one this composition runs and the newest in the same catalog
     entry ("1 version behind", "Latest"), and nothing at all when the running version is not among them (never a guess). A pre-release is not released.

Usage: test-composition-detail-notes.py. Needs helm and jq. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def jq(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:500])
    return json.loads(proc.stdout)


def main():
    docs = render()
    bad = []

    def check(what, got, want):
        if got != want:
            bad.append(what)
            print(f'FAIL {what}:\n  got  {got!r}\n  want {want!r}')

    # 1. the Status cell
    table = next(d for d in docs if d['kind'] == 'Table' and d['metadata']['name'] == 'table-composition-detail-relations')
    rows_prog = next(t['expression'] for t in table['spec']['widgetDataTemplate'] if '$tone' in t['expression']).strip()[2:-1]

    def cell(kind, state):
        rows = jq(rows_prog, {'resources': [{'kind': kind, 'name': 'x', 'state': state, 'stateLabel': 'Label'}]})
        return next(c for c in rows[0] if c['valueKey'] == 'state')
    secret = cell('Secret', 'noReadiness')
    other = cell('ConfigMap', 'noReadiness')
    check('a Secret without a health signal says what that means for a Secret', (secret['secondaryText'], secret['secondaryTextKey']),
          ('Kubernetes Secrets have no Ready condition. Counted as present, not as healthy.', 'app.compositions.resources.no-signal-secret'))
    check('any other kind without one says it in general words, never the Secret sentence', (other['secondaryTextKey'], 'Secret' in other['secondaryText']), ('app.compositions.resources.no-signal', False))
    check('CONTROL: a resource that reports its state has no second line, whatever its kind', [('secondaryText' in cell(k, s)) for k, s in (('Secret', 'healthy'), ('Deployment', 'healthy'), ('Deployment', 'converging'), ('Secret', 'unread'))], [False] * 4)
    check('a failed or stopped resource points at the error in Status, in the catalog\'s words', [(cell('Deployment', s).get('secondaryText'), cell('Deployment', s).get('secondaryTextKey')) for s in ('failed', 'terminal')], [('See the error in Status.', 'app.compositions.resources.failed-note')] * 2)

    # 2. the Version row (how far behind, and Latest) is the built-from card's: pinned in test-composition-gone.py, where the catalog stage that counts it is read
    # 3. A failed creation or upgrade: ONE headline with the controller's reason, said once
    def doc(kind, name):
        return next(d for d in docs if d['kind'] == kind and d['metadata']['name'] == name)

    def tpl(d, path):
        return next(t['expression'] for t in d['spec']['widgetDataTemplate'] if t['forPath'] == path).strip()[2:-1]
    head = doc('Paragraph', 'composition-detail-rollout-headline')
    MSG = 'Google Cloud has no room for another database instance in this project.'

    def headline(phase, key, message):
        data = {'rollout': {'phase': phase, 'headlineKey': key, 'headlineParams': {}}, 'failure': {'message': message}, 'composition': {}}
        return jq(tpl(head, 'textKey'), data), jq(tpl(head, 'textParams'), data)
    MSGS = (MSG, '', 'line one\nline two', 'x' * 161)
    check('a failed creation or upgrade keeps its headline by key, whatever the controller said: the English message is never put inside the translated title',
          [(headline('failed', k, m)[0], 'reason' in headline('failed', k, m)[1], m != '' and m in repr(headline('failed', k, m))) for k in ('app.compositions.rollout.failed-install', 'app.compositions.rollout.failed-upgrade') for m in MSGS],
          [(k, False, False) for k in ('app.compositions.rollout.failed-install', 'app.compositions.rollout.failed-upgrade') for _ in MSGS])
    check('CONTROL: another headline or another phase keep their own key',
          [headline('failed', 'app.compositions.rollout.not-ready', MSG)[0], headline('installing', 'app.compositions.rollout.installing', MSG)[0]],
          ['app.compositions.rollout.not-ready', 'app.compositions.rollout.installing'])
    def stopped(key, cause):
        data = {'rollout': {'phase': 'failed', 'headlineKey': key, 'headlineParams': {}, 'stopCause': cause}, 'composition': {}}
        return jq(tpl(head, 'textKey'), data), jq(tpl(head, 'textParams'), data)
    check('a cause a condition names stands in the headline, on a creation and on an upgrade',
          [stopped('app.compositions.rollout.failed-install', 'values'), stopped('app.compositions.rollout.failed-upgrade', 'rights')],
          [('app.compositions.rollout.creation-stopped-why', {'cause': 'values'}), ('app.compositions.rollout.upgrade-stopped-why', {'cause': 'rights'})])
    card = tpl(doc('Card', 'card-composition-detail-status'), 'items')

    def below(phase, key, message):
        data = {'detail': {'status': {'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'Whatever', 'message': message}]}}, 'cluster': {}, 'rollout': {'phase': phase, 'headlineKey': key, 'stages': []},
                'failure': {'message': message, 'sentence': 'Ask an admin.', 'condition': {'type': 'Ready'}}}
        return [i['resourceRefId'] for i in jq(card, data)]
    check('the controller\u2019s own words stand on their own line beneath the headline, and the action sentence with them, for a short, a multi-line and a long message',
          [('composition-detail-ready-failure' in below('failed', 'app.compositions.rollout.failed-install', m), 'composition-detail-failure' in below('failed', 'app.compositions.rollout.failed-install', m)) for m in (MSG, 'a\nb', 'x' * 200)],
          [(True, True)] * 3)
    # 4. Which one? and the legend
    ROWS = [{'kind': 'Secret', 'name': 'conn', 'state': 'noReadiness', 'unjudged': True, 'stateLabel': 'L'}, {'kind': 'Deployment', 'name': 'web', 'state': 'healthy', 'unjudged': False, 'stateLabel': 'Healthy'},
            {'kind': 'Job', 'name': 'j', 'state': 'unknown', 'unjudged': True, 'stateLabel': 'Unknown'}, {'kind': 'Pod', 'name': 'p', 'state': 'failed', 'unjudged': False, 'stateLabel': 'NotReady'}]

    def names(show):
        out = jq(rows_prog, {'resources': ROWS, 'show': show})
        return sorted(next(c for c in r if c['valueKey'] == 'name')['stringValue'] for r in out)
    check('the list narrows to the resources with no health signal, by ?show=', (names('no-signal'), names('')), (['conn', 'j'], ['conn', 'j', 'p', 'web']))
    check('CONTROL: any other ?show= value leaves the list whole', names('whatever'), ['conn', 'j', 'p', 'web'])
    count = doc('Paragraph', 'composition-detail-relations-count')
    check('the count line says it is narrowed, with the number', (jq(tpl(count, 'textKey'), {'show': 'no-signal'}), jq(tpl(count, 'textParams'), {'show': 'no-signal', 'noSignal': {'count': 2}}), jq(tpl(count, 'textKey'), {})),
          ('app.compositions.relations.filtered', {'count': 2}, 'app.compositions.relations.count'))
    nsig = doc('Paragraph', 'composition-detail-status-no-signal')
    ONE = {'noReadinessCount': 1, 'noSignal': {'count': 1, 'kinds': ['Secret']}}
    check('the no-signal line names the kind of the resource, by its own catalog key', (jq(tpl(nsig, 'textKey'), ONE), jq(tpl(nsig, 'textParams'), ONE)), ('app.compositions.status.no-signal-kinds', {'count': 1, 'kinds': 'Secret'}))
    TWO = {'noReadinessCount': 2, 'noSignal': {'count': 2, 'kinds': ['ConfigMap', 'Secret']}}
    check('two kinds are both named, in order', jq(tpl(nsig, 'textParams'), TWO), {'count': 2, 'kinds': 'ConfigMap, Secret'})
    check('CONTROL: more than three kinds, or none known, say it in general words (never a long list, never an empty name)',
          [jq(tpl(nsig, 'textKey'), dict(ONE, noSignal={'count': 4, 'kinds': k})) for k in (['A', 'B', 'C', 'D'], [])], ['app.compositions.status.no-signal'] * 2)
    which = doc('Button', 'composition-detail-status-which')
    SIG = {'noSignal': {'count': 1, 'href': '/resources/ns/g/v/K/n'}}
    check('Which one? goes to the address composition-resources built, and says one or several', (jq(tpl(which, 'actions'), SIG)['navigate'][0]['path'], jq(tpl(which, 'labelParams'), SIG)), ('/resources/ns/g/v/K/n', {'count': 1}))
    rollout = tpl(doc('Flex', 'composition-detail-rollout'), 'items')

    def mounted(data):
        return [i['resourceRefId'] for i in jq(rollout, data)]
    base = {'rollout': {'phase': 'ready', 'resources': {'ready': 9, 'total': 10}}, 'total': 10, 'healthyCount': 9, 'noReadinessCount': 1, 'noSignal': {'count': 1, 'href': '/x'}}
    check('Which one? is mounted beside the no-signal line', 'composition-detail-status-which' in mounted(base), True)
    check('CONTROL: no resource without a signal, or no address, no button (never a zero)', ['composition-detail-status-which' in mounted(dict(base, **k)) for k in ({'noReadinessCount': 0}, {'noSignal': {'count': 1, 'href': ''}}, {'noSignal': None})], [False] * 3)
    graph = tpl(doc('Card', 'card-composition-detail-resources-graph'), 'items')

    def graph_items(data):
        return [i['resourceRefId'] for i in jq(graph, data)]
    check('the legend is under the graph only where the graph is drawn and some resource has no signal', (graph_items({'graph': {'nodes': [1]}, 'total': 10, 'noSignal': {'count': 1}}), graph_items({'graph': {'nodes': []}, 'total': 10, 'noSignal': {'count': 1}}), graph_items({'graph': {'nodes': [1]}, 'total': 10, 'noSignal': {'count': 0}}), graph_items({'graph': {'nodes': [1]}, 'total': 10})),
          (['flowchart-composition-detail-resources-graph', 'composition-detail-resources-graph-legend', 'composition-detail-resources-graph-note'], [], ['flowchart-composition-detail-resources-graph', 'composition-detail-resources-graph-note'], ['flowchart-composition-detail-resources-graph', 'composition-detail-resources-graph-note']))
    legend = doc('Paragraph', 'composition-detail-resources-graph-legend')
    check('the legend carries the same numbers as the list', jq(tpl(legend, 'textParams'), {'total': 10, 'noSignal': {'count': 1}}), {'noSignal': 1, 'evaluated': 9})
    check('the legend names solid and dashed, as the graph draws a node without a signal (the key the frontend ships with the dashed outline)', jq(tpl(legend, 'textKey'), {}), 'app.compositions.resources-graph.legend-dashed')
    rel = tpl(doc('Card', 'card-composition-detail-relations'), 'items')
    check('a way back to all resources is there only while the list is narrowed', ['composition-detail-relations-show-all' in [i['resourceRefId'] for i in jq(rel, {'resources': [1], 'show': sh})] for sh in ('no-signal', '')], [True, False])
    SHOWRE = r'(?<![\w.-])\.show(?![\w-])'
    # 5. ?show= is read by the list, its count line and the card that decides whether the way back shows, and by nothing else: the shared query is free of it
    reads = sorted(d['metadata']['name'] for d in docs if d['kind'] != 'RESTAction' and re.search(SHOWRE, json.dumps(d.get('spec', {}))))
    declares = sorted(d['metadata']['name'] for d in docs if d['kind'] != 'RESTAction' and 'show' in ((d.get('spec') or {}).get('keyExtras') or []))
    want = ['card-composition-detail-relations', 'composition-detail-relations-count', 'table-composition-detail-relations']
    check('only the list, its count line and their card read ?show=', reads, want)
    check('CONTROL: each declares the extra it reads, and no other widget does', declares, want)
    check('the query itself does not read ?show=', any(re.search(SHOWRE, json.dumps(d.get('spec', {}))) for d in docs if d['kind'] == 'RESTAction'), False)
    check('the headline keeps a non-empty English literal beside its keys, and does not compute one', (bool(head['spec']['widgetData']['text'].strip()), any(t['forPath'] == 'text' for t in head['spec']['widgetDataTemplate'])), (True, False))
    # 6. Graph | List: the switch exists only while a topology is drawn (R4), and List hides the graph
    NODES, NONE = {'graph': {'nodes': [1]}}, {'graph': {'nodes': []}}
    rel_card = doc('Card', 'card-composition-detail-relations')
    extra = tpl(rel_card, 'extraRefId')
    check('the Graph | List switch sits beside the Resources heading only when a graph is drawn', [jq(extra, d) for d in (NODES, NONE, {}, {'graph': None})], ['composition-detail-resources-view', '', '', ''])
    check('the switch is one of the card\'s own references, and the card allows its kind', ('composition-detail-resources-view' in [r['id'] for r in rel_card['spec']['resourcesRefs']['items']], 'segmenteds' in rel_card['spec']['widgetData']['allowedResources']), (True, True))
    seg = doc('Segmented', 'composition-detail-resources-view')['spec']['widgetData']
    check('the switch reads ?resview, Graph first and the default', (seg['queryParam'], seg['defaultValue'], [o['value'] for o in seg['options']]), ('resview', 'graph', ['graph', 'list']))
    grow = tpl(doc('Card', 'card-composition-detail-resources-graph'), 'items')
    check('the graph shows by default and with ?resview=graph, and steps aside for ?resview=list', [len(jq(grow, dict(NODES, **x))) for x in ({}, {'resview': 'graph'}, {'resview': 'list'})], [2, 2, 0])
    check('CONTROL: with no topology ?resview changes nothing (no graph either way)', [len(jq(grow, dict(NONE, **x))) for x in ({}, {'resview': 'list'})], [0, 0])
    check('the list is mounted in every view (the switch never removes the resources)', ['table-composition-detail-relations' in [i['resourceRefId'] for i in jq(tpl(rel_card, 'items'), dict(NODES, resources=[1], **x))] for x in ({}, {'resview': 'list'})], [True, True])
    check('the switch partitions the cells that read it', [sorted(set(['resview']) & set((doc(k, n)['spec'].get('keyExtras') or []))) for k, n in (('Card', 'card-composition-detail-resources-graph'), ('Card', 'card-composition-detail-relations'), ('Segmented', 'composition-detail-resources-view'))], [['resview']] * 3)
    # 7. Workload, not evaluated: said where it is not known, in the catalog's words, and nowhere else
    # Every row, wherever the card puts it (the list leads with some, the fold holds the rest): the split is test-composition-conditions' to check.
    conds = tpl(doc('Listy', 'list-composition-detail-conditions'), 'dataSource')
    assert 'select(.top)' in conds
    conds = conds.replace('select(.top)', 'select(true)')

    def wrow(phase, installed_done=False, **kw):
        data = dict({'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'Creating'}], 'workloadHealthy': None, 'rollout': {'phase': phase, 'stages': [{'key': 'installed', 'state': 'done' if installed_done else 'pending'}]}}, **kw)
        return [r for r in jq(conds, data) if r['type'] == 'Workload']
    nothing = wrow('failed')
    check('a composition that is not ready and has no workload verdict says Workload is not evaluated, and that nothing is running yet', [(r['title'], r['titleKey'], r['description'], r['descriptionKey'], r['tone']) for r in nothing],
          [('Workload · not evaluated', 'app.compositions.conditions.workload-not-evaluated', 'nothing is running yet', 'app.compositions.conditions.workload-nothing-running', 'unknown')])
    check('the same after the install finished: not evaluated, without claiming nothing runs', [(r['titleKey'], r['description'], 'descriptionKey' in r) for r in wrow('converging', installed_done=True)], [('app.compositions.conditions.workload-not-evaluated', '', False)])
    check('CONTROL: a ready composition, a reported verdict, or a Workload condition already there adds no such row', (wrow('ready'), [r['title'] for r in wrow('failed', workloadHealthy=True)], [r['status'] for r in wrow('failed', workloadHealthy=False, conditions=[{'type': 'Workload', 'status': 'False', 'reason': 'x'}])]), ([], ['Workload · Healthy'], ['False']))
    print(f'composition detail notes: {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
