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
    ('Add policy never disabled', 'Button', 'agents-policy-new', tsub('.policyKindAbsent // false', 'false'), 'agents-policy-new disabled'),
    ('the detail page treats a 5xx as absent', 'RESTAction', 'agent-detail', sub(['filter'], 'notServed(.peersError) as $kindAbsent', '(.peersError != null) as $kindAbsent'), 'detail'),
    ('the detail page ignores the flag', 'Flex', 'page-agent-detail', tsub('.kindAbsent', '.nothing'), 'detail all404'),
)


def main():
    docs = render()
    problems = checks(docs)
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
        print(f'ok   agents kind absent: {len(STATES)} agents-list states, the create pages, Add policy and the detail page')
    return len(problems) + bad


if __name__ == '__main__':
    sys.exit(main())
