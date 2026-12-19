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


def render(chart):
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
        proc = subprocess.run(['helm', 'template', 'a', copy, '--namespace', NS],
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
out = jq(srv, base)
check('servers: no row picked, no drawer content', out['detail'], None)
d = jq(srv, dict(base, rowServer='kubectl-mcp', rowNamespace=NS))['detail']
check('drawer: the picked server, its state and who binds each tool', (d['name'], d['state'], [(t['name'], t['boundBy']) for t in d['tools']], d['consumers']),
      ('kubectl-mcp', 'Accepted', [('a', 1), ('b', 0)], [{'agent': 'k8s-agent', 'namespace': NS, 'tools': 1, 'needsApproval': 1}]))
d = jq(srv, dict(base, rowServer='broken-mcp', rowNamespace=NS))['detail']
check('drawer: a refused server says what to do, in one plain sentence, and keeps the server text apart', (d['state'], d['fix'].startswith('kagent does not accept'), d['reason']), ('Not accepted', True, 'dial failed'))
fx = named(docs, 'Paragraph', 'agents-server-detail-fix')
check('drawer: the fix is a catalog key, per case', [jq(template(fx, 'textKey'), {'detail': {'fixCase': jq(srv, dict(base, rowServer=n, rowNamespace=NS))['detail']['fixCase']}}) for n in ('kubectl-mcp', 'broken-mcp')], ['app.agents.server-fix.' + k for k in ('none', 'refused')])
check('drawer: a name from another namespace picks nothing', jq(srv, dict(base, rowServer='kubectl-mcp', rowNamespace='other'))['detail'], None)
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

if failures:
    print('FAIL: ' + str(len(failures)) + ' failure(s)')
    for f in failures:
        print('  ' + f)
    sys.exit(1)
print('ok: agents page tabs and tool server drawer (0 failure(s))')
