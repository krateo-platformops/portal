#!/usr/bin/env python3
"""/blueprints/onboard, step 4 (Approve): the DECLARED USAGE the record carries (`chart.usage`, `approved.usage`; acmp blueprint-rollout >= 0.2.98, rules 22 to 25).

WHAT IT PINS
  - The Approve payload carries `approved.usage` equal to the record's chart.usage, byte for byte (the string the card shows), and omits the key when the record has none.
  - The Usage row of the Approve card: one meter per line as `name · unit · kind`, the first 5, then "and N more" (a fold that opens in place), "None declared" when there is none; shown
    whatever the metering. The Metering row says "Host: Krateo meters its containers" or "Blueprint reports its own usage"; a host-metered blueprint with usage gets the reference line.
  - The difference box (Added / Removed / Changed against the approved version, by name; a rename is Removed plus Added), with the note under each Added line, folded beyond 5 lines, on
    the Approve card and in the waiting view, never on a first submission. A changed usage is not "approved".
  - Everything is plain text: a meter's text is carried through unchanged and never put in a markup template.
  - The blueprint-rollout floor is 0.2.98.
  - Mutation checks (--mutations is on by default, --no-mutations skips them): an unsorted usage row, a wrong key order and a missing approved.usage each make this test fail.
NOT HERE (waits on the render service returning the chart's default values and Chart.yaml annotations): Register writing chart.usage, its four refusals and the legacy / both-keys
cases. The difference box is reachable only once a record's chart.* changes after an approval (the resubmit flow, "FUTURE FLOW" in form.blueprint-register-form.yaml).
WHAT THIS CANNOT TEST: how the frontend draws the widgets (rows with an empty label, the Collapse panel), snowplow's injection of the groups, and acmp's guard.
Usage: test-blueprint-usage.py [--no-mutations]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--no-mutations',))
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join('helm', 'blueprint-onboarding-page')

# The approve test's own helpers (render, jq, rec, state, tpl) are the page's: one definition, loaded from the file next to this one.
spec = importlib.util.spec_from_file_location('approve_t', os.path.join(HERE, 'test-blueprint-approve.py'))
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def m(name, unit='GiB', kind='gauge'):
    return {'name': name, 'unit': unit, 'kind': kind}


def canon(meters):
    """The record guard's canonical string: compact, keys name, unit, kind."""
    return json.dumps(meters, separators=(',', ':'))


def ok_approval(version='1.4.1', digest=A.D1, usage=None, metering='host'):
    d = {'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z', 'approved.version': version, 'approved.digest': digest, 'approved.metering': metering}
    if usage is not None:
        d['approved.usage'] = usage
    return d


def st(usage=None, metering=None, approved=None, **kw):
    extra = {'chart.usage': usage} if usage is not None else None
    return A.state(record=A.rec(metering=metering, extra=extra, approved=approved), **kw)


def lines(w, s):
    return [(i['label'], i['value']) for i in A.tpl(w, s, 'items')]


def main():
    D = A.DOCS
    facts, card = D[('Descriptions', 'blueprint-approve-facts')], D[('Card', 'blueprint-onboard-approve')]
    more, diff, dmore = D[('Collapse', 'blueprint-approve-usage-more')], D[('Descriptions', 'blueprint-usage-diff')], D[('Collapse', 'blueprint-usage-diff-more')]
    form, wait = D[('Form', 'blueprint-approve-form')], D[('Alert', 'blueprint-approve-waiting')]
    ids = lambda s: [i['resourceRefId'] for i in A.tpl(card, s, 'items')]  # noqa: E731

    # --- the Approve payload
    three = [m('cache.hit.ratio', 'percent'), m('storage.used', 'GiB', 'capacity'), m('vcpu.used', 'cores')]
    U = canon(three)
    check('the canonical string the tests use: compact, keys in order name, unit, kind',
          U, '[{"name":"cache.hit.ratio","unit":"percent","kind":"gauge"},{"name":"storage.used","unit":"GiB","kind":"capacity"},{"name":"vcpu.used","unit":"cores","kind":"gauge"}]')
    base = A.tpl(form, st(usage=U), 'actions.rest[0].payload')
    check('payload with usage: approved.usage is the record\'s chart.usage, the exact string', base['data'].get('approved.usage'), U)
    check('payload with usage: the other five keys are still there', sorted(k for k in base['data'] if k != 'approved.usage'),
          ['approved.by', 'approved.digest', 'approved.metering', 'approved.version'])
    check('payload without usage: no approved.usage key at all (not an empty string)', 'approved.usage' in A.tpl(form, st(), 'actions.rest[0].payload')['data'], False)
    check('payload with an empty chart.usage counts as none: omitted', 'approved.usage' in A.tpl(form, st(usage=''), 'actions.rest[0].payload')['data'], False)
    odd = '[{"name": "a.b", "unit": "{x}", "kind": "gauge"}]'
    check('the string is carried byte for byte, whatever it holds (spaces and all: never re-serialised)', A.tpl(form, st(usage=odd), 'actions.rest[0].payload')['data'].get('approved.usage'), odd)

    # --- the rows of the card: metering and usage
    meter = lambda s: dict(lines(facts, s)[:3])['Metering']  # noqa: E731
    check('metering row: host (annotation absent)', meter(st()), 'Host: Krateo meters its containers')
    check('metering row: host (explicit)', meter(st(metering='host')), 'Host: Krateo meters its containers')
    check('metering row: adapter', meter(st(metering='adapter')), 'Blueprint reports its own usage')
    check('no usage, host: the row says None declared, and there is no reference line', lines(facts, st())[3:], [('Usage', 'None declared')])
    check('no usage, adapter: the same', lines(facts, st(metering='adapter'))[3:], [('Usage', 'None declared')])
    ref = "Shown for reference: this blueprint is billed by Krateo's container meters, not by these meters."
    check('usage, adapter: one meter per line, name · unit · kind; no reference line', lines(facts, st(usage=U, metering='adapter'))[3:],
          [('Usage', 'cache.hit.ratio · percent · gauge'), ('', 'storage.used · GiB · capacity'), ('', 'vcpu.used · cores · gauge')])
    check('usage, host: the same rows, then the reference line under them', lines(facts, st(usage=U))[3:],
          [('Usage', 'cache.hit.ratio · percent · gauge'), ('', 'storage.used · GiB · capacity'), ('', 'vcpu.used · cores · gauge'), ('', ref)])
    check('the Usage row shows whatever the metering value', [r[0] for r in lines(facts, st(usage=U, metering='adapter'))].count('Usage'), 1)
    check('the card order: facts, facts-rest, checks, the form (no usage: nothing extra)', ids(st()), ['blueprint-approve-facts', 'blueprint-approve-facts-rest', 'blueprint-approve-checks', 'blueprint-approve-form', 'blueprint-approve-again'])

    # --- the fold: 5, then "and N more"
    many = sorted([m(f'meter.n{i:02d}', 'GiB' if i % 2 else 'requests', 'capacity' if i % 3 == 0 else 'counter') for i in range(14)], key=lambda x: x['name'])
    s14 = st(usage=canon(many))
    shown = lines(facts, s14)[3:-1]
    check('14 meters: the first 5 are shown, in stored order', [v for _, v in shown], [f"{x['name']} · {x['unit']} · {x['kind']}" for x in many[:5]])
    check('14 meters: only the first line is labelled Usage', [l for l, _ in shown], ['Usage', '', '', '', ''])
    panel = A.tpl(more, s14, 'items')
    check('14 meters: one panel, "and 9 more", holding the other nine, in order', (len(panel), panel[0]['label'], [r['line'] for r in panel[0]['dataSource']]),
          (1, 'and 9 more', [f"{x['name']} · {x['unit']} · {x['kind']}" for x in many[5:]]))
    check('14 meters: the fold is on the card, right after the facts', ids(s14)[:3], ['blueprint-approve-facts', 'blueprint-approve-usage-more', 'blueprint-approve-facts-rest'])
    check('exactly 5 meters: no fold', (A.tpl(more, st(usage=canon(many[:5])), 'items'), 'blueprint-approve-usage-more' in ids(st(usage=canon(many[:5])))), ([], False))
    check('6 meters: "and 1 more"', A.tpl(more, st(usage=canon(many[:6])), 'items')[0]['label'], 'and 1 more')
    check('no usage: no fold', A.tpl(more, st(), 'items'), [])
    ds = more['spec']['widgetData']
    check('the fold is a Collapse panel (opens in place), with no scroll box or height cap', ('cap' in json.dumps(ds), 'scroll' in json.dumps(ds).lower(), 'maxHeight' in json.dumps(ds)), (False, False, False))
    check('the card can mount the fold', ('blueprint-approve-usage-more' in [r['id'] for r in card['spec']['resourcesRefs']['items']], 'collapses' in card['spec']['widgetData']['allowedResources']), (True, True))

    # --- the difference box
    old = canon([m('queue.depth', 'messages'), m('storage.used', 'MiB', 'capacity'), m('vcpu.used', 'cores', 'counter'), m('z.same', 'x')])
    new = canon([m('gpu.hours', 'h', 'counter'), m('storage.used', 'GiB', 'capacity'), m('vcpu.used', 'cores', 'gauge'), m('z.same', 'x')])
    sd = st(usage=new, approved=ok_approval(usage=old))
    note = "New meter: it's billed only once the price list includes it."
    check('box: Added (with its note), Removed, Changed (unit), Changed (kind); the unchanged meter is not listed', lines(diff, sd),
          [('Added', 'gpu.hours · h · counter'), ('', note), ('Removed', 'queue.depth · messages · gauge'), ('Changed', 'storage.used: unit was MiB, now GiB'), ('Changed', 'vcpu.used: kind was counter, now gauge')])
    check('box title names the approved version', A.tpl(diff, sd, 'title'), 'Usage changed since the approved version 1.4.1')
    check('the box is on the approve card, after the rest of the facts and before the checks', ids(sd), ['blueprint-approve-facts', 'blueprint-approve-facts-rest', 'blueprint-usage-diff', 'blueprint-approve-checks', 'blueprint-approve-form', 'blueprint-approve-again'])
    check('both unit and kind changed on one meter: one Changed line naming both', [v for l, v in lines(diff, st(usage=canon([m('a.b', 'GiB', 'counter')]), approved=ok_approval(usage=canon([m('a.b', 'MiB', 'gauge')]))))],
          ['a.b: unit was MiB, now GiB; kind was gauge, now counter'])
    ren = st(usage=canon([m('new.name')]), approved=ok_approval(usage=canon([m('old.name')])))
    check('a rename is Removed plus Added, never Changed', lines(diff, ren), [('Added', 'new.name · GiB · gauge'), ('', note), ('Removed', 'old.name · GiB · gauge')])
    check('only Removed lines: no note', lines(diff, st(approved=ok_approval(usage=canon([m('old.name')])))), [('Removed', 'old.name · GiB · gauge')])
    check('the approved version had no usage and the new one declares some: all Added', [l for l, _ in lines(diff, st(usage=U, approved=ok_approval()))], ['Added', '', 'Added', '', 'Added', ''])
    check('usage unchanged since the approved version: no box', (A.state(record=A.rec(extra={'chart.usage': U}, approved=ok_approval(version='1.4.2', usage=U), ))['approval']['usageDiff'], 'blueprint-usage-diff' in ids(st(usage=U, approved=ok_approval(usage=U)))), (None, False))
    check('first submission (nothing approved): no box, even with usage', (st(usage=U)['approval']['usageDiff'], 'blueprint-usage-diff' in ids(st(usage=U))), (None, False))
    check('a changed usage is not "approved", though version and digest match (a change is a new submission)',
          A.state(record=A.rec(version='1.4.2', extra={'chart.usage': new}, approved=ok_approval(version='1.4.2', usage=old)))['approval']['approved'], False)
    check('the same usage on the same version and digest is approved', A.state(record=A.rec(version='1.4.2', extra={'chart.usage': new}, approved=ok_approval(version='1.4.2', usage=new)), username='lin', groups=())['approval']['approved'], True)
    # the waiting view
    sw = st(usage=new, approved=ok_approval(usage=old), groups=('devs',))
    check('waiting view: the line and the box', ids(sw), ['blueprint-approve-waiting', 'blueprint-usage-diff'])
    check('waiting view, first submission: only the line', ids(st(usage=U, groups=('devs',))), ['blueprint-approve-waiting'])
    check('the box is a widget the card can mount', ('blueprint-usage-diff' in [r['id'] for r in card['spec']['resourcesRefs']['items']], 'blueprint-usage-diff-more' in [r['id'] for r in card['spec']['resourcesRefs']['items']]), (True, True))
    # the fold of the box
    big_old = canon([m(f'old.m{i:02d}') for i in range(8)])
    sb = st(usage=U, approved=ok_approval(usage=big_old))
    flat = lines(diff, sb)
    check('11 differences: the first 5 differences (with the notes of the Added ones) are in the box', [l for l, _ in flat], ['Added', '', 'Added', '', 'Added', '', 'Removed', 'Removed'])
    dm = A.tpl(dmore, sb, 'items')
    check('  the other 6 are in one "and 6 more" panel', (len(dm), dm[0]['label'], [r['line'] for r in dm[0]['dataSource']]), (1, 'and 6 more', [f'Removed: old.m{i:02d} · GiB · gauge' for i in range(2, 8)]))
    check('  the fold is on the card after the box', ids(sb)[2:5], ['blueprint-usage-diff', 'blueprint-usage-diff-more', 'blueprint-approve-checks'])
    dm2 = A.tpl(dmore, sd, 'items')
    check('  a short box has no fold', (dm2, 'blueprint-usage-diff-more' in ids(sd)), ([], False))
    sa = st(usage=canon([m(f'a.m{i}') for i in range(7)]), approved=ok_approval())
    check('  an Added line folded away still carries its note', [r['note'] for r in A.tpl(dmore, sa, 'items')[0]['dataSource']], [note, note])

    # --- "approved and current" is a four-field match (record rules 8 to 10 and 25): version, digest, metering (absent = host) and usage (absent = absent)
    D1, D2 = A.D1, A.D2

    def cur(rec_extra=None, appr=None, version='1.4.2', digest=D1, metering=None):
        a = {'approved.by': 'x', 'approved.at': '2026-12-05T10:00:00Z', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'}
        a.update(appr or {})
        r = A.rec(version=version, digest=digest, metering=metering, validated=(version, digest), extra=rec_extra, approved=a)
        return A.state(record=r, username='lin', groups=())['approval']

    check('all four match, usage on both sides: approved, no pending submission', (cur({'chart.usage': U}, {'approved.usage': U})['approved'], cur({'chart.usage': U}, {'approved.usage': U})['stays']), (True, ''))
    check('all four match, usage absent on both sides: approved', cur()['approved'], True)
    check('all four match with metering adapter on both sides: approved', cur({'chart.metering': 'adapter'}, {'approved.metering': 'adapter'})['approved'], True)
    check('metering absent on one side and host on the other is equal', cur(appr={'approved.metering': 'host'})['approved'], True)
    one = {
        'version only': cur(version='1.4.3', digest=D1, appr={}),
        'digest only': cur(digest=D2),
        'metering only': cur({'chart.metering': 'adapter'}),
        'usage only (chart.usage added after the approval)': cur({'chart.usage': U}),
        'usage only (chart.usage removed after the approval)': cur(appr={'approved.usage': U}),
        'usage only (one unit changed)': cur({'chart.usage': new}, {'approved.usage': old}),
    }
    for label, a in one.items():
        check(f'a mismatch in {label}: a pending unapproved submission, the approval is not current', a['approved'], False)
    check('a usage-only change leaves the old approval in force: the summary still shows what was approved, the page says it stays',
          (cur({'chart.usage': U})['approvedRecord']['version'], cur({'chart.usage': U})['stays']), ('1.4.2', '1.4.2 stays approved until 1.4.2 is.'))
    check('a usage-only change on a non-approver\'s view is the waiting view with the box, not "approved"', (cur({'chart.usage': U})['view'], cur({'chart.usage': U})['usageDiff'] is not None), ('waiting', True))

    # --- plain text: a meter is data, never markup
    mk = [m('a.b', '<img src=x onerror=alert(1)>', 'counter'), m('c.d', '**bold** [x](javascript:alert(1))', 'gauge')]
    sm = st(usage=canon(mk))
    check('markup in a unit is carried through as the same text, in the row', [v for _, v in lines(facts, sm)[3:5]], ['a.b · <img src=x onerror=alert(1)> · counter', 'c.d · **bold** [x](javascript:alert(1)) · gauge'])
    sx = st(usage=canon(mk), approved=ok_approval(usage=canon([m('a.b', 'GiB')])))
    check('  and in the box (Added, then Changed): the same text', [v for _, v in lines(diff, sx)], ['c.d · **bold** [x](javascript:alert(1)) · gauge', note, 'a.b: unit was GiB, now <img src=x onerror=alert(1)>; kind was gauge, now counter'])
    check('  the widgets never wrap a meter in a markup or HTML template', [k for k in D if k[1] in ('blueprint-approve-facts', 'blueprint-usage-diff', 'blueprint-approve-usage-more', 'blueprint-usage-diff-more')
                                                                         and any(t in json.dumps(D[k]['spec']) for t in ('<span', '<b>', '<code', '<br', 'dangerouslySetInnerHTML', 'markdown'))], [])
    check('a chart.usage that is not an array of objects counts as none declared (the guard refuses it on write; the card never invents a meter)',
          [lines(facts, st(usage=u))[3:] for u in ('not json', '{"a":1}', '[1,2]')], [[('Usage', 'None declared')]] * 3)
    check('a meter with a non-string field shows that field as empty text, never a number or object', lines(facts, st(usage='[{"name":"a.b","unit":5,"kind":{"x":1}}]', metering='adapter'))[3:], [('Usage', 'a.b ·  · ')])

    # --- the floor and the wiring
    import yaml
    meta = yaml.safe_load(open(os.path.join(REPO, CHART, 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1'))['annotations']
    check('the blueprint-rollout floor is 0.2.98, with its reason', (meta['krateo.io/requires-blueprint-rollout'], '0.2.98' in meta['krateo.io/requires-blueprint-rollout-reason']), ('>= 0.2.98', True))

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-usage: {len(failures)} failure(s)')
    return len(failures)


MUTATIONS = {
    'unsorted usage row (the shown meters reversed)': ('templates/restaction.blueprint-onboard-state.yaml', 'shown: [ $ul[0:5][] | usageLine ]', 'shown: [ ($ul | reverse)[0:5][] | usageLine ]'),
    'wrong key order in the row (kind before unit)': ('templates/restaction.blueprint-onboard-state.yaml', 'def usageLine: .name + " · " + .unit + " · " + .kind;', 'def usageLine: .name + " · " + .kind + " · " + .unit;'),
    'approved.usage missing from the payload': ('templates/restaction.blueprint-onboard-state.yaml', ' + (if $cu != "" then { "approved.usage": $cu } else {} end))', ')'),
    'approved.usage re-serialised, not the exact string': ('templates/restaction.blueprint-onboard-state.yaml', '{ "approved.usage": $cu }', '{ "approved.usage": ($ul | tojson) }'),
    'a rename shown as Changed, not Removed plus Added': ('templates/restaction.blueprint-onboard-state.yaml', '"Removed", line: usageLine', '"Changed", line: usageLine'),
    'the Added note dropped': ('templates/restaction.blueprint-onboard-state.yaml', "note: \"New meter: it's billed only once the price list includes it.\"", 'note: ""'),
    'a changed usage still counts as approved': ('templates/restaction.blueprint-onboard-state.yaml', ' and $au == $cu)) as $approved', '))  as $approved'),
    'the box shown on a first submission': ('templates/restaction.blueprint-onboard-state.yaml', 'if $ad == "" or $cu == $au then null', 'if $cu == $au then null'),
    'the floor left at 0.2.95': ('Chart.yaml', 'krateo.io/requires-blueprint-rollout: ">= 0.2.98"', 'krateo.io/requires-blueprint-rollout: ">= 0.2.95"'),
}


def mutations():
    bad = 0
    for label, (path, old, new) in MUTATIONS.items():
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(os.path.join(REPO, 'scripts'), os.path.join(tmp, 'scripts'), ignore=shutil.ignore_patterns('fixtures', '__pycache__'))
            shutil.copytree(os.path.join(REPO, CHART), os.path.join(tmp, CHART))
            target = os.path.join(tmp, CHART, path)
            text = open(target).read()
            if text.count(old) != 1:
                print(f'MUTATION NOT APPLIED ({text.count(old)} matches): {label}')
                bad += 1
                continue
            open(target, 'w').write(text.replace(old, new))
            done = subprocess.run([sys.executable, os.path.join(tmp, 'scripts', 'test-blueprint-usage.py'), '--no-mutations'], capture_output=True, text=True, cwd=tmp)
            fails = [l for l in done.stdout.splitlines() if l.startswith('FAIL')]
            if done.returncode != 0 and not fails:
                print(f'MUTATION RUN BROKE (not a test failure): {label}: {done.stderr.strip()[-300:]}')
                bad += 1
            elif done.returncode == 0:
                print(f'MUTATION SURVIVED: {label}')
                bad += 1
            else:
                print(f'mutation killed ({len(fails)} failing checks): {label}')
    return bad


if __name__ == '__main__':
    n = main()
    if '--no-mutations' not in sys.argv[1:]:
        n += mutations()
    sys.exit(n)
