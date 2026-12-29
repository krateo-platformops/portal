#!/usr/bin/env python3
"""/blueprints/onboard, step 3 (Sandbox): the values a person types for the test, over the chart's OWN jq and widgets.

WHAT IT PROVES, state by state, from the rendered chart (helm template) and jq, with the cluster, the render service and the browser out of it:
  - the inputs a chart needs are listed from its own schema, defaults and sandbox-values.yaml, with the schema's words, and Run is stopped until they are given;
  - the form's schema is the chart's, made drawable by a rule over the SCHEMA (never over a name): `$ref` inlined, a credential (format password, writeOnly, a list or a map of them,
    a nullable one, one inside a combinator) is NOT a field, and neither is a choice between shapes; both are named in `locked`, never dropped;
  - a credential that was written some other way into the saved values is never shown, never put back in the form and never listed among the values the test uses;
  - the platform's statement that its runner reads saved values decides whether the form is offered (absent, unreadable or another value: not offered, and said);
  - only an approver may change or clear; everyone else sees the same step with the buttons disabled and the reason;
  - the saved values are checked against the pinned version: a stale version, too large, not a JSON map, not valid (type, enum, range, pattern), left over, a credential;
  - the save is one write of ConfigMap sandbox-values-<blueprint>: a POST the first time, a merge PATCH with the resourceVersion that was read afterwards (a 409 is said), carrying the
    version, digest and saver as annotations; Clear removes the key the same way, after a confirmation. Neither needs a verb the admins' records role lacks (create, patch);
  - the contract is in ONE file: no other template names the ConfigMap, its key or its annotations.
WHAT THIS CANNOT TEST: the render service, the apiserver and the browser (how the Form draws the schema, the drawer, the engine's confirmation), the runner (which would read the ConfigMap)
and RBAC for the approver groups. A CONTROL then mutates the chart's own jq and shows the check that guards it fails.
Usage: test-blueprint-sandbox-values.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'blueprint-onboarding-page')
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render_raw(*extra):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(CHART, dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'rel', dst, *extra], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return done.stdout


def render():
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(render_raw()) if d}


def values_namespaces(text):
    """Every namespace the rendered chart names for the saved-values ConfigMap, by the three ways it does: the path of a read (two RESTActions), the
    namespace of a write template (save as POST, save as PATCH, clear) and the namespace the page state hands to the form (write.namespace)."""
    found = {'read': [], 'write': [], 'state': []}
    found['read'] = re.findall(r'/namespaces/([^/\s"]+)/configmaps/blueprint-sandbox-values-', text)

    def walk(o):
        if isinstance(o, dict):
            if o.get('resource') == 'configmaps' and isinstance(o.get('name'), str) and 'blueprint-sandbox-values-' in o['name'] and 'namespace' in o and 'verb' in o:
                found['write'].append(o['namespace'])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for d in yaml.safe_load_all(text):
        walk(d)
    found['state'] = re.findall(r'blueprint-sandbox-values-" \+ \$name\), namespace: "([^"]*)"', text)
    return found


def jq(program, data):
    p = subprocess.run([JQ, '-c', 'def now: 1700000000;' + program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


def snowplow_compiler():
    """snowplow's own jq compiler (scripts/lint-jq-snowplow.py's), built from SNOWPLOW_SRC; None when there is no checkout to build from."""
    if not os.environ.get('SNOWPLOW_SRC'):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location('lint_jq_snowplow_for_sandbox', os.path.join(HERE, 'lint-jq-snowplow.py'))
    mod = importlib.util.module_from_spec(spec)
    sys.modules['lint_jq_snowplow_for_sandbox'] = mod
    spec.loader.exec_module(mod)
    return mod.Compiler()


def expr(e):
    e = e.strip()
    assert e.startswith('${') and e.endswith('}'), e
    return e[2:-1]


def tpl(doc, data, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path:
            return jq(expr(t['expression']), data)
    raise KeyError(path)


def has_tpl(doc, path):
    return any(t['forPath'] == path for t in doc['spec'].get('widgetDataTemplate', []))


DOCS = render()
RA = DOCS[('RESTAction', 'blueprint-sandbox-values')]
STATE_RA = DOCS[('RESTAction', 'blueprint-onboard-state')]
STAGES = {s['name']: s for s in RA['spec']['api']}
FILTER = RA['spec']['filter']
W = lambda kind, name: DOCS[(kind, name)]  # noqa: E731
RECORDS, SANDBOX = 'krateo-blueprint-records', 'krateo-sandbox'
NAME = 'orders-api'
DIGEST = 'sha256:' + '4f6c0b7e' * 8
URL = 'oci://registry.example.com/charts/orders-api'
SECRET = 'hunter2-not-a-real-secret'

REC = {'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-record-{NAME}', 'namespace': RECORDS}, 'data': {'chart.url': URL, 'chart.version': '0.4.2', 'chart.digest': DIGEST}}
CAPS = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-sandbox-capabilities'}, 'data': {'sandboxValues': 'v1'}}
SETTINGS = {'kind': 'ConfigMap', 'data': {'approverGroups': '["admins"]'}}
# a chart whose inputs are the person's: three required inputs with no default, a port by $ref, optional settings
SCHEMA_OK = {'type': 'object', 'required': ['domain', 'database'], '$defs': {'port': {'type': 'integer', 'minimum': 1, 'maximum': 65535}},
             'properties': {'domain': {'type': 'string', 'title': 'Public host name', 'pattern': '^[a-z0-9.-]+$'},
                            'replicas': {'type': 'integer', 'default': 2, 'minimum': 1, 'maximum': 5},
                            'tier': {'type': 'string', 'enum': ['small', 'large'], 'default': 'small'},
                            'database': {'type': 'object', 'required': ['host', 'passwordSecret'],
                                         'properties': {'host': {'type': 'string', 'description': 'Host of the database the app connects to.'},
                                                        'port': {'$ref': '#/$defs/port', 'default': 5432},
                                                        'passwordSecret': {'type': 'object', 'required': ['name'], 'properties': {'name': {'type': 'string', 'title': 'Name of the Secret that holds the password'}}}}}}}
DEFAULTS = {'replicas': 2, 'tier': 'small', 'database': {'port': 5432}}
INSPECT = {'valuesSchema': SCHEMA_OK, 'values': DEFAULTS, 'sandboxValuesStatus': 'none', 'sandboxValues': {}, 'digest': DIGEST}


def with_props(**props):
    s = copy.deepcopy(SCHEMA_OK)
    s['properties']['database']['properties'].update(props)
    return s


def inspect(schema=None, file=None, defaults=None):
    i = copy.deepcopy(INSPECT)
    if schema is not None:
        i['valuesSchema'] = schema
    if file is not None:
        i['sandboxValues'] = file
        i['sandboxValuesStatus'] = 'present'
    if defaults is not None:
        i['values'] = defaults
    return i


def cmv(values, by='ops-admin', rv='77', raw=None, at='2026-12-21T10:00:00Z', sha='a' * 64):
    # the platform's stamps: who, when and the hash of the exact bytes; the page writes none of them
    return {'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-sandbox-values-{NAME}', 'resourceVersion': rv, 'annotations': {'krateo.io/values-set-by': by, 'krateo.io/values-set-at': at, 'krateo.io/values-sha256': sha}},
            'data': {'values.yaml': raw if raw is not None else json.dumps(values)}}


GOOD = {'domain': 'orders.example.com', 'database': {'host': 'orders-db.example.internal', 'passwordSecret': {'name': 'orders-db-credentials'}}}


def st(inspect_=INSPECT, saved=None, caps=CAPS, groups=('admins',), settings=SETTINGS, record=REC, extra=None):
    d = {'username': 'ops-admin', 'groups': list(groups), 'name': NAME}
    if record is not None:
        d['record'] = record
    if inspect_ is not None:
        d['inspect'] = inspect_
    if saved is not None:
        d['sbxValues'] = saved
    if caps is not None:
        d['sbxCaps'] = caps
    if settings is not None:
        d['approverSettings'] = settings
    d.update(extra or {})
    return jq(FILTER, d)


def sv(**kw):
    return st(**kw)['sandboxValues']


def main():
    # ---- the reads: literal paths, as the caller, gated on a record; the contract is the only place the names live
    check('the RESTAction reads the record, the approver settings, the saved values, the platform statement, and asks the render service to inspect the pinned chart',
          sorted(STAGES), ['approverSettings', 'inspect', 'mayCreateValues', 'record', 'sbxCaps', 'sbxValues'])
    check('the saved values are read from sandbox-values-<name> in the records namespace; the statement from the sandbox namespace',
          (STAGES['sbxValues']['path'], STAGES['sbxCaps']['path']),
          ('${ "/api/v1/namespaces/' + RECORDS + '/configmaps/blueprint-sandbox-values-" + .name }', f'/api/v1/namespaces/{SANDBOX}/configmaps/blueprint-sandbox-capabilities'))
    check('only the inspect stage is not a GET, and it goes through the shared render endpoint with the pinned chart',
          sorted(n for n, s in STAGES.items() if s.get('verb') != 'GET' and 'access' not in s), ['inspect'])
    check('the inspect stage is a POST of the pinned chart to /inspect through blueprint-render-endpoint', (STAGES['inspect']['endpointRef']['name'], STAGES['inspect']['path'], STAGES['inspect']['verb']),
          ('blueprint-render-endpoint', '/inspect', 'POST'))
    check('blueprint-onboard-state (the live one) gained one GET, the stamp of the saved values, and no render result: no stage but GETs, none of the panel\'s keys', ([s['name'] for s in STATE_RA['spec']['api'] if 'sbx' in s['name'].lower() and s['name'] not in ('sbxRequest', 'sbxJob', 'sbxPod')], [s['verb'] for s in STATE_RA['spec']['api'] if s['name'] == 'sbxTyped'], 'sandboxValues:' in STATE_RA['spec']['filter']), (['sbxTyped'], ['GET'], False))
    contract_text = open(os.path.join(CHART, 'templates', '_sandbox-values-contract.tpl')).read()
    leaks = []
    for fn in sorted(os.listdir(os.path.join(CHART, 'templates'))):
        if fn in ('_sandbox-values-contract.tpl', '_sandbox-values.tpl'):
            continue
        body = open(os.path.join(CHART, 'templates', fn)).read()
        for lit in ('blueprint-sandbox-capabilities', 'krateo.io/values-set-', 'krateo.io/values-sha256', 'tested-values-typed'):
            if lit in body:
                leaks.append((fn, lit))
    check('no template but the contract (and the one that reads it) names the ConfigMap prefix, the capability ConfigMap or the annotations', leaks, [])
    check('the contract file names the ConfigMap, its key, the size, the three stamps, the verdict key, the refusal prefix and the capability', all(x in contract_text for x in ('blueprint-sandbox-values-', 'values.yaml', '4800', 'values-set-by', 'values-set-at', 'values-sha256', 'tested-values-typed', 'blueprint-sandbox-values[', 'krateo:step-up-required', 'blueprint-sandbox-capabilities')), True)

    # ---- no record: nothing
    check('no record: the panel has nothing to say', st(record=None)['sandboxValues'], None)

    # ---- the inputs a chart needs
    s = sv()
    check('S1: three inputs are missing, in the schema\'s words, none of them locked', ([(n['path'], n['text'], n['locked']) for n in s['needs']]),
          [(['database', 'host'], 'Host of the database the app connects to.', ''), (['database', 'passwordSecret', 'name'], 'Name of the Secret that holds the password', ''), (['domain'], 'Public host name', '')])
    check('S1: status needs, Run is blocked, the approver may write', (s['status'], s['blocked'], s['blockedWhy'], s['can']['write'], s['who']), ('needs', True, 'needs', True, 'approver'))
    check('S1: the form takes the three and the optional group, the required ones named in the chart\'s order (the order of the properties is alphabetical: snowplow\'s jq sorts the keys, so the page never relies on it), and the port\'s $ref inlined',
          (sorted(s['form']['schema']['properties']), s['form']['schema']['required'], s['form']['schema']['properties']['database']['properties']['port']), (['database', 'domain', 'replicas', 'tier'], ['domain', 'database'], {'type': 'integer', 'minimum': 1, 'maximum': 65535, 'default': 5432}))
    check('S1: nothing is saved, nothing is used but the chart\'s defaults', (s['saved']['present'], s['used']['items'], s['used']['defaults']), (False, [], 3))
    check('a chart that needs nothing and has nothing saved: status none, Run is not stopped', (sv(inspect_=inspect(file=GOOD))['status'], sv(inspect_=inspect(file=GOOD))['blocked']), ('none', False))
    check('the chart\'s own sandbox-values.yaml counts: the inputs it gives are not missing, and are listed as coming from the file',
          ([n['path'] for n in sv(inspect_=inspect(file={'domain': 'a.example.com'}))['needs']], sv(inspect_=inspect(file=GOOD))['used']['items'][2]), ([['database', 'host'], ['database', 'passwordSecret', 'name']], {'path': 'domain', 'value': 'orders.example.com', 'source': 'file'}))

    # ---- credentials and choices: a rule over the schema
    cred = {'adminPassword': {'type': 'string', 'format': 'password'}, 'token': {'type': 'string', 'writeOnly': True}, 'keys': {'type': 'array', 'items': {'type': 'string', 'format': 'password'}},
            'creds': {'type': 'object', 'additionalProperties': {'type': 'string', 'format': 'password'}}, 'maybe': {'type': ['string', 'null'], 'format': 'password'}, 'viaBranch': {'anyOf': [{'type': 'string', 'format': 'password'}, {'type': 'null'}]},
            'nested': {'type': 'object', 'properties': {'inner': {'type': 'string', 'writeOnly': True}, 'plain': {'type': 'string'}}},
            'shape': {'oneOf': [{'type': 'string'}, {'type': 'array'}]}, 'all': {'allOf': [{'type': 'object'}]}, 'plainNote': {'type': 'string', 'description': 'a password is mentioned in words only'}}
    s = sv(inspect_=inspect(schema=with_props(**cred)))
    form_text = json.dumps(s['form']['schema'])
    check('credentials: a string format password or writeOnly, a list or a map of them, a nullable one and one inside a combinator are named and are not fields, wherever they sit (a word in a description is not one)',
          (sorted(l['pathText'] for l in s['locked'] if l['why'] == 'credential'), 'format' in form_text and '"password"' in form_text, 'writeOnly' in form_text),
          (['database.adminPassword', 'database.creds', 'database.keys', 'database.maybe', 'database.nested.inner', 'database.token', 'database.viaBranch'], False, False))
    check('choices: a oneOf and an allOf are named and are not fields; the property with only a word in its description is a field', (sorted(l['pathText'] for l in s['locked'] if l['why'] == 'choice'), 'plainNote' in s['form']['schema']['properties']['database']['properties'], 'nested' in s['form']['schema']['properties']['database']['properties']),
          (['database.all', 'database.shape'], True, True))
    check('a required credential: status needs-file, Run is blocked, and the form is still offered for the rest',
          (sv(inspect_=inspect(schema=with_props(adminPassword={'type': 'string', 'format': 'password'}, ) | {'required': ['domain', 'database']}))['status']), 'needs')
    sch = with_props(adminPassword={'type': 'string', 'format': 'password'})
    sch['properties']['database']['required'] = ['host', 'passwordSecret', 'adminPassword']
    s = sv(inspect_=inspect(schema=sch))
    check('a required literal password: it is among the missing inputs, marked locked as a credential, the status is needs-file, and the line says so',
          (s['status'], [n['locked'] for n in s['needs'] if n['path'] == ['database', 'adminPassword']], s['blockedWhy'], s['needsFile'], [l['required'] for l in s['locked'] if l['pathText'] == 'database.adminPassword']), ('needs-file', ['credential'], 'needs-file', True, [True]))
    check('a depth the page cannot follow is a choice, never a half-drawn field', [l['why'] for l in sv(inspect_=inspect(schema={'type': 'object', 'definitions': {'a': {'$ref': '#/definitions/a'}}, 'properties': {'loop': {'$ref': '#/definitions/a'}}}))['locked']], ['choice'])

    # ---- the platform's statement, and who the viewer is
    for label, caps in (('absent', None), ('a 404', {'kind': 'Status', 'code': 404, 'reason': 'NotFound'}), ('another value', {'kind': 'ConfigMap', 'data': {'sandboxValues': 'v2'}}), ('no key', {'kind': 'ConfigMap', 'data': {}})):
        s = sv(caps=caps)
        check(f'the runner statement is {label}: the form is not offered, Run is stopped and the line says to use the file', (s['runnerReads'], s['status'], s['can']['write'], s['blockedWhy']), (False, 'needs-no-runner', False, 'needs-no-runner'))
    s = sv(groups=('devs',))
    check('someone who may not change it: the same list, not allowed to write or clear, who is "other"', (s['who'], s['status'], s['can']), ('other', 'needs', {'write': False, 'clear': False}))
    check('the approver groups unreadable (403): the viewer is not an approver', sv(groups=('admins',), settings=None, extra={'approverSettingsError': [{'code': 403}]})['who'], 'other')
    check('the approver groups not readable at all: unknown, so nothing is offered', (sv(settings=None)['who'], sv(settings=None)['can']['write']), ('unknown', False))
    check('the chart could not be read: the page does not guess (status unknown), and Run is not stopped', [(sv(inspect_=x)['status'], sv(inspect_=x)['blocked']) for x in (None, {'error': 'nf'}, {'valuesSchema': 'x'})], [('unknown', False)] * 3)

    # ---- saved values
    s = sv(saved=cmv(GOOD))
    check('S4: saved and complete: status saved, nothing missing, Run is free, who and when are the platform\'s stamps, read and never written', (s['status'], s['needsCount'], s['blocked'], s['saved']['by'], s['saved']['at'], s['saved']['sha']), ('saved', 0, False, 'ops-admin', '2026-12-21T10:00:00Z', 'a' * 64))
    check('S4: each value says where it comes from; the defaults are counted, not listed', ([(i['path'], i['source']) for i in s['used']['items']], s['used']['defaults'], s['used']['more']), ([('database.host', 'typed'), ('database.passwordSecret.name', 'typed'), ('domain', 'typed')], 3, 3))
    check('S4: the form opens on what the test will use: the chart\'s own values with what is saved over them (maps merged, a list replaced)', s['form']['initial'], {**GOOD, 'replicas': 2, 'tier': 'small', 'database': {**GOOD['database'], 'port': 5432}})
    check('S4: the base the payload is compared with is the chart\'s own values alone', s['form']['base'], DEFAULTS)
    s2 = sv(saved=cmv({**GOOD, 'replicas': 2}))
    check('a saved value equal to the chart default is not listed as typed (it is the default)', ([i['path'] for i in s2['used']['items']], s2['used']['defaults']), (['database.host', 'database.passwordSecret.name', 'domain'], 2))
    s3 = sv(saved=cmv({'domain': 'orders.example.com'}))
    check('saved in part: what is still missing is listed against the saved values, status needs', (s3['status'], [n['path'] for n in s3['needs']]), ('needs', [['database', 'host'], ['database', 'passwordSecret', 'name']]))
    check('write: a POST target the first time, then a PATCH with the version that was read', (sv()['write']['exists'], sv()['write']['resourceVersion'], s['write']['exists'], s['write']['resourceVersion']), (False, '', True, '77'))
    check('write: the page names no annotation at all (the platform stamps who, when and the hash)', 'annotations' in s['write'], False)
    check('clear is offered to an approver with values saved, not otherwise', (s['can']['clear'], sv()['can']['clear'], sv(saved=cmv(GOOD), groups=('devs',))['can']['clear'], sv(saved=cmv(GOOD), caps=None)['can']['clear']), (True, False, False, False))

    # ---- problems with what is saved
    big = sv(inspect_=inspect(file=GOOD), saved=cmv(None, raw=json.dumps({'a': 'x' * 5000})))
    check('too large: over 4800 bytes, said, never parsed, the form opens empty', (big['status'], big['saved']['tooLarge'], big['saved']['unreadable'], big['saved']['bytes'] > 4800, big['form']['initial'] == big['form']['base']), ('saved-problems', True, True, True, True))
    check('exactly the cap (4800 bytes) is accepted, one byte more is not; bytes, not characters', [sv(saved=cmv(None, raw=json.dumps({'a': 'x' * 4791})))['saved']['tooLarge'], sv(saved=cmv(None, raw=json.dumps({'a': 'x' * 4792})))['saved']['tooLarge'], sv(saved=cmv(None, raw=json.dumps({'a': 'é' * 2400}, ensure_ascii=False)))['saved']['tooLarge']], [False, True, True])
    for label, raw in (('YAML that is not JSON', 'domain: orders.example.com\n'), ('a list', '[1, 2]'), ('a string', '"x"')):
        x = sv(inspect_=inspect(file=GOOD), saved=cmv(None, raw=raw))
        check(f'unreadable ({label}): said, the status is saved-problems', (x['status'], x['saved']['unreadable'], x['saved']['tooLarge']), ('saved-problems', True, False))
    for label, vals, why in (('a pattern', {**GOOD, 'domain': 'Orders App'}, 'pattern'), ('a range', {**GOOD, 'replicas': 12}, 'range'), ('an enum', {**GOOD, 'tier': 'huge'}, 'enum'), ('a type', {**GOOD, 'replicas': 'many'}, 'type'),
                             ('a nested pattern', None, None)):
        if vals is None:
            continue
        x = sv(saved=cmv(vals))
        check(f'not valid ({label}): the problem names the path and why, Run is stopped', ([p['why'] for p in x['saved']['problems']], x['blocked'], x['blockedWhy']), ([why], True, 'invalid'))
    x = sv(saved=cmv({**GOOD, 'gone': 1}))
    check('left over: an input this version no longer has is said and does not stop Run', ([(p['pathText'], p['why']) for p in x['saved']['problems']], x['blocked'], x['status']), ([('gone', 'left-over')], False, 'saved-problems'))
    x = sv(saved=cmv({**GOOD, 'database': {**GOOD['database'], 'port': 99999}}))
    check('a value inside a group is checked too, by the schema it was inlined from (the $ref)', [(p['pathText'], p['why']) for p in x['saved']['problems']], [('database.port', 'range')])

    # ---- a credential somebody wrote there another way is never shown
    leaked = {**GOOD, 'database': {**GOOD['database'], 'adminPassword': SECRET, 'token': SECRET, 'keys': [SECRET]}}
    out = st(inspect_=inspect(schema=with_props(**cred)), saved=cmv(leaked))
    check('a credential in the saved values never reaches any output: not the form, not the used values, not the problems',
          SECRET in json.dumps(out), False)
    check('...but it is said, by its path, so the person knows to take it out', sorted(p['pathText'] for p in out['sandboxValues']['saved']['problems'] if p['why'] == 'credential'), ['database.adminPassword', 'database.keys', 'database.token'])
    mutated = FILTER.replace('.format == "password" or .writeOnly == true', '.format == "never" or .writeOnly == "never"')
    check('CONTROL: with the credential rule removed the same input leaks (the check can fail)', (SECRET in json.dumps(jq(mutated, {'username': 'ops-admin', 'groups': ['admins'], 'name': NAME, 'record': REC, 'inspect': inspect(schema=with_props(**cred)), 'sbxValues': cmv(leaked), 'sbxCaps': CAPS, 'approverSettings': SETTINGS}))), True)

    # ---- the form widget: what is sent, and how
    form = W('Form', 'blueprint-sandbox-values-form')
    fs = lambda state: {**state}  # noqa: E731
    first, later = st(), st(saved=cmv(GOOD))
    check('the form is built from the chart\'s schema at run time, and opens on what the test will use (the chart\'s values with what is saved over them)', (tpl(form, first, 'schema') == first['sandboxValues']['form']['schema'], tpl(form, later, 'initialValues') == later['sandboxValues']['form']['initial'], tpl(form, first, 'initialValues')), (True, True, DEFAULTS))
    check('the first save is a POST of the ConfigMap with JSON, the next a merge PATCH', ([r['template']['verb'] for r in form['spec']['resourcesRefsTemplate'] if jq(expr(r['iterator']), first)], [r['template']['verb'] for r in form['spec']['resourcesRefsTemplate'] if jq(expr(r['iterator']), later)],
                                                                                         tpl(form, first, 'actions.rest[0].headers'), tpl(form, later, 'actions.rest[0].headers')),
          (['POST'], ['PATCH'], ['Content-Type: application/json'], ['Content-Type: application/merge-patch+json']))
    check('someone who may not write has no target: nothing can be sent', [jq(expr(r['iterator']), st(groups=('devs',))) for r in form['spec']['resourcesRefsTemplate']], [[], []])
    # ---- the two expressions of the form the checks above did not reach: evaluated over the page state, so the pinned-CRD gate sees the values they build
    check('the form is greyed unless the viewer may write: an approver can type; someone else, an unknown viewer and a platform with no statement see it disabled',
          [tpl(form, x, 'submitDisabled') for x in (first, later, st(groups=('devs',)), st(settings=None), st(caps=None))], [False, False, True, True, True])
    sd = next(e['expression'] for e in form['spec']['widgetDataTemplate'] if e['forPath'] == 'submitDisabled')
    check('CONTROL: with the test turned round an approver is greyed and a stranger is not (the check can fail)', [jq(expr(sd).replace('!= true', '== true'), x) for x in (first, st(groups=('devs',)))], [True, False])
    check('after a save the page returns to this blueprint\'s sandbox step, the name made safe for an address',
          [tpl(form, x, 'actions.rest[0].onSuccessNavigateTo') for x in (first, later)], [f'/blueprints/onboard?name={NAME}&step=sandbox'] * 2)
    check('the target is the records namespace, blueprint-sandbox-values-<name>, by literal namespace', [(r['template']['namespace'], r['template']['name'], r['template']['resource']) for r in form['spec']['resourcesRefsTemplate']],
          [(RECORDS, '${ "blueprint-sandbox-values-" + .name }', 'configmaps')] * 2)

    def body(state, values, over_form=None):
        over = tpl(over_form or form, state, 'actions.rest[0].payloadToOverride')
        b = {}
        for o in over:
            v = o['value']
            b[o['name']] = jq(expr(v), {'json': values}) if v.startswith('${') else v
        return b
    eff = lambda state: state['sandboxValues']['form']['initial']  # noqa: E731
    sent = lambda state, values: json.loads(body(state, values)['data']['values.yaml'])  # noqa: E731
    b1, b2 = body(first, {**DEFAULTS, **GOOD, 'database': {**DEFAULTS['database'], **GOOD['database']}}), body(later, eff(later))
    check('the body: one data key holding what differs from the chart as JSON, the metadata is the name and the namespace only, no resourceVersion on the first save, and NO annotation',
          (json.loads(b1['data']['values.yaml']), b1['metadata'], b1['kind'], b1['apiVersion']), (GOOD, {'name': f'blueprint-sandbox-values-{NAME}', 'namespace': RECORDS}, 'ConfigMap', 'v1'))
    check('a later save carries the resourceVersion that was read, so a save made meanwhile is a 409', b2['metadata'].get('resourceVersion'), '77')
    check('an unchanged form saves nothing but an empty map: today\'s defaults do not become typed values', (sent(first, eff(first)), sent(later, eff(later)) == GOOD), ({}, True))
    check('a value typed that equals the chart\'s own counts as the chart\'s (dropped), one that differs is kept', (sent(first, {**DEFAULTS, 'replicas': 2, 'tier': 'large'}), sent(first, {**DEFAULTS, 'replicas': 3})), ({'tier': 'large'}, {'replicas': 3}))
    check('a group is compared key by key: only the key that differs is kept', sent(first, {**DEFAULTS, 'database': {**DEFAULTS['database'], 'port': 6432}}), {'database': {'port': 6432}})
    sch_l = copy.deepcopy(SCHEMA_OK)
    sch_l['properties']['hosts'] = {'type': 'array', 'items': {'type': 'string'}}
    lst = inspect(schema=sch_l, defaults={**DEFAULTS, 'hosts': ['a.example.com', 'b.example.com']})
    stl = st(inspect_=lst)
    check('a list is compared as a whole and replaces the chart\'s whole list (Helm\'s rule), equal or not', (sent(stl, {**DEFAULTS, 'hosts': ['a.example.com', 'b.example.com']}), sent(stl, {**DEFAULTS, 'hosts': ['a.example.com']}), sent(stl, {**DEFAULTS, 'hosts': []})), ({}, {'hosts': ['a.example.com']}, {'hosts': []}))
    stf = st(inspect_=inspect(file={'domain': 'file.example.com'}))
    check('the base includes the chart\'s own sandbox-values.yaml: a value equal to it is not saved', (sent(stf, {**DEFAULTS, 'domain': 'file.example.com'}), sent(stf, {**DEFAULTS, 'domain': 'mine.example.com'})), ({}, {'domain': 'mine.example.com'}))
    check('text typed stays text: a template-looking value is saved as it was typed, never expanded', sent(first, {**DEFAULTS, 'domain': '{{ .Values.x }}'}), {'domain': '{{ .Values.x }}'})
    # ---- snowplow's own jq. The frontend sends the form's finished payload expressions to snowplow's /jq before the write, and the page's filters run there:
    # a def that used keys_unsorted passed the local jq above and failed in snowplow (the fork has no keys_unsorted): no data on the page, and a save that failed.
    programs = [('filter', FILTER)]
    for label, state in (('first save', first), ('later save', later)):
        for o in tpl(form, state, 'actions.rest[0].payloadToOverride'):
            if str(o['value']).startswith('${'):
                programs.append((f'payload {o["name"]} ({label})', expr(o['value'])))
    check('no program of the page or of its form uses keys_unsorted, which snowplow\'s jq does not have',
          [w for w, pr in programs if 'keys_unsorted' in pr] + [d['metadata']['name'] for d in DOCS.values() if 'keys_unsorted' in json.dumps(d)], [])
    comp = snowplow_compiler()
    if comp is None:
        print('test-blueprint-sandbox-values: snowplow compile SKIPPED (SNOWPLOW_SRC is not set): the static check above still ran')
    else:
        check('snowplow compiles the filter and the form\'s finished payload programs (new values, changed values, unchanged, nested)',
              [(w, comp.compile(pr)) for w, pr in programs if comp.compile(pr) is not None], [])
        check('CONTROL: snowplow refuses keys_unsorted (the check can fail)', comp.compile('{} | keys_unsorted') is not None, True)
    mutd = json.loads(json.dumps(form))
    for t in mutd['spec']['widgetDataTemplate']:
        if t['forPath'] == 'actions.rest[0].payloadToOverride':
            t['expression'] = t['expression'].replace('if . == $b then empty', 'if false then empty')
    check('CONTROL: without the comparison every default is saved as typed (the check can fail)', json.loads(body(first, eff(first), mutd)['data']['values.yaml']) == DEFAULTS, True)
    mut = json.loads(json.dumps(form))
    for t in mut['spec']['widgetDataTemplate']:
        if t['forPath'] == 'actions.rest[0].payloadToOverride':
            t['expression'] = t['expression'].replace('resourceVersion: $w.resourceVersion', 'x: 1')
    check('CONTROL: without the resourceVersion the later save is not conditional (the check can fail)', 'resourceVersion' in json.dumps(body(later, eff(later), mut)['metadata']), False)
    cases_all = form['spec']['widgetData']['actions']['rest'][0]['errorMessageCases']
    P = 'app.blueprint-onboarding.sandbox-values.'

    def says(cases, response, status=None):
        for c in cases:
            if 'status' in c and c['status'] != str(status):
                continue
            if 'when' in c and jq(expr(c['when']), {'response': response, 'json': {}}) is not True:
                continue
            return c['key'][len(P):]
        return None
    pfx = 'blueprint-sandbox-values['
    refusals = {'credential': f'{pfx}credential]: orders-api: database.token looks like a credential; use the name of a Secret.',
                'oversize': f'{pfx}oversize]: orders-api: too big', 'not-plain-yaml': f'{pfx}not-plain-yaml]: x', 'not-a-map': f'{pfx}not-a-map]: x', 'too-deep': f'{pfx}too-deep]: x', 'no-record': f'{pfx}no-record]: x', 'not-approver': f'{pfx}not-approver]: x',
                'name': f'{pfx}name]: x', 'shape': f'{pfx}shape]: x', 'stamp-forged': f'{pfx}stamp-forged]: x'}
    want = {'credential': 'error-credential', 'oversize': 'error-oversize', 'not-plain-yaml': 'error-not-plain-yaml', 'not-a-map': 'error-not-yaml', 'too-deep': 'error-too-deep', 'no-record': 'error-no-record', 'not-approver': 'error-forbidden', 'name': 'error-shape', 'shape': 'error-shape', 'stamp-forged': 'error-shape'}
    for code, text in refusals.items():
        check(f'a refusal by code ({code}) is said by its own message, in any status, whether the response is a Status object or text', [says(cases_all, {'kind': 'Status', 'code': c, 'message': 'Policy krateo-sandbox-values failed: ' + text}, c) for c in (403, 422, 400)] + [says(cases_all, 'admission webhook denied: ' + text, 403)], [want[code]] * 4)
    stepup = 'krateo:step-up-required acr=gold capability=blueprint.sandbox-values.write; Changing the values a blueprint is tested with'
    check('a step-up refusal is never caught by a case of ours (the portal\'s own flow answers it), whatever its status or shape', [says(c, r, st_) for c in (cases_all, W('Button', 'blueprint-sandbox-values-clear')['spec']['widgetData']['actions']['rest'][0]['errorMessageCases']) for r in (stepup, {'kind': 'Status', 'message': stepup}) for st_ in (403, 422)], [None] * 8)
    check('status cases come after the codes: a bare 409 is "changed", a bare 403 is "forbidden", a bare 422 is "invalid"', [says(cases_all, {'message': 'x'}, c) for c in (409, 403, 422, 500)], ['error-changed', 'error-forbidden', 'error-invalid', None])
    check('the refusal sentence is never shown: no case carries the response text, and the only param is the size limit', [list((c.get('params') or {}).keys()) for c in cases_all if c.get('params')], [['limit']])
    check('the form says, above its fields, where the values are kept and never to type a password', 'password' in form['spec']['widgetData']['notice'] and bool(form['spec']['widgetData']['noticeKey']), True)

    # ---- what is put in the page: only the fields the form offers, never a password of the chart's own file, and a limit
    pw_file = {'domain': 'f.example.com', 'database': {'adminPassword': SECRET, 'host': 'h.example.internal'}, 'notOffered': SECRET, 'creds': {'a': SECRET}}
    sch_pw = with_props(adminPassword={'type': 'string', 'format': 'password'}, creds={'type': 'object', 'additionalProperties': {'type': 'string', 'format': 'password'}})
    sp = st(inspect_=inspect(schema=sch_pw, file=pw_file, defaults={**DEFAULTS, 'database': {**DEFAULTS['database'], 'adminPassword': SECRET}, 'alsoNotOffered': 1}), saved=cmv(GOOD))
    everything = json.dumps([sp, [tpl(form, sp, p) for p in ('schema', 'initialValues', 'actions.rest[0].payloadToOverride')]] + [tpl(W('Descriptions', n), sp, 'items') for n in ('blueprint-sandbox-values-missing', 'blueprint-sandbox-values-locked', 'blueprint-sandbox-values-used')])
    check('a password in the chart\'s own file or defaults never reaches the page: not the state, the form\'s schema, its initial values, the payload expression, nor the lists', SECRET in everything, False)
    check('the base holds only the fields the form offers: a key of the file or defaults that the schema does not have is not in it', ('notOffered' in sp['sandboxValues']['form']['base'], 'alsoNotOffered' in sp['sandboxValues']['form']['base'], sorted(sp['sandboxValues']['form']['base']), 'adminPassword' in json.dumps(sp['sandboxValues']['form']['base'])), (False, False, ['database', 'domain', 'replicas', 'tier'], False))
    check('CONTROL: without the filter by what the form offers the stray key is in the base (the check can fail)', 'alsoNotOffered' in json.dumps(jq(FILTER.replace(' | svKeep($form.schema)', '').replace(' | svKeep($form.schema))) end), base:', ' end), base:'), {'username': 'ops-admin', 'groups': ['admins'], 'name': NAME, 'record': REC, 'inspect': inspect(schema=sch_pw, defaults={**DEFAULTS, 'alsoNotOffered': 1}), 'sbxCaps': CAPS, 'approverSettings': SETTINGS})['sandboxValues']['form']['base']), True)
    big = {**DEFAULTS, 'blob': 'x' * 70000}
    sch_big = copy.deepcopy(SCHEMA_OK)
    sch_big['properties']['blob'] = {'type': 'string'}
    tb = sv(inspect_=inspect(schema=sch_big, defaults=big))
    check('a base over 65,536 bytes: the form is not offered, nothing of it is put in the page, the page says why and points to the chart\'s file, Run is stopped as "only the file can give it"',
          (tb['form']['tooBig'], tb['can']['write'], tb['form']['base'], tb['form']['initial'], tb['status'], tb['blockedWhy'], tpl(W('Paragraph', 'blueprint-sandbox-values-note'), st(inspect_=inspect(schema=sch_big, defaults=big)), 'textKey')),
          (True, False, {}, {}, 'needs-file', 'needs-file', 'app.blueprint-onboarding.sandbox-values.why-too-big'))
    check('a base under the limit is offered', sv(inspect_=inspect(schema=sch_big, defaults={**DEFAULTS, 'blob': 'x' * 60000}))['form']['tooBig'], False)

    # ---- clear
    clear = W('Button', 'blueprint-sandbox-values-clear')
    act = clear['spec']['widgetData']['actions']['rest'][0]
    check('clear is a merge PATCH that writes an empty document into the one key, with the resourceVersion that was read, after a confirmation (no delete right), and says a 409 and a refusal by code',
          (act['headers'], tpl(clear, later, 'actions.rest[0].payload'), act['requireConfirmation'], bool(act['confirmation']['title']) and bool(act['confirmation']['message']), [c.get('status', c.get('key')[len(P):]) for c in act['errorMessageCases']], clear['spec']['resourcesRefsTemplate'][0]['template']['verb']),
          (['Content-Type: application/merge-patch+json'], {'metadata': {'resourceVersion': '77'}, 'data': {'values.yaml': ''}}, True, True, ['error-forbidden', '403', '404', '409'], 'PATCH'))
    check('clear says the refusal codes like the form', [says(act['errorMessageCases'], pfx + 'not-approver]: x', 403)], ['error-forbidden'])
    check('after a clear the platform counts the empty document as none: nothing is saved, the form opens on the chart\'s values, Clear is no longer offered, and the next save is a PATCH',
          (lambda x: (x['saved']['present'], x['form']['initial'], x['can']['clear'], x['write']['exists'], x['status']))(sv(saved=cmv(None, raw=''))), (False, DEFAULTS, False, True, 'needs'))
    check('after a Save or a Clear the page navigates back to this step (the step shows the new state without a reload)', (tpl(form, later, 'actions.rest[0].onSuccessNavigateTo'), tpl(clear, later, 'actions.rest[0].onSuccessNavigateTo')), (f'/blueprints/onboard?name={NAME}&step=sandbox',) * 2)
    check('a document that is not JSON is shown as unreadable, and says the test still uses it if it is valid YAML', ('still uses them if they are valid YAML' in json.dumps(tpl(W('Alert', 'blueprint-sandbox-values-status'), st(inspect_=inspect(file=GOOD), saved=cmv(None, raw='domain: a\n')), 'rowItems')), ), (True,))
    check('clear has a target only for an approver with values saved and the statement present', [bool(jq(expr(clear['spec']['resourcesRefsTemplate'][0]['iterator']), x)) for x in (later, first, st(saved=cmv(GOOD), groups=('devs',)), st(saved=cmv(GOOD), caps=None))], [True, False, False, False])
    check('clear reloads this step', tpl(clear, later, 'actions.rest[0].onSuccessNavigateTo'), f'/blueprints/onboard?name={NAME}&step=sandbox')
    check('the writes of this panel are a POST and a PATCH of one ConfigMap by name, so the admins\' records role (create, patch) already covers them and no delete is granted', sorted({r['template']['verb'] for w in (form, clear) for r in w['spec']['resourcesRefsTemplate']}), ['PATCH', 'POST'])

    # ---- the panel: which widget is placed, and what each says
    box, status = W('Flex', 'blueprint-sandbox-values-box'), W('Alert', 'blueprint-sandbox-values-status')
    placed = lambda state: [i['resourceRefId'].replace('blueprint-sandbox-values-', '') for i in tpl(box, state, 'items')]  # noqa: E731
    check('S1: the status, the missing list, the buttons and where the values are kept, then the other way (the file)', placed(first), ['status', 'missing', 'buttons', 'policy', 'file'])
    check('S4: the status, the values the test will use, the buttons and where they are kept; no "or the file" line', placed(later), ['status', 'used', 'more', 'buttons', 'policy'])
    check('a required input only the file can give (needs-file): the notice already says where, so "or give them in the chart" is not said again (the file is necessary, not an alternative)', placed(st(inspect_=inspect(schema=sch))), ['status', 'missing', 'buttons', 'policy'])
    check('no optional locked input: no list of them (a required one is in the missing list)', 'locked' in placed(st(inspect_=inspect(schema=sch))), False)
    check('credentials and choices add the list the form does not take', placed(st(inspect_=inspect(schema=with_props(**cred)))), ['status', 'missing', 'locked', 'buttons', 'policy', 'file'])
    check('the platform does not read saved values: neither the line about where they are kept nor "or give them in the chart" (the file is the only way, the notice says so), and the reason the buttons are off is said instead', placed(st(caps=None)), ['status', 'missing', 'buttons', 'note'])
    check('nothing to say: nothing is drawn', [placed(st(inspect_=inspect(file=GOOD))), placed(st(inspect_=None))], [[], []])
    keys = lambda state: (tpl(status, state, 'type'), tpl(status, state, 'titleKey'), tpl(status, state, 'descriptionKey'))  # noqa: E731
    check('the alert: warning for needs, the plural title with the count, the file for no runner and for a required credential; success for saved; warning for problems',
          [keys(first), keys(st(caps=None)), keys(st(inspect_=inspect(schema=sch))), keys(later), keys(st(saved=cmv({**GOOD, 'replicas': 12})))],
          [('warning', 'app.blueprint-onboarding.sandbox-values.title-needs', 'app.blueprint-onboarding.sandbox-values.needs'), ('warning', 'app.blueprint-onboarding.sandbox-values.title-needs', 'app.blueprint-onboarding.sandbox-values.needs-no-runner'),
           ('warning', 'app.blueprint-onboarding.sandbox-values.title-needs-file', 'app.blueprint-onboarding.sandbox-values.needs-file'), ('success', 'app.blueprint-onboarding.sandbox-values.title-saved', 'app.blueprint-onboarding.sandbox-values.saved-when'),
           ('warning', 'app.blueprint-onboarding.sandbox-values.title-problems', 'app.blueprint-onboarding.sandbox-values.problems')])
    check('the alert\'s count and words are params, and the stale line names both versions', (tpl(status, first, 'titleParams'), tpl(status, later, 'descriptionParams')['by'], tpl(status, st(saved=cmv({**GOOD, 'replicas': 12})), 'descriptionParams')),
          ({'n': 3}, 'ops-admin', {'what': 'orders-api 0.4.2', 'by': 'ops-admin', 'at': '{ago:2026-12-21T10:00:00Z}'}))
    rows = lambda state: [(r['textKey'].rsplit('.', 1)[1], (r.get('textParams') or {}).get('path') or (r.get('textParams') or {}).get('bytes')) for r in tpl(status, state, 'rowItems')]  # noqa: E731
    check('the problems are lines of the alert, each with its own key and its path', rows(st(saved=cmv({**GOOD, 'domain': 'Orders App', 'gone': 1}))), [('problem-pattern', 'domain'), ('problem-left-over', 'gone')])
    check('too large and unreadable are lines too, with the size', (rows(st(saved=cmv(None, raw=json.dumps({'a': 'x' * 5000}))))[0][0], rows(st(saved=cmv(None, raw='a: b')))[0][0]), ('problem-too-large', 'problem-unreadable'))
    missing = tpl(W('Descriptions', 'blueprint-sandbox-values-missing'), first, 'items')
    check('the missing list: the path as a catalog label (its own words only {path}), the schema\'s words as the value, "No default" when it says none',
          ([(r['label'], r['labelKey'], r['labelParams']['path'], r['value']) for r in missing][:2], [r['value'] for r in tpl(W('Descriptions', 'blueprint-sandbox-values-missing'), st(inspect_=inspect(schema=with_props(host={'type': 'string'}))), 'items')][:1]),
          ([('database.host', 'app.blueprint-onboarding.sandbox-values.row-path', 'database.host', 'Host of the database the app connects to.'), ('database.passwordSecret.name', 'app.blueprint-onboarding.sandbox-values.row-path', 'database.passwordSecret.name', 'Name of the Secret that holds the password')], ['No default']))
    nodesc = jq(expr(W('Descriptions', 'blueprint-sandbox-values-missing')['spec']['widgetDataTemplate'][0]['expression']), {'sandboxValues': {'needs': [{'path': ['a'], 'text': '', 'locked': ''}]}})
    check('an input the schema does not describe says "No default", by key', (nodesc[0]['value'], nodesc[0]['valueKey']), ('No default', 'app.blueprint-onboarding.sandbox-values.no-default'))
    lk = tpl(W('Descriptions', 'blueprint-sandbox-values-locked'), st(inspect_=inspect(schema=sch)), 'items')
    check('a REQUIRED credential is a missing value, not an optional one: it is in the missing list (counted in the alert, with the note that only the file can give it) and not in the optional list', ([r['label'] for r in lk], 'database.adminPassword' in [r['label'] for r in tpl(W('Descriptions', 'blueprint-sandbox-values-missing'), st(inspect_=inspect(schema=sch)), 'items')], sv(inspect_=inspect(schema=sch))['needsCount']), ([], True, 4))
    mixed = tpl(W('Descriptions', 'blueprint-sandbox-values-locked'), st(inspect_=inspect(schema={**sch, 'properties': {**sch['properties'], 'database': {**sch['properties']['database'], 'properties': {**sch['properties']['database']['properties'], 'tokenOpt': {'type': 'string', 'writeOnly': True}}}}})), 'items')
    check('an optional one beside it is listed under "Optional, only in the chart\'s file" with its own count', ([r['label'] for r in mixed], [r['sectionParams']['count'] for r in mixed], mixed[0]['section']), (['database.tokenOpt'], [1], 'Optional, only in the chart’s file'))
    used = tpl(W('Descriptions', 'blueprint-sandbox-values-used'), later, 'items')
    check('the values the test will use: each value with its source (who and when are in the notice, not here)',
          [(r['label'], r['note']) for r in used],
          [('database.host', 'Typed here'), ('database.passwordSecret.name', 'Typed here'), ('domain', 'Typed here')])
    more = W('Paragraph', 'blueprint-sandbox-values-more')
    check('the defaults are one line below the list, counted, never listed', (tpl(more, later, 'textParams'), more['spec']['widgetData']['textKey']),
          ({'n': 3}, 'app.blueprint-onboarding.sandbox-values.more-line'))
    saved_notice = tpl(status, later, 'descriptionParams')
    check('the notice says who and when: the key that carries the time, and the time as a token the page writes in the viewer\'s words',
          (tpl(status, later, 'descriptionKey'), saved_notice['by'], saved_notice['at']), ('app.blueprint-onboarding.sandbox-values.saved-when', 'ops-admin', '{ago:2026-12-21T10:00:00Z}'))
    lk3 = tpl(W('Descriptions', 'blueprint-sandbox-values-locked'), st(inspect_=inspect(schema=with_props(**cred))), 'items')
    check('what the form does not take has a heading of its own with its count, and says where it goes', ({r['sectionKey'] for r in lk3}, {r['sectionParams']['count'] for r in lk3}), ({'app.blueprint-onboarding.sandbox-values.locked-section'}, {len(lk3)}))
    check('no row of these lists carries an empty key (the CRD would refuse it)', [k for r in missing + lk + used for k, v in r.items() if v == ''], [])
    check('a value is shown cut at 60 characters', len(tpl(W('Descriptions', 'blueprint-sandbox-values-used'), st(saved=cmv({**GOOD, 'domain': 'a' * 200 + '.example.com'}), inspect_=inspect(schema={**SCHEMA_OK, 'properties': {**SCHEMA_OK['properties'], 'domain': {'type': 'string'}}})), 'items')[2]['value']) <= 60, True)

    # ---- the buttons and the reasons
    bt = W('Flex', 'blueprint-sandbox-values-buttons')
    pick = lambda state: [i['resourceRefId'].replace('blueprint-sandbox-values-', '') for i in tpl(bt, state, 'items')]  # noqa: E731
    check('S1: Set test values and no Clear; S4: Change values and Clear', (pick(first), pick(later)), (['set'], ['change', 'clear']))
    check('S5: someone who may not: the same buttons, each its disabled twin, never hidden', (pick(st(groups=('devs',))), pick(st(groups=('devs',), saved=cmv(GOOD))), pick(st(caps=None))), (['set-off'], ['change-off', 'clear-off'], ['set-off']))
    check('the disabled twins have no action and are disabled', [(W('Button', n)['spec']['widgetData']['disabled'], W('Button', n)['spec']['widgetData']['clickActionId']) for n in ('blueprint-sandbox-values-set-off', 'blueprint-sandbox-values-change-off', 'blueprint-sandbox-values-clear-off')], [(True, 'none')] * 3)
    act_box = W('Flex', 'blueprint-sandbox-values-box')
    check('the reason is said only when the buttons are disabled for a reason the viewer can act on', [[i['resourceRefId'] for i in tpl(act_box, x, 'items') if i['resourceRefId'] in ('blueprint-sandbox-values-buttons', 'blueprint-sandbox-values-note')] for x in (first, st(groups=('devs',)))],
          [['blueprint-sandbox-values-buttons'], ['blueprint-sandbox-values-buttons', 'blueprint-sandbox-values-note']])
    note = W('Paragraph', 'blueprint-sandbox-values-note')
    check('the reasons, by key: not an approver, the platform does not read them', [tpl(note, x, 'textKey') for x in (st(groups=('devs',)), st(caps=None, groups=('admins',)))], ['app.blueprint-onboarding.sandbox-values.why-need-approver', 'app.blueprint-onboarding.sandbox-values.why-no-runner'])
    check('the drawer opens the form, and the form is in the Button\'s own refs', (W('Button', 'blueprint-sandbox-values-set')['spec']['widgetData']['actions']['openDrawer'][0]['resourceRefId'], W('Button', 'blueprint-sandbox-values-set')['spec']['resourcesRefs']['items'][0]['name']), ('form', 'blueprint-sandbox-values-form'))

    # ---- a refused read of the saved values: said, and never an empty form that could be saved over what is there
    refused = {c: st(extra={'sbxValuesError': [{'code': c, 'message': 'x'}]}) for c in (403, 500)}
    gone = st(extra={'sbxValuesError': [{'code': 404, 'message': 'not found'}]})
    check('a refused read (403, or any code but 404) is its own status, and a 404 is still nothing saved (the default state needs inputs, as without the error)',
          ([refused[c]['sandboxValues']['status'] for c in refused], gone['sandboxValues']['status'], gone['sandboxValues']['refused']), (['read-refused'] * 2, 'needs', False))
    check('refused: neither Save nor Clear is offered (the form cannot be saved over values that are there), and Run is not blocked by what is not known',
          [(refused[c]['sandboxValues']['can'], refused[c]['sandboxValues']['blocked']) for c in refused], [({'write': False, 'clear': False}, False)] * 2)
    check('refused: the same stop with values saved, and the refused read does not hide the answer for a person who may read them (a read that worked)',
          (st(saved=cmv(GOOD), extra={'sbxValuesError': [{'code': 403}]})['sandboxValues']['status'], st(saved=cmv(GOOD))['sandboxValues']['can']['clear']), ('saved', True))
    rs = refused[403]
    refused_alert = W('Alert', 'blueprint-sandbox-values-refused')['spec']
    check('refused: one alert whose title is the sentence, by key, with no description and nothing computed; the box places it, the buttons and the policy, not the status alert, the note or the values',
          (refused_alert['widgetData'].get('titleKey'), 'description' in refused_alert['widgetData'], refused_alert.get('widgetDataTemplate'), 'apiRef' in refused_alert,
           [i['resourceRefId'] for i in tpl(W('Flex', 'blueprint-sandbox-values-box'), rs, 'items')]),
          ('app.blueprint-onboarding.sandbox-values.read-refused', False, None, False,
           ['blueprint-sandbox-values-refused', 'blueprint-sandbox-values-buttons', 'blueprint-sandbox-values-policy']))
    check('the box can place the refused alert: it is among its refs and its allowed kinds',
          ('blueprint-sandbox-values-refused' in [r['id'] for r in W('Flex', 'blueprint-sandbox-values-box')['spec']['resourcesRefs']['items']], 'alerts' in W('Flex', 'blueprint-sandbox-values-box')['spec']['widgetData']['allowedResources']), (True, True))
    # the order of the lists: the same in every state (by path), whatever order the answers came in
    chart_order = st(saved=cmv({'domain': 'orders.example.com', 'database': {'host': 'h', 'passwordSecret': {'name': 'n'}}}))['sandboxValues']['used']['items']
    check('the values the test uses are listed by path, the same order as the inputs that are missing',
          ([i['path'] for i in chart_order], [n['path'] for n in first['sandboxValues']['needs']]), (sorted(i['path'] for i in chart_order), sorted(n['path'] for n in first['sandboxValues']['needs'])))
    check('when inputs are missing: the main way (the buttons, the policy) comes first, and "or give them in the chart" after it',
          [i['resourceRefId'] for i in tpl(W('Flex', 'blueprint-sandbox-values-box'), first, 'items')][-3:], ['blueprint-sandbox-values-buttons', 'blueprint-sandbox-values-policy', 'blueprint-sandbox-values-file'])

    # ---- Run: stopped by the values, never by a guess
    gate, blocked_note = W('Flex', 'blueprint-sandbox-run-gated'), W('Paragraph', 'blueprint-sandbox-run-blocked')
    gp = lambda state: [i['resourceRefId'] for i in tpl(gate, state, 'items')]  # noqa: E731
    check('Run: the live box when nothing stops it, the disabled one with the reason when the values do', (gp(first), gp(later), gp(st(inspect_=inspect(file=GOOD))), gp(st(inspect_=None)), gp(st(saved=cmv({**GOOD, 'replicas': 12})))),
          (['blueprint-sandbox-run-blocked-box'], ['blueprint-sandbox-run-box'], ['blueprint-sandbox-run-box'], ['blueprint-sandbox-run-box'], ['blueprint-sandbox-run-blocked-box']))
    check('the reasons for a stopped Run, by key', [tpl(blocked_note, x, 'textKey').rsplit('.', 1)[1] for x in (first, st(caps=None), st(inspect_=inspect(schema=sch)), st(saved=cmv({**GOOD, 'replicas': 12})))], ['run-needs', 'run-needs-no-runner', 'run-needs-file', 'run-invalid'])
    check('the disabled Run is the existing disabled Run, and the live one is the existing live Run', ([r['id'] for r in W('Flex', 'blueprint-sandbox-run-blocked-box')['spec']['resourcesRefs']['items']], W('Flex', 'blueprint-sandbox-run-blocked-box')['spec']['widgetData']['items'][0]['resourceRefId']), (['blueprint-sandbox-run-off', 'blueprint-sandbox-run-blocked'], 'blueprint-sandbox-run-off'))

    # ---- the card: the panel and the gated Run while no run is in flight; the live actions while one is
    card = W('Card', 'blueprint-onboard-sandbox')
    ph = lambda phase, **kw: [i['resourceRefId'] for i in tpl(card, {'sandbox': {'phase': phase, 'next': kw.get('next', False), 'kind': kw.get('kind', ''), 'alert': None, 'reason': ''}, 'name': NAME}, 'items')]  # noqa: E731
    check('none, done and expired place the values panel and the gated Run; requested, running and unread keep the live actions (which follow the run)',
          [[x for x in ph(p) if x in ('blueprint-sandbox-values-box', 'blueprint-sandbox-run-gated', 'blueprint-sandbox-actions')] for p in ('none', 'done', 'expired', 'queued', 'running', 'unread', 'unavailable')],
          [['blueprint-sandbox-values-box', 'blueprint-sandbox-run-gated']] * 3 + [['blueprint-sandbox-actions']] * 4)
    check('after a pass, Continue to Approve is still placed, and only then', ('blueprint-sandbox-continue-box' in ph('done', next=True), 'blueprint-sandbox-continue-box' in ph('done', next=False), 'blueprint-sandbox-continue-box' in ph('none')), (True, False, False))
    check('the card refs hold what it places', sorted({i['resourceRefId'] for p in ('none', 'done', 'queued') for i in tpl(card, {'sandbox': {'phase': p, 'next': True, 'kind': 'passed', 'alert': None, 'reason': ''}, 'name': NAME}, 'items')} - {i['id'] for i in card['spec']['resourcesRefs']['items']}), [])

    # ---- the generic words: a keyed field is not computed twice
    for kind, name in (('Alert', 'blueprint-sandbox-values-status'), ('Paragraph', 'blueprint-sandbox-values-note'), ('Paragraph', 'blueprint-sandbox-run-blocked'), ('Button', 'blueprint-sandbox-values-set')):
        d = W(kind, name)
        fp = {t['forPath'] for t in d['spec'].get('widgetDataTemplate', [])}
        check(f'{name}: no keyed field is a forPath (the key would replace the computed text)', sorted(p for p in fp if p in ('title', 'description', 'text', 'label')), [])
    check('the credential promise is on the page: the form\'s notice, the policy paragraph and the alert about a saved credential', ('password' in W('Paragraph', 'blueprint-sandbox-values-policy')['spec']['widgetData']['text'], 'password' in form['spec']['widgetData']['notice']), (True, True))

    # ---- onboarding.sandboxValuesNamespace: where the saved values are kept. Unset = the records namespace, exactly as before; set = every read and write uses it.
    RECNS, OTHERNS = 'krateo-blueprint-records', 'bp-values-ns'
    r_unset, r_empty, r_same, r_other = render_raw(), render_raw('--set', 'sandboxValuesNamespace='), render_raw('--set', f'sandboxValuesNamespace={RECNS}'), render_raw('--set', f'sandboxValuesNamespace={OTHERNS}')
    check('unset renders byte for byte what an empty value and the records namespace itself render', (r_unset == r_empty, r_unset == r_same), (True, True))
    SHAPE = {'read': 3, 'write': 3, 'state': 1}

    def where(text):
        f = values_namespaces(text)
        return {k: (len(v), sorted(set(v))) for k, v in f.items()}
    check('unset: the 3 read paths, the 3 write templates and the state\'s write namespace all name the records namespace', where(r_unset), {k: (n, [RECNS]) for k, n in SHAPE.items()})
    check('set: every read and every write names the other namespace, none stays in the records namespace', where(r_other), {k: (n, [OTHERNS]) for k, n in SHAPE.items()})
    check('set: only the saved-values ConfigMap moves; the records are still read from the records namespace',
          (f'/namespaces/{RECNS}/configmaps/blueprint-record-' in r_other, f'/namespaces/{OTHERNS}/configmaps/blueprint-record-' in r_other), (True, False))
    # CONTROL: the check does fail when one place is left behind (a read that keeps the records namespace)
    broken = r_other.replace(f'/namespaces/{OTHERNS}/configmaps/blueprint-sandbox-values-', f'/namespaces/{RECNS}/configmaps/blueprint-sandbox-values-', 1)
    check('control: a render with one read left in the records namespace is caught', where(broken) == {k: (n, [OTHERNS]) for k, n in SHAPE.items()}, False)

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-sandbox-values: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
