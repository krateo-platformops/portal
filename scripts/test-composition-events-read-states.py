#!/usr/bin/env python3
"""composition-events: "No events recorded" is said only after the feed was READ.

WHAT HAPPENED. The four stages of the RESTAction (crds, found, foundShared, getEvents) ran under continueOnError and left no errorKey, so a
timeout of the events service, a refused lookup or a composition id that was never resolved all reached the card as an empty list, and the
card said "No events recorded for this composition": a claim about the feed made after nobody had read it.

THE STATES, each evaluated through the shipped RESTAction filter and the card's own expression (the jq binary):
  read, empty                       -> state ok, the "No events recorded" row (the only place that claim is made);
  read, with events                 -> state ok, the rows;
  the events call failed            -> state unread, the cause class (denied | unreachable | unexpected) as a catalog key;
  a composition id never resolved   -> state unread, no cause, the generic key (getEvents made no call and left nothing behind);
  the composition lookup failed     -> state unread (not "not found");
  the lookup answered, no such one  -> state notfound (the page says the composition is gone; the card keeps its row);
  a lookup error beside a found one -> state ok: a failure counts only when it kept the answer away.

Run: python3 -I scripts/test-composition-events-read-states.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util, json, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('routes', HERE / 'test-composition-events-routes.py')
routes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(routes)


def render(tpl):
    out = routes.render_template(tpl)
    import yaml
    return yaml.safe_load(out)


def jq(program, doc, td, name):
    pf = Path(td) / (name + '.jq'); pf.write_text(program, encoding='utf-8')
    df = Path(td) / (name + '.json'); df.write_text(json.dumps(doc), encoding='utf-8')
    r = subprocess.run(['jq', '-c', '-f', str(pf), str(df)], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip().splitlines()[0])
    return json.loads(r.stdout)


FOUND = [{'name': 'site', 'namespace': 'team-a', 'uid': 'UID', 'compositionId': 'CID'}]
BASE = {'name': 'site', 'namespace': 'team-a', 'crds': [{'plural': 'webapps', 'version': 'v1'}]}
EV = [{'metadata': {'name': 'e1'}, 'involvedObject': {'apiVersion': 'v1', 'kind': 'Pod', 'name': 'p', 'namespace': 'team-a'}, 'reason': 'Pulled', 'message': 'm',
       'type': 'Normal', 'source': {}, 'eventTime': '2026-12-24T10:00:00Z', 'compositionId': 'CID'}]
F403 = {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}
F500 = {'code': 500, 'reason': 'InternalError', 'message': 'boom'}
TIMEOUT = 'Get "http://sse-proxy/events": context deadline exceeded'
UNREACH = 'Get "http://sse-proxy/events": dial tcp 10.0.0.1:80: connect: connection refused'

CASES = [
    # name, doc, state, unreadKey, row title key
    ('read, empty', {**BASE, 'found': FOUND, 'getEvents': []}, 'ok', '', 'app.compositions.events.none'),
    ('read, with events', {**BASE, 'found': FOUND, 'getEvents': EV}, 'ok', '', None),
    ('events call refused', {**BASE, 'found': FOUND, 'getEventsError': [F403]}, 'unread', 'app.compositions.events.unread-denied', 'app.compositions.events.unread-denied'),
    ('events call timed out', {**BASE, 'found': FOUND, 'getEventsError': [TIMEOUT]}, 'unread', 'app.compositions.events.unread-unreachable', 'app.compositions.events.unread-unreachable'),
    ('events service refused the connection', {**BASE, 'found': FOUND, 'getEventsError': [UNREACH]}, 'unread', 'app.compositions.events.unread-unreachable', 'app.compositions.events.unread-unreachable'),
    ('events call 500', {**BASE, 'found': FOUND, 'getEventsError': [F500]}, 'unread', 'app.compositions.events.unread-unexpected', 'app.compositions.events.unread-unexpected'),
    ('id resolved, events never asked, nothing recorded', {**BASE, 'found': FOUND}, 'unread', 'app.compositions.events.unread', 'app.compositions.events.unread'),
    ('lookup failed', {**BASE, 'crdsError': [F500], 'crds': []}, 'unread', 'app.compositions.events.unread-unexpected', 'app.compositions.events.unread-unexpected'),
    ('by-name lookup refused', {**BASE, 'foundSharedError': [F403]}, 'unread', 'app.compositions.events.unread-denied', 'app.compositions.events.unread-denied'),
    ('no kinds known and nothing said', {'name': 'site', 'namespace': 'team-a', 'crds': []}, 'unread', 'app.compositions.events.unread', 'app.compositions.events.unread'),
    ('lookup answered, no such composition', {**BASE, 'found': []}, 'notfound', '', 'app.compositions.events.none'),
    ('a lookup error beside a found composition', {**BASE, 'found': FOUND, 'foundSharedError': [F500], 'getEvents': EV}, 'ok', '', None),
]


def main():
    if not shutil.which('helm') or not shutil.which('jq'):
        print('SKIP: helm and jq are both required'); return 0
    ra = render('templates/restaction.composition-events.yaml')['spec']
    keyed = {s['name']: s.get('errorKey') for s in ra['api'] if s['name'] in ('crds', 'found', 'foundShared', 'getEvents')}
    card = render('templates/list.composition-detail-events.yaml')['spec']['widgetDataTemplate']
    expr = next(t['expression'] for t in card if t['forPath'] == 'dataSource').strip()
    expr = expr[2:-1] if expr.startswith('${') else expr
    ell = next((t['expression'] for t in card if t['forPath'] == 'itemTemplate.ellipsis'), None)
    failures = 0
    def check(what, got, want):
        nonlocal failures
        ok = got == want
        print(f'  [{"PASS" if ok else "FAIL"}] {what}' + ('' if ok else f'\n         got  {got!r}\n         want {want!r}'))
        failures += 0 if ok else 1
    check('the four stages each leave an errorKey', keyed, {'crds': 'crdsError', 'found': 'foundError', 'foundShared': 'foundSharedError', 'getEvents': 'getEventsError'})
    with tempfile.TemporaryDirectory() as td:
        for i, (name, doc, state, key, rowkey) in enumerate(CASES):
            try:
                out = jq(ra['filter'], doc, td, f'ra{i}')
                rows = jq(expr, out, td, f'w{i}')
            except RuntimeError as e:
                check(name + ': jq ran', str(e), 'no error'); continue
            check(name, (out.get('state'), out.get('unreadKey'), rows[0].get('titleKey') if rows and rows[0].get('type') == 'Empty' else None), (state, key, rowkey))
        # A sentence that says something wraps (at 390 px there is no hover for the tooltip the one-line form relies on); only real events, which have a
        # tooltip with their whole text, stay one line each.
        check('the one-line form is decided by the widget (itemTemplate.ellipsis)', ell is not None, True)
        if ell is not None:
            e = ell.strip(); e = e[2:-1] if e.startswith('${') else e
            for i, (name, doc, state, key, rowkey) in enumerate(CASES):
                out = jq(ra['filter'], doc, td, f'ra-e{i}')
                got = jq(e, out, td, f'e{i}')
                rows = jq(expr, out, td, f'we{i}')
                check(name + ': one line only when it lists real events', got, bool(rows) and rows[0].get('type') != 'Empty')
    if failures:
        print(f'\n{failures} check(s) failed'); return 1
    print(f'\nall {2 * len(CASES) + 2} checks passed'); return 0


if __name__ == '__main__':
    sys.exit(main())
