#!/usr/bin/env python3
"""The catalog step of the ConfigMap branch answers null, never a jq error, when the index is missing or broken.

portal.catalogStep (copied into seven charts) reads the catalog ConfigMap and parses `<index>-index.json` with fromjson.
A ConfigMap that exists without that key, or with text that is not JSON, made the step filter raise, and what a step
filter does on an error is not a thing a page can show. The filter now answers null for both, so the page sees "the
index was not read" and says so. This runs the filter of every copy over four ConfigMaps, bare and with a post filter,
and holds that the two pages which already word an unread index (blueprint-detail, blueprints-catalog) also take a null
catalog as unread.
Usage: test-catalog-step-unread.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=(), valued=())
import glob
import json
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


import os, sys  # noqa: E401,E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _liveparts import as_read  # noqa: E402

def jq(prog, data):
    data = as_read(data)
    p = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True)
    return p.returncode, p.stdout.strip()


def filters(src):
    """The two configmap-branch filter lines of the template, with the template's own substitutions done."""
    out = {}
    for line in src.splitlines():
        m = re.match(r"\s*filter: '(.*)'$", line)
        if m and 'index.json' in line and 'catalogLive' not in line and '["index.json"]' not in line:   # the part steps' filters (catalogLive<i>, catalogPart) are pinned in test-catalog-parts
            f = (m.group(1).replace('{{ "{" }}', '{').replace('{{ "}" }}', '}')
                 .replace('{{ $name }}', 'catalog').replace('{{ $index }}', 'blueprints').replace('{{ $post }}', '.catalog.entries // {}'))
            out['wrapped' if f.startswith('(') and 'indexRead' in f else 'bare'] = f
    return out


cases = {
    'present': ({'catalog': {'data': {'blueprints-index.json': '{"entries":{"a":[{"version":"1"}]}}'}}}, '{"entries":{"a":[{"version":"1"}]}}'),
    'key missing': ({'catalog': {'data': {'operators-index.json': '{}'}}}, 'null'),
    'not json': ({'catalog': {'data': {'blueprints-index.json': 'entries: [a'}}}, 'null'),
    'no data': ({'catalog': {'metadata': {'name': 'x'}}}, 'null'),
}
copies = sorted(glob.glob(os.path.join(REPO, 'helm', '*', 'templates', '_catalog.tpl')))
if len(copies) < 7:
    failures.append(f'expected seven copies of _catalog.tpl, found {len(copies)}')
for path in copies:
    chart = path.split(os.sep)[-3]
    fl = filters(open(path).read())
    if sorted(fl) != ['bare', 'wrapped']:
        failures.append(f'{chart}: filters found {sorted(fl)}')
        continue
    for kind, f in fl.items():
        for name, (data, want) in cases.items():
            rc, out = jq(f, data)
            if kind == 'wrapped' and want != 'null':
                # the wrapped form is `{catalog: <index>} | .catalog.entries // {}`: the entries of the index. An index that was not read stays
                # null: the post filter's own `// {}` must not turn it into an index that was read and is empty (the page could not tell them apart).
                want = json.dumps(json.loads(want)['entries'], separators=(',', ':'))
            if rc != 0 or out != want:
                failures.append(f'{chart} {kind} {name}: rc={rc} {out!r} != {want!r}')

for rel, needle in (('helm/blueprints-page/templates/restaction.blueprint-detail.yaml', 'or $catNull) as $catalogFailed'),
                    ('helm/marketplace-page/templates/restaction.blueprints-catalog.yaml', 'elif $catNull'),
                    ('helm/marketplace-page/templates/restaction.blueprints-catalog.yaml', 'elif $opsNull')):
    if needle not in open(os.path.join(REPO, rel)).read():
        failures.append(f'{rel}: a null index is not taken as unread ({needle})')



# THE FINAL FILTERS. A null index must come out of the two pages that word an unread index as that sentence, and a valid
# empty index must not (the two controls); the existing error key keeps saying it too.
import shutil
import sys
import tempfile
import urllib.parse

import _jqprog
import yaml


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', dst], capture_output=True, text=True, check=True).stdout
    return {d['metadata']['name']: d for d in yaml.safe_load_all(out) if isinstance(d, dict) and d.get('kind') == 'RESTAction'}


def widgets(chart, kind, name):
    """The rendered widget `kind`/`name` of the chart."""
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', dst], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if isinstance(d, dict) and d.get('kind') == kind and d['metadata']['name'] == name][0]


def expr(doc, for_path):
    """The jq of the widget's `${ ... }` template for `for_path`."""
    e = [t for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path][0]['expression'].strip()
    return e[2:-1].strip() if e.startswith('${') else e


def final(doc, data):
    data = as_read(data)
    p = subprocess.run(_jqprog.argv(JQ, doc['spec']['filter']), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode:
        failures.append(f"{doc['metadata']['name']}: the final filter failed: {p.stderr.strip()[:200]}")
        return None
    return json.loads(p.stdout)


EMPTY = {'entries': {}}
cat = render('marketplace-page')['blueprints-catalog']
for label, data, blue, ops in (('both null', {}, True, True),
                               ('blueprints null', {'operators': EMPTY}, True, False),
                               ('operators null', {'catalog': EMPTY}, False, True),
                               ('both read', {'catalog': EMPTY, 'operators': EMPTY}, False, False),
                               ('blueprints error key', {'catalogError': {'message': 'x'}, 'operators': EMPTY}, True, False)):
    out = final(cat, data)
    if out is None:
        continue
    ask = urllib.parse.unquote(out.get('askHref', ''))
    for word, want in (('the blueprints index could not be read', blue), ('the operators index could not be read', ops)):
        if (word in ask) != want:
            failures.append(f'blueprints-catalog {label}: {word!r} in the ask seed is {word in ask}, wanted {want}')

det = render('blueprints-page')['blueprint-detail']
compdef = {'metadata': {'name': 'x', 'namespace': 'ns'}, 'spec': {'chart': {'repo': 'foo', 'version': '1.0.0', 'url': 'https://charts.example/'}}}
base = {'name': 'x', 'namespace': 'ns', 'compdef': compdef}
for label, data, key in (('catalog null', dict(base), 'app.blueprints.detail.latest-catalog-unread'),
                         ('catalog error key', dict(base, catalogError={'message': 'x'}), 'app.blueprints.detail.latest-catalog-unread'),
                         ('catalog read, chart not in it', dict(base, catalog=EMPTY), 'app.blueprints.detail.latest-not-in-catalog')):
    out = final(det, data)
    if out is None:
        continue
    text = json.dumps(out)
    if key not in text:
        failures.append(f'blueprint-detail {label}: {key} not in the answer')
    other = 'app.blueprints.detail.latest-not-in-catalog' if 'unread' in key else 'app.blueprints.detail.latest-catalog-unread'
    if other in text:
        failures.append(f'blueprint-detail {label}: {other} is in the answer as well')


# THE OPERATORS INDEX AND THE DEFINITIONS LOCK. An operators index that was not read cannot say whether a blueprint needs CRDs: the detail page
# says "unchecked" (the sentence it already has for definitions it could not read), never "none", which is a green "nothing needed".
for label, data, want in (('operators null', dict(base, catalog=EMPTY), 'unchecked'),
                          ('operators read, chart not in it', dict(base, catalog=EMPTY, operators=EMPTY), 'none')):
    out = final(det, data)
    if out is not None and (out.get('definitions') or {}).get('state') != want:
        failures.append(f"blueprint-detail {label}: definitions.state is {(out.get('definitions') or {}).get('state')!r}, wanted {want!r}")
if 'if .operators == null then { state: "unchecked"' not in open(os.path.join(REPO, 'helm/blueprints-page/templates/restaction.blueprint-formdef.yaml')).read():
    failures.append('blueprint-formdef: a null operators index is not "unchecked"')

# GLOBAL SEARCH. A blueprint source whose index was not read is named in `unread` (the sentence "Part of the search couldn't be read"),
# like one whose read failed; a read index that has no hit is not.
gs = render('search-page')['global-search']
gbase = {'q': 'ab', 'gateBlueprints': True, 'gateMarketplace': True, 'compdefs': []}
for label, data, want in (('catalog null', dict(gbase), ['blueprint']), ('catalog read', dict(gbase, catalog=[]), []),
                          ('catalog error key', dict(gbase, catalogError={'message': 'x'}), ['blueprint'])):
    out = final(gs, data)
    if out is not None and [u['type'] for u in out.get('unread', [])] != want:
        failures.append(f"global-search {label}: unread is {[u['type'] for u in out.get('unread', [])]}, wanted {want}")


# THE PAGES THAT SAY SO (keys in frontend >= 1.8.243). A catalog that was not read must never be drawn as a catalog that is empty or lacks the name.
NEW_KEYS = {'app.marketplace.grid.unread-title', 'app.marketplace.grid.unread-text', 'app.marketplace.grid.unread-part', 'app.marketplace.detail.catalog-unread',
            'app.marketplace.detail.not-in-catalog', 'app.marketplace.detail.not-in-catalog-installed', 'app.compositions.creates.catalog-unread', 'app.marketplace.install.catalog-unread', 'app.marketplace.install.entry-incomplete', 'app.marketplace.grid.unread-none'}  # unread-none: frontend >= 1.8.248
OUTCOME = {'bp': [{'name': 'bp', 'version': '1.0.0', 'description': 'd', 'annotations': {'krateo.io/kind': 'outcome'}}]}


def entries(e):
    return {'entries': e}


# 1. The Marketplace grid (the Blueprints tab: operators unread does not touch it, see 12a). Both unread, or the one the section lists from unread with nothing else to show: the count line is "couldn't be read" and the note says it is not "empty";
#    one unread while the other has entries: the count stays and one line says the list is not complete; both read and empty keeps the old empty state; both read, no note.
for label, data, want in (('both unread', {}, ('app.marketplace.grid.unread-title', 'app.marketplace.grid.unread-text', {})),
                          ('blueprints unread, operators read empty', {'operators': entries({})}, ('app.marketplace.grid.unread-title', 'app.marketplace.grid.unread-text', {})),
                          ('blueprints read with an outcome, operators unread', {'catalog': entries(OUTCOME)}, ('app.marketplace.grid.empty-community', '', {})),
                          ('blueprints read empty, operators unread', {'catalog': entries({})}, ('app.marketplace.grid.empty-no-outcome-v2', '', {})),
                          ('both read and empty (control)', {'catalog': entries({}), 'operators': entries({})}, ('app.marketplace.grid.empty-no-outcome-v2', '', {}))):
    out = final(cat, data)
    if out is not None and (out.get('countKey'), out.get('indexNoteKey'), out.get('indexNoteParams')) != want:
        failures.append(f"blueprints-catalog {label}: {(out.get('countKey'), out.get('indexNoteKey'), out.get('indexNoteParams'))} != {want}")
op_cat = final(cat, {'section': 'operators', 'catalog': entries({})})
if op_cat is not None and op_cat.get('countKey') != 'app.marketplace.grid.unread-title':
    failures.append(f"blueprints-catalog operators tab, operators unread: says {op_cat.get('countKey')!r}, not the unread title (it must not say no operator is published)")

# The widgets that draw it: the count block lists the index note only when the RESTAction named one, and the note says that key with its params.
block = widgets('marketplace-page', 'Flex', 'marketplace-count-block')
note = widgets('marketplace-page', 'Paragraph', 'marketplace-index-note')
items_prog, key_prog, params_prog = expr(block, 'items'), expr(note, 'textKey'), expr(note, 'textParams')
for label, data, want in (('no note', {}, ['marketplace-count']),
                          ('index note', {'indexNoteKey': 'app.marketplace.grid.unread-text'}, ['marketplace-count', 'marketplace-index-note']),
                          ('both notes, the index one first', {'indexNoteKey': 'app.marketplace.grid.unread-part', 'approvalNoteKey': 'app.marketplace.grid.approved-unread'},
                           ['marketplace-count', 'marketplace-index-note', 'marketplace-approval-note']),
                          ('approval note only', {'approvalNoteKey': 'app.marketplace.grid.approved-unread'}, ['marketplace-count', 'marketplace-approval-note'])):
    rc, got = jq(items_prog, data)
    if rc or [i['resourceRefId'] for i in json.loads(got)] != want:
        failures.append(f'marketplace-count-block {label}: {got} != {want}')
for prog, data, want in ((key_prog, {'indexNoteKey': 'app.marketplace.grid.unread-part'}, 'app.marketplace.grid.unread-part'),
                         (params_prog, {'indexNoteParams': {'part': 'operators'}}, {'part': 'operators'}), (params_prog, {}, {})):
    rc, got = jq(prog, data)
    if rc or json.loads(got) != want:
        failures.append(f'marketplace-index-note {data}: {got} != {want!r}')
ids = {r['id'] for r in block['spec']['resourcesRefs']['items']}
if not {'marketplace-count', 'marketplace-index-note', 'marketplace-approval-note'} <= ids:
    failures.append(f'marketplace-count-block resourcesRefs lack a note: {sorted(ids)}')

# 2. The detail of a name. Unread (either index) and the name not found: "can't be shown"; both read and not found: "is not in the catalog"; found: neither.
md = render('marketplace-page')['marketplace-detail']
for label, data, want in (('both unread', {'name': 'x'}, 'app.marketplace.detail.catalog-unread'),
                          ('one unread, not in the other', {'name': 'x', 'catalog': entries({})}, 'app.marketplace.detail.catalog-unread'),
                          ('both read, not in them (control)', {'name': 'x', 'catalog': entries({}), 'operators': entries({})}, 'app.marketplace.detail.not-in-catalog'),
                          ('both read, not in them, installed from an OCI url', {'name': 'x', 'catalog': entries({}), 'operators': entries({}),
                                                                                  'compdefs': [{'name': 'x', 'ns': 'team-a', 'repo': '', 'url': 'oci://reg.example/charts/x', 'chartVersion': '1.0.0'}]},
                           'app.marketplace.detail.not-in-catalog-installed'),
                          ('found', {'name': 'bp', 'catalog': entries(OUTCOME), 'operators': entries({})}, '')):
    out = final(md, data)
    if out is not None and out.get('descriptionKey') != want:
        failures.append(f"marketplace-detail {label}: descriptionKey {out.get('descriptionKey')!r} != {want!r}")
    if out is not None and out.get('descriptionKey') == 'app.marketplace.detail.not-in-catalog-installed':
        if out['descriptionParams'] != {'name': 'x', 'namespace': 'team-a'} or out['description'] != 'x is not in the Marketplace catalog, but a blueprint with this name is installed in team-a. Create composition uses the installed one.':
            failures.append(f"marketplace-detail {label}: params/fallback text {out['descriptionParams']} {out['description']!r}")

# 3. What a composition's blueprint creates: the unread catalog is said, and "its chart does not say" is only for a chart that was read.
cdc = render('compositions-page')['composition-detail-catalog']
for label, data, want in (('catalog unread', {'name': 'c', 'namespace': 'ns'}, True), ('catalog read', {'name': 'c', 'namespace': 'ns', 'catalog': entries({})}, False)):
    out = final(cdc, data)
    if out is not None and out['creates'].get('catalogUnread') != want:
        failures.append(f"composition-detail-catalog {label}: creates.catalogUnread is {out['creates'].get('catalogUnread')}, wanted {want}")
text = open(os.path.join(REPO, 'helm/compositions-page/templates/paragraph.composition-detail-creates.yaml')).read()
m = re.search(r"forPath: textKey\n\s+expression: '\$\{ (.*) \}'", text)
if not m:
    failures.append('paragraph.composition-detail-creates: the textKey expression was not found')
else:
    for label, creates, want in (('catalog unread', {'catalogUnread': True, 'known': False, 'unreadable': 0}, 'app.compositions.creates.catalog-unread'),
                                 ('chart read, says nothing', {'catalogUnread': False, 'known': False, 'unreadable': 0}, 'app.compositions.creates.unknown')):
        rc, got = jq(m.group(1), {'creates': creates})
        if json.loads(got or 'null') != want:
            failures.append(f'creates line, {label}: {got} != {want!r}')

# PINS: where an unread catalog is left out and says nothing, it stays that way (no sentence that is false of an unread catalog).
fc = render('dashboard-page')['dashboard-first-creates']
out = final(fc, {})
if out is not None and out.get('known') is not False:
    failures.append('dashboard-first-creates: an unread catalog must leave the card out (known false)')
for chart in ('dashboard-page', 'compositions-page'):
    cb = render(chart)['createable-blueprints']
    out = final(cb, {})
    if out is not None and json.dumps(out).count('description') and '"description": "' in json.dumps(out):
        failures.append(f'{chart} createable-blueprints: a description appeared with the catalog unread')
cards = render('portal')['blueprints-cards']
out = final(cards, {})
if out is not None and ('certified' in json.dumps(out.get('certChips', [])) or '"certKey": "certified"' in json.dumps(out)):
    failures.append('blueprints-cards: a certification appeared with the catalog unread')
# 8. The install form. No chart to install (no address or no version) is SAID (unread catalog: it could not be read; read and not in it: it is not in the catalog) and the person may
#    type both: submit is open, and the form itself stops an empty field, because `chart.url` and `chart.version` are required in its schema. The lock the server answers is computed
#    once, so it cannot be the guard: typing would never undo it. An open submit with an incomplete chart is allowed ONLY with both fields required.
def open_without_required(out):
    """True when the form can send an incomplete chart: submit open, chart incomplete, and url + version not both required."""
    chart_ = out['initialValues']['chart']
    if out.get('submitDisabled') or (chart_.get('url') and chart_.get('version')):
        return False
    return not {'url', 'version'} <= set((((out.get('schemaSpec') or {}).get('properties') or {}).get('chart') or {}).get('required') or [])


CRD = {'spec': {'versions': [{'name': 'v1alpha1', 'served': True, 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'properties': {'chart': {'type': 'object', 'properties': {
    'url': {'type': 'string'}, 'version': {'type': 'string'}, 'repo': {'type': 'string'}}}}}}}}}]}}
ENT = {'name': 'bp', 'version': '1.0.0', 'description': 'd', 'annotations': {'krateo.io/kind': 'outcome'}, 'urls': ['https://x/bp-1.0.0.tgz'], 'digest': 'abc'}
GOOD = {'servedGroups': {'read': True, 'versions': []}, 'servedKinds': []}
inst = render('marketplace-page')['blueprint-install-formdef']
for label, extra, want in (('both unread', {}, (False, 'app.marketplace.install.catalog-unread')),
                           ('one unread', {'operators': entries({})}, (False, 'app.marketplace.install.catalog-unread')),
                           ('read, not in the catalog', {'catalog': entries({}), 'operators': entries({})}, (False, 'app.marketplace.detail.not-in-catalog')),
                           ('read, entry without a URL', {'catalog': entries({'bp': [{k: v for k, v in ENT.items() if k != 'urls'}]}), 'operators': entries({})}, (False, 'app.marketplace.install.entry-incomplete')),
                           ('read, in the catalog (control)', {'catalog': entries({'bp': [ENT]}), 'operators': entries({})}, (False, None))):
    out = final(inst, dict({'id': 'bp', 'name': 'bp', 'crd': CRD, 'compdefs': [], 'mayCreateCd': [{'allowed': True}]}, **GOOD, **extra))
    if out is None:
        continue
    keys = [n.get('titleKey') for n in out.get('notices', [])]
    got = (out.get('submitDisabled'), want[1] if want[1] in keys else None)
    if got != want:
        failures.append(f'install form, {label}: submitDisabled/notice {got}, wanted {want} (notices {keys})')
    if open_without_required(out):
        failures.append(f"install form, {label}: submit is open with chart {out['initialValues']['chart']} and nothing requires it to be completed")
# CONTROL: the same filter without the required rule must be caught by the check above.
_rule = '($bUrl != "" or $noChart)'
if inst['spec']['filter'].count(_rule) != 1:
    failures.append(f'install form, control: the required rule {_rule} was not found once in the filter')
else:
    mutated = {'metadata': inst['metadata'], 'spec': dict(inst['spec'], filter=inst['spec']['filter'].replace(_rule, '($bUrl != "")'))}
    out = final(mutated, dict({'id': 'bp', 'name': 'bp', 'crd': CRD, 'compdefs': [], 'mayCreateCd': [{'allowed': True}], 'catalog': entries({}), 'operators': entries({})}, **GOOD))
    if out is not None and not open_without_required(out):
        failures.append('install form, control: with the required rule taken out, an open submit with an empty chart was not caught')
# 9. An index entry whose version is missing, "", null or a number (a registry an administrator added may publish one): ONE such entry never takes a page down. Every page over the catalog
#    answers; the good entries stay; the incomplete one stays in the grid and its detail page, and its form says why and requires the address and the version; a number is read as its text.
def vent(n, **more):
    return dict({'name': n, 'description': 'd', 'annotations': {'krateo.io/kind': 'outcome'}, 'urls': [f'https://x/{n}.tgz'], 'digest': 'abc', 'created': '2026-10-06T04:35:04Z'}, **more)


VGOOD = {n: [vent(n, version='1.0.0')] for n in ('g1', 'g2', 'g3')}
grid_ra = render('marketplace-page')['blueprints-catalog']
detail_ra = render('marketplace-page')['marketplace-detail']
for label, bad, want_ver, incomplete in (('no version', [vent('bad')], '', True), ('version ""', [vent('bad', version='')], '', True), ('version null', [vent('bad', version=None)], '', True),
                                     ('version 1.2 (a number)', [vent('bad', version=1.2)], '1.2', False), ('one good, one without', [vent('bad', version='1.0.0'), vent('bad')], '1.0.0', False)):
    cat_ = entries(dict(VGOOD, bad=bad))
    base_ = {'catalog': cat_, 'operators': entries({}), 'compdefs': []}
    g = final(grid_ra, dict(base_, community='1'))
    if g is not None:
        got = sorted((c.get('name'), c.get('version')) for c in g.get('cards', []))
        want = sorted([('bad', want_ver)] + [(n, '1.0.0') for n in VGOOD])
        if got != want:
            failures.append(f'grid with an entry of {label}: cards {got}, wanted {want}')
    d = final(detail_ra, dict(base_, name='bad'))
    if d is not None and d.get('version') != want_ver:
        failures.append(f'detail of an entry of {label}: version {d.get("version")!r}, wanted {want_ver!r}')
    f_ = final(inst, dict(base_, id='bad', name='bad', crd=CRD, compdefs=[], mayCreateCd=[{'allowed': True}], **GOOD))
    if f_ is not None:
        keys = [n.get('titleKey') for n in f_.get('notices', [])]
        if (f_.get('submitDisabled'), 'app.marketplace.install.entry-incomplete' in keys) != (False, incomplete):
            failures.append(f'install form of an entry of {label}: locked {f_.get("submitDisabled")}, notice {keys}')
        if open_without_required(f_):
            failures.append(f'install form of an entry of {label}: submit is open and nothing requires the version')
        if not incomplete and f_['initialValues']['chart'].get('version') != want_ver:
            failures.append(f'install form of an entry of {label}: chart version {f_["initialValues"]["chart"].get("version")!r}, wanted {want_ver!r}')

# 10. THE WHOLE CHAIN, as a real snowplow answers it (measured on snowplow 1.12.99: a key that is missing, or text that is not JSON, gives null and NO error): the step filter's answer
#     is what the final filters get, and the pages say "couldn't be read", never "empty" and never "not in the catalog".
mp_bare = filters(open(os.path.join(REPO, 'helm', 'marketplace-page', 'templates', '_catalog.tpl')).read())['bare']
grid_ra = render('marketplace-page')['blueprints-catalog']
detail_ra = render('marketplace-page')['marketplace-detail']
for raw_label in ('key missing', 'not json', 'no data'):
    rc, stepout = jq(mp_bare, cases[raw_label][0])
    stepval = json.loads(stepout) if rc == 0 and stepout else 'STEP-FAILED'
    if stepval is not None:
        failures.append(f'chain, {raw_label}: the step answered {stepout!r}, wanted null')
        continue
    g = final(grid_ra, {'catalog': stepval, 'operators': stepval, 'compdefs': []})
    if g is not None and (g.get('countKey'), g.get('indexNoteKey')) != ('app.marketplace.grid.unread-title', 'app.marketplace.grid.unread-text'):
        failures.append(f'chain, {raw_label}: the grid says {g.get("countKey")!r} / {g.get("indexNoteKey")!r}')
    d = final(detail_ra, {'name': 'x', 'catalog': stepval, 'operators': stepval, 'compdefs': []})
    if d is not None and d.get('descriptionKey') != 'app.marketplace.detail.catalog-unread':
        failures.append(f'chain, {raw_label}: the detail says {d.get("descriptionKey")!r}')

# 11. The card's second line (the version and where it runs): version + names, names alone (no key, no leading separator), neither (no line, no key).
RUNS = 'krateo.io/runs-on'
for label, extra, want_line, want_key in (('version and names', {'version': '1.2.0', 'annotations': {'krateo.io/kind': 'outcome', RUNS: 'aws,azure'}}, 'v1.2.0 · AWS · Microsoft Azure', 'app.marketplace.card.version-where'),
                                          ('names only', {'version': '', 'annotations': {'krateo.io/kind': 'outcome', RUNS: 'aws,azure'}}, 'AWS · Microsoft Azure', ''),
                                          ('version only', {'version': '1.2.0'}, 'v1.2.0', 'app.marketplace.card.version-where'),
                                          ('any cluster only, no version', {'version': '', 'annotations': {'krateo.io/kind': 'outcome', RUNS: 'any-cluster'}}, 'Any cluster', 'app.marketplace.detail.where-value'),
                                          ('names and any cluster, no version', {'version': '', 'annotations': {'krateo.io/kind': 'outcome', RUNS: 'aws,any-cluster'}}, 'AWS · Any cluster', 'app.marketplace.detail.where-value'),
                                          ('neither', {'version': ''}, '', '')):
    e = vent('c1'); e.update(extra)
    g = final(grid_ra, {'catalog': entries({'c1': [e]}), 'operators': entries({}), 'compdefs': [], 'community': '1'})
    if g is not None:
        card = [c for c in g.get('cards', []) if c.get('name') == 'c1']
        got = (card[0].get('versionLine'), card[0].get('whereKey')) if card else None
        if got != (want_line, want_key):
            failures.append(f'card line, {label}: {got}, wanted {(want_line, want_key)}')

# 11b. THE COUNT LINE: with no other entries the sentence about them is not said (0 is not claimed, also when one index was not read), and every parameter the key's text reads is given (a missing one blanks the line).
for label, data in (('operators unread', {'catalog': entries({'bp': [vent('bp', version='1.0.0')]})}), ('both read', {'catalog': entries({'bp': [vent('bp', version='1.0.0')]}), 'operators': entries({})})):
    g = final(grid_ra, dict({'compdefs': [], 'community': '1'}, **data))
    if g is not None and (g.get('countKey'), g.get('countParams', {}).get('other')) != ('app.marketplace.grid.count-v3', 0):
        failures.append(f'count line, no other entries, {label}: {(g.get("countKey"), g.get("countParams"))}')

# 12. THE PAGES SAY LESS WHEN THEY KNOW LESS (nothing the catalog would have told is claimed from an unread one, and nothing is drawn that has nothing to show).
def ids(prog, data):
    rc, out = jq(prog, data)
    return [i['resourceRefId'] for i in json.loads(out)] if rc == 0 and out else None


# 12a. The grid is not drawn under the sentence that the catalog could not be read; the note belongs to the tab whose index was not read.
slot = expr(widgets('marketplace-page', 'Flex', 'marketplace-grid-slot'), 'items')
for label, data, want_slot, want_note in (
        ('blueprints tab, both unread', {}, [], 'app.marketplace.grid.unread-text'),
        ('blueprints tab, operators unread only', {'catalog': entries({'bp': [vent('bp', version='1.0.0')]}), 'community': '1'}, ['marketplace-grid'], ''),
        ('blueprints tab, blueprints unread only', {'operators': entries({'op': [vent('op', version='1.0.0', annotations={'krateo.io/kind': 'operator'})]})}, [], 'app.marketplace.grid.unread-text'),
        ('operators tab, operators unread only', {'catalog': entries({'bp': [vent('bp', version='1.0.0')]}), 'section': 'operators'}, [], 'app.marketplace.grid.unread-text'),
        ('operators tab, blueprints unread only', {'operators': entries({'op': [vent('op', version='1.0.0', annotations={'krateo.io/kind': 'operator'})]}), 'section': 'operators'}, ['marketplace-grid'], ''),
        ('both read (control)', {'catalog': entries({'bp': [vent('bp', version='1.0.0')]}), 'operators': entries({}), 'community': '1'}, ['marketplace-grid'], '')):
    g = final(grid_ra, dict({'compdefs': []}, **data))
    if g is not None:
        got = (ids(slot, g), g.get('indexNoteKey'))
        if got != (want_slot, want_note):
            failures.append(f'grid, {label}: (grid drawn, note) {got}, wanted {(want_slot, want_note)}')
# a tab whose own index is read but the other one is not: the note is for the other tab only
g = final(grid_ra, {'catalog': entries({'bp': [vent('bp', version='1.0.0')]}), 'operators': None, 'compdefs': [], 'community': '1', 'section': 'operators'})
if g is not None and g.get('indexNoteKey') != 'app.marketplace.grid.unread-text':
    failures.append(f'grid, operators tab with its index unread: {g.get("indexNoteKey")}')

# 12b. The detail page: the cards that would claim or show nothing are not drawn; the header action is locked with the sentence.
left = expr(widgets('marketplace-page', 'Flex', 'marketplace-detail-col-left'), 'items')
right = expr(widgets('marketplace-page', 'Flex', 'marketplace-detail-col-right'), 'items')
about = expr(widgets('marketplace-page', 'Card', 'card-marketplace-detail-about'), 'items')
button = widgets('marketplace-page', 'Button', 'marketplace-detail-action')
INSTALLED = [{'name': 'orders-db', 'ns': 'team-a', 'repo': '', 'url': 'oci://reg.example/charts/orders-db', 'chartVersion': '1.0.0', 'version': '1.0.0'}]
FOUND = {'catalog': entries({'orders-db': [vent('orders-db', version='1.2.0')]}), 'operators': entries({})}
DETAIL = (  # label, data, locked, evidence shown, contents card, prerequisites card, About foot, versions card (the Installed-here card follows below)
    ('unread, not installed', {}, True, False, False, False, False, False),
    ('unread, installed', {'compdefs': INSTALLED}, False, False, True, False, False, True),
    ('read, not in the catalog', {'catalog': entries({}), 'operators': entries({})}, True, False, False, False, False, False),
    ('read, not in the catalog, installed', {'catalog': entries({}), 'operators': entries({}), 'compdefs': INSTALLED}, False, True, True, False, False, True),
    ('found (control)', FOUND, False, True, True, True, True, True))
for label, data, locked, ev, contents, prereq, foot, versions in DETAIL:
    d = final(detail_ra, dict({'name': 'orders-db', 'compdefs': []}, **data))
    if d is None:
        continue
    l, r, a = ids(left, d), ids(right, d), ids(about, d)
    got = (d.get('installLocked'), d['evidence']['show'], 'card-marketplace-detail-contents' in l, 'card-marketplace-detail-prereqs' in l,
           'marketplace-detail-about-foot' in a, 'card-marketplace-detail-versions' in r)
    if got != (locked, ev, contents, prereq, foot, versions):
        failures.append(f'detail, {label}: (locked, evidence, contents, prerequisites, foot, versions) {got}, wanted {(locked, ev, contents, prereq, foot, versions)}')
    offered = 'marketplace-detail-add-registry' in a
    if offered != label.startswith('read, not in the catalog'):
        failures.append(f'detail, {label}: Add new registry offered={offered}')
    inst_card = 'card-marketplace-detail-installed' in r
    if inst_card != (not locked):
        failures.append(f'detail, {label}: the Installed-here card drawn={inst_card}, wanted {not locked} (its sentence about what installing does belongs only where installing is possible)')
    dis = jq(expr(button, 'disabled'), d)[1]
    key = json.loads(jq(expr(button, 'disabledReasonKey'), d)[1] or 'null')
    if (dis, key) != (('true' if locked else 'false'), ((d.get('descriptionKey') or None) if locked else '')) and not (not locked and key in ('', None)):
        failures.append(f'detail, {label}: header action disabled={dis}, reason key {key!r}')
addreg = widgets('marketplace-page', 'Button', 'marketplace-detail-add-registry')
for ans, want in (([{'allowed': False}], 'true'), ([{'allowed': True}], 'false'), (None, 'false')):
    d = final(detail_ra, {'name': 'orders-db', 'compdefs': [], 'catalog': entries({}), 'operators': entries({}), 'mayRegistry': ans})
    if jq(expr(addreg, 'disabled'), d)[1] != want:
        failures.append(f'detail, Add new registry with answer {ans}: greyed is not {want}')
# the check on installed state could not be read: the card that says so stays, whatever the catalog says
d = final(detail_ra, {'name': 'orders-db', 'compdefs': [], 'compdefsError': [{'code': 500}]})
if d is not None and 'card-marketplace-detail-installed' not in (ids(right, d) or []):
    failures.append('detail, installed state unread: the Installed-here card is missing (it says that it could not be read)')

used = set(re.findall(r'app\.(?:marketplace\.(?:grid\.unread-[a-z]+|detail\.(?:catalog-unread|not-in-catalog(?:-installed)?))|compositions\.creates\.catalog-unread|marketplace\.install\.(?:catalog-unread|entry-incomplete))',
                      ''.join(open(p).read() for p in glob.glob(os.path.join(REPO, 'helm', '*', 'templates', '*.yaml')))))
if used != NEW_KEYS:
    failures.append(f'the chart uses {sorted(used)}; the keys file has {sorted(NEW_KEYS)}')

for f in failures:
    print('FAIL', f)
print(f'{len(failures)} failed')
raise SystemExit(len(failures))
