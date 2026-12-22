#!/usr/bin/env python3
"""The Agents pages on a platform that does not serve the assistant (kagent.dev) or its gateway (Gateway API routes, agentgateway.dev policies).

A kind that is not served is told apart from an empty list, a refusal and a failed read by one rule (portal.agentsStateDefs): EVERY entry of the
step's errorKey is a 404. This renders helm/portal-agents and runs the chart's OWN jq (JQ=<gojq> for snowplow's engine) over six states: nothing
installed, only the gateway, only the assistant, installed and empty, refused (403), a failed read (500). It checks

  * the part the state names (assistant | gateway | both | none), in the inventory's RESTAction and in agents-assistant-state;
  * that an unserved kind is NOT a failed read (no "some reads failed" alert), and that a refusal or a failed read is NOT "not installed";
  * each page's own choice (inventory, create, detail, policies, policy create): the one sentence in place of lists, tabs and forms;
  * "New agent" greyed out with its reason exactly when the assistant is missing;
  * the forms' own RESTActions answer without an error when their CRD is not there (the forms resolve);
  * and that EVERY widgetDataTemplate / resourcesRefsTemplate expression of every widget that reads one of these RESTActions resolves in every state,
    also a state the page does not place the widget in: snowplow resolves them all in its warm-up, and an expression that needs a value the state
    does not have is an error in its log each time.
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
CHART = os.path.join(REPO, 'helm', 'portal-agents')
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'
NF = [{'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'the server could not find the requested resource'}]
DENIED = [{'kind': 'Status', 'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}]
BROKEN = [{'kind': 'Status', 'code': 500, 'reason': 'InternalError', 'message': 'boom'}]
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'APP_VERSION', 'SOURCE_REF'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'a', copy, '--namespace', NS], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


DOCS = render(CHART)
BY = {(d['kind'], d['metadata']['name']): d for d in DOCS}


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            return {'__error': proc.stderr.strip()[:300]}
        return json.loads(proc.stdout) if proc.stdout.strip() else {'__error': 'the program produced no output'}
    finally:
        os.unlink(path)


def program(expression):
    e = expression.strip()
    return e[2:-1].strip() if e.startswith('${') and e.endswith('}') else e


def ra(name):
    return BY[('RESTAction', name)]['spec']['filter']


def widget(kind, name):
    return BY[(kind, name)]['spec']


def tmpl(kind, name, path):
    for e in widget(kind, name).get('widgetDataTemplate') or []:
        if e['forPath'] == path:
            return program(e['expression'])
    raise AssertionError(f'{kind}/{name} has no {path} template')


OK_AGENTS = {'items': [{'metadata': {'name': 'a', 'namespace': NS, 'labels': {}}, 'spec': {'description': 'd', 'type': 'Declarative', 'declarative': {'modelConfig': 'm', 'tools': []}},
                        'status': {'conditions': [{'type': 'Ready', 'status': 'True'}, {'type': 'Accepted', 'status': 'True'}]}}]}
MODELS = {'items': [{'metadata': {'name': 'm', 'namespace': NS}, 'spec': {'provider': 'X', 'model': 'y'}}]}
GW = {'routes': {'items': []}, 'policies': {'items': []}}


def list_input(agents=None, models=None, servers=None, **err):
    d = {'agents': agents if agents is not None else OK_AGENTS, 'models': models if models is not None else MODELS, 'servers': servers if servers is not None else {'items': []}, **GW}
    d.update(err)
    return d


STATES = {
    'nothing installed': dict(agentsError=NF, modelsError=NF, serversError=NF, routesError=NF, policiesError=NF),
    'only the gateway': dict(agentsError=NF, modelsError=NF, serversError=NF),
    'only the assistant': dict(routesError=NF, policiesError=NF),
    'installed, no agents': dict(agents={'items': []}),
    'refused (403)': dict(agentsError=DENIED, modelsError=DENIED, serversError=DENIED),
    'a failed read (500)': dict(agentsError=BROKEN),
}
WANT = {'nothing installed': ('both', True, True), 'only the gateway': ('assistant', True, False), 'only the assistant': ('gateway', False, True),
        'installed, no agents': ('', False, False), 'refused (403)': ('', False, False), 'a failed read (500)': ('', False, False)}


def inputs(label):
    st = dict(STATES[label])
    base = list_input(agents=st.pop('agents', None))
    base.update(st)
    return base


# --- the inventory's RESTAction and the small state RESTAction agree, state by state -------------------------------------------------
LIST, STATE = ra('agents-list'), ra('agents-assistant-state')
LISTS = {}
for label in STATES:
    want, a, g = WANT[label]
    out = jq(LIST, inputs(label))
    LISTS[label] = out
    st = jq(STATE, {k: v for k, v in inputs(label).items() if k in ('agentsError', 'routesError', 'policiesError')})
    check(f'{label}: inventory names the part', (out.get('missing'), out.get('assistantMissing'), out.get('gatewayMissing')), (want, a, g))
    check(f'{label}: state RESTAction names the same', (st.get('missing'), st.get('assistantMissing'), st.get('gatewayMissing')), (want, a, g))
# An unserved kind is not a failed read; a refusal and a failure are.
check('nothing installed: no "reads failed" alert', LISTS['nothing installed'].get('failedCount'), 0)
check('only the gateway: no "reads failed" alert', LISTS['only the gateway'].get('failedCount'), 0)
check('refused: still a failed read', (LISTS['refused (403)'].get('failedCount') or 0) > 0, True)
check('a failed read: still a failed read', (LISTS['a failed read (500)'].get('failedCount') or 0) > 0, True)
check('a mix of a 404 and a 500 is NOT "not installed"', jq(STATE, {'agentsError': NF + BROKEN}).get('missing'), '')

# --- each page's choice ---------------------------------------------------------------------------------------------------------------
def items(kind, name, data):
    got = jq(tmpl(kind, name, 'items'), data)
    return [x['resourceRefId'] for x in got] if isinstance(got, list) else got


for label in STATES:
    want, a, g = WANT[label]
    out = LISTS[label]
    st = jq(STATE, {k: v for k, v in inputs(label).items() if k in ('agentsError', 'routesError', 'policiesError')})
    ids = items('Flex', 'page-agents', out)
    check(f'/agents, {label}', ids, ['agents-page-header', 'agents-not-installed'] if a else
          ['agents-page-header'] + (['agents-read-failed'] if (out.get('failedCount') or 0) > 0 else []) + ['agents-main'])
    check(f'/agents/new, {label}', items('Flex', 'page-agent-create', st),
          ['agent-create-page-header', 'agents-not-installed-create'] if a else ['agent-create-page-header', 'agent-create-form-card', 'agent-create-registration'])
    check(f'/agents/policies, {label}', items('Flex', 'page-agents-policies', st),
          ['agents-policies-page-header', 'agents-not-installed-policies'] if g else ['agents-policies-page-header', 'agents-policies-groups'])
    check(f'/agents/policies/new, {label}', items('Flex', 'page-agents-policy-create', st),
          ['agents-policy-create-page-header', 'agents-not-installed-policies'] if g else ['agents-policy-create-page-header', 'agents-policy-ownership-card', 'agents-policy-create-form-card'])
    # New agent: greyed out with its reason exactly when the assistant is missing
    check(f'New agent disabled, {label}', jq(tmpl('Button', 'agents-new', 'disabled'), st), a)
    check(f'New agent reason key, {label}', jq(tmpl('Button', 'agents-new', 'disabledReasonKey'), st), 'app.agents.not-installed.new-agent-reason' if a else '')
    # the sentence names the part that is missing
    key = jq(tmpl('Alert', 'agents-not-installed', 'titleKey'), st)
    body = jq(tmpl('Alert', 'agents-not-installed', 'descriptionKey'), st)
    check(f'sentence, {label}', (key, body), {'both': ('app.agents.not-installed.title-both', 'app.agents.not-installed.body-both'),
                                              'assistant': ('app.agents.not-installed.title-assistant', 'app.agents.not-installed.body-assistant'),
                                              'gateway': ('app.agents.gateway-notice.title-absent', 'app.agents.not-installed.body-gateway')}.get(want, ('app.agents.not-installed.title-assistant', 'app.agents.not-installed.body-assistant')))

# The detail page, opened on an agent of a platform that does not serve the kind: the sentence, not "agent not found".
DETAIL = ra('agent-detail')
dd = {'name': 'a', 'namespace': NS, 'agentError': NF, 'modelsError': NF, 'serversError': NF, 'peersError': NF, 'routesError': NF, 'deploymentsError': NF}
out = jq(DETAIL, dd)
check('detail, nothing installed: the filter runs', '__error' in out, False)
check('detail, nothing installed: assistantMissing', out.get('assistantMissing'), True)
check('detail, nothing installed: the page', items('Flex', 'page-agent-detail', out), ['agent-detail-page-header', 'agents-not-installed-detail'])
out = jq(DETAIL, {**dd, 'agentError': DENIED})
check('detail, refused: not "not installed"', (out.get('assistantMissing'), items('Flex', 'page-agent-detail', out)), (False, ['agent-detail-page-header', 'agent-detail-empty']))

# --- the forms resolve: their CRD read no longer fails the action; the filter answers without an error ------------------------------------------
for name, crd in (('agent-formdef', 'agents.kagent.dev'), ('agents-policy-formdef', 'agentgatewaypolicies.agentgateway.dev')):
    api = BY[('RESTAction', name)]['spec']['api']
    step = next(s for s in api if s['name'] == 'crd')
    check(f'{name}: the {crd} read is a swallowed step with its own errorKey', (step.get('continueOnError'), step.get('errorKey')), (True, 'crdError'))
    out = jq(BY[('RESTAction', name)]['spec']['filter'], {'crdError': NF, 'modelsError': NF, 'serversError': NF, 'agentsError': NF, 'namespacesError': NF, 'gatewaysError': NF,
                                                         'routesError': NF, 'servicesError': NF, 'policiesError': NF})
    check(f'{name}: answers without an error when nothing is installed', ('__error' in out) if isinstance(out, dict) else False, False)
    check(f'{name}: and still gives a form', isinstance(out, dict) and 'schemaString' in out, True)

# --- EVERY widget that reads these RESTActions resolves in EVERY state -------------------------------------------------------------------------
READS = {'agents-list', 'agents-assistant-state'}
for suffix in ('create', 'detail', 'policies'):
    check(f'the {suffix} page has its own sentence widget, reading the same state', ((BY[('Alert', 'agents-not-installed-' + suffix)]['spec'].get('apiRef') or {}).get('name')), 'agents-assistant-state')
broken = []
for (kind, name), doc in sorted(BY.items()):
    spec = doc.get('spec') or {}
    ref = (spec.get('apiRef') or {}).get('name')
    if ref not in READS:
        continue
    for where, field in (('widgetDataTemplate', 'expression'), ('resourcesRefsTemplate', 'iterator')):
        for entry in spec.get(where) or []:
            for label in STATES:
                data = LISTS[label] if ref == 'agents-list' else jq(STATE, {k: v for k, v in inputs(label).items() if k in ('agentsError', 'routesError', 'policiesError')})
                got = jq(program(entry[field]), data)
                if isinstance(got, dict) and '__error' in got:
                    broken.append(f"{kind}/{name} {entry.get('forPath', 'iterator')} ({label}): {got['__error']}")
check('every widget of the pages resolves in every state', broken, [])

if failures:
    print('\n'.join('FAIL ' + f for f in failures))
    print(f'{len(failures)} check(s) failed')
    sys.exit(1)
print('ok: the Agents pages in six states (nothing installed, gateway only, assistant only, installed and empty, refused, failed); every widget resolves in each')
