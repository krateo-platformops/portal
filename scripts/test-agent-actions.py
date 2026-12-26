#!/usr/bin/env python3
"""The actions on the agent page (AGT-2): Edit, Duplicate and Delete, and the form modes behind them.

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
det = named(docs, 'RESTAction', 'agent-detail')['spec']['filter']

def declared(name, delegates=(), ns=NS):
    tools = [{'type': 'Agent', 'agent': {'name': d, 'kind': 'Agent', 'apiGroup': 'kagent.dev'}} for d in delegates]
    return agent(name, READY, tools)

orch = declared('autopilot', ['k8s-agent'])
base = {'name': 'k8s-agent', 'namespace': NS, 'agent': agent('k8s-agent', READY), 'models': MODELS, 'servers': {'items': []},
        'peers': {'items': [orch, agent('k8s-agent', READY)]}, 'deployments': [],
        'routes': {'items': [route('k8s-agent.krateo-system')]}, 'policies': {'items': [policy('k8s-agent.krateo-system')]}}
ans = lambda verb, allowed: [{'verb': verb, 'group': 'kagent.dev', 'resource': 'agents', 'namespace': NS, 'name': 'k8s-agent', 'allowed': allowed}]
yes, no_ = ans('patch', True), ans('patch', False)  # an `access` stage answers a list; the filter reads only `allowed`
allowed = dict(base, mayPatch=yes, mayDelete=yes, mayCreate=yes)
out = jq(det, allowed)
check('detail: with every grant, nothing is disabled', out['can'], {'edit': True, 'delete': True, 'duplicate': True, 'declarative': True})
check('detail: who delegates to this agent is named', out['delegatedBy'], [{'name': 'autopilot', 'namespace': NS}])
out = jq(det, dict(allowed, mayDelete=no_, mayPatch=no_, mayCreate=no_))
check('detail: a review that ran and said no disables the control', (out['can']['edit'], out['can']['delete'], out['can']['duplicate']), (False, False, False))
out = jq(det, base)
check('detail: a stage that gave no answer leaves the control enabled, the apiserver decides', (out['can']['edit'], out['can']['delete'], out['can']['duplicate']), (True, True, True))
out = jq(det, dict(allowed, mayPatch=[]))
check('detail: an empty answer (no iterator element) is not a denial', out['can']['edit'], True)
out = jq(det, dict(allowed, mayPatch=ans('patch', False)[0]))
check('detail: a single answer object reads the same as a list', out['can']['edit'], False)
# The three stages are bare access stages asking the control's own question (no verb, path, headers or payload; create has no name).
stages = {st['name']: st for st in named(docs, 'RESTAction', 'agent-detail')['spec']['api'] if st['name'] in ('mayPatch', 'mayDelete', 'mayCreate')}
check('detail: mayPatch, mayDelete and mayCreate are access stages', sorted(stages), ['mayCreate', 'mayDelete', 'mayPatch'])
for n, verb in (('mayPatch', 'patch'), ('mayDelete', 'delete'), ('mayCreate', 'create')):
    st = stages[n]
    check(f'detail: {n} asks {verb} on kagent.dev agents, as a bare access stage',
          (st['access']['verb'], st['access']['group'], st['access']['resource'], st['access']['namespace'], 'name' in st['access'], [k for k in ('verb', 'path', 'headers', 'payload') if k in st]),
          (verb, 'kagent.dev', 'agents', '${ .namespace }', verb != 'create', []))
byo = dict(allowed, agent={'apiVersion': 'kagent.dev/v1alpha2', 'kind': 'Agent', 'metadata': {'name': 'k8s-agent', 'namespace': NS}, 'spec': {'type': 'BYO', 'byo': {'deployment': {'image': 'x'}}}, 'status': {'conditions': READY}})
check('detail: a BYO agent cannot be edited here', jq(det, byo)['can']['declarative'], False)

# the buttons place what the RESTAction computed
edit = named(docs, 'Button', 'agent-detail-edit')
cans = lambda **k: {'can': dict({'edit': True, 'delete': True, 'duplicate': True, 'declarative': True}, **k)}
check('edit: enabled with the grant', jq(template(edit, 'disabled'), cans()), False)
check('edit: disabled when denied, with its reason key', (jq(template(edit, 'disabled'), cans(edit=False)), jq(template(edit, 'disabledReasonKey'), cans(edit=False))), (True, 'app.agents.action.edit-denied'))
check('edit: a BYO agent says why', jq(template(edit, 'disabledReasonKey'), cans(declarative=False)), 'app.agents.action.edit-byo')
check('edit: the reason is a plain sentence', bool(JARGON.search(edit['spec']['widgetData']['disabledReason'])), False)
dup = named(docs, 'Button', 'agent-detail-duplicate')
check('duplicate: opens the new-agent form for this agent', jq(template(dup, 'actions'), {'name': 'k8s-agent', 'namespace': NS})['navigate'][0]['path'], '/agents/new?copyOf=krateo-system%2Fk8s-agent')
check('duplicate: disabled without create', jq(template(dup, 'disabled'), cans(duplicate=False)), True)
dele = named(docs, 'Button', 'agent-detail-delete')
rest = dele['spec']['widgetData']['actions']['rest'][0]
check('delete: confirmed, it lands on the list, and no opt-in for the plain refusal (the frontend always does it)', (rest['requireConfirmation'], 'plainRefusal' in rest, rest['onSuccessNavigateTo']), (True, False, '/agents'))
conf = jq(template(dele, 'actions.rest[0].confirmation'), {'name': 'k8s-agent', 'delegatedBy': [{'name': 'autopilot', 'namespace': NS}]})
check('delete: the person types the agent name', conf['typeToConfirm'], {'value': 'k8s-agent'})
check('delete: the dialog names who delegates to the agent, with a link', conf['alert']['items'], [{'label': 'autopilot', 'href': '/agents/krateo-system/autopilot'}])
check('delete: the dialog says the gateway registration stays', 'registration' in conf['message'], True)
conf = jq(template(dele, 'actions.rest[0].confirmation'), {'name': 'k8s-agent', 'delegatedBy': []})
check('delete: nobody delegates, so there is no alert', 'alert' in conf, False)
check('delete: disabled without the delete grant', jq(template(dele, 'disabled'), cans(delete=False)), True)
check('delete: the DELETE targets the agent by its own name', [r for r in dele['spec']['resourcesRefsTemplate']][0]['template']['verb'], 'DELETE')
head = named(docs, 'Flex', 'agent-detail-actions')
check('header: the actions sit in one Flex the PageHeader mounts', [i['resourceRefId'] for i in named(docs, 'PageHeader', 'agent-detail-page-header')['spec']['widgetData']['items']], ['agent-detail-actions'])
check('header: the actions wrap, or a phone cuts the first button', head['spec']['widgetData'].get('wrap'), True)
check('header: actions only for an agent that resolved',
      ([i['resourceRefId'] for i in jq(template(head, 'items'), {'sections': {'found': True}})], [i['resourceRefId'] for i in jq(template(head, 'items'), {'sections': {'found': False}})]),
      (['agent-detail-ask-agentiko', 'agent-detail-duplicate', 'agent-detail-edit', 'agent-detail-more'], ['agent-detail-ask-agentiko']))
check('the menu holds Copy manifest, then Delete', [i['resourceRefId'] for i in named(docs, 'Dropdown', 'agent-detail-more')['spec']['widgetData']['items']], ['agent-detail-copy-manifest', 'agent-detail-delete'])
cm = named(docs, 'Button', 'agent-detail-copy-manifest')
check('Copy manifest copies the manifest the viewer shows, and is off when there is none',
      (jq(template(cm, 'actions.copy[0].text'), {'manifestJson': '{"kind":"Agent"}'}), jq(template(cm, 'disabled'), {'manifestJson': '{"kind":"Agent"}'}), jq(template(cm, 'disabled'), {'manifestJson': ''})),
      ('{"kind":"Agent"}', False, True))
check('the Manifest card carries the same button above the viewer', [i['resourceRefId'] for i in named(docs, 'Card', 'card-agent-detail-manifest')['spec']['widgetData']['items']], ['agent-detail-copy-manifest', 'agent-detail-manifest'])

# --- the form's three modes ------------------------------------------------------------------------------
fd = named(docs, 'RESTAction', 'agent-formdef')['spec']['filter']
crd = {'spec': {'versions': [{'name': 'v1alpha2', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'properties': {}}}}}}]}}
mc = {'items': [{'metadata': {'name': 'default-model-config', 'namespace': NS}, 'spec': {'model': 'm'}}]}
srv = {'items': [{'metadata': {'name': 'kubectl-mcp', 'namespace': NS}, 'status': {'discoveredTools': [{'name': 'get'}, {'name': 'list'}]}}]}
src = {'metadata': {'name': 'k8s-agent', 'namespace': NS}, 'spec': {'description': 'Reads objects.', 'declarative': {
    'modelConfig': 'default-model-config', 'runtime': 'python', 'systemMessage': 'Be careful.',
    'tools': [{'type': 'McpServer', 'mcpServer': {'name': 'kubectl-mcp', 'toolNames': ['get', 'list'], 'requireApproval': ['list']}},
              {'type': 'Agent', 'agent': {'name': 'helper', 'namespace': NS}}]}}}
fdbase = {'crd': crd, 'models': mc, 'servers': srv, 'agents': {'items': [src]}, 'namespaces': [NS], 'username': 'sam'}
names = lambda o: [p for p in json.loads(o['schemaString'])['properties']]
new = jq(fd, fdbase)
check('formdef (new): name and namespace are offered, nothing is prefilled', ('__agent_name__' in names(new), set(new['initialValues'])), (True, {'__owner'}))
ed = jq(fd, dict(fdbase, name='k8s-agent', namespace=NS, source=src))
check('formdef (edit): name and namespace are not offered', ('__agent_name__' in names(ed), '__agent_namespace__' in names(ed)), (False, False))
check('formdef (edit): the agent itself is not offered as its own delegate', 'k8s-agent' in json.loads(ed['schemaString'])['properties']['__delegates__']['items']['enum'], False)
check('formdef (edit): the values start as the agent\'s', {k: v for k, v in ed['initialValues'].items() if k != '__owner'},
      {'description': 'Reads objects.', '__model_config__': 'default-model-config', 'runtime': 'python', 'systemMessage': 'Be careful.',
       '__tools__': ['kubectl-mcp/get', 'kubectl-mcp/list'], '__approvals__': ['kubectl-mcp/list'], '__delegates__': ['helper']})
check('formdef (edit): the patch target is the agent', (ed['editName'], ed['editNamespace']), ('k8s-agent', NS))
check('formdef (edit): it keeps its own draft key', ed['initialValues']['__owner'].endswith('__agent-edit'), True)
dp = jq(fd, dict(fdbase, copyOf=NS + '/k8s-agent', source=src))
check('formdef (duplicate): a new agent named <name>-copy in the same namespace', (dp['initialValues']['__agent_name__'], dp['initialValues']['__agent_namespace__']), ('k8s-agent-copy', NS))
check('formdef (duplicate): the name is offered, so it can be changed', '__agent_name__' in names(dp), True)
check('formdef (duplicate): it does not share the new-agent draft key', dp['initialValues']['__owner'].endswith('__agent-duplicate'), True)
gone = jq(fd, dict(fdbase, copyOf=NS + '/k8s-agent', source={}))
check('formdef (duplicate of an agent the caller cannot read): opens blank', set(gone['initialValues']), {'__owner'})
# the source that could not be had is SAID, never a blank form that saves an empty agent as the copy
check('formdef (duplicate, no source answered or let through): sourceUnread, class missing', (gone['sourceUnread'], gone['sourceUnreadCause']), (True, 'missing'))
for lbl, err, cause in (('403', [{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}], 'denied'), ('404', [{'code': 404, 'reason': 'NotFound', 'message': 'not found'}], 'missing'),
                        ('500', [{'code': 500, 'reason': 'InternalError', 'message': 'boom'}], 'failed'), ('transport', ['dial tcp: connection refused'], 'failed')):
    o = jq(fd, dict(fdbase, copyOf=NS + '/k8s-agent', source={}, sourceError=err))
    check(f'formdef (duplicate, source read {lbl}): unread, class {cause}', (o['sourceUnread'], o['sourceUnreadCause']), (True, cause))
check('formdef (duplicate, source read): control, the source came: not unread, prefilled', (dp['sourceUnread'], dp['sourceUnreadCause']), (False, ''))
check('formdef (new agent): control, nothing was to be copied: not unread', (new['sourceUnread'], new['sourceUnreadCause']), (False, ''))
check('formdef (edit): control, not unread', (ed['sourceUnread'], ed['sourceUnreadCause']), (False, ''))
check('formdef (edit): control, the source was read: Save is on, no notice, the agent\'s own fields', (ed['submitDisabled'], ed['notices'], sorted(json.loads(ed['schemaString'])['properties']) != []), (False, [], True))
# EDIT whose source could not be had: the form refuses (a save would patch blanks over a working agent)
EDITKEYS = {'denied': 'app.agents.action.edit-source-denied', 'missing': 'app.agents.action.edit-source-missing', 'failed': 'app.agents.action.edit-source-failed'}
for lbl, extra, cause in (('403', dict(source={}, sourceError=[{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}]), 'denied'), ('500', dict(source={}, sourceError=[{'code': 500, 'reason': 'InternalError', 'message': 'boom'}]), 'failed'),
                          ('transport', dict(source={}, sourceError=['dial tcp: connection refused']), 'failed'), ('no answer at all', dict(), 'missing'), ('empty body', dict(source={}), 'missing')):
    o = jq(fd, dict(fdbase, name='k8s-agent', namespace=NS, **extra))
    check(f'formdef (edit, source {lbl}): the form refuses: no fields, Save off, the reason by key, nothing of the agent\'s values',
          (o['sourceUnread'], o['sourceUnreadCause'], o['submitDisabled'], json.loads(o['schemaString'])['properties'], set(o['initialValues']), [n['titleKey'] for n in o['notices']], [n['type'] for n in o['notices']]),
          (True, cause, True, {}, {'__owner'}, [EDITKEYS[cause]], ['warning']))
    check(f'formdef (edit, source {lbl}): it still names what it would patch (so a stale click cannot hit another agent)', (o['editName'], o['editNamespace']), ('k8s-agent', NS))
fe = named(docs, 'Form', 'agent-edit')
check('the edit form takes Save-off and the notices from the formdef', (jq(template(fe, 'submitDisabled'), {'submitDisabled': True}), jq(template(fe, 'submitDisabled'), {}), jq(template(fe, 'notices'), {})), (True, False, []))
cardw = named(docs, 'Card', 'agent-create-form-card')
check('the create card shows the alert in place of the form when the source is unread, the form otherwise',
      (jq(template(cardw, 'items'), {'sourceUnread': True}), jq(template(cardw, 'items'), {'sourceUnread': False}), jq(template(cardw, 'items'), {})), ([{'resourceRefId': 'agent-source-unread'}], [{'resourceRefId': 'agent-create-form'}], [{'resourceRefId': 'agent-create-form'}]))
alw = named(docs, 'Alert', 'agent-source-unread')
check('the alert names its key by class', [jq(template(alw, 'descriptionKey'), {'sourceUnreadCause': c}) for c in ('denied', 'missing', 'failed')],
      ['app.agents.create.source-unread-denied', 'app.agents.create.source-unread-missing', 'app.agents.create.source-unread-failed'])
step = [s for s in named(docs, 'RESTAction', 'agent-formdef')['spec']['api'] if s['name'] == 'source'][0]
it = jq(step['dependsOn']['iterator'], {})
check('formdef: a plain /agents/new makes no call for the source', it, [])
check('formdef: copyOf is read as <namespace>/<name>', jq(step['dependsOn']['iterator'], {'copyOf': 'a/b'}), [{'namespace': 'a', 'name': 'b'}])
check('formdef: a malformed copyOf makes no call', jq(step['dependsOn']['iterator'], {'copyOf': '../../x'}), [])

# the field words are catalog keys (the Form resolves titleKey / descriptionKey beside the literal), the description only in its normal state
props = lambda o: json.loads(o['schemaString'])['properties']
pn = props(new)
check('formdef: every field carries a title key', sorted(k for k, v in pn.items() if not v.get('titleKey', '').startswith('app.agents.field.')), [])
check('formdef: in its normal state every description (all but Runtime) is a key', sorted(k for k, v in pn.items() if not v.get('descriptionKey', '').startswith('app.agents.field.')), ['runtime'])
check('formdef: the model description carries the available models, the tools one the count',
      (pn['__model_config__']['descriptionParams'], pn['__tools__']['descriptionParams']), ({'models': 'default-model-config → m'}, {'count': 2}))
failed = props(jq(fd, dict(fdbase, serversError=[{'code': 500, 'message': 'boom'}])))
check('formdef: a failed read keeps its own sentence (no key) for the tools description, and says so', ('descriptionKey' in failed['__tools__'], 'READ FAILED' in failed['__tools__']['description']), (False, True))

# the edit form patches; its payload never drops the tools list (a merge patch clears a list only by replacing it)
form = named(docs, 'Form', 'agent-edit')['spec']['widgetData']['actions']['rest'][0]
payload = jq(form['payloadToOverride'][0]['value'][2:-1], {'json': {'description': 'd', '__model_config__': 'm', 'runtime': 'python', 'systemMessage': 's', '__tools__': [], '__approvals__': [], '__delegates__': []}})
check('edit form: an emptied tools list is sent as an empty list', payload['declarative']['tools'], [])
check('edit form: the payload carries only what the form edits', sorted(payload), ['declarative', 'description'])
check('edit form: it is a merge patch', 'application/merge-patch+json' in form['headers'][0], True)
create = named(docs, 'Form', 'agent-create')
check('create form: ?copyOf partitions its cache', create['spec']['keyExtras'], ['name', 'namespace', 'copyOf'])

if failures:
    print('FAIL: ' + str(len(failures)) + ' failure(s)')
    for f in failures:
        print('  ' + f)
    sys.exit(1)
print('ok: agent page actions (0 failure(s))')
