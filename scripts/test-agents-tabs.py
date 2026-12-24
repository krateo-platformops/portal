#!/usr/bin/env python3
"""The Agents page's fixed columns and the tool server drawer (AGT-3).

Renders helm/portal-agents and runs the RESTActions' own filters and the widgets' own widgetDataTemplate
expressions, so the test cannot drift from the chart. JQ=<gojq> runs it on the engine snowplow uses.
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
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'portal-agents')
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'
JARGON = re.compile(r'x-kagent-host|HTTPRoute|componentValues|extraSubAgents|subAgents|Installer|kubectl|agentgateway-policies')


failures = []


def render(chart, *extra):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'APP_VERSION', 'SOURCE_REF'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'a', copy, '--namespace', NS, *extra],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


class Absent(dict):
    """What `named` returns for a widget the chart does not render: every lookup answers Absent again, so a
    check on it fails by value instead of the whole run dying on the first missing widget."""
    def __getitem__(self, key):
        return Absent()

    def __iter__(self):
        return iter(())


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    failures.append(f'{kind}/{name} is not in the rendered chart')
    return Absent()


def has(docs, kind, name):
    return any(d.get('kind') == kind and d.get('metadata', {}).get('name') == name for d in docs)


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data),
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def template(widget, for_path):
    """The jq of a widget's widgetDataTemplate entry for `for_path`, without the ${ } wrapper."""
    for entry in widget['spec'].get('widgetDataTemplate', []):
        if entry['forPath'] == for_path:
            return entry['expression'].strip()[2:-1]
    raise AssertionError(f"{widget['metadata']['name']} has no template for {for_path}")


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def agent(name, conds, tools=()):
    return {'apiVersion': 'kagent.dev/v1alpha2', 'kind': 'Agent',
            'metadata': {'name': name, 'namespace': NS, 'labels': {'krateo.io/composition-id': 'x'}},
            'spec': {'description': '', 'type': 'Declarative',
                     'declarative': {'modelConfig': 'default-model-config', 'tools': list(tools)}},
            'status': {'conditions': conds}}


READY = [{'type': 'Ready', 'status': 'True'}, {'type': 'Accepted', 'status': 'True'}]
MODELS = {'items': [{'metadata': {'name': 'default-model-config', 'namespace': NS},
                     'spec': {'provider': 'Anthropic', 'model': 'claude-sonnet-5-5'}}]}


def route(*hosts):
    return {'metadata': {'name': 'agents', 'namespace': NS}, 'spec': {
        'parentRefs': [{'name': 'agentgateway'}],
        'rules': [{'matches': [{'headers': [{'name': 'x-kagent-host', 'value': h}]}],
                   'backendRefs': [{'name': h.split('.')[0], 'port': 8080}]} for h in hosts]}}


def policy(*hosts):
    exprs = []
    for h in hosts:
        exprs += [f"request.headers['x-kagent-host'] == '{h}' && request.path.endsWith('/.well-known/agent-card.json')",
                  f"request.headers['x-kagent-host'] == '{h}'"]
    return {'metadata': {'name': 'p', 'namespace': NS},
            'spec': {'traffic': {'authorization': {'action': 'Allow', 'policy': {'matchExpressions': exprs}}}}}


docs = render(CHART)
tbl = named(docs, 'Table', 'agents-list')['spec']
check('agents table: twelve fixed columns, none computed', ([c['valueKey'] for c in tbl['widgetData']['columns']], [t['forPath'] for t in tbl.get('widgetDataTemplate', [])]),
      (['name', 'pattern', 'role', 'model', 'runtime', 'tools', 'servers', 'delegates', 'approvals', 'owner', 'gateway', 'status'], ['dataSource']))
check('agents table: every column title has a catalog key', all(c.get('titleKey', '').startswith('app.agents.') for c in tbl['widgetData']['columns']), True)
check('agents table: every column dims its empty cells instead of disappearing', all(c.get('dimEmpty') is True for c in tbl['widgetData']['columns']), True)
check('agents table: Needs approval, not HITL', [c['title'] for c in tbl['widgetData']['columns'] if c['valueKey'] == 'approvals'], ['Needs approval'])
srv = named(docs, 'RESTAction', 'agents-servers')['spec']['filter']
S = lambda name, acc, tools=('a', 'b'): {'metadata': {'name': name, 'namespace': NS}, 'spec': {'url': f'http://{name}.{NS}:8080/mcp', 'protocol': 'STREAMABLE_HTTP'},
    'status': {'discoveredTools': [{'name': t, 'description': 'd'} for t in tools], 'conditions': [{'type': 'Accepted', 'status': 'True' if acc else 'False', 'message': 'dial failed'}]}}
ag = {'metadata': {'name': 'k8s-agent', 'namespace': NS}, 'spec': {'declarative': {'tools': [{'type': 'McpServer', 'mcpServer': {'name': 'kubectl-mcp', 'toolNames': ['a'], 'requireApproval': ['a']}}]}}}
base = {'servers': {'items': [S('kubectl-mcp', True), S('broken-mcp', False)]}, 'agents': {'items': [ag]}, 'backends': {'items': []}, 'routes': {'items': []}}
det = named(docs, 'RESTAction', 'agents-server-detail')['spec']['filter']
out = jq(srv, base)
check('servers: no row picked, no drawer content', jq(det, base)['detail'], None)
check('servers: the page\'s RESTAction no longer carries the drawer, and reads no row extra', ('detail' in out, 'rowServer' in srv, 'rowNamespace' in srv), (False, False, False))
d = jq(det, dict(base, rowServer='kubectl-mcp', rowNamespace=NS))['detail']
check('drawer: the picked server, its state and who binds each tool', (d['name'], d['state'], [(t['name'], t['boundBy']) for t in d['tools']], d['consumers']),
      ('kubectl-mcp', 'Accepted', [('a', 1), ('b', 0)], [{'agent': 'k8s-agent', 'namespace': NS, 'tools': 1, 'needsApproval': 1}]))
d = jq(det, dict(base, rowServer='broken-mcp', rowNamespace=NS))['detail']
check('drawer: a refused server says what to do, in one plain sentence, and keeps the server text apart', (d['state'], d['fix'].startswith('kagent does not accept'), d['reason']), ('Not accepted', True, 'dial failed'))
fx = named(docs, 'Paragraph', 'agents-server-detail-fix')
check('drawer: the fix is a catalog key, per case', [jq(template(fx, 'textKey'), {'detail': {'fixCase': jq(det, dict(base, rowServer=n, rowNamespace=NS))['detail']['fixCase']}}) for n in ('kubectl-mcp', 'broken-mcp')], ['app.agents.server-fix.' + k for k in ('none', 'refused')])
check('drawer: a name from another namespace picks nothing', jq(det, dict(base, rowServer='kubectl-mcp', rowNamespace='other'))['detail'], None)
# the drawer is a RESTAction of its own, and shares the four reads with the page's
ra = lambda n: named(docs, 'RESTAction', n)['spec']
check('drawer: the same four reads as the page, each the caller\'s own (userAccessFilter) and tolerant of a failure', (ra('agents-server-detail')['api'] == ra('agents-servers')['api'], [(a['name'], a['userAccessFilter']['verb'], a['continueOnError'], a['errorKey']) for a in ra('agents-server-detail')['api']]),
      (True, [('servers', 'list', True, 'serversError'), ('agents', 'list', True, 'agentsError'), ('backends', 'list', True, 'backendsError'), ('routes', 'list', True, 'routesError')]))
check('drawer: the four reads carry no dependsOn, so no step relies on the order of another', ['dependsOn' in a for a in ra('agents-server-detail')['api']], [False] * 4)
dd = lambda **kw: jq(det, dict(base, rowServer='kubectl-mcp', rowNamespace=NS, **kw))['detail']
check('drawer: the agent list unreadable says null for who binds a tool and who uses the server, never 0 or an empty list',
      (lambda d: (d['consumers'], [t['boundBy'] for t in d['tools']]))(dd(agents={}, agentsError=[{'code': 403}])), (None, [None, None]))
check('drawer: the server list unreadable gives no drawer, not an empty one', jq(det, dict(base, servers={}, serversError=[{'code': 403}], rowServer='kubectl-mcp', rowNamespace=NS))['detail'], None)
GWB = lambda host: {'items': [{'metadata': {'name': 'gw', 'namespace': NS}, 'spec': {'mcp': {'targets': [{'static': {'host': host}}]}}}]}
GWR = {'items': [{'metadata': {'name': 'r', 'namespace': NS}, 'spec': {'rules': [{'backendRefs': [{'kind': 'AgentgatewayBackend', 'name': 'gw'}]}]}}]}
check('drawer: the gateway word follows the same join as the page: routed says nothing to fix, unrouted says no route, a join that is not known says nothing',
      [dd(backends=GWB(f'kubectl-mcp.{NS}.svc:80'), routes=GWR)['fixCase'], dd(backends=GWB(f'other.{NS}.svc:80'), routes=GWR)['fixCase'], dd(backends={'items': []}, routes=GWR)['fixCase']],
      ['none', 'no-route', 'none'])
check('drawer and page agree: the server the page calls unrouted is the one whose drawer says so',
      ([r['statusLabel'] for r in jq(srv, dict(base, backends=GWB(f'other.{NS}.svc:80'), routes=GWR))['servers'] if r['rawName'] == 'kubectl-mcp'], dd(backends=GWB(f'other.{NS}.svc:80'), routes=GWR)['fixCase']),
      (['no gateway route'], 'no-route'))

row = named(docs, 'Table', 'agents-servers-list')['spec']['widgetData']
check('servers table: a row opens the drawer with its name and namespace as extras', (row['actions']['openDrawer'][0]['extras'], row['rowActions'][0]['actionId']),
      ({'rowServer': 'serverName', 'rowNamespace': 'serverNs'}, 'open-server'))
tabs = named(docs, 'Tabs', 'agents-main')['spec']['widgetData']['items']
check('tabs: each carries a stable key, so ?tab= opens it in any language', [x['key'] for x in tabs], ['agents', 'tool-servers', 'policies', 'topology', 'spend'])
check('tabs: by job, and no Request flow tab', [t['label'] for t in tabs], ['Agents', 'Tool servers', 'Policies', 'Topology', 'Spend'])
check('header: New agent and Ask Agentiko only', [i['resourceRefId'] for i in named(docs, 'PageHeader', 'agents-page-header')['spec']['widgetData']['items']], ['agents-ask-agentiko', 'agents-new'])
check('the policies tab carries Add policy beside the standalone warning', [i['resourceRefId'] for i in named(docs, 'Flex', 'agents-policies-toolbar')['spec']['widgetData']['items']], ['agents-policies-standalone', 'agents-policy-new-header'])
check('topology: the request flow is a help drawer', named(docs, 'Button', 'agents-topology-help')['spec']['widgetData']['actions']['openDrawer'][0]['resourceRefId'], 'agents-flow-block')

cl = named(docs, 'Listy', 'agents-servers-cards')['spec']['widgetData']
check('server cards open the tool server drawer too (the card used to have no action)',
      (cl['actions']['openDrawer'][0]['extras'], [a['actionId'] for a in cl['itemTemplate']['rowActions']]), ({'rowServer': 'serverName', 'rowNamespace': 'serverNs'}, ['open-server']))
cards = jq(srv, base)['cards']
check('every server card has both', all(c.get('serverName') and c.get('serverNs') for c in cards), True)

check('agent cards: the CTA is a catalog key', named(docs, 'Listy', 'agents-cards')['spec']['widgetData']['itemTemplate'].get('cardCtaKey'), 'app.agents.card.open')

lst = named(docs, 'RESTAction', 'agents-list')['spec']['filter']
check('the By pattern bars are keyed', 'app.agents.pattern.orchestrators' in lst and 'app.agents.pattern.specialists' in lst and 'app.agents.pattern.bench' in lst, True)
check('and the bar list reads the keyed title', named(docs, 'Listy', 'agents-pattern')['spec']['widgetData']['itemTemplate']['primaryText'], '{title}')

# --- who created the agent (AGT-1 follow-up): the Kyverno stamp and the journey line ---------------------------------
det = named(docs, 'RESTAction', 'agent-detail')['spec']['filter']
NSX = 'krateo-system'
a = {'apiVersion': 'kagent.dev/v1alpha2', 'kind': 'Agent', 'metadata': {'name': 'k8s-agent', 'namespace': NSX, 'annotations': {'krateo.io/created-by': 'sam'}},
     'spec': {'declarative': {'modelConfig': 'm'}}, 'status': {'conditions': []}}
din = {'name': 'k8s-agent', 'namespace': NSX, 'agent': a, 'models': {'items': []}, 'servers': {'items': []}, 'peers': {'items': []}, 'deployments': [], 'routes': {'items': []}, 'policies': {'items': []}}
check('journey: the creator comes from the annotation', jq(det, din)['journey']['createdBy'], 'sam')
a2 = json.loads(json.dumps(a)); del a2['metadata']['annotations']
check('journey: no annotation, no creator (never a guess)', jq(det, dict(din, agent=a2))['journey']['createdBy'], '')
jn = named(docs, 'Steps', 'agent-detail-journey')
item = lambda o: jq(template(jn, 'items'), o)[0]
check('journey: Created says by whom when it is known', (item({'namespace': NSX, 'journey': {'createdBy': 'sam'}})['description'], item({'namespace': NSX, 'journey': {'createdBy': 'sam'}})['descriptionKey']), ('In namespace krateo-system, by sam.', 'app.agents.journey.created-detail-by'))
check('journey: and does not when it is not', item({'namespace': NSX, 'journey': {}})['descriptionKey'], 'app.agents.journey.created-detail')
check('the creator policy is off unless enabled', has(docs, 'MutatingPolicy', 'krateo-agent-created-by'), False)
on = render(CHART, '--set', 'creatorStamp.enabled=true')
mp = named(on, 'MutatingPolicy', 'krateo-agent-created-by')
check('enabled: a policies.kyverno.io/v1 MutatingPolicy, no legacy ClusterPolicy (Kyverno 1.20 does not run it)',
      (mp['apiVersion'], has(on, 'ClusterPolicy', 'krateo-agent-created-by')), ('policies.kyverno.io/v1', False))
check('enabled: it matches only CREATE of kagent.dev agents and never overwrites a stamp',
      (mp['spec']['matchConstraints']['resourceRules'][0]['operations'], mp['spec']['matchConstraints']['resourceRules'][0]['resources'],
       'created-by' in mp['spec']['matchConditions'][0]['expression']), (['CREATE'], ['agents'], True))
check('enabled: it does not fail closed: the stamp is information, so a Kyverno outage must not stop an Agent being created', mp['spec']['failurePolicy'], 'Ignore')
import copy
closed = copy.deepcopy(mp); closed['spec']['failurePolicy'] = 'Fail'
check('control: the same check on a policy that fails closed is not satisfied', closed['spec']['failurePolicy'] == 'Ignore', False)
check('enabled: admission only, so Kyverno does not ask for a read right on agents', mp['spec'].get('evaluation'), {'background': {'enabled': False}})
roles = lambda ds: sorted((d['kind'], d['metadata']['name']) for d in ds if d and d.get('kind') in ('ClusterRole', 'ClusterRoleBinding', 'Role', 'RoleBinding'))
check('enabled: the stamp policy adds no role of any kind (admission only, it needs no right)', roles(on), roles(docs))

# --- the manifest hides literal environment values (a valueFrom is a reference and stays) -----------------------------
MASKV = '\u2022' * 6
ae = json.loads(json.dumps(a))
ae['metadata']['managedFields'] = [{'manager': 'invented-manager-1'}]
ae['metadata']['annotations']['kubectl.kubernetes.io/last-applied-configuration'] = json.dumps({'spec': {'env': [{'name': 'T', 'value': 'invented-secret-9'}]}})
ae['spec']['declarative']['deployment'] = {'env': [{'name': 'API_TOKEN', 'value': 'invented-secret-1'}, {'name': 'EMPTY', 'value': ''},
                                                  {'name': 'FROM_SECRET', 'valueFrom': {'secretKeyRef': {'name': 'creds', 'key': 'token'}}}]}
mo = jq(det, dict(din, agent=ae))
mj = json.loads(mo['manifestJson'])
check('manifest: a literal env value is hidden, an empty one and a valueFrom stay', mj['spec']['declarative']['deployment']['env'],
      [{'name': 'API_TOKEN', 'value': MASKV}, {'name': 'EMPTY', 'value': ''}, {'name': 'FROM_SECRET', 'valueFrom': {'secretKeyRef': {'name': 'creds', 'key': 'token'}}}])
check('manifest: no invented value in the manifest text, managedFields and last-applied are gone', ('invented-' in mo['manifestJson'], 'managedFields' in mj['metadata']), (False, False))
check('manifest: the card is told something is hidden', mo['manifestMasked'], True)
check('manifest: nothing hidden, nothing said', jq(det, din)['manifestMasked'], False)
leaky = det.replace(' | maskEnv | tojson', ' | tojson')
check('CONTROL: without the mask the literal is in the answer', (leaky != det and 'invented-secret-1' in json.dumps(jq(leaky, dict(din, agent=ae)))), True)
# --- the Environment table: the drift is decided here, no typed value is sent ----------------------------------------------
def env_answer(declared, running):
    ag = json.loads(json.dumps(a)); ag['spec']['declarative']['deployment'] = {'env': declared}
    dep = {'name': 'k8s-agent', 'namespace': NSX, 'labels': {'kagent': 'k8s-agent'}, 'wanted': 1, 'status': {'readyReplicas': 1}, 'containers': [{'name': 'c', 'env': running}]}
    return jq(det, dict(din, agent=ag, deployments=[dep]))
eo = env_answer([{'name': 'SAME', 'value': 'invented-secret-2'}, {'name': 'CHANGED', 'value': 'invented-secret-3'}, {'name': 'REF', 'valueFrom': {'secretKeyRef': {'name': 'c', 'key': 'k'}}}],
                [{'name': 'SAME', 'value': 'invented-secret-2'}, {'name': 'CHANGED', 'value': 'invented-secret-4'}, {'name': 'REF', 'valueFrom': {'secretKeyRef': {'name': 'c', 'key': 'k'}}}])
rows = {r['name']: r for r in eo['envRows']}
check('env table: no typed value anywhere in the answer', 'invented-' in json.dumps(eo), False)
check('env table: the drift is still decided (only the changed value differs, a reference is never drift)', {k: v['drift'] for k, v in rows.items()}, {'SAME': False, 'CHANGED': True, 'REF': False})
check('env table: the cells say a value is hidden, a reference still says where it comes from', {k: (v['declared'], v['running']) for k, v in rows.items()},
      {'SAME': (MASKV, MASKV), 'CHANGED': (MASKV, MASKV), 'REF': ('from a Secret', 'from a Secret')})
ecols = {c['valueKey']: c for c in named(docs, 'Table', 'agent-detail-env')['spec']['widgetData']['columns']}
check('env table: no name or reference is cut (each column wraps, the two value columns share one width)', [(k, ecols[k].get('wrap'), ecols[k].get('minWidth')) for k in ('name', 'declared', 'running')], [('name', True, 220), ('declared', True, 200), ('running', True, 200)])
check('env table: on a narrow screen the two value columns stack under the name, each with its title, so the sentence over the table finds its label', [(k, ecols[k].get('stackBelow')) for k in ('name', 'declared', 'running')], [('name', None), ('declared', 600), ('running', 600)])
check('env table: a reference says what it comes from, by key and in words, never by field name', {k: (v['declared'], v['declaredKey'], v['declaredParams']) for k, v in rows.items() if k == 'REF'},
      {'REF': ('from a Secret', 'app.agents.env.source', {'source': 'secretKeyRef'})})
check('env table: the same for the running column', (rows['REF']['running'], rows['REF']['runningKey'], rows['REF']['runningParams']), ('from a Secret', 'app.agents.env.source', {'source': 'secretKeyRef'}))
check('env table: a typed value has no key (it is hidden)', (rows['SAME']['declaredKey'], rows['SAME']['runningKey']), ('', ''))
cells = jq(template(named(docs, 'Table', 'agent-detail-env'), 'dataSource'), {'envRows': eo['envRows']})
check('env table: the cell of a reference carries the key and its source', [c for row in cells for c in row if c['valueKey'] == 'declared' and c.get('stringValue') == 'from a Secret'][0].get('stringValueKey'), 'app.agents.env.source')
nd = env_answer([{'name': 'X', 'value': 'v'}], [])
check('env table: a variable absent from the pod says so by key', (nd['envRows'][0]['runningKey'], nd['envRows'][0]['runningParams']), ('app.agents.env.running', {'state': 'absent'}))
check('deployment card: caption, workload and image by key', (eo['deployment']['captionKey'], eo['deployment']['captionParams']['count'], eo['deployment']['captionParams']['note'], eo['deployment']['workloadKey'], eo['deployment']['workloadParams']['state'], eo['deployment']['imageKey']),
      ('app.agents.env.caption', 3, 'other', 'app.agents.deployment.workload', 'found', 'app.agents.deployment.no-image'))
dsc = named(docs, 'Descriptions', 'descriptions-agent-detail-deployment')
ditems = jq(template(dsc, 'items'), {'deployment': eo['deployment']})
check('deployment rows: Workload and Image have label and value keys', [(i['label'], i['labelKey'], i.get('valueKey', '')) for i in ditems][:2], [('Workload', 'app.agents.deployment.workload-label', 'app.agents.deployment.workload'), ('Image', 'app.agents.deployment.image-label', 'app.agents.deployment.no-image')])
dcard = named(docs, 'Card', 'card-agent-detail-deployment')
check('deployment card: the caption is the one catalog message', (jq(template(dcard, 'headerLeftKey'), eo), jq(template(dcard, 'headerLeftParams'), eo)['count']), ('app.agents.env.caption', 3))
check('env table: the card is told a value is hidden, and not when none is', (eo['envHidden'], env_answer([{'name': 'R', 'valueFrom': {'configMapKeyRef': {'name': 'c', 'key': 'k'}}}], [])['envHidden']), (True, False))
leaky = det.replace('($e.value | maskAll)', '$e.value')
check('CONTROL: without the mask the declared value is in the answer', leaky != det and 'invented-secret-3' in json.dumps(jq(leaky, dict(din, agent=dict(a, spec={'declarative': {'deployment': {'env': [{'name': 'CHANGED', 'value': 'invented-secret-3'}]}}})))), True)
dc = named(docs, 'Card', 'card-agent-detail-deployment')
check('env table: the sentence over it shows only when a value is hidden', ([i['resourceRefId'] for i in jq(template(dc, 'items'), {'envHidden': True, 'envRows': [1]})], [i['resourceRefId'] for i in jq(template(dc, 'items'), {'envRows': [1]})]),
      (['descriptions-agent-detail-deployment', 'agent-detail-env-hidden', 'agent-detail-env'], ['descriptions-agent-detail-deployment', 'agent-detail-env']))
ep = named(docs, 'Paragraph', 'agent-detail-env-hidden')['spec']['widgetData']
check('env sentence: its words and key', (ep['text'], ep['textKey']), ('Values typed here are hidden. The tag shows where the running container differs.', 'app.agents.env.hidden'))
mc = named(docs, 'Card', 'card-agent-detail-manifest')
check('manifest card: the warning shows only when something is hidden', (jq(template(mc, 'items'), {'manifestMasked': True}), jq(template(mc, 'items'), {})),
      ([{'resourceRefId': 'agent-detail-manifest-masked'}, {'resourceRefId': 'agent-detail-manifest'}], [{'resourceRefId': 'agent-detail-manifest'}]))
mp = named(docs, 'Paragraph', 'agent-detail-manifest-masked')['spec']['widgetData']
check('manifest warning: its words and key, small like the line above', (mp['text'], mp['textKey'], mp['size']), ('Environment values are hidden here. A copy of this manifest can’t be applied as it is.', 'app.agents.manifest.masked', 'small'))

if failures:
    print('FAIL: ' + str(len(failures)) + ' failure(s)')
    for f in failures:
        print('  ' + f)
    sys.exit(1)
print('ok: agents page tabs and tool server drawer (0 failure(s))')
