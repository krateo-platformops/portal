#!/usr/bin/env python3
"""The composition resource graph (DET-2): drawn only when there is something true to draw, over the chart's OWN jq.

compositions.graphDefs (helm/compositions-page/templates/_graph.tpl) has two sources. DECLARED: a managed ConfigMap labelled krateo.io/topology whose
topology.json (JSON) names nodes and edges, resources joined to nodes by the krateo.io/topology-node annotation; invalid (not JSON, an edge to no node, a repeated
id, over the caps) gives no graph and a notice. GENERIC: one walker finds what an object names (Ref/Refs keys, serviceName, secretName, claimName, a volume's
configMap) and keeps an edge only when a sibling of that kind and name exists; a kind taken from a field's name is `inferred`. No edge, no graph.
Cases: every reference shape, a reference to a sibling that does not exist (no edge), inferred versus stated, the declared path (valid and each way to be invalid),
the caps. A control drops the sibling-exists test and requires the dangling case to FAIL, so the cases are known to look at it.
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
TPL = os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page', 'templates', '_graph.tpl')
JQ = os.environ.get('JQ', 'jq')


def defs():
    t = open(TPL, encoding='utf-8').read()
    a = t.index('{{- define "compositions.graphDefs" -}}') + len('{{- define "compositions.graphDefs" -}}')
    return re.sub(r'\{\{/\*.*?\*/\}\}', '', t[a:t.index('{{- end -}}')], flags=re.S)


def run(prog, data, body=None):
    p = subprocess.run(_jqprog.argv(JQ, (body if body is not None else defs()) + prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise AssertionError(p.stderr.strip())
    return json.loads(p.stdout)


def obj(kind, name, ns='ns', refs=None, tnode=None, topo=None, istopo=None):
    return {'rkind': kind, 'rapi': 'v1', 'rname': name, 'rns': ns, 'refs': refs or [], 'tnode': tnode, 'topo': topo, 'istopo': (topo is not None) if istopo is None else istopo}


def row(kind, name, state='healthy', ns='ns'):
    return {'kind': kind, 'name': name, 'ns': ns, 'state': state}


def main():
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')
    spec = {'spec': {'template': {'spec': {
        'serviceAccountName': 'sa-x',
        'containers': [{'env': [{'valueFrom': {'secretKeyRef': {'name': 's1', 'key': 'k'}}}, {'valueFrom': {'configMapKeyRef': {'name': 'c1', 'key': 'k'}}}],
                        'envFrom': [{'configMapRef': {'name': 'c2'}}, {'secretRef': {'name': 's2'}}]}],
        'volumes': [{'name': 'a', 'configMap': {'name': 'c3'}}, {'name': 'b', 'persistentVolumeClaim': {'claimName': 'p1'}}, {'name': 'c', 'secret': {'secretName': 's3'}}]}},
        'scaleTargetRef': {'kind': 'Deployment', 'name': 'api'}, 'roleRef': {'kind': 'Role', 'name': 'r1', 'apiGroup': 'rbac'}, 'serviceName': 'svc1',
        'providerConfigRef': {'name': 'pc'}, 'itemRefs': [{'name': 'multi1'}, {'name': 'multi2', 'kind': 'Thing'}]}}
    got = run('refCandidates', spec)
    key = lambda c: (c['kind'], c['name'], c['inferred'])  # noqa: E731
    want = {('Secret', 's1', True), ('ConfigMap', 'c1', True), ('ConfigMap', 'c2', True), ('Secret', 's2', True), ('ConfigMap', 'c3', True),
            ('PersistentVolumeClaim', 'p1', True), ('Secret', 's3', True), ('Deployment', 'api', False), ('Role', 'r1', False), ('Service', 'svc1', True),
            ('ProviderConfig', 'pc', True), ('Item', 'multi1', True), ('Thing', 'multi2', False)}
    check('walker: every shape; a stated kind is exact, a kind from a field name is inferred', {key(c) for c in got}, want)
    check('walker: nothing in an object that names nothing', run('refCandidates', {'spec': {'replicas': 3, 'name': 'x'}}), [])
    check('walker: capped at 50 per object', len(run('refCandidates', {'spec': {'items': {f'k{i}Ref': {'name': f'n{i}'} for i in range(80)}}})), 50)

    dep = obj('Deployment', 'api', refs=[{'name': 'api-cfg', 'ns': '', 'kind': 'ConfigMap', 'inferred': True, 'key': 'configMap'}, {'name': 'gone', 'ns': '', 'kind': 'Secret', 'inferred': True, 'key': 'secretKeyRef'}])
    cm = obj('ConfigMap', 'api-cfg')
    g = run('graphOf(.o; .r)', {'o': [dep, cm], 'r': [row('Deployment', 'api'), row('ConfigMap', 'api-cfg')]})
    check('refs: an edge only to a sibling that exists (the dangling Secret draws nothing), referenced to referencing, inferred kept',
          (g['source'], [(e['from'], e['to'], e['inferred']) for e in g['edges']]), ('refs', [('g:Deployment/ns/api', 'g:ConfigMap/ns/api-cfg', True)]))
    check('refs: DIRECTION: an edge points from the referrer (the Deployment) to the referent (the ConfigMap it mounts), and the referent is the node that has a parent', {n['name']: n['parents'] for n in g['nodes']}, {'api': [], 'api-cfg': ['g:Deployment/ns/api']})
    extra = run('graphOf(.o; .r)', {'o': [dep, cm, obj('Job', 'lonely')], 'r': [row('Deployment', 'api'), row('ConfigMap', 'api-cfg'), row('Job', 'lonely')]})
    check('refs: once there is a graph EVERY managed resource is a node, edges or not (the ones on an edge first)', [n['name'] for n in extra['nodes']], ['api', 'api-cfg', 'lonely'])
    check('refs: no edge at all, no graph', run('graphOf(.o; .r)', {'o': [obj('Deployment', 'a', refs=[{'name': 'zz', 'ns': '', 'kind': 'Secret', 'inferred': True, 'key': 'k'}]), obj('Service', 'b')], 'r': []}), None)
    check('refs: a child that is not itself is not an edge to itself', run('graphOf(.o; .r)', {'o': [obj('ConfigMap', 'x', refs=[{'name': 'x', 'ns': '', 'kind': 'ConfigMap', 'inferred': False, 'key': 'selfRef'}])], 'r': []}), None)
    check('refs: a node carries its state, and a failed one its exception', [(n['name'], n['state'], n['exception']) for n in run('graphOf(.o; .r)', {'o': [dep, cm], 'r': [row('Deployment', 'api', 'failed'), row('ConfigMap', 'api-cfg', 'pending')]})['nodes']],
          [('api', 'done', 'NotReady'), ('api-cfg', 'waiting', '')])
    # SELECTORS: a Service's spec.selector (flat labels), a NetworkPolicy's podSelector.matchLabels and a PodDisruptionBudget's selector.matchLabels whose labels are ALL in
    # a sibling workload's pod-template labels are an inferred edge from the selector's owner to the workload.
    web = dict(obj('Deployment', 'web'), tlabels={'app': 'web', 'tier': 'fe'}, sels=run('labelSelectors', {'spec': {'selector': {'matchLabels': {'app': 'web'}}, 'template': {'metadata': {'labels': {'app': 'web'}}}}}))
    check('selectors: a workload\'s own selector is not a reference (it selects its own pods)', web['sels'], [])
    svc = dict(obj('Service', 'web'), sels=run('labelSelectors', {'spec': {'selector': {'app': 'web'}}}))
    pdb = dict(obj('PodDisruptionBudget', 'web'), sels=run('labelSelectors', {'spec': {'selector': {'matchLabels': {'app': 'web', 'tier': 'fe'}}}}))
    np_ = dict(obj('NetworkPolicy', 'web'), sels=run('labelSelectors', {'spec': {'podSelector': {'matchLabels': {'app': 'web'}}}}))
    miss = dict(obj('Service', 'other'), sels=run('labelSelectors', {'spec': {'selector': {'app': 'web', 'tier': 'be'}}}))
    wild = dict(obj('Service', 'all'), sels=run('labelSelectors', {'spec': {'selector': {}}}))
    check('selectors: the three shapes are read, an empty selector (matches everything) is not', ([svc['sels'], pdb['sels'], np_['sels']], wild['sels']), ([[{'app': 'web'}], [{'app': 'web', 'tier': 'fe'}], [{'app': 'web'}]], []))
    sg = run('graphOf(.o; .r)', {'o': [web, svc, pdb, np_, miss, wild], 'r': [row('Deployment', 'web'), row('Service', 'web'), row('PodDisruptionBudget', 'web'), row('NetworkPolicy', 'web'), row('Service', 'other'), row('Service', 'all')]})
    check('selectors: Service, PodDisruptionBudget and NetworkPolicy each get an inferred edge TO the workload they select; a selector with a label the workload lacks, or an empty one, gets none',
          sorted((e['from'], e['to'], e['inferred'], e['relation']) for e in sg['edges']),
          sorted([('g:Service/ns/web', 'g:Deployment/ns/web', True, 'selector'), ('g:PodDisruptionBudget/ns/web', 'g:Deployment/ns/web', True, 'selector'), ('g:NetworkPolicy/ns/web', 'g:Deployment/ns/web', True, 'selector')]))
    check('selectors: another namespace is never selected', run('graphOf(.o; .r)', {'o': [web, dict(svc, rns='elsewhere')], 'r': []}), None)
    ctrl = defs().replace('($byKN[([$r.kind, $r.name] | tojson)] // [])[]', '$o[]')
    assert ctrl != defs(), 'the control no longer finds the sibling-exists lookup in the graph template'
    dangling = {'o': [obj('Deployment', 'a', refs=[{'name': 'zz', 'ns': '', 'kind': 'Secret', 'inferred': True, 'key': 'k'}]), obj('Service', 'b')], 'r': []}
    if run('graphOf(.o; .r)', dangling, ctrl) == run('graphOf(.o; .r)', dangling):
        bad += 1
        print('FAIL control: dropping the sibling-exists test changed nothing, so the cases do not look at it')

    topo = json.dumps({'nodes': [{'id': 'db', 'label': 'Database'}, {'id': 'app', 'label': 'App'}], 'edges': [{'from': 'db', 'to': 'app', 'relation': 'serves'}]})
    objs = [obj('ConfigMap', 'topo', topo=topo), obj('SQLInstance', 'sql', tnode='db'), obj('Deployment', 'web', tnode='app'), obj('Service', 'web', tnode='app')]
    rows = [row('ConfigMap', 'topo'), row('SQLInstance', 'sql'), row('Deployment', 'web', 'pending'), row('Service', 'web')]
    g = run('graphOf(.o; .r)', {'o': objs, 'r': rows})
    check('topology: declared nodes and edges, resources joined by the annotation', (g['source'], g['notice'], [(e['from'], e['to'], e['relation'], e['inferred']) for e in g['edges']]), ('topology', '', [('t:db', 't:app', 'serves', False)]))
    check('topology: a node is labelled, takes its worst member state, and says what is its parent', [(n['name'], n['kind'], n['state'], n['parents']) for n in g['nodes']],
          [('Database', 'SQLInstance', 'done', []), ('App', 'Deployment', 'waiting', ['t:db'])])
    check('topology: the declared graph wins over the references of the same objects', run('graphOf(.o; .r)', {'o': objs + [dep, cm], 'r': rows})['source'], 'topology')
    # ONLY the composition's own managed children: a labelled ConfigMap of another composition in the same namespace is never read.
    foreign = [obj('ConfigMap', 'other-topo', topo=topo), obj('SQLInstance', 'sql', tnode='db'), obj('Deployment', 'web', tnode='app')]
    check('topology: a labelled ConfigMap that is not among this composition\'s managed rows is ignored', run('graphOf(.o; .r)', {'o': foreign, 'r': [row('SQLInstance', 'sql'), row('Deployment', 'web')]}), None)
    own = run('graphOf(.o; .r)', {'o': foreign, 'r': [row('ConfigMap', 'other-topo'), row('SQLInstance', 'sql'), row('Deployment', 'web')]})
    check('topology: the same ConfigMap as one of its managed rows is read', own['source'], 'topology')
    miss = run('graphOf(.o; .r)', {'o': [obj('ConfigMap', 'topo', topo='')], 'r': [row('ConfigMap', 'topo')]})
    check('topology: labelled but the topology.json key is missing or empty: no graph (no references either) and a notice saying why', (miss['nodes'], miss['notice'], miss['why']), ([], 'invalid', 'missing'))
    cases = (('not JSON', 'nodes: [{id: a}]', 'not-json'), ('an edge to no node', json.dumps({'nodes': [{'id': 'a'}], 'edges': [{'from': 'a', 'to': 'zz'}]}), 'unknown-node'),
             ('a repeated id', json.dumps({'nodes': [{'id': 'a'}, {'id': 'a'}], 'edges': []}), 'repeated-id'), ('no nodes list', json.dumps({'edges': []}), 'shape'),
             ('over the node cap', json.dumps({'nodes': [{'id': f'n{i}'} for i in range(61)], 'edges': []}), 'too-big'),
             ('over the edge cap', json.dumps({'nodes': [{'id': 'a'}], 'edges': [{'from': 'a', 'to': 'a'}] * 201}), 'too-big'))
    for what, t, why in cases:
        g = run('graphOf(.o; .r)', {'o': [obj('ConfigMap', 'topo', topo=t)], 'r': [row('ConfigMap', 'topo')]})
        check(f'topology invalid ({what}): no references either, so no graph; a notice saying why', (g['nodes'], g['edges'], g['notice'], g['why']), ([], [], 'invalid', why))
        # the author's mistake must not hide real references: the references graph is drawn, with the notice
        g2 = run('graphOf(.o; .r)', {'o': [obj('ConfigMap', 'topo', topo=t), dep, cm], 'r': [row('ConfigMap', 'topo'), row('Deployment', 'api'), row('ConfigMap', 'api-cfg')]})
        check(f'topology invalid ({what}): falls back to the real references, with the notice', (g2['source'], g2['notice'], g2['why'], [(e['from'], e['to']) for e in g2['edges']]),
              ('refs', 'invalid', why, [('g:Deployment/ns/api', 'g:ConfigMap/ns/api-cfg')]))
    # The widgets over the chart's own render.
    with tempfile.TemporaryDirectory() as tmp:
        import shutil
        c = os.path.join(tmp, 'c')
        shutil.copytree(os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page'), c)
        m = os.path.join(c, 'Chart.yaml')
        txt = open(m).read().replace('CHART_VERSION', '0.0.0')
        open(m, 'w').write(txt)
        docs = [d for d in yaml.safe_load_all(subprocess.run(['helm', 'template', 't', c], capture_output=True, text=True, check=True).stdout) if d]

    def prog(kind, name, path):
        d = next(x for x in docs if x.get('kind') == kind and x['metadata']['name'] == name)
        e = next(t['expression'] for t in d['spec']['widgetDataTemplate'] if t['forPath'] == path)
        return e.strip().removeprefix('${').removesuffix('}').strip()
    graph = {'source': 'refs', 'notice': '', 'edges': [], 'nodes': [{'uid': 'g:a', 'kind': 'Deployment', 'name': 'api', 'namespace': 'ns', 'label': '', 'state': 'done', 'exception': 'NotReady', 'parents': ['g:b']},
                                                          {'uid': 'g:b', 'kind': 'ConfigMap', 'name': 'cfg', 'namespace': 'ns', 'label': '', 'state': 'waiting', 'exception': '', 'parents': []}]}
    fc = run(prog('FlowChart', 'flowchart-composition-detail-resources-graph', 'data'), {'graph': graph}, body='')
    check('flowchart: one node per graph node, its parents as parentRefs, an exception only where there is one',
          [(n['uid'], n['kind'], n['state'], [p['uid'] for p in n['parentRefs']], n.get('exception')) for n in fc],
          [('g:a', 'Deployment', 'done', ['g:b'], {'label': 'NotReady'}), ('g:b', 'ConfigMap', 'waiting', [], None)])
    check('flowchart: no graph, no nodes', run(prog('FlowChart', 'flowchart-composition-detail-resources-graph', 'data'), {'graph': None}, body=''), [])
    short = lambda out: [i['resourceRefId'].rsplit('-', 1)[1] for i in out]  # noqa: E731
    cd = lambda g, **more: short(run(prog('Card', 'card-composition-detail-resources-graph', 'items'), dict({'graph': g}, **more), body=''))  # noqa: E731
    check('card: something in it only with something to say (nodes, or a refused topology); a null graph leaves it empty', (cd(graph), cd(None), cd({'notice': 'invalid', 'nodes': []}), cd({'notice': '', 'nodes': []})),
          (['graph', 'note'], [], ['note'], []))
    check('card: ?resview=list empties it beside a graph, and not where only the refusal is to be read', (cd(graph, resview='list'), cd({'notice': 'invalid', 'nodes': []}, resview='list')), ([], ['note']))
    widgets = {(d['kind'], d['metadata']['name']): d for d in docs if d.get('spec')}
    card = widgets[('Card', 'card-composition-detail-resources-graph')]['spec']
    check('card: with nothing in it, it is not drawn, and its cell is per ?resview', (card['widgetData'].get('hideWhenEmpty'), card['widgetData']['items'], 'resview' in card['keyExtras']), (True, [], True))
    # THE LEVELS between the page and the graph: every one is one more read before the next can start.
    kinds = {'cards': 'Card', 'flexes': 'Flex', 'rows': 'Row', 'flowcharts': 'FlowChart'}

    def levels(start, goal):
        seen, front, n = {start}, [start], 0
        while front and goal not in front:
            front = [(kinds[r['resource']], r['name']) for k in front for r in (widgets[k]['spec'].get('resourcesRefs') or {}).get('items') or []
                     if r['resource'] in kinds and (kinds[r['resource']], r['name']) in widgets and (kinds[r['resource']], r['name']) not in seen]
            seen.update(front)
            n += 1
        return n if goal in front else None
    goal = ('FlowChart', 'flowchart-composition-detail-resources-graph')
    check('levels: the Resources section mounts the graph card, the card the graph', levels(('Flex', 'composition-detail-resources'), goal), 2)
    check('levels: from the page to the graph', levels(('Flex', 'page-composition-detail'), goal), 5)
    nt = lambda g: run(prog('Paragraph', 'composition-detail-resources-graph-note', 'textKey'), {'graph': g}, body='')  # noqa: E731
    check('note: declared, references, and a refused topology by its reason', (nt({'source': 'topology'}), nt({'source': 'refs'}), nt({'source': 'refs', 'notice': 'invalid', 'why': 'not-json'}), nt({'notice': 'invalid', 'why': 'unknown-node'})),
          ('app.compositions.resources-graph.declared', 'app.compositions.resources-graph.references', 'app.compositions.resources-graph.invalid-not-json', 'app.compositions.resources-graph.invalid-unknown-node'))
    rel = lambda d: [i['resourceRefId'] for i in run(prog('Card', 'card-composition-detail-relations', 'items'), d, body='')]  # noqa: E731
    check('relations: the list when resources exist, one sentence saying why when none', (rel({'resources': [{'name': 'a'}]}), rel({'resources': []}), rel({})), (['composition-detail-relations-count', 'table-composition-detail-relations'], ['composition-detail-relations-empty'], ['composition-detail-relations-empty']))
    rk = lambda d: run(prog('Paragraph', 'composition-detail-relations-empty', 'textKey'), d, body='')  # noqa: E731
    check('relations: still installing vs counted but not recorded', (rk({'rollout': {'phase': 'installing', 'resources': None}}), rk({'rollout': {'phase': 'installing', 'resources': {'ready': 1, 'total': 3}}})),
          ('app.compositions.relations.empty-not-installed', 'app.compositions.relations.empty-counted'))
    check('relations: "the install has not finished" only while installing; Ready, failed, paused or unknown with nothing recorded say just that',
          [rk({'rollout': {'phase': p, 'resources': None}}) for p in ('submitted', 'accepted', 'installing', 'ready', 'failed', 'paused', 'unknown', 'converging')],
          ['app.compositions.relations.empty-not-installed'] * 3 + ['app.compositions.relations.empty-none'] * 5)
    check('relations: a failed read of the composition says so, a refused one says ask; neither says "no resources are recorded"',
          (rk({'readFailed': 'failed', 'rollout': None}), rk({'readFailed': 'denied', 'rollout': None}), rk({'readFailed': None, 'rollout': None})),
          ('app.compositions.relations.read-failed', 'app.compositions.relations.read-denied', 'app.compositions.relations.empty-none'))
    check('relations: Retry only when the read failed and was not refused, and only with nothing listed',
          (rel({'readFailed': 'failed', 'resources': []}), rel({'readFailed': 'denied', 'resources': []}), rel({'resources': []}), rel({'readFailed': 'failed', 'resources': [{'name': 'a'}]})),
          (['composition-detail-relations-empty', 'composition-detail-relations-retry'], ['composition-detail-relations-empty'], ['composition-detail-relations-empty'], ['composition-detail-relations-count', 'table-composition-detail-relations']))
    print(f'composition graph: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
