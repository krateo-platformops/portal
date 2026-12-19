#!/usr/bin/env python3
"""The clusters pages' "Ask Agentiko →" links, over the chart's OWN jq.

/clusters asks about the registry; /clusters/{namespace}/{name} asks about one cluster. Each link is a
literal navigate to its own page with an ?ask seed, built server-side and @uri-encoded, so the Button is a
plain navigate. This pins the /clusters prompt (what the table shows, and a failed read asking about the
error instead of describing a registry nobody read) and both Buttons (the link, the fallback to /clusters,
the keyExtras that partition their cache cell). The detail page's own prompt, with its namespace and the
Ready message, is pinned in test-cluster-detail.py.

It was test-cluster-compositions.py, which also pinned the readiness summary and the registered-cluster
gate of the `cluster-compositions` RESTAction. That RESTAction dialled the spoke through a hand-made
`<name>-endpoint` Secret and is gone: the detail page reads the hub's mirrored compositions instead
(test-cluster-detail.py).

It renders helm/clusters-page and runs the RESTAction's final filter with jq, rather than keeping a
copy of the program here: a test holding its own copy of the jq passes while the chart drifts away
from it, which is the failure this file exists to prevent a repeat of.

jq is preinstalled on GitHub's ubuntu runners. JQ=<gojq built against krateo-platformops/gojq> runs
the same checks on the engine snowplow actually uses.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'clusters-page')
JQ = os.environ.get('JQ', 'jq')

def render(chart):
    """`helm template` the chart. Chart.yaml carries the CHART_VERSION placeholder the release
    substitutes, and helm refuses to render a non-semver version, so it is replaced in a copy."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        text = text.replace('version: CHART_VERSION', 'version: 0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(
            ['helm', 'template', 'c', copy, '--set', 'namespace=krateo-clusters'],
            capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def restaction_filter(docs, name):
    for d in docs:
        if d.get('kind') == 'RESTAction' and d.get('metadata', {}).get('name') == name:
            return d['spec']['filter']
    raise AssertionError(f'RESTAction {name} not in the rendered chart')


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


def ask(href):
    """(the path the link opens, the decoded ?ask prompt)."""
    path, _, query = href.partition('?')
    return path, urllib.parse.parse_qs(query).get('ask', [''])[0]


def target(name, conn='', version='', probe='', ns='krateo-system'):
    # A KubernetesTarget is namespaced, and a blueprint resolves its targetRef in ITS OWN namespace,
    # so clusters-list joins on (namespace, name): the fixture carries the namespace a real one has.
    return {'metadata': {'name': name, 'namespace': ns}, 'spec': {'kubeconfigRef': {'name': name + '-kc'}},
            'status': {'connectionStatus': conn, 'version': version, 'lastProbeTime': probe}}


def compdef(name, tgt, conn='', ns='krateo-system'):
    return {'metadata': {'name': name, 'namespace': ns},
            'spec': {'deploy': {'targetRef': {'name': tgt}}, 'chart': {'version': '1.4.2'}},
            'status': {'target': {'connectionStatus': conn, 'version': ''}}}


def ask_checks(docs, failures):
    """"Ask Agentiko →" on /clusters and /clusters/{name}: the prompt names what the table shows,
    and a failed read asks about the error rather than describing a registry nobody read."""
    def check(label, got, want):
        if got != want:
            failures.append(f'ask: {label}: {got!r} != {want!r}')

    ra = 'clusters-list'
    doc = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == ra][0]
    steps = {s['name']: s['filter'] for s in doc['spec']['api'] if 'filter' in s}   # an access stage has no filter of its own
    final = doc['spec']['filter']

    def run(targets=None, compdefs=None, extra=None):
        data = dict(extra or {})
        if targets is not None:
            data['targets'] = jq(steps['targets'], {'targets': {'items': targets}})
        if compdefs is not None:
            data['compdefs'] = jq(steps['compdefs'], {'compdefs': {'items': compdefs}})
        return jq(final, data)

    fleet = [target('hub', 'Healthy', 'v1.31.2', '2026-11-11T09:00:00Z'),
             target('spoke-eu-west', 'Down', 'v1.30.4', '2026-11-11T08:56:00Z'),
             target('spoke-new')]
    cds = [compdef('web-app', 'spoke-eu-west', 'Down'), compdef('db', 'spoke-eu-west', 'Down'),
           compdef('cache', 'spoke-eu-west', 'Healthy')]
    out = run(fleet, cds)
    path, prompt = ask(out['askHref'])
    check('list -> self page', path, '/clusters')
    check('list -> not failed', out['failed'], False)
    check('list -> prompt', prompt,
          'Check my registered clusters: 3 registered — 1 healthy, 1 down (1. spoke-eu-west — last probe '
          '2026-11-11T08:56:00Z), 1 unknown (1. spoke-new). For each one that is not healthy, explain what '
          'its connection probe says and how to restore it.')
    _, prompt = ask(run([target('hub', 'Healthy')], [])['askHref'])
    check('list, all healthy -> no "not healthy" list', prompt,
          'Check my registered clusters: 1 registered, all healthy. Tell me whether anything about them still needs attention.')
    _, prompt = ask(run([], [])['askHref'])
    check('list, none registered -> says so', prompt.startswith('No cluster is registered on this platform yet.'), True)
    # A FAILED READ IS NOT AN EMPTY REGISTRY.
    failed = run(None, cds, {'targetsError': [{'code': 403, 'message': 'kubernetestargets is forbidden'}]})
    check('list, failed read -> failed', (failed['failed'], failed['readError']), (True, 'access was denied'))
    _, prompt = ask(failed['askHref'])
    check('list, failed read -> asks about the error', prompt,
          'The cluster registry could not be read (access was denied). Explain what that error '
          'means and what an administrator has to fix.')
    # The roll-up half failing is stated, not hidden: health then comes from the probe alone.
    _, prompt = ask(run(fleet, None, {'compdefsError': 'timeout'})['askHref'])
    check('list, compdefs failed -> stated', prompt.endswith(
        'The blueprints that target them could not be read (the read timed out), so each cluster\'s health here comes '
        'from its own probe alone.'), True)
    many = [target(f'c{i}', 'Down', probe='2026-11-11T00:00:00Z') for i in range(10)]
    _, prompt = ask(run(many, [])['askHref'])
    check('list -> eight at most', ('8. c7' in prompt, '9. c8' in prompt), (True, False))

    for name, ra, fb, ke in (('clusters-ask-agentiko', 'clusters-list', '/clusters', ['health', 'q', 'view']),
                             ('cluster-detail-ask-agentiko', 'cluster-detail', '/clusters', ['namespace', 'name'])):
        b = [d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == name][0]
        expr = [e for e in b['spec']['widgetDataTemplate'] if e['forPath'] == 'actions'][0]['expression'].strip()[2:-1]
        check(f'{name} -> askHref', jq(expr, {'askHref': '/x?ask=y'})['navigate'][0]['path'], '/x?ask=y')
        check(f'{name} -> fallback', jq(expr, {'askHref': ''})['navigate'][0]['path'], fb)
        check(f'{name} -> reads', b['spec']['apiRef']['name'], ra)
        check(f'{name} -> keyExtras', b['spec'].get('keyExtras'), ke)
        check(f'{name} -> label, intent', (b['spec']['widgetData']['label'], b['spec']['widgetData']['intent']),
              ('Ask Agentiko →', 'agentiko'))
    header = [d for d in docs if d.get('kind') == 'PageHeader' and d['metadata']['name'] == 'clusters-page-header'][0]
    check('header -> Ask, then Register', [i['resourceRefId'] for i in header['spec']['widgetData']['items']],
          ['clusters-ask-agentiko', 'register-cluster'])


def main():
    docs = render(CHART)
    failures = []
    ask_checks(docs, failures)
    for f in failures:
        print(f'FAIL  {f}')
    print(f'Ask Agentiko: {len(failures)} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
