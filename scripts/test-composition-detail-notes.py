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
    proc = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True, check=False)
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

    # 2. the Version row
    ra = next(d for d in docs if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'composition-detail-catalog')['spec']['filter']
    start = ra.index('| ([ $vers[] | select(type == "object") | ((.version')
    end = ra.index('as $ix', start) + len('as $ix')
    snippet = re.sub(r'\s+', ' ', ra[start:end])
    prog = '. as $in | $in.vers as $vers | $in.st as $st ' + snippet + ' | { latest: ($rel | last // ""), behind: (if $ix == null then null else (($rel | length) - 1 - $ix) end) }'

    def versions(installed, *vs):
        return jq(prog, {'vers': [{'version': v} for v in vs], 'st': {'helmChartVersion': installed}})
    check('one version behind', versions('1.3.0', '1.4.0', '1.3.0', '1.2.0'), {'latest': '1.4.0', 'behind': 1})
    check('Latest is zero behind', versions('1.4.0', '1.4.0', '1.3.0'), {'latest': '1.4.0', 'behind': 0})
    check('numeric order, not text order (1.10.0 is newer than 1.9.0)', versions('1.9.0', '1.9.0', '1.10.0', '1.2.0'), {'latest': '1.10.0', 'behind': 1})
    check('only versions between the two count, however the entry is ordered', versions('1.0.0', '1.3.0', '1.1.0', '1.0.0', '1.2.0'), {'latest': '1.3.0', 'behind': 3})
    check('a pre-release is not released: it neither counts nor is the latest', versions('1.3.0', '1.4.0-rc1', '1.3.0'), {'latest': '1.3.0', 'behind': 0})
    check('CONTROL: no count when the running version is not in the entry, and none without a running version', (versions('9.9.9', '1.4.0', '1.3.0')['behind'], versions('', '1.4.0')['behind']), (None, None))
    check('CONTROL: an entry with no versions has no latest and no count', versions('1.3.0'), {'latest': '', 'behind': None})
    row = next(d for d in docs if d['kind'] == 'Descriptions' and d['metadata']['name'] == 'descriptions-composition-detail-built-from')
    items = next(t['expression'] for t in row['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip()[2:-1]

    def version_row(behind):
        out = jq(items, {'detail': {'metadata': {'labels': {}}}, 'builtFrom': {'installed': '1.3.0', 'versionsBehind': behind}})
        return next(i for i in out if i['label'] == 'Version')
    check('the row says Latest', (version_row(0)['note'], version_row(0)['noteKey']), ('Latest', 'app.compositions.built-from.latest'))
    check('the row says how many behind, with the count for the plural', (version_row(2)['noteKey'], version_row(2)['noteParams']), ('app.compositions.built-from.versions-behind', {'count': 2}))
    check('CONTROL: no count known, no note', 'note' in version_row(None), False)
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
    check('a failed creation reads Creation stopped with the controller\u2019s own words, unchanged', headline('failed', 'app.compositions.rollout.failed-install', MSG), ('app.compositions.rollout.creation-stopped', {'reason': MSG}))
    check('a failed upgrade reads Upgrade stopped', headline('failed', 'app.compositions.rollout.failed-upgrade', MSG)[0], 'app.compositions.rollout.upgrade-stopped')
    check('CONTROL: no message, a multi-line one, a long one, another headline or another phase keep the plain headline',
          [headline('failed', 'app.compositions.rollout.failed-install', m)[0] for m in ('', 'line one\nline two', 'x' * 161)] + [headline('failed', 'app.compositions.rollout.not-ready', MSG)[0], headline('installing', 'app.compositions.rollout.installing', MSG)[0]],
          ['app.compositions.rollout.failed-install', 'app.compositions.rollout.failed-install', 'app.compositions.rollout.failed-install', 'app.compositions.rollout.not-ready', 'app.compositions.rollout.installing'])
    card = tpl(doc('Card', 'card-composition-detail-status'), 'items')

    def below(phase, key, message):
        data = {'detail': {'status': {'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'Whatever', 'message': message}]}}, 'cluster': {}, 'rollout': {'phase': phase, 'headlineKey': key, 'stages': []},
                'failure': {'message': message, 'sentence': 'Ask an admin.', 'condition': {'type': 'Ready'}}}
        return [i['resourceRefId'] for i in jq(card, data)]
    check('said once: the message is left out beneath when the headline carries it, the action sentence stays', ('composition-detail-ready-failure' in below('failed', 'app.compositions.rollout.failed-install', MSG), 'composition-detail-failure' in below('failed', 'app.compositions.rollout.failed-install', MSG)), (False, True))
    check('CONTROL: a long or multi-line message is not in the headline, so it stays beneath in full', ['composition-detail-ready-failure' in below('failed', 'app.compositions.rollout.failed-install', m) for m in ('a\nb', 'x' * 200)], [True, True])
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
          (['flowchart-composition-detail-resources-graph', 'composition-detail-resources-graph-legend', 'composition-detail-resources-graph-note'], ['composition-detail-resources-graph-note'], ['flowchart-composition-detail-resources-graph', 'composition-detail-resources-graph-note'], ['flowchart-composition-detail-resources-graph', 'composition-detail-resources-graph-note']))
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
    grow = tpl(doc('Row', 'composition-detail-graph-row'), 'items')
    check('the graph shows by default and with ?resview=graph, and steps aside for ?resview=list', [len(jq(grow, dict(NODES, **x))) for x in ({}, {'resview': 'graph'}, {'resview': 'list'})], [1, 1, 0])
    check('CONTROL: with no topology ?resview changes nothing (no graph either way)', [len(jq(grow, dict(NONE, **x))) for x in ({}, {'resview': 'list'})], [0, 0])
    check('the list is mounted in every view (the switch never removes the resources)', ['table-composition-detail-relations' in [i['resourceRefId'] for i in jq(tpl(rel_card, 'items'), dict(NODES, resources=[1], **x))] for x in ({}, {'resview': 'list'})], [True, True])
    check('the switch partitions the cells that read it', [sorted(set(['resview']) & set((doc(k, n)['spec'].get('keyExtras') or []))) for k, n in (('Row', 'composition-detail-graph-row'), ('Card', 'card-composition-detail-relations'), ('Segmented', 'composition-detail-resources-view'))], [['resview']] * 3)
    # 7. Workload, not evaluated: said where it is not known, in the catalog's words, and nowhere else
    conds = tpl(doc('Listy', 'list-composition-detail-conditions'), 'dataSource')

    def wrow(phase, installed_done=False, **kw):
        data = dict({'conditions': [{'type': 'Ready', 'status': 'False', 'reason': 'Creating'}], 'workloadHealthy': None, 'rollout': {'phase': phase, 'stages': [{'key': 'installed', 'state': 'done' if installed_done else 'pending'}]}}, **kw)
        return [r for r in jq(conds, data) if r['type'] == 'Workload']
    nothing = wrow('failed')
    check('a composition that is not ready and has no workload verdict says Workload is not evaluated, and that nothing is running yet', [(r['title'], r['titleKey'], r['desc'], r['descKey'], r['tone']) for r in nothing],
          [('Workload · not evaluated', 'app.compositions.conditions.workload-not-evaluated', 'nothing is running yet', 'app.compositions.conditions.workload-nothing-running', 'unknown')])
    check('the same after the install finished: not evaluated, without claiming nothing runs', [(r['titleKey'], r['desc'], 'descKey' in r) for r in wrow('converging', installed_done=True)], [('app.compositions.conditions.workload-not-evaluated', '', False)])
    check('CONTROL: a ready composition, a reported verdict, or a Workload condition already there adds no such row', (wrow('ready'), [r['title'] for r in wrow('failed', workloadHealthy=True)], [r['status'] for r in wrow('failed', workloadHealthy=False, conditions=[{'type': 'Workload', 'status': 'False', 'reason': 'x'}])]), ([], ['Workload · Healthy'], ['False']))
    print(f'composition detail notes: {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
