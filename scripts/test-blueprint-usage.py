#!/usr/bin/env python3
"""/blueprints/onboard, step 4 (Approve): the DECLARED USAGE the record carries (`chart.usage`, `approved.usage`; acmp blueprint-rollout >= 0.2.98, rules 22 to 25).

WHAT IT PINS
  - The Approve payload carries `approved.usage` equal to the record's chart.usage, byte for byte (the string the card shows), and omits the key when the record has none.
  - The Usage row's DATA (the card does not draw it yet: a TODO in descriptions.blueprint-approve-facts.yaml, waiting for a Descriptions list value with an inline fold): one meter per line as `name · unit · kind`, the first 5, then "and N more" (a fold that opens in place), "None declared" when there is none; shown
    whatever the metering. The Metering row says "Host: Krateo meters its containers" or "Blueprint reports its own usage"; a host-metered blueprint with usage gets the reference line.
  - The difference box (Added / Removed / Changed against the approved version, by name; a rename is Removed plus Added), with the note under each Added line, folded beyond 5 lines, on
    the Approve card and in the waiting view, never on a first submission. A changed usage is not "approved".
  - Everything is plain text: a meter's text is carried through unchanged and never put in a markup template.
  - The blueprint-rollout floor is 0.2.98.
  - Mutation checks (--mutations is on by default, --no-mutations skips them): an unsorted usage row, a wrong key order and a missing approved.usage each make this test fail.
NOT HERE (waits on the render service returning the chart's default values and Chart.yaml annotations): Register writing chart.usage, its four refusals and the legacy / both-keys
cases. The difference box is reachable only once a record's chart.* changes after an approval (the resubmit flow, "FUTURE FLOW" in form.blueprint-register-form.yaml).
WHAT THIS CANNOT TEST: how the frontend draws anything, snowplow's injection of the groups, and acmp's guard.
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


def U_(s):
    return s['approval']['usage']


def DF(s):
    return s['approval']['usageDiff']


def flat(d):
    """The box's lines as (label, text, note), shown then folded."""
    return [(x['label'], x['line'], x['note']) for x in (d['shown'] + d['more'])]


def main():
    D = A.DOCS
    facts, card = D[('Descriptions', 'blueprint-approve-facts')], D[('Card', 'blueprint-onboard-approve')]
    form = D[('Form', 'blueprint-approve-form')]
    ids = lambda s: [i['resourceRefId'] for i in A.tpl(card, s, 'items')]  # noqa: E731
    note = "New meter: it's billed only once the price list includes it."
    ref = "Shown for reference: this blueprint is billed by Krateo's container meters, not by these meters."
    line = lambda x: f"{x['name']} · {x['unit']} · {x['kind']}"  # noqa: E731

    # --- the Approve payload
    new_u = canon([m('other.meter')])
    three = [m('cache.hit.ratio', 'percent'), m('storage.used', 'GiB', 'capacity'), m('vcpu.used', 'cores')]
    U = canon(three)
    check('the canonical string the tests use: compact, keys in order name, unit, kind',
          U, '[{"name":"cache.hit.ratio","unit":"percent","kind":"gauge"},{"name":"storage.used","unit":"GiB","kind":"capacity"},{"name":"vcpu.used","unit":"cores","kind":"gauge"}]')
    base = A.tpl(form, st(usage=U), 'actions.rest[0].payload')
    check("payload with usage: approved.usage is the record's chart.usage, the exact string", base['data'].get('approved.usage'), U)
    check('payload with usage: the other four keys are still there', sorted(k for k in base['data'] if k != 'approved.usage'),
          ['approved.by', 'approved.digest', 'approved.metering', 'approved.version'])
    check('payload, neither side has usage: no approved.usage key at all (not an empty string)', 'approved.usage' in A.tpl(form, st(), 'actions.rest[0].payload')['data'], False)
    check('payload with an empty chart.usage and none approved: omitted', 'approved.usage' in A.tpl(form, st(usage=''), 'actions.rest[0].payload')['data'], False)
    stale = A.tpl(form, st(approved=ok_approval(version='1.4.1', usage=U)), 'actions.rest[0].payload')['data']
    check('payload, usage approved before and none now: approved.usage is present and null (a merge-patch delete, or the old value would stay and rule 25 would refuse)',
          ('approved.usage' in stale, stale.get('approved.usage')), (True, None))
    check('payload, usage approved before and a different usage now: the new string, not null', A.tpl(form, st(usage=new_u, approved=ok_approval(version='1.4.1', usage=U)), 'actions.rest[0].payload')['data'].get('approved.usage'), new_u)
    odd = '[{"name": "a.b", "unit": "{x}", "kind": "gauge"}]'
    check('the string is carried byte for byte, whatever it holds (spaces and all: never re-serialised)', A.tpl(form, st(usage=odd), 'actions.rest[0].payload')['data'].get('approved.usage'), odd)

    # --- the metering rows
    meter = lambda s: dict((i['label'], i['value']) for i in A.tpl(facts, s, 'items'))['Metering']  # noqa: E731
    check('metering row: host (annotation absent)', meter(st()), 'Host: Krateo meters its containers')
    check('metering row: host (explicit)', meter(st(metering='host')), 'Host: Krateo meters its containers')
    check('metering row: adapter', meter(st(metering='adapter')), 'Blueprint reports its own usage')

    # --- the Usage row's data (drawn once the Descriptions list value exists: see the TODO in descriptions.blueprint-approve-facts.yaml)
    check('no usage, host: nothing declared, no reference line', (U_(st())['declared'], U_(st())['shown'], U_(st())['reference']), (False, [], ''))
    check('no usage, adapter: the same', (U_(st(metering='adapter'))['declared'], U_(st(metering='adapter'))['reference']), (False, ''))
    check('usage, adapter: one line per meter as name · unit · kind, in stored order; no reference line', (U_(st(usage=U, metering='adapter'))['shown'], U_(st(usage=U, metering='adapter'))['reference']),
          ([line(x) for x in three], ''))
    check('usage, host: the same lines, and the reference line', (U_(st(usage=U))['shown'], U_(st(usage=U))['reference']), ([line(x) for x in three], ref))
    check('the usage is carried whatever the metering value (host or adapter)', (U_(st(usage=U))['count'], U_(st(usage=U, metering='adapter'))['count']), (3, 3))
    many = sorted([m(f'meter.n{i:02d}', 'GiB' if i % 2 else 'requests', 'capacity' if i % 3 == 0 else 'counter') for i in range(14)], key=lambda x: x['name'])
    u14 = U_(st(usage=canon(many)))
    check('14 meters: the first 5 shown, the other 9 folded, in order, labelled "and 9 more"', (u14['shown'], u14['more'], u14['moreLabel'], u14['count']),
          ([line(x) for x in many[:5]], [line(x) for x in many[5:]], 'and 9 more', 14))
    check('exactly 5 meters: no fold', (U_(st(usage=canon(many[:5])))['more'], U_(st(usage=canon(many[:5])))['moreLabel']), ([], ''))
    check('6 meters: "and 1 more"', U_(st(usage=canon(many[:6])))['moreLabel'], 'and 1 more')

    # --- the difference box
    old = canon([m('queue.depth', 'messages'), m('storage.used', 'MiB', 'capacity'), m('vcpu.used', 'cores', 'counter'), m('z.same', 'x')])
    new = canon([m('gpu.hours', 'h', 'counter'), m('storage.used', 'GiB', 'capacity'), m('vcpu.used', 'cores', 'gauge'), m('z.same', 'x')])
    sd = st(usage=new, approved=ok_approval(usage=old))
    check('box: Added (with its note), Removed, Changed (unit), Changed (kind); the unchanged meter is not listed', flat(DF(sd)),
          [('Added', 'gpu.hours · h · counter', note), ('Removed', 'queue.depth · messages · gauge', ''), ('Changed', 'storage.used: unit was MiB, now GiB', ''), ('Changed', 'vcpu.used: kind was counter, now gauge', '')])
    check('box title names the approved version', DF(sd)['title'], 'Usage changed since the approved version 1.4.1')
    check('both unit and kind changed on one meter: one Changed line naming both', flat(DF(st(usage=canon([m('a.b', 'GiB', 'counter')]), approved=ok_approval(usage=canon([m('a.b', 'MiB', 'gauge')])))))[0][1],
          'a.b: unit was MiB, now GiB; kind was gauge, now counter')
    ren = st(usage=canon([m('new.name')]), approved=ok_approval(usage=canon([m('old.name')])))
    check('a rename is Removed plus Added, never Changed', flat(DF(ren)), [('Added', 'new.name · GiB · gauge', note), ('Removed', 'old.name · GiB · gauge', '')])
    check('only Removed lines: no note', flat(DF(st(approved=ok_approval(usage=canon([m('old.name')]))))), [('Removed', 'old.name · GiB · gauge', '')])
    check('the approved version had no usage and the new one declares some: all Added, each with the note', [(a, c) for a, _, c in flat(DF(st(usage=U, approved=ok_approval())))], [('Added', note)] * 3)
    check('usage unchanged since the approved version: no box', (DF(st(usage=U, approved=ok_approval(usage=U))), DF(A.state(record=A.rec(extra={'chart.usage': U}, approved=ok_approval(version='1.4.2', usage=U))))), (None, None))
    check('first submission (nothing approved): no box, even with usage', DF(st(usage=U)), None)
    sb = st(usage=U, approved=ok_approval(usage=canon([m(f'old.m{i:02d}') for i in range(8)])))
    db = DF(sb)
    check('11 differences: the first 5 shown, 6 folded as "and 6 more"; the Added ones carry their note', (len(db['shown']), len(db['more']), db['moreLabel'], [x['label'] for x in db['shown']]),
          (5, 6, 'and 6 more', ['Added', 'Added', 'Added', 'Removed', 'Removed']))
    check('exactly 5 differences: no fold', DF(st(usage=canon([m(f'a.m{i}') for i in range(5)]), approved=ok_approval()))['moreLabel'], '')
    check('an Added line folded away still carries its note', [x['note'] for x in DF(st(usage=canon([m(f'a.m{i}') for i in range(7)]), approved=ok_approval()))['more']], [note, note])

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
          (cur({'chart.usage': U})['approvedRecord']['version'], cur({'chart.usage': U})['stays']), ('1.4.2', 'The current approval of 1.4.2 stays in force until this resubmission is approved.'))
    check('the sentence for a same-version change: usage-only, metering-only and digest-only all say the current approval stays in force until this resubmission is approved',
          [cur(x)['stays'] for x in ({'chart.usage': U}, {'chart.metering': 'adapter'})] + [cur(digest=D2)['stays']], ['The current approval of 1.4.2 stays in force until this resubmission is approved.'] * 3)
    check('the sentence for a version change is unchanged', cur(version='1.4.3', appr={})['stays'], '1.4.2 stays approved until 1.4.3 is.')
    check("a usage-only change on a non-approver's view is the waiting view with the box, not \"approved\"", (cur({'chart.usage': U})['view'], cur({'chart.usage': U})['usageDiff'] is not None), ('waiting', True))

    # --- plain text: a meter is data, never markup
    mk = [m('a.b', '<img src=x onerror=alert(1)>', 'counter'), m('c.d', '**bold** [x](javascript:alert(1))', 'gauge')]
    check('markup in a unit is carried through as the same text, in the lines', U_(st(usage=canon(mk)))['shown'], ['a.b · <img src=x onerror=alert(1)> · counter', 'c.d · **bold** [x](javascript:alert(1)) · gauge'])
    check('  and in the box', [x[1] for x in flat(DF(st(usage=canon(mk), approved=ok_approval(usage=canon([m('a.b', 'GiB')])))))],
          ['c.d · **bold** [x](javascript:alert(1)) · gauge', 'a.b: unit was GiB, now <img src=x onerror=alert(1)>; kind was gauge, now counter'])
    check('a chart.usage that is not an array of objects counts as none declared (the guard refuses it on write; the page never invents a meter)',
          [U_(st(usage=u))['declared'] for u in ('not json', '{"a":1}', '[1,2]')], [False] * 3)
    check('a meter with a non-string field shows that field as empty text, never a number or object', U_(st(usage='[{"name":"a.b","unit":5,"kind":{"x":1}}]'))['shown'], ['a.b ·  · '])

    # --- the Usage row of the card (frontend Descriptions `lines`, `foldAfter`, item `note`: frontend#951)
    items = lambda s: A.tpl(facts, s, 'items')  # noqa: E731
    row = lambda s: [i for i in items(s) if i['label'] == 'Usage']  # noqa: E731
    check('no usage: one Usage row, "None declared", no lines', row(st()), [{'label': 'Usage', 'value': 'None declared'}])
    check('the Usage row sits right after Metering and before Submitted', [i['label'] for i in items(st(usage=U))], ['Version', 'Digest', 'Metering', 'Usage', 'Submitted', 'Validated', 'Sandbox test'])
    r = row(st(usage=U, metering='adapter'))
    check('usage, adapter: ONE item, lines name · unit · kind in stored order, foldAfter 5, no note, no value', r,
          [{'label': 'Usage', 'lines': [{'text': line(x)} for x in three], 'foldAfter': 5}])
    r = row(st(usage=U))
    check('usage, host: the same lines, and the item note is the reference line', r, [{'label': 'Usage', 'lines': [{'text': line(x)} for x in three], 'foldAfter': 5, 'note': ref}])
    check('the row is shown whatever the metering', (len(row(st(usage=U))), len(row(st(usage=U, metering='adapter')))), (1, 1))
    check('14 meters: all 14 are lines of the one item (the fold is the widget\'s, foldAfter 5), none dropped', (len(row(st(usage=canon(many)))[0]['lines']), row(st(usage=canon(many)))[0].get('foldAfter')), (14, 5))
    check('first submission: no line carries the new-meter note', [('note' in l) for l in row(st(usage=U))[0]['lines']], [False] * 3)
    ra = row(st(usage=new, approved=ok_approval(usage=old), metering='adapter'))[0]['lines']
    check('a meter new against the approved version carries the note, the others do not', [l.get('note') for l in ra], [note, None, None, None])
    check('  exactly the Added meter has the note', [l['text'] for l in ra if l.get('note')], ['gpu.hours · h · counter'])
    check('  a renamed meter is Added (note) in the row', [l['text'] for l in row(ren)[0]['lines'] if l.get('note')], ['new.name · GiB · gauge'])
    check('  the note text is the rule, verbatim', {l['note'] for l in ra if l.get('note')}, {note})
    check('  usage unchanged since the approval: no note', [l.get('note') for l in row(st(usage=U, approved=ok_approval(usage=U)))[0]['lines']], [None] * 3)
    check('markup in a unit is a line\'s text, unchanged', row(st(usage=canon(mk), metering='adapter'))[0]['lines'], [{'text': 'a.b · <img src=x onerror=alert(1)> · counter'}, {'text': 'c.d · **bold** [x](javascript:alert(1)) · gauge'}])
    check('the row has no value when it has lines (value OR lines)', [('value' in i) for i in row(st(usage=U))], [False])

    # --- the difference box, drawn (frontend Descriptions `lines`, `foldAfter`, `note`, `section`)
    box = D[('Descriptions', 'blueprint-usage-diff')]
    bitems = lambda s: A.tpl(box, s, 'items')  # noqa: E731
    sdb = bitems(sd)
    check('box: one item, titled by its own label with the approved version, closing with the full-list note, a labelled line per difference, the note on the Added one, foldAfter 5', sdb,
          [{'label': 'Usage changed since the approved version 1.4.1', 'foldAfter': 5, 'note': 'You are approving the full list in the Usage row, not only the changes.', 'lines': [
              {'text': 'Added: gpu.hours · h · counter', 'note': note}, {'text': 'Removed: queue.depth · messages · gauge'},
              {'text': 'Changed: storage.used: unit was MiB, now GiB'}, {'text': 'Changed: vcpu.used: kind was counter, now gauge'}]}])
    sw_ = st(usage=new, approved=ok_approval(usage=old), groups=('devs',))
    check('box in the waiting view: the same item; its note is the stays sentence, then the wording for a viewer who has no Approve button', (lambda i: (i[0]['label'], i[0].get('note')))(bitems(sw_)),
          ('Usage changed since the approved version 1.4.1', '1.4.1 stays approved until 1.4.2 is. Approving covers the full list in the Usage row, not only the changes.'))
    same = A.state(record=A.rec(version='1.4.2', extra={'chart.usage': new}, approved=ok_approval(version='1.4.2', usage=old)), username='lin', groups=())
    check('box in the waiting view, a same-version change: the same-version wording of stays', bitems(same)[0].get('note'),
          'The current approval of 1.4.2 stays in force until this resubmission is approved. Approving covers the full list in the Usage row, not only the changes.')
    wait_ = D[('Alert', 'blueprint-approve-waiting')]
    desc = lambda s: A.tpl(wait_, s, 'description')  # noqa: E731
    check('waiting view with a box: the stays sentence is in the box, not repeated in the line', 'stays' in desc(sw_), False)
    nodiff = A.state(record=A.rec(version='1.4.3', digest=A.D2, validated=('1.4.3', A.D2), approved=ok_approval()), username='lin', groups=())
    check('waiting view with no usage diff: the stays sentence is its own text in the line, after the usual sentence',
          desc(nodiff), 'Version 1.4.3 is waiting for a rollout approver. Only members of admins can approve it. 1.4.1 stays approved until 1.4.3 is.')
    check('waiting view, nothing approved yet: the line is unchanged', desc(st(groups=('devs',))), 'Version 1.4.2 is waiting for a rollout approver. Only members of admins can approve it.')
    check('box: no section (a section would draw a second heading over the label)', ['section' in i for i in sdb], [False])
    check('box: a rename is a Removed line plus an Added line (with its note), never Changed', bitems(ren)[0]['lines'], [{'text': 'Added: new.name · GiB · gauge', 'note': note}, {'text': 'Removed: old.name · GiB · gauge'}])
    check('box: 11 differences are 11 lines of the one item, folded by the widget at 5 (none dropped)', (len(bitems(sb)[0]['lines']), bitems(sb)[0].get('foldAfter')), (11, 5))
    check('box: first submission and unchanged usage give no items', (bitems(st(usage=U)), bitems(st(usage=U, approved=ok_approval(usage=U)))), ([], []))
    check('box: markup in a unit is a line\'s text, unchanged', [l['text'] for l in bitems(st(usage=canon(mk), approved=ok_approval(usage=canon([m('a.b', 'GiB')]))))[0]['lines']],
          ['Added: c.d · **bold** [x](javascript:alert(1)) · gauge', 'Changed: a.b: unit was GiB, now <img src=x onerror=alert(1)>; kind was gauge, now counter'])
    check('the box is on the approve card, after the facts and before the checks', ids(sd), ['blueprint-approve-facts', 'blueprint-usage-diff', 'blueprint-approve-checks', 'blueprint-approve-form', 'blueprint-approve-again'])
    check('the box is in the waiting view, after the line', ids(st(usage=new, approved=ok_approval(usage=old), groups=('devs',))), ['blueprint-approve-waiting', 'blueprint-usage-diff'])
    check('waiting view, first submission: only the line', ids(st(usage=U, groups=('devs',))), ['blueprint-approve-waiting'])
    check('no box on the card when nothing differs', 'blueprint-usage-diff' in ids(st(usage=U, approved=ok_approval(usage=U))), False)
    check('the card can mount the box', ('blueprint-usage-diff' in [r['id'] for r in card['spec']['resourcesRefs']['items']], 'descriptions' in card['spec']['widgetData']['allowedResources']), (True, True))

    # --- the floor
    import yaml
    meta = yaml.safe_load(open(os.path.join(REPO, CHART, 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1'))['annotations']
    check('the blueprint-rollout floor is 0.2.98, with its reason', (meta['krateo.io/requires-blueprint-rollout'], '0.2.98' in meta['krateo.io/requires-blueprint-rollout-reason']), ('>= 0.2.98', True))

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-usage: {len(failures)} failure(s)')
    return len(failures)


MUTATIONS = {
    'unsorted usage row (the shown meters reversed)': ('templates/restaction.blueprint-onboard-state.yaml', 'shown: [ $ul[0:5][] | usageLine ]', 'shown: [ ($ul | reverse)[0:5][] | usageLine ]'),
    'unsorted Usage row on the card (the lines reversed)': ('templates/restaction.blueprint-onboard-state.yaml', 'lines: [ $ul[] | . as $m', 'lines: [ ($ul | reverse)[] | . as $m'),
    'the Usage row loses its fold (foldAfter dropped)': ('templates/descriptions.blueprint-approve-facts.yaml', ', foldAfter: 5 }', ' }'),
    'the new-meter note dropped from the Usage row': ('templates/descriptions.blueprint-approve-facts.yaml', "if .added then { note:", "if false then { note:"),
    'the host reference note dropped from the Usage row': ('templates/descriptions.blueprint-approve-facts.yaml', 'if ($u.reference // "") != "" then { note: $u.reference }', 'if false then { note: $u.reference }'),
    'wrong key order in the row (kind before unit)': ('templates/restaction.blueprint-onboard-state.yaml', 'def usageLine: .name + " · " + .unit + " · " + .kind;', 'def usageLine: .name + " · " + .kind + " · " + .unit;'),
    'approved.usage missing from the payload': ('templates/restaction.blueprint-onboard-state.yaml', '(if $cu != "" then { "approved.usage": $cu } elif', '(if false then { "approved.usage": $cu } elif'),
    'approved.usage re-serialised, not the exact string': ('templates/restaction.blueprint-onboard-state.yaml', '{ "approved.usage": $cu }', '{ "approved.usage": ($ul | tojson) }'),
    'the null of a stale approved.usage dropped': ('templates/restaction.blueprint-onboard-state.yaml', ' elif $au != "" then { "approved.usage": null }', ''),
    'a rename shown as Changed, not Removed plus Added': ('templates/restaction.blueprint-onboard-state.yaml', '"Removed", line: usageLine', '"Changed", line: usageLine'),
    'the Added note dropped': ('templates/restaction.blueprint-onboard-state.yaml', "note: \"New meter: it's billed only once the price list includes it.\"", 'note: ""'),
    'a changed usage still counts as approved': ('templates/restaction.blueprint-onboard-state.yaml', ' and $au == $cu)) as $approved', '))  as $approved'),
    'the box shown on a first submission': ('templates/restaction.blueprint-onboard-state.yaml', 'if $ad == "" or $cu == $au then null', 'if $cu == $au then null'),
    'the box loses its title (label dropped)': ('templates/descriptions.blueprint-usage-diff.yaml', 'label: $d.title, ', 'label: "Changes", '),
    'the box drops the stays sentence in the waiting view': ('templates/descriptions.blueprint-usage-diff.yaml', '(if (.approval.stays // "") != "" then .approval.stays + " " else "" end) + ', ''),
    'the waiting line drops the stays sentence when there is no diff': ('templates/alert.blueprint-approve-waiting.yaml', ' + (if (.approval.stays // "") != "" and (.approval.usageDiff // null) == null then " " + .approval.stays else "" end)', ''),
    'the waiting line repeats the stays sentence even with a box': ('templates/alert.blueprint-approve-waiting.yaml', ' and (.approval.usageDiff // null) == null then', ' then'),
    'the box loses its closing note': ('templates/descriptions.blueprint-usage-diff.yaml', ', note: (if $v == "waiting"', ', xnote: (if $v == "waiting"'),
    'the box says the approve wording in the waiting view': ('templates/descriptions.blueprint-usage-diff.yaml', 'if $v == "waiting" or $v == "unknown" then ((if', 'if false then ((if'),
    'the box loses its fold (foldAfter dropped)': ('templates/descriptions.blueprint-usage-diff.yaml', ' foldAfter: 5, note: (if $v', ' note: (if $v'),
    'the box drops the Added note': ('templates/descriptions.blueprint-usage-diff.yaml', 'if (.note // "") != "" then { note: .note }', 'if false then { note: .note }'),
    'the box drops the label from its lines': ('templates/descriptions.blueprint-usage-diff.yaml', '{ text: (.label + ": " + .line) }', '{ text: .line }'),
    'the box is not mounted in the waiting view': ('templates/card.blueprint-onboard-approve.yaml', '[ { resourceRefId: "blueprint-approve-waiting" } ] + $diff', '[ { resourceRefId: "blueprint-approve-waiting" } ]'),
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
