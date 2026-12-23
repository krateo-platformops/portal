#!/usr/bin/env python3
"""The shared composition-resources defines (portal.compositionResourcesSteps / portal.compositionResourcesFilter), parameterised on the focus composition.

They were extracted from the compositions page's composition-resources RESTAction so another RESTAction (the dashboard's first-composition card) can classify ONE focus
composition the same way. Two things must hold: (1) the compositions page renders exactly what it rendered before, which every composition test over its jq already
asserts, and (2) the parameters reach every site that selects the composition. This renders the compositions-page chart with a test template that includes both defines
with a DIFFERENT focus (`.focus.name`, `.focus.ns`, `.after` stage `kinds`) and requires: the three steps are there, `found` depends on the named stage, the focus
expressions are used at every selection site (the found iterator, the found filter, the apiresources and resources iterators, the final filter) and the request-extras
default (`.extras.name`, `.name`) appears nowhere. A control renders with the defaults and requires the opposite.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
REPO = os.path.dirname(HERE)

def _found_rows_text():
    """the expression portal.foundRows renders for a page that does not focus by name: the list read and the by-name read, each composition once"""
    src = open(os.path.join(REPO, 'helm', 'portal', 'templates', '_composition-resources.tpl'), encoding='utf-8').read()
    m = re.search(r'define "portal\.foundRows" -\}\}\n\{\{- if not \.focusRoot -\}\}\n(.*?)\n\{\{- else -\}\}', src, re.S)
    return m.group(1)
FOUND_ROWS = _found_rows_text()


def render(args_steps, args_filter):
    with tempfile.TemporaryDirectory() as tmp:
        c = os.path.join(tmp, 'c')
        shutil.copytree(CHART, c)
        meta = os.path.join(c, 'Chart.yaml')
        txt = open(meta, encoding='utf-8').read().replace('CHART_VERSION', '0.0.0')
        open(meta, 'w', encoding='utf-8').write(txt)
        with open(os.path.join(c, 'templates', 'zz-test.yaml'), 'w', encoding='utf-8') as fh:
            fh.write('apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: shared-test\n  namespace: x\ndata:\n  steps: |\n'
                     '{{- include "portal.compositionResourcesSteps" (dict "ctx" . ' + args_steps + ') | nindent 4 }}\n'
                     '  filter: |\n{{- include "portal.compositionResourcesFilter" (dict "ctx" . ' + args_filter + ') | nindent 4 }}\n')
        out = subprocess.run(['helm', 'template', 't', c], capture_output=True, text=True, check=True).stdout
    doc = next(d for d in yaml.safe_load_all(out) if d and d.get('kind') == 'ConfigMap' and d['metadata']['name'] == 'shared-test')
    return doc['data']['steps'], doc['data']['filter']


def main():
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')
    focus_steps = '"after" "kinds" "nameRoot" ".focus.name" "nsRoot" ".focus.ns" "nameExtra" ".focus.name" "nsExtra" ".focus.ns"'
    focus_filter = '"nameRoot" ".focus.name" "nsRoot" ".focus.ns"'
    steps, filt = render(focus_steps, focus_filter)
    parsed = yaml.safe_load(steps)
    check('four steps: found, its by-name twin, apiresources, resources', [s['name'] for s in parsed], ['found', 'foundShared', 'apiresources', 'resources'])
    check('found depends on the stage the caller names', parsed[0]['dependsOn']['name'], 'kinds')
    check('found iterator selects by the focus', '.focus.ns // ""' in parsed[0]['dependsOn']['iterator'] and '.focus.name // ""' in parsed[0]['dependsOn']['iterator'], True)
    check('found filter selects by the focus', '(.focus.name // "") as $n | (.focus.ns // "") as $ns' in parsed[0]['filter'], True)
    check('apiresources and resources iterators select by the focus', all('.focus.name as $n | .focus.ns as $ns' in s['dependsOn']['iterator'] for s in parsed[2:]), True)
    check('the final filter selects by the focus', '(.focus.name) as $n | (.focus.ns) as $ns' in filt, True)
    check('no request-extras default is left anywhere', ('.extras.name' in steps, '.extras.name' in filt, '(.name) as $n' in filt, '.name as $n | .namespace' in steps), (False, False, False, False))
    d_steps, d_filt = render('"after" "namedkind" "nameRoot" ".name" "nsRoot" ".namespace" "nameExtra" ".extras.name" "nsExtra" ".extras.namespace"', '"nameRoot" ".name" "nsRoot" ".namespace"')
    check('control: the defaults are the compositions page\'s (the extras at the found filter, the root at the rest)',
          ('.extras.name' in d_steps, '(.name) as $n | (.namespace) as $ns' in d_filt, '.focus' in d_steps or '.focus' in d_filt), (True, True, False))
    check('control: the focus render differs from the default render', (steps != d_steps, filt != d_filt), (True, True))
    # BY NAME (focusRoot): the focus is a stage result a step filter cannot read, so it rides the iterator and `found` GETs the one object.
    n_steps, _ = render('"after" "x" "focusRoot" ".focusRow" "nameRoot" ".focusRow.name" "nsRoot" ".focusRow.namespace"', '"nameRoot" ".focusRow.name" "nsRoot" ".focusRow.namespace"')
    nf = yaml.safe_load(n_steps)[0]
    check('by name: found GETs the composition at its own path as the caller (no userAccessFilter, no list path)',
          (nf['path'], 'userAccessFilter' in nf, nf['verb']),
          ('${ "/apis/composition.krateo.io/" + (.version) + "/namespaces/" + (.namespace) + "/" + (.plural) + "/" + (.name) }', False, 'GET'))
    check('by name: the iterator reads the focus from the dict and yields nothing when any part is missing',
          ('.focusRow' in nf['dependsOn']['iterator'], 'then [] else [ $f ] end' in nf['dependsOn']['iterator'], '.crds' in nf['dependsOn']['iterator']), (True, True, False))
    d_steps_all = d_steps
    n_steps2, n_filt2 = render('"after" "x" "focusRoot" ".focusRow" "nameRoot" ".focusRow.name" "nsRoot" ".focusRow.namespace"', '"nameRoot" ".focusRow.name" "nsRoot" ".focusRow.namespace" "focusRoot" ".focusRow"')
    check('by name: no mineOf / metaOf call takes the route\'s apiVersion / kind extras, each takes empty strings',
          (any(f'{fn}(.found; $n; $ns; (.apiVersion' in x for x in (n_steps2, n_filt2) for fn in ('mineOf', 'metaOf')), n_steps2.count('mineOf(.found; $n; $ns; ""; "")'), n_filt2.count('metaOf(.found; $n; $ns; ""; "")') > 0), (False, 2, True))
    check('control: without focusRoot those calls take the extras (the compositions page)',
          (all('mineOf(' + FOUND_ROWS + '; $n; $ns; (.apiVersion // ""); (.kind // ""))' in x for x in (d_steps_all,)), 'metaOf(' + FOUND_ROWS + '; $n; $ns; (.apiVersion // ""); (.kind // ""))' in d_filt), (True, True))
    check('by name: the filter does not select by name', ('$n' in nf['filter'] and 'select(.metadata.name == $n' in nf['filter']), False)
    import json
    body = nf['filter']
    one = {'apiVersion': 'composition.krateo.io/v1', 'kind': 'WebApp', 'metadata': {'name': 'a', 'namespace': 'ns1'}, 'status': {'managed': [], 'conditions': []}}
    def run(found):
        r = subprocess.run(_jqprog.argv('jq', body), input=json.dumps({'found': found}), capture_output=True, text=True)
        return r.returncode, r.stdout.strip()[:300], r.stderr.strip()[:200]
    rc, out, err = run(one)
    check('by name: the found filter accepts the one object and emits its meta entry', (rc, '"_meta":true' in out and '"_cn":"a"' in out, err), (0, True, ''))
    rc, out, err = run({'kind': 'Status', 'status': 'Failure', 'code': 404})
    check('by name: a 404 Status emits no entry', (rc, out), (0, ''))
    print(f'composition resources shared: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
