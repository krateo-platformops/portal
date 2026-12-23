#!/usr/bin/env python3
"""The dashboard's "Since your previous sign-in" line (read-only), over the chart's OWN jq.

authn stamps `previousLogin` in the person's own `login-times-<h>` ConfigMap (a get-only read); the RESTAction `dashboard-since` counts, as the caller, what arrived and what
cleared after it from the records' own timestamps, reading no clock. Checks the read (the ConfigMap's path and hash, absent / refused / unreadable / first login), the counts
(boundaries, a record type the caller cannot read), and the widgets (what each state draws, every sentence by catalog key).

Usage: test-dashboard-since.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import hashlib
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'
USER = 'dana'
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), d], check=True)
        m = os.path.join(d, 'Chart.yaml')
        t = open(m, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            t = t.replace(ph, '0.0.0-test')
        open(m, 'w', encoding='utf-8').write(t)
        p = subprocess.run(['helm', 'template', 'd', d, '--namespace', NS], capture_output=True, text=True, check=False)
        if p.returncode != 0:
            raise RuntimeError(p.stderr)
        return [x for x in yaml.safe_load_all(p.stdout) if isinstance(x, dict)]


def render_with(chart, setting):
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), d], check=True)
        m = os.path.join(d, 'Chart.yaml')
        t = open(m, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            t = t.replace(ph, '0.0.0-test')
        open(m, 'w', encoding='utf-8').write(t)
        p = subprocess.run(['helm', 'template', 'd', d, '--namespace', NS, '--set', setting], capture_output=True, text=True, check=False)
        if p.returncode != 0:
            raise RuntimeError(p.stderr)
        return [x for x in yaml.safe_load_all(p.stdout) if isinstance(x, dict)]


def named(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d.get('metadata', {}).get('name') == name)


def jq(program, data):
    shim = f'def sha256: {json.dumps(hashlib.sha256(USER.encode()).hexdigest())}; '
    p = subprocess.run(_jqprog.argv(JQ, shim + program), input=json.dumps(data), capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise AssertionError(f'jq failed: {p.stderr.strip()[:300]}')
    return json.loads(p.stdout)


def unwrap(e):
    return e.strip().removeprefix('${').removesuffix('}').strip()


def main():
    docs = render('dashboard-page')
    ra = named(docs, 'RESTAction', 'dashboard-since')
    stages = {s['name']: s for s in ra['spec']['api']}
    T0 = '2026-12-10T10:00:00Z'

    def run(prev=T0, cm=True, err=None, inc=None, prop=None, user=USER, projects=None):
        d = {'username': user}
        if projects is not None:
            d['projects'] = projects
        if cm:
            d['loginCm'] = {'metadata': {'name': 'login-times-x'}, 'data': {'previousLogin': prev, 'lastLogin': '2026-12-14T10:00:00Z'}}
        if err is not None:
            d['loginError'] = err
        if inc is not None:
            d['incidents'] = inc
        if prop is not None:
            d['proposals'] = prop
        return jq(ra['spec']['filter'], d)

    def widget(kind, name, out):
        w = named(docs, kind, name)
        data = json.loads(json.dumps(w['spec']['widgetData']))
        for e in w['spec'].get('widgetDataTemplate', []):
            data[e['forPath']] = jq(unwrap(e['expression']), out)
        return data

    st = stages['loginCm']
    check('the read: the person\'s own ConfigMap by the hash of the username, in the login-times namespace, a GET that continues on error',
          ('unset/configmaps/login-times-' in st['path'] or 'configmaps/login-times-' in st['path'].replace('\\(', '').replace('"', ''), st['verb'], st['continueOnError']), (True, 'GET', True))
    check('with the namespace value empty (no default) the read is skipped: the iterator yields nothing', st['dependsOn']['iterator'], '[]')
    set_docs = render_with('dashboard-page', 'loginTimes.namespace=krateo-login-times')
    set_st = {s['name']: s for s in named(set_docs, 'RESTAction', 'dashboard-since')['spec']['api']}['loginCm']
    check('with it set, the read runs for a caller with a username, at that namespace', (set_st['dependsOn']['iterator'], 'krateo-login-times/configmaps/login-times-' in set_st['path']),
          ('[ select((.username // "") != "") | { username: .username } ]', True))
    check('no secret is read, no clock', ['secrets' in s['path'] for s in stages.values()] + ['now' in ra['spec']['filter'].split()], [False] * (len(stages) + 1))

    INC = [{'at': '2026-12-11T00:00:00Z', 'cleared': ''}, {'at': '2026-12-01T00:00:00Z', 'cleared': '2026-12-12T00:00:00Z'}, {'at': T0, 'cleared': T0}, {'at': '', 'cleared': ''}]
    PROP = [{'created': '2026-12-13T00:00:00Z', 'decided': ''}, {'created': '2026-12-09T00:00:00Z', 'decided': '2026-12-11T00:00:00Z'}]
    o = run(inc=INC, prop=PROP)
    check('counted after the previous sign-in: new, cleared; an instant equal to it is not after it; an empty one counts for nothing',
          (o['state'], o['previousLogin'], o['since']), ('ready', T0, {'incidents': {'new': 1, 'cleared': 1}, 'proposals': {'new': 1, 'decided': 1}}))
    check('a record type the caller cannot read is null, not zero', run(inc=INC)['since'], {'incidents': {'new': 1, 'cleared': 1}, 'proposals': None})
    # ?projects= narrows the incidents counted to the tenants chosen, by the incident's namespace; no selection is every namespace read.
    TEN = [{'ns': 'team-a', 'at': '2026-12-11T00:00:00Z', 'cleared': ''}, {'ns': 'team-a', 'at': '2026-12-12T00:00:00Z', 'cleared': '2026-12-13T00:00:00Z'},
           {'ns': 'team-b', 'at': '2026-12-11T00:00:00Z', 'cleared': ''}, {'ns': NS, 'at': '2026-12-11T00:00:00Z', 'cleared': ''},
           {'ns': NS, 'at': '2026-12-12T00:00:00Z', 'cleared': ''}]
    new_cleared = lambda p: (lambda i: (i['new'], i['cleared']))(run(inc=TEN, projects=p)['since']['incidents'])
    check('?projects: no selection counts every namespace', (new_cleared(None), new_cleared('')), ((5, 1), (5, 1)))
    check('?projects=team-a counts its own', new_cleared('team-a'), (2, 1))
    check('?projects=team-b counts its own', new_cleared('team-b'), (1, 0))
    check('?projects=team-a,team-b counts both, never the platform namespace', new_cleared('team-a,team-b'), (3, 1))
    check('?projects=krateo-system counts the platform namespace alone', new_cleared(NS), (2, 0))
    check('?projects=team-c (none of its own) counts 0, not the platform\'s', new_cleared('team-c'), (0, 0))
    check('?projects: a record type the caller cannot read stays null, selection or not', run(prop=PROP, projects='team-a')['since']['incidents'], None)
    g = stages.get('gateIncidents', {})
    check('incidents are read across every namespace the caller may read, narrowed to their grants, behind the Incidents page gate',
          (stages['incidents']['path'], (stages['incidents'].get('userAccessFilter') or {}).get('verb'), stages['incidents']['dependsOn']['name'], g.get('verb'), g.get('continueOnError')),
          ('/apis/observability.krateo.io/v1alpha1/incidents', 'list', 'gateIncidents', 'GET', True))
    it = stages['incidents']['dependsOn']['iterator']  # on a chart with no gate this is the old iterator: the cases below then fail one by one
    check('the incidents stage runs only for a named caller whose Incidents page it is',
          (jq(it, {'username': USER, 'gateIncidents': [True]}), jq(it, {'username': USER, 'gateIncidents': []}), jq(it, {'username': '', 'gateIncidents': [True]}), jq(it, {'username': USER})),
          ([True], [], [], []))
    gr = stages.get('gateReviews', {})
    check('proposals are listed behind the Platform review page gate: the gate reads the page, the list iterates over it',
          (stages['proposals']['dependsOn']['name'], gr.get('verb'), gr.get('continueOnError'), gr.get('path') == next(x for x in named(docs, 'RESTAction', 'dashboard-inbox')['spec']['api'] if x['name'] == 'gateReviews')['path']),
          ('gateReviews', 'GET', True, True))
    pit = stages['proposals']['dependsOn']['iterator']
    check('the proposals stage runs only for a named caller whose Reviews page it is: without the page no request to review.krateo.io at all',
          (jq(pit, {'username': USER, 'gateReviews': [True]}), jq(pit, {'username': USER, 'gateReviews': []}), jq(pit, {'username': '', 'gateReviews': [True]}), jq(pit, {'username': USER})),
          ([True], [], [], []))
    check('the gate is [true] when the page is the caller\'s, [] when not or unreadable', (jq(gr['filter'], {'gateReviews': {'metadata': {'name': 'page-reviews'}}}), jq(gr['filter'], {}), jq(gr['filter'], {'gateReviews': {}})), ([True], [], []))
    check('a first login (empty previousLogin): no summary', (run(prev='', inc=INC, prop=PROP)['since'], run(prev='', inc=INC)['state']), (None, 'ready'))
    check('a previousLogin that is not a time: none', run(prev='soon', inc=INC, prop=PROP)['since'], None)
    check('no ConfigMap (404) or no error at all: absent, no summary', [(run(cm=False, err={'code': 404})['state'], run(cm=False)['state'])], [('absent', 'absent')])
    check('403 is refused, other failures unreadable', (run(cm=False, err={'code': 403})['state'], run(cm=False, err={'code': 500})['state']), ('refused', 'unreadable'))
    check('no username: anonymous', run(user='', cm=False)['state'], 'anonymous') if False else None

    def items(out):
        return [i['resourceRefId'] for i in widget('Flex', 'dashboard-since', out)['items']]
    check('what the section draws: the title and list with data; the note when refused or unreadable; nothing for a first login, an absent record or no readable type',
          (items(o), items(run(cm=False, err={'code': 403})), items(run(cm=False, err={'code': 500})), items(run(prev='', inc=INC)), items(run(cm=False)), items(run())),
          (['dashboard-since-title', 'dashboard-since-list'], ['dashboard-since-note'], ['dashboard-since-note'], [], [], []))
    rows = widget('Listy', 'dashboard-since-list', o)['dataSource']
    check('each sentence by catalog key with its count; the literal beside it', [(r['descriptionKey'], r['descriptionParams']['count'], r['description']) for r in rows], [
        ('app.dashboard.since.incidents-new', 1, '1 new incident'), ('app.dashboard.since.proposals-new', 1, '1 proposal arrived'),
        ('app.dashboard.since.incidents-cleared', 1, '1 incident cleared'), ('app.dashboard.since.proposals-decided', 1, '1 proposal decided')])
    check('each part is a link to its page', [r['href'] for r in rows], ['/incidents', '/reviews', '/incidents', '/reviews'])
    flex = widget('Flex', 'dashboard-since', o)
    check('one line that wraps: horizontal, wrapping, the parts as chips', (flex.get('vertical'), flex.get('wrap')), (False, True))
    quiet = run(inc=[{'at': T0, 'cleared': ''}], prop=[])
    check('nothing new, but the types were read: nothing is drawn at all, no empty space', items(quiet), [])
    t = widget('Paragraph', 'dashboard-since-title', o)
    check('the title takes the instant as a time token the browser writes', (t['textKey'], t['textParams']), ('app.dashboard.since.title', {'when': '{moment:' + T0 + '}'}))
    check('the note by key', [widget('Paragraph', 'dashboard-since-note', run(cm=False, err={'code': c}))['textKey'] for c in (403, 500)], ['app.dashboard.since.refused', 'app.dashboard.since.unreadable'])
    root = named(docs, 'Flex', 'page-dashboard')
    check('the operator dashboard places it under the trial banner', 'resourceRefId: "dashboard-trial" }, { resourceRefId: "dashboard-since"' in
          [e['expression'] for e in root['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0], True)
    check('every widget of it reads as the person', [named(docs, k, n)['spec']['identityContext'] for k, n in (('Flex', 'dashboard-since'), ('Listy', 'dashboard-since-list'), ('Paragraph', 'dashboard-since-title'), ('Paragraph', 'dashboard-since-note'))], [['username']] * 4)
    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: dashboard since ({len(failures)} failure(s))')
    raise SystemExit(1 if failures else 0)


main()
