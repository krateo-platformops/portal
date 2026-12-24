#!/usr/bin/env python3
"""The blueprint page's inputs, About rows and certification evidence (BPD-2, portal#867).

blueprint-detail computes, over the chart as rendered:
  inputsView   the top-level properties of the version's values.schema.json: name, required, type, default, description.
  about        the catalog entry of the INSTALLED version; a field the entry does not declare is a row whose own label says
               "not declared"; no entry at all is no card (never "not declared").
  evidence     "Approved here" as the onboarding record and the rollout ConfigMap show it today: validated at the pinned digest,
               sandbox-tested at it, approved by a second person: each Met, Not met or No evidence, with the field it came from.
               "Krateo certified" has no row until the catalog carries publisher evidence. The panel is absent when the caller may read neither.
BLUEPRINTS_CHART=<dir> without the change is the failing control. Uses `helm` and `jq`. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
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
            'spec': {'chart': {'repo': 'shop', 'version': version}},
            'status': {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop', 'resource': 'shops', 'conditions': conds}}


def comp(name, ready, synced='True', reason='Available'):
    return {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Shop',
            'metadata': {'name': name, 'namespace': 'shop', 'creationTimestamp': '2026-12-02T00:00:00Z'},
            'status': {'conditions': [c('Ready', ready, reason), c('Synced', synced, 'ReconcileSuccess')]}}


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
    ENTRY = {'version': '1.3.0', 'description': 'A database.', 'maintainers': [{'name': 'Team', 'email': 't@example.org'}],
             'sources': ['https://github.com/o/r'], 'keywords': ['db', 'sql'], 'appVersion': '16', 'annotations': {'krateo.io/category': 'database', 'krateo.io/maturity': 'stable'}}
    REC = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-record-shop'}, 'data': {
        'chart.digest': 'sha256:aaa', 'chart.by': 'ann', 'validated.digest': 'sha256:aaa', 'validated.by': 'ann', 'validated.at': '2026-12-05T10:00:00Z',
        'approved.by': 'bob', 'approved.digest': 'sha256:aaa'}}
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

    # inputs
    out = run()
    check('inputs: four rows, one required', (out['inputsView']['count'], out['inputsView']['required']), (4, 1))
    rows = {r['name']: r for r in out['inputsView']['rows']}
    check('inputs: enum, integer default and list type', (rows['region']['type'], rows['size']['default'], rows['nets']['type'], rows['name']['required'], rows['name']['default']),
          ('enum a | b', '20', 'list of string', '✓', '—'))
    check('inputs: none without a schema', run(schema=None)['inputsView']['count'], 0)
    check('inputs: the card mounts only with inputs (and the contents card only with a record)', [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), out)][:2] ,
          ['card-blueprint-detail-inputs', 'card-blueprint-detail-compositions'])
    check('inputs: no card without inputs', 'card-blueprint-detail-inputs' in [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), run(schema=None))], False)

    # about
    about = {r['labelKey']: r for r in out['about']['rows']}
    check('about: declared rows carry their value and a link', (about['app.blueprints.detail.about-maintainers']['value'], about['app.blueprints.detail.about-source']['href'], about['app.blueprints.detail.about-category']['value']),
          ('Team <t@example.org>', 'https://github.com/o/r', 'database \u00b7 stable'))
    kw = about['app.blueprints.detail.about-keywords']
    check('about: Keywords are tags, not a joined line', (kw.get('tags'), 'value' in kw, kw.get('tagColor')), (['db', 'sql'], False, 'gray'))
    sparse = run(entry={'version': '1.3.0'})['about']
    check('about: Maintainers and Home say none is declared; nothing else is invented; an entry that declares nothing is no card', ([(r['labelKey'], r['valueKey']) for r in sparse['rows']], sparse['show']),
          ([('app.blueprints.detail.about-maintainers', 'app.blueprints.detail.about-none'), ('app.blueprints.detail.about-home', 'app.blueprints.detail.about-none')], False))
    half = run(entry={'version': '1.3.0', 'keywords': ['a']})['about']
    check('about: one declared row is enough for the card', (half['show'], [r['labelKey'].rsplit('-', 1)[1] for r in half['rows']]), (True, ['maintainers', 'home', 'keywords']))
    pkg = run(compdef=dict(cd(HEALTHY), spec={'chart': {'repo': 'shop', 'version': '1.3.0', 'url': 'oci://ghcr.io/o/charts/shop'}}))['about']['rows']
    check('about: the package is the OCI address the definition pulls from', [(r['label'], r['value']) for r in pkg if r['label'] == 'Package'], [('Package', 'oci://ghcr.io/o/charts/shop')])
    check('about: no package row for a chart not pulled from an OCI registry', [r['label'] for r in out['about']['rows'] if r['label'] == 'Package'], [])
    check('about: no catalog entry, no card', run(entry=None)['about']['show'], False)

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
    check('not certified: the Krateo group says so and draws no criterion (R8: its data is one install test, nothing per criterion)', (ev['evidence']['groups']['krateo']['head']['titleKey'], ev['evidence']['groups']['krateo']['rows']), ('app.blueprints.detail.evidence-head-krateo-not', []))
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
    pend = run(entry=ENT, record={**REC, 'data': {**REC['data'], 'chart.digest': 'sha256:bbb', 'chart.version': '1.4.0', 'chart.by': 'cy', 'validated.digest': 'sha256:bbb'}}, rollout={'shop.last-test': 'Passed;x', 'shop.tested-digest': 'sha256:bbb'})
    check('a new version waits: the old entry is still Approved here; the rows stay, undated, "checked before the approval"', (pend['evidence']['level'], [r[0] for r in rows3(pend)], [r[1] for r in rows3(pend)][:2]),
          ('approved', ['Met', 'Met', 'Met'], ['app.blueprints.detail.evidence-before-approval'] * 2))
    check('a submitted, not yet approved version: the Versions card says so and links its onboarding page', (pend['waiting']['show'], pend['waiting']['version'], pend['waiting']['href']), (True, '1.4.0', '/blueprints/onboard?name=shop'))
    check('nothing waiting when the submission is the approved one, with no record, or when the record is unreadable', (cur['waiting']['show'], run(record=None, recordError=[{'code': 404}], rollout={})['waiting']['show'], run(record=None, recordError=[{'code': 403}], rollout={})['waiting']['show']), (False, False, False))
    info = docs[('Descriptions', 'descriptions-blueprint-detail-info')]
    rowsw = jq(expr(info, 'items'), pend)
    check('the Versions card carries the waiting line, with its link', [(r['label'], r['valueParams'], r['href']) for r in rowsw if r['label'] == 'Waiting for approval'], [('Waiting for approval', {'version': '1.4.0'}, '/blueprints/onboard?name=shop')])
    check('and not when nothing waits', [r for r in jq(expr(info, 'items'), cur) if r['label'] == 'Waiting for approval'], [])
    check('the approval row names who and when', row(pend, 'evidence-second')['detailParams']['by'], 'bob')
    other = run(entry={**ENTRY, 'digest': 'sha256:zzz'}, record={**REC, 'data': {**REC['data'], 'chart.digest': 'sha256:bbb'}})
    check('an entry that is not the approved one is read against chart.digest as before: not approved', other['evidence']['level'], 'community')
    old = run(entry=ENT, record={'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-record-shop'}, 'data': {k: v for k, v in REC['data'].items() if k != 'approved.digest'}})
    check('a record from before the rule (no approved.digest): not approved here', old['evidence']['level'], 'community')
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
    G = {'evidence': {'groups': {'krateo': {'rows': [1]}, 'approved': {'rows': [1]}}}}
    ids = lambda d: [i['resourceRefId'].replace('blueprint-detail-evidence-', '') for i in jq(expr(evc, 'items'), d)]
    check('evidence card: grouped (heads and criteria), the contract apart, the rule, Open onboarding only while offered',
          (ids(dict(G, onboard={'show': True})), ids(dict(G, onboard={'show': False}))),
          (['paragraph-head-krateo', 'listy-krateo', 'paragraph-head-approved', 'listy-approved', 'paragraph-contract-head', 'listy-contract', 'paragraph-rule', 'blueprint-detail-onboard'],
           ['paragraph-head-krateo', 'listy-krateo', 'paragraph-head-approved', 'listy-approved', 'paragraph-contract-head', 'listy-contract', 'paragraph-rule']))
    check('evidence card: not certified draws the head alone; records unreadable draw no Approved group',
          ids({'evidence': {'groups': {'krateo': {'rows': []}, 'approved': None}}}), ['paragraph-head-krateo', 'paragraph-contract-head', 'listy-contract', 'paragraph-rule'])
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
    def with_versions(served, held=(), pending=()):
        d = cd(HEALTHY)
        d['status']['servedVersionsHeld'] = [{'version': v, 'reason': 'instances=3'} for v in held]
        d['status']['servedVersionsPendingPrune'] = [{'version': v, 'eligibleSince': '2026-12-01T00:00:00Z'} for v in pending]
        # the group serves every kind's versions; only the lists that carry THIS kind's plural count
        others = [{'groupVersion': 'composition.krateo.io/v9-9-9', 'resources': [{'name': 'otherthings'}]}]
        return jq(ra, {'name': 'shop', 'namespace': 'krateo-system', 'compdef': d, 'servedRes': [{'groupVersion': f'composition.krateo.io/{v}', 'resources': [{'name': 'shops'}]} for v in served] + others,
                       'catalog': {'entries': {}}, 'comps': {'items': []}})
    sv = with_versions(['v1-3-0', 'v1-2-1', 'v1-1-0'], held=['v1-2-1', '*'], pending=['v1-1-0'])['servedVersions']
    check('served versions from API discovery: current (the definition\u0027s), the others, held, pending', (sv['current'], sv['others'], sv['held'], sv['pending']), ('v1-3-0', 'v1-1-0, v1-2-1', 'v1-2-1', 'v1-1-0'))
    check('a version another kind serves is not this kind\u0027s; nothing read: only the current version', (with_versions([])['servedVersions']['others'], with_versions(['v1-3-0'])['servedVersions']['others']), ('', ''))
    dstep0 = None
    dstep = next(s for s in docs[('RESTAction', 'blueprint-detail')]['spec']['api'] if s['name'] == 'discovery')
    check('discovery is one group path, read as the caller, only for a plain group', (dstep['path'], 'endpointRef' in dstep, jq(dstep['dependsOn']['iterator'], {'compdef': cd(HEALTHY)}), jq(dstep['dependsOn']['iterator'], {'compdef': {'status': {'apiVersion': '../x/v1'}}})),
          ('${ "/apis/" + .group }', False, [{'group': 'composition.krateo.io'}], []))
    rstep = next(s for s in docs[('RESTAction', 'blueprint-detail')]['spec']['api'] if s['name'] == 'servedRes')
    check('each served version of the group is asked for its resource list, as the caller; a path-shaped version is never read', (rstep['path'], 'endpointRef' in rstep,
          [x['gv'] for x in jq(rstep['dependsOn']['iterator'], {'discovery': {'versions': [{'groupVersion': 'composition.krateo.io/v1-0-0'}, {'groupVersion': '../x/v1'}, {'groupVersion': 'composition.krateo.io/v2-0-0'}]}})]),
          ('${ "/apis/" + .gv }', False, ['composition.krateo.io/v1-0-0', 'composition.krateo.io/v2-0-0']))
    infod = docs[('Descriptions', 'descriptions-blueprint-detail-info')]
    labels = [r['label'] for r in jq(expr(infod, 'items'), dict(with_versions(['v1-3-0', 'v1-2-1'], held=['v1-2-1'], pending=['v1-1-0']), chart='shop'))]
    check('the Versions card shows the version rows', [l for l in labels if l in ('Served versions', 'Kept while in use', 'Waiting to be removed')], ['Served versions', 'Kept while in use', 'Waiting to be removed'])
    vrows = {r['label']: r for r in jq(expr(infod, 'items'), dict(with_versions(['v1-3-0', 'v1-2-1']), chart='shop', currentVersion='1.3.0', latestVersion='1.4.0', latestLabel='1.4.0', digest='sha256:7d1c0000000000000000e41a', upgrades={'line': 'Manual'}))}
    check('Versions: installed, abbreviated digest, latest in the registry, the served line and the policy', ([r for r in vrows], vrows['Digest']['value'], vrows['Served versions']['valueParams'], vrows['Upgrade policy']['value']),
          (['Installed', 'Digest', 'Latest in registry', 'Served versions', 'Upgrade policy'], 'sha256:7d1c\u2026e41a', {'stored': 'v1-3-0', 'served': 'v1-2-1'}, 'Manual'))
    only = {r['label']: r for r in jq(expr(infod, 'items'), dict(with_versions(['v1-3-0']), chart='shop', currentVersion='1.3.0'))}
    check('Versions: a version served alone is stored and served', (only['Served versions']['valueKey'], only['Served versions']['valueParams']), ('app.blueprints.detail.versions-served-only', {'stored': 'v1-3-0'}))
    infc = docs[('Card', 'card-blueprint-detail-info')]
    check('Versions card: nothing newer says there is no update action; a newer one the actions; a failed definition neither', ([i['resourceRefId'] for i in jq(expr(infc, 'items'), {'currentVersion': '1.3.0', 'latestVersion': '1.3.0'})], [i['resourceRefId'] for i in jq(expr(infc, 'items'), {'currentVersion': '1.3.0', 'latestVersion': '1.4.0', 'updateAvailable': True})],
          [i['resourceRefId'] for i in jq(expr(infc, 'items'), {'currentVersion': '1.3.0', 'latestVersion': '1.3.0', 'definitionAlert': {'title': 'x'}})]),
          (['descriptions-blueprint-detail-info', 'blueprint-detail-update-none'], ['descriptions-blueprint-detail-info', 'blueprint-detail-update-actions', 'blueprint-detail-update-note'], ['descriptions-blueprint-detail-info']))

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
    check('certified: its group leads, with the one criterion the catalog entry proves (the install test; no support window, no test-report row)', ([r['titleKey'].rsplit('.', 1)[1] for r in kc['evidence']['groups']['krateo']['rows']], kc['evidence']['groups']['krateo']['head']['titleKey'], kc['evidence']['level']), (['evidence-install-test'], 'app.blueprints.detail.evidence-head-krateo', 'certified'))
    check('no certified claim: no Krateo row (not certified is not drawn as a failed criterion)', [r['titleKey'] for r in run()['evidence']['rows'] if 'krateo' in r['titleKey'] or 'support' in r['titleKey']], [])
    check('a support-until annotation draws nothing', [r['titleKey'] for r in kc['evidence']['rows'] if 'support' in r['titleKey']], [])
    check('the level is said once: no flat "Certification" row, the group heads say it', [r['titleKey'] for r in kc['evidence']['rows'] if r['titleKey'].endswith('evidence-level') or r['titleKey'].endswith('evidence-krateo')], [])
    check('certified: "false" or another value is not certified', run(entry=dict(ENTRY, certified='false'))['evidence']['level'], 'approved')
    nr = run(entry=cert_entry, record=None, recordError=[{'code': 403}], rollout={})['evidence']
    check('records unreadable but certified: the catalog\u0027s claim still shows, without guessed criteria', (nr['show'], [r['titleKey'].rsplit('.', 1)[1] for r in nr['rows']]), (True, ['evidence-install-test', 'evidence-contract']))

    # --- the sandbox criterion for a reader who cannot read the rollout ConfigMap: visible to platform admins, never a failure ---
    hid = run(rollout={}, rolloutError=[{'code': 403, 'message': 'forbidden'}])['evidence']
    sb = next(r for r in hid['rows'] if r['titleKey'].endswith('evidence-sandbox'))
    check('rollout not readable: the sandbox row says admins only', (sb['label'], sb['detailKey'], sb['color']), ('Admins only', 'app.blueprints.detail.evidence-sandbox-admins', 'gray'))
    check('and the level is not claimed as Community', hid['groups']['approved']['head']['titleKey'], 'app.blueprints.detail.evidence-level-hidden')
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
    check('contract not recorded: "Does not follow the contract", neutral', (row(ev, 'evidence-contract')['label'], row(run(rollout={}), 'evidence-contract')['label'], row(run(rollout={}), 'evidence-contract')['labelKey']),
          ('Follows contract v2', 'Does not follow the contract', 'app.blueprints.detail.evidence-contract-not-followed'))

    # --- the one update action (item 11) ---
    info = docs[('Card', 'card-blueprint-detail-info')]
    mount = lambda out: [i['resourceRefId'] for i in jq(expr(info, 'items'), out)]
    check('update actions: only with a newer version and update access', (mount({'updateAvailable': True, 'may': {'update': True}}), mount({'updateAvailable': True}), mount({'updateAvailable': True, 'may': {'update': False}}), mount({'updateAvailable': False, 'may': {'update': True}})),
          (['descriptions-blueprint-detail-info', 'blueprint-detail-update-actions', 'blueprint-detail-update-note'], ['descriptions-blueprint-detail-info', 'blueprint-detail-update-actions', 'blueprint-detail-update-note'], ['descriptions-blueprint-detail-info'], ['descriptions-blueprint-detail-info']))
    upd = docs[('Button', 'blueprint-detail-update-latest')]
    check('Update patches spec.chart.version to the latest, labelled with it', (jq(expr(upd, 'actions.rest[0].payload'), {'latestVersion': '1.4.0'}), upd['spec']['widgetData']['label'], jq(expr(upd, 'labelParams'), {'latestVersion': '1.4.0'})),
          ({'spec': {'chart': {'version': '1.4.0'}}}, 'Update to the latest version', {'version': '1.4.0'}))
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
    check('left column: inputs, what it creates, running compositions, About, then the Versions card (which, with the update flow, balances the evidence card on the right)', left, ['card-blueprint-detail-inputs', 'card-blueprint-detail-compositions', 'card-blueprint-detail-about', 'card-blueprint-detail-info'])
    right_items = lambda o: [i['resourceRefId'] for i in jq(expr(right, 'items'), o)]
    check('right column, healthy: evidence, conditions', right_items(out),
          ['card-blueprint-detail-evidence', 'card-blueprint-detail-conditions'])
    sick = run(compdef=cd(HEALTHY + [c('ChartImagesRecorded', 'False', 'TooManyImages', 'x')]))
    check('right column, a condition needs attention: conditions first', right_items(sick),
          ['card-blueprint-detail-conditions', 'card-blueprint-detail-evidence'])
    check('left column, refused caller: About still stands just above the Versions card', [i['resourceRefId'] for i in jq(expr(docs[('Flex', 'blueprint-detail-col-left')], 'items'), denied)][-2:], ['card-blueprint-detail-about', 'card-blueprint-detail-info'])

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
