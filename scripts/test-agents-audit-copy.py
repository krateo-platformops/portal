#!/usr/bin/env python3
"""The words and the order of the agent pages, from the portal design-system audit (P3, P14, P17, P21, G12).

What the audit found on helm/portal-agents, and what this holds:

  /agents/new        the form comes FIRST. The registration story is one plain sentence in the header and a
                     COLLAPSED panel under the form; it used to be a 700px card of installer / kubectl /
                     HTTPRoute instructions above the first field. Required free-text fields carry an example
                     and Runtime opens on its default.
  /agents            the subtitle is one sentence of purpose with no counts (the tiles carry them) and the
                     header names no agent-level exception (each row does; one pill for a failed read).
  /agents/{ns}/{n}   a broken gateway registration is said once, in plain words; the header name, route and
                     Installer value are a collapsed "Technical details" panel; the Identity card drops its
                     "Reachable at" row while the alert says the same thing.
  Topology tab       no gateway visible is informational (not the error colour), the heading is a name and not
                     a claim, and the copy carries no header names.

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

# --- /agents/new: the form comes first -----------------------------------------------------------
root = named(docs, 'Flex', 'page-agent-create')['spec']
order = [i['resourceRefId'] for i in root['widgetData']['items']]
check('create: the form card precedes everything but the header', order[:2], ['agent-create-page-header', 'agent-create-form-card'])
check('create: the registration panel is last, after the form', order[-1], 'agent-create-registration')
check('create: no widget between the header and the form', len(order), 3)
check('create: the pre-flight card and alert are gone',
      (has(docs, 'Card', 'agent-create-gateway-card'), has(docs, 'Alert', 'agent-create-gateway')), (False, False))
panel = named(docs, 'Collapse', 'agent-create-registration')['spec']['widgetData']
check('create: the registration panel starts closed', panel['defaultActiveKey'], [])
header = named(docs, 'PageHeader', 'agent-create-page-header')['spec']['widgetData']
check('create: the header says one sentence about registration, in plain words', (len(header['subtitle']) < 200, bool(JARGON.search(header['subtitle']))), (True, False))
check('create: the header names the admin step', 'platform admin' in header['subtitle'], True)
form = named(docs, 'Form', 'agent-create')['spec']['widgetData']
check('create: name, description and system message carry an example',
      sorted(f['name'] for f in form.get('fieldInputs', []) if f.get('placeholder')), ['__agent_name__', 'description', 'systemMessage'])
check('create: the success toast is plain', bool(JARGON.search(form['actions']['rest'][0]['successMessage'])), False)
card = named(docs, 'Card', 'agent-create-form-card')['spec']['widgetData']
check('create: the card header carries no extra (it squeezed the title to CONFIG... at 390px) and no widget but the form',
      ('extra' in card, [i['resourceRefId'] for i in card['items']]), (False, ['agent-create-form']))
check('create: the hint is the Form notice, muted text, not about the CRD',
      (form.get('noticeVariant'), 'CRD' in form.get('notice', 'CRD')), ('text', False))

formdef = named(docs, 'RESTAction', 'agent-formdef')['spec']['filter']
crd = lambda runtime: {'spec': {'versions': [{'name': 'v1alpha2', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'properties': {
    'declarative': {'properties': {'runtime': runtime}}}}}}}}]}}
for label, runtime in (('a CRD node with no default', {'type': 'string', 'enum': ['python', 'go']}),
                       ('a CRD node with its own default', {'type': 'string', 'enum': ['python', 'go'], 'default': 'go'})):
    out = jq(formdef, {'crd': crd(runtime), 'namespaces': [NS], 'models': MODELS, 'servers': {'items': []}, 'agents': {'items': []}})
    props = json.loads(out['schemaString'])['properties']
    check(f'create: Runtime opens on a value, {label}', props['runtime'].get('default'), runtime.get('default', 'python'))

# --- /agents: one sentence, no tile restated, no header exception ---------------------------------
lst = named(docs, 'RESTAction', 'agents-list')['spec']['filter']
hdr = named(docs, 'PageHeader', 'agents-page-header')
orch = agent('autopilot', READY, tools=[{'type': 'Agent', 'agent': {'name': 'k8s-agent'}}])
gateway = {'routes': {'items': [route('autopilot.krateo-system')]}, 'policies': {'items': [policy('autopilot.krateo-system')]}}
out = jq(lst, {'agents': {'items': [orch, agent('k8s-agent', READY)]}, 'models': MODELS, 'servers': {'items': []}, **gateway})
check('list: k8s-agent is unregistered (the fixture bites)', out['unregisteredCount'], 1)
check('list: the subtitle is one sentence', out['subtitle'].count('.'), 1)
check('list: the subtitle carries no count and no agent name', bool(re.search(r'\d|k8s-agent|autopilot|registered', out['subtitle'])), False)
check('list: the static header subtitle is that sentence too', hdr['spec']['widgetData']['subtitle'], out['subtitle'])
check('list: the static subtitle is keyed', hdr['spec']['widgetData'].get('subtitleKey'), 'app.agents.header.subtitle')
out = jq(lst, {'agentsError': [{'code': 500, 'message': 'etcdserver: request timed out'}], 'models': MODELS, 'servers': {'items': []}, **gateway})
check('list: a failed read leaves the subtitle alone and is the Alert\'s', (out['subtitle'].startswith('Some of this page'), out['readsFailedText'].startswith('Agents')), (False, True))
check('list: the failed-read Alert is drawn by the page only when a read failed', (jq(named(docs, 'Flex', 'page-agents')['spec']['widgetDataTemplate'][0]['expression'].strip()[2:-1], out)[1:2], jq(named(docs, 'Flex', 'page-agents')['spec']['widgetDataTemplate'][0]['expression'].strip()[2:-1], {'failedCount': 0})), ([{'resourceRefId': 'agents-read-failed'}], [{'resourceRefId': 'agents-page-header'}, {'resourceRefId': 'agents-main'}]))

# --- /agents/{ns}/{name}: said once, plainly -------------------------------------------------------
det = named(docs, 'RESTAction', 'agent-detail')['spec']['filter']
base = {'name': 'k8s-agent', 'namespace': NS, 'agent': agent('k8s-agent', READY), 'models': MODELS, 'servers': {'items': []},
        'peers': {'items': [orch]}, 'deployments': []}
ident = named(docs, 'Descriptions', 'descriptions-agent-detail-identity')
rows = lambda o: [r['label'] for r in jq(template(ident, 'items'), o)]
cases = {
    'no route, no Allow': {'routes': {'items': [route('autopilot.krateo-system')]}, 'policies': {'items': [policy('autopilot.krateo-system')]}},
    'route, no Allow': {'routes': {'items': [route('k8s-agent.krateo-system')]}, 'policies': {'items': [policy('autopilot.krateo-system')]}},
    'Allow, no route': {'routes': {'items': [route('autopilot.krateo-system')]}, 'policies': {'items': [policy('k8s-agent.krateo-system')]}},
}
for label, gw in cases.items():
    out = jq(det, dict(base, **gw))
    reg = out['registration']
    check(f'detail ({label}): registration is proven broken', reg['broken'], True)
    check(f'detail ({label}): the alert body is plain words', bool(JARGON.search(reg['detail'])), False)
    check(f'detail ({label}): the alert body says who acts', 'platform admin' in reg['detail'], True)
    check(f'detail ({label}): the technical panel keeps the header', 'x-kagent-host' in reg.get('technical', '') and 'k8s-agent.krateo-system' in reg.get('technical', ''), True)
    check(f'detail ({label}): Identity drops "Reachable at" while the alert says it', 'Reachable at' in rows(out), False)
good = {'routes': {'items': [route('k8s-agent.krateo-system')]}, 'policies': {'items': [policy('k8s-agent.krateo-system')]}}
out = jq(det, dict(base, **good))
check('detail (registered): no alert', out['registration']['broken'], False)
check('detail (registered): Identity keeps "Reachable at"', 'Reachable at' in rows(out), True)
card = named(docs, 'Card', 'card-agent-detail-registration')['spec']['widgetData']
check('detail: the journey is followed by the collapsed technical panel', [i['resourceRefId'] for i in card['items']],
      ['agent-detail-journey', 'agent-detail-registration-technical'])
check('detail: the red registration alert is gone', has(docs, 'Alert', 'agent-detail-registration'), False)

# --- The registration journey (AGT-1): Created / Registered at the gateway / Reachable --------------------------
journey = named(docs, 'Steps', 'agent-detail-journey')
steps = lambda o: jq(template(journey, 'items'), o)
cur = lambda o: jq(template(journey, 'current'), o)
for label, gw, want_reg, want_status in (
        ('no route, no Allow', cases['no route, no Allow'], 'waiting', 'process'),
        ('route, no Allow', cases['route, no Allow'], 'partial', 'error'),
        ('Allow, no route', cases['Allow, no route'], 'partial', 'error')):
    out = jq(det, dict(base, **gw))
    check(f'journey ({label}): registered is {want_reg}', out['journey']['registered'], want_reg)
    check(f'journey ({label}): awaiting only when the gateway holds nothing', out['journey']['awaiting'], want_reg == 'waiting')
    items = steps(out)
    check(f'journey ({label}): three steps, in order', [i['title'] for i in items], ['Created', 'Registered at the gateway', 'Reachable'])
    check(f'journey ({label}): Created is done, the middle step is {want_status}, Reachable waits', [i['status'] for i in items], ['finish', want_status, 'wait'])
    check(f'journey ({label}): the wait is neither red nor a header pill in a warning colour', (out['statusLabel'], out['statusColor']) == ('Awaiting registration', 'gray') if want_reg == 'waiting' else out['statusColor'] != 'gray', True)
    check(f'journey ({label}): the request names the agent, its host and who acts', all(w in out['journey']['request'] for w in ('"k8s-agent"', 'x-kagent-host: k8s-agent.krateo-system', 'agent-card', 'extraSubAgents')), True)
# The Copy request button: a clipboard copy of the server-built request, listed only while the agent waits.
copy_btn = named(docs, 'Button', 'agent-detail-copy-request')['spec']
reg_card = named(docs, 'Card', 'card-agent-detail-registration')['spec']
card_items = lambda o: [i['resourceRefId'] for i in jq(template({'spec': reg_card}, 'items'), o)]
w_out = jq(det, dict(base, **cases['no route, no Allow']))
check('copy request: a copy action fired by the button, nothing navigated or sent',
      (copy_btn['widgetData']['clickActionId'], [a['type'] for a in copy_btn['widgetData']['actions']['copy']], 'rest' in copy_btn['widgetData']['actions']), ('copy', ['copy'], False))
check('copy request: the text is the journey request, not retyped in the widget',
      (jq(template({'spec': copy_btn}, 'actions.copy[0].text'), w_out), jq(template({'spec': copy_btn}, 'actions.copy[0].text'), w_out) == w_out['journey']['request']), (w_out['journey']['request'], True))
check('copy request: shown under the journey while waiting', card_items(w_out), ['agent-detail-journey', 'agent-detail-copy-request', 'agent-detail-registration-technical'])
check('copy request: not shown for a half-done registration (a fault, not a wait)',
      card_items(jq(det, dict(base, **cases['route, no Allow']))), ['agent-detail-journey', 'agent-detail-registration-technical'])
out = jq(det, dict(base, **good))
check('journey (registered): both gateway steps are done', (out['journey']['registered'], out['journey']['reachable']), ('done', 'done'))
check('journey (registered): the header says Ready, not Awaiting registration', out['statusLabel'], 'Ready')
form = named(docs, 'Form', 'agent-create')['spec']['widgetData']['actions']['rest'][0]
check('create: success lands on the new agent page, not the inventory',
      jq(form['onSuccessNavigateTo'][2:-1], {'json': {'metadata': {'namespace': 'krateo-agents', 'name': 'my-agent'}}}), '/agents/krateo-agents/my-agent')
check('detail: the technical panel starts closed', named(docs, 'Collapse', 'agent-detail-registration-technical')['spec']['widgetData']['defaultActiveKey'], [])

# --- Topology: informational, a name, no jargon -------------------------------------------------------
topo = named(docs, 'RESTAction', 'agents-topology')['spec']['filter']
out = jq(topo, {})
check('topology, no gateway: not the error colour', out['subtitleType'], 'secondary')
check('topology, no gateway: no header name in the copy', bool(JARGON.search(out['subtitle'])), False)
check('topology, no gateway: the copy says it is the reader\'s view', out['subtitle'].startswith('No agent gateway is visible to you'), True)
title = named(docs, 'Paragraph', 'agents-topology-title')['spec']['widgetData']
check('topology: the heading is a name, not a claim', (title['text'], 'every' in title['text'].lower()), ('Gateway topology', False))
check('topology, no gateway: the page note is a catalog key', [(n['textKey'], 'text' in n) for n in out['notes']], [('app.agents.topology-note.no-gateway', True)])
out = jq(topo, {'agentsError': [{'code': 500, 'message': 'boom'}]})
check('topology, a failed read stays an error', out['subtitleType'], 'danger')

# --- Usage tables: a missing Spend / Share is a typed number with no value, not the string "—" -----------
# The Table right-aligns a column whose cells are typed numbers (frontend >= 1.8.206) and draws its own empty
# mark; the em dash as a STRING made the column text and left-aligned it (audit finding 48).
for table, key in (('agents-cost-agents', 'agents'), ('agents-cost-groups', 'groups'), ('agents-cost-users', 'users')):
    widget = named(docs, 'Table', table)
    rows = jq(template(widget, 'dataSource'), {key: [{'name': 'a', 'spend': '12.50', 'share': '40.0'}, {'name': 'b', 'spend': '—', 'share': '—'}]})
    cell = lambda row, k: [c for c in row if c['valueKey'] == k][0]
    # The figures are decimal cells (digits, written with the viewer's decimal mark); an unpriced one is an empty decimal cell.
    check(f'{table}: a priced row keeps its digits', (cell(rows[0], 'spend').get('decimalValue'), cell(rows[0], 'share').get('decimalValue')), ('12.50', '40.0'))
    check(f'{table}: an unpriced row is a decimal cell with no value', [(cell(rows[1], k)['type'], 'stringValue' in cell(rows[1], k), 'decimalValue' in cell(rows[1], k), 'numberValue' in cell(rows[1], k)) for k in ('spend', 'share')],
          [('decimal', False, False, False)] * 2)

if failures:
    print('FAIL: ' + str(len(failures)) + ' failure(s)')
    for f in failures:
        print('  ' + f)
    sys.exit(1)
print('ok: agent pages audit copy (0 failure(s))')
