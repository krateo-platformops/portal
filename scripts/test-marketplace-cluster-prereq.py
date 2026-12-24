#!/usr/bin/env python3
"""The Marketplace entry's prerequisites say whether a target cluster is connected, read as the caller.

A KubernetesTarget the caller may list and the pickers' own rule calls usable (Healthy, Ready not False, not below the floor, class "ok" from _target-health.tpl) makes the row met and names it;
targets listed but none usable: not met; no target visible: NO row (undecidable from here: the access filter drops what the caller may not list without a trace). The row never blocks. An entry
with no version has no row. Also checked: the stage reads the collection endpoint under the caller's own list grant, and projects the row with the shared defs.
Usage: test-marketplace-evidence.py. Exit code = failed checks."""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import importlib.util, json, os, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
HELM = os.path.join(HERE, '..', 'helm')
_s = importlib.util.spec_from_file_location('ler', os.path.join(HERE, 'lint-extras-read.py'))
L = importlib.util.module_from_spec(_s); _s.loader.exec_module(L)

def jq(prog, data):
    with tempfile.NamedTemporaryFile('w', suffix='.json') as f:
        json.dump(data, f); f.flush()
        p = subprocess.run(_jqprog.argv('jq', prog) + [f.name], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:400])
    return json.loads(p.stdout.splitlines()[0])

def entry():
    return {'name': 'shop', 'version': '1.3.0', 'description': 'd', 'urls': ['https://ex/shop-1.3.0.tgz'], 'annotations': {'krateo.io/kind': 'outcome'}}
fails = []
def expect(what, got, want):
    if got != want: fails.append('%s: got %r, want %r' % (what, got, want))

def main():
    docs, err = L.render(os.path.join(HELM, 'marketplace-page'))
    if docs is None:
        print('FAIL helm template: %s' % err); return 1
    ra = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'marketplace-detail'][0]['spec']
    det = ra['filter']
    stage = [st for st in ra['api'] if st.get('name') == 'targets'][0]
    expect('the stage lists the collection as the caller (access filter on list, no namespace)', (stage['path'], stage['verb'], stage['userAccessFilter']['verb'], stage['userAccessFilter']['resource'], 'namespaceFrom' in stage['userAccessFilter'], stage.get('continueOnError')),
           ('/apis/core.krateo.io/v1alpha1/kubernetestargets', 'GET', 'list', 'kubernetestargets', False, True))
    # the stage's own filter turns the apiserver's list into rows; run it on planted targets
    def tgt(name, conn='Healthy', ready='True', version='v1.36.1', reason=''):
        c = {'type': 'Ready', 'status': ready}
        if reason: c['reason'] = reason
        return {'metadata': {'name': name, 'namespace': 'krateo-system'}, 'status': {'connectionStatus': conn, 'version': version, 'conditions': [c]}}
    def rows(*ts): return jq(stage['filter'], {'targets': {'items': list(ts)}})
    def prereq(targets):
        data = {'name': 'shop', 'catalog': {'entries': {'shop': [entry()]}}, 'operators': {'entries': {}}, 'compdefs': {'items': []}, 'targets': targets}
        o = jq(det, data)
        return [(r['name'], r['state'], r['labelKey'], r['labelParams']) for r in o['prerequisites'] if r['name'] == 'A target cluster that is connected'], o
    ok = rows(tgt('hub'), tgt('gke-eu'), tgt('old', version='v1.31.2'), tgt('dead', conn='Down'))
    expect('stage: a target is ok when Healthy, Ready and not below the floor; Down and below the floor are not', [(r['name'], r['class']) for r in ok], [('hub', 'ok'), ('gke-eu', 'ok'), ('old', 'below'), ('dead', 'down')])
    row, _ = prereq(ok)
    expect('met: names the usable clusters, with a count', row, [('A target cluster that is connected', 'met', 'app.marketplace.detail.row-cluster-met', {'count': 2, 'names': 'gke-eu, hub'})])
    row, _ = prereq(rows(tgt('old', version='v1.31.2'), tgt('dead', conn='Down')))
    expect('CONTROL not met: targets are listed and none is usable', row, [('A target cluster that is connected', 'notmet', 'app.marketplace.detail.row-cluster-none', {'count': 0, 'names': ''})])
    row, o = prereq([])
    expect('CONTROL no target visible: no row (never "none")', row, [])
    row, o2 = prereq(None)
    expect('CONTROL the stage failed: no row either', row, [])
    _, o3 = prereq(ok)
    expect('met row counts as met in the summary, and nothing blocks', (o3['prerequisitesParams']['met'], o3['prerequisitesParams']['notmet']), (1, 0))
    # WHAT HAPPENS IF YOU INSTALL WITH A PREREQUISITE NOT MET: the line is drawn only when something is not met or not found
    row, on = prereq(rows(tgt('old', version='v1.31.2')))
    expect('the "nothing stops you" line is wanted when a prerequisite is not met', on['prerequisitesUnmet'], True)
    expect('CONTROL ... and not when every prerequisite is met (here only the connected cluster)', o3['prerequisitesUnmet'], False)
    panels = [d for d in docs if d.get('kind') == 'Paragraph' and d['metadata']['name'] == 'marketplace-detail-prereqs-unmet'][0]['spec']['widgetData']
    expect('the line is keyed', (panels['textKey'], panels['type']), ('app.marketplace.detail.prereq-unmet-proceed', 'secondary'))
    card = [d for d in docs if d.get('kind') == 'Card' and any(r['id'] == 'paragraph-marketplace-detail-prereqs-unmet' for r in d['spec']['resourcesRefs']['items'])]
    expect('mounted in the prerequisites card behind the flag', len(card) == 1 and 'prerequisitesUnmet' in card[0]['spec']['widgetDataTemplate'][0]['expression'], True)
    for f in fails: print('FAIL ' + f)
    if fails: print('FAIL (%d failure(s))' % len(fails)); return 1
    print('[PASS] marketplace entry: the target-cluster prerequisite is read as the caller, never claims "none" from an empty read')
    return 0

if __name__ == '__main__':
    sys.exit(main())
