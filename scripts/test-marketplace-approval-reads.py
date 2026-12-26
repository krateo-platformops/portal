#!/usr/bin/env python3
"""Who sees "Approved here" in the Marketplace: ONE NAMED READ of blueprint-record-<name>, never a list of the records namespace.

A reader (devs) holds `get` on ConfigMaps in the records namespace and no `list` (blueprints-page rbac.evidence-readers.yaml). The grid, the entry page and the install form used to
LIST the namespace: refused for such a reader, which read as "no record", so an approved blueprint showed "Community" and, with the community switch off, disappeared. Checked here, over the
RESTActions as rendered by helm template:
  - the three RESTActions read the record by name through an iterator step; the grid asks the caller's RBAC first (access stages): ONE list where the caller may list, named reads where they may only get, NO read where neither;
  - the grid's iterator names each OUTCOME once (registry copies and operators included or left out as they are), the entry page's and the form's the one blueprint;
  - a record answered: "Approved here" (even when the list would have been refused);
  - 404 for a name: no record, "Community", no line: the answer is "not approved";
  - 403, a failure, or an error that names no record: NOT KNOWN: the card stays in the first view WITHOUT a badge (never "Community", never hidden), and ONE line above the list says so (denied or unread);
  - CONTROLS: a mix (some 404, some 200) draws no line; a Krateo certified card is not touched by an unread record; the entry page says "denied" / "unread" in the evidence, and a plain 404 is the reader's own "none".
Usage: test-marketplace-approval-reads.py. Exit code = failed checks."""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
from _liveparts import live_as_parts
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

DIG = 'sha256:' + 'a' * 64
def entry(name, digest=DIG, kind='outcome', certified=False):
    ann = {'krateo.io/kind': kind, 'krateo.io/category': 'database'} if kind else {}
    e = {'name': name, 'description': name, 'version': '1.0.0', 'created': '2026-01-01T00:00:00Z', 'keywords': [], 'urls': ['https://ex/%s-1.0.0.tgz' % name], 'annotations': ann, 'digest': digest}
    if certified: e['certified'] = 'true'
    return [e]
def rec(name, digest=DIG):
    return {'name': 'blueprint-record-' + name, 'data': {'chart.digest': digest, 'validated.digest': digest, 'validated.by': 'ann', 'validated.at': '2026-12-05T10:00:00Z', 'approved.by': 'bob', 'approved.digest': digest}}
def status(code, name):
    if code == 404: return {'kind': 'Status', 'status': 'Failure', 'reason': 'NotFound', 'code': 404, 'message': 'configmaps "blueprint-record-%s" not found' % name, 'details': {'name': 'blueprint-record-' + name, 'kind': 'configmaps'}}
    if code == 403: return {'kind': 'Status', 'status': 'Failure', 'reason': 'Forbidden', 'code': 403, 'message': 'configmaps "blueprint-record-%s" is forbidden: User "ada" cannot get resource "configmaps" in API group "" in the namespace "krateo-blueprint-records"' % name, 'details': {'name': 'blueprint-record-' + name, 'kind': 'configmaps'}}
    return 'Get "https://10.0.0.1/api/v1/namespaces/x/configmaps/blueprint-record-%s": context deadline exceeded' % name

fails = []
def expect(what, got, want):
    if got != want: fails.append('%s: got %r, want %r' % (what, got, want))

def main():
    docs, err = L.render(os.path.join(HELM, 'marketplace-page'))
    if docs is None:
        print('FAIL helm template: %s' % err); return 1
    ras = {d['metadata']['name']: d['spec'] for d in docs if d.get('kind') == 'RESTAction'}
    # 1. the reads: by name, through an iterator
    for ra in ('blueprints-catalog', 'marketplace-detail', 'blueprint-install-formdef'):
        step = [s for s in ras[ra]['api'] if s['name'] == 'records'][0]
        # the path is a jq expression for the catalog (a list or one record) and a plain text for the others: evaluate it
        pe = step['path'].strip()
        named = jq(pe[2:-1], {'name': 'x'}) if pe.startswith('${') else pe
        expect(ra + ': the record is read by NAME', '/configmaps/blueprint-record-' in named and not named.rstrip('/').endswith('/configmaps'), True)
        expect(ra + ': one read per name (an iterator)', bool((step.get('dependsOn') or {}).get('iterator')), True)
        expect(ra + ': a failure does not stop the page', (step.get('continueOnError'), step.get('errorKey')), (True, 'recordsError'))
    # 2. the iterators
    gstep = [s for s in ras['blueprints-catalog']['api'] if s['name'] == 'records'][0]
    cat = {'entries': {'db': entry('db'), 'vm': entry('vm'), 'lib': entry('lib', kind=None), 'op': entry('op', kind='operator'), 'db~acme': entry('db')}}
    names = jq(gstep['dependsOn']['iterator'], {'catalog': cat, 'operators': {'entries': {}}})
    expect('grid iterator: each outcome once (registry copy folded, library and operator left out)', sorted(n['name'] for n in names), ['db', 'vm'])
    allow = lambda a: [{'allowed': a, 'evaluated': True}]
    it = gstep['dependsOn']['iterator']
    expect('grid iterator: may LIST the records: ONE list, no name', jq(it, {'catalog': cat, 'mayListRecords': allow(True), 'mayGetRecords': allow(True)}), [{'list': True}])
    expect('grid iterator: may only GET: one read per outcome', sorted(n['name'] for n in jq(it, {'catalog': cat, 'mayListRecords': allow(False), 'mayGetRecords': allow(True)})), ['db', 'vm'])
    expect('grid iterator: may neither: NO read at all', jq(it, {'catalog': cat, 'mayListRecords': allow(False), 'mayGetRecords': allow(False)}), [])
    expect('grid iterator: access could not be asked: read by name as before', sorted(n['name'] for n in jq(it, {'catalog': cat, 'mayListRecords': None, 'mayGetRecords': None})), ['db', 'vm'])
    expect('grid iterator: the live index and a registry file add their outcomes', sorted(n['name'] for n in jq(it, {**live_as_parts({'catalog': {'entries': {}}, 'catalogLive': {'entries': {'lv': [dict(entry('lv')[0], sources=['https://github.com/krateo-blueprints/lv'])]}}}, raw=False), 'registryIndex': {'r.json': json.dumps({'entries': {'rg~r': entry('rg')}}), '_registries.json': '[]'}})), ['lv', 'rg'])
    gp = gstep['path'].strip()[2:-1]
    expect('grid path: a list names the namespace, an item the record', (jq(gp, {'list': True}), jq(gp, {'name': 'x'}), jq(gp, {'list': False, 'name': 'y'})), ('/api/v1/namespaces/krateo-blueprint-records/configmaps', '/api/v1/namespaces/krateo-blueprint-records/configmaps/blueprint-record-x', '/api/v1/namespaces/krateo-blueprint-records/configmaps/blueprint-record-y'))
    astep = {s['name']: s for s in ras['blueprints-catalog']['api']}
    expect('grid: the two access questions are asked of the caller, in order, before the reads', (astep['mayListRecords']['access']['verb'], astep['mayGetRecords']['access']['verb'], astep['mayGetRecords']['dependsOn']['name'], astep['records']['dependsOn']['name']), ('list', 'get', 'mayListRecords', 'mayGetRecords'))
    dstep = [s for s in ras['marketplace-detail']['api'] if s['name'] == 'records'][0]
    expect('entry iterator: the one blueprint, registry suffix cut', jq(dstep['dependsOn']['iterator'], {'name': 'db~acme'}), [{'name': 'db'}])
    expect('entry iterator: an invalid name makes no call', jq(dstep['dependsOn']['iterator'], {'name': '../x'}), [])
    # 3. the grid
    g = ras['blueprints-catalog']['filter']
    base = {'community': '', 'catalog': {'entries': {'db': entry('db'), 'vm': entry('vm'), 'kc': entry('kc', certified=True)}}, 'operators': {'entries': {}}, 'compdefs': {'items': []}}
    def grid(records, errors, community='', access=None):
        d = dict(base, community=community)
        if access: d.update(access)
        if records is not None: d['records'] = records
        if errors is not None: d['recordsError'] = errors
        o = jq(g, d)
        return o, {c['name']: c for c in o['cards']}, [o['approvalNoteKey']] if o['approvalNoteKey'] else []
    o, c, line = grid([rec('db')], [status(404, 'vm')], community='1')
    expect('record answered, the other 404: db approved, vm community, no line', (c['db']['certLabel'], c['vm']['certLabel'], line), ('Approved here', 'Community', []))
    o, c, line = grid([rec('db')], [status(404, 'vm')])
    expect('404 hides vm without the switch (as today), db and the certified one stay', sorted(c), ['db', 'kc'])
    o, c, line = grid([rec('db')], [status(403, 'vm')])
    expect('db answered, vm refused: db approved, vm has no badge but is shown, ONE line (denied)', (c['db']['certLabel'], c['vm']['certLabel'], c['vm']['certKey'], sorted(c), line), ('Approved here', '', '', ['db', 'kc', 'vm'], ['app.marketplace.grid.approved-denied']))
    o, c, line = grid(None, None, access={'mayListRecords': allow(False), 'mayGetRecords': allow(False)})
    expect('may read no record (no read was made): every card without a badge, shown, ONE line (denied), no switch', (sorted(c), [c[k]['certLabel'] for k in sorted(c)], line, o['communityToggle']), (['db', 'kc', 'vm'], ['', 'Krateo certified', ''], ['app.marketplace.grid.approved-denied'], []))
    o, c, line = grid([rec('db')], None, community='1', access={'mayListRecords': allow(True), 'mayGetRecords': allow(True)})
    expect('may LIST: the one list answered with db only: db approved, vm Community (a list is a complete answer)', (c['db']['certLabel'], c['vm']['certLabel'], line), ('Approved here', 'Community', []))
    o, c, line = grid(None, [status(403, 'db'), status(403, 'vm')])
    expect('nobody knows who approved what: no Community card, so the Include community switch is not offered (nothing can be hidden)', o['communityToggle'], [])
    expect('CONTROL both refused (devs today): both cards shown without a badge, never Community, one line', ([c[n]['certLabel'] for n in ('db', 'vm')], sorted(c), line), (['', ''], ['db', 'kc', 'vm'], ['app.marketplace.grid.approved-denied']))
    expect('CONTROL the certified card keeps its badge', c['kc']['certLabel'], 'Krateo certified')
    o, c, line = grid(None, [status(0, 'db'), status(0, 'vm')])
    expect('no answer (timeout): not known, the line says it could not be read', ([c[n]['certLabel'] for n in ('db', 'vm')], line), (['', ''], ['app.marketplace.grid.approved-unread']))
    o, c, line = grid(None, ['context deadline exceeded'])
    expect('an error that names no record: not known for the cards without an answer', (c['db']['certLabel'], line), ('', ['app.marketplace.grid.approved-unread']))
    o, c, line = grid(None, [status(404, 'db'), status(404, 'vm')], community='1')
    expect('CONTROL every name 404: Community, no line', ([c[n]['certLabel'] for n in ('db', 'vm')], line), (['Community', 'Community'], []))
    o, c, line = grid([], [], community='1')
    expect('CONTROL no error at all and no record: as before (Community, no line)', (c['db']['certLabel'], line), ('Community', []))
    # 4. the entry page
    d = ras['marketplace-detail']['filter']
    ent = {'name': 'db', 'catalog': {'entries': {'db': entry('db')}}, 'operators': {'entries': {}}, 'compdefs': {'items': []}, 'rollout': {}}
    def page(**kw):
        return jq(d, dict(ent, **kw))
    o = page(records=[rec('db')])
    expect('entry: the named record read: approved here', (o['approved'], o['evidence']['groups']['approved']['head']['titleKey']), (True, 'app.blueprints.detail.evidence-head-approved'))
    o = page(recordsError=[status(404, 'db')])
    expect('entry: 404 is the reader own none: no record, not "could not be read"', (o['evidence']['groups']['approved']['head']['titleKey'], o['certApprovedKey']), ('app.blueprints.detail.evidence-head-approved-not', 'app.marketplace.detail.cert-approved-after-install'))
    o = page(recordsError=[status(403, 'db')])
    expect('entry: 403 is said in the evidence, with no row', (o['evidence']['show'], o['evidence']['groups']['approved']['head']['titleKey'], o['evidence']['groups']['approved']['rows']), (True, 'app.marketplace.grid.approved-denied', []))
    o = page(recordsError=[status(0, 'db')])
    expect('entry: no answer is "could not be read"', o['evidence']['groups']['approved']['head']['titleKey'], 'app.marketplace.grid.approved-unread')
    hdr = [x for x in docs if x.get('kind') == 'PageHeader' and x['metadata']['name'] == 'marketplace-detail-page-header' or (x.get('kind') == 'PageHeader' and 'marketplace-detail' in x['metadata']['name'])][0]
    tx = [t for t in hdr['spec']['widgetDataTemplate'] if t['forPath'] == 'tags'][0]['expression'].strip()
    tx = tx[2:-1].strip() if tx.startswith('${') else tx
    def tags(**kw): return [t['label'] for t in jq(tx, dict({'found': True, 'certified': False, 'approved': False, 'registryName': ''}, **kw))]
    expect('header: a not approved blueprint says Community', tags(), ['Community'])
    expect('header: a record that could not be read says nothing (never Community)', tags(approvalUnknown=True), [])
    expect('header: approved still says Approved here', tags(approved=True), ['Approved here'])
    o = page(recordsError=[status(403, 'db')])
    expect('entry: a refused record sets approvalUnknown, a 404 does not', (o['approvalUnknown'], page(recordsError=[status(404, 'db')])['approvalUnknown']), (True, False))
    # 5. The two widgets that draw the line: the count block lists the note only when the RESTAction named one, and the note says that key (or "could not be read" when it
    #    is somehow absent). Each expression is evaluated here on its own cases and then BROKEN once, to show the check would turn red.
    block = [x for x in docs if x.get('kind') == 'Flex' and x['metadata']['name'] == 'marketplace-count-block'][0]
    note = [x for x in docs if x.get('kind') == 'Paragraph' and x['metadata']['name'] == 'marketplace-approval-note'][0]
    def prog(doc, path):
        e = [t for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path][0]['expression'].strip()
        return e[2:-1].strip() if e.startswith('${') else e
    items_prog, key_prog = prog(block, 'items'), prog(note, 'textKey')
    def ids(p, **kw): return [i['resourceRefId'] for i in jq(p, kw)]
    def block_cases(p):
        return (ids(p, approvalNoteKey=''), ids(p), ids(p, approvalNoteKey='app.marketplace.grid.approved-denied'), ids(p, approvalNoteKey='app.marketplace.grid.approved-unread'))
    want_block = (['marketplace-count'], ['marketplace-count'], ['marketplace-count', 'marketplace-approval-note'], ['marketplace-count', 'marketplace-approval-note'])
    expect('count block: the note is listed only when the RESTAction named a key (readable, nothing to say, denied, unread)', block_cases(items_prog), want_block)
    def key_cases(p):
        return (jq(p, {'approvalNoteKey': 'app.marketplace.grid.approved-denied'}), jq(p, {'approvalNoteKey': 'app.marketplace.grid.approved-unread'}), jq(p, {}))
    want_key = ('app.marketplace.grid.approved-denied', 'app.marketplace.grid.approved-unread', 'app.marketplace.grid.approved-unread')
    expect('approval note: says the key the RESTAction named, "could not be read" when there is none', key_cases(key_prog), want_key)
    # the catalog's own answer feeds them: nothing in the list (no outcomes) and a readable list name no key; an unread one names one.
    o, c, line = grid(None, None, access={'mayListRecords': allow(True), 'mayGetRecords': allow(True)})
    expect('nothing read and nothing wrong (the list answered no record): no note key', (o['approvalNoteKey'], ids(items_prog, approvalNoteKey=o['approvalNoteKey'])), ('', ['marketplace-count']))
    o, c, line = grid({'items': []}, None, access={'mayListRecords': allow(True), 'mayGetRecords': allow(True)})
    expect('an empty list of records, readable: no note key', o['approvalNoteKey'], '')
    o, c, line = grid(None, [status(403, 'db'), status(403, 'vm')])
    expect('unreadable records: the block lists the note and the note says denied', (ids(items_prog, approvalNoteKey=o['approvalNoteKey']), jq(key_prog, {'approvalNoteKey': o['approvalNoteKey']})),
           (['marketplace-count', 'marketplace-approval-note'], 'app.marketplace.grid.approved-denied'))
    o, c, line = grid(None, [status(403, 'db'), status(403, 'vm')], access={'spotlight': 'db'})
    expect('a spotlight address with unreadable records: the note key is still named', o['approvalNoteKey'], 'app.marketplace.grid.approved-denied')
    # the page address: both widgets are keyed on the spotlight (a spotlight address is another cell, so the note of one is not served for another)
    for doc in (block, note):
        expect(doc['metadata']['name'] + ': keyExtras name the spotlight, the page address', 'spotlight' in doc['spec'].get('keyExtras', []), True)
    # CONTROLS: break each expression once; the check above must see it.
    expect('CONTROL the count block turns red when its test is flipped', block_cases(items_prog.replace('!= ""', '== ""')) != want_block, True)
    expect('CONTROL the note turns red when its fallback is dropped', key_cases(key_prog.replace('// "app.marketplace.grid.approved-unread"', '// ""')) != want_key, True)
    expect('CONTROL the note turns red when the key it reads is another', key_cases(key_prog.replace('.approvalNoteKey', '.approvalKey')) != want_key, True)
    if fails:
        print('FAIL'); [print('  ' + f) for f in fails]; return len(fails)
    print('ok'); return 0
if __name__ == '__main__':
    sys.exit(main())
