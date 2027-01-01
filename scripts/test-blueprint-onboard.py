#!/usr/bin/env python3
"""/blueprints/onboard, step 1 (Register), over the chart's OWN jq. Admin-only; resolves a chart's digest through the render service.

WHAT IT PINS, because each is a way the page could mislead or register something it should not:
  - The blueprint is named after the chart URL's last segment (tag stripped) and must be a lowercase DNS-style name.
  - The PIN's digest comes ONLY from the render service's answer, never from what was typed. No digest, no pin: the chart is not registered.
  - A chart that cannot be resolved is data: it stays in step 1 and nothing is registered. A private registry is named as unsupported
    (the render service pulls anonymously) and the service's own words are shown verbatim in the details.
  - Only an OCI reference with a plain version is sent to the render service, only when there is no record yet (a registered blueprint is
    not pulled again on every view).
  - Register writes the record `blueprint-record-<name>` in the records namespace, a POST of a ConfigMap carrying chart.url, chart.version,
    chart.digest and registered.by; `registered.by` is the caller's username EXACTLY as the dict gave it (no trimming, no case change) because
    the rollout guard compares it with the admission user. `registered.at` is stamped at click time. Register is offered only for a resolved chart
    and a caller with a username; the page offers nothing it cannot back (no Continue to validate: step 2 does not exist yet).
  - The page is admin-only by RBAC (own namespace, the admins group is the only reader).
WHAT THIS CANNOT TEST: the render service, the apiserver, the record guard, and how the frontend draws a Form with no field.

FOR A LIVE RENDER (what to type into /blueprints/onboard; both are published publicly, anonymous pull verified 2026-12-03):
  oci://ghcr.io/krateo-blueprints/charts/fixture-valid-blueprint, version 0.2.88
      closed schema (`message` string required, `replicas` integer >= 1), valid defaults, renders one ConfigMap: Register pins its digest; Validate passes.
  oci://ghcr.io/krateo-blueprints/charts/fixture-invalid-defaults, version 0.2.88
      defaults omit `message` and set `replicas: 0`, so the render fails with `missing property 'message'` and `minimum: got 0, want 1`:
      Register still pins it (it resolves); Validate shows both errors verbatim and offers no Validate button.
  A private registry, or a version that does not exist, is the failure frame of step 1.
Usage: test-blueprint-onboard.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import copy
import itertools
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
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(helm_args=()):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(os.path.join(REPO, 'helm', 'blueprint-onboarding-page'), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'rel', dst, *helm_args], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(done.stdout) if d}


def at(d, *path):
    """d[path...] or None: a missing piece is a failed assertion, never a crash."""
    for k in path:
        d = d.get(k) if isinstance(d, dict) else None
    return d


def jq(program, data):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


def expr(e):
    e = e.strip()
    assert e.startswith('${') and e.endswith('}'), e
    return e[2:-1]


def tpl(doc, data, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path:
            return jq(expr(t['expression']), data)
    raise KeyError(path)


DOCS = render()
RA = DOCS[('RESTAction', 'blueprint-onboard-state')]
RR = DOCS[('RESTAction', 'blueprint-onboard-render')]   # the same state plus the three render-service calls
STAGES = {s['name']: s for s in RR['spec']['api']}    # every stage: the GETs and the three POSTs
URL = 'oci://registry.example.com/charts/blueprint-a'
DIGEST = 'sha256:' + '4f6c0b7e' * 8
RECORDS = 'krateo-blueprint-records'


def state(extras=None, resolve=None, record=None, resolve_error=None, username='admin-a', may=True):
    d = dict(extras or {})
    d['username'] = username
    # mayDecide: the access stage that asks whether the caller may PATCH the onboarding records (the right of an approver); a caller without it, or with no answer, never gets the rejecter's name
    d['mayDecide'] = {'allowed': True, 'evaluated': True} if may is True else ({'allowed': False, 'evaluated': True} if may is False else may)
    if record is not None:
        d['record'] = record
    if resolve is not None:
        d['resolve'] = resolve
    if resolve_error is not None:
        d['resolveError'] = resolve_error
    return jq(RR['spec']['filter'], d)


def record(name='blueprint-a', digest=DIGEST):
    return {'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-record-{name}', 'namespace': RECORDS},
            'data': {'chart.url': URL, 'chart.version': '0.3.1', 'chart.digest': digest, 'registered.by': 'admin-a', 'registered.at': '2026-12-03T14:02:00Z', 'chart.by': 'admin-a', 'chart.at': '2026-12-03T14:02:00Z'}}


OK = {'metadata': {'name': 'blueprint-a', 'version': '0.3.1', 'annotations': {}}, 'values': {}, 'valuesSchema': {'type': 'object'}, 'sandboxValuesStatus': 'none', 'digest': DIGEST}   # what POST /inspect answers
RENDERED = {'objects': [{'kind': 'ConfigMap'}], 'valuesSchema': {'type': 'object'}, 'digest': DIGEST}   # what POST /render answers


def built_register(form, st, checked):
    """The request body Register sends: the action payload, then each override in order, as the browser applies them (the form's values are `.json`)."""
    import copy
    payload = copy.deepcopy(tpl(form, st, 'actions.rest[0].payload'))
    over = copy.deepcopy(form['spec']['widgetData']['actions']['rest'][0]['payloadToOverride'])
    over[0]['value'] = tpl(form, st, 'actions.rest[0].payloadToOverride[0].value')
    for o in over:
        v = o['value']
        val = jq(expr(v), {'json': {'contractV2': checked}}) if isinstance(v, str) and v.startswith('${') else v
        m = re.fullmatch(r'data\["(.+)"\]', o['name'])
        if o['name'] == 'data':
            payload['data'] = val
        elif m:
            payload['data'][m.group(1)] = val
        else:
            raise AssertionError(o['name'])
    return payload



# --- which RESTAction a widget reads: by evidence. `blueprint-onboard-state` has the Kubernetes GETs only, so snowplow can store its result and push it to an open page;
# `blueprint-onboard-render` adds the three render-service POSTs. A widget may read the first only if nothing it resolves depends on a render result.
# The keys the three render stages leave in the dict: their answers and the errors under their errorKeys.
RENDER_KEYS = ('resolve', 'resolveError', 'resolveUpdate', 'resolveUpdateError', 'validateInspect', 'validateInspectError', 'validate', 'validateError')

def jq_many(program, inputs):
    """One jq process for a whole list of inputs; an input that errors answers {"__error": message} so the lists stay aligned."""
    if not inputs:
        return []
    prog = 'def now: 1700000000; def __f: ' + program + '; try __f catch {"__error": .}'
    p = subprocess.run(_jqprog.argv(JQ, prog), input='\n'.join(json.dumps(i) for i in inputs), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    out = [json.loads(l) for l in p.stdout.splitlines()]
    assert len(out) == len(inputs), (len(out), len(inputs))
    return out

def expressions(o):
    if isinstance(o, str):
        e = o.strip()
        if e.startswith('${') and e.endswith('}'):
            yield e[2:-1]
    elif isinstance(o, dict):
        for v in o.values():
            yield from expressions(v)
    elif isinstance(o, list):
        for v in o:
            yield from expressions(v)

def split_inputs():
    SBX = {'sandboxValuesStatus': 'present', 'sandboxValues': {'a': 1}, 'digest': DIGEST}
    rec = record()
    done = record(); done['data'].update({'validated.version': '0.3.1', 'validated.digest': DIGEST, 'validated.at': '2026-12-03T15:00:00Z', 'validated.by': 'admin-a'})
    appr = copy.deepcopy(done); appr['data'].update({'approved.version': '0.3.1', 'approved.digest': DIGEST, 'approved.by': 'admin-b', 'approved.at': '2026-12-03T16:30:00Z', 'approved.metering': 'adapter', 'approved.usage': '[]'})
    optin = copy.deepcopy(done); optin['data']['contract.version'] = 'v2'
    optin2 = copy.deepcopy(appr); optin2['data']['contract.version'] = 'v2'
    other = copy.deepcopy(done); other['data']['chart.by'] = 'someone-else'
    cm = lambda d: {'apiVersion': 'v1', 'kind': 'ConfigMap', 'data': d}  # noqa: E731
    D, passed = DIGEST, 'Passed;run1;2026-12-03T16:05:00Z'
    rolls = [None, cm({'blueprint-a.last-test': passed, 'blueprint-a.tested-digest': D}), cm({'blueprint-a.last-test': passed, 'blueprint-a.tested-digest': D, 'blueprint-a.tested-contract': 'v2'}),
             cm({'blueprint-a.last-test': 'Failed;run1;2026-12-03T16:05:00Z;preflight:digest-moved', 'blueprint-a.tested-digest': D}),
             cm({'blueprint-a.last-test': 'Failed;run1;2026-12-03T16:05:00Z;install', 'blueprint-a.tested-digest': 'sha256:' + '1' * 64, 'blueprint-a.tested-contract': ''})]
    setts = [None, cm({'approverGroups': '["admins"]'}), cm({'approverGroups': '["other"]'})]
    req = {'kind': 'ConfigMap', 'metadata': {'name': 'run-blueprint-a', 'uid': '12345678-1234-1234-1234-123456789abc', 'creationTimestamp': '2026-12-03T16:00:00Z'}, 'data': {'blueprint': 'blueprint-a'}}
    nf = {'kind': 'Status', 'code': 404, 'reason': 'NotFound'}
    job = lambda s: {'kind': 'Job', 'metadata': {'creationTimestamp': '2026-12-03T16:00:05Z'}, 'spec': {'activeDeadlineSeconds': 900}, 'status': s}  # noqa: E731
    runs = [(None, None), (req, None), (req, job({'active': 1})), (req, job({'succeeded': 1})), (req, job({'failed': 1})), (nf, None)]
    bases = []
    for step in ('', 'validate'):
        for r in (None, rec, done, appr, other):
            for ex in ({}, {'name': 'blueprint-a'}, {'name': 'blueprint-a', 'url': URL, 'version': '0.3.1'}, {'name': 'blueprint-a', 'version': '0.4.0'}):
                d = {'username': 'admin-a', 'groups': ['admins'], 'step': step, **ex}
                if r:
                    d['record'] = r
                bases.append(d)
    for step in ('sandbox', 'approve'):
        for r in (None, done, appr, optin2, other):
            if r is None:
                bases.append({'username': 'admin-a', 'groups': ['admins'], 'step': step, 'name': 'blueprint-a', 'url': URL, 'version': '0.3.1'})
                continue
            for ro, se in itertools.product(rolls, setts):
                for rq, jb in (runs if step == 'sandbox' else runs[:1]):
                    d = {'username': 'admin-a', 'groups': ['admins'], 'step': step, 'name': 'blueprint-a', 'record': r}
                    for k, v in (('rollout', ro), ('approverSettings', se), ('sbxRequest', rq), ('sbxJob', jb)):
                        if v:
                            d[k] = v
                    bases.append(d)
    injections = [{'resolve': OK}, {'resolve': {'error': 'x'}}, {'resolve': {'error': 'unauthorized'}}, {'resolveError': [{'message': 'connection refused'}]},
                  {'validateInspect': SBX, 'validate': RENDERED}, {'validateInspect': SBX, 'validate': {'error': 'template: x: nil pointer'}},
                  {'validateInspect': SBX, 'validate': {**OK, 'digest': 'sha256:' + 'ee' * 32}}, {'validateInspect': {'error': 'nf'}}, {'validateInspectError': [{'message': 'refused'}]},
                  {'validateInspect': SBX, 'validateError': [{'message': 'refused'}]}, {'validateInspect': {'sandboxValuesStatus': 'oversize', 'sandboxValuesDetail': 'd', 'digest': D}},
                  {'resolve': OK, 'validateInspect': SBX, 'validate': RENDERED},
                  {'resolveUpdate': {**OK, 'digest': 'sha256:' + '77' * 32}}, {'resolveUpdate': {'error': 'x'}}, {'resolveUpdateError': [{'message': 'connection refused'}]}]
    return bases, injections

def render_dependence(ra_filter, docs):
    """{widget: {'reached', 'depends'}} for every widget that reads either state RESTAction. `depends` is None, or (step, has a record, render keys) of the first input where
    one of the widget's expressions resolves differently with the render results present than without. A widget the inputs never reach is judged on every input."""
    bases, injections = split_inputs()
    withs, withouts = [], []
    for b in bases:
        # the steps that read no render result get the three that matter (a lookup, a render, both); the two that do get every shape
        for inj in (injections if b['step'] in ('', 'validate') else [injections[0], injections[4], injections[11], injections[12]]):
            w = {**b, **inj}
            withs.append(w)
            withouts.append({k: v for k, v in w.items() if k not in RENDER_KEYS})
    uniq = {}
    for i in withouts + withs:
        uniq.setdefault(json.dumps(i, sort_keys=True), i)
    keys = list(uniq)
    states = dict(zip(keys, jq_many(ra_filter, [uniq[k] for k in keys])))
    S1 = [states[json.dumps(w, sort_keys=True)] for w in withs]
    S0 = [states[json.dumps(w, sort_keys=True)] for w in withouts]
    widgets = {n: d for (k, n), d in docs.items() if isinstance(d, dict) and k != 'RESTAction' and isinstance((d.get('spec') or {}).get('apiRef'), dict)}
    readers = {n for n, d in widgets.items() if d['spec']['apiRef']['name'] in ('blueprint-onboard-state', 'blueprint-onboard-render')}
    children = {}
    for n, d in widgets.items():
        sp = d['spec']
        ids = {i['id']: i['name'] for i in (sp.get('resourcesRefs') or {}).get('items', [])}
        tmpl = next((x for x in sp.get('widgetDataTemplate', []) if x['forPath'] == 'items'), None)
        static = [i.get('resourceRefId') for i in ((sp.get('widgetData') or {}).get('items') or []) if isinstance(i, dict)]
        children[n] = (ids, tmpl, static)
    def reach(S):
        per = {}
        for n, (ids, tmpl, static) in children.items():
            per[n] = jq_many(tmpl['expression'].strip()[2:-1], S) if tmpl else [[{'resourceRefId': s} for s in static]] * len(S)
        out = []
        for i in range(len(S)):
            seen, stack = set(), ['page-blueprint-onboard']
            while stack:
                n = stack.pop()
                if n in seen:
                    continue
                seen.add(n)
                if n in children:
                    ids = children[n][0]
                    for it in per[n][i] if isinstance(per[n][i], list) else []:
                        if isinstance(it, dict) and it.get('resourceRefId') in ids:
                            stack.append(ids[it['resourceRefId']])
            out.append(seen)
        return out
    R1, R0 = reach(S1), reach(S0)
    differ = [i for i in range(len(S1)) if S1[i] != S0[i]]
    # THE RULE the chart keeps: in every view where a record exists, every widget the page places reads blueprint-onboard-state, except on the Validate step, where the widgets that show a render
    # result read blueprint-onboard-render. "A record exists" is the state's own `registered`. Judged from the page tree over the generated inputs, never from a list.
    placed = {}   # (step, widget) -> the RESTAction it reads, for the inputs whose state is registered
    for i in range(len(S1)):
        if S1[i].get('state') == 'registered':   # a record exists for the blueprint the page is on
            for n in R1[i] | R0[i]:
                if n in readers:
                    placed.setdefault((withs[i].get('step') or '1', n), widgets[n]['spec']['apiRef']['name'])
    res = {n: {'reached': False, 'depends': None} for n in readers}
    for n in readers:
        res[n]['reached'] = any(n in R1[i] or n in R0[i] for i in range(len(S1)))
    for n in readers:
        d = widgets[n]
        # a widget the inputs never reach is judged on every input, reached or not: it can only be stricter
        idx = [i for i in differ if n in R1[i] or n in R0[i]] if res[n]['reached'] else differ
        for e in expressions(d['spec']):
            a = jq_many(e, [S1[i] for i in idx]); b = jq_many(e, [S0[i] for i in idx])
            hit = next((j for j in range(len(idx)) if a[j] != b[j]), None)
            if any(a[j] != b[j] and ('resolveUpdate' in withs[idx[j]] or 'resolveUpdateError' in withs[idx[j]]) for j in range(len(idx))):
                res[n]['update'] = True
            if hit is not None:
                res[n]['depends'] = (withs[idx[hit]].get('step'), bool(withs[idx[hit]].get('record')), sorted(set(withs[idx[hit]]) & set(RENDER_KEYS)))
                break
    rule = sorted((s, n, ra) for (s, n), ra in placed.items() if ra != 'blueprint-onboard-state' and not (s == 'validate' and res[n]['depends']) and not res[n].get('update'))   # the new-version look is the one other render read, and is placed only for a version typed that differs from the record's
    return res, rule


def every_widget_resolves(docs):
    """Every widget is computed in every state, also one the page does not place then: snowplow resolves them all in its warm-up, before
    anybody has named a chart. An expression that needs a value the state does not have yet is an error in the log each time, never a widget."""
    inputs = {'user': {}, 'groups': []}
    states = {'nothing chosen': state({}), 'nobody named': state({}, username=None), 'the chart could not be read': state({'url': URL, 'version': '9'}, resolve={'error': 'x'}),
              'resolved': state({'url': URL, 'version': '0.3.1'}, resolve=OK),
              'record unread': state({'name': 'blueprint-a', 'recordError': [{'code': 500}]}), 'record denied': state({'name': 'blueprint-a', 'recordError': [{'code': 403}]})}
    broken = []
    for (kind, name), doc in sorted(docs.items()):
        spec = doc.get('spec') or {}
        if at(spec, 'apiRef', 'name') not in ('blueprint-onboard-render', 'blueprint-onboard-state'):
            continue
        for where in ('widgetDataTemplate', 'resourcesRefsTemplate'):
            for entry in spec.get(where) or []:
                program = expr(entry['expression' if where == 'widgetDataTemplate' else 'iterator'])
                for (label, _), got in zip(states.items(), jq_many(program, [{**inputs, **st} for st in states.values()])):
                    if isinstance(got, dict) and '__error' in got:
                        broken.append(f"{kind}/{name} {entry.get('forPath', 'iterator')} ({label}): {got['__error']}")
    return broken


def check_header_subtitles_follow_the_tenancy_word():
    """The header's two subtitles (the plain one and the one that names the blueprint and its version) both follow tenancy.word:
    the key and the English literal beside it, with the -organization twin of each. Two branches changed this line, so it is pinned."""
    for word, suffix, noun in (('tenant', '', 'tenants'), ('organization', '-organization', 'organizations')):
        header = render(['--set', f'tenancy.word={word}'])[('PageHeader', 'blueprint-onboard-header')]
        data = header['spec']['widgetData']
        check(f'{word}: the plain subtitle key', data.get('subtitleKey'), f'app.blueprint-onboarding.header.subtitle{suffix}')
        check(f'{word}: the plain subtitle says {noun}', noun in str(data.get('subtitle')), True)
        for label, state, key in (('no name', {'name': '', 'version': '', 'state': 'form'}, f'app.blueprint-onboarding.header.subtitle{suffix}'),
                                  ('a name but still the form', {'name': 'bp', 'version': '1.4.0', 'state': 'form'}, f'app.blueprint-onboarding.header.subtitle{suffix}'),
                                  ('a name and a version', {'name': 'bp', 'version': '1.4.0', 'state': 'validate'}, f'app.blueprint-onboarding.header.subtitle-named{suffix}')):
            check(f'{word}, {label}: the subtitle key', tpl(header, state, 'subtitleKey'), key)
        check(f'{word}: the name and version are passed as parameters', tpl(header, {'name': 'bp', 'version': '1.4.0', 'state': 'validate'}, 'subtitleParams'), {'name': 'bp', 'version': '1.4.0'})


def main():
    check_header_subtitles_follow_the_tenancy_word()
    # --- every widget, also before a chart is named
    check('every widget resolves in every state', every_widget_resolves(DOCS), [])
    # --- the name, and the states
    check('nothing typed: the form', state({})['state'], 'form')
    s = state({'url': URL, 'version': '0.3.1'}, resolve=OK)
    check('resolved: the name is the last segment, the pin carries the digest the service gave', (s['state'], s['name'], s['pin']), ('resolved', 'blueprint-a', {'url': URL, 'version': '0.3.1', 'digest': DIGEST, 'metering': '', 'usage': '', 'gate': '', 'resource': '', 'groups': ''}))
    check('a tag in the URL is not part of the name', state({'url': URL + ':0.3.1', 'version': '0.3.1'}, resolve=OK)['name'], 'blueprint-a')
    check('?name= wins', state({'name': 'other-name', 'url': URL, 'version': '0.3.1'}, resolve=OK)['name'], 'other-name')
    for label, url in (('uppercase', 'oci://r.example.com/charts/Blueprint_A'), ('underscore', 'oci://r.example.com/charts/blueprint_a')):
        s = state({'url': url, 'version': '1.0.0'}, resolve=OK)
        check(f'a name that is not lowercase DNS-style ({label}) is refused', (s['state'], at(s, 'failure', 'title')), ('failed', 'The chart name is not a valid blueprint name'))
    s = state({'url': 'http://charts.example.com/blueprint-a', 'version': '1.0.0'})
    check('only OCI and https Helm-repository charts: http is refused, with the reason', (s['state'], at(s, 'failure', 'title'), at(s, 'failure', 'summary')),
          ('failed', 'Only OCI and https Helm-repository charts can be registered', 'Only an OCI chart (oci://) or a Helm-repository chart (https://<host>/<path>/<chart name>, not a .tgz) can be registered: their digest pins the version.'))
    for kind, u in (('a .tgz', 'https://charts.example.com/blueprint-a-1.0.0.tgz'), ('a host with no chart path', 'https://charts.example.com')):
        check(f'{kind} is never sent to the render service', jq(STAGES['resolve']['dependsOn']['iterator'], {'url': u, 'version': '1.0.0'}), [])
    check('a version is needed', state({'url': URL, 'version': ''})['failure']['title'], 'A chart URL and a version are needed')

    # --- the digest is the service's, never typed
    s = state({'url': URL, 'version': 'sha256:abc'}, resolve={'objects': [], 'values': {}})
    check('no digest from the service: not resolved, not pinnable, whatever was typed', (s['state'], at(s, 'failure', 'title'), s['pin']), ('failed', 'The chart has no digest to pin', None))
    s = state({'url': URL, 'version': '0.3.1'}, resolve={'digest': 'not-from-typed-input', 'values': {}})
    check('the pin is exactly the service digest', at(s, 'pin', 'digest'), 'not-from-typed-input')
    s = state({'url': URL, 'version': '0.3.1'}, resolve={'digest': DIGEST, 'values': {}})
    check('values {} and no gate: Register is resolved, with a pin', (s['state'], at(s, 'pin', 'digest'), at(s, 'pin', 'gate')), ('resolved', DIGEST, ''))

    # --- a chart that cannot be resolved
    s = state({'url': URL, 'version': '0.3.9'}, resolve={'error': f'{URL}:0.3.9: not found'})
    check('a 200-with-error answer: failed, generic, nothing registered', (s['state'], at(s, 'failure', 'private'), at(s, 'failure', 'summary'), at(s, 'failure', 'detail')),
          ('failed', False, 'Nothing was registered. Check the URL and the version, then register again.', f'{URL}:0.3.9: not found'))
    for msg in ('pull oci://r/x: GET "https://r/v2/x/manifests/1": unauthorized: authentication required', 'denied: requested access to the resource is denied', 'HTTP 403 forbidden', 'unexpected status 401'):
        s = state({'url': URL, 'version': '0.3.1'}, resolve={'error': msg})
        check(f'private registry named: {msg[:30]}', (s['state'], at(s, 'failure', 'private'), at(s, 'failure', 'summary'), at(s, 'failure', 'detail')),
              ('failed', True, "Private registries aren't supported yet. Only charts in a public registry can be registered. Nothing was registered.", msg))
    s = state({'url': URL, 'version': '0.3.1'}, resolve_error=[{'message': 'connection refused'}])
    check('the stage itself failing is the same failure', (s['state'], at(s, 'failure', 'detail')), ('failed', 'The chart service did not answer (the source could not be reached)'))

    # --- a record means registered; the chart is not pulled again
    s = state({'name': 'blueprint-a'}, record=record())
    check('a record: registered, with its pin and who and when', (s['state'], s['pin'], s['registered']),
          ('registered', {'url': URL, 'version': '0.3.1', 'digest': DIGEST}, {'by': 'admin-a', 'at': '2026-12-03T14:02:00Z'}))
    check('a record of another blueprint is not this one', state({'name': 'blueprint-a'}, record=record('blueprint-b'))['state'], 'form')
    # --- a record that could not be read is not "no record": no form, no request, 403 says so, anything else offers a retry
    ST404 = [{'code': 404, 'reason': 'NotFound', 'message': 'configmaps "blueprint-record-blueprint-a" not found'}]
    ST403 = [{'code': 403, 'reason': 'Forbidden', 'message': 'configmaps "blueprint-record-blueprint-a" is forbidden'}]
    ST500 = [{'code': 500, 'reason': 'InternalError', 'message': 'etcd leader changed'}]
    flex = DOCS[('Flex', 'page-blueprint-onboard')]
    def shown(st):
        ids = tpl(flex, {'username': 'admin-a', **st}, 'items')
        return [i['resourceRefId'] for i in ids]
    for label, err, want_state, want_denied, want_alert in (('404 (no such record)', ST404, 'resolved', False, None), ('403', ST403, 'unread', True, 'blueprint-record-denied'),
                                                           ('500', ST500, 'unread', False, 'blueprint-record-unread'), ('a transport error', ['dial tcp: connection refused'], 'unread', False, 'blueprint-record-unread')):
        x = {'name': 'blueprint-a', 'url': URL, 'version': '0.3.1', 'recordError': err}
        s = state(x, resolve=OK)
        check(f'record read {label}: state', (s['state'], at(s, 'recordRead', 'unread'), at(s, 'recordRead', 'denied')), (want_state, want_state == 'unread', want_denied))
        ids = shown(s)
        if want_alert:
            check(f'record read {label}: the alert, no registration card, no form', ('blueprint-onboard-register' in ids, want_alert in ids, s['pin'], s['failure']), (False, True, None, None))
        else:
            check(f'record read {label}: the registration card is right', ('blueprint-onboard-register' in ids, 'blueprint-record-unread' in ids, 'blueprint-record-denied' in ids), (True, False, False))
    s = state({'name': 'blueprint-a', 'recordError': ST500}, resolve=OK)
    check('record unread, nothing typed: still not the form', (s['state'], at(s, 'start', 'show')), ('unread', False))
    check('record read worked, really empty (no error): the form as before', (state({'name': 'blueprint-a'})['state'], at(state({'name': 'blueprint-a'}), 'recordRead', 'unread')), ('form', False))
    check('record read worked: registered', (state({'name': 'blueprint-a', 'recordError': None}, record=record())['state']), 'registered')
    check('the record stage is still a GET by name (a 404 means no record)', (STAGES['record']['verb'], STAGES['record'].get('errorKey')), ('GET', 'recordError'))
    it = STAGES['resolve']['dependsOn']['iterator']
    check('resolve runs for a typed OCI chart with no record', jq(it, {'url': URL, 'version': '0.3.1'}), [{'url': URL, 'version': '0.3.1'}])
    check('resolve does not run when a record exists', jq(it, {'url': URL, 'version': '0.3.1', 'record': record()}), [])
    for label, d in (('not OCI or https', {'url': 'http://x/y', 'version': '1'}), ('no version', {'url': URL}), ('a version with a space', {'url': URL, 'version': '1 2'}), ('nothing', {})):
        check(f'resolve does not run: {label}', jq(it, d), [])
    # app-with-repo 0.1.3: its inputs are the tenant's (required, no default). BEFORE: POST /render answered only this error, with no digest, so step 1 failed.
    APP_URL, APP_RENDER_ERR = 'oci://registry.example.com/charts/app-with-repo', "values don't meet the specifications of the schema(s) in the following chart(s):\napp-with-repo:\n- at '/repository': missing properties 'org', 'name'\n"
    fb = state({'url': APP_URL, 'version': '0.1.3'}, resolve={'error': APP_RENDER_ERR})
    check('before: the render answer for a chart with required inputs fails step 1', (fb['state'], fb['failure']['detail'] != ''), ('failed', True))
    # AFTER: POST /inspect names the chart without checking values.
    fa = state({'url': APP_URL, 'version': '0.1.3'}, resolve={'metadata': {'name': 'app-with-repo', 'version': '0.1.3', 'annotations': {}}, 'values': {'repository': {}}, 'sandboxValuesStatus': 'present', 'digest': DIGEST})
    check('after: the inspect answer for the same chart is resolved and pinned at its digest', (fa['state'], fa['pin']['digest']), ('resolved', DIGEST))
    check('the render service is called by its shared endpoint, as a POST of the chart', (STAGES['resolve']['endpointRef']['name'], STAGES['resolve']['path'], STAGES['resolve']['verb']), ('blueprint-render-endpoint', '/inspect', 'POST'))
    check('resolve keeps going past a failure', STAGES['resolve'].get('continueOnError'), True)
    check('the payload names the chart', json.loads(jq(expr(STAGES['resolve']['payload']), {'url': URL, 'version': '0.3.1'})), {'chart': {'url': URL, 'version': '0.3.1'}})
    rit = STAGES['record']['dependsOn']['iterator']
    check('the record is read by a LITERAL core path, a core read the `admins` read role covers (adminGroupReadAccess)', (STAGES['record']['path'], 'fetchable' in json.dumps(STAGES['record'])),
          ('${ "/api/v1/namespaces/krateo-blueprint-records/configmaps/blueprint-record-" + .name }', False))
    chart_meta = yaml.safe_load(open(os.path.join(REPO, 'helm', 'blueprint-onboarding-page', 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1'))['annotations']
    portal_meta = yaml.safe_load(open(os.path.join(REPO, 'helm', 'portal', 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1').replace('SOURCE_REF', 'x').replace('APP_VERSION', '0'))['annotations']
    check('the render-service floor that returns `plural` and `crds` is declared (blueprint-render-service >= 0.11.0; 0.7.0 returns the digest, `values` and `annotations` only)', chart_meta.get('krateo.io/requires-blueprint-render-service'), '>= 0.11.0')
    check('the blueprint-rollout floor is on the page chart that needs it, never on the portal', (chart_meta.get('krateo.io/requires-blueprint-rollout'), 'krateo.io/requires-blueprint-rollout' in portal_meta), ('>= 0.2.98', False))
    check('the record is read by name, only for a valid name', (len(jq(rit, {'name': 'blueprint-a'})), jq(rit, {'name': 'Bad Name'}), jq(rit, {})), (1, [], []))

    # --- the widgets per state
    card = DOCS[('Card', 'blueprint-onboard-register')]
    ids = lambda st: [i['resourceRefId'] for i in tpl(card, st, 'items')]  # noqa: E731
    check('form', ids(state({})), ['blueprint-resolve-form'])
    check('failed: the failure and the inputs again', ids(state({'url': URL, 'version': '9'}, resolve={'error': 'x'})), ['blueprint-onboard-failed', 'blueprint-resolve-form'])
    check('resolved: the pin and Register', ids(state({'url': URL, 'version': '0.3.1'}, resolve=OK)), ['blueprint-onboard-pin', 'blueprint-register-form'])
    check('registered: the result, the pin, and the way on to step 2', ids(state({'name': 'blueprint-a'}, record=record())), ['blueprint-onboard-registered', 'blueprint-onboard-pin', 'blueprint-contract-box', 'blueprint-onboard-continue-validate'])
    rail = DOCS[('Steps', 'blueprint-onboard-rail')]
    st = lambda s: [i['status'] for i in tpl(rail, s, 'items')]  # noqa: E731
    check('rail: registered', st(state({'name': 'blueprint-a'}, record=record())), ['finish', 'wait', 'wait', 'wait', 'wait'])
    check('rail: failed', st(state({'url': URL, 'version': '9'}, resolve={'error': 'x'}))[0], 'error')
    check('rail: typing', st(state({}))[0], 'process')
    ask = DOCS[('Button', 'blueprint-onboard-ask-agentiko')]
    ah = lambda s: tpl(ask, s, 'actions')['navigate'][0]['path']  # noqa: E731
    check('Ask Agentiko in the header: this page, with a seed in the person\u0027s own words, the blueprint named when one is chosen', (ask['spec']['widgetData']['intent'], ask['spec']['widgetData']['labelKey'], ah(state({'name': 'blueprint-a'}, record=record())).startswith('/blueprints/onboard?name=blueprint-a&ask='), ah(state({})).startswith('/blueprints/onboard?ask=')), ('agentiko', 'app.blueprint-onboarding.header.ask-agentiko', True, True))
    hdr = DOCS[('PageHeader', 'blueprint-onboard-header')]['spec']
    check('the header mounts it, declared', ([i['resourceRefId'] for i in hdr['widgetData']['items']], [r['id'] for r in hdr['resourcesRefs']['items']]), (['blueprint-onboard-ask-agentiko'], ['blueprint-onboard-ask-agentiko']))
    check('the start page footer: one paragraph, keyed', DOCS[('Paragraph', 'blueprint-start-gives-evidence')]['spec']['widgetData']['textKey'], 'app.blueprint-onboarding.start.gives-evidence')
    fail = DOCS[('Alert', 'blueprint-onboard-failed')]
    fs = state({'url': URL, 'version': '0.3.9'}, resolve={'error': 'unauthorized'})
    check('the failure alert says private and shows the details', (tpl(fail, fs, 'description'), tpl(fail, fs, 'rows')),
          ("Private registries aren't supported yet. Only charts in a public registry can be registered. Nothing was registered.", ['unauthorized']))
    pin = DOCS[('Descriptions', 'blueprint-onboard-pin')]
    items = tpl(pin, state({'name': 'blueprint-a'}, record=record()), 'items')
    check('the pin lists chart, version, digest and contract; who and when is the rail step, not a row', ([i['label'] for i in items], items[2]['value'], items[3]['value'], items[3]['valueKey']),
          (['Chart', 'Version', 'Digest', 'Contract'], DIGEST, 'Not opted in', 'app.blueprint-onboarding.contract.state-none'))

    # --- the resolve form opens the page with the chart in the address; it writes nothing
    rf = DOCS[('Form', 'blueprint-resolve-form')]
    act = rf['spec']['widgetData']['actions']['rest'][0]
    check('it only reads (a GET of the state RESTAction) and navigates', (rf['spec']['resourcesRefs']['items'][0]['verb'], rf['spec']['resourcesRefs']['items'][0]['name']), ('GET', 'blueprint-onboard-state'))
    check('the address carries name, url and version', jq(expr(act['onSuccessNavigateTo']), {'json': {'url': URL + ':0.3.1', 'version': '0.3.1'}}),
          '/blueprints/onboard?name=blueprint-a&url=oci%3A%2F%2Fregistry.example.com%2Fcharts%2Fblueprint-a%3A0.3.1&version=0.3.1')

    # --- Register: the record, exactly
    rg = DOCS[('Form', 'blueprint-register-form')]
    check('90: the two buttons are not both called Register: the first says it looks the chart up (it writes nothing), the second registers',
          (rf['spec']['widgetData']['buttonConfig']['primary']['label'], rf['spec']['widgetData']['buttonConfig']['primary']['labelKey'], rg['spec']['widgetData']['buttonConfig']['primary']['label'], rg['spec']['widgetData']['buttonConfig']['primary']['labelKey']),
          ('Look up the chart', 'app.blueprint-onboarding.resolve.submit', 'Register', 'app.blueprint-onboarding.register.submit'))
    rs = state({'url': URL, 'version': '0.3.1'}, resolve=OK, username='Admin.User@Example')
    pay = built_register(rg, rs, False)
    check('the record: kind, name, namespace', (pay['kind'], pay['metadata']), ('ConfigMap', {'name': 'blueprint-record-blueprint-a', 'namespace': RECORDS}))
    check('the record: the pin and who registered it, byte for byte (chart.by is registered.by, the caller as snowplow hands it); the box is off, so NO contract key', {k: v for k, v in pay['data'].items() if not k.endswith('.at')},
          {'chart.url': URL, 'chart.version': '0.3.1', 'chart.digest': DIGEST, 'registered.by': 'Admin.User@Example', 'chart.by': 'Admin.User@Example'})
    check('chart.by == registered.by == the caller, never an empty or a different one', (pay['data'].get('chart.by'), pay['data'].get('registered.by')), ('Admin.User@Example', 'Admin.User@Example'))
    over = rg['spec']['widgetData']['actions']['rest'][0].get('payloadToOverride') or []
    iso = lambda v: re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', v or '') is not None  # noqa: E731
    check('registered.at is stamped at click time: present, and an ISO time', (any(o.get('name') == 'data["registered.at"]' for o in over), iso(pay['data'].get('registered.at'))), (True, True))
    check('chart.at is stamped at click time too: present, and an ISO time', (any(o.get('name') == 'data["chart.at"]' for o in over), iso(pay['data'].get('chart.at'))), (True, True))
    check('the overrides write data (the pin, and the opt-in when the box is on), then registered.at and chart.at', [o['name'] for o in over], ['data', 'data["registered.at"]', 'data["chart.at"]'])
    # the record guard refusals on create, each shown in full from the prefix on (the Register action cuts them like the stage actions do)
    refuse = lambda m: jq(expr(rg['spec']['widgetData']['actions']['rest'][0]['errorMessage']), {'response': {'message': m}})  # noqa: E731
    for m in ('blueprint-rollout: blueprint-a: chart.by must be the username of the person registering, as registered.by is.',
              'blueprint-rollout: blueprint-a: chart.at is required when a blueprint is registered.',
              'blueprint-rollout: blueprint-a: registered.by must be the username of the person registering.'):
        check(f'Register shows the refusal "{m[:55]}" in full', refuse('admission webhook "vpol.validate.kyverno.svc-fail" denied the request: resource ConfigMap/krateo-blueprint-records/blueprint-record-blueprint-a was blocked due to the following policies\n\nkrateo-blueprint-record:\n  record: ' + m), m)
    check('after Register the page shows the record', jq(expr(rg['spec']['widgetData']['actions']['rest'][0]['onSuccessNavigateTo']), {'json': pay}), '/blueprints/onboard?name=blueprint-a')
    ref = rg['spec']['resourcesRefsTemplate'][0]
    check('Register is a POST of a ConfigMap into the records namespace', (ref['template']['verb'], ref['template']['resource'], ref['template']['namespace']), ('POST', 'configmaps', RECORDS))
    offered = lambda s: jq(expr(ref['iterator']), s)  # noqa: E731
    check('Register is offered only for a resolved chart and a caller with a username', (len(offered(rs)), offered(state({'url': URL, 'version': '0.3.1'}, resolve=OK, username='')), offered(state({}))), (1, [], []))

    # --- step 2, Validate: the pinned chart, rendered with its own defaults
    SBX_OK = {'sandboxValuesStatus': 'present', 'sandboxValues': {'repository': {'org': 'acme', 'name': 'demo'}}, 'digest': DIGEST}

    def vstate(validate=None, validate_error=None, rec=None, step='validate', username='admin-a', inspect=SBX_OK, inspect_error=None):
        return _vstate({'name': 'blueprint-a', 'step': step}, validate, validate_error, rec, username, inspect, inspect_error)

    def _vstate(d, validate, validate_error, rec, username, inspect=SBX_OK, inspect_error=None):
        x = dict(d)
        x['username'] = username
        x['record'] = rec if rec is not None else record()
        if inspect is not None:
            x['validateInspect'] = inspect
        if inspect_error is not None:
            x['validateInspectError'] = inspect_error
        if validate is not None:
            x['validate'] = validate
        if validate_error is not None:
            x['validateError'] = validate_error
        return jq(RR['spec']['filter'], x)

    check('no step=validate: nothing is validated or asked', at(vstate(step=''), 'validation'), None)
    it1 = STAGES['validateInspect']['dependsOn']['iterator']
    check('the pinned chart is looked at only for step=validate with a record', (jq(it1, {'step': 'validate', 'record': record()}), jq(it1, {'step': '', 'record': record()}), jq(it1, {'step': 'validate'})),
          ([{'url': URL, 'version': '0.3.1'}], [], []))
    check('validate inspects through the shared endpoint, as a POST of the pinned chart with no values', (STAGES['validateInspect']['endpointRef']['name'], STAGES['validateInspect']['path'], STAGES['validateInspect']['verb']), ('blueprint-render-endpoint', '/inspect', 'POST'))
    it2 = STAGES['validate']['dependsOn']['iterator']
    base = {'step': 'validate', 'record': record()}
    check('the render takes the chart\'s own sandbox-values.yaml as its values', jq(it2, {**base, 'validateInspect': SBX_OK}), [{'url': URL, 'version': '0.3.1', 'values': SBX_OK['sandboxValues']}])
    check('a chart with no sandbox file is rendered with no values (its defaults, as the Sandbox preflight reads it)', jq(it2, {**base, 'validateInspect': {'sandboxValuesStatus': 'none'}}), [{'url': URL, 'version': '0.3.1', 'values': {}}])
    check('a sandbox file the Sandbox would refuse is not rendered, and a chart that was not inspected is not rendered', [jq(it2, {**base, 'validateInspect': {'sandboxValuesStatus': st}}) for st in ('oversize', 'not-yaml', 'not-a-map')] + [jq(it2, base), jq(it2, {**base, 'validateInspect': {'error': 'x', 'sandboxValuesStatus': 'present'}})], [[], [], [], [], []])
    check('validate calls the render service as a POST of the pinned chart and the sandbox values', (STAGES['validate']['endpointRef']['name'], STAGES['validate']['path'], STAGES['validate']['verb'], STAGES['validate']['payload']), ('blueprint-render-endpoint', '/render', 'POST', '${ .url as $u | { chart: (if ($u | startswith("https://")) then { url: ($u | sub("/[^/]+/?$"; "")), repo: ($u | rtrimstr("/") | split("/") | last), version: .version } else { url: $u, version: .version } end), values: .values } | tojson }'))
    v = at(vstate(validate={**OK, 'objects': [{}, {}, {}]}), 'validation')
    check('valid: the service digest is the pin', (v['state'], [c['result'] for c in v['checks']], v['objects']), ('valid', ['Pass', 'Pass', 'Pass'], 3))
    v = at(vstate(validate={**OK, 'digest': 'sha256:' + 'ff' * 32}), 'validation')
    check('the tag moved: not the chart that was pinned, never "valid"', (v['state'], v['checks'][0]['result']), ('moved', 'The tag now points to another chart'))
    mv = DOCS[('Descriptions', 'blueprint-validate-checks')]
    check('a moved tag has no "Validated against" row (nothing was validated against anything); a valid one keeps it', ([i['label'] for i in tpl(mv, vstate(validate={**OK, 'digest': 'sha256:' + 'ee' * 32}), 'items')], [i['label'] for i in tpl(mv, vstate(validate=OK), 'items')][-1]), (['Digest pin', 'Chart renders', 'Values match values.schema.json'], 'Validated against'))
    check('a moved tag never shows Pass next to "Nothing was validated": the render and schema rows are Not checked (they ran on the other chart)', [c['result'] for c in v['checks']], ['The tag now points to another chart', 'Not checked', 'Not checked'])
    schema_err = "values don't meet the specifications of the schema(s) in the following chart(s):\nblueprint-a:\n- at '/replicaCount': got string, want integer\n- at '/image/tag': missing property 'tag'\n"
    v = at(vstate(validate={'error': schema_err}), 'validation')
    check('values that break the schema: the errors one by one, the render itself passes', (v['state'], v['errors'], [c['result'] for c in v['checks']]),
          ('invalid', ["at '/replicaCount': got string, want integer", "at '/image/tag': missing property 'tag'"], ['Not checked', 'Pass', '2 errors']))
    # a blueprint whose inputs are the tenant's (app-with-repo 0.1.3 shape): required, no default
    APP_ERR = "values don't meet the specifications of the schema(s) in the following chart(s):\napp-with-repo:\n- at '/repository': missing properties 'org', 'name'\n"
    v = at(vstate(validate={'error': APP_ERR}, inspect={'sandboxValuesStatus': 'none', 'digest': DIGEST}), 'validation')
    check('required inputs, no default and no sandbox-values.yaml: says the chart needs one (keyed alert), not "invalid values"', (v['state'], v['sandbox']['problem'], v['errors']), ('invalid', 'needed', ["at '/repository': missing properties 'org', 'name'"]))
    check('...and the card shows that alert, not the schema result', [r['resourceRefId'] for r in jq(expr(DOCS[('Card', 'blueprint-onboard-validate')]), vstate(validate={'error': APP_ERR}, inspect={'sandboxValuesStatus': 'none', 'digest': DIGEST}))] if False else [r['resourceRefId'] for r in tpl(DOCS[('Card', 'blueprint-onboard-validate')], vstate(validate={'error': APP_ERR}, inspect={'sandboxValuesStatus': 'none', 'digest': DIGEST}), 'items')], ['blueprint-validate-sandbox', 'blueprint-validate-checks', 'blueprint-validate-again'])
    v = at(vstate(validate={'error': APP_ERR}), 'validation')
    check('the same failure WITH a sandbox file is an ordinary schema error: the file does not meet the schema', (v['state'], v['sandbox']['problem']), ('invalid', ''))
    v = at(vstate(validate=RENDERED, inspect=SBX_OK), 'validation')
    check('required inputs given by the sandbox file: valid', (v['state'], v['sandbox']['problem']), ('valid', ''))
    for st in ('oversize', 'not-yaml', 'not-a-map'):
        v = at(vstate(inspect={'sandboxValuesStatus': st, 'sandboxValuesDetail': 'd', 'digest': DIGEST}), 'validation')
        check(f'a {st} sandbox file: invalid, said by the sandbox alert, nothing rendered', (v['state'], v['sandbox']['problem'], v['errors'][0].startswith('sandbox-values.yaml: ' + st)), ('invalid', st, True))
    v = at(vstate(inspect={'error': 'oci://x: not found'}), 'validation')
    check('the chart not inspectable: the error, never valid', (v['state'], v['errors']), ('invalid', ['oci://x: not found']))
    v = at(vstate(inspect=None, inspect_error=[{'message': 'connection refused'}]), 'validation')
    check('the service unreachable on the inspect is invalid too', v['state'], 'invalid')
    sa = DOCS[('Alert', 'blueprint-validate-sandbox')]
    check('the sandbox alert: a key per case, the literal for when the key is missing', ([tpl(sa, {'validation': {'sandbox': {'problem': p, 'detail': 'd'}}}, 'titleKey') for p in ('needed', 'oversize', 'not-yaml', 'not-a-map')], sa['spec']['widgetData']['title']),
          (['app.blueprint-onboarding.validate.sandbox-needed-title', 'app.blueprint-onboarding.validate.sandbox-oversize-title', 'app.blueprint-onboarding.validate.sandbox-not-yaml-title', 'app.blueprint-onboarding.validate.sandbox-not-a-map-title'], 'The chart needs a sandbox-values.yaml'))
    tmpl_err = 'template: blueprint-a/templates/deployment.yaml:14:20: executing "blueprint-a/templates/deployment.yaml" at <.Values.image.tag>: nil pointer evaluating interface {}.tag'
    v = at(vstate(validate={'error': tmpl_err}), 'validation')
    check('a chart that does not render: the error verbatim, the schema not checked', (v['state'], v['errors'], [c['result'] for c in v['checks']]), ('invalid', [tmpl_err], ['Not checked', '1 error', 'Not checked']))
    v = at(vstate(validate_error=[{'message': 'connection refused'}]), 'validation')
    check('the service unreachable is invalid, never valid', (v['state'], v['errors']), ('invalid', ['The chart service did not answer (the source could not be reached)']))
    check('no answer yet: pending', at(vstate(), 'validation')['state'], 'pending')
    done = record()
    done['data'].update({'validated.version': '0.3.1', 'validated.digest': DIGEST, 'validated.at': '2026-12-03T15:00:00Z', 'validated.by': 'admin-a'})
    v = at(vstate(validate=OK, rec=done), 'validation')
    check('a record already validated at its pinned digest is validated, and says what it recorded', (v['state'], v['recorded']), ('validated', {'version': '0.3.1', 'digest': DIGEST, 'at': '2026-12-03T15:00:00Z', 'by': 'admin-a'}))
    stale = record()
    stale['data'].update({'validated.digest': 'sha256:' + '00' * 32})
    check('validated at another digest is not validated', at(vstate(validate=OK, rec=stale), 'validation')['state'], 'valid')

    # --- a chart that REQUIRES an input the person fills at create time (app-with-repo shape): Validate looks at the chart, not at the missing input
    REQ_SCHEMA = {'type': 'object', 'required': ['repository', 'replicas', 'tags'], 'properties': {
        'repository': {'type': 'object', 'required': ['org', 'name'], 'properties': {'org': {'type': 'string'}, 'name': {'type': 'string', 'enum': ['demo', 'other']}}},
        'replicas': {'type': 'integer', 'minimum': 1}, 'tags': {'type': 'array', 'minItems': 1, 'items': {'type': 'string'}}, 'note': {'type': 'string'}}}
    REQ_INSPECT = {'sandboxValuesStatus': 'none', 'values': {'repository': {}}, 'valuesSchema': REQ_SCHEMA, 'digest': DIGEST}
    PH = [{'url': URL, 'version': '0.3.1', 'values': {'repository': {'org': 'placeholder', 'name': 'demo'}, 'replicas': 1, 'tags': ['placeholder']}}]
    check('a: a required input no default gives is rendered with a type-correct stand-in (string, first enum, minimum, minItems), never left out; optional ones are not invented',
          jq(it2, {**base, 'validateInspect': REQ_INSPECT}), PH)
    check('a: what the chart gives (a default, the sandbox file) is never replaced by a stand-in',
          jq(it2, {**base, 'validateInspect': {**REQ_INSPECT, 'values': {'repository': {'org': 'acme'}, 'replicas': 3}, 'sandboxValuesStatus': 'present', 'sandboxValues': {'tags': ['t']}}})[0]['values'],
          {'repository': {'name': 'demo'}, 'tags': ['t']})
    check('a: a schema with no required input renders exactly as before (the sandbox values, or none)', (jq(it2, {**base, 'validateInspect': SBX_OK}), jq(it2, {**base, 'validateInspect': {'sandboxValuesStatus': 'none', 'valuesSchema': {'type': 'object', 'properties': {'a': {'type': 'string'}}}}})[0]['values']), ([{'url': URL, 'version': '0.3.1', 'values': SBX_OK['sandboxValues']}], {}))
    check('a: a $ref into the schema and a default/const/example on the input are followed', jq(it2, {**base, 'validateInspect': {'sandboxValuesStatus': 'none', 'valuesSchema': {'type': 'object', 'required': ['a', 'b', 'c'], 'definitions': {'t': {'type': 'string', 'default': 'dflt'}},
          'properties': {'a': {'$ref': '#/definitions/t'}, 'b': {'const': 7}, 'c': {'type': 'string', 'examples': ['ex']}}}}})[0]['values'], {'a': 'dflt', 'b': 7, 'c': 'ex'})
    v = at(vstate(validate=RENDERED, inspect=REQ_INSPECT), 'validation')
    check('a: the chart that renders with those stand-ins is valid, and the result says which inputs got one (honest)', (v['state'], at(v, 'placeholders'), v['sandbox']['problem']), ('valid', ['/replicas', '/repository/name', '/repository/org', '/tags'], 'give-values'))
    v = at(vstate(validate=RENDERED, inspect=SBX_OK), 'validation')
    check('a: no stand-in used, none claimed', at(v, 'placeholders'), [])
    v = at(vstate(inspect={'sandboxValuesStatus': 'oversize', 'digest': DIGEST, 'valuesSchema': REQ_SCHEMA}), 'validation')
    check('a: nothing was rendered, so no stand-in is claimed', at(v, 'placeholders'), [])
    chk = DOCS[('Descriptions', 'blueprint-validate-checks')]
    rows = tpl(chk, vstate(validate=RENDERED, inspect=REQ_INSPECT), 'items')
    req_row = [r for r in rows if r['label'] == 'Required inputs']
    check('a: the Checks list says it, in words and with a key and its count', [(r['value'], r['valueKey'], r['valueParams']) for r in req_row],
          [("Rendered with placeholders for 4 required inputs: /replicas, /repository/name, /repository/org, /tags", 'app.blueprint-onboarding.validate.value-placeholders', {'n': '4', 'paths': '/replicas, /repository/name, /repository/org, /tags'})])
    one = tpl(chk, vstate(validate=RENDERED, inspect={**REQ_INSPECT, 'values': {'repository': {'org': 'a', 'name': 'demo'}, 'replicas': 2, 'tags': ['x']}, 'valuesSchema': {**REQ_SCHEMA, 'required': ['repository', 'replicas', 'tags', 'extra'], 'properties': {**REQ_SCHEMA['properties'], 'extra': {'type': 'boolean'}}}}), 'items')
    check('a: one stand-in uses the singular key', [r['valueKey'] for r in one if r['label'] == 'Required inputs'], ['app.blueprint-onboarding.validate.value-placeholders-one'])
    check('a: no stand-in, no such row', [r['label'] for r in tpl(chk, vstate(validate=RENDERED, inspect=SBX_OK), 'items') if r['label'] == 'Required inputs'], [])
    # b: the way on. A chart that needs an input used to stop here with no Validate; with the stand-ins it is offered like any valid one.
    vc0 = DOCS[('Card', 'blueprint-onboard-validate')]
    check('b: Validate (the button that records it) is offered for the required-input chart, and Register of step 1 is offered for it too',
          ([i['resourceRefId'] for i in tpl(vc0, vstate(validate=RENDERED, inspect=REQ_INSPECT), 'items')],
           [i['resourceRefId'] for i in tpl(DOCS[('Card', 'blueprint-onboard-register')], state({'url': APP_URL, 'version': '0.1.3'}, resolve={'metadata': {'name': 'app-with-repo', 'version': '0.1.3', 'annotations': {}}, 'values': {'repository': {}}, 'valuesSchema': REQ_SCHEMA, 'digest': DIGEST}), 'items')]),
          (['blueprint-validate-result', 'blueprint-validate-sandbox', 'blueprint-validate-checks', 'blueprint-validate-form'], ['blueprint-onboard-pin', 'blueprint-register-form']))
    check('b: and the Validate write is for the SERVICE digest of the render that passed',
          tpl(DOCS[('Form', 'blueprint-validate-form')], vstate(validate=RENDERED, inspect=REQ_INSPECT), 'actions.rest[0].payload'), {'data': {'validated.version': '0.3.1', 'validated.digest': DIGEST, 'validated.by': 'admin-a'}})
    # 1: a required input a stand-in cannot honestly be derived for (a pattern, no default/const/enum/example): its own state, never a broken chart
    PAT_SCHEMA = {'type': 'object', 'required': ['code', 'region'], 'properties': {'code': {'type': 'string', 'pattern': '^[A-Z]{3}$'}, 'region': {'type': 'string', 'pattern': '^eu-', 'enum': ['eu-1']}, 'note': {'type': 'string'}}}
    PAT_INSPECT = {'sandboxValuesStatus': 'none', 'values': {}, 'valuesSchema': PAT_SCHEMA, 'digest': DIGEST}
    check('1: a required pattern input with no value is NOT rendered (nothing to render honestly), no stand-in invented from the regex', jq(it2, {**base, 'validateInspect': PAT_INSPECT}), [])
    v = at(vstate(inspect=PAT_INSPECT), 'validation')
    check('1: its own state "needs", the input and its pattern named, not invalid and no error', (v['state'], at(v, 'missing'), v['errors'], at(v, 'sandbox', 'problem'), at(v, 'sandbox', 'detail'), at(v, 'placeholders')),
          ('needs', [{'path': '/code', 'pattern': '^[A-Z]{3}$'}], [], 'needs-values', '/code [^[A-Z]{3}$]', []))
    check('1: every check is Not checked (nothing ran), and the card shows the alert, the checks and Validate again, no Validate', ([c['result'] for c in v['checks']], [i['resourceRefId'] for i in tpl(vc0, vstate(inspect=PAT_INSPECT), 'items')]),
          (['Not checked', 'Not checked', 'Not checked'], ['blueprint-validate-sandbox', 'blueprint-validate-checks', 'blueprint-validate-again']))
    sa2 = DOCS[('Alert', 'blueprint-validate-sandbox')]
    check('1: the alert is a warning that says where to give it (keyed), with the input in the params', (tpl(sa2, vstate(inspect=PAT_INSPECT), 'type'), tpl(sa2, vstate(inspect=PAT_INSPECT), 'titleKey'), tpl(sa2, vstate(inspect=PAT_INSPECT), 'descriptionKey'), tpl(sa2, vstate(inspect=PAT_INSPECT), 'descriptionParams')),
          ('warning', 'app.blueprint-onboarding.validate.sandbox-needs-values-title', 'app.blueprint-onboarding.validate.sandbox-needs-values', {'detail': '/code [^[A-Z]{3}$]'}))
    check('1: a value from the sandbox values WINS: rendered with it, no missing input, valid', (jq(it2, {**base, 'validateInspect': {**PAT_INSPECT, 'sandboxValuesStatus': 'present', 'sandboxValues': {'code': 'ABC'}}})[0]['values'],
          at(vstate(validate=RENDERED, inspect={**PAT_INSPECT, 'sandboxValuesStatus': 'present', 'sandboxValues': {'code': 'ABC'}}), 'validation', 'state')), ({'code': 'ABC', 'region': 'eu-1'}, 'valid'))
    check('1: a pattern input that has an enum/default is not "missing" (its own value is used)', jq(it2, {**base, 'validateInspect': {**PAT_INSPECT, 'sandboxValuesStatus': 'present', 'sandboxValues': {'code': 'ABC'}}})[0]['values']['region'], 'eu-1')
    # 2: the Sandbox installs with real values: stand-ins are never sent there; the page names the inputs that have no sandbox value
    v = at(vstate(validate=RENDERED, inspect=REQ_INSPECT), 'validation')
    check('2: a render that passed on stand-ins tells the person to give sandbox values for each of them', (v['state'], at(v, 'sandbox', 'problem'), at(v, 'sandbox', 'detail')), ('valid', 'give-values', '/replicas, /repository/name, /repository/org, /tags'))
    check('2: that alert is a warning with its keys and the list, placed under the result', (tpl(sa2, vstate(validate=RENDERED, inspect=REQ_INSPECT), 'type'), tpl(sa2, vstate(validate=RENDERED, inspect=REQ_INSPECT), 'descriptionKey'), tpl(sa2, vstate(validate=RENDERED, inspect=REQ_INSPECT), 'descriptionParams')),
          ('warning', 'app.blueprint-onboarding.validate.sandbox-give-values', {'detail': '/replicas, /repository/name, /repository/org, /tags'}))
    check('2: no stand-in, no such alert', (at(vstate(validate=RENDERED, inspect=SBX_OK), 'validation', 'sandbox', 'problem'), [i['resourceRefId'] for i in tpl(vc0, vstate(validate=OK), 'items')]), ('', ['blueprint-validate-result', 'blueprint-validate-checks', 'blueprint-validate-form']))
    donerec = record(); donerec['data'].update({'validated.version': '0.3.1', 'validated.digest': DIGEST, 'validated.at': '2026-12-03T15:00:00Z', 'validated.by': 'admin-a'})
    check('2: an already validated chart still tells it before the Sandbox test', 'blueprint-validate-sandbox' in [i['resourceRefId'] for i in tpl(vc0, vstate(validate=RENDERED, inspect=REQ_INSPECT, rec=donerec), 'items')], True)
    check('2: a real render error is not turned into this alert', at(vstate(validate={'error': tmpl_err}, inspect=REQ_INSPECT), 'validation', 'sandbox', 'problem'), '')
    # c: a chart that really does not render still fails, and the page shows what the service said
    tmpl2 = 'template: blueprint-a/templates/cm.yaml:3:9: executing "blueprint-a/templates/cm.yaml" at <.Values.x.y>: nil pointer evaluating interface {}.y'
    v = at(vstate(validate={'error': tmpl2}, inspect=REQ_INSPECT), 'validation')
    check('c: a chart with a real render error still fails even with stand-ins, and its error is shown verbatim', (v['state'], v['errors'], v['checks'][1]['result']), ('invalid', [tmpl2], '1 error'))
    check('c: that card offers no Validate', [i['resourceRefId'] for i in tpl(vc0, vstate(validate={'error': tmpl2}, inspect=REQ_INSPECT), 'items')], ['blueprint-validate-result', 'blueprint-validate-checks', 'blueprint-validate-again'])
    check('c: the alert lists the server message', tpl(DOCS[('Alert', 'blueprint-validate-result')], vstate(validate={'error': tmpl2}, inspect=REQ_INSPECT), 'rows'), [tmpl2])
    refusal = {'code': 400, 'message': 'invalid JSON body: unexpected end of JSON input'}
    v = at(vstate(validate_error=[refusal], inspect=REQ_INSPECT), 'validation')
    check('c: the render service refusing the request (a 4xx with its own sentence under the errorKey) is shown as it said it, not as "did not answer"', (v['state'], v['errors']), ('invalid', ['invalid JSON body: unexpected end of JSON input']))
    v = at(vstate(inspect=None, inspect_error=[{'code': 400, 'error': 'base: not a chart'}]), 'validation')
    check('c: the same on the inspect stage, and the field may be `error`', v['errors'], ['base: not a chart'])
    s = state({'url': URL, 'version': '0.3.1'}, resolve_error=[refusal])
    check('a: a render the service refused was not rendered, so no stand-in is claimed', at(at(vstate(validate_error=[refusal], inspect=REQ_INSPECT), 'validation'), 'placeholders'), [])
    check('a: a render that answered with an error did run with the stand-ins, and says so', at(at(vstate(validate={'error': tmpl2}, inspect=REQ_INSPECT), 'validation'), 'placeholders'), ['/replicas', '/repository/name', '/repository/org', '/tags'])
    check('c: step 1 shows it in the failure details too', (s['state'], s['failure']['detail']), ('failed', 'invalid JSON body: unexpected end of JSON input'))
    for raw in ([{'code': 500, 'message': 'Get "http://render-service:8080/render": dial tcp 10.0.0.1:8080: connect: connection refused'}], ['Get "http://render-service:8080/render": EOF'], [{'code': 403, 'message': 'forbidden: secret detail'}], [{'code': 404, 'message': 'no such route /x'}]):
        v = at(vstate(validate_error=raw, inspect=REQ_INSPECT), 'validation')
        check(f'c: a transport string, a 5xx and a 401/403/404 stay a class and never print the raw text ({str(raw)[:30]})', ' '.join(v['errors']).count('render-service') + ' '.join(v['errors']).count('secret') + ' '.join(v['errors']).count('/x'), 0)
    # Register itself failing: the server's sentence reaches the notification, whatever refused it
    rgf = DOCS[('Form', 'blueprint-register-form')]['spec']['widgetData']['actions']['rest'][0]['errorMessage']
    for m in ('configmaps "blueprint-record-blueprint-a" already exists', 'configmaps is forbidden: User "u" cannot create resource "configmaps" in API group "" in the namespace "krateo-blueprint-records"'):
        check('c: Register shows the server message of any refusal in full', jq(expr(rgf), {'response': {'message': m}}), m)

    vcard = DOCS[('Card', 'blueprint-onboard-validate')]
    vids = lambda st: [i['resourceRefId'] for i in tpl(vcard, st, 'items')]  # noqa: E731
    check('valid: the result, the checks and Validate', vids(vstate(validate=OK)), ['blueprint-validate-result', 'blueprint-validate-checks', 'blueprint-validate-form'])
    check('invalid: the errors, the checks and Validate again, and NO Validate', vids(vstate(validate={'error': tmpl_err})), ['blueprint-validate-result', 'blueprint-validate-checks', 'blueprint-validate-again'])
    check('moved: no Validate either', 'blueprint-validate-form' in vids(vstate(validate={**OK, 'digest': 'sha256:' + 'ee' * 32})), False)
    check('validated: what it recorded, and the way on to the Sandbox test (V1\'s button; the Contract check is not built)', vids(vstate(validate=OK, rec=done)), ['blueprint-validate-result', 'blueprint-validate-recorded', 'blueprint-validate-again', 'blueprint-onboard-continue-sandbox'])
    res = DOCS[('Alert', 'blueprint-validate-result')]
    st_invalid = vstate(validate={'error': schema_err})
    check('the alert says Not valid with the count (key and param), and lists the errors', (tpl(res, st_invalid, 'type'), tpl(res, st_invalid, 'titleKey'), tpl(res, st_invalid, 'titleParams'), tpl(res, st_invalid, 'rows')),
          ('error', 'app.blueprint-onboarding.validate.alert-invalid-title', {'n': '2'}, ["at '/replicaCount': got string, want integer", "at '/image/tag': missing property 'tag'"]))
    check('valid: success', (tpl(res, vstate(validate=OK), 'type'), tpl(res, vstate(validate=OK), 'titleKey')), ('success', 'app.blueprint-onboarding.validate.alert-valid-title'))
    check('moved: says why', tpl(res, vstate(validate={**OK, 'digest': 'sha256:' + 'ee' * 32}), 'titleKey'), 'app.blueprint-onboarding.validate.result-moved')
    rec_d = DOCS[('Descriptions', 'blueprint-validate-recorded')]
    check('what it records: the four keys, the time as a token', [(i['label'], i['value']) for i in tpl(rec_d, vstate(validate=OK, rec=done), 'items')],
          [('validated.version', '0.3.1'), ('validated.digest', DIGEST), ('validated.at', '{moment:2026-12-03T15:00:00Z}'), ('validated.by', 'admin-a')])
    vf = DOCS[('Form', 'blueprint-validate-form')]
    okst = vstate(validate=OK, username='Admin.User@Example')
    vpay = tpl(vf, okst, 'actions.rest[0].payload')
    # Not catchable on purpose: writing pin.digest instead of validation.digest changes nothing observable, because Validate is offered only when the two are equal.
    check('Validate writes the version, the SERVICE digest and who, byte for byte', vpay, {'data': {'validated.version': '0.3.1', 'validated.digest': DIGEST, 'validated.by': 'Admin.User@Example'}})
    vover = vf['spec']['widgetData']['actions']['rest'][0].get('payloadToOverride') or []
    vstamp = next((o for o in vover if o.get('name') == 'data["validated.at"]'), None)
    check('validated.at is stamped at click time', (vstamp is not None, re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', (jq(expr(vstamp['value']), {'json': {}}) if vstamp else '') or '') is not None), (True, True))
    check('it is a merge patch', vf['spec']['widgetData']['actions']['rest'][0]['headers'], ['Content-Type: application/merge-patch+json'])
    vref = vf['spec']['resourcesRefsTemplate'][0]
    check('it patches the one record of this blueprint, in the records namespace', (vref['template']['verb'], vref['template']['resource'], vref['template']['namespace'], jq(expr(vref['template']['name']), okst)),
          ('PATCH', 'configmaps', RECORDS, 'blueprint-record-blueprint-a'))
    voffer = lambda s: jq(expr(vref['iterator']), s)  # noqa: E731
    check('Validate is offered only for a valid chart and a caller with a username', (len(voffer(okst)), voffer(vstate(validate=OK, username='')), voffer(vstate(validate={'error': tmpl_err})), voffer(vstate(validate={**OK, 'digest': 'sha256:' + 'ee' * 32}))), (1, [], [], []))
    check('after Validate the page shows the result', jq(expr(next(t['expression'] for t in vf['spec']['widgetDataTemplate'] if t['forPath'] == 'actions.rest[0].onSuccessNavigateTo')), okst), '/blueprints/onboard?name=blueprint-a&step=validate')
    cont = DOCS[('Button', 'blueprint-onboard-continue-validate')]
    check('Continue to validate opens step 2', tpl(cont, state({'name': 'blueprint-a'}, record=record()), 'actions.navigate[0].path'), '/blueprints/onboard?name=blueprint-a&step=validate')
    # --- what comes next follows the record's state (one row per state; the state is the start page's own, unfinishedOf)
    def nxt(data=None, rollout=None, username='admin-b', record_error=None, run=False, may=True, approvers=None):
        r = None if record_error else record()
        if r:
            r['data'].update(data or {})
        extras = {'name': 'blueprint-a'}
        if rollout:
            extras['rollout'] = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-rollout'}, 'data': rollout}
        if record_error:
            extras['recordError'] = record_error
        if run:
            extras['sbxRequest'] = {'kind': 'ConfigMap', 'metadata': {'name': 'run-blueprint-a', 'uid': '11111111-2222-3333-4444-555555555555', 'creationTimestamp': '2026-12-06T10:00:00Z'}, 'data': {'blueprint': 'blueprint-a'}}
        if approvers is not None:
            extras['approverSettings'] = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-rollout-settings'}, 'data': {'approverGroups': json.dumps(approvers)}}
            extras['groups'] = ['admins']
        st = state(extras, record=r, username=username, may=may)
        n = st.get('next') or {}
        return n.get('code'), n.get('textKey', '').replace('app.blueprint-onboarding.', ''), n.get('labelKey', '').replace('app.blueprint-onboarding.', ''), n.get('path', '').split('step=')[-1], ids(st)

    validated = {'validated.version': '0.3.1', 'validated.digest': DIGEST}
    passed = {'blueprint-a.tested-digest': DIGEST, 'blueprint-a.last-test': 'Passed;run-1;2026-12-04T10:00:00Z'}
    failed = {'blueprint-a.tested-digest': DIGEST, 'blueprint-a.last-test': 'Failed;run-1;2026-12-04T10:00:00Z'}
    rejected = {'rejected.by': 'admin-b', 'rejected.at': '2026-12-05T10:00:00Z', 'rejected.version': '0.3.1', 'rejected.digest': DIGEST, 'rejected.reason': 'no'}
    approved = {**validated, 'approved.version': '0.3.1', 'approved.digest': DIGEST, 'approved.by': 'admin-b', 'approved.at': '2026-12-05T10:00:00Z'}
    with_button = ['blueprint-onboard-registered', 'blueprint-onboard-pin', 'blueprint-contract-box', 'blueprint-onboard-continue-validate']
    for label, got, want in (
            ('registered', nxt(), ('validate', 'register.pinned-next', 'register.continue', 'validate', with_button)),
            ('validated', nxt(validated), ('sandbox', 'register.next-sandbox', 'validate.continue', 'sandbox', with_button)),
            ('tested', nxt(validated, passed), ('approve', 'register.next-approve', 'sandbox.continue', 'approve', with_button)),
            ('tested, by its submitter', nxt(validated, passed, username='admin-a'), ('approve-mine', 'register.next-approve-mine', 'approve-only.open', 'approve', with_button)),
            # order when two states apply (the state logic's own): approved > rejected > running > failed > tested > validated > registered
            ('validated, a run asked for', nxt(validated, run=True), ('running', 'register.next-running', 'approve-only.open', 'sandbox', with_button)),
            ('failed before, a run asked for', nxt(validated, failed, run=True), ('running', 'register.next-running', 'approve-only.open', 'sandbox', with_button)),
            ('approved and a run left over', nxt(approved, passed, run=True), ('approved', 'register.next-approved', 'approve-only.open', 'approve', with_button)),
            ('approved and also rejected', nxt({**approved, **rejected}, passed), ('approved', 'register.next-approved', 'approve-only.open', 'approve', with_button)),
            ('an older version approved, the current one rejected', nxt({**validated, **rejected, 'approved.version': '0.3.0', 'approved.digest': 'sha256:' + 'aa' * 32, 'approved.by': 'admin-b', 'approved.at': '2026-12-01T10:00:00Z'}, passed), ('rejected', 'register.next-rejected', 'progress.why', 'approve', with_button)),
            ('tested, the caller may not patch the records', nxt(validated, passed, may=False), ('approve-mine', 'register.next-approve-mine', 'approve-only.open', 'approve', with_button)),
            ('tested, the caller is in no approver group', nxt(validated, passed, approvers=['release-approvers']), ('approve-mine', 'register.next-approve-mine', 'approve-only.open', 'approve', with_button)),
            ('tested, the right could not be read', nxt(validated, passed, may={'evaluated': False}), ('approve', 'register.next-approve', 'sandbox.continue', 'approve', with_button)),
            ('an approved version and a newer one submitted', nxt({**approved, 'approved.version': '0.3.0', 'approved.digest': 'sha256:' + 'aa' * 32, 'validated.version': '', 'validated.digest': ''}), ('validate', 'register.pinned-next', 'register.continue', 'validate', with_button)),
            ('test failed', nxt(validated, failed), ('failed', 'register.next-failed', 'progress.why', 'sandbox', with_button)),
            ('rejected', nxt({**validated, **rejected}, passed), ('rejected', 'register.next-rejected', 'progress.why', 'approve', with_button)),
            ('approved', nxt(approved, passed), ('approved', 'register.next-approved', 'approve-only.open', 'approve', with_button))):
        check(f'what comes next, {label}', got, want)
    unread = state({'name': 'blueprint-a', 'recordError': [{'code': 403, 'message': 'forbidden'}]})
    check('a record that could not be read: nothing comes next, the alert says why', (unread['state'], unread.get('next')), ('unread', None))
    st404 = state({'name': 'blueprint-a', 'recordError': [{'code': 404, 'message': 'not found'}]})
    check('control: a record that is simply not there is still the form', (st404['state'], st404.get('next')), ('form', None))
    check('the registered card offers it', ids(state({'name': 'blueprint-a'}, record=record())), ['blueprint-onboard-registered', 'blueprint-onboard-pin', 'blueprint-contract-box', 'blueprint-onboard-continue-validate'])
    check('the page shows step 2 on ?step=validate and step 1 otherwise', ([i['resourceRefId'] for i in tpl(DOCS[('Flex', 'page-blueprint-onboard')], vstate(validate=OK), 'items')][-1], [i['resourceRefId'] for i in tpl(DOCS[('Flex', 'page-blueprint-onboard')], state({'name': 'blueprint-a'}), 'items')][-1]),
          ('blueprint-onboard-validate', 'blueprint-onboard-register'))

    # --- admin-only by RBAC, and nothing it cannot back
    roles = [k for k in DOCS if k[0] == 'RoleBinding']
    check('the only reader is the admins group, in the page namespace', [(DOCS[k]['subjects'][0]['name'], DOCS[k]['metadata']['namespace']) for k in roles], [('admins', 'krateo-blueprint-onboarding')])
    page = DOCS[('Flex', 'page-blueprint-onboard')]
    check('route: a hidden one-segment route with the chart in its extras', (page['metadata']['annotations']['krateo.io/nav-path'], page['spec']['keyExtras'], 'krateo.io/nav-label' in page['metadata']['annotations']),
          ('/blueprints/onboard', ['lostRace', 'name', 'run', 'step', 'url', 'version'], False))
    # A Card's widgetData requires `items` (Card.crd.yaml at the declared floor, and Card.tsx maps it): the Stage 1 card once had none,
    # which the apiserver refuses and the widget cannot draw. Every Card this chart renders carries the list.
    check('every Card carries items', sorted(k[1] for k, d in DOCS.items() if k[0] == 'Card' and not isinstance(at(d, 'spec', 'widgetData', 'items'), list)), [])
    check('the buttons are exactly the ones that lead somewhere (no back button: the breadcrumb is the way back)', sorted(k[1] for k in DOCS if k[0] == 'Button'), ['approvals-ask-agentiko', 'approvals-retry', 'blueprint-approve-again', 'blueprint-approve-continue-expose', 'blueprint-approve-go-sandbox', 'blueprint-contract-disabled', 'blueprint-contract-disabled-off', 'blueprint-contract-off', 'blueprint-contract-optin', 'blueprint-contract-rerun', 'blueprint-contract-rerun-off', 'blueprint-expose-enable-all', 'blueprint-newversion-cancel', 'blueprint-onboard-ask-agentiko', 'blueprint-onboard-continue-approve', 'blueprint-onboard-continue-sandbox', 'blueprint-onboard-continue-validate', 'blueprint-reject-open', 'blueprint-reject-self', 'blueprint-rejected-again', 'blueprint-sandbox-run', 'blueprint-sandbox-run-off', 'blueprint-sandbox-values-change', 'blueprint-sandbox-values-change-off', 'blueprint-sandbox-values-clear', 'blueprint-sandbox-values-clear-off', 'blueprint-sandbox-values-set', 'blueprint-sandbox-values-set-off', 'blueprint-start-retry', 'blueprint-validate-again'])

    # --- two RESTActions from one definition: the GETs the page watches, and the same plus the render-service calls
    # an `access` stage (the caller's own access review, as the admin-access helpers declare it) has no verb and no endpoint: it is not a request at all
    non_get = lambda ra: sorted(s['name'] for s in ra['spec']['api'] if 'access' not in s and (s.get('verb') != 'GET' or 'endpointRef' in s))  # noqa: E731
    check('blueprint-onboard-state declares no stage that is not a GET and no endpointRef (snowplow never stores a RESTAction that declares one)', non_get(RA), [])
    check('blueprint-onboard-state declares its reads: the eight, the stamp of the typed values, and the ones that check the chart\'s requirements before Run', sorted(s['name'] for s in RA['spec']['api']),
          sorted(['approverSettings', 'mayCreateRecord', 'mayDecide', 'rollout', 'record', 'sbxJob', 'sbxPod', 'sbxRequest', 'sbxTyped', 'startInstalled', 'startRecords', 'startRollout',
                  'prCatalog', 'components', 'crds', 'providers', 'providerGroups', 'providerKinds', 'reqNamespaceAccess', 'reqNamespaces']))
    check('blueprint-onboard-render declares the four POSTs (one is the new-version look), each through the render endpoint', [(s['name'], s.get('verb'), (s.get('endpointRef') or {}).get('name')) for s in RR['spec']['api'] if 'access' not in s and s.get('verb') != 'GET'],
          [('resolve', 'POST', 'blueprint-render-endpoint'), ('resolveUpdate', 'POST', 'blueprint-render-endpoint'), ('validateInspect', 'POST', 'blueprint-render-endpoint'), ('validate', 'POST', 'blueprint-render-endpoint')])
    # blueprint-onboard-state's filter is the render one behind a prelude that deletes the keys the render stages leave in the dict (their names and their errorKeys), so a request extra
    # carrying one of those names is never read as a render answer there. The prelude is exactly those keys: no more, no fewer.
    render_only = [s for s in RR['spec']['api'] if s['name'] not in {x['name'] for x in RA['spec']['api']}]
    want_keys = sorted({k for s in render_only for k in (s['name'], s.get('errorKey')) if k})
    pm = re.fullmatch(r'del\((.*?)\) \|\n(.*)', RA['spec']['filter'], re.S)
    check('the state filter is a del(...) prelude followed by the render filter, byte for byte', (pm is not None, pm and pm.group(2) == RR['spec']['filter']), (True, True))
    check('the prelude deletes exactly the names and errorKeys of the stages render declares beyond state, no more and no fewer', pm and sorted(k.strip().lstrip('.') for k in pm.group(1).split(',')), want_keys)
    check('the render RESTAction has no prelude', RR['spec']['filter'].startswith('del('), False)
    ext = {'url': URL, 'version': '0.3.1', 'username': 'admin-a', 'name': 'blueprint-a'}
    ext_render = {'resolve': OK, 'resolveError': [{'message': 'refused'}], 'validate': RENDERED, 'validateError': [{'message': 'refused'}], 'validateInspect': {'sandboxValuesStatus': 'none', 'digest': DIGEST},
                  'validateInspectError': [{'message': 'refused'}]}
    for label, base in (('step 1, a chart typed', ext), ('the validate step with a record', {**ext, 'step': 'validate', 'record': record()}), ('a record', {**ext, 'record': record()})):
        check(f'blueprint-onboard-state ignores the six render keys when they arrive as request extras ({label})', jq(RA['spec']['filter'], {**base, **ext_render}) == jq(RA['spec']['filter'], base), True)
        if 'record' not in base or 'step' in base:   # (with a record on step 1 the record answers, whatever the lookup says)
            check(f'...while the render RESTAction does read them, so the check above is not vacuous ({label})', jq(RR['spec']['filter'], {**base, **ext_render}) != jq(RA['spec']['filter'], base), True)
    only_state = {s['name']: s for s in RA['spec']['api']}
    check('every stage they both declare is identical, and render has no other stage than those and the four POSTs',
          ({n: s == STAGES[n] for n, s in only_state.items()}, sorted(set(STAGES) - set(only_state))),
          ({n: True for n in only_state}, ['resolve', 'resolveUpdate', 'validate', 'validateInspect']))
    check('the two differ in their name only otherwise', ({k: v for k, v in RA['metadata'].items() if k != 'name'}, RA['apiVersion'], RA['kind']), ({k: v for k, v in RR['metadata'].items() if k != 'name'}, RR['apiVersion'], RR['kind']))
    deps, rule = render_dependence(RR['spec']['filter'], DOCS)   # the render RESTAction's own answer: the one a render result can reach
    reads = lambda n: DOCS[next(k for k in DOCS if k[1] == n and k[0] != 'RESTAction' and isinstance(at(DOCS[k], 'spec', 'apiRef'), dict))]['spec']['apiRef']['name']  # noqa: E731
    check('a widget that reads blueprint-onboard-state resolves the same with and without the render results (the three answers and their errors), over the inputs the page can be in',
          sorted(n for n in deps if reads(n) == 'blueprint-onboard-state' and deps[n]['depends']), [])
    check('where a record exists, every widget the page places reads blueprint-onboard-state, except on the Validate step, where only the widgets that show a render result read blueprint-onboard-render', rule, [])
    check('a widget that reads blueprint-onboard-render depends on a render result in at least one input (else it belongs on blueprint-onboard-state)',
          sorted(n for n in deps if reads(n) == 'blueprint-onboard-render' and not deps[n]['depends']), [])
    check('the widgets that read blueprint-onboard-render are exactly the ones whose data is a render result (a new one has to be decided here)',
          sorted(n for n in deps if reads(n) == 'blueprint-onboard-render'),
          ['blueprint-newversion-failed', 'blueprint-newversion-form', 'blueprint-newversion-notcompared', 'blueprint-newversion-rows', 'blueprint-onboard-failed', 'blueprint-onboard-newversion', 'blueprint-onboard-pin', 'blueprint-onboard-rail-register', 'blueprint-onboard-register', 'blueprint-onboard-validate', 'blueprint-register-form', 'blueprint-validate-checks',
           'blueprint-validate-form', 'blueprint-validate-result', 'blueprint-validate-sandbox'])
    # the steps rail: one definition, two widgets. The render-fed one is placed while there is no record (the only time Step 1's status is the chart lookup's), the GET-only one once a record
    # exists, so Step 3 and Step 4 flip in place when the sandbox verdict or the approval is written.
    r_state, r_render = DOCS[('Steps', 'blueprint-onboard-rail')], DOCS[('Steps', 'blueprint-onboard-rail-register')]
    strip = lambda d: {**d, 'metadata': {k: v for k, v in d['metadata'].items() if k != 'name'}, 'spec': {**d['spec'], 'apiRef': None}}  # noqa: E731
    check('the two rails are the same widget but for their name and the RESTAction they read', strip(r_state) == strip(r_render), True)
    check('...and read the GET-only one and the render one', (r_state['spec']['apiRef']['name'], r_render['spec']['apiRef']['name']), ('blueprint-onboard-state', 'blueprint-onboard-render'))
    flex = DOCS[('Flex', 'page-blueprint-onboard')]
    placed = lambda s: tpl(flex, s, 'items')[1]['resourceRefId']  # noqa: E731
    for stp in ('', 'validate', 'sandbox', 'approve', 'expose'):
        check(f'step {stp or "1"}: a record places the GET-only rail, no record the render one',
              (placed(state({'name': 'blueprint-a', 'step': stp}, record=record())), placed(state({'name': 'blueprint-a', 'step': stp})), placed(state({'url': URL, 'version': '0.3.1', 'step': stp}, resolve=OK))),
              ('blueprint-onboard-rail', 'blueprint-onboard-rail-register', 'blueprint-onboard-rail-register'))
    reg_live, pin_live = DOCS[('Card', 'blueprint-onboard-register-live')], DOCS[('Descriptions', 'blueprint-onboard-pin-live')]
    norm = lambda d, n: {**d, 'metadata': {k: v for k, v in d['metadata'].items() if k != 'name'}, 'spec': {**d['spec'], 'apiRef': None, 'resourcesRefs': [{**i, 'name': 'P' if i['name'].startswith(n) else i['name']} for i in d['spec']['resourcesRefs']['items']]}}  # noqa: E731
    check('the live card and the live pin are the same widgets as the others but for their name, the RESTAction they read and the pin the card holds',
          (norm(reg_live, 'blueprint-onboard-pin') == norm(DOCS[('Card', 'blueprint-onboard-register')], 'blueprint-onboard-pin'), norm(pin_live, 'x') == norm(DOCS[('Descriptions', 'blueprint-onboard-pin')], 'x')), (True, True))
    check('the live card holds the live pin, the other the other', ([i['name'] for i in reg_live['spec']['resourcesRefs']['items'] if i['id'] == 'blueprint-onboard-pin'], [i['name'] for i in DOCS[('Card', 'blueprint-onboard-register')]['spec']['resourcesRefs']['items'] if i['id'] == 'blueprint-onboard-pin']),
          (['blueprint-onboard-pin-live'], ['blueprint-onboard-pin']))
    check('the live card and pin read the GET-only state', (reg_live['spec']['apiRef']['name'], pin_live['spec']['apiRef']['name']), ('blueprint-onboard-state', 'blueprint-onboard-state'))
    last = lambda s: tpl(flex, s, 'items')[-1]['resourceRefId']  # noqa: E731
    check('step 1: a record places the live register card; no record (form, failed, resolved) the other',
          (last(state({'name': 'blueprint-a'}, record=record())), last(state({'name': 'blueprint-a'})), last(state({'url': URL, 'version': '0.3.1'}, resolve=OK)), last(state({'url': URL, 'version': '9'}, resolve={'error': 'x'}))),
          ('blueprint-onboard-register-live', 'blueprint-onboard-register', 'blueprint-onboard-register', 'blueprint-onboard-register'))
    check('the rails are in the page\'s resourcesRefs', sorted(i['id'] for i in flex['spec']['resourcesRefs']['items'] if i['resource'] == 'steps'), ['blueprint-newversion-rail', 'blueprint-onboard-rail', 'blueprint-onboard-rail-register'])
    check('the widgets of the Sandbox and Approve steps, the page and its header read blueprint-onboard-state',
          sorted(n for n in deps if n.startswith(('blueprint-sandbox-', 'blueprint-approve-', 'page-blueprint-onboard', 'blueprint-onboard-header', 'blueprint-onboard-sandbox', 'blueprint-onboard-approve')) and reads(n) != 'blueprint-onboard-state'), [])
    # the refresh buttons GET the RESTAction their step reads
    ref_of = lambda n: next(i['name'] for k, d in DOCS.items() if k[1] == n and k[0] == 'Button' for i in d['spec']['resourcesRefs']['items'])  # noqa: E731
    check('Validate again refreshes the RESTAction that holds the render calls; Check again the GET-only one', (ref_of('blueprint-validate-again'), ref_of('blueprint-approve-again'), ref_of('blueprint-start-retry')),
          ('blueprint-onboard-render', 'blueprint-onboard-state', 'blueprint-onboard-state'))

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-onboard: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
