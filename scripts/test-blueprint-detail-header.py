#!/usr/bin/env python3
"""The blueprint page's header: what the blueprint is, the level it holds, and the actions (canvas "Detail pages", BlueprintDetail).

  subtitle   the first sentence of the catalog entry's description, then "CompositionDefinition in <namespace>"; without a
             description just the second part (catalog keys beside the literals).
  pills      the state first, then the ONE level the blueprint holds: Krateo certified (catalog entry certified), else
             Approved here (3 of 3 onboarding criteria), else Community. Not drawn when the level cannot be told (records refused).
  actions    Update to <latest> beside Create when the catalog lists a newer version and the caller may patch; never on a
             failed definition.
BLUEPRINTS_CHART=<dir> without the change is the failing control. Uses `helm` and `jq`. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('verdict', os.path.join(HERE, 'test-blueprint-detail-verdict.py'))
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)


def main():
    docs = v.render(v.CHART)
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    ra = docs[('RESTAction', 'blueprint-detail')]['spec']['filter']
    c = v.c
    healthy = v.HEALTHY

    def run(conds=healthy, entry=None, record=None, rollout=None, versions=('1.3.0',), **extra):
        entries = [dict({'version': x, 'urls': ['https://ex.example/charts/shop-%s.tgz' % x]}, **(entry or {})) if x == '1.3.0' else {'version': x, 'urls': ['https://ex.example/charts/shop-%s.tgz' % x]} for x in versions]
        data = {'name': 'shop', 'namespace': 'krateo-system', 'compdef': v.cd(conds), 'operators': {'entries': {}}, 'catalog': {'entries': {'shop': entries}}, 'comps': {'items': []},
                'rollout': rollout or {}}
        if record is not None:
            data['record'] = record
        data.update(extra)
        return v.jq(ra, data)

    header = docs[('PageHeader', 'blueprint-detail-page-header')]

    def wd(out, path):
        e = next(t['expression'] for t in header['spec']['widgetDataTemplate'] if t['forPath'] == path).strip()
        return v.jq(e[2:-1], out)

    # subtitle
    out = run(entry={'description': 'Managed Postgres on Google Cloud. With a database, a user and backups.'})
    check('subtitle: the first sentence, then the kind in the namespace', (wd(out, 'subtitleKey'), wd(out, 'subtitleParams')),
          ('app.blueprints.detail.subtitle', {'description': 'Managed Postgres on Google Cloud', 'namespace': 'krateo-system'}))
    plain = run()
    check('subtitle: no description, the second part alone', (wd(plain, 'subtitleParams'), wd(plain, 'subtitleKey')), ({'description': '', 'namespace': 'krateo-system'}, 'app.blueprints.detail.subtitle-plain'))

    # pills
    def pills(o):
        return [(t['label'], t['color'], t.get('labelKey')) for t in wd(o, 'tags')]
    check('community: the state, then Community', pills(plain), [('Ready', 'green', 'app.blueprints.ready.label'), ('Community', 'gray', 'app.blueprints.detail.evidence-level-community')])
    cert = run(entry={'certified': 'true'})
    check('certified in the catalog: Krateo certified', pills(cert)[1], ('Krateo certified', 'violet', 'app.blueprints.detail.evidence-krateo'))
    rec = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-record-shop'}, 'data': {'chart.digest': 'sha256:a', 'chart.by': 'ann', 'validated.digest': 'sha256:a', 'validated.by': 'ann', 'validated.at': '2026-12-05T10:00:00Z', 'approved.by': 'bob', 'approved.digest': 'sha256:a'}}
    ro = {'shop.last-test': 'Passed;2026-12-05', 'shop.tested-digest': 'sha256:a'}
    appr = run(record=rec, rollout=ro)
    check('three criteria met: Approved here', pills(appr)[1], ('Approved here', 'green', 'app.blueprints.detail.evidence-level-approved'))
    hidden = run(record=rec, recordError=None, rolloutError=[{'code': 403}])
    check('rollout refused to the caller: no level is claimed', len(pills(hidden)), 1)
    unread = run(recordError=[{'code': 500, 'message': 'boom'}])
    check('record unreadable: no level is claimed', len(pills(unread)), 1)

    # the pill and the verdict say the same thing, for every (Ready, ControllerActive) pair core-provider really writes
    # (controlleravailability.go, scaletozero.go, cdcannouncement.go): never a green Ready over a "Not ready" page.
    tone = {'green': 'success', 'orange': 'warning', 'red': 'danger'}
    pairs = [('Available', ('True', 'Available'), ('True', 'Running')), ('rolling out', ('False', 'Creating'), ('True', 'Running')),
             ('lost, transient', ('False', 'Unavailable'), ('True', 'Running')), ('lost, lasting', ('False', 'ControllerNotRunning'), ('True', 'Running')),
             ('rollout gave up', ('False', 'ControllerRolloutFailed'), ('True', 'Running')), ('scaled to zero', ('True', 'ScaledToZero'), ('False', 'ScaledToZero')),
             ('zero, not opted in', ('False', 'ScaledToZeroUndeclared'), ('False', 'Unavailable')), ('held', ('False', 'ChartDigestNotEnforceable'), ('False', 'ChartDigestNotEnforceable'))]
    seen = []
    for name, (rs, rr), (cs, cr) in pairs:
        o = run([c('Ready', rs, rr), c('ControllerActive', cs, cr), c('Synced', 'True', 'ReconcileSuccess')])
        seen.append((name, tone[wd(o, 'tags')[0]['color']], o['verdict']['type']))
    check('pill and verdict agree for every state core-provider writes', [(n, p) for n, p, _ in seen], [(n, vt) for n, _, vt in seen])

    # actions
    flex = docs[('Flex', 'blueprint-detail-actions')]
    items = next(t['expression'] for t in flex['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip()[2:-1]

    def mounted(o):
        return [i['resourceRefId'] for i in v.jq(items, o)]
    upd = run(versions=('1.3.0', '1.4.0'), mayPatch=[{'allowed': True}])
    check('newer version: Update sits beside Create', mounted(upd), ['blueprint-detail-ask-agentiko', 'blueprint-detail-update-header', 'blueprint-detail-create', 'blueprint-detail-more'])
    check('no newer version: no Update', 'blueprint-detail-update-header' in mounted(plain), False)
    denied = run(versions=('1.3.0', '1.4.0'), mayPatch=[{'allowed': False}])
    check('a caller who may not patch still sees Update (greyed out by the button itself)', 'blueprint-detail-update-header' in mounted(denied), True)
    noanswer = [run(versions=('1.3.0', '1.4.0'), mayPatch=v) for v in ([], None)]
    check('no answer (empty iterator, failed stage) keeps Update: no answer changes nothing', ['blueprint-detail-update-header' in mounted(o) for o in noanswer], [True] * 2)
    failed = run([c('Ready', 'False', 'ChartUnreadable'), c('Synced', 'True', 'ReconcileSuccess')], versions=('1.3.0', '1.4.0'))
    check('a failed definition: no Update', 'blueprint-detail-update-header' in mounted(failed), False)

    check('Update: filled in the Versions card, default in the header (Create is the header\'s filled one)', (docs[('Button', 'blueprint-detail-update-latest')]['spec']['widgetData']['type'], docs[('Button', 'blueprint-detail-update-header')]['spec']['widgetData']['type']), ('primary', 'default'))
    a, b = docs[('Button', 'blueprint-detail-update-latest')]['spec'], docs[('Button', 'blueprint-detail-update-header')]['spec']
    check('the two Update buttons do the same thing', ([t['expression'] for t in a['widgetDataTemplate']], a['widgetData']['actions'], a['resourcesRefsTemplate']), ([t['expression'] for t in b['widgetDataTemplate']], b['widgetData']['actions'], b['resourcesRefsTemplate']))

    ph = docs[('PageHeader', 'blueprint-detail-page-header')]['spec']['widgetData']
    check('header: the state pill on a line under the title, the level badge on a row under the subtitle', [t['placement'] for t in wd(cert, 'tags')], ['belowTitle', 'belowSubtitle'])
    check('header: no widget-level tagsPlacement (each tag says where)', 'tagsPlacement' in ph, False)
    fw = docs[('Listy', 'blueprint-detail-facts')]['spec']['widgetData']['itemTemplate']
    check('status facts: eyebrow labels, dividers, compact, borderless', (fw.get('tileTitleVariant'), fw.get('tileDividers'), fw.get('tileSize'), fw.get('tileVariant')), ('eyebrow', True, 'compact', 'borderless'))
    tb = docs[('Table', 'blueprint-detail-inputs')]['spec']['widgetData']['columns']
    check('inputs: no column sorts', [c.get('sortable') for c in tb], [False] * len(tb))
    check('conditions: the fold opens from a link-styled header', docs[('Collapse', 'blueprint-detail-conditions-rest')]['spec']['widgetData'].get('headerVariant'), 'link')
    for g in ('krateo', 'approved'):
        it = docs[('Listy', f'blueprint-detail-evidence-{g}')]['spec']['widgetData']['itemTemplate']
        check(f'evidence {g}: "Name \u00b7 Met" on one line, the value found under it', (it.get('subPrimaryText'), it.get('subPrimaryPlacement'), it.get('subSecondaryText'), it.get('subSecondaryPlacement')), ('{label}', 'inline', '{detail}', 'left'))

    # a blueprint that is not there (walk, 28 Dec: a record with no definition read "no longer exists" under a Create button, a state and a level)
    gone = run(compdef={}, mayGet=[{'allowed': True}], compdefError=[{'code': 404}], record=rec, rollout=ro, versions=('1.3.0', '1.4.0'), mayPatch=[{'allowed': True}])
    refused = run(compdef={}, mayGet=[{'allowed': False}], record=rec, rollout=ro)
    unknown = run(compdef={}, record=rec, rollout=ro)
    here = run(record=rec, rollout=ro)
    check('presence: gone only on a definite 404 answered to a caller who may read; refused; otherwise not known; found is present',
          (gone.get('presence'), refused.get('presence'), unknown.get('presence'), here.get('presence')), ('gone', 'refused', 'notKnown', 'present'))
    check('not there: no state pill and no level badge, whatever the record says (gone, refused, not known)', [pills(o) for o in (gone, refused, unknown)], [[], [], []])
    check('there: the pills stay (control)', len(pills(here)), 2)
    check('not there: no Create and no menu, only Ask Agentiko', [mounted(o) for o in (gone, refused, unknown)], [['blueprint-detail-ask-agentiko']] * 3)
    check('there: Create and the menu stay (control)', mounted(here), ['blueprint-detail-ask-agentiko', 'blueprint-detail-create', 'blueprint-detail-more'])

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
