#!/usr/bin/env python3
"""blueprint-palette asks the caller's own RBAC, with `access` stages, whether they may list CRDs and CompositionDefinitions cluster-wide.

A denial is content, not an empty list: a caller who may not list gets an empty (narrowed) list from snowplow's cache, and the palette must say "refused", not "nothing installed".
mayListCrds and mayListCompdefs are bare access stages (no verb, path, headers or payload) whose namespace is written EMPTY on purpose: a cluster-wide list is a cluster-wide question.
The filter is run over: allowed (lists as they are); a no (that class is a 403 record, even over an empty list); no answer with an EMPTY list (the class is the stage's own
error, never "none"); no answer with a list that has items (the stage claims nothing about it). Controls: a no on one class leaves the other class as its list; an
answer entry that is not allowed is not read as "no answer". Uses `helm` and `jq`. Exit code = failures."""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
fails = []


def check(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        c = os.path.join(tmp, 'c')
        shutil.copytree(os.path.join(ROOT, 'helm', 'portal'), c)
        meta = os.path.join(c, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.0-test').replace('APP_VERSION', '0.0.0-test').replace('SOURCE_REF', '0.0.0-test')
        open(meta, 'w').write(text)
        out = subprocess.run(['helm', 'template', 't', c, '--namespace', 'krateo-system', '--show-only', 'templates/restaction.blueprint-palette.yaml'],
                             capture_output=True, text=True, check=True).stdout
    return yaml.safe_load(out)


def jq(prog, data):
    p = subprocess.run(_jqprog.argv('jq', prog), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise AssertionError(p.stderr.strip()[:400])
    return json.loads(p.stdout)


def main():
    ra = render()
    stages = {s['name']: s for s in ra['spec']['api']}
    for name, group, resource in (('mayListCrds', 'apiextensions.k8s.io', 'customresourcedefinitions'), ('mayListCompdefs', 'core.krateo.io', 'compositiondefinitions')):
        st = stages[name]
        check(f'{name}: a bare access stage', [k for k in ('verb', 'path', 'headers', 'payload', 'endpointRef') if k in st], [])
        check(f'{name}: lists {resource}, cluster-wide on purpose (empty namespace, no name)', st['access'], {'verb': 'list', 'group': group, 'resource': resource, 'namespace': ''})
    prog = ra['spec']['filter']
    ans = lambda g, r, allowed: [{'verb': 'list', 'group': g, 'resource': r, 'namespace': '', 'name': '', 'allowed': allowed}]
    crd = lambda allowed: ans('apiextensions.k8s.io', 'customresourcedefinitions', allowed)
    cd = lambda allowed: ans('core.krateo.io', 'compositiondefinitions', allowed)
    kinds, items = [{'group': 'g', 'kind': 'K', 'plural': 'ks'}], [{'name': 'bp', 'namespace': 'krateo-system'}]
    out = jq(prog, {'crds': kinds, 'compdefs': items, 'mayListCrds': crd(True), 'mayListCompdefs': cd(True)})
    check('allowed: the lists as they are', (out['custom'], [i['name'] for i in out['compositions']['items']]), ({'kinds': kinds}, ['bp']))
    out = jq(prog, {'crds': [], 'compdefs': [], 'mayListCrds': crd(True), 'mayListCompdefs': cd(True)})
    check('allowed over nothing installed: empty lists, not errors', (out['custom'], out['compositions']), ({'kinds': []}, {'items': []}))
    out = jq(prog, {'crds': [], 'compdefs': [], 'mayListCrds': crd(False), 'mayListCompdefs': cd(False)})
    check('a no: both classes are a 403 record, even over an empty list', (out['custom']['error']['code'], out['compositions']['error']['code']), (403, 403))
    out = jq(prog, {'crds': kinds, 'compdefs': [], 'mayListCrds': crd(True), 'mayListCompdefs': cd(False)})
    check('CONTROL a no on one class leaves the other as its list', (out['custom'], out['compositions']['error']['code']), ({'kinds': kinds}, 403))
    out = jq(prog, {'crds': [], 'compdefs': []})
    check('no answer over an EMPTY list: an error that says it could not check, never "none"', ('kinds' in out['custom'], 'items' in out['compositions'], 'could not check' in out['custom']['error']['message']), (False, False, True))
    out = jq(prog, {'crds': kinds, 'compdefs': items})
    check('no answer over a list with items: the stage claims nothing about it', (out['custom'], [i['name'] for i in out['compositions']['items']]), ({'kinds': kinds}, ['bp']))
    out = jq(prog, {'crds': [], 'compdefs': [], 'mayListCrds': [], 'mayListCompdefs': []})
    check('CONTROL an empty answer list is "not known", not a no', (out['custom']['error']['code'] != 403, out['compositions']['error']['code'] != 403), (True, True))
    print('[%s] blueprint-palette: the two list questions are access stages and the palette tells a refusal from nothing installed' % ('FAIL' if fails else 'PASS'))
    for f in fails:
        print('        ' + f)
    return len(fails)


if __name__ == '__main__':
    sys.exit(main())
