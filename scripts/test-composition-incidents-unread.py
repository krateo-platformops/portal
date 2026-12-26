#!/usr/bin/env python3
"""composition-incidents: a failed read of the incidents is not "this composition has no incidents".

WHAT HAPPENED. The incidents stage leaves its failure under `incidentsError`, which nothing read: the strip (hidden when it has no rows) simply
disappeared, so a timeout or a refusal looked like the healthy state. Now the strip stays with ONE inert row, "The incidents could not be read."

Evaluated through the shipped RESTAction filter and the strip's own expressions (the jq binary):
  read, an active incident     -> its row, the header counts it;
  read, none (or only resolved) -> no rows: the strip is hidden, as before;
  the read failed (any class)  -> failed, one row with its catalog key, the unread header key, no link.

Run: python3 -I scripts/test-composition-incidents-unread.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util, json, shutil, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('states', HERE / 'test-composition-events-read-states.py')
st = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(st)

F403 = {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}
INC = lambda name, state: {'metadata': {'name': name, 'namespace': 'team-a', 'creationTimestamp': '2026-12-24T10:00:00Z'},
                           'spec': {'triggeredAt': '2026-12-24T10:00:00Z'},
                           'status': {'state': state, 'analyzedResources': [{'gvr': 'composition.krateo.io/v1/webapps', 'name': 'site', 'namespace': 'team-a'}],
                                      'rootCause': {'statement': 'It broke'}}}
BASE = {'name': 'site', 'namespace': 'team-a'}


def main():
    if not shutil.which('helm') or not shutil.which('jq'):
        print('SKIP: helm and jq are both required'); return 0
    ra = st.render('templates/restaction.composition-incidents.yaml')['spec']
    widget = st.render('templates/list.composition-incidents.yaml')['spec']['widgetDataTemplate']
    ex = lambda path: (lambda e: e[2:-1] if e.startswith('${') else e)(next(t['expression'] for t in widget if t['forPath'] == path).strip())
    ell = next((t['expression'] for t in widget if t['forPath'] == 'itemTemplate.ellipsis'), None)
    failures = 0
    def check(what, got, want):
        nonlocal failures
        ok = got == want
        print(f'  [{"PASS" if ok else "FAIL"}] {what}' + ('' if ok else f'\n         got  {got!r}\n         want {want!r}'))
        failures += 0 if ok else 1
    with tempfile.TemporaryDirectory() as td:
        def run(i, doc):
            out = st.jq(ra['filter'], doc, td, f'ra{i}')
            return out, st.jq(ex('dataSource'), out, td, f'rows{i}'), st.jq(ex('headerKey'), out, td, f'hk{i}')
        o, rows, hk = run(0, {**BASE, 'incidents': {'items': [INC('i1', 'Open')]}})
        check('read, an active incident: its row and the counted header', (o['failed'], len(rows), rows[0]['route'].startswith('/incidents/team-a/'), hk), (False, 1, True, 'app.compositions.incidents.header'))
        o, rows, hk = run(1, {**BASE, 'incidents': {'items': []}})
        check('read, none: no rows (the strip hides itself)', (o['failed'], rows), (False, []))
        o, rows, hk = run(2, {**BASE, 'incidents': {'items': [INC('i1', 'Resolved')]}})
        check('read, only a resolved one: no rows', (o['failed'], rows), (False, []))
        for i, (what, err) in enumerate((('refused', [F403]), ('timed out', ['Get "x": context deadline exceeded']), ('a 500', [{'code': 500, 'message': 'boom'}])), 3):
            o, rows, hk = run(i, {**BASE, 'incidentsError': err})
            check(f'read failed ({what}): one inert row, its key, the unread header',
                  (o['failed'], len(rows), rows[0].get('titleKey'), rows[0]['route'], hk), (True, 1, 'app.compositions.incidents.unread', '', 'app.compositions.incidents.unread-header'))
        o, rows, hk = run(9, {**BASE, 'incidentsError': []})
        check('an empty error list is not a failure', (o['failed'], rows), (False, []))
        o, rows, hk = run(10, {**BASE, 'incidentsError': [F403], 'incidents': {'items': [INC('i1', 'Open')]}})
        check('a failure beside rows still says it could not be read (the list is not whole)', (o['failed'], len(rows)), (True, 1))
        # The sentence that says the incidents could not be read wraps (no hover at 390 px); a real incident's row stays one line with its tooltip.
        check('the one-line form is decided by the widget (itemTemplate.ellipsis)', ell is not None, True)
        if ell is not None:
            e = ex('itemTemplate.ellipsis')
            for i, (what, doc, want) in enumerate((('read', {**BASE, 'incidents': {'items': [INC('i1', 'Open')]}}, True), ('read failed', {**BASE, 'incidentsError': [F403]}, False))):
                o = st.jq(ra['filter'], doc, td, f'ra-e{i}')
                check(f'{what}: one line only for real incidents', st.jq(e, o, td, f'e{i}'), want)
    if failures:
        print(f'\n{failures} check(s) failed'); return 1
    print('\nall checks passed'); return 0


if __name__ == '__main__':
    sys.exit(main())
