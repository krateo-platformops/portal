#!/usr/bin/env python3
"""An agents kind the platform does not serve is information, not a failure (portal-agents).

On a platform without the agent runtime every kagent.dev list answers 404. A 404 on a LIST is positive evidence the KIND is
not served (portal.readFailureDefs notServed: every entry of the errorKey is a 404), and that is a fact about the platform,
not a fault. This renders helm/portal-agents and runs its OWN jq and widget templates, per state:

  all404      every read answers 404 (agents not installed)      -> the page says so as info, once, instead of the tabs;
                                                                    no failed-read alert, no figure; New agent disabled with the
                                                                    reason; /agents/new and the agent's own page say the same.
  mixed       one 404 among a 403 (or among a 5xx)               -> a FAILED read, never "not installed"
  denied      403 only                                           -> a failed read
  fivexx      5xx only                                           -> a failed read
  present     the kind is served and there are no agents         -> the ordinary empty page, nothing says "not installed"

and for the policy kind (Add policy disabled, /agents/policies/new) the same split. Controls: each check runs against a
mutant of the chart (the 404 test widened to any error, the flag dropped, a widget template ignoring it) and must fail there.
JQ=<gojq> runs the same on the engine snowplow uses.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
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


def render():
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, dst], check=True)
        meta = os.path.join(dst, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'APP_VERSION', 'SOURCE_REF'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'a', dst, '--namespace', NS], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{kind}/{name} is not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:300]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def tmpl(docs, kind, name, for_path, data):
    """The value widget `name` computes for `for_path` from `data`: its widgetDataTemplate expression, run as snowplow runs it."""
    spec = named(docs, kind, name)['spec']
    for t in spec.get('widgetDataTemplate') or []:
        if t['forPath'] == for_path:
            expr = t['expression'].strip()
            assert expr.startswith('${') and expr.endswith('}'), expr
            return jq(expr[2:-1], data)
    raise AssertionError(f'{kind}/{name} has no template for {for_path}')


def tmpl_or(docs, kind, name, for_path, data):
    """tmpl, but a widget with no such template is a failed check, not a crash."""
    try:
        return tmpl(docs, kind, name, for_path, data)
    except AssertionError as exc:
        return f'<{str(exc)[:60]}>'


def status(code, reason):
    return {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'code': code, 'reason': reason, 'message': 'x'}


E404 = status(404, 'NotFound')
E403 = status(403, 'Forbidden')
E503 = status(503, 'ServiceUnavailable')
E500 = status(500, 'InternalError')
EMPTY = {'items': []}


def reads(agents, models=None, servers=None, routes=None, policies=None):
    """The data the agents-list filter gets: each read is an error list (-> <key>Error) or a list."""
    out = {}
    for key, val in (('agents', agents), ('models', models if models is not None else agents), ('servers', servers if servers is not None else agents),
                     ('routes', routes if routes is not None else agents), ('policies', policies if policies is not None else agents)):
        if isinstance(val, list):
            out[key + 'Error'] = val
        else:
            out[key] = val
    return out


STATES = {
    'all404': reads([E404]),
    'mixed 404+403': reads([E404, E403]),
    'mixed 404+503': reads([E404, E503]),
    'denied': reads([E403]),
    'fivexx': reads([E500]),
    'present, no agents': reads(EMPTY),
}
ABSENT = {'all404': True}


NFORM = [0]


def checks(docs):
    f = []

    def check(label, got, want):
        if got != want:
            f.append(f'{label}: {got!r} != {want!r}')

    lst = named(docs, 'RESTAction', 'agents-list')['spec']['filter']
    for state, data in STATES.items():
        out = jq(lst, data)
        absent = ABSENT.get(state, False)
        check(f'[{state}] agents-list kindAbsent', out.get('kindAbsent'), absent)
        if absent:
            check(f'[{state}] no read is reported failed', (out.get('failedCount'), out.get('readsFailedText')), (0, ''))
            check(f'[{state}] no empty-state says "could not be read"', 'could not be read' in out.get('emptyText', ''), False)
        elif state != 'present, no agents':
            check(f'[{state}] a failed read stays failed', out.get('failedCount', 0) > 0, True)
            check(f'[{state}] the list says it could not be read', 'could not be read' in out.get('emptyText', ''), True)
        # The page: what the Flex draws.
        items = [i['resourceRefId'] for i in tmpl(docs, 'Flex', 'page-agents', 'items', out)]
        if absent:
            check(f'[{state}] page items', items, ['agents-page-header', 'agents-kind-absent'])
        else:
            check(f'[{state}] page keeps its tabs', 'agents-main' in items and 'agents-kind-absent' not in items, True)
            check(f'[{state}] page read-failed alert', 'agents-read-failed' in items, state not in ('present, no agents',))
        # The header's New agent button: drawn disabled, never hidden.
        check(f'[{state}] New agent disabled', tmpl(docs, 'Button', 'agents-new', 'disabled', out), absent)
        w = named(docs, 'Button', 'agents-new')['spec']['widgetData']
        check(f'[{state}] New agent carries its reason', bool(w.get('disabledReason')), True)

    # The create pages open directly: they ask which kinds are served.
    kinds = named(docs, 'RESTAction', 'agents-kinds')['spec']['filter']
    for state, agents_err, pol_err, a_absent, p_absent in (
            ('both kinds 404', [E404], [E404], True, True),
            ('agents 404 + 403', [E404, E403], [E403], False, False),
            ('5xx', [E500], [E503], False, False),
            ('served', None, None, False, False),
            ('only policies 404', None, [E404], False, True)):
        data = {}
        if agents_err: data['agentsError'] = agents_err
        else: data['agents'] = EMPTY
        if pol_err: data['policiesError'] = pol_err
        else: data['policies'] = EMPTY
        out = jq(kinds, data)
        check(f'[kinds {state}] agentKindAbsent', out.get('agentKindAbsent'), a_absent)
        check(f'[kinds {state}] policyKindAbsent', out.get('policyKindAbsent'), p_absent)
        items = [i['resourceRefId'] for i in tmpl(docs, 'Flex', 'page-agent-create', 'items', out)]
        check(f'[kinds {state}] /agents/new', items, ['agent-create-page-header', 'agents-kind-absent'] if a_absent
              else ['agent-create-page-header', 'agent-create-form-card', 'agent-create-registration'])
        items = [i['resourceRefId'] for i in tmpl(docs, 'Flex', 'page-agents-policy-create', 'items', out)]
        check(f'[kinds {state}] /agents/policies/new', items, ['agents-policy-create-page-header', 'agents-policy-kind-absent'] if p_absent
              else ['agents-policy-create-page-header', 'agents-policy-ownership-card', 'agents-policy-create-form-card'])

    # The kind is there (or not known to be absent) but the form's definition cannot be read: ONE alert in place of the locked form (and of the
    # ownership card / registration panel). A 404 on the CRD is "absent", never "unread".
    for state, a_crd, p_crd, a_unread, p_unread in (
            ('crd 403 / 403', [E403], [E403], True, True),
            ('crd 5xx / 5xx', [E500], [E503], True, True),
            ('crd 404+403 mix', [E404, E403], [E404, E403], True, True),
            ('crd 404 / 404', [E404], [E404], False, False),
            ('crd read', None, None, False, False),
            ('only the policy crd refused', None, [E403], False, True),
            ('only the agent crd refused', [E403], None, True, False)):
        data = {'agents': EMPTY, 'policies': EMPTY}
        if a_crd: data['agentCrdError'] = a_crd
        else: data['agentCrd'] = 'agents.kagent.dev'
        if p_crd: data['policyCrdError'] = p_crd
        else: data['policyCrd'] = 'agentgatewaypolicies.agentgateway.dev'
        out = jq(kinds, data)
        check(f'[form {state}] agentFormUnread', out.get('agentFormUnread'), a_unread)
        check(f'[form {state}] policyFormUnread', out.get('policyFormUnread'), p_unread)
        items = [i['resourceRefId'] for i in tmpl(docs, 'Flex', 'page-agent-create', 'items', out)]
        check(f'[form {state}] /agents/new', items, ['agent-create-page-header', 'agent-form-unread'] if a_unread
              else ['agent-create-page-header', 'agent-create-form-card', 'agent-create-registration'])
        items = [i['resourceRefId'] for i in tmpl(docs, 'Flex', 'page-agents-policy-create', 'items', out)]
        check(f'[form {state}] /agents/policies/new', items, ['agents-policy-create-page-header', 'agents-policy-form-unread'] if p_unread
              else ['agents-policy-create-page-header', 'agents-policy-ownership-card', 'agents-policy-create-form-card'])
        NFORM[0] += 1
    # Every id a page swaps in is declared on the page and its widget exists, carries a catalog key for title and text, and says where to go.
    for flex, wid in (('page-agent-create', 'agent-form-unread'), ('page-agents-policy-create', 'agents-policy-form-unread')):
        refs = {r['id']: r for r in named(docs, 'Flex', flex)['spec']['resourcesRefs']['items']}
        check(f'{flex} declares {wid}', (refs.get(wid) or {}).get('name'), wid)
        try:
            w = named(docs, 'Alert', wid)['spec']['widgetData']
        except AssertionError:
            check(f'{wid} exists', False, True)
            continue
        check(f'{wid} is a warning', w.get('type'), 'warning')
        check(f'{wid} has both keys', bool(w.get('titleKey')) and bool(w.get('descriptionKey')), True)
        check(f'{wid} says where to go', 'go back to' in (w.get('description') or ''), True)
    # Absent wins over unread on the page that already says "not installed".
    out = jq(kinds, {'agentsError': [E404], 'policiesError': [E404], 'agentCrdError': [E404], 'policyCrdError': [E404]})
    check('[kinds both 404] /agents/new says not installed', [i['resourceRefId'] for i in tmpl(docs, 'Flex', 'page-agent-create', 'items', out)], ['agent-create-page-header', 'agents-kind-absent'])

    # Add policy: disabled while the policy kind is not served (agents-policies).
    pol = named(docs, 'RESTAction', 'agents-policies')['spec']['filter']
    for state, data, want in (('policy kind 404', {'policiesError': [E404], 'routesError': [E404]}, True),
                              ('policy 403', {'policiesError': [E403], 'routes': EMPTY}, False),
                              ('policy served, none', {'policies': EMPTY, 'routes': EMPTY}, False)):
        out = jq(pol, data)
        for b in ('agents-policy-new', 'agents-policy-new-header'):
            check(f'[{state}] {b} disabled', tmpl(docs, 'Button', b, 'disabled', out), want)
            check(f'[{b}] carries its reason', bool(named(docs, 'Button', b)['spec']['widgetData'].get('disabledReason')), True)

    # The agent's own page. peersError is the Agent LIST: a GET by name answers 404 for a missing object too.
    det = named(docs, 'RESTAction', 'agent-detail')['spec']['filter']
    base = {'name': 'a', 'namespace': NS, 'modelsError': [E404], 'serversError': [E404], 'routesError': [E404], 'agentError': [E404]}
    for state, peers, want in (('detail all404', [E404], True), ('detail 404+403', [E404, E403], False), ('detail 5xx', [E500], False)):
        data = dict(base, peersError=peers)
        out = jq(det, data)
        check(f'[{state}] kindAbsent', out.get('kindAbsent'), want)
        items = [i['resourceRefId'] for i in tmpl(docs, 'Flex', 'page-agent-detail', 'items', out)]
        check(f'[{state}] items', items, ['agent-detail-page-header', 'agents-kind-absent'] if want else ['agent-detail-page-header', 'agent-detail-empty'])
    data = {'name': 'a', 'namespace': NS, 'agentError': [E404], 'peers': EMPTY}
    out = jq(det, data)
    check('[detail: kind served, agent missing] kindAbsent', out.get('kindAbsent'), False)

    # The two create forms read the kind's CRD. A 404 is the kind not being served: an empty form, Save off, no notice (the page says it).
    # A refusal or a failure is a read that did not work: an empty form, Save off, and the sentence that it could not be built, never "not installed".
    crd = {'spec': {'versions': [{'name': 'v1alpha2', 'served': True, 'schema': {'openAPIV3Schema': {'properties': {'spec': {'properties': {}}}}}},
                                 {'name': 'v1alpha1', 'served': True}]}}
    for rname, form, key, base in (
            ('agent-formdef', 'agent-create', 'app.agents.form.no-form', {'namespaces': [NS], 'username': 'sam', 'models': EMPTY, 'servers': EMPTY, 'agents': EMPTY}),
            ('agents-policy-formdef', 'agents-policy-create', 'app.agents.policy-create.no-form', {'namespaces': [NS], 'gateways': EMPTY, 'routes': EMPTY, 'services': EMPTY, 'policies': EMPTY})):
        fd = named(docs, 'RESTAction', rname)['spec']['filter']
        for state, extra, want in (('crd served', {'crd': crd}, 'ok'), ('crd 404', {'crdError': [E404]}, 'absent'),
                                   ('crd 403', {'crdError': [E403]}, 'unread'), ('crd 5xx', {'crdError': [E500]}, 'unread'),
                                   ('crd 404 + 403', {'crdError': [E404, E403]}, 'unread')):
            try:
                out = jq(fd, dict(base, **extra))
            except (AssertionError, ValueError) as exc:
                check(f'[{rname} {state}] the filter answers', str(exc)[:80], 'an answer')
                continue
            check(f'[{rname} {state}] crdState', out.get('crdState'), want)
            props = json.loads(out['schemaString'])['properties']
            check(f'[{rname} {state}] the form draws fields only when the kind is served', bool(props), want == 'ok')
            check(f'[{rname} {state}] Save is off unless the kind is served', out.get('submitDisabled'), want != 'ok')
            notes = out.get('notices') or []
            absent_key = 'app.agents.kind-absent.title' if rname == 'agent-formdef' else 'app.agents.policy-kind-absent.title'
            check(f'[{rname} {state}] a locked Save always says why: not installed as information, a failed read as a warning',
                  [(n.get('type'), n.get('titleKey')) for n in notes], {'ok': [], 'absent': [('info', absent_key)], 'unread': [('warning', key)]}[want])
            check(f'[{rname} {state}] only the 404 says "not installed"', any('not installed' in (n.get('title') or '') for n in notes), want == 'absent')
            w = named(docs, 'Form', form)
            check(f'[{form} {state}] Save off, by the formdef', tmpl_or(docs, 'Form', form, 'submitDisabled', out), want != 'ok')
            check(f'[{form} {state}] the notices, by the formdef', tmpl_or(docs, 'Form', form, 'notices', out), notes)

    for rname in ('agent-formdef', 'agents-policy-formdef'):
        step = [st for st in named(docs, 'RESTAction', rname)['spec']['api'] if st['name'] == 'crd'][0]
        check(f'{rname}: the crd step answers with an error key, it does not fail the page', (step.get('continueOnError'), step.get('errorKey')), (True, 'crdError'))

    # The inventory when the assistant is there and the gateway is not: said as information only when the gateway's reads are all 404.
    lst = named(docs, 'RESTAction', 'agents-list')['spec']['filter']
    for state, data, kind, typ in (
            ('gateway 404', reads(EMPTY, routes=[E404], policies=[E404]), 'absent', 'info'),
            ('gateway 403', reads(EMPTY, routes=[E403], policies=[E403]), 'unchecked', 'warning'),
            ('gateway 5xx', reads(EMPTY, routes=[E503], policies=[E500]), 'unchecked', 'warning'),
            ('gateway read, nothing to check against', reads(EMPTY), 'unchecked', 'warning')):
        out = jq(lst, data)
        check(f'[agents there, {state}] the inventory names the gateway', (out.get('gatewayNoticeKind'), out.get('gatewayNoticeType') if kind else None), (kind, typ))

    # /agents/policies: with the policy kind not served the sections give way to the one sentence, the header stays.
    pol = named(docs, 'RESTAction', 'agents-policies')['spec']['filter']
    for state, data, absent in (('policy kind 404', {'policiesError': [E404], 'routesError': [E404]}, True),
                                ('policy 403', {'policiesError': [E403], 'routes': EMPTY}, False),
                                ('policy 5xx', {'policiesError': [E503], 'routes': EMPTY}, False),
                                ('policy served, none', {'policies': EMPTY, 'routes': EMPTY}, False)):
        out = jq(pol, data)
        items = [i['resourceRefId'] for i in tmpl_or(docs, 'Flex', 'agents-policies-groups', 'items', out)]
        check(f'[policies page: {state}] the sections', items == ['agents-policy-kind-absent'], absent)
        sub_t = tmpl_or(docs, 'PageHeader', 'agents-policies-page-header', 'subtitle', out)
        check(f'[policies page: {state}] the header does not call an absent kind a failed read', 'could not be read' in str(sub_t), state in ('policy 403', 'policy 5xx'))
        check(f'[policies page: {state}] the header says nothing of its own when the kind is absent', sub_t.strip() == '', absent)
        check(f'[policies page: {state}] no section is drawn next to the sentence', any(i.startswith('agents-policies-card-') for i in items) and 'agents-policy-kind-absent' in items, False)
    check('the policies page can draw the sentence (an alert it references)',
          [r['id'] for r in named(docs, 'Flex', 'agents-policies-groups')['spec']['resourcesRefs']['items'] if r.get('resource') == 'alerts'], ['agents-policy-kind-absent'])
    check('the policies page keeps its header', [i['resourceRefId'] for i in named(docs, 'Flex', 'page-agents-policies')['spec']['widgetData']['items']][0], 'agents-policies-page-header')

    # The two Alerts: information, one sentence of who can add them, no provider or install name.
    for name in ('agents-kind-absent', 'agents-policy-kind-absent'):
        w = named(docs, 'Alert', name)['spec']['widgetData']
        check(f'{name} is information', w.get('type'), 'info')
        text = (w.get('title', '') + ' ' + w.get('description', '')).lower()
        check(f'{name} says who can add it', 'administrator' in text, True)
        check(f'{name} names no provider or install', any(x in text for x in ('kagent', 'agentgateway', 'krateo', 'helm', 'installer')), False)
    # The words come by catalog key, with the English beside them.
    stem = {'agents-kind-absent': 'app.agents.kind-absent', 'agents-policy-kind-absent': 'app.agents.policy-kind-absent'}
    for name, p in stem.items():
        w = named(docs, 'Alert', name)['spec']['widgetData']
        check(f'{name} names its title key', w.get('titleKey'), p + '.title')
        check(f'{name} names its text key', w.get('descriptionKey'), p + '.text')
    check('agents-new names its reason key', named(docs, 'Button', 'agents-new')['spec']['widgetData'].get('disabledReasonKey'), 'app.agents.action.new-agent-absent')
    for b in ('agents-policy-new', 'agents-policy-new-header'):
        check(f'{b} names its reason key', named(docs, 'Button', b)['spec']['widgetData'].get('disabledReasonKey'), 'app.agents.action.add-policy-absent')
    return f


def mutate(docs, kind, name, fn):
    out = copy.deepcopy(docs)
    fn(named(out, kind, name)['spec'])
    return out


def sub(path, old, new):
    def go(spec):
        node = spec
        for p in path[:-1]:
            node = node[p]
        assert old in node[path[-1]], old
        node[path[-1]] = node[path[-1]].replace(old, new)
    return go


def tsub(old, new):
    def go(spec):
        n = 0
        for t in spec['widgetDataTemplate']:
            if old in t['expression']:
                t['expression'] = t['expression'].replace(old, new)
                n += 1
        assert n, old
    return go


def wdrop(key):
    def go(spec):
        assert key in spec['widgetData'], key
        del spec['widgetData'][key]
    return go


CONTROLS = (
    ('the alert loses its title key', 'Alert', 'agents-kind-absent', wdrop('titleKey'), 'title key'),
    ('the New agent reason loses its key', 'Button', 'agents-new', wdrop('disabledReasonKey'), 'reason key'),
    ('the 404 test widened to any error', 'RESTAction', 'agents-list', sub(['filter'], 'notServed(.agentsError) as $kindAbsent', '(.agentsError != null) as $kindAbsent'), '5xx|denied|mixed'),
    ('the flag dropped from agents-list', 'RESTAction', 'agents-list', sub(['filter'], 'kindAbsent: $kindAbsent,', ''), 'all404'),
    ('a failed read still reported when absent', 'RESTAction', 'agents-list', sub(['filter'], 'if $kindAbsent then "" else errText(.agentsError) end', 'errText(.agentsError)'), 'all404'),
    ('page ignores the flag', 'Flex', 'page-agents', tsub('.kindAbsent', '.nothing'), 'page items'),
    ('New agent never disabled', 'Button', 'agents-new', tsub('.kindAbsent // false', 'false'), 'New agent disabled'),
    ('the kinds filter reports a 403 as absent', 'RESTAction', 'agents-kinds', sub(['filter'], 'agentKindAbsent: notServed(.agentsError)', 'agentKindAbsent: (.agentsError != null)'), 'kinds'),
    ('/agents/new ignores the flag', 'Flex', 'page-agent-create', tsub('.agentKindAbsent', '.nothing'), '/agents/new'),
    ('/agents/policies/new ignores the flag', 'Flex', 'page-agents-policy-create', tsub('.policyKindAbsent', '.nothing'), '/agents/policies/new'),
    ('the unread flag fires on a 404', 'RESTAction', 'agents-kinds', sub(['filter'], 'def unread($e): $e != null and (notServed($e) | not);', 'def unread($e): $e != null;'), 'form crd 404'),
    ('the unread flag never fires', 'RESTAction', 'agents-kinds', sub(['filter'], 'def unread($e): $e != null and (notServed($e) | not);', 'def unread($e): false;'), 'form crd 403'),
    ('/agents/new keeps the locked form', 'Flex', 'page-agent-create', tsub('.agentFormUnread', '.nothing'), '/agents/new'),
    ('/agents/policies/new keeps the ownership card', 'Flex', 'page-agents-policy-create', tsub('.policyFormUnread', '.nothing'), '/agents/policies/new'),
    ('the policy alert loses its keys', 'Alert', 'agents-policy-form-unread', wdrop('titleKey'), 'has both keys'),
    ('the agent alert does not say where to go', 'Alert', 'agent-form-unread', sub(['widgetData', 'description'], 'go back to Agents', 'try later'), 'says where to go'),
    ('Add policy never disabled', 'Button', 'agents-policy-new', tsub('.policyKindAbsent // false', 'false'), 'agents-policy-new disabled'),
    ('the detail page treats a 5xx as absent', 'RESTAction', 'agent-detail', sub(['filter'], 'notServed(.peersError) as $kindAbsent', '(.peersError != null) as $kindAbsent'), 'detail'),
    ('the detail page ignores the flag', 'Flex', 'page-agent-detail', tsub('.kindAbsent', '.nothing'), 'detail all404'),
    ('the agent form reads a 404 as a failed read', 'RESTAction', 'agent-formdef', sub(['filter'], 'elif notServed(.crdError) then "absent"', 'elif false then "absent"'), 'agent-formdef crd 404'),
    ('the agent form reads a 403 as not installed', 'RESTAction', 'agent-formdef', sub(['filter'], 'elif notServed(.crdError) then "absent"', 'elif (.crdError != null) then "absent"'), 'agent-formdef crd 403'),
    ('the agent form leaves Save on', 'RESTAction', 'agent-formdef', sub(['filter'], 'submitDisabled: (($edit and $srcUnread) or $crdState != "ok")', 'submitDisabled: ($edit and $srcUnread)'), 'agent-formdef crd 404'),
    ('the agent form draws fields without a CRD', 'RESTAction', 'agent-formdef', sub(['filter'], '(($edit and $srcUnread) or $crdState != "ok") then', '($edit and $srcUnread) then'), 'agent-formdef crd 404'),
    ('the agent form is silent on a 404', 'RESTAction', 'agent-formdef', sub(['filter'], 'elif $crdState == "absent" then [ {', 'elif $crdState == "absentX" then [ {'), 'agent-formdef crd 404'),
    ('the policy form is silent on a 404', 'RESTAction', 'agents-policy-formdef', sub(['filter'], 'elif $crdState == "absent" then [ {', 'elif $crdState == "absentX" then [ {'), 'agents-policy-formdef crd 404'),
    ('the agent form says nothing of a failed read', 'RESTAction', 'agent-formdef', sub(['filter'], 'if $crdState == "unread" then [', 'if false then ['), 'agent-formdef crd 403'),
    ('the agent form has the crd step fail the page', 'RESTAction', 'agent-formdef', lambda spec: [st.pop('continueOnError') for st in spec['api'] if st['name'] == 'crd'], 'the crd step'),
    ('the policy form reads a 404 as a failed read', 'RESTAction', 'agents-policy-formdef', sub(['filter'], 'elif notServed(.crdError) then "absent"', 'elif false then "absent"'), 'agents-policy-formdef crd 404'),
    ('the policy form leaves Save on', 'RESTAction', 'agents-policy-formdef', sub(['filter'], 'submitDisabled: ($crdState != "ok")', 'submitDisabled: false'), 'agents-policy-formdef crd'),
    ('the policy form says nothing of a failed read', 'RESTAction', 'agents-policy-formdef', sub(['filter'], 'if $crdState == "unread" then [', 'if false then ['), 'agents-policy-formdef crd 403'),
    ('the create form ignores Save-off', 'Form', 'agent-create', tsub('.submitDisabled // false', 'false'), 'agent-create crd'),
    ('the policy form ignores the notices', 'Form', 'agents-policy-create', tsub('.notices // []', '[]'), 'agents-policy-create crd 403'),
    ('the policies page ignores the flag', 'Flex', 'agents-policies-groups', tsub('.policyKindAbsent', '.nothing'), 'policies page: policy kind 404'),
    ('the policies header calls an absent kind a failed read', 'PageHeader', 'agents-policies-page-header', tsub('(.policyKindAbsent // false)', 'false'), 'policy kind 404'),
    ('the policies page treats a 403 as absent', 'RESTAction', 'agents-policies', sub(['filter'], 'notServed(.policiesError) as $policyKindAbsent', '(.policiesError != null) as $policyKindAbsent'), 'policies page: policy (403|5xx)'),
    ('the inventory says the gateway is absent on a 403', 'RESTAction', 'agents-list', sub(['filter'], '(notServed(.routesError) or notServed(.policiesError)) as $gwAbsent', '(.routesError != null or .policiesError != null) as $gwAbsent'), 'gateway 403'),
)


def main():
    docs = render()
    NFORM[0] = 0
    problems = checks(docs)
    nform = NFORM[0]
    for p in problems:
        print(f'FAIL {p}')
    bad = 0
    for label, kind, name, fn, marker in CONTROLS:
        import re
        got = checks(mutate(docs, kind, name, fn))
        hits = [g for g in got if re.search(marker, g)]
        if hits:
            print(f'ok   control "{label}": fails ({hits[0][:110]})')
        else:
            print(f'FAIL control "{label}": the checks did not fail on it ({got[:2] or "none"}) -- they are not looking')
            bad += 1
    if not problems:
        print(f'ok   agents kind absent: {len(STATES)} agents-list states, the create pages, Add policy and the detail page; {nform} form-definition states')
    return len(problems) + bad


if __name__ == '__main__':
    sys.exit(main())
