#!/usr/bin/env python3
"""The dashboard's "Since your previous sign-in" line (read-only), over the chart's OWN jq.

One answer for everybody with the same rights: per series how many events each UTC day has, and with the extra `sessionDay` the times of that day and the number after it. The
time of the previous sign-in is held by the browser, which counts (`widgetData.sessionPick`, frontend); this test counts as the browser does and compares with counting the full
list. Checks the reads (no name of the caller anywhere), the series (boundaries, offsets, fractions, a series the caller cannot read is absent), the measurement switch and the widgets.

Usage: test-dashboard-since.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import datetime
import json
import os
import random
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'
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


def named(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d.get('metadata', {}).get('name') == name)


def jq(program, data):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise AssertionError(f'jq failed: {p.stderr.strip()[:300]}')
    return json.loads(p.stdout)


DAY = 86400000


def utc_day(ms):
    return datetime.datetime.fromtimestamp(ms // 1000, datetime.timezone.utc).strftime('%Y-%m-%d')


def iso(ms, offset=0):
    """RFC 3339 of an instant, with milliseconds when it has them, written `offset` minutes east of UTC."""
    t = datetime.datetime.fromtimestamp(ms // 1000, datetime.timezone(datetime.timedelta(minutes=offset)))
    frac = f'.{ms % 1000:03d}' if ms % 1000 else ''
    zone = 'Z' if offset == 0 else f"{'+' if offset > 0 else '-'}{abs(offset) // 60:02d}:{abs(offset) % 60:02d}"
    return t.strftime('%Y-%m-%dT%H:%M:%S') + frac + zone


def ms_of(text):
    return round(datetime.datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp() * 1000)


def browser_count(run_filter, key, value):
    """What the frontend's sessionPick does with the two answers, for the series `key` and the previous sign-in `value` (ms)."""
    first = run_filter(None)['series'].get(key)
    if first is None:
        return None
    day = utc_day(value)
    after = sum(n for d, n in first['days'].items() if d > day) - sum(n for d, n in first.get('minusDays', {}).items() if d > day)
    if first['days'].get(day, 0) + first.get('minusDays', {}).get(day, 0) == 0 and after > 0:
        return after
    part = run_filter(day)['series'][key]
    return part['later'] + sum(t > value for t in part['times']) - part.get('minusLater', 0) - sum(t > value for t in part.get('minus', []))


def unwrap(e):
    return e.strip().removeprefix('${').removesuffix('}').strip()


def main():
    docs = render('dashboard-page')
    ra = named(docs, 'RESTAction', 'dashboard-since')
    stages = {s['name']: s for s in ra['spec']['api']}
    T0 = '2026-12-10T10:00:00Z'

    def data(inc=None, prop=None, projects=None, tg=None, cps=None, shared=None, day=None, al=None):
        d = {}
        for name, value in (('projects', projects), ('incidents', inc), ('proposals', prop), ('targets', tg), ('allCompositions', cps), ('sharedCompositions', shared), ('sessionDay', day), ('alerts', al)):
            if value is not None:
                d[name] = value
        return d

    def run(**kw):
        return jq(ra['spec']['filter'], data(**kw))['series']

    def since(value=T0, **kw):
        """Per series the count since `value`, as the browser counts it."""
        v = ms_of(value)
        return {k: browser_count(lambda day: jq(ra['spec']['filter'], data(day=day, **kw)), k, v) for k in run(**kw)}

    check('no sign-in ConfigMap is read, no secret, no clock, and nothing of who the caller is',
          ('loginCm' in stages, any('secrets' in s['path'] for s in stages.values()), 'now' in ra['spec']['filter'].split(), 'username' in yaml.safe_dump(ra['spec'])), (False, False, False, False))

    INC = [{'ns': 'a', 'at': '2026-12-11T00:00:00Z', 'cleared': ''}, {'ns': 'a', 'at': '2026-12-01T00:00:00Z', 'cleared': '2026-12-12T00:00:00Z'},
           {'ns': 'a', 'at': T0, 'cleared': T0}, {'ns': 'a', 'at': 'soon', 'cleared': ''}]
    PROP = [{'created': '2026-12-13T00:00:00Z', 'decided': ''}, {'created': '2026-12-09T00:00:00Z', 'decided': '2026-12-11T00:00:00Z'}]
    check('counted after the previous sign-in: new, cleared; an instant equal to it is not after it; an empty or unreadable time counts for nothing',
          since(inc=INC, prop=PROP), {'incidents-new': 1, 'incidents-cleared': 1, 'proposals-new': 1, 'proposals-decided': 1})
    check('a series the caller cannot read is absent, not zero', sorted(run(inc=INC)), ['incidents-cleared', 'incidents-new'])
    check('the answer without a day: events per UTC day', run(inc=INC)['incidents-new'], {'days': {'2026-12-01': 1, '2026-12-10': 1, '2026-12-11': 1}})
    check('the answer of a day: the times of that day and the number after it', run(inc=INC, day='2026-12-10')['incidents-new'], {'times': [ms_of(T0)], 'later': 1})
    check('a day that is not a day is no day', run(inc=INC, day='yesterday')['incidents-new'], run(inc=INC)['incidents-new'])
    check('an offset and a fraction are the same instant in UTC', run(inc=[{'ns': 'a', 'at': '2026-12-11T00:30:00.25+02:00', 'cleared': ''}, {'ns': 'a', 'at': '2026-12-09T20:00:00-05:30', 'cleared': ''}], day='2026-12-10')['incidents-new'],
          {'times': [ms_of('2026-12-10T01:30:00Z'), ms_of('2026-12-10T22:30:00.250Z')], 'later': 0})

    TEN = [{'ns': ns, 'at': '2026-12-11T00:00:00Z', 'cleared': ''} for ns in ('team-a', 'team-a', 'team-b', NS, NS)]
    new = lambda p: since(inc=TEN, projects=p)['incidents-new']
    check('?projects narrows the incidents counted, no selection counts every namespace', [new(p) for p in (None, '', 'team-a', 'team-b', 'team-a,team-b', NS, 'team-c')], [5, 5, 2, 1, 3, 2, 0])

    TG = [{'conn': 'Down', 'since': '2026-12-11T00:00:00Z'}, {'conn': 'Down', 'since': '2026-12-01T00:00:00Z'}, {'conn': 'Healthy', 'since': '2026-12-12T00:00:00Z'}, {'conn': 'Down', 'since': ''}, {'conn': 'Down', 'since': T0}]
    check('a cluster Down now whose Ready last changed after the previous sign-in counts', since(tg=TG), {'clusters-down': 1})
    comp = lambda ns, first, ready, ltt, **k: {'name': 'c', 'ns': ns, 'st': ({'firstReadyTime': first} if first else {}), 'conditions': [{'type': 'Ready', 'status': ready, 'lastTransitionTime': ltt}], **k}  # noqa: E731
    CPS = [comp('team-a', '2026-12-01T00:00:00Z', 'True', '2026-12-12T00:00:00Z'),
           comp('team-a', '2026-12-11T00:00:00Z', 'True', '2026-12-12T00:00:00Z'),
           comp('team-a', '', 'True', '2026-12-12T00:00:00Z'),
           comp('team-b', '2026-12-01T00:00:00Z', 'False', '2026-12-12T00:00:00Z'),
           comp('team-b', '2026-12-01T00:00:00Z', 'True', '2026-12-05T00:00:00Z'),
           comp('team-b', '2026-12-01T00:00:00Z', 'True', '2026-12-13T00:00:00Z'),
           comp('team-b', '2026-12-12T00:00:00Z', 'True', '2026-12-12T00:00:00Z')]
    check('"ready again": a first Ready on or before the previous sign-in and a Ready=True that last changed after it', since(cps=CPS), {'compositions-ready': 2})
    ONE = comp('team-a', '2026-12-01T00:00:00Z', 'True', '2026-12-12T00:00:00Z', kind='Widget', name='mine')
    check('a composition shared by name counts for a caller who may not list; counted once when both reach it', (since(cps=[], shared=[ONE]), since(shared=[ONE]), since(cps=[ONE], shared=[ONE]), since(cps=[])),
          ({'compositions-ready': 1}, {'compositions-ready': 1}, {'compositions-ready': 1}, {'compositions-ready': 0}))
    check('?projects narrows the compositions counted', (since(cps=CPS, projects='team-a'), since(cps=CPS, projects='team-b')), ({'compositions-ready': 1}, {'compositions-ready': 1}))
    check('nothing read at all: no series', run(), {})

    # THE SPLIT EQUALS THE FULL LIST, 1,000 random cases over this filter: times around midnight UTC and over weeks, written with offsets and fractions, the sign-in on and next to them.
    rnd = random.Random(20261226)
    start = ms_of('2026-11-01T00:00:00Z')
    moment = lambda: start + rnd.randrange(20) * DAY + rnd.choice([0, 1, DAY - 1, rnd.randrange(DAY), rnd.randrange(DAY)])  # noqa: E731
    written = lambda ms: iso(ms, rnd.choice([0, 0, 60, 120, -330, 840]))  # noqa: E731
    cases, day_reads, lines = 0, 0, 0
    for i in range(1000):
        recs = [sorted([moment(), moment()]) for _ in range(rnd.randrange(30))]
        recs = [r for r in recs if r[0] < r[1]]
        flat = [t for r in recs for t in r]
        value = rnd.choice(flat) + rnd.choice([-1, 0, 1]) if flat and rnd.randrange(2) else moment()
        if i % 2 == 0:
            kw = {'cps': [comp('a', written(a), 'True', written(b), name=str(n)) for n, (a, b) in enumerate(recs)]}
            key, want = 'compositions-ready', sum(a <= value < b for a, b in recs)
        else:
            kw = {'inc': [{'ns': 'a', 'at': written(a), 'cleared': written(b)} for a, b in recs]}
            key, want = rnd.choice([('incidents-new', sum(a > value for a, _ in recs)), ('incidents-cleared', sum(b > value for _, b in recs))])
        asked = []

        def answer(day, kw=kw, asked=asked):
            asked.append(day)
            return jq(ra['spec']['filter'], data(day=day, **kw))

        got = browser_count(answer, key, value)
        check(f'random case {i} ({key}, previous sign-in {iso(value)})', got, want)
        cases, day_reads, lines = cases + 1, day_reads + (len(asked) > 1), lines + (want > 0)
    check('the random cases ran, and cover both reads and both outcomes', (cases, 100 < day_reads < 900, 100 < lines < 950), (1000, True, True))
    print(f'random cases: {cases}, with a day read: {day_reads}, with a count above 0: {lines}')

    gc = stages.get('gateClusters', {})
    tit = stages['targets']['dependsOn']['iterator']
    check('clusters are read behind the Clusters page gate, as the caller, narrowed to their grants',
          (gc.get('verb'), gc.get('continueOnError'), gc.get('path') == next(x for x in named(docs, 'RESTAction', 'dashboard-inbox')['spec']['api'] if x['name'] == 'gateClusters')['path'], stages['targets']['path'], (stages['targets'].get('userAccessFilter') or {}).get('verb'),
           jq(tit, {'gateClusters': [True]}), jq(tit, {'gateClusters': []})),
          ('GET', True, True, '/apis/core.krateo.io/v1alpha1/kubernetestargets', 'list', [True], []))
    check('the compositions are the shared two stages: the kinds, then one cached list of them as the caller',
          (stages['crds']['path'], stages['allCompositions']['dependsOn']['name'], (stages['allCompositions'].get('userAccessFilter') or {}).get('verb')), ('/apis/core.krateo.io/v1alpha1/compositiondefinitions', 'crds', 'list'))
    g = stages.get('gateIncidents', {})
    check('incidents are read across every namespace the caller may read, narrowed to their grants, behind the Incidents page gate',
          (stages['incidents']['path'], (stages['incidents'].get('userAccessFilter') or {}).get('verb'), stages['incidents']['dependsOn']['name'], g.get('verb'), g.get('continueOnError')),
          ('/apis/observability.krateo.io/v1alpha1/incidents', 'list', 'gateIncidents', 'GET', True))
    it = stages['incidents']['dependsOn']['iterator']
    check('the incidents stage runs only for a caller whose Incidents page it is', (jq(it, {'gateIncidents': [True]}), jq(it, {'gateIncidents': []}), jq(it, {})), ([True], [], []))
    gr = stages.get('gateReviews', {})
    check('proposals are listed behind the Platform review page gate: the gate reads the page, the list iterates over it',
          (stages['proposals']['dependsOn']['name'], gr.get('verb'), gr.get('continueOnError'), gr.get('path') == next(x for x in named(docs, 'RESTAction', 'dashboard-inbox')['spec']['api'] if x['name'] == 'gateReviews')['path']),
          ('gateReviews', 'GET', True, True))
    pit = stages['proposals']['dependsOn']['iterator']
    check('the proposals stage runs only for a caller whose Reviews page it is: without the page no request to review.krateo.io at all',
          (jq(pit, {'gateReviews': [True]}), jq(pit, {'gateReviews': []}), jq(pit, {})), ([True], [], []))
    check('the gate is [true] when the page is the caller\'s, [] when not or unreadable', (jq(gr['filter'], {'gateReviews': {'metadata': {'name': 'page-reviews'}}}), jq(gr['filter'], {}), jq(gr['filter'], {'gateReviews': {}})), ([True], [], []))

    def widget(kind, name, out):
        w = named(docs, kind, name)
        d = json.loads(json.dumps(w['spec']['widgetData']))
        for e in w['spec'].get('widgetDataTemplate', []):
            d[e['forPath']] = jq(unwrap(e['expression']), out)
        return d

    AL = [{'ns': 'team-a', 'created': '2026-12-01T00:00:00Z', 'ok': '2026-12-12T00:00:00Z'}, {'ns': 'team-b', 'created': '2026-12-01T00:00:00Z', 'ok': '2026-12-02T00:00:00Z'},
          {'ns': 'team-a', 'created': '2026-12-11T00:00:00Z', 'ok': '2026-12-12T00:00:00Z'}, {'ns': 'team-a', 'created': '2026-12-01T00:00:00Z', 'ok': ''}]
    check('alerts OK again: there before the sign-in and OK since after it; not one OK since before, one made after it, nor one that is not OK',
          (since(al=AL), since(al=AL, projects='team-b'), since(al=[])), ({'alerts-ok': 1}, {'alerts-ok': 0}, {'alerts-ok': 0}))
    ast = lambda state, **ann: jq(stages['alerts']['filter'], {'alerts': {'items': [{'metadata': {'namespace': 'a', 'creationTimestamp': T0, 'annotations': ann}, 'status': {'state': state, 'stateSince': T0}}]}})[0]['ok']  # noqa: E731
    check('an alert is OK by its state, and a paused one is not', (ast('OK'), ast('ALERT'), ast('OK', **{'krateo.io/paused': 'true'})), (T0, '', ''))
    ag = stages['gateAlerts']
    check('alerts are listed behind the Alerts page gate, the inbox\'s own', (stages['alerts']['dependsOn']['name'], ag['path'] == next(x for x in named(docs, 'RESTAction', 'dashboard-inbox')['spec']['api'] if x['name'] == 'gateAlerts')['path']), ('gateAlerts', True))
    out = jq(ra['spec']['filter'], data(inc=INC, prop=PROP, tg=TG, cps=CPS, al=AL))
    listy = widget('Listy', 'dashboard-since-list', out)
    check('each sentence by catalog key, in order, each a link to its page', [(r['descriptionKey'], r['href']) for r in listy['dataSource']], [
        ('app.dashboard.since.incidents-new', '/incidents'), ('app.dashboard.since.proposals-new', '/reviews'), ('app.dashboard.since.incidents-cleared', '/incidents'),
        ('app.dashboard.since.alerts-ok-again', '/alerts'), ('app.dashboard.since.proposals-decided', '/reviews'), ('app.dashboard.since.clusters-went-down', '/clusters'), ('app.dashboard.since.compositions-ready-again', '/compositions')])
    check('each line has its entry for the browser: same series, the count written into the line, the line removed at 0',
          [(e['value'], e['key'], e['into'], e['removeWhenZero'], sorted(k for k in e if k.endswith(('ays', 'imes')))) for e in listy['sessionPick']],
          [('previousLogin', k, f'dataSource.{n}.descriptionParams.count', f'dataSource.{n}', ['days', 'minusDays'] if k in ('compositions-ready', 'alerts-ok') else ['days'])
           for n, k in enumerate(['incidents-new', 'proposals-new', 'incidents-cleared', 'alerts-ok', 'proposals-decided', 'clusters-down', 'compositions-ready'])])
    some = widget('Listy', 'dashboard-since-list', jq(ra['spec']['filter'], data(tg=TG)))
    check('a series that was not read has no line and no entry', ([r['href'] for r in some['dataSource']], [e['key'] for e in some['sessionPick']]), (['/clusters'], ['clusters-down']))
    flex = named(docs, 'Flex', 'dashboard-since')['spec']
    check('the box is decided by the list alone and draws nothing without it; no read of its own',
          (flex['widgetData']['hideWhenEmpty'], flex['widgetData']['hideWhenEmptyDecidedBy'], [i['resourceRefId'] for i in flex['widgetData']['items']], 'apiRef' in flex, listy.get('hideWhenEmpty')),
          (True, ['dashboard-since-list'], ['dashboard-since-title', 'dashboard-since-list'], False, True))
    check('one line that wraps', (flex['widgetData']['vertical'], flex['widgetData']['wrap']), (False, True))
    t = named(docs, 'Paragraph', 'dashboard-since-title')['spec']
    check('the title is static and takes the moment from the session', (t['widgetData']['textKey'], t['widgetData']['sessionPick'], 'apiRef' in t),
          ('app.dashboard.since.title', [{'value': 'previousLogin', 'into': 'textParams.when', 'format': '{moment:{value}}'}], False))
    l = named(docs, 'Listy', 'dashboard-since-list')['spec']
    check('the list asks for the day and reads nothing of who the caller is', ('sessionDay' in l['keyExtras'], 'identityContext' in l), (True, False))
    root = named(docs, 'Flex', 'page-dashboard')
    check('the operator dashboard places it under the trial banner', 'resourceRefId: "dashboard-trial" }, { resourceRefId: "dashboard-ai-budget-slot" }, { resourceRefId: "dashboard-since"' in
          [e['expression'] for e in root['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0], True)
    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: dashboard since ({len(failures)} failure(s))')
    raise SystemExit(1 if failures else 0)


main()
