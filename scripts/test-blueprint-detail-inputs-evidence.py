#!/usr/bin/env python3
"""The blueprint page's inputs, About rows and certification evidence (BPD-2, portal#867).

blueprint-detail computes, over the chart as rendered:
  inputsView   the top-level properties of the version's values.schema.json: name, required, type, default, description.
  about        the catalog entry of the INSTALLED version; a field the entry does not declare is a row whose own label says
               "not declared"; no entry at all is no card (never "not declared").
  evidence     "Approved here" as the onboarding record and the rollout ConfigMap show it today: validated at the pinned digest,
               sandbox-tested at it, approved by a second person: each Met, Not met or No evidence, with the field it came from.
               "Krateo certified" has no row until the catalog carries publisher evidence. The panel is absent when the caller may read neither.
BLUEPRINTS_CHART=<dir> without the change is the failing control. Uses `helm`, `jq`, and `git` and `go` for snowplow's path renderer. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import _jqprog
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')
# snowplow's own path renderer, from the snowplow the installer pins (snowplow-path.py: needs git and go).
_spec = importlib.util.spec_from_file_location('spath', os.path.join(HERE, 'snowplow-path.py'))
spath = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(spath)


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict)}


def jq(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:600])
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


def c(type_, status, reason='', message=''):
    return {'type': type_, 'status': status, 'reason': reason, 'message': message}


HEALTHY = [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'), c('ControllerActive', 'True', 'Available'),
           c('SchemaFullyEnforced', 'False', 'ConstraintsNotEnforced')]


def cd(conds, version='1.3.0'):
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': 'shop', 'namespace': 'krateo-system', 'creationTimestamp': '2026-12-01T00:00:00Z'},
            'spec': {'chart': {'repo': 'shop', 'version': version, 'url': 'https://ex.example/charts'}},
            'status': {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop', 'resource': 'shops', 'conditions': conds}}


def comp(name, ready, synced='True', reason='Available'):
    return {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop',
            'metadata': {'name': name, 'namespace': 'shop', 'creationTimestamp': '2026-12-02T00:00:00Z'},
            'status': {'conditions': [c('Ready', ready, reason), c('Synced', synced, 'ReconcileSuccess')]}}


REGKEY = 'app.marketplace.detail.label-registry'

def main():
    docs = render(CHART)
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    ra = docs[('RESTAction', 'blueprint-detail')]['spec']['filter']
    SCHEMA = {'type': 'object', 'required': ['name'], 'properties': {
        'name': {'type': 'string', 'description': 'Name of the database.'},
        'region': {'type': 'string', 'enum': ['a', 'b'], 'default': 'a'},
        'size': {'type': 'integer', 'default': 20},
        'nets': {'type': 'array', 'items': {'type': 'string'}}}}
    ENTRY = {'version': '1.3.0', 'urls': ['https://ex.example/charts/shop-1.3.0.tgz'], 'description': 'A database.', 'maintainers': [{'name': 'Team', 'email': 't@example.org'}],
             'sources': ['https://github.com/o/r'], 'keywords': ['db', 'sql'], 'appVersion': '16', 'annotations': {'krateo.io/category': 'database', 'krateo.io/maturity': 'stable'}}
    REC = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-record-shop'}, 'data': {
        'chart.digest': 'sha256:aaa', 'chart.by': 'ann', 'validated.digest': 'sha256:aaa', 'validated.by': 'ann', 'validated.at': '2026-12-05T10:00:00Z',
        'approved.by': 'bob', 'approved.at': '2026-12-06T10:00:00Z', 'approved.digest': 'sha256:aaa'}}
    RO = {'shop.last-test': 'Passed;x', 'shop.tested-digest': 'sha256:aaa', 'shop.tested-contract': 'v2'}

    def run(entry=ENTRY, schema=SCHEMA, record=REC, rollout=RO, **extra):
        data = {'name': 'shop', 'namespace': 'krateo-system', 'compdef': cd(HEALTHY),
                'catalog': {'entries': {'shop': [entry] if entry else []}}, 'comps': {'items': []}, 'rollout': rollout}
        if schema is not None:
            data['jsonschema'] = {'data': {'values.schema.json': json.dumps(schema)}}
        if record is not None:
            data['record'] = record
        data.update(extra)
        return jq(ra, data)

    def row(out, key):
        return next(r for r in out['evidence']['rows'] if r['titleKey'].endswith(key))

    # a REJECTED version: the second-person row says "Not met" with the date, only while rejected.digest is the digest of the entry shown (all five keys present);
    # a version submitted again (the keys removed) and a rejection of another digest say nothing; no name and no reason are in the row
    E2 = dict(ENTRY, digest='sha256:bbb')
    rj = {'rejected.by': 'cy', 'rejected.at': '2026-12-07T09:00:00Z', 'rejected.version': '1.3.0', 'rejected.digest': 'sha256:bbb', 'rejected.reason': 'secret reason text'}
    def second(extra, drop=(), **ex):
        d = {k: v for k, v in REC['data'].items() if not k.startswith('approved.')}
        d.update({'chart.digest': 'sha256:bbb', 'validated.digest': 'sha256:bbb'}); d.update(extra)
        for k in drop: d.pop(k, None)
        r = row(run(entry=E2, record=dict(REC, data=d), rollout={'shop.last-test': 'Passed;x', 'shop.tested-digest': 'sha256:bbb'}, **ex), 'evidence-second')
        return r
    r = second(rj, mayDecide={'allowed': True, 'evaluated': True})
    check('rejected at this digest, a caller who may patch the records: Not met, the detail key and the date', (r['label'], r['detailKey'], r['detailParams']), ('Not met', 'app.blueprints.detail.evidence-second-rejected', {'date': '{date:2026-12-07T09:00:00Z}'}))
    rm = second(rj)
    check('rejected at this digest, a caller without the right (no answer): that, when and why', (rm['label'], rm['detailKey'], rm['detailParams']), ('Not met', 'app.blueprints.detail.evidence-second-rejected-why', {'date': '{date:2026-12-07T09:00:00Z}', 'reason': 'secret reason text'}))
    check('rejected, without the right: never the name', 'cy' in json.dumps(rm), False)
    check('rejected, with the right: no name and no reason in the row, as before', [w for w in ('cy', 'secret') if w in json.dumps(r)], [])
    check('rejected at ANOTHER digest: nothing about a rejection', second(dict(rj, **{'rejected.digest': 'sha256:other'}))['detailKey'], 'app.blueprints.detail.evidence-second-none')
    check('rejected, then submitted again (the keys removed): nothing about a rejection', second({}, drop=())['detailKey'], 'app.blueprints.detail.evidence-second-none')
    check('a partial set (no reason) is not a rejection', second(rj, drop=('rejected.reason',))['detailKey'], 'app.blueprints.detail.evidence-second-none')
    # inputs
    out = run()
    check('inputs: four rows, one required', (out['inputsView']['count'], out['inputsView']['required']), (4, 1))
    rows = {r['name']: r for r in out['inputsView']['rows']}
    check('inputs: enum, integer default and list type', (rows['region']['type'], rows['size']['default'], rows['nets']['type'], rows['name']['required'], rows['name']['default']),
          ('enum a | b', '20', 'list of string', '✓', '—'))
    check('inputs: none without a schema', run(schema=None)['inputsView']['count'], 0)
    # a refused read of the schema (403) is not "no inputs": the card says so, with no table
    REFUSED = [{'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'reason': 'Forbidden', 'code': 403}]
    nod = run(schema=None, jsonschemaError=REFUSED)
    check('inputs: refused read is denied, not empty', (nod['inputsView']['count'], nod['inputsView']['denied']), (0, True))
    check('inputs: no schema and no error is not denied', run(schema=None)['inputsView']['denied'], False)
    check('inputs: a read schema is not denied', run()['inputsView']['denied'], False)
    card_ = docs[('Card', 'card-blueprint-detail-inputs')]
    srv = run(schema=None, jsonschemaError=[{'kind': 'Status', 'code': 500}])
    check('inputs: another failure is unread, not denied', (srv['inputsView']['denied'], srv['inputsView']['unread']), (False, True))
    check('inputs: a missing ConfigMap (404) is a blueprint without a schema: neither', (lambda v: (v['denied'], v['unread']))(run(schema=None, jsonschemaError=[{'kind': 'Status', 'code': 404}])['inputsView']), (False, False))
    check('inputs: refused is not also unread', nod['inputsView']['unread'], False)
    check('inputs: no failure, no schema: neither', (lambda v: (v['denied'], v['unread']))(run(schema=None)['inputsView']), (False, False))
    check('inputs: unread card: header key, no table', (jq(expr(card_, 'extraKey'), srv), jq(expr(card_, 'items'), srv)), ('app.blueprints.detail.inputs-unread', []))
    mount = [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), nod)]
    check('inputs: the card mounts when denied', 'card-blueprint-detail-inputs' in mount, True)
    card = docs[('Card', 'card-blueprint-detail-inputs')]
    check('inputs: denied card: header key, no table', (jq(expr(card, 'extraKey'), nod), jq(expr(card, 'items'), nod)), ('app.blueprints.detail.inputs-denied', []))
    check('inputs: readable card keeps its header and table', (jq(expr(card, 'extraKey'), out), [i['resourceRefId'] for i in jq(expr(card, 'items'), out)][:1]), ('app.blueprints.detail.inputs-extra', ['table-blueprint-detail-inputs']))
    check('inputs: the card mounts only with inputs (and the contents card only with a record)', [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), out)][:2] ,
          ['card-blueprint-detail-inputs', 'card-blueprint-detail-compositions'])
    check('inputs: no card without inputs', 'card-blueprint-detail-inputs' in [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), run(schema=None))], False)

    # about
    about = {r['labelKey']: r for r in out['about']['rows']}
    check('about: declared rows carry their value and a link', (about['app.blueprints.detail.about-maintainers']['value'], about['app.blueprints.detail.about-source']['href'], about['app.blueprints.detail.about-category']['value']),
          ('Team <t@example.org>', 'https://github.com/o/r', 'database \u00b7 stable (self-declared)'))
    kw = about['app.blueprints.detail.about-keywords']
    check('about: Keywords are tags, not a joined line', (kw.get('tags'), 'value' in kw, kw.get('tagColor')), (['db', 'sql'], False, 'gray'))
    sparse = run(entry={'version': '1.3.0', 'urls': ['https://ex.example/charts/shop-1.3.0.tgz']})['about']
    check('about: Maintainers and Home say none is declared; nothing else is invented; an entry that declares nothing is no card', ([(r['labelKey'], r['valueKey']) for r in sparse['rows'] if r['labelKey'] != REGKEY], sparse['show']),
          ([('app.blueprints.detail.about-maintainers', 'app.blueprints.detail.about-none'), ('app.blueprints.detail.about-home', 'app.blueprints.detail.about-none')], False))
    half = run(entry={'version': '1.3.0', 'urls': ['https://ex.example/charts/shop-1.3.0.tgz'], 'keywords': ['a']})['about']
    check('about: one declared row is enough for the card', (half['show'], [r['labelKey'].rsplit('-', 1)[1] for r in half['rows'] if r['labelKey'] != REGKEY]), (True, ['maintainers', 'home', 'keywords']))
    pkg = run(entry=dict(ENTRY, urls=['oci://ghcr.io/o/charts/shop/shop-1.3.0.tgz']), compdef=dict(cd(HEALTHY), spec={'chart': {'repo': 'shop', 'version': '1.3.0', 'url': 'oci://ghcr.io/o/charts/shop'}}))['about']['rows']
    check('about: the package is the OCI address the definition pulls from', [(r['label'], r['value']) for r in pkg if r['label'] == 'Package'], [('Package', 'oci://ghcr.io/o/charts/shop')])
    check('about: no package row for a chart not pulled from an OCI registry', [r['label'] for r in out['about']['rows'] if r['label'] == 'Package'], [])
    check('about: no catalog entry, no card', run(entry=None)['about']['show'], False)
    # the registry of the entry (the built-in catalog's, under its display name) with the date of ITS index; the category is said to be self-declared
    ent = dict(ENTRY, urls=['https://ex.example/charts/shop-1.3.0.tgz'])
    mine = dict(cd(HEALTHY), spec={'chart': {'repo': 'shop', 'version': '1.3.0', 'url': 'https://ex.example/charts'}})
    other = dict(cd(HEALTHY), spec={'chart': {'repo': 'shop', 'version': '1.3.0', 'url': 'https://elsewhere.example/charts'}})
    reg = {r['labelKey']: r for r in run(entry=ent, compdef=mine, catalog={'generated': '2026-12-14T04:26:00Z', 'entries': {'shop': [ent]}})['about']['rows']}
    check('about: Registry names the built-in registry and its index date, as a message with milliseconds',
          (reg[REGKEY]['value'], reg[REGKEY]['valueKey'], reg[REGKEY]['valueParams']),
          ('krateo-blueprints, index of 2026-12-14', 'app.marketplace.detail.registry-value', {'name': 'krateo-blueprints', 'date': 1797222360000}))
    nodate = {r['labelKey']: r for r in run(entry=ent, compdef=mine)['about']['rows']}[REGKEY]
    check('about: CONTROL an index with no date says the name alone, with no date key', (nodate['value'], 'valueKey' in nodate), ('krateo-blueprints', False))
    check('about: CONTROL the same chart name installed from ANOTHER address names no registry (the entry may be somebody else\'s)', [r['labelKey'] for r in run(entry=ent, compdef=other)['about']['rows'] if r['labelKey'] == REGKEY], [])
    check('about: CONTROL a definition with no address names no registry', [r['labelKey'] for r in run(entry=ent, compdef=dict(cd(HEALTHY), spec={'chart': {'repo': 'shop', 'version': '1.3.0'}}))['about']['rows'] if r['labelKey'] == REGKEY], [])
    wcd = cd(HEALTHY); wcd = dict(wcd, status=dict(wcd.get('status', {}), writtenBy={'name': 'core-provider', 'version': '2.13.135', 'commit': '3f9c1ab9d2e4f'}))
    wf = [f for f in run(compdef=wcd)['facts'] if f['title'] == 'Written by']
    check('Written by: the binary of the definition\'s last status write, with its version and a short commit; CONTROL a definition that carries none has no such fact',
          ([(f['text'], f['titleKey']) for f in wf], [f['title'] for f in run()['facts'] if f['title'] == 'Written by']),
          ([('core-provider 2.13.135 · 3f9c1ab', 'app.compositions.details.written-by')], []))
    pinned = run(entry=dict(ENTRY, digest='sha256:bbb'))['evidence']['groups']['approved']['rows']
    check('evidence: a sandbox test and an approval made at another digest say so (not "did not pass", not "not by a second person")', [r['detailKey'] for r in pinned],
          ['app.blueprints.detail.evidence-validated-moved', 'app.blueprints.detail.evidence-sandbox-moved', 'app.blueprints.detail.evidence-second-moved'])
    check('evidence: a record pinned at another digest than the installed version\'s entry is not evidence for it (CONTROL: with no entry digest the record\'s own digest stands)',
          ([r['color'] for r in pinned], [r['color'] for r in out['evidence']['groups']['approved']['rows']]), (['red', 'red', 'red'], ['green', 'green', 'green']))
    # THE ENTRY IS READ ONLY WHEN THIS DEFINITION IS AN INSTALL OF IT (the Marketplace's rule): same name, another address says nothing about this chart
    foreign = run(entry=dict(ENTRY, urls=['https://elsewhere.example/charts/shop-1.4.0.tgz'], version='1.4.0'), compdef=mine,
                  catalog={'entries': {'shop': [dict(ENTRY, urls=['https://elsewhere.example/charts/shop-1.4.0.tgz'], version='1.4.0', certified='true', description='SOMEBODY ELSE')]}})
    check('foreign same-name chart: no About card, no newer version offered, no update, no certification, no Marketplace link',
          (foreign['about']['show'], foreign['version']['latest'] if 'version' in foreign else None, foreign.get('latestVersion'), foreign.get('updateAvailable'), foreign['evidence']['groups']['krateo']['head']['titleKey'], foreign.get('inCatalog'), foreign.get('marketplaceHref')),
          (False, None, '', False, 'app.blueprints.detail.evidence-head-krateo-not', False, '/marketplace'))
    def stays(cdchart, urls, **kw):
        e = dict(ENTRY, urls=urls, **kw)
        o = run(entry=e, compdef=dict(cd(HEALTHY), spec={'chart': cdchart}), catalog={'entries': {'shop': [e, dict(e, version='1.4.0')]}})
        return (o['about']['show'], o.get('inCatalog'), o.get('latestVersion'), o.get('updateAvailable'))
    T = ['https://ex.example/charts/shop-1.3.0.tgz']
    check('normal installs keep the card and the update: helm repo with and without a trailing slash',
          (stays({'repo': 'shop', 'version': '1.3.0', 'url': 'https://ex.example/charts'}, T), stays({'repo': 'shop', 'version': '1.3.0', 'url': 'https://ex.example/charts/'}, T)),
          ((True, True, '1.4.0', True), (True, True, '1.4.0', True)))
    check('normal installs keep the card and the update: the live channel\'s repoBase',
          stays({'repo': 'shop', 'version': '1.3.0', 'url': 'https://live.example/blueprints'}, ['https://ex.example/charts/shop-1.3.0.tgz'], repoBase='https://live.example/blueprints/'), (True, True, '1.4.0', True))
    OCI = lambda url, urls=T, repo=None: stays(dict({'version': '1.3.0', 'url': url}, **({'repo': repo} if repo else {})), urls)
    check('an OCI install keeps the card, the newest version and the update (name counts): with a tag, with a digest, with neither',
          (OCI('oci://ghcr.io/o/charts/shop:1.3.0'), OCI('oci://ghcr.io/o/charts/shop@sha256:abc'), OCI('oci://ghcr.io/o/charts/shop')),
          ((True, True, '1.4.0', True),) * 3)
    check('CONTROL an OCI install of another chart name gets no card', OCI('oci://ghcr.io/o/charts/other:1.3.0'), (False, False, '', False))
    def regrow(cdchart, urls):
        e = dict(ENTRY, urls=urls)
        o = run(entry=e, compdef=dict(cd(HEALTHY), spec={'chart': cdchart}), catalog={'entries': {'shop': [e]}})
        return [r['labelKey'] for r in o['about']['rows'] if r['labelKey'] == REGKEY]
    OWN = ['oci://ghcr.io/o/charts/shop/shop-1.3.0.tgz']
    check('Registry row, OCI: from the entry\'s own address (tag, digest, none) -> row',
          [regrow({'version': '1.3.0', 'url': u}, OWN) for u in ('oci://ghcr.io/o/charts/shop:1.3.0', 'oci://ghcr.io/o/charts/shop@sha256:abc', 'oci://ghcr.io/o/charts/shop/')],
          [[REGKEY]] * 3)
    check('CONTROL Registry row, OCI: same chart name from a foreign host -> no row (the card stays)',
          (regrow({'version': '1.3.0', 'url': 'oci://evil.example/o/charts/shop:1.3.0'}, OWN), OCI('oci://evil.example/o/charts/shop:1.3.0', OWN)),
          ([], (True, True, '1.4.0', True)))
    check('about: the Registry row alone does not make a card', run(entry={'version': '1.3.0', 'urls': ['https://ex.example/charts/shop-1.3.0.tgz']})['about']['show'], False)
    cm = {r['labelKey']: r for r in out['about']['rows']}['app.blueprints.detail.about-category']
    check('about: category and maturity say they are self-declared', (cm['value'].endswith(' (self-declared)'), cm['valueKey'], cm['valueParams']['value'] in cm['value']), (True, 'app.marketplace.detail.registry-self-declared', True))

    # directory: a source that begins with another source plus "/" is that repository's directory; no provider is named
    def about_rows(sources):
        return {r['labelKey']: r for r in run(entry=dict(ENTRY, sources=sources))['about']['rows']}
    both = about_rows(['https://git.example.org/o/r', 'https://git.example.org/o/r/tree/main/blueprints/sql'])
    check('about: Source is the repository and Directory the folder inside it, whatever the host', (both['app.blueprints.detail.about-source']['value'], both['app.blueprints.detail.about-directory']['value'], both['app.blueprints.detail.about-directory']['href']),
          ('git.example.org/o/r', '\u2026/r/tree/main/blueprints/sql', 'https://git.example.org/o/r/tree/main/blueprints/sql'))
    flipped = about_rows(['https://git.example.org/o/r/tree/main/x', 'https://git.example.org/o/r'])
    check('about: the order of the sources does not matter', (flipped['app.blueprints.detail.about-source']['value'], flipped['app.blueprints.detail.about-directory']['value']), ('git.example.org/o/r', '\u2026/r/tree/main/x'))
    check('about: CONTROL, two unrelated sources and one source have no Directory row', ('app.blueprints.detail.about-directory' in about_rows(['https://a.example.org/o/r', 'https://b.example.org/o/r']), 'app.blueprints.detail.about-directory' in about_rows(['https://a.example.org/o/r'])), (False, False))
    check('about: a source that merely shares letters with another is not its directory', 'app.blueprints.detail.about-directory' in about_rows(['https://a.example.org/o/r', 'https://a.example.org/o/r2']), False)

    # evidence
    ev = run()
    check('evidence: all three met is Approved here', (ev['evidence']['level'], ev['evidence']['show'], [r['label'] for r in ev['evidence']['rows']][:4], ev['evidence']['groups']['approved']['head']), ('approved', True, ['Met', 'Met', 'Met', 'Follows contract v2'], {'titleKey': 'app.blueprints.detail.evidence-head-approved', 'params': {'met': 3, 'total': 3}, 'color': 'green'}))
    check('evidence: the contract is shown apart', row(ev, 'evidence-contract')['label'], 'Follows contract v2')
    check('not certified: the Krateo group says so and names the one criterion that is missing, the install test, with no evidence (never "Not met")', (ev['evidence']['groups']['krateo']['head']['titleKey'], [(r['titleKey'], r['labelKey'], r['detailKey']) for r in ev['evidence']['groups']['krateo']['rows']]),
          ('app.blueprints.detail.evidence-head-krateo-not', [('app.blueprints.detail.evidence-install-test', 'app.blueprints.detail.evidence-none', 'app.marketplace.detail.cert-krateo-value-no')]))
    moved = run(rollout={'shop.last-test': 'Passed;x', 'shop.tested-digest': 'sha256:other'})
    check('sandbox at another digest is Not met and the level is Community', (row(moved, 'evidence-sandbox')['label'], moved['evidence']['level']), ('Not met', 'community'))
    self_ = run(record={**REC, 'data': {**REC['data'], 'approved.by': 'ann'}})
    check('approval by the submitter is Not met', row(self_, 'evidence-second')['label'], 'Not met')
    # APPROVED HERE: the approval's digest is the ENTRY's digest (the entry's digest is sha256:aaa here); the rows say what was true at the approval
    ENT = {**ENTRY, 'digest': 'sha256:aaa'}
    def rows3(o):
        return [(row(o, k)['label'], row(o, k).get('detailKey', '')) for k in ('evidence-validated', 'evidence-sandbox', 'evidence-second')]
    cur = run(entry=ENT)
    check('approved at the entry digest, nothing moved: the three rows with their own evidence', (cur['evidence']['level'], [r[1] for r in rows3(cur)]), ('approved', ['app.blueprints.detail.evidence-validated-met', 'app.blueprints.detail.evidence-sandbox-met', 'app.blueprints.detail.evidence-second-approved']))
    notime = run(entry=ENT, record={**REC, 'data': {k: v for k, v in REC['data'].items() if k != 'approved.at'}})
    check('CONTROL an approval with no time never reads "Approved by bob, ." (the sentence with the submitter instead)', row(notime, 'evidence-second').get('detailKey', ''), 'app.blueprints.detail.evidence-second-met')
    pend = run(entry=ENT, record={**REC, 'data': {**REC['data'], 'chart.digest': 'sha256:bbb', 'chart.version': '1.4.0', 'chart.by': 'cy', 'validated.digest': 'sha256:bbb'}}, rollout={'shop.last-test': 'Passed;x', 'shop.tested-digest': 'sha256:bbb'})
    check('a new version waits: the old entry is still Approved here; the rows stay, undated, "checked before the approval"', (pend['evidence']['level'], [r[0] for r in rows3(pend)], [r[1] for r in rows3(pend)][:2]),
          ('approved', ['Met', 'Met', 'Met'], ['app.blueprints.detail.evidence-before-approval'] * 2))
    check('a submitted, not yet approved version: the Versions card says so and links its onboarding page', (pend['waiting']['show'], pend['waiting']['version'], pend['waiting']['href']), (True, '1.4.0', '/blueprints/onboard?name=shop'))
    A64, B64 = 'a' * 64, 'b' * 64
    # An OCI chart: the approval pins the OCI manifest's digest, the catalog entry carries the archive's
    def ocipage(chart=None, read='', **over):
        e = {**ENTRY, 'digest': 'c' * 64}
        o = run(entry=e, record={**REC, 'data': {**REC['data'], 'chart.version': '1.3.0', 'approved.version': '1.3.0', **over}}, catalog={'entries': {'shop': [e]}},
                compdef=dict(cd(HEALTHY), spec={'chart': {'version': '1.3.0', 'url': 'oci://ghcr.io/o/charts/shop', **(chart or {})}},
                             status=dict(cd(HEALTHY)['status'], **({'chartImages': {'chartDigest': read}} if read else {}))))
        return (o['evidence']['level'], o['badge']['label'])
    check('OCI chart, approved for the installed version: Approved here, pinned or not, also while a newer version waits',
          (ocipage(), ocipage({'digest': 'sha256:aaa'}), ocipage(**{'chart.version': '1.4.0', 'chart.digest': 'sha256:bbb', 'validated.digest': 'sha256:bbb'})), (('approved', 'Approved here'),) * 3)
    check('OCI chart: the digest that was read decides before the version (a moved tag)', (ocipage(read='sha256:aaa')[0], ocipage(read='sha256:bbb')[0]), ('approved', 'community'))
    check('CONTROL OCI chart: another digest pinned, or approved for another version: Community',
          (ocipage({'digest': 'sha256:bbb'}), ocipage(**{'chart.version': '1.2.0', 'approved.version': '1.2.0'})), (('community', 'Community'),) * 2)
    def https(sub, approved):
        d = {k: v for k, v in REC['data'].items() if k != 'chart.digest'}
        return run(entry={**ENTRY, 'digest': A64}, record={**REC, 'data': {**d, 'chart.archiveDigest': sub, 'chart.version': '1.4.0', 'validated.digest': sub, 'approved.digest': approved}})['waiting']['show']
    check('a chart from an https repository (chart.archiveDigest): a newer submission waits; CONTROL the approved one does not, in either spelling',
          (https('sha256:' + B64, 'sha256:' + A64), https('sha256:' + A64, 'sha256:' + A64), https('sha256:' + A64, A64)), (True, False, False))
    check('nothing waiting when the submission is the approved one, with no record, or when the record is unreadable', (cur['waiting']['show'], run(record=None, recordError=[{'code': 404}], rollout={})['waiting']['show'], run(record=None, recordError=[{'code': 403}], rollout={})['waiting']['show']), (False, False, False))
    info = docs[('Descriptions', 'descriptions-blueprint-detail-info')]
    rowsw = jq(expr(info, 'items'), pend)
    check('the Versions card carries the waiting line, with its link', [(r['label'], r['valueParams'], r['href']) for r in rowsw if r['label'] == 'Waiting for approval'], [('Waiting for approval', {'version': '1.4.0'}, '/blueprints/onboard?name=shop')])
    check('and not when nothing waits', [r for r in jq(expr(info, 'items'), cur) if r['label'] == 'Waiting for approval'], [])
    check('the approval row names who and when', row(pend, 'evidence-second')['detailParams']['by'], 'bob')
    # APPROVED HERE and the way to submit the registry's newer version (the Versions card)
    ad = {**REC, 'data': {**REC['data'], 'chart.version': '1.3.0', 'approved.version': '1.3.0'}}
    newer = {**ENTRY, 'version': '1.4.0'}
    def versions(o):
        rs = jq(expr(info, 'items'), o)
        return ([r['value'] for r in rs if r.get('labelKey') == 'app.blueprints.detail.versions-approved-label'],
                [(r['label'], r['valueKey'], r['valueParams'], r['href']) for r in rs if r.get('valueKey') == 'app.blueprints.detail.versions-new-line'])
    link = [('', 'app.blueprints.detail.versions-new-line', {'version': '1.4.0'}, '/blueprints/onboard?name=shop&version=1.4.0')]
    info = docs[('Descriptions', 'descriptions-blueprint-detail-info')]
    check('approved here, and a newer version in the registry: both lines, the link opens the new version', versions(run(entry=newer, record=ad)), (['1.3.0'], link))
    check('who may not write the record sees the approved version and no link', versions(run(entry=newer, record=ad, mayDecide={'allowed': False, 'evaluated': True})), (['1.3.0'], []))
    check('nothing newer: the approved version, no link', versions(run(record=ad)), (['1.3.0'], []))
    waits = {**ad, 'data': {**ad['data'], 'chart.version': '1.4.0', 'chart.digest': 'sha256:bbb'}}
    check('the newer version is already submitted: no link (the waiting row says it)', (versions(run(entry=newer, record=waits))[1], run(entry=newer, record=waits)['waiting']['show']), ([], True))
    never = {**ad, 'data': {k: v for k, v in ad['data'].items() if not k.startswith('approved.')}}
    check('never approved, no record, or an unreadable record: neither line', (versions(run(entry=newer, record=never)), versions(run(entry=newer, record=None, recordError=[{'code': 404}], rollout={})), versions(run(entry=newer, record=None, recordError=[{'code': 500}], rollout={}))), (([], []), ([], []), ([], [])))
    other = run(entry={**ENTRY, 'digest': 'sha256:zzz'}, record={**REC, 'data': {**REC['data'], 'chart.digest': 'sha256:bbb'}})
    check('an entry that is not the approved one is read against chart.digest as before: not approved', other['evidence']['level'], 'community')
    old = run(entry=ENT, record={'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-record-shop'}, 'data': {k: v for k, v in REC['data'].items() if k != 'approved.digest'}})
    check('a record from before the rule (no approved.digest): not approved here', old['evidence']['level'], 'community')
    # AT THE APPROVAL, two things the page must not say kindly (each with its control, the same entry approved properly: cur)
    same = run(entry=ENT, record={**REC, 'data': {**REC['data'], 'approved.by': 'ann'}})
    check('approved by the one who submitted: the second-person row is Not met, never "approved by a second person" (control: another approver is Met)', (row(same, 'evidence-second')['label'], row(same, 'evidence-second').get('detailKey', ''), row(cur, 'evidence-second')['label']), ('Not met', row(same, 'evidence-second').get('detailKey', ''), 'Met'))
    check('and its detail is not the approved-by sentence', row(same, 'evidence-second').get('detailKey', '') != 'app.blueprints.detail.evidence-second-approved', True)
    failed = run(entry=ENT, rollout={'shop.last-test': 'Failed;x', 'shop.tested-digest': 'sha256:aaa'})
    check('the last test at the approved digest did NOT pass: the sandbox row says Not met, also after the approval, not "checked before the approval" (control: a pass is Met)', (row(failed, 'evidence-sandbox')['label'], row(failed, 'evidence-sandbox').get('detailKey', '') != 'app.blueprints.detail.evidence-before-approval', row(cur, 'evidence-sandbox')['label']), ('Not met', True, 'Met'))
    none = run(record=None, recordError=[{'code': 404, 'message': 'not found'}], rollout={})
    check('not onboarded: Community, every criterion No evidence', (none['evidence']['level'], none['evidence']['show'], row(none, 'evidence-validated')['label']), ('community', True, 'No evidence'))
    denied = run(record=None, recordError=[{'code': 403, 'message': 'forbidden'}], rollout={})
    check('a caller refused the record sees no panel', denied['evidence']['show'], False)

    # Onboard entry (ONB-2): only for a caller who may install, on a blueprint with no record and an OCI chart
    def oci(out_kwargs):
        d = cd(HEALTHY)
        d['spec']['chart'] = {'repo': 'shop', 'version': '1.3.0', 'url': 'oci://ghcr.io/o/charts/shop'}
        data = {'name': 'shop', 'namespace': 'krateo-system', 'compdef': d, 'catalog': {'entries': {}}, 'comps': {'items': []}, 'rollout': {}}
        data.update(out_kwargs)
        return jq(ra, data)
    notfound = [{'code': 404, 'message': 'not found'}]
    check('onboard: offered with no record, an OCI chart and install access', (oci({'recordError': notfound, 'mayCreate': [{'allowed': True}]})['onboard']['show'],
          oci({'recordError': notfound})['onboard']['href']), (True, '/blueprints/onboard?name=shop&url=oci%3A%2F%2Fghcr.io%2Fo%2Fcharts%2Fshop&version=1.3.0'))
    check('onboard: not for a caller refused install access', oci({'recordError': notfound, 'mayCreate': [{'allowed': False}]})['onboard']['show'], False)
    check('onboard: not once there is a record', oci({'record': REC})['onboard']['show'], False)
    check('onboard: not when the record could not be read', oci({'recordError': [{'code': 403}]})['onboard']['show'], False)
    check('onboard: not for a chart that is not OCI', run(record=None, recordError=notfound)['onboard']['show'], False)
    ob = docs[('Button', 'blueprint-detail-onboard')]
    evc = docs[('Card', 'card-blueprint-detail-evidence')]
    evc = docs[('Card', 'card-blueprint-detail-evidence')]
    G = {'evidence': {'groups': {'krateo': {'rows': [1]}, 'approved': {'rows': [1]}, 'contract': {'labelKey': 'k'}}}}
    ids = lambda d: [i['resourceRefId'].replace('blueprint-detail-evidence-', '') for i in jq(expr(evc, 'items'), d)]
    check('evidence card: grouped (heads and criteria), the contract apart, the rule, Open onboarding only while offered',
          (ids(dict(G, onboard={'show': True})), ids(dict(G, onboard={'show': False}))),
          (['paragraph-head-krateo', 'listy-krateo', 'paragraph-head-approved', 'listy-approved', 'paragraph-contract-head', 'listy-contract', 'paragraph-rule', 'blueprint-detail-onboard'],
           ['paragraph-head-krateo', 'listy-krateo', 'paragraph-head-approved', 'listy-approved', 'paragraph-contract-head', 'listy-contract', 'paragraph-rule']))
    check('evidence card: not certified draws the head alone; records unreadable draw no Approved group',
          ids({'evidence': {'groups': {'krateo': {'rows': []}, 'approved': None, 'contract': {'labelKey': 'k'}}}}), ['paragraph-head-krateo', 'paragraph-contract-head', 'listy-contract', 'paragraph-rule'])
    check('evidence card: an Approved group with no rows (the record could not be read) draws its sentence and no empty list',
          ids({'evidence': {'groups': {'krateo': {'rows': []}, 'approved': {'head': {'titleKey': 'k'}, 'rows': []}, 'contract': {'labelKey': 'k'}}}}), ['paragraph-head-krateo', 'paragraph-head-approved', 'paragraph-contract-head', 'listy-contract', 'paragraph-rule'])
    cert_open = run(entry=dict(ENTRY, certified='true'))['evidence']['groups']
    check('the heads: Krateo certified 1 of 1 (the install test), Approved here 3 of 3', (cert_open['krateo']['head']['params'], cert_open['approved']['head']['params']), ({'met': 1, 'total': 1}, {'met': 3, 'total': 3}))
    check('onboard: the button says Open onboarding', (ob_label := docs[('Button', 'blueprint-detail-onboard')]['spec']['widgetData']['labelKey']), 'app.blueprints.detail.open-onboarding')
    check('onboard: the button opens the href', jq(expr(ob, 'actions'), {'onboard': {'href': '/blueprints/onboard?name=shop'}}), {'navigate': [{'id': 'onboard', 'type': 'navigate', 'path': '/blueprints/onboard?name=shop'}]})
    # --- inputs: nested objects expand, limits show (BPD-2 follow-up) ---
    deep = {'type': 'object', 'required': ['db'], 'properties': {
        'db': {'type': 'object', 'required': ['size'], 'properties': {
            'size': {'type': 'integer', 'minimum': 10, 'maximum': 100, 'default': 20, 'description': 'Disk.'},
            'name': {'type': 'string'},
            'tls': {'type': 'object', 'properties': {'enabled': {'type': 'boolean', 'default': False}, 'min': {'type': 'integer', 'minimum': 1}}}}},
        'days': {'type': 'integer', 'maximum': 35},
        'l1': {'type': 'object', 'properties': {'l2': {'type': 'object', 'properties': {'l3': {'type': 'object', 'properties': {'l4': {'type': 'object', 'properties': {'x': {'type': 'string'}}}}}}}}}}}
    rws = {r['name']: r for r in run(schema=deep)['inputsView']['rows']}
    check('nested objects become one row per field, dotted', sorted(rws), ['days', 'db.name', 'db.size', 'db.tls.enabled', 'db.tls.min', 'l1.l2.l3.l4'])
    check('limits: both, min only, max only', (rws['db.size']['type'], rws['db.tls.min']['type'], rws['days']['type']), ('integer, 10 to 100', 'integer, min 1', 'integer, max 35'))
    check('required follows the parent object list; a deeper object is one row', (rws['db.size']['required'], rws['db.name']['required'], rws['l1.l2.l3.l4']['type']), ('\u2713', '', 'object'))

    # --- served versions (item 5) ---
    def with_versions(served, held=(), pending=(), **extra):
        d = cd(HEALTHY)
        d['status']['servedVersionsHeld'] = [{'version': v, 'reason': 'instances=3'} for v in held]
        d['status']['servedVersionsPendingPrune'] = [{'version': v, 'eligibleSince': '2026-12-01T00:00:00Z'} for v in pending]
        # the group serves every kind's versions; only the lists that carry THIS kind's plural count
        others = [{'groupVersion': 'composition.krateo.io/v9-9-9', 'resources': [{'name': 'otherthings'}]}]
        return jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': d, 'servedRes': [{'groupVersion': f'composition.krateo.io/{v}', 'resources': [{'name': 'shops'}]} for v in served] + others,
                       'catalog': {'entries': {}}, 'comps': {'items': []}, **extra})
    sv = with_versions(['v1-3-0', 'v1-2-1', 'v1-1-0'], held=['v1-2-1', '*'], pending=['v1-1-0'])['servedVersions']
    check('served versions from API discovery: current (the definition\u0027s), the others, held, pending', (sv['current'], sv['others'], sv['held'], sv['pending']), ('v1-3-0', 'v1-1-0, v1-2-1', 'v1-2-1', 'v1-1-0'))
    check('a version another kind serves is not this kind\u0027s; nothing read: only the current version', (with_versions([])['servedVersions']['others'], with_versions(['v1-3-0'])['servedVersions']['others']), ('', ''))
    dstep0 = None
    dstep = next(s for s in docs[('RESTAction', 'blueprint-detail')]['spec']['api'] if s['name'] == 'discovery')
    check('discovery is one group path, read as the caller, only for a plain group', (dstep['path'], 'endpointRef' in dstep, jq(dstep['dependsOn']['iterator'], {'compdef': cd(HEALTHY)}), jq(dstep['dependsOn']['iterator'], {'compdef': {'status': {'apiVersion': '../x/v1'}}})),
          ('${ "/apis/" + .group }', False, [{'group': 'composition.krateo.io'}], []))
    rstep = next(s for s in docs[('RESTAction', 'blueprint-detail')]['spec']['api'] if s['name'] == 'servedRes')
    asked = jq(rstep['dependsOn']['iterator'], {'discovery': {'versions': [{'groupVersion': 'composition.krateo.io/v1-0-0'}, {'groupVersion': '../x/v1'}, {'groupVersion': 'composition.krateo.io/v2-0-0'}]}})
    check('each served version of the group is asked for its resource list, as the caller; a path-shaped version is never read', ('endpointRef' in rstep, asked),
          (False, [{'group': 'composition.krateo.io', 'version': 'v1-0-0'}, {'group': 'composition.krateo.io', 'version': 'v2-0-0'}]))
    # WHAT IS DIALLED, rendered by snowplow's own path renderer: a value holding a `/` is escaped into one segment, and the read is refused.
    check('the version list of each version is read at /apis/<group>/<version>', [spath.render(rstep['path'], item) for item in asked],
          ['/apis/composition.krateo.io/v1-0-0', '/apis/composition.krateo.io/v2-0-0'])
    infod = docs[('Descriptions', 'descriptions-blueprint-detail-info')]
    labels = [r['label'] for r in jq(expr(infod, 'items'), dict(with_versions(['v1-3-0', 'v1-2-1'], held=['v1-2-1'], pending=['v1-1-0']), chart='shop'))]
    check('the Versions card shows the version rows', [l for l in labels if l in ('Served versions', 'Kept while in use', 'Waiting to be removed')], ['Served versions', 'Kept while in use', 'Waiting to be removed'])
    vrows = {r['label']: r for r in jq(expr(infod, 'items'), dict(with_versions(['v1-3-0', 'v1-2-1']), chart='shop', currentVersion='1.3.0', latestVersion='1.4.0', latestLabel='1.4.0', digest='sha256:7d1c0000000000000000e41a', upgrades={'line': 'Manual'}))}
    check('Versions: installed, abbreviated digest, latest in the registry, the served line and the policy', ([r for r in vrows], vrows['Digest']['value'], vrows['Served versions']['valueParams'], vrows['Upgrade policy']['value']),
          (['Installed', 'Digest', 'Latest in registry', 'Served versions', 'Upgrade policy'], 'sha256:7d1c\u2026e41a', {'stored': 'v1-3-0', 'served': 'v1-2-1'}, 'Manual'))
    only = {r['label']: r for r in jq(expr(infod, 'items'), dict(with_versions(['v1-3-0']), chart='shop', currentVersion='1.3.0'))}
    check('Versions: a version served alone is stored and served', (only['Served versions']['valueKey'], only['Served versions']['valueParams']), ('app.blueprints.detail.versions-served-only', {'stored': 'v1-3-0'}))
    # A FAILED READ OF THE GROUP OR OF ITS VERSIONS IS NOT "STORED AND SERVED": the row says it could not be read; read, it is as before.
    refused = [{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}]
    for label, extra in (('discovery refused', {'discoveryError': refused}), ('a version list failed', {'servedResError': [{'code': 503, 'reason': 'ServiceUnavailable', 'message': 'unavailable'}]})):
        un = with_versions(['v1-3-0'], **extra)
        srow = {r['label']: r for r in jq(expr(infod, 'items'), dict(un, chart='shop', currentVersion='1.3.0'))}['Served versions']
        check(f'Versions, {label}: unread, never "stored and served"', (un['servedVersions']['unread'], srow['valueKey'], srow['value']), (True, 'app.clusters.register-note.unread-reason', 'The cluster could not be reached.' if 'discoveryError' not in extra else 'You don\'t have access.'))
    check('Versions, read: not unread', with_versions(['v1-3-0'])['servedVersions']['unread'], False)
    infc = docs[('Card', 'card-blueprint-detail-info')]
    check('Versions card: nothing newer says there is no update action; a newer one the actions; a failed definition says it too', ([i['resourceRefId'] for i in jq(expr(infc, 'items'), {'currentVersion': '1.3.0', 'latestVersion': '1.3.0'})], [i['resourceRefId'] for i in jq(expr(infc, 'items'), {'currentVersion': '1.3.0', 'latestVersion': '1.4.0', 'updateAvailable': True})],
          [i['resourceRefId'] for i in jq(expr(infc, 'items'), {'currentVersion': '1.3.0', 'latestVersion': '1.3.0', 'definitionAlert': {'title': 'x'}})]),
          (['descriptions-blueprint-detail-info', 'blueprint-detail-update-none'], ['descriptions-blueprint-detail-info', 'blueprint-detail-update-actions'], ['descriptions-blueprint-detail-info', 'blueprint-detail-update-none']))

    # --- controller pods (item 1) ---
    gate = next(s for s in docs[('RESTAction', 'blueprint-detail')]['spec']['api'] if s['name'] == 'ctrlDeploy')
    pit = gate['dependsOn']['iterator']
    local = cd(HEALTHY); local['status']['controller'] = {'mode': 'Dedicated', 'namespace': 'krateo-system', 'deployment': 'shops-v1-3-0-controller'}
    remote = json.loads(json.dumps(local)); remote['status']['target'] = {'mode': 'Remote'}
    bad_name = json.loads(json.dumps(local)); bad_name['status']['controller']['deployment'] = '../x'
    check('the Deployment is read only for a local target and a plain name', ([len(jq(pit, {'compdef': x})) for x in (local, remote, bad_name, cd(HEALTHY))]), [1, 0, 0, 0])
    check('its path is the recorded namespace and Deployment, as the caller', (gate['path'], 'endpointRef' in gate), ('${ "/apis/apps/v1/namespaces/" + .namespace + "/deployments/" + .deployment }', False))
    def pods(have, want):
        d = json.loads(json.dumps(local)); d['spec']['deploy'] = {'targetRef': {'name': 'aks-dev-we'}}
        dep = {'kind': 'Deployment', 'spec': {'replicas': want}, 'status': {'readyReplicas': have} if have is not None else {}}
        out = jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': d, 'catalog': {'entries': {}}, 'comps': {'items': []}, 'ctrlDeploy': dep})
        return next(f for f in out['facts'] if f['title'] == 'Controller')
    c0 = pods(0, 1)
    check('controller down with pods: "0 of 1 pods ready on <cluster>", keyed', (c0['detail'], c0['detailKey'], c0['detailParams']), ('0 of 1 pods ready on aks-dev-we.', 'app.blueprints.detail.fact-controller-pods', {'ready': 0, 'desired': 1, 'cluster': 'aks-dev-we'}))
    check('no Deployment read: no pods line (the fact stays as it was)', 'detailKey' not in next(f for f in run(HEALTHY)['facts'] if f['title'] == 'Controller'), True)

    pool = json.loads(json.dumps(local)); pool['status']['controller'].update({'mode': 'Pool', 'pool': 'p1'})
    rem = json.loads(json.dumps(local)); rem['status']['target'] = {'mode': 'Remote'}; rem['spec']['deploy'] = {'targetRef': {'name': 'aks-eu'}}
    def ctl(d, dep=None):
        out = jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': d, 'catalog': {'entries': {}}, 'comps': {'items': []}, **({'ctrlDeploy': dep} if dep else {})})
        return next(f for f in out['facts'] if f['title'] == 'Controller')
    dep = {'kind': 'Deployment', 'spec': {'replicas': 2}, 'status': {'readyReplicas': 2}}
    check('pool: the shared pool is named and the pods counted', (ctl(pool, dep)['detailKey'], ctl(pool, dep)['detailParams']), ('app.blueprints.detail.fact-controller-pool-pods', {'ready': 2, 'desired': 2, 'pool': 'p1'}))
    check('remote: names the target, no Deployment is read', (ctl(rem, dep)['detailKey'], ctl(rem)['detailParams']), ('app.blueprints.detail.fact-controller-remote', {'cluster': 'aks-eu'}))
    check('scale to zero: 0 of 0 is not a problem, the idle tile stays', ctl(json.loads(json.dumps(cd([c('Ready', 'True', 'ScaledToZero'), c('ControllerActive', 'False', 'ScaledToZero')])) ))['textKey'], 'app.blueprints.detail.fact-controller-idle')

    # --- Krateo certified (the catalog contract): certified:"true" on the entry; support-until; absent means not certified / unknown ---
    cert_entry = dict(ENTRY, certified='true', annotations=dict(ENTRY['annotations'], **{'krateo.io/support-until': '2027-06-30'}))
    kc = run(entry=cert_entry)
    check('every criterion names the record it was read from, in the lists too', (all(r.get('source') for r in cur['evidence']['rows']), sum(1 for d in docs.values() if d.get('kind') == 'Listy' and '-evidence-' in d['metadata']['name'] and d['spec']['widgetData']['itemTemplate'].get('trailingText') == '{source}')), (True, 3))
    check('certified: its group leads, with the one criterion the catalog entry proves (the install test; no support window, no test-report row)', ([r['titleKey'].rsplit('.', 1)[1] for r in kc['evidence']['groups']['krateo']['rows']], kc['evidence']['groups']['krateo']['head']['titleKey'], kc['evidence']['level']), (['evidence-install-test'], 'app.blueprints.detail.evidence-head-krateo', 'certified'))
    check('no certified claim: no Krateo row (not certified is not drawn as a failed criterion)', [r['titleKey'] for r in run()['evidence']['rows'] if 'krateo' in r['titleKey'] or 'support' in r['titleKey']], [])
    check('a support-until annotation draws nothing', [r['titleKey'] for r in kc['evidence']['rows'] if 'support' in r['titleKey']], [])
    check('the level is said once: no flat "Certification" row, the group heads say it', [r['titleKey'] for r in kc['evidence']['rows'] if r['titleKey'].endswith('evidence-level') or r['titleKey'].endswith('evidence-krateo')], [])
    check('certified: "false" or another value is not certified', run(entry=dict(ENTRY, certified='false'))['evidence']['level'], 'approved')
    nr = run(entry=cert_entry, record=None, recordError=[{'code': 403}], rollout={})['evidence']
    check('records unreadable but certified: the catalog\u0027s claim still shows, without guessed criteria', (nr['show'], [r['titleKey'].rsplit('.', 1)[1] for r in nr['rows']]), (True, ['evidence-install-test', 'evidence-contract']))

    check('records refused (403): the permission boundary, not a failure: no Approved group, no sentence', nr['groups']['approved'], None)
    nr1 = run(entry=cert_entry, record=None, recordError=[{'code': 500}], rollout={})['evidence']
    # --- the card says only what it read: rollout ok/failed/denied x record ok/failed x approval for the shown digest yes/no, the exact keys of
    #     the headline, the sandbox row and the contract row (the entry carries its digest, as the real catalogue does) ---
    DG = 'sha256:' + 'a' * 64
    E_D = dict(ENTRY, digest=DG)
    rec_ok = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-record-shop'}, 'data': {'chart.digest': DG, 'chart.by': 'ann', 'validated.digest': DG, 'validated.by': 'ann', 'validated.at': '2026-12-05T10:00:00Z',
              'approved.by': 'bob', 'approved.at': '2026-12-06T10:00:00Z', 'approved.digest': DG}}
    rec_na = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-record-shop'}, 'data': {k: v for k, v in rec_ok['data'].items() if not k.startswith('approved.')}}
    ro_ok = {'shop.last-test': 'Passed;x', 'shop.tested-digest': DG, 'shop.tested-contract': 'v2'}
    K = 'app.blueprints.detail.'
    table = {}
    def case(ro, rc, appr):
        kw = {'entry': E_D}
        if ro == 'ok': kw.update(rollout=ro_ok)
        elif ro == 'failed': kw.update(rollout={}, rolloutError=[{'code': 500, 'message': 'boom'}])
        else: kw.update(rollout={}, rolloutError=[{'code': 403, 'message': 'forbidden'}])
        if rc == 'ok': kw.update(record=rec_ok if appr else rec_na)
        else: kw.update(record=None, recordError=[{'code': 500, 'message': 'boom'}])
        ev = run(**kw)['evidence']
        sb = [r['labelKey'].rsplit('.', 1)[1] for r in ev['rows'] if r['titleKey'].endswith('evidence-sandbox')]
        ct = ev['groups']['contract']
        return (ev['groups']['approved']['head']['titleKey'].rsplit('.', 1)[1], sb[0] if sb else '-', ct['labelKey'].rsplit('.', 1)[1] if ct else '-')
    want = {
        ('ok', 'ok', True): ('evidence-head-approved', 'evidence-met', 'evidence-contract-v2'),
        ('ok', 'ok', False): ('evidence-head-approved-not', 'evidence-met', 'evidence-contract-v2'),
        ('failed', 'ok', True): ('evidence-head-approved', 'evidence-met', 'evidence-contract-unread'),
        ('failed', 'ok', False): ('evidence-head-approved-unread', 'evidence-unread', 'evidence-contract-unread'),
        ('denied', 'ok', True): ('evidence-head-approved', 'evidence-met', '-'),
        ('denied', 'ok', False): ('evidence-head-approved-not-known', 'evidence-admins-only', '-'),
        ('ok', 'failed', True): ('evidence-record-unread', '-', 'evidence-contract-v2'),
        ('ok', 'failed', False): ('evidence-record-unread', '-', 'evidence-contract-v2'),
        ('failed', 'failed', True): ('evidence-record-unread', '-', 'evidence-contract-unread'),
        ('failed', 'failed', False): ('evidence-record-unread', '-', 'evidence-contract-unread'),
        ('denied', 'failed', True): ('evidence-record-unread', '-', '-'),
        ('denied', 'failed', False): ('evidence-record-unread', '-', '-')}
    got = {k: case(*k) for k in want}
    for k in want:
        check('evidence table, rollout %s / record %s / approved for this digest %s: headline, sandbox row, contract row' % k, got[k], want[k])
    c_no = run(entry=E_D, rollout={k: v for k, v in ro_ok.items() if not k.endswith('tested-contract')})['evidence']['groups']['contract']
    check('rollout read, no contract recorded: "No contract recorded" (neutral), not "does not follow"', (c_no['labelKey'], c_no['detailKey']), (K + 'evidence-contract-none', K + 'evidence-contract-not-followed-detail'))
    c_mv = run(entry=E_D, rollout=dict(ro_ok, **{'shop.tested-digest': 'sha256:' + 'c' * 64}))['evidence']['groups']['contract']
    check('rollout read, v2 recorded at another digest: does not follow, and the detail says so', (c_mv['labelKey'], c_mv['detailKey']), (K + 'evidence-contract-not-followed', K + 'evidence-contract-other-detail'))
    c_nd = run(entry=dict(ENTRY), record=None, recordError=[{'code': 500}], rollout=ro_ok)['evidence']['groups']['contract']
    check('v2 recorded, but neither the record nor the entry has a digest to compare: unread, not "does not follow"', (c_nd['labelKey'], c_nd['detail']),
          (K + 'evidence-contract-unread', 'The contract could not be checked right now: a record it needs could not be read.'))
    c_den = run(entry=E_D, rollout={}, rolloutError=[{'code': 403, 'message': 'forbidden'}])['evidence']
    check('rollout refused (403): no contract row in the rows either', [r['titleKey'] for r in c_den['rows'] if r['titleKey'].endswith('evidence-contract')], [])
    check('the sandbox unread row has its own detail key', [r['detailKey'] for r in run(entry=E_D, record=rec_na, rollout={}, rolloutError=[{'code': 500}])['evidence']['rows'] if r['titleKey'].endswith('evidence-sandbox')], [K + 'evidence-sandbox-unread'])
    check('records failed to read: the Approved group says so in one sentence, with no rows', (nr1['groups']['approved']['head']['titleKey'], nr1['groups']['approved']['rows']), ('app.blueprints.detail.evidence-record-unread', []))
    nr2 = run(entry=ENTRY, record=None, recordError=[{'code': 500}], rollout={})['evidence']
    check('records failed to read and not certified: the card is still drawn, to say so', (nr2['show'], nr2['groups']['approved']['head']['titleKey']), (True, 'app.blueprints.detail.evidence-record-unread'))

    # --- the sandbox criterion for a reader who cannot read the rollout ConfigMap: visible to platform admins, never a failure ---
    hid = run(rollout={}, rolloutError=[{'code': 403, 'message': 'forbidden'}])['evidence']
    sb = next(r for r in hid['rows'] if r['titleKey'].endswith('evidence-sandbox'))
    check('rollout not readable: the sandbox row says admins only', (sb['label'], sb['detailKey'], sb['color']), ('Admins only', 'app.blueprints.detail.evidence-sandbox-admins', 'gray'))
    check('and the head says what IS known (not approved here yet), with no count: the sandbox criterion is unknown', (hid['groups']['approved']['head']['titleKey'], hid['groups']['approved']['head']['params']), ('app.blueprints.detail.evidence-head-approved-not-known', {}))
    check('the record is readable: the validation row still says Met although the rollout is not', next(r['label'] for r in hid['rows'] if r['titleKey'].endswith('evidence-validated')), 'Met')
    # CONTROL: approved at the entry's digest and the rollout not readable: the approval itself says the test passed, so the head says Approved here (3 of 3), never "not shown"
    ha = run(entry=dict(ENTRY, digest='sha256:aaa'), rollout={}, rolloutError=[{'code': 403}])['evidence']
    check('CONTROL approved here with the rollout not readable: Approved here, the sandbox row checked before the approval', (ha['groups']['approved']['head']['titleKey'], ha['groups']['approved']['head']['params'],
          next(r['label'] for r in ha['rows'] if r['titleKey'].endswith('evidence-sandbox'))), ('app.blueprints.detail.evidence-head-approved', {'met': 3, 'total': 3}, 'Met'))
    check('a 404 on the rollout is "no test yet", not hidden', next(r['label'] for r in run(rollout={}, rolloutError=[{'code': 404}])['evidence']['rows'] if r['titleKey'].endswith('evidence-sandbox')), 'Met' if False else 'No evidence')
    # --- the running compositions' state words carry their catalog keys (a key looked up under the wrong spelling left "Not ready" English) ---
    def comp(name, ready):
        return {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop', 'metadata': {'name': name, 'namespace': 'team', 'creationTimestamp': '2026-12-02T09:00:00Z'},
                'status': {'conditions': [{'type': 'Ready', 'status': ready, 'reason': 'Available' if ready == 'True' else 'ReconcileError'},
                                          {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}}
    crows = {r['name']: (r['stateText'], r['stateKey']) for r in run(comps={'items': [comp('a', 'True'), comp('b', 'False')]})['compositions']}
    check('a running composition: Ready and Not ready each name the shared state key', crows,
          {'a': ('Ready', 'app.shared.composition-state.healthy'), 'b': ('Not ready', 'app.shared.composition-state.failed')})
    # --- contract wording (item 9) ---
    check('contract not recorded: "No contract recorded", neutral', (row(ev, 'evidence-contract')['label'], row(run(rollout={}), 'evidence-contract')['label'], row(run(rollout={}), 'evidence-contract')['labelKey']),
          ('Follows contract v2', 'No contract recorded', 'app.blueprints.detail.evidence-contract-none'))

    # --- the one update action (item 11) ---
    info = docs[('Card', 'card-blueprint-detail-info')]
    mount = lambda out: [i['resourceRefId'] for i in jq(expr(info, 'items'), out)]
    check('update actions: with a newer version, also without the right to update (the button greys itself)', (mount({'updateAvailable': True, 'may': {'update': True}}), mount({'updateAvailable': True}), mount({'updateAvailable': True, 'may': {'update': False}}), mount({'updateAvailable': False, 'may': {'update': True}})),
          (['descriptions-blueprint-detail-info', 'blueprint-detail-update-actions'], ['descriptions-blueprint-detail-info', 'blueprint-detail-update-actions'], ['descriptions-blueprint-detail-info', 'blueprint-detail-update-actions'], ['descriptions-blueprint-detail-info']))
    upd = docs[('Button', 'blueprint-detail-update-latest')]
    check('Update patches spec.chart.version to the latest, labelled with it', (jq(expr(upd, 'actions.rest[0].payload'), {'latestVersion': '1.4.0'}), upd['spec']['widgetData']['label'], jq(expr(upd, 'labelParams'), {'latestVersion': '1.4.0'})),
          ({'spec': {'chart': {'version': '1.4.0'}}}, 'Update to the latest version', {'version': '1.4.0'}))
    # --- the update asks first, and the platform's own definitions have none ---
    for place in ('latest', 'header'):
        b = docs[('Button', f'blueprint-detail-update-{place}')]
        check(f'update {place}: always asks', (b['spec']['widgetData']['actions']['rest'][0]['confirmation']['okLabelKey'], jq(expr(b, 'actions.rest[0].confirmation'), {'confirm': {'title': 't'}})), ('app.blueprints.update.ok', {'title': 't'}))
    newer = dict(ENTRY, version='1.4.0')
    def asked(meta=None, pol=None, **extra):
        d = cd(HEALTHY)
        d['metadata'].update(meta or {})
        if pol:
            d['spec']['upgradePolicy'] = pol
        return run(entry=newer, compdef=d, comps={'items': [comp('a', 'True'), comp('b', 'True')]}, **extra)
    mode = lambda o: (o['confirm']['messageKey'].rsplit('.', 1)[1], 'noteKey' in o['confirm'])
    o = asked()
    check('Automatic (none set): every composition moves, how many is said, no way back', (mode(o), o['confirm']['messageParams'], o['confirm']['titleParams'], o['platform'], o['updateAvailable']),
          (('confirm-move', True), {'to': '1.4.0', 'count': 2}, {'name': 'shop', 'from': '1.3.0', 'to': '1.4.0'}, False, True))
    check('Paused and Manual: nothing moves, no sentence about going back', (mode(asked(pol='Paused')), mode(asked(pol='Manual'))), (('confirm-paused', False), ('confirm-manual', False)))
    check('Manual already approved for this version: they move', mode(asked({'annotations': {'krateo.io/upgrade-to-version': 'v1-4-0'}}, 'Manual')), ('confirm-move', True))
    check('compositions not read: said, never a number', mode(asked(compsError={'code': 500})), ('confirm-move-unread', True))
    for label, meta in (('released by Helm into the portal namespace', {'annotations': {'meta.helm.sh/release-namespace': 'default'}}), ('managed by the installer', {'labels': {'app.kubernetes.io/managed-by': 'krateo-installer'}})):
        p = asked(meta)
        check(f'the platform\'s own ({label}): no update', (p['platform'], p['updateAvailable'], mount(p)), (True, False, ['descriptions-blueprint-detail-info', 'blueprint-detail-platform-version']))
    check('released by Helm elsewhere, or managed by Helm: not the platform\'s', asked({'annotations': {'meta.helm.sh/release-namespace': 'team-a'}, 'labels': {'app.kubernetes.io/managed-by': 'Helm'}})['platform'], False)
    prev = docs[('Button', 'blueprint-detail-update-preview')]
    check('Preview opens the impact for the latest', jq(expr(prev, 'actions'), {'namespace': 'n', 'name': 'shop', 'latestVersion': '1.4.0'})['navigate'][0]['path'], '/blueprints/n/shop?to=1.4.0')
    check('the picker form and cards are gone', [k for k in (('Form', 'blueprint-update'), ('Card', 'card-blueprint-detail-update'), ('Card', 'card-blueprint-impact-picker')) if k in docs], [])

    # The one detail-page look (the audit's #90): the form variant in two columns; the sentences are body font, the code values stay mono.
    for kind_name in ('descriptions-blueprint-detail-info', 'descriptions-blueprint-detail-about'):
        d = docs[('Descriptions', kind_name)]['spec']['widgetData']
        check(f'{kind_name}: the detail-pages look (audit #90: form variant), the label on the value row, not bordered', (d.get('variant'), d.get('column'), d.get('labelLayout'), d.get('bordered')), ('form', 1, 'inline', False))
    right = docs[('Flex', 'blueprint-detail-col-right')]
    check('the right column leads with the evidence, then the conditions (the Versions card ends the left column)', [i['resourceRefId'] for i in jq(expr(right, 'items'), ev)][:2], ['card-blueprint-detail-evidence', 'card-blueprint-detail-conditions'])
    check('no evidence card for a refused caller', 'card-blueprint-detail-evidence' in [i['resourceRefId'] for i in jq(expr(right, 'items'), denied)], False)

    tbl = docs[('Table', 'blueprint-detail-inputs')]['spec']
    cells = jq(expr(docs[('Table', 'blueprint-detail-inputs')], 'dataSource'), out)
    check('inputs table: no Required column; a required input says so under its name; no download',
          ([c['valueKey'] for c in tbl['widgetData']['columns']], cells[0][0].get('secondaryText'), cells[0][0].get('secondaryTextKey'), 'secondaryText' in cells[1][0], tbl['widgetData'].get('exportable')),
          (['name', 'type', 'default', 'description'], 'required', 'app.blueprints.detail.inputs-required-flag', False, False))
    check('a required input says so in red', cells[0][0].get('secondaryColor'), 'red')
    check('evidence rows carry a glyph by state: check, cross, question mark', ([r['icon'] for r in ev['evidence']['groups']['approved']['rows']], [r['icon'] for r in none['evidence']['groups']['approved']['rows']], row(moved, 'evidence-sandbox')['icon']), (['fa-check'] * 3, ['fa-question'] * 3, 'fa-xmark'))
    # where the inputs come from, under the table
    authored = run(compdef=cd(HEALTHY + [c('ValuesSchemaAuthored', 'True', 'Authored')]))
    inferred = run(compdef=cd(HEALTHY + [c('ValuesSchemaAuthored', 'False', 'InferredFromValues')]))
    check('inputs foot: authored / inferred / not said', (authored['inputsView']['foot'], inferred['inputsView']['foot'], out['inputsView']['foot']), ('authored', 'inferred', ''))
    foot = docs[('Paragraph', 'blueprint-detail-inputs-foot')]
    check('inputs foot: its sentence follows the state, with the count', (jq(expr(foot, 'textKey'), inferred), jq(expr(foot, 'textKey'), authored), jq(expr(foot, 'textParams'), authored)),
          ('app.blueprints.detail.inputs-foot-inferred', 'app.blueprints.detail.inputs-foot-authored', {'count': 4}))
    icard = docs[('Card', 'card-blueprint-detail-inputs')]
    check('inputs card: the foot is mounted only when the platform says where the inputs come from', ([i['resourceRefId'] for i in jq(expr(icard, 'items'), authored)], [i['resourceRefId'] for i in jq(expr(icard, 'items'), out)]),
          (['table-blueprint-detail-inputs', 'paragraph-blueprint-detail-inputs-foot'], ['table-blueprint-detail-inputs']))
    # the columns, as the canvas draws them: About ends the LEFT column (under the compositions, in the wide column, so the two end together); the conditions lead the right one while some need attention
    left = [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), out)]
    check('left column: inputs, what it creates, running compositions, About, how its controller runs, then the Versions card (which, with the update flow, balances the evidence card on the right)', left, ['card-blueprint-detail-inputs', 'card-blueprint-detail-compositions', 'card-blueprint-detail-about', 'card-blueprint-controller', 'card-blueprint-detail-info'])
    right_items = lambda o: [i['resourceRefId'] for i in jq(expr(right, 'items'), o)]
    check('right column, healthy: evidence, conditions', right_items(out),
          ['card-blueprint-detail-evidence', 'card-blueprint-detail-conditions'])
    sick = run(compdef=cd(HEALTHY + [c('ChartImagesRecorded', 'False', 'TooManyImages', 'x')]))
    check('right column, a condition needs attention: conditions first', right_items(sick),
          ['card-blueprint-detail-conditions', 'card-blueprint-detail-evidence'])
    check('left column, refused caller: About still stands above the controller and Versions cards', [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), denied)][-3:], ['card-blueprint-detail-about', 'card-blueprint-controller', 'card-blueprint-detail-info'])
    # NOTHING RUNNING, NOTHING ELSE ON THE LEFT: the wide column would be one short card over empty space (the audit's no-useless-empty-space rule),
    # so the Conditions card joins the Versions card (which always ends this column) and the certification evidence stays on the right. Any other left card keeps the columns as they were.
    import copy
    quiet = copy.deepcopy(out)
    quiet.update({'rollup': {'state': 'none'}, 'inputsView': {'count': 0}, 'contents': {'state': 'none'}, 'about': {'show': False}, 'deployedOn': {'show': False}, 'migratedValues': {}})
    quiet['evidence'] = dict(quiet.get('evidence') or {}, show=True)
    left_of = lambda o: [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), o)]
    check('nothing running and nothing else on the left: Conditions joins Versions, with the controller card between them', left_of(quiet), ['card-blueprint-detail-compositions', 'card-blueprint-detail-conditions', 'card-blueprint-controller', 'card-blueprint-detail-info'])
    check('... and the right column keeps only the evidence', right_items(quiet), ['card-blueprint-detail-evidence'])
    quiet_sick = copy.deepcopy(quiet); quiet_sick['conditionsView'] = {'attentionCount': 1}
    check('... also when a condition needs attention: the same place, above the controller card and Versions', left_of(quiet_sick), ['card-blueprint-detail-compositions', 'card-blueprint-detail-conditions', 'card-blueprint-controller', 'card-blueprint-detail-info'])
    # EVERY CARD EXACTLY ONCE across both columns, in every scenario (a card listed twice would be drawn twice, one listed nowhere would vanish).
    both = lambda o: left_of(o) + right_items(o)
    scenarios = {'healthy': out, 'sick': sick, 'quiet': quiet, 'quiet_sick': quiet_sick, 'denied': denied}
    for what, change in (('About is shown', {'about': {'show': True}}), ('an input table is shown', {'inputsView': {'count': 2}}), ('what it creates is shown', {'contents': {'state': 'ready'}}),
                         ('Deployed on is shown', {'deployedOn': {'show': True}}), ('a composition runs', {'rollup': {'state': 'list'}}), ('there is no evidence card', {'evidence': {'show': False}})):
        scenarios['quiet + ' + what] = dict(copy.deepcopy(quiet), **change)
    # A FAILED DEFINITION whose evidence may not be read has no evidence card and its About card goes to the right column: with no inputs and no compositions the left would
    # hold Compositions + Versions only, the right Conditions + About (about 490 px of empty space on the left). Conditions then joins the left; About stays right.
    failed = copy.deepcopy(quiet)
    failed['evidence'] = {'show': False}
    failed['definitionAlert'] = {'title': 'The definition failed'}
    for inputs in (0, 2):
        for about in (True, False):
            f = copy.deepcopy(failed); f['inputsView'] = {'count': inputs}; f['about'] = {'show': about}
            label = f"failed definition, {'with' if inputs else 'no'} inputs, {'About' if about else 'no About'}"
            scenarios[label] = f
            check(f'{label}: neither column is empty', (len(left_of(f)) > 0, len(right_items(f)) > 0), (True, True))
    for name, o in scenarios.items():
        ids = both(o)
        check(f'{name}: every card exactly once across the two columns', sorted(set(i for i in ids if ids.count(i) > 1)), [])
        check(f'{name}: the Versions card is listed on the left, at its end', left_of(o)[-1], 'card-blueprint-detail-info')
        check(f'{name}: the right column never lists the Versions card', 'card-blueprint-detail-info' in right_items(o), False)
    f = copy.deepcopy(failed); f['about'] = {'show': True}
    check('failed definition, no inputs, About: Conditions joins Versions on the left', left_of(f), ['card-blueprint-detail-compositions', 'card-blueprint-detail-conditions', 'card-blueprint-controller', 'card-blueprint-detail-info'])
    check('... and About alone stays on the right', right_items(f), ['card-blueprint-detail-about'])
    # CONTROL: with the old term of the sparse condition (evidence only) the same scenario leaves Conditions + About on the right and the left short.
    old = expr(docs[('Flex', 'blueprint-detail-col-left')], 'items')
    new_term = '((.evidence.show // false) or ((.about.show // false) and ((.definitionAlert // null) != null)))'
    assert new_term in old, 'the sparse condition no longer carries the failed-definition term'
    check('CONTROL (old term): the failed definition leaves the left with Compositions and Versions only', [i['resourceRefId'] for i in jq(old.replace(new_term, '(.evidence.show // false)'), f)], ['card-blueprint-detail-compositions', 'card-blueprint-controller', 'card-blueprint-detail-info'])
    # both columns carry the same one expression (the shared define), not two copies
    check('both columns carry the very same sparse condition', new_term in expr(docs[('Flex', 'blueprint-detail-col-right')], 'items'), True)
    for what, change in (('About is shown', {'about': {'show': True}}), ('an input table is shown', {'inputsView': {'count': 2}}), ('what it creates is shown', {'contents': {'state': 'ready'}}),
                         ('Deployed on is shown', {'deployedOn': {'show': True}}), ('a composition runs', {'rollup': {'state': 'list'}}), ('there is no evidence card', {'evidence': {'show': False}})):
        other = dict(copy.deepcopy(quiet), **change)
        check(f'CONTROL: {what}, the columns stay as they were (Versions ends the left column, Conditions on the right)', ('card-blueprint-detail-info' in left_of(other), 'card-blueprint-detail-info' in right_items(other), 'card-blueprint-detail-conditions' in right_items(other), 'card-blueprint-detail-conditions' in left_of(other)), (True, False, True, False))

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
