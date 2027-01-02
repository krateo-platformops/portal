#!/usr/bin/env python3
"""
lint-reader-restactions — the portal's reader roles name the RESTActions they use.

The roles of the portal chart that let a group read the shell (one per `readerGroups` entry, `devs` and `sre`) name the
RESTActions of the release namespace, all three from one list: `portal.readerRestactions` in
helm/portal/templates/_reader-restactions.tpl. This keeps the list, the RESTActions and the roles in step.

WHAT THIS CHECKS, over every chart rendered the way lint-dangling-refs renders the fleet (the default state, then each
feature flag turned on alone), then with each list of texts that is empty by default filled alone, with a reader group set
and the optional personas on:

  1. Every RESTAction a chart of this repository renders into the release namespace is on the list.
  2. Every name on the list is such a RESTAction, or is declared in FOREIGN below with the chart that ships it. An entry
     of FOREIGN that is not on the list, or that this repository ships itself, is a finding too.
  3. Every RESTAction of the release namespace that a widget, a form or another RESTAction of the fleet names is on the list.
  4. In the release namespace a Role that reads RESTActions carries `resourceNames` and only the verb `get`
     (`resourceNames` does not narrow `list` or `watch`). The roles of READERS are all rendered, and name exactly the
     list. A ClusterRole that reads RESTActions is one of ADMIN_ROLES.
  5. The listed RESTActions are reads; a POST that only computes is explained in COMPUTES. An entry of COMPUTES whose stage
     is gone or is a GET is a finding.

Usage: lint-reader-restactions.py. Runs its own controls first (one for every rule). Exit code 1 when there is a finding.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.path.join(os.path.dirname(HERE), 'helm', 'portal')
LIST_FILE = os.path.join(PORTAL, 'templates', '_reader-restactions.tpl')
GROUP, PLURAL = 'templates.krateo.io', 'restactions'
READ_VERBS = {'get', 'list', 'watch', '*'}

# The portal chart with every reader role rendered: a reader group, and the personas that are off by default.
PERSONAS = ('readerGroups={zz-readers}', 'enableCyberjokerUser=true', 'enableDemoSystemNamespace=true')
READERS = ('zz-readers-read-portal-shell', 'devs-get-any-restaction-in-krateo-namespace',
           'sre-get-list-portal-and-alerts-in-krateo-namespace')

# A listed RESTAction that another repository's chart ships: name -> that chart, and why its own role does not name it.
FOREIGN = {}

# The ClusterRoles of the `admins` group, which read every kind but credentials (rbac.admins-read.yaml).
ADMIN_ROLES = ('portal-admins-read', 'portal-admins-read-core')

# (RESTAction, stage) -> why a stage with a verb other than GET is no write.
COMPUTES = {
    ('blueprint-render', 'render'): 'POST /render of the blueprint render service: it renders the chart it is sent and returns the manifests',
    ('blueprint-render-draft', 'render'): 'POST /render of the blueprint render service, for a draft the caller may read: as blueprint-render',
    ('controller-render-draft', 'render'): 'POST /render of the controller render service, for a draft the caller may read: it returns the objects it would generate and applies none',
}


def _fleet():
    """lint-dangling-refs renders the fleet (stamps CHART_VERSION, sweeps the flags); reuse it, do not copy it."""
    spec = importlib.util.spec_from_file_location('lint_dangling_refs', os.path.join(HERE, 'lint-dangling-refs.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def list_gates(values, schema, skip=()):
    """(path, one entry) for every list of texts that is empty in values.yaml: a template can wrap a role in such a list as in
    a flag. A list of anything else has no entry to make up here and is said on stderr. `skip`: paths that are set already."""
    out = []

    def walk(node, path, sch):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + (k,), ((sch or {}).get('properties') or {}).get(k))
        elif node == [] and '.'.join(path) not in skip:
            name = '.'.join(path)
            if ((sch or {}).get('items') or {}).get('type') == 'string':
                out.append((name, '{192.0.2.0/24}' if name.lower().endswith('cidrs') else '{zz-entry}'))
            else:
                print(f'  NOTE {name}: an empty list, but not of texts; that gate is not swept', file=sys.stderr)
    walk(values, (), schema)
    return out


def chart_list_gates(chart, skip):
    def load(name, read):
        path = os.path.join(chart, name)
        return read(open(path, encoding='utf-8').read()) if os.path.isfile(path) else None
    return list_gates(load('values.yaml', yaml.safe_load) or {}, load('values.schema.json', json.loads), skip)


def read_list(text):
    """The names inside the define `portal.readerRestactions`."""
    m = re.search(r'\{\{-? define "portal\.readerRestactions" -?\}\}(.*?)\{\{-? end -?\}\}', text, re.S)
    return re.findall(r'(?m)^- (\S+)\s*$', m.group(1)) if m else []


def strings(node):
    if isinstance(node, dict):
        for v in node.values():
            yield from strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings(v)
    elif isinstance(node, str):
        yield node


def named(node, own_ns, ns):
    """The RESTActions of namespace `ns` that a spec names: an apiRef, a reference with `resource: restactions`, an
    apiserver path, a /call address. A name that is an expression is not a name."""
    out = set()

    def walk(n):
        if isinstance(n, dict):
            ref = n.get('apiRef')
            if isinstance(ref, dict) and ref.get('name') and (ref.get('namespace') or own_ns) == ns:
                out.add(ref['name'])
            if n.get('resource') == PLURAL and n.get('name') and (n.get('namespace') or own_ns) == ns:
                out.add(n['name'])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(node)
    for s in strings(node):
        out.update(re.findall(r'namespaces/' + re.escape(ns) + r'/restactions/([a-z0-9][-.a-z0-9]*)', s))
        for query in re.findall(r'/call\?([^\s"\'}]+)', s):
            q = dict(p.split('=', 1) for p in query.split('&') if '=' in p)
            if q.get('resource') == PLURAL and q.get('namespace') == ns and q.get('name'):
                out.add(q['name'])
    return {n for n in out if '$' not in str(n)}


def reads_restactions(rule):
    return bool({GROUP, '*'} & set(rule.get('apiGroups') or []) and {PLURAL, '*'} & set(rule.get('resources') or [])
                and READ_VERBS & set(rule.get('verbs') or []))


def findings(docs, listed, ns, foreign=None, computes=None):
    foreign, computes = FOREIGN if foreign is None else foreign, COMPUTES if computes is None else computes
    bad, shipped, used, roles = [], {}, {}, set()
    for d in docs:
        meta = d.get('metadata') or {}
        name, at = meta.get('name'), meta.get('namespace') or ns
        who = f"{d.get('kind')} {at}/{name}"
        if d.get('kind') == 'RESTAction' and at == ns:
            stages = shipped.setdefault(name, {})
            for st in (d.get('spec') or {}).get('api') or []:
                stages[st.get('name')] = str(st.get('verb') or 'GET').upper()
        for n in named(d.get('spec') or {}, at, ns):
            used.setdefault(n, who)
        if d.get('kind') not in ('Role', 'ClusterRole'):
            continue
        for rule in filter(reads_restactions, d.get('rules') or []):
            if d['kind'] == 'ClusterRole':
                if name not in ADMIN_ROLES:
                    bad.append(f'ClusterRole {name} reads RESTActions and is not one of ADMIN_ROLES')
                continue
            if at != ns:
                continue
            roles.add(name)
            names, verbs = rule.get('resourceNames') or [], set(rule.get('verbs') or [])
            if not names:
                bad.append(f'{who}: its rule on RESTActions has no resourceNames')
            elif name in READERS and sorted(names) != sorted(listed):
                bad.append(f'{who}: its resourceNames are not the list (differs in {sorted(set(names) ^ set(listed))})')
            if verbs != {'get'}:
                bad.append(f'{who}: its rule on RESTActions has the verbs {sorted(verbs)}, not only get')
    if len(set(listed)) != len(listed) or sorted(listed) != listed:
        bad.append('the list is not sorted, or holds a name twice')
    for n in sorted(set(shipped) - set(listed)):
        bad.append(f'{n} is rendered into {ns} and is not on the list')
    for n in sorted(set(listed) - set(shipped) - set(foreign)):
        bad.append(f'{n} is on the list; no chart renders it and FOREIGN does not declare it')
    for n in sorted(foreign):
        if n not in listed or n in shipped:
            bad.append(f'FOREIGN declares {n}, which is ' + ('rendered by this repository' if n in shipped else 'not on the list'))
    for n in sorted(set(used) - set(listed)):
        bad.append(f'{used[n]} names {ns}/{n}, which is not on the list')
    for r in READERS:
        if r not in roles:
            bad.append(f'the role {r} was not rendered with a rule on RESTActions')
    writes = {(n, s) for n in listed for s, verb in shipped.get(n, {}).items() if verb not in ('GET', 'HEAD')}
    for n, s in sorted(writes - set(computes)):
        bad.append(f'{n} is on the list and its stage {s} has the verb {shipped[n][s]}; COMPUTES does not explain it')
    for n, s in sorted(set(computes) - writes):
        bad.append(f'COMPUTES explains {n}/{s}, which is no write stage of a listed RESTAction')
    return bad, shipped, used, roles


def controls(docs, listed, ns):
    """One change per rule on the real documents; each must be found. Returns what was not."""
    docs = [d for d in docs if d.get('kind') == 'Role' or d.get('kind') == 'RESTAction' and (d['metadata'].get('namespace') or ns) == ns]

    def run(change, listed=listed, foreign=None):
        d = copy.deepcopy(docs)
        change(d)
        return ' | '.join(findings(d, listed, ns, foreign=foreign)[0])

    def rule_of(d, role=READERS[0]):
        return next(r for x in d if x.get('kind') == 'Role' and x['metadata']['name'] == role
                    for r in x['rules'] if reads_restactions(r))

    def ra(name, verb='GET'):
        return {'kind': 'RESTAction', 'metadata': {'name': name, 'namespace': ns}, 'spec': {'api': [{'name': 's', 'verb': verb}]}}

    def first_get(d):
        next(x for x in d if x.get('kind') == 'RESTAction')['spec'].setdefault('api', []).append({'name': 'zz', 'verb': 'PATCH'})
    flex = {'kind': 'Flex', 'metadata': {'name': 'zz', 'namespace': 'zz'}}
    nothing = lambda d: None
    cases = [
        ('a RESTAction not on the list', run(lambda d: d.append(ra('zz-new'))), 'zz-new is rendered into'),
        ('a listed name nobody ships', run(nothing, listed=sorted(listed + ['zz-gone'])), 'zz-gone is on the list'),
        ('a stale FOREIGN entry', run(nothing, foreign={'zz-foreign': 'x'}), 'FOREIGN declares zz-foreign'),
        ('an apiRef to an unlisted name', run(lambda d: d.append({**flex, 'spec': {'apiRef': {'name': 'zz-a', 'namespace': ns}}})), 'names ' + ns + '/zz-a'),
        ('a reference to an unlisted name', run(lambda d: d.append({**flex, 'spec': {'items': [{'resource': PLURAL, 'name': 'zz-b', 'namespace': ns}]}})), 'names ' + ns + '/zz-b'),
        ('a path to an unlisted name', run(lambda d: d.append({**flex, 'spec': {'path': f'/apis/{GROUP}/v1/namespaces/{ns}/restactions/zz-c'}})), 'names ' + ns + '/zz-c'),
        ('a /call to an unlisted name', run(lambda d: d.append({**flex, 'spec': {'p': f'/call?resource=restactions&name=zz-d&namespace={ns}'}})), 'names ' + ns + '/zz-d'),
        ('a write on a listed RESTAction', run(first_get), 'its stage zz has the verb PATCH'),
        ('a ClusterRole that reads RESTActions', run(lambda d: d.append({'kind': 'ClusterRole', 'metadata': {'name': 'zz'}, 'rules': [{'apiGroups': ['*'], 'resources': ['*'], 'verbs': ['get']}]})), 'ClusterRole zz reads'),
        ('a missing reader role', run(lambda d: d.__setitem__(slice(None), [x for x in d if x['metadata']['name'] != READERS[1]])), READERS[1] + ' was not rendered'),
    ]
    texts = {'properties': {'a': {'properties': {'groups': {'items': {'type': 'string'}}}}}}
    cases.append(('an empty list of texts', str(list_gates({'a': {'groups': [], 'other': ['x']}, 'b': ''}, texts)), "[('a.groups', '{zz-entry}')]"))
    for role in READERS:
        cases += [(f'{role} without resourceNames', run(lambda d: rule_of(d, role).pop('resourceNames', None)), 'has no resourceNames'),
                  (f'{role} with one name more', run(lambda d: rule_of(d, role).update(resourceNames=listed + ['zz'])), 'are not the list'),
                  (f'{role} with list', run(lambda d: rule_of(d, role).update(verbs=['get', 'list'])), 'not only get')]
    return [label for label, got, want in cases if want not in got], len(cases)


def main():
    me = 'lint-reader-restactions'
    fleet = _fleet()
    ns = fleet.SHELL_NS
    listed = read_list(open(LIST_FILE, encoding='utf-8').read()) if os.path.isfile(LIST_FILE) else []
    docs, seen, states = [], set(), 0
    for chart in fleet.CHARTS:
        always = PERSONAS if os.path.basename(chart) == 'portal' else ()
        gates = fleet.gate_flags(chart) + chart_list_gates(chart, [s.split('=')[0] for s in always])
        for sets in [()] + [(f'{flag}={on}',) for flag, on in gates]:
            rendered = fleet.render(chart, (*always, *sets))
            if rendered is None:
                print(f'{me}: FAILED, {os.path.basename(chart)} did not render with {list(sets)}', file=sys.stderr)
                return 1
            for d in rendered:
                key = json.dumps(d, sort_keys=True, default=str)
                if key not in seen:
                    seen.add(key)
                    docs.append(d)
            states += 1
    bad, shipped, used, roles = findings(docs, listed, ns)
    if not bad:
        missed, n = controls(docs, listed, ns)
        if missed:
            print(f'{me}: FAILED its own controls: {missed}', file=sys.stderr)
            return 1
        print(f'{me}: {n} controls found')
    for b in sorted(set(bad)):
        print(f'  {b}')
    print(f'{me}: {len(fleet.CHARTS)} chart(s), {states} state(s), {len(listed)} name(s) on the list, {len(shipped)} RESTAction(s) in {ns}, '
          f'{len(used)} of them named by the fleet, {len(roles)} role(s), {len(set(bad))} finding(s)')
    return min(len(set(bad)), 1)


if __name__ == '__main__':
    sys.exit(main())
