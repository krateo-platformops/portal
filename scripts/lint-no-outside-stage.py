#!/usr/bin/env python3
"""
lint-no-outside-stage — no RESTAction that reads the Marketplace catalog asks the outside world while a person waits.

WHY. The catalog RESTActions used to carry a `catalogLive` stage: an endpointRef GET of the 5 MB live blueprints index, fetched, parsed and
merged inside every request, never stored by snowplow (an outside stage makes the answer `declined`), so every Marketplace click paid for it
(the first click took 5 s). The registry fetcher merges it once a run now and keeps it in ConfigMaps the RESTActions read by name. This
lint keeps it that way, on the charts as they render:
  1. no RESTAction has a step named `catalogLive` (the old stage) or an endpointRef step that reads the blueprints endpoint
     (`blueprints-endpoint`, or a path under /charts/) while marketplace.source is the default (`configmap`);
  2. a `catalogPart` / `catalogPartMore` step is a bare-path GET, with no endpointRef, of the parts its iterator names (portal.catalogPartNames);
  3. the RESTActions that show the catalog (READERS) have that step; those about ONE blueprint (ONE_PART) name the part(s) that hold it and never all
     eight: reading and parsing the whole catalogue for one entry was most of what those pages cost;
  4. CONTROLS: a rendered RESTAction given the old stage is flagged by the same rules.
Usage: lint-no-outside-stage.py. Needs helm. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

ONE_PART = {'blueprint-detail', 'marketplace-detail', 'blueprint-install-origin', 'blueprint-install-formdef', 'composition-detail-catalog'}
READERS = ONE_PART | {'blueprints-catalog'}


def findings(ras, live=True):
    out = []
    for chart, ra in ras:
        name = ra['metadata']['name']
        api = ra['spec'].get('api') or []
        for s in api:
            n = s.get('name', '')
            ref = s.get('endpointRef') or {}
            if n == 'catalogLive':
                out.append(f'{chart}/{name}: the old stage `catalogLive` is back')
            if ref.get('name') == 'blueprints-endpoint' or (ref and str(s.get('path', '')).startswith('/charts/')):
                out.append(f'{chart}/{name}: step {n} reads the blueprints endpoint (an outside stage)')
            if n.startswith('catalogPart'):
                it = str((s.get('dependsOn') or {}).get('iterator') or '')
                if ref or s.get('verb') != 'GET' or not str(s.get('path', '')).endswith('/configmaps/" + .part }') or '"blueprints-catalog-index-charts-" + tostring' not in it or 'catalogPartOf' not in it:
                    out.append(f'{chart}/{name}: step {n} must be a bare GET of the catalog parts its iterator names, got {s.get("path")}')
        it = [str((s.get('dependsOn') or {}).get('iterator') or '') for s in api if s.get('name') == 'catalogPart']
        if name in READERS and len(it) != (1 if live else 0):
            out.append(f'{chart}/{name}: shows the catalog, so it reads its parts in one step (catalogPart), got {len(it)}')
        if name in ONE_PART and any('range(' in i for i in it):
            out.append(f'{chart}/{name}: is about one blueprint, so it reads the part that holds it, not a range of parts')
    return out


def main():
    docs = tbi.render_portal_and_pages()
    ras = [(d['metadata'].get('namespace', ''), d) for d in docs if d['kind'] == 'RESTAction']
    fails = findings(ras)
    for f in fails:
        print('FAIL ' + f)
    checked = sum(1 for _, r in ras if any(s.get('name') == 'catalogPart' for s in r['spec'].get('api') or []))
    print(f'{len(ras)} RESTActions, {checked} read the catalog parts, {len(fails)} finding(s)')
    if checked < 6:
        print(f'FAIL only {checked} RESTActions read the catalog parts: a run that checked fewer than the six is not a clean run')
        fails.append('few')
    # CONTROLS
    victim = next(r for _, r in ras if any(s.get('name') == 'catalogPart' for s in r['spec'].get('api') or []))
    bad = copy.deepcopy(victim)
    bad['spec']['api'].insert(0, {'name': 'catalogLive', 'endpointRef': {'name': 'blueprints-endpoint', 'namespace': 'x'}, 'path': '/charts/blueprints/index.yaml', 'verb': 'GET'})
    if len(findings([('c', bad)])) < 2:
        print('FAIL CONTROL: the old catalogLive stage was not flagged')
        fails.append('control1')
    bad2 = copy.deepcopy(victim)
    for s in bad2['spec']['api']:
        if s['name'] == 'catalogPart':
            s['endpointRef'] = {'name': 'blueprints-endpoint', 'namespace': 'x'}
    if not findings([('c', bad2)]):
        print('FAIL CONTROL: a part read through an endpoint was not flagged')
        fails.append('control2')
    detail = next(r for _, r in ras if r['metadata']['name'] == 'blueprint-detail')
    bad3 = copy.deepcopy(detail)
    for s in bad3['spec']['api']:
        if s['name'] == 'catalogPart':
            s['dependsOn']['iterator'] = '[ range(0; 8) | catalogPartOf(.; 8) | { part: ("blueprints-catalog-index-charts-" + tostring) } ]'
    if not findings([('c', bad3)]):
        print('FAIL CONTROL: a page about one blueprint that reads all eight parts was not flagged')
        fails.append('control3')
    sys.exit(len(fails))


main()
