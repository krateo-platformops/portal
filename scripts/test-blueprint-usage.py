#!/usr/bin/env python3
"""/blueprints/onboard, step 4 (Approve): the DECLARED USAGE the record carries (`chart.usage`, `approved.usage`; blueprint-rollout >= 0.2.98, rules 22 to 25).

WHAT IT PINS
  - The Approve payload carries `approved.usage` equal to the record's chart.usage, byte for byte (the string the card shows), and omits the key when the record has none.
  - The Usage row's DATA (the card does not draw it yet: a TODO in descriptions.blueprint-approve-facts.yaml, waiting for a Descriptions list value with an inline fold): one meter per line as `name · unit · kind`, the first 5, then "and N more" (a fold that opens in place), "None declared" when there is none; shown
    whatever the metering. The Metering row says "Krateo meters its containers" or "Blueprint reports its own usage"; a host-metered blueprint with usage gets the reference line.
  - The difference box (Added / Removed / Changed against the approved version, by name; a rename is Removed plus Added), with the note under each Added line, folded beyond 5 lines, on
    the Approve card and in the waiting view, never on a first submission. A changed usage is not "approved".
  - Everything is plain text: a meter's text is carried through unchanged and never put in a markup template.
  - The blueprint-rollout floor is 0.2.98.
  - Mutation checks (--mutations is on by default, --no-mutations skips them): an unsorted usage row, a wrong key order and a missing approved.usage each make this test fail. The mutations run side by side, each on its own copy (WORKERS, default the number of CPUs), and print in the order of MUTATIONS.
NOT HERE (waits on the render service returning the chart's default values and Chart.yaml annotations): Register writing chart.usage, its four refusals and the legacy / both-keys
cases. The difference box is reachable only once a record's chart.* changes after an approval (the resubmit flow, "FUTURE FLOW" in form.blueprint-register-form.yaml).
WHAT THIS CANNOT TEST: how the frontend draws anything, snowplow's injection of the groups, and the rollout guard.
Usage: test-blueprint-usage.py [--no-mutations]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--no-mutations',))
import concurrent.futures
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
spec2 = importlib.util.spec_from_file_location('onboard_t', os.path.join(HERE, 'test-blueprint-onboard.py'))
O = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(O)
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


def jq_(program, data):
    return A.jq(program, data)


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
    check('metering row: host (annotation absent)', meter(st()), 'Krateo meters its containers')
    check('metering row: host (explicit)', meter(st(metering='host')), 'Krateo meters its containers')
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
    check('the sentence for a version change is unchanged', cur(version='1.4.3', appr={})['stays'], 'Version 1.4.2 stays approved until 1.4.3 is approved.')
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
    _nk = lambda l: [{k: v for k, v in i.items() if k not in ('labelKey', 'labelParams')} for i in l]  # the catalog keys are checked by test-onboarding-label-keys
    items = lambda s: _nk(A.tpl(facts, s, 'items'))  # noqa: E731
    row = lambda s: [i for i in items(s) if i['label'] == 'Usage']  # noqa: E731
    check('no usage: one Usage row, "None declared", no lines', row(st()), [{'label': 'Usage', 'valueStyle': 'text', 'value': 'None declared', 'valueKey': 'app.blueprint-onboarding.value.usage-none', 'valueParams': {}}])
    full = {i['label']: i for i in items(st(usage=U))}
    check('the values that carry a message key: metering, who and when, the last test (the English value stays the fallback)',
          [(full[l].get('valueKey'), full[l].get('valueParams')) for l in ('Metering', 'Submitted', 'Validated', 'Last sandbox test')],
          [('app.blueprint-onboarding.value.metering-host', {}), ('app.blueprint-onboarding.value.by-at', {'who': 'ada', 'when': '{moment:2026-12-05T09:12:00Z}'}),
           ('app.blueprint-onboarding.value.by-at', {'who': 'ada', 'when': '{moment:2026-12-05T09:20:00Z}'}), ('app.blueprint-onboarding.value.test-passed-at', {'digest': 'sha256:7f3c…7f3c', 'when': '{moment:2026-12-05T09:41:00Z}'})])
    check('the Usage row sits right after Metering and before Submitted', [i['label'] for i in items(st(usage=U))], ['Blueprint', 'Version', 'Chart', 'Digest', 'Contract', 'Metering', 'Usage', 'Submitted', 'Validated', 'Last sandbox test'])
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
    KEYF = ('labelKey', 'labelParams', 'noteKey', 'noteParams')
    LINEKEYF = ('textKey', 'textParams', 'noteKey', 'noteParams')
    bfull = lambda s: A.tpl(box, s, 'items')  # noqa: E731
    bitems = lambda s: [dict({k: v for k, v in i.items() if k not in KEYF}, **({'lines': [{k: v for k, v in l.items() if k not in LINEKEYF} for l in i['lines']]} if 'lines' in i else {})) for i in bfull(s)]  # noqa: E731
    sdb = bitems(sd)
    check('box: one item, titled by its own label with the approved version, closing with the full-list note, a labelled line per difference, the note on the Added one, foldAfter 5', sdb,
          [{'label': 'Usage changed since the approved version 1.4.1', 'foldAfter': 5, 'note': 'You are approving the full list in the Usage row, not only the changes.', 'lines': [
              {'text': 'Added: gpu.hours · h · counter', 'note': note}, {'text': 'Removed: queue.depth · messages · gauge'},
              {'text': 'Changed: storage.used: unit was MiB, now GiB'}, {'text': 'Changed: vcpu.used: kind was counter, now gauge'}]}])
    sw_ = st(usage=new, approved=ok_approval(usage=old), groups=('devs',))
    check('box in the waiting view: the same item; its note is the stays sentence, then the wording for a viewer who has no Approve button', (lambda i: (i[0]['label'], i[0].get('note')))(bitems(sw_)),
          ('Usage changed since the approved version 1.4.1', 'Version 1.4.1 stays approved until 1.4.2 is approved. Approving covers the full list in the Usage row, not only the changes.'))
    same = A.state(record=A.rec(version='1.4.2', extra={'chart.usage': new}, approved=ok_approval(version='1.4.2', usage=old)), username='lin', groups=())
    check('box in the waiting view, a same-version change: the same-version wording of stays', bitems(same)[0].get('note'),
          'The current approval of 1.4.2 stays in force until this resubmission is approved. Approving covers the full list in the Usage row, not only the changes.')
    wait_ = D[('Alert', 'blueprint-approve-waiting')]
    desc = lambda s: A.tpl(wait_, s, 'description')  # noqa: E731
    check('waiting view with a box: the stays sentence is in the box, not repeated in the line', 'stays' in desc(sw_), False)
    nodiff = A.state(record=A.rec(version='1.4.3', digest=A.D2, validated=('1.4.3', A.D2), approved=ok_approval()), username='lin', groups=())
    check('waiting view with no usage diff: the stays sentence is its own text in the line, after the usual sentence',
          desc(nodiff), 'Version 1.4.3 is waiting for a rollout approver. Only members of admins can approve it. Version 1.4.1 stays approved until 1.4.3 is approved.')
    check('waiting view, nothing approved yet: the line is unchanged', desc(st(groups=('devs',))), 'Version 1.4.2 is waiting for a rollout approver. Only members of admins can approve it.')
    check('box: no section (a section would draw a second heading over the label)', ['section' in i for i in sdb], [False])
    check('box: a rename is a Removed line plus an Added line (with its note), never Changed', bitems(ren)[0]['lines'], [{'text': 'Added: new.name · GiB · gauge', 'note': note}, {'text': 'Removed: old.name · GiB · gauge'}])
    check('box: 11 differences are 11 lines of the one item, folded by the widget at 5 (none dropped)', (len(bitems(sb)[0]['lines']), bitems(sb)[0].get('foldAfter')), (11, 5))
    check('box: first submission and unchanged usage give no items', (bitems(st(usage=U)), bitems(st(usage=U, approved=ok_approval(usage=U)))), ([], []))
    check('box: markup in a unit is a line\'s text, unchanged', [l['text'] for l in bitems(st(usage=canon(mk), approved=ok_approval(usage=canon([m('a.b', 'GiB')]))))[0]['lines']],
          ['Added: c.d · **bold** [x](javascript:alert(1)) · gauge', 'Changed: a.b: unit was GiB, now <img src=x onerror=alert(1)>; kind was gauge, now counter'])
    K = 'app.blueprint-onboarding.'
    bf = bfull(sd)[0]
    check('box: the keys of the lines, with their params', [(l['textKey'], l['textParams']) for l in bf['lines']],
          [(K + 'approve.usage-line-added', {'line': 'gpu.hours · h · counter'}), (K + 'approve.usage-line-removed', {'line': 'queue.depth · messages · gauge'}),
           (K + 'approve.usage-line-changed-unit', {'name': 'storage.used', 'unitFrom': 'MiB', 'unitTo': 'GiB', 'kindFrom': 'capacity', 'kindTo': 'capacity'}),
           (K + 'approve.usage-line-changed-kind', {'name': 'vcpu.used', 'unitFrom': 'cores', 'unitTo': 'cores', 'kindFrom': 'counter', 'kindTo': 'gauge'})])
    check('box: the Added line keeps the existing key of its note, and the item the key of its heading and its closing note', (bf['lines'][0]['noteKey'], bf['labelKey'], bf['labelParams'], bf['noteKey']),
          (K + 'value.usage-new-meter', K + 'approve.usage-changed-title', {'version': '1.4.1'}, K + 'approve.diff-note-approve'))
    both = bfull(st(usage=canon([m('a.b', 'GiB', 'counter')]), approved=ok_approval(usage=canon([m('a.b', 'MiB', 'gauge')]))))[0]['lines'][0]
    check('box: unit and kind both changed on one meter: the both-key', both['textKey'], K + 'approve.usage-line-changed-both')
    lw = bfull(sw_)[0]
    check('box in the waiting view: the note carries the waiting key and the stays kind with the versions', (lw['noteKey'], lw['noteParams']), (K + 'approve.diff-note-waiting', {'stays': 'later', 'approved': '1.4.1', 'current': '1.4.2'}))
    check('box in the waiting view, a same-version change: stays is same', bfull(same)[0]['noteParams']['stays'], 'same')
    check('the box is on the approve card, after the facts and before the checks', ids(sd), ['blueprint-approve-facts', 'blueprint-usage-diff', 'blueprint-approve-checks', 'blueprint-approve-happens-title', 'blueprint-approve-happens', 'blueprint-approve-form', 'blueprint-approve-confirm-hint'])
    check('the box is in the waiting view, after the line', ids(st(usage=new, approved=ok_approval(usage=old), groups=('devs',))), ['blueprint-approve-waiting', 'blueprint-usage-diff'])
    check('waiting view, first submission: only the line', ids(st(usage=U, groups=('devs',))), ['blueprint-approve-waiting'])
    check('no box on the card when nothing differs', 'blueprint-usage-diff' in ids(st(usage=U, approved=ok_approval(usage=U))), False)
    check('the card can mount the box', ('blueprint-usage-diff' in [r['id'] for r in card['spec']['resourcesRefs']['items']], 'descriptions' in card['spec']['widgetData']['allowedResources']), (True, True))

    # --- the floor
    import yaml
    meta = yaml.safe_load(open(os.path.join(REPO, CHART, 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1'))['annotations']
    check('the blueprint-rollout floor is 0.2.98, with its reason', (meta['krateo.io/requires-blueprint-rollout'], '0.2.98' in meta['krateo.io/requires-blueprint-rollout-reason']), ('>= 0.2.98', True))


    # --- REGISTER: chart.metering and chart.usage, from what the render service (>= 0.7.0) answers (`values`, `annotations`)
    regform = D[('Form', 'blueprint-register-form')]

    def reg(values=None, annotations=None, extra=None):
        res = dict(O.OK)
        if values is not None:
            res['values'] = values
        if annotations is not None:
            res['metadata'] = dict(res.get('metadata', {}), annotations=annotations)   # POST /inspect carries them under metadata
        res.update(extra or {})
        s = O.state({'url': O.URL, 'version': '0.3.1'}, resolve=res)
        data = O.built_register(regform, s, False)['data'] if s['state'] == 'resolved' else None
        return s, data

    def mt(name, unit='GiB', kind='gauge', **more):
        return {'name': name, 'unit': unit, 'kind': kind, **more}

    def bc(*metrics, **kw):
        return {'blueprintContract': {'version': 'v2', 'usage': {'interval': '60s', 'metrics': list(metrics)}, **kw}}

    def refused(values=None, annotations=None):
        s, data = reg(values, annotations)
        return (s['state'], s['failure']['summary'] if s['failure'] else None, s['pin'], data)

    # the guard's own canonical example (selfservice a7fd1564, blueprint-rollout/tests/kyverno/cases.json): compact, keys name, unit, kind, sorted by name
    GUARD = '[{"name":"cpu.seconds","unit":"s","kind":"counter"},{"name":"memory.working_set","unit":"By","kind":"capacity"},{"name":"pods","unit":"{pod}","kind":"gauge"}]'
    unsorted_in = bc(mt('pods', '{pod}', 'gauge', description='x', dimensions=['a']), mt('memory.working_set', 'By', 'capacity'), mt('cpu.seconds', 's', 'counter', description='cpu'))
    s_, d_ = reg(unsorted_in)
    check('canonical: input in any order and with other fields gives the guard\'s own bytes (sorted by name, keys name unit kind, compact, other fields dropped)', (s_['state'], d_.get('chart.usage')), ('resolved', GUARD))
    check('canonical: the pin carries the same string', s_['pin']['usage'], GUARD)
    check('canonical: sorted in BYTE order, not locale order ("a.b" < "a_b" < "ab")', [x['name'] for x in json.loads(reg(bc(mt('ab'), mt('a_b'), mt('a.b')))[1].get('chart.usage', '[]'))], ['a.b', 'a_b', 'ab'])
    check('canonical: no space anywhere outside the strings', ' ' in reg(bc(mt('a.b', '{x}')))[1].get('chart.usage', ' ').replace('{x}', ''), False)
    check('canonical: already sorted input is unchanged', reg(bc(*json.loads(GUARD)))[1].get('chart.usage'), GUARD)
    check("the record also carries the pin's keys, exactly as before (and the click-time stamps)", sorted(d_), ['chart.at', 'chart.by', 'chart.digest', 'chart.url', 'chart.usage', 'chart.version', 'registered.at', 'registered.by'])
    # legacy and no contract
    legacy = {'serviceContract': {'usage': {'metrics': [mt('pods', '{pod}', 'gauge'), mt('cpu.seconds', 's', 'counter')]}}}
    check('legacy: serviceContract.usage.metrics is read when it is the only contract key', reg(legacy)[1].get('chart.usage'), '[{"name":"cpu.seconds","unit":"s","kind":"counter"},{"name":"pods","unit":"{pod}","kind":"gauge"}]')
    BOTH = 'The chart has both blueprintContract and serviceContract. Keep blueprintContract (serviceContract is the older contract).'
    check('both contract generations: refused with the approved message, nothing recorded', refused({**bc(mt('a.b')), **legacy}), ('failed', BOTH, None, None))
    check('both contract generations, even when only the older one declares usage', refused({'blueprintContract': {'version': 'v2'}, **legacy})[1], BOTH)
    check('no contract at all: nothing declared, no chart.usage, Register is offered', (reg({'replicaCount': 1})[0]['state'], 'chart.usage' in reg({'replicaCount': 1})[1]), ('resolved', False))
    check('values absent from the answer (an older render service): no chart.usage, no refusal', (reg()[0]['state'], 'chart.usage' in reg()[1]), ('resolved', False))
    check('a blueprintContract that declares no usage block: nothing declared', (reg({'blueprintContract': {'version': 'v2'}})[0]['state'], 'chart.usage' in reg({'blueprintContract': {'version': 'v2'}})[1]), ('resolved', False))

    # the refusals, each exact, in the guard\'s check order
    M = lambda msg: ('failed', msg, None, None)  # noqa: E731
    check('refusal (a) name', refused(bc(mt('ok.one'), mt('Bad_Name'))), M('Usage meter 2 (Bad_Name): name must be lowercase letters and digits, joined by . or _.'))
    check('refusal (a) name: a name with a leading dot', refused(bc(mt('.x')))[1], 'Usage meter 1 (.x): name must be lowercase letters and digits, joined by . or _.')
    check('refusal (a) name: no name at all', refused(bc({'unit': 'GiB', 'kind': 'gauge'}))[1], 'Usage meter 1: name is required.')
    check('refusal (a) unit missing', refused(bc(mt('a.b'), mt('storage.used', ''))), M('Usage meter 2 (storage.used): unit is required.'))
    check('refusal (a) unit absent', refused(bc({'name': 'a.b', 'kind': 'gauge'}))[1], 'Usage meter 1 (a.b): unit is required.')
    check('refusal (a) kind', refused(bc(mt('a.b'), mt('b.c'), mt('gpu.hours', 'h', 'total')))[1], 'Usage meter 3 (gpu.hours): kind must be gauge, capacity or counter.')
    check('refusal (a) comes in meter order, then field order (name, unit, kind)', refused(bc(mt('a.b', '', 'x'), mt('Bad')))[1], 'Usage meter 1 (a.b): unit is required.')
    check('refusal (a) a number where a string belongs is refused, never crashes', refused(bc(mt('a.b', 5)))[1], 'Usage meter 1 (a.b): unit is required.')
    check('refusal (a) a meter that is not an object', refused(bc('x'))[1], 'Usage meter 1 must be an object with a name, a unit and a kind.')
    check('refusal: usage.metrics that is not a list', refused({'blueprintContract': {'version': 'v2', 'usage': {'interval': '60s', 'metrics': {'a': 1}}}})[1], 'The chart\'s usage.metrics must be a list of meters.')
    long_unit = 'x' * 33
    check('refusal (b) unit length', refused(bc(mt('a.b'), mt('b.c'), mt('storage.used', long_unit)))[1], 'Usage meter 3 (storage.used): unit must be 1 to 32 characters: letters, digits and . _ / % { } -.')
    check('refusal (b) unit characters', refused(bc(mt('storage.used', 'G iB')))[1], 'Usage meter 1 (storage.used): unit must be 1 to 32 characters: letters, digits and . _ / % { } -.')
    check('(b) a 32-character unit and the allowed punctuation pass', reg(bc(mt('a.b', 'a' * 32), mt('b.c', 'A0._/%{}-')))[0]['state'], 'resolved')
    n129 = 'a' * 129
    check('refusal (b) name length (129)', refused(bc(mt(n129)))[1], f'Usage meter 1 ({"a" * 64}…): name must be at most 128 characters.')
    check('(b) a 128-character name passes', reg(bc(mt('a' * 128)))[0]['state'], 'resolved')
    check('refusal (b) no meters', refused(bc())[1], 'Usage has no meters. Declare at least 1, or remove usage.')
    check('refusal (b) 201 meters', refused(bc(*[mt(f'm{i}') for i in range(201)]))[1], 'Usage has 201 meters. The most allowed is 200.')
    check('(b) 200 meters pass', reg(bc(*[mt(f'm{i}') for i in range(200)]))[0]['state'], 'resolved')
    check('(b) 1 meter passes', reg(bc(mt('a.b')))[0]['state'], 'resolved')
    check('refusal (c) a name twice: the first earlier index and the later one', refused(bc(mt('a.b'), mt('vcpu.used'), mt('c.d'), mt('d.e'), mt('vcpu.used')))[1], 'Usage meters 2 and 5 are both named vcpu.used. Each name can appear once.')
    check('refusal (c) the first duplicate found', refused(bc(mt('x.a'), mt('y.a'), mt('y.a'), mt('x.a')))[1], 'Usage meters 2 and 3 are both named y.a. Each name can appear once.')
    # order across the checks
    check('order: (a) before (b): a bad kind in meter 2 beats a bad unit in meter 1', refused(bc(mt('a.b', long_unit), mt('b.c', 'GiB', 'x')))[1], 'Usage meter 2 (b.c): kind must be gauge, capacity or counter.')
    check('order: (b) count before the per-meter limits', refused(bc(*[mt('a' * 129, 'GiB')] * 1, *[mt(f'm{i}') for i in range(201)]))[1], 'Usage has 202 meters. The most allowed is 200.')
    check('order: (b) before (c): a bad unit beats a duplicate', refused(bc(mt('a.b'), mt('a.b', 'G iB')))[1], 'Usage meter 2 (a.b): unit must be 1 to 32 characters: letters, digits and . _ / % { } -.')
    check('order: (c) before (d): a duplicate beats both contract keys', refused({**bc(mt('a.b'), mt('a.b')), **legacy})[1], 'Usage meters 1 and 2 are both named a.b. Each name can appear once.')
    check('order: (a) before (d)', refused({**bc(mt('a.b', 'GiB', 'x')), **legacy})[1], 'Usage meter 1 (a.b): kind must be gauge, capacity or counter.')
    check('only the first problem is shown (one message, one sentence from the list)', refused(bc(mt('Bad', '', 'x')))[1], 'Usage meter 1 (Bad): name must be lowercase letters and digits, joined by . or _.')
    ref_state, _ = reg(bc(mt('a.b', '', 'x')))
    check('a refusal records nothing: the state is failed, there is no pin, and Register is not offered', (ref_state['state'], ref_state['pin'], len(jq_(A.expr(regform['spec']['resourcesRefsTemplate'][0]['iterator']), ref_state))), ('failed', None, 0))
    check('a refusal is shown by the failure alert: a title, the message as its summary, no detail', ((ref_state['failure'] or {}).get('title'), (ref_state['failure'] or {}).get('detail')), ('The chart declares a usage that is not valid', ''))
    check('markup in a meter name is shown as text in the message, truncated', refused(bc(mt('<b>x</b>')))[1], 'Usage meter 1 (<b>x</b>): name must be lowercase letters and digits, joined by . or _.')

    # metering
    check('metering absent: NO chart.metering key on the record (never the string host)', ('chart.metering' in reg()[1], reg()[0]['pin']['metering']), (False, ''))
    check('metering absent with annotations present: still no key', 'chart.metering' in reg(annotations={'krateo.io/category': 'application'})[1], False)
    check('metering adapter is written as adapter', reg(annotations={'krateo.io/metering': 'adapter'})[1].get('chart.metering'), 'adapter')
    check('metering host, declared, is written as host', reg(annotations={'krateo.io/metering': 'host'})[1].get('chart.metering'), 'host')
    check('metering with another value is refused, naming the value', refused(annotations={'krateo.io/metering': 'Adapter'}),
          ('failed', 'The chart\'s krateo.io/metering annotation must be adapter or host.', None, None))
    check('metering empty string is refused (never read as absent)', refused(annotations={'krateo.io/metering': ''})[1], 'The chart\'s krateo.io/metering annotation must be adapter or host.')
    check('metering refusal comes before the usage refusal', refused(bc(mt('Bad')), {'krateo.io/metering': 'x'})[1], 'The chart\'s krateo.io/metering annotation must be adapter or host.')
    s_, d_ = reg(bc(mt('a.b')), {'krateo.io/metering': 'adapter'})
    check('metering and usage are both written, with the pin\'s keys', (d_.get('chart.metering'), d_.get('chart.usage')), ('adapter', '[{"name":"a.b","unit":"GiB","kind":"gauge"}]'))
    check('the registered record\'s pin is not recomputed from the render service', O.state({'url': O.URL, 'version': '0.3.1'}, record=O.record(), resolve=dict(O.OK, annotations={'krateo.io/metering': 'x'}))['pin'], {'url': O.URL, 'version': '0.3.1', 'digest': O.DIGEST})
    floor = tuple(int(x) for x in meta['krateo.io/requires-frontend-crd'].replace('>=', '').strip().split('.'))
    check('the frontend-crd floor is at least 1.8.243 (the Steps item time; the Descriptions item valueKey/valueParams and the Alert descriptionParams); lines, foldAfter and note need only 1.8.184. The Descriptions lines field textKey/textParams: 1.8.243.', floor >= (1, 8, 243), True)
    check('the frontend-crd floor is 1.8.243 for the usage lines written by catalog key (Descriptions lines[].textKey and textParams), with its reason', ('1.8.243' in meta['krateo.io/requires-frontend-crd-reason'], tuple(int(x) for x in meta['krateo.io/requires-frontend'].replace('>=', '').strip().split('.')) >= (1, 8, 243)), (True, True))
    check('the render-service floor is 0.11.0 (0.7.0 is the first to return values and annotations, 0.11.0 the first to return plural and crds)', meta['krateo.io/requires-blueprint-render-service'], '>= 0.11.0')

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-usage: {len(failures)} failure(s)')
    return len(failures)


MUTATIONS = {
    "Register: the usage string's keys in the wrong order (name, kind, unit)": ('templates/_onboard-state.tpl', '",\\"unit\\":" + (.unit | tojson) + ",\\"kind\\":" + (.kind | tojson)', '",\\"kind\\":" + (.kind | tojson) + ",\\"unit\\":" + (.unit | tojson)'),
    'Register: the usage string unsorted': ('templates/_onboard-state.tpl', '| sort_by(.name | tostring)[]', '| .[]'),
    'Register: the usage string not compact': ('templates/_onboard-state.tpl', '| join(",")) + "]" end;', '| join(", ")) + "]" end;'),
    'Register: the legacy contract ignored': ('templates/_onboard-state.tpl', '(if $hasB then $v.blueprintContract else ($v.serviceContract // null) end) as $c', '(if $hasB then $v.blueprintContract else null end) as $c'),
    'Register: both contract generations accepted': ('templates/_onboard-state.tpl', '(if $hasB and $hasS then rf(', '(if false then rf('),
    'Register: the name rule dropped (a)': ('templates/_onboard-state.tpl', '($m.name | test("^[a-z0-9]+([._][a-z0-9]+)*$"))', 'true'),
    'Register: the name-required message dropped (a)': ('templates/_onboard-state.tpl', '(if (($m.name | type) != "string" or $m.name == "") then rf(', '(if false then rf('),
    'Register: the unit-required rule dropped (a)': ('templates/_onboard-state.tpl', '(($m.unit | type) == "string" and $m.unit != "")', '(($m.unit | type) == "string")'),
    'Register: the kind rule dropped (a)': ('templates/_onboard-state.tpl', '($m.kind | IN("gauge", "capacity", "counter"))', 'true'),
    'Register: the minimum of 1 meter dropped (b)': ('templates/_onboard-state.tpl', '(if $ms != null and ($list | length) < 1 then', '(if false then'),
    'Register: the maximum of 200 meters dropped (b)': ('templates/_onboard-state.tpl', 'elif $ms != null and ($list | length) > 200 then', 'elif false then'),
    'Register: the 128-character name limit dropped (b)': ('templates/_onboard-state.tpl', '($m.name | length) > 128', '($m.name | length) > 1280'),
    'Register: the unit length limit dropped (b)': ('templates/_onboard-state.tpl', '{1,32}$"))) then empty', '{1,320}$"))) then empty'),
    'Register: the unit character set dropped (b)': ('templates/_onboard-state.tpl', 'test("^[A-Za-z0-9._/%{}-]{1,32}$")', 'test("^.{1,32}$")'),
    'Register: the duplicate-name check dropped (c)': ('templates/_onboard-state.tpl', 'select($first < $i)', 'select(false)'),
    'Register: an absent metering written as host': ('templates/_onboard-state.tpl', '(if $metRaw == null then "" else $metRaw end)', '(if $metRaw == null then "host" else $metRaw end)'),
    'Register: an invalid metering accepted': ('templates/_onboard-state.tpl', '$metRaw == null or $metRaw == "adapter" or $metRaw == "host"', 'true'),
    'Register: a refusal still offers Register': ('templates/_onboard-state.tpl', '       elif $refuse != null then "failed"\n', ''),
    'Register: chart.usage not written to the record': ('templates/form.blueprint-register-form.yaml', '(if (.pin.usage // "") != "" then { "chart.usage": .pin.usage } else {} end)', '{}'),
    'Register: chart.metering not written to the record': ('templates/form.blueprint-register-form.yaml', '(if (.pin.metering // "") != "" then { "chart.metering": .pin.metering } else {} end)', '{}'),
    'Register: the render-service floor left at 0.6.0': ('Chart.yaml', 'krateo.io/requires-blueprint-render-service: ">= 0.11.0"', 'krateo.io/requires-blueprint-render-service: ">= 0.6.0"'),
    'unsorted usage row (the shown meters reversed)': ('templates/_onboard-state.tpl', 'shown: [ $ul[0:5][] | usageLine ]', 'shown: [ ($ul | reverse)[0:5][] | usageLine ]'),
    'unsorted Usage row on the card (the lines reversed)': ('templates/_onboard-state.tpl', 'lines: [ $ul[] | . as $m', 'lines: [ ($ul | reverse)[] | . as $m'),
    'the Usage row loses its fold (foldAfter dropped)': ('templates/descriptions.blueprint-approve-facts.yaml', ', foldAfter: 5 }', ' }'),
    'the new-meter note dropped from the Usage row': ('templates/descriptions.blueprint-approve-facts.yaml', "if .added then { note:", "if false then { note:"),
    'the host reference note dropped from the Usage row': ('templates/descriptions.blueprint-approve-facts.yaml', 'if ($u.reference // "") != "" then { note: $u.reference }', 'if false then { note: $u.reference }'),
    'wrong key order in the row (kind before unit)': ('templates/_onboard-state.tpl', 'def usageLine: .name + " · " + .unit + " · " + .kind;', 'def usageLine: .name + " · " + .kind + " · " + .unit;'),
    'approved.usage missing from the payload': ('templates/_onboard-state.tpl', '(if $cu != "" then { "approved.usage": $cu } elif', '(if false then { "approved.usage": $cu } elif'),
    'approved.usage re-serialised, not the exact string': ('templates/_onboard-state.tpl', '{ "approved.usage": $cu }', '{ "approved.usage": ($ul | tojson) }'),
    'the null of a stale approved.usage dropped': ('templates/_onboard-state.tpl', ' elif $au != "" then { "approved.usage": null }', ''),
    'a rename shown as Changed, not Removed plus Added': ('templates/_onboard-state.tpl', '"Removed", kind: "removed", line: usageLine', '"Changed", kind: "removed", line: usageLine'),
    'the Added note dropped': ('templates/_onboard-state.tpl', "note: \"New meter: it's billed only once the price list includes it.\"", 'note: ""'),
    'a changed usage still counts as approved': ('templates/_onboard-state.tpl', ' and $au == $cu)) as $approved', '))  as $approved'),
    'the box shown on a first submission': ('templates/_onboard-state.tpl', 'if $ad == "" or $cu == $au then null', 'if $cu == $au then null'),
    'the box loses its title (label dropped)': ('templates/descriptions.blueprint-usage-diff.yaml', 'label: $d.title, ', 'label: "Changes", '),
    'the box drops the stays sentence in the waiting view': ('templates/descriptions.blueprint-usage-diff.yaml', '(if (.approval.stays // "") != "" then .approval.stays + " " else "" end) + ', ''),
    'the waiting line drops the stays sentence when there is no diff': ('templates/alert.blueprint-approve-waiting.yaml', ' + (if (.approval.stays // "") != "" and (.approval.usageDiff // null) == null then " " + .approval.stays else "" end)', ''),
    'the waiting line repeats the stays sentence even with a box': ('templates/alert.blueprint-approve-waiting.yaml', ' and (.approval.usageDiff // null) == null then', ' then'),
    'the box loses its closing note': ('templates/descriptions.blueprint-usage-diff.yaml', '(if $v == "waiting" or $v == "unknown" then { note:', '(if $v == "waiting" or $v == "unknown" then { xnote:'),
    'the box says the approve wording in the waiting view': ('templates/descriptions.blueprint-usage-diff.yaml', '(if $v == "waiting" or $v == "unknown" then { note:', '(if false then { note:'),
    'the box loses its fold (foldAfter dropped)': ('templates/descriptions.blueprint-usage-diff.yaml', '], foldAfter: 5 } + (if $v', '] } + (if $v'),
    'the box drops the Added note': ('templates/descriptions.blueprint-usage-diff.yaml', 'if (.note // "") != "" then { note: .note }', 'if false then { note: .note }'),
    'the box drops the label from its lines': ('templates/descriptions.blueprint-usage-diff.yaml', '{ text: (.label + ": " + .line) }', '{ text: .line }'),
    'the box is not mounted in the waiting view': ('templates/card.blueprint-onboard-approve.yaml', '[ { resourceRefId: "blueprint-approve-waiting" } ] + $diff', '[ { resourceRefId: "blueprint-approve-waiting" } ]'),
    'the floor left at 0.2.95': ('Chart.yaml', 'krateo.io/requires-blueprint-rollout: ">= 0.2.98"', 'krateo.io/requires-blueprint-rollout: ">= 0.2.95"'),
    'the frontend-crd floor left below the Descriptions lines field': ('Chart.yaml', 'krateo.io/requires-frontend-crd: ">= 1.8.243"', 'krateo.io/requires-frontend-crd: ">= 1.8.242"'),
}


def _one_mutation(item):
    """Run the test once on a copy of the chart with one change; (failed, line to print)."""
    label, (path, old, new) = item
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(os.path.join(REPO, 'scripts'), os.path.join(tmp, 'scripts'), ignore=shutil.ignore_patterns('fixtures', '__pycache__'))
        shutil.copytree(os.path.join(REPO, CHART), os.path.join(tmp, CHART))
        target = os.path.join(tmp, CHART, path)
        text = open(target).read()
        if text.count(old) != 1:
            return 1, f'MUTATION NOT APPLIED ({text.count(old)} matches): {label}'
        open(target, 'w').write(text.replace(old, new))
        done = subprocess.run([sys.executable, os.path.join(tmp, 'scripts', 'test-blueprint-usage.py'), '--no-mutations'], capture_output=True, text=True, cwd=tmp)
        fails = [l for l in done.stdout.splitlines() if l.startswith('FAIL')]
        if done.returncode != 0 and not fails:
            # the test itself crashed on the mutated behaviour: still a detection, but say so
            return 0, f'mutation killed (the test crashed on it): {label}'
        if done.returncode == 0:
            return 1, f'MUTATION SURVIVED: {label}'
        return 0, f'mutation killed ({len(fails)} failing checks): {label}'


def mutations():
    """Every mutation runs in its own copy, so they run side by side (WORKERS, default the number of CPUs); the lines print in the order of MUTATIONS."""
    workers = max(1, int(os.environ.get('WORKERS') or os.cpu_count() or 1))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_one_mutation, MUTATIONS.items()))
    for _, line in results:
        print(line)
    print(f'{len(results)} mutations run, {sum(1 for bad, _ in results if bad)} not killed')
    return sum(bad for bad, _ in results)


if __name__ == '__main__':
    n = main()
    if '--no-mutations' not in sys.argv[1:]:
        n += mutations()
    sys.exit(n)
