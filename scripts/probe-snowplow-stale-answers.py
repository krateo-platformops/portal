#!/usr/bin/env python3
"""
probe-snowplow-stale-answers — two questions about a REAL snowplow (1.12.99) on a throwaway kind cluster. NOT a CI check, not for a laptop.

PROBE A  "somebody who loses access: refusal or the old rows?"
  A RESTAction reads a list (a step with NO continueOnError, as access-requests does) and a named object (as the compdef steps do).
  The person reads it (200, rows); then the RoleBinding is removed (for the named object: the object is deleted) and the same person
  reads it again at once, after 30 s and after 5 min. Each read prints the HTTP status and the first rows of the answer.
  A refusal (4xx/5xx without the old rows) is the good answer. The OLD ROWS coming back after the access is gone is the finding to
  hand to the lead at once (nothing public, no commit text about it).
PROBE B  "what does a jq error in a step filter do?"
  A RESTAction reads a ConfigMap and parses `data["blueprints-index.json"] | fromjson` in the step filter, with continueOnError + errorKey
  (the catalog step's shape). Reads: (1) the ConfigMap WITHOUT the key, before any good answer; (2) with the key (good answer);
  (3) the key removed again (after a good answer, at once and after 30 s); (4) the key holding text that is not JSON.
  The same with the step filter the chart now has (`... | if type == "string" then (try fromjson catch null) else null end`) as the control.

SETUP (own objects only; names ip-probe-*; one namespace ip-probe; removed at the end, also when a check fails; refuses to run when they exist)
  --kubeconfig FILE --context NAME   the kind cluster (both required; nothing is taken from the environment)
  --snowplow URL                     the snowplow /call address reachable from here (port-forward or NodePort)
  --token-cmd 'CMD {user}'           prints a bearer token that snowplow resolves to the person {user} (how personas are made is the
                                     cluster's business; the probe only needs one token for ip-probe-reader, whose Kubernetes subject is --subject)
  --subject NAME                     the user name the apiserver sees for that token (default ip-probe-reader)
  --pause SECONDS                    the long wait (default 300)
It touches nothing outside namespace ip-probe. Exit code is 0 when the probes ran; the verdicts are in the printed lines (VERDICT A / VERDICT B).
"""
if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--kubeconfig', required=True)
    ap.add_argument('--context', required=True)
    ap.add_argument('--snowplow', required=True)
    ap.add_argument('--token-cmd', required=True)
    ap.add_argument('--subject', default='ip-probe-reader')
    ap.add_argument('--pause', type=int, default=300)
    ARGS = ap.parse_args()

import json
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

import yaml

NS = 'ip-probe'
TOKEN = None


def kc(*a, inp=None, check=True):
    p = subprocess.run(['kubectl', '--kubeconfig', ARGS.kubeconfig, '--context', ARGS.context, *a], input=inp, capture_output=True, text=True)
    if check and p.returncode:
        raise SystemExit(f'kubectl {" ".join(a)} failed:\n{p.stderr}')
    return p.returncode, (p.stdout + p.stderr).strip()


def apply(doc):
    kc('apply', '-f', '-', inp=yaml.safe_dump(doc))


def ra(name, steps, filt):
    return {'apiVersion': 'templates.krateo.io/v1', 'kind': 'RESTAction', 'metadata': {'name': name, 'namespace': NS},
            'spec': {'api': steps, 'filter': filt}}


def call(name):
    q = urllib.parse.urlencode({'apiVersion': 'templates.krateo.io/v1', 'resource': 'restactions', 'namespace': NS, 'name': name})
    req = urllib.request.Request(f'{ARGS.snowplow}/call?{q}', headers={'Authorization': 'Bearer ' + TOKEN})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')
    except Exception as e:
        return 0, f'{type(e).__name__}: {e}'


def read(label, name):
    code, body = call(name)
    print(f'  [{label}] {name}: HTTP {code}  {body[:220]!r}', flush=True)
    return code, body


def cleanup():
    kc('delete', 'namespace', NS, '--ignore-not-found', '--wait=false', check=False)
    kc('delete', 'clusterrole,clusterrolebinding', '-l', 'ip-probe=true', '--ignore-not-found', check=False)


def main():
    global TOKEN
    if kc('get', 'namespace', NS, check=False)[0] == 0:
        raise SystemExit(f'namespace {NS} exists: refusing to run')
    TOKEN = subprocess.run(ARGS.token_cmd.replace('{user}', 'ip-probe-reader'), shell=True, capture_output=True, text=True, check=True).stdout.strip()
    apply({'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': NS}})
    try:
        # ---- PROBE A
        for i in (1, 2, 3):
            apply({'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': f'ip-row-{i}', 'namespace': NS}, 'data': {'k': str(i)}})
        apply({'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'ip-named', 'namespace': NS}, 'data': {'k': 'named-object'}})
        apply({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role', 'metadata': {'name': 'ip-probe-reader', 'namespace': NS},
               'rules': [{'apiGroups': [''], 'resources': ['configmaps'], 'verbs': ['get', 'list']}]})
        rb = {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'RoleBinding', 'metadata': {'name': 'ip-probe-reader', 'namespace': NS},
              'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': 'ip-probe-reader'},
              'subjects': [{'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'User', 'name': ARGS.subject}]}
        apply(rb)
        # The person keeps the right to read the RESTAction objects themselves (so a refusal can only come from the DATA read, not from
        # reading the RESTAction); only the configmaps right is taken away.
        apply({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role', 'metadata': {'name': 'ip-probe-ra', 'namespace': NS},
               'rules': [{'apiGroups': ['templates.krateo.io'], 'resources': ['restactions'], 'verbs': ['get', 'list']}]})
        apply({**rb, 'metadata': {'name': 'ip-probe-ra', 'namespace': NS}, 'roleRef': {**rb['roleRef'], 'name': 'ip-probe-ra'}})
        hdr = ['Accept: application/json']
        apply(ra('ip-probe-list', [{'name': 'rows', 'path': f'/api/v1/namespaces/{NS}/configmaps', 'verb': 'GET', 'headers': hdr}],
                 '{rows: [.rows.items[] | select(.metadata.name | startswith("ip-row-")) | .metadata.name]}'))
        apply(ra('ip-probe-named', [{'name': 'obj', 'path': f'/api/v1/namespaces/{NS}/configmaps/ip-named', 'verb': 'GET', 'headers': hdr}],
                 '{found: (.obj.data.k // null)}'))
        apply(ra('ip-probe-list-coe', [{'name': 'rows', 'path': f'/api/v1/namespaces/{NS}/configmaps', 'verb': 'GET', 'headers': hdr,
                                         'continueOnError': True, 'errorKey': 'rowsError'}],
                 '{rows: [(.rows.items // [])[] | select(.metadata.name | startswith("ip-row-")) | .metadata.name], error: (.rowsError // null)}'))
        print('PROBE A: before')
        a1 = [read('allowed', n) for n in ('ip-probe-list', 'ip-probe-named', 'ip-probe-list-coe')]
        if not all(c == 200 and ('ip-row' in b or 'named-object' in b) for c, b in a1):
            print('VERDICT A: the person could not read the rows to begin with: the probe did not run (check the token and --subject)')
        else:
            kc('delete', 'rolebinding', 'ip-probe-reader', '-n', NS)
            kc('delete', 'configmap', 'ip-named', '-n', NS)
            old = []
            for label, wait in (('at once', 0), ('30 s', 30), ('5 min', ARGS.pause - 30)):
                time.sleep(wait)
                print(f'PROBE A: access removed, {label}')
                for n in ('ip-probe-list', 'ip-probe-named', 'ip-probe-list-coe'):
                    code, body = read(label, n)
                    old.append((label, n, code, ('ip-row' in body) or ('named-object' in body)))
            stale = [(l, n) for l, n, c, rows in old if rows]
            if stale:
                print('VERDICT A: OLD ROWS AFTER ACCESS WAS REMOVED: ' + ', '.join(f'{n} ({l})' for l, n in stale) + '   >>> TELL THE LEAD AT ONCE; nothing public <<<')
            else:
                print('VERDICT A: refusal everywhere (no old rows came back): ' + ', '.join(f'{n}@{l}=HTTP {c}' for l, n, c, _ in old))
        # ---- PROBE B
        print('PROBE B')
        apply({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role', 'metadata': {'name': 'ip-probe-cm', 'namespace': NS},
               'rules': [{'apiGroups': [''], 'resources': ['configmaps'], 'verbs': ['get', 'list']}]})
        apply({**rb, 'metadata': {'name': 'ip-probe-cm', 'namespace': NS}, 'roleRef': {**rb['roleRef'], 'name': 'ip-probe-cm'}})
        old_f = '{cat: (.cat.data["blueprints-index.json"] | fromjson)}'
        new_f = '{cat: (.cat.data["blueprints-index.json"]? | if type == "string" then (try fromjson catch null) else null end)}'
        for tag, filt in (('old', old_f), ('new', new_f)):
            for cm in ('a', 'b'):
                apply({'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': f'ip-cat-{tag}-{cm}', 'namespace': NS}, 'data': {'other': '{}'}})
                step = {'name': 'cat', 'path': f'/api/v1/namespaces/{NS}/configmaps/ip-cat-{tag}-{cm}', 'verb': 'GET', 'headers': hdr,
                        'continueOnError': True, 'errorKey': 'catError', 'filter': filt}
                apply(ra(f'ip-probe-cat-{tag}-{cm}', [step], '{cat: .cat, error: (.catError // null)}'))
        good = '{"entries":{"a":[{"version":"1"}]}}'
        res = {}
        for tag in ('old', 'new'):
            a, b = f'ip-probe-cat-{tag}-a', f'ip-probe-cat-{tag}-b'
            print(f'  -- filter: {tag}')
            res[tag, 1] = read('1 key missing, before any good answer', a)
            kc('patch', 'configmap', f'ip-cat-{tag}-b', '-n', NS, '--type=merge', '-p', json.dumps({'data': {'blueprints-index.json': good}}))
            res[tag, 2] = read('2 key present (good answer)', b)
            kc('patch', 'configmap', f'ip-cat-{tag}-b', '-n', NS, '--type=json', '-p', '[{"op":"remove","path":"/data/blueprints-index.json"}]')
            res[tag, 3] = read('3 key removed after a good answer, at once', b)
            kc('patch', 'configmap', f'ip-cat-{tag}-a', '-n', NS, '--type=merge', '-p', json.dumps({'data': {'blueprints-index.json': 'entries: [a'}}))
            res[tag, 4] = read('4 key holds text that is not JSON', a)
        # THE REAL SHAPE of what the step puts in the dict (the fixture of the chart tests): a RESTAction with the same step and NO filter, its final filter `.`.
        # A GET on /call answers the RESTAction itself; the result is its `.status`.
        print('  -- raw shape of the index step (ConfigMap WITHOUT the key, and WITH it)')
        apply({'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'ip-cat-raw', 'namespace': NS}, 'data': {'other': '{}'}})
        apply(ra('ip-probe-cat-raw', [{'name': 'cat', 'path': f'/api/v1/namespaces/{NS}/configmaps/ip-cat-raw', 'verb': 'GET', 'headers': hdr,
                                        'continueOnError': True, 'errorKey': 'catError'}], '.'))
        code, body = call('ip-probe-cat-raw')
        print(f'  [raw, key missing] HTTP {code}  {body[:1500]}', flush=True)
        kc('patch', 'configmap', 'ip-cat-raw', '-n', NS, '--type=merge', '-p', json.dumps({'data': {'blueprints-index.json': good}}))
        code, body = call('ip-probe-cat-raw')
        print(f'  [raw, key present] HTTP {code}  {body[:1500]}', flush=True)
        time.sleep(30)
        res['old', 5] = read('3b key removed, after 30 s', f'ip-probe-cat-old-b')
        res['new', 5] = read('3b key removed, after 30 s', f'ip-probe-cat-new-b')
        for tag in ('old', 'new'):
            print(f'VERDICT B ({tag} filter): ' + '; '.join(f'{k[1]}=HTTP {v[0]}' + (' (old good answer kept)' if k[1] in (3, 5) and 'entries' in v[1] else '') for k, v in res.items() if k[0] == tag))
    finally:
        cleanup()
        print(f'namespace {NS} removed')


if __name__ == '__main__':
    main()
