#!/usr/bin/env python3
"""An approval's digest and a catalog entry's digest are one digest in two spellings, and "Approved here" must not depend on the spelling.

The Helm index carries an archive digest as bare hex; the onboarding flow writes sha256:<hex> into the record (chart.archiveDigest, validated.digest,
approved.digest, and the sandbox test's tested-digest). Compared as text, a blueprint approved through the portal never read Approved here. Checked:
  - approvedHere (the four _approved.tpl): bare/bare, bare/sha256:, sha256:/bare and upper case are the same digest; another digest, an empty one, a short hex and a
    name that is no digest are equal only as written, an empty one never; with no approved.by it is never approved;
  - blueprintEvidenceOf (the three _blueprint-evidence.tpl): the same spellings, each criterion by itself, and a rejection;
  - the rendered Marketplace entry page with the spellings a real platform has.
Usage: test-approved-digest.py [root]. Exit code = failed checks."""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1)
import _jqprog
import importlib.util, json, os, re, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1] if __name__ == '__main__' and len(sys.argv) > 1 else os.path.join(HERE, '..')
HELM = os.path.join(ROOT, 'helm')
_s = importlib.util.spec_from_file_location('ler', os.path.join(HERE, 'lint-extras-read.py'))
L = importlib.util.module_from_spec(_s); _s.loader.exec_module(L)

HEX = '2cc393885dacd8c4217de71dcb33b73f0a2bc7ca05d6c989af92e0cfc61327a7'
OTHER = '8f4652ac81954540520b6cd0d66d9a296f936f638027e8866ccd1f222cf2e362'
CASES = [  # record, entry, the same digest?
    (HEX, HEX, True), ('sha256:' + HEX, HEX, True), (HEX, 'sha256:' + HEX, True), ('sha256:' + HEX, 'sha256:' + HEX, True),
    ('sha256:' + HEX.upper(), HEX, True), (HEX, 'SHA256:' + HEX.upper(), True),
    ('sha256:' + HEX, OTHER, False), ('sha256:' + HEX, 'sha256:' + OTHER, False),
    ('', '', False), ('', HEX, False), ('sha256:' + HEX, '', False), ('sha256:' + HEX, None, False), (None, None, False), ('sha256:', 'sha256:' + HEX, False),
    ('sha256:' + HEX[:12], HEX[:12], False), ('sha256:' + HEX[:12], HEX, False), ('sha256:' + HEX + 'a', HEX + 'a', False),
    (HEX[:12], HEX[:12], True), (HEX[:12].upper(), HEX[:12], False), ('sha512:' + HEX, HEX, False), ('-', HEX, False)]
fails = []


def expect(what, got, want):
    if got != want:
        fails.append('%s: got %r, want %r' % (what, got, want))


def jq(prog, data):
    with tempfile.NamedTemporaryFile('w', suffix='.json') as f:
        json.dump(data, f); f.flush()
        p = subprocess.run(_jqprog.argv('jq', prog) + [f.name], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:400])
    return json.loads(p.stdout)


def define(chart, file, name):
    text = open(os.path.join(HELM, chart, 'templates', file), encoding='utf-8').read()
    m = re.search(r'\{\{-? define "%s" -?\}\}(.*?)\{\{-? end -?\}\}' % re.escape(name), text, re.S)
    return re.sub(r'\{\{/\*.*?\*/\}\}', '', m.group(1), flags=re.S)


def record(digest, by='admin'):
    return {'chart.version': '0.1.1', 'chart.archiveDigest': digest, 'chart.by': 'ada', 'validated.version': '0.1.1', 'validated.digest': digest, 'validated.by': 'ada',
            'validated.at': '2026-12-29T09:39:46Z', 'approved.version': '0.1.1', 'approved.digest': digest, 'approved.by': by, 'approved.at': '2026-12-29T09:49:38Z'}


def main():
    for chart in ('marketplace-page', 'blueprints-page', 'compositions-page', 'portal'):
        body = define(chart, '_approved.tpl', 'portal.marketplaceApprovedDefs')
        got = jq(body + ' [ .[] | approvedHere([ { name: "blueprint-record-web-app", data: .data } ]; {}; "web-app"; .entry) ]',
                 [{'data': record(r), 'entry': e} for r, e, _ in CASES] + [{'data': record(HEX, by=''), 'entry': HEX}])
        for (r, e, want), g in zip(CASES, got):
            expect('%s approvedHere: record %r, entry %r' % (chart, r, e), g, want)
        expect('%s approvedHere: no approver' % chart, got[-1], False)

    errcause = 'def errCause: if . == null then "" else tostring end;'
    for chart in ('portal', 'marketplace-page', 'blueprints-page'):
        body = errcause + define(chart, '_blueprint-evidence.tpl', 'portal.blueprintEvidenceDefs')
        prog = body + ' [ .[] | . as $c | $c.data | blueprintEvidenceOf("web-app"; { digest: $c.entry }; ($c.entry // "" | if . == "" then "-" else . end)) | { here: .approvedHere, colors: [ .groups.approved.rows[].color ] } ]'
        def case(r, e, tested=None):
            return {'entry': e, 'data': {'record': {'kind': 'ConfigMap', 'data': record(r)}, 'rollout': {'web-app.last-test': 'Passed;run1;2026-12-29T09:39:46Z', 'web-app.tested-digest': r if tested is None else tested}}}
        got = jq(prog, [case(r, e) for r, e, _ in CASES])
        for (r, e, want), g in zip(CASES, got):
            expect('%s evidence: record %r, entry %r' % (chart, r, e), g['here'], want)
        # Validated and tested, not approved: each step counts by itself, in either spelling; a test at another digest does not.
        waiting = [case('sha256:' + HEX, HEX), case('sha256:' + HEX, HEX, tested='sha256:' + OTHER)]
        for w in waiting:
            for k in ('approved.by', 'approved.digest', 'approved.at', 'approved.version'):
                w['data']['record']['data'].pop(k)
        got = jq(prog, waiting)
        expect('%s evidence: validated and tested, not approved' % chart, (got[0]['here'], got[0]['colors'][:2]), (False, ['green', 'green']))
        expect('%s evidence: tested at another digest' % chart, (got[1]['here'], got[1]['colors'][0], got[1]['colors'][1] == 'green'), (False, 'green', False))
        rej = case('sha256:' + OTHER, HEX)
        rej['data']['record']['data'].update({'rejected.by': 'bob', 'rejected.at': '2026-12-29T10:00:00Z', 'rejected.version': '0.1.1', 'rejected.digest': 'sha256:' + HEX, 'rejected.reason': 'no'})
        keys = jq(body + ' .data | blueprintEvidenceOf("web-app"; { digest: "%s" }; "%s") | [ .groups.approved.rows[].detailKey ]' % (HEX, HEX), rej)
        expect('%s evidence: a rejection of this digest is said' % chart, any((k or '').startswith('app.blueprints.detail.evidence-second-rejected') for k in keys), True)

    docs, err = L.render(os.path.join(HELM, 'marketplace-page'))
    if docs is None:
        print('FAIL helm template: %s' % err); return 1
    det = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'marketplace-detail'][0]['spec']['filter']
    ent = {'name': 'web-app', 'version': '0.1.1', 'description': 'd', 'urls': ['https://ex/web-app-0.1.1.tgz'], 'annotations': {'krateo.io/kind': 'outcome'}, 'digest': HEX}
    def detail(digest):
        return jq(det, {'name': 'web-app', 'catalog': {'entries': {'web-app': [ent]}}, 'operators': {'entries': {}}, 'compdefs': {'items': []},
                        'rollout': {'web-app.last-test': 'Passed;x', 'web-app.tested-digest': digest}, 'records': [{'name': 'blueprint-record-web-app', 'data': record(digest)}]})
    colors = lambda o: [r['color'] for r in o['evidence']['groups']['approved']['rows']]
    expect('the entry page, as a real platform writes both', colors(detail('sha256:' + HEX)), ['green'] * 3)
    expect('CONTROL the entry page, approved at another digest', 'green' in colors(detail('sha256:' + OTHER)), False)

    print('\n'.join('FAIL ' + f for f in fails) or 'test-approved-digest: ok (%d spellings, seven copies, the entry page)' % len(CASES))
    return len(fails)


if __name__ == '__main__':
    sys.exit(min(main(), 125))
