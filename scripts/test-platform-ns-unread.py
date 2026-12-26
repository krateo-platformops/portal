#!/usr/bin/env python3
"""A failed read of the platform's namespaces is not a quiet list, on the four pages that list rows.

With tenancy.tenantsBy=label the platform's namespaces are read by two steps (tenancy.platformStage: platformCrds, platformNs). When one fails, `~platform`
in ?projects= cannot be resolved: the rows of the unlabelled platform namespaces would silently be left out and the page would say "none". So the page reads
it as a failed read (its existing read error) when ~platform is chosen. Per page, three cases:
  - ~platform chosen, the read refused (403) or failed (500): the page says it could not be read (and why);
  - ~platform chosen, the read WORKED and found nothing (platformNs empty): as before, no error (control);
  - the read failed but ~platform is not chosen: no error, the selection never needed it (control).
Pages: compositions-list, obs-alerts, incidents-list, obs-reconciliation. Usage: test-platform-ns-unread.py. Exit code = number of failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import yaml
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart, *sets):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, chart)
        shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1').replace('APP_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', chart, dst] + [a for s in sets for a in ('--set', s)], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[:300])
    return [d for d in yaml.safe_load_all(done.stdout) if isinstance(d, dict)]


def filter_of(chart, name, mode='label'):
    [ra] = [d for d in render(chart, 'tenancy.tenantsBy=' + mode) if d['kind'] == 'RESTAction' and d['metadata']['name'] == name]
    return ra['spec']['filter']


def jq(program, data):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:300])
    return json.loads(p.stdout)


REFUSED = {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}
FAILED = [{'code': 500, 'reason': 'InternalError', 'message': 'boom'}]
# page -> (chart, RESTAction, a function from (output) to the "could not be read" value)
PAGES = (('compositions-list', 'portal', lambda o: o['readError']),
         ('obs-alerts', 'alerts-page', lambda o: (o['failed'], o['readError'])),
         ('incidents-list', 'incidents-page', lambda o: (o['failed'], o['readError'])),
         ('obs-reconciliation', 'observability-page', lambda o: (o['listError'], o['readError'])))

for name, chart, view in PAGES:
    program = filter_of(chart, name)
    for label, extra, want_read in (
            ('~platform, platformNs refused', {'projects': '~platform', 'platformNsError': REFUSED}, True),
            ('~platform with shop, platformCrds failed', {'projects': 'shop,~platform', 'platformCrdsError': FAILED}, True),
            ('~platform, the read worked and found nothing (control)', {'projects': '~platform', 'platformNs': []}, False),
            ('the read failed, ~platform not chosen (control)', {'projects': 'shop', 'platformNsError': REFUSED}, False),
            ('the read failed, no selection (control)', {'platformNsError': REFUSED}, False)):
        out = view(jq(program, dict(extra)))
        flag = out[0] if isinstance(out, tuple) else None
        cause = out[1] if isinstance(out, tuple) else out
        if name == 'obs-alerts' or name == 'incidents-list':
            check(f'{name}, {label}: failed flag', flag, want_read)
        elif name == 'obs-reconciliation':
            check(f'{name}, {label}: list error flag', flag, want_read)
        check(f'{name}, {label}: the cause is told', cause != '', want_read)
        if want_read and 'refused' in label:
            check(f'{name}, {label}: says access was denied', cause, 'access was denied')

    # Without the label mode the two steps do not exist: an address that names them is not believed (they are no request extra).
    plain = filter_of(chart, name, 'namespace')
    out = view(jq(plain, {'projects': '~platform', 'platformNsError': REFUSED}))
    check(f'{name}, label mode off: ~platform with an error in the address is not a failed read', (out[0] if isinstance(out, tuple) else out) in ('', False), True)

# --- the Dashboard says it ONCE, under the page header (key app.dashboard.platform-namespaces.unread), from the root's own read, whatever panels are hidden -------------------
docs = render('dashboard-page', 'tenancy.tenantsBy=label')
docs_plain = render('dashboard-page', 'tenancy.tenantsBy=namespace')


def flag_expr(program):
    """The platformUnread expression of a filter, alone (some filters load jq modules this test does not have)."""
    m = re.search(r'platformUnread: (.*?),\n', program)
    return m.group(1)


def ra_filter(d, name):
    [ra] = [x for x in d if x['kind'] == 'RESTAction' and x['metadata']['name'] == name]
    return ra['spec']['filter']


for label, extra, want in (('~platform, platformNs refused', {'projects': '~platform', 'platformNsError': REFUSED}, True),
                           ('~platform, platformCrds failed', {'projects': '~platform', 'platformCrdsError': FAILED}, True),
                           ('~platform, the read worked and found nothing (control)', {'projects': '~platform', 'platformNs': []}, False),
                           ('the read failed, ~platform not chosen (control)', {'projects': 'shop', 'platformNsError': REFUSED}, False)):
    check(f'dashboard-layout, {label}: platformUnread', jq(flag_expr(ra_filter(docs, 'dashboard-layout')), dict(extra)), want)
    check(f'dashboard-inbox, {label}: platformUnread (the closing line leaves the compositions out)', jq(flag_expr(ra_filter(docs, 'dashboard-inbox')), dict(extra)), want)
check('dashboard-layout, label mode off: an address that names the errors is not believed', jq(flag_expr(ra_filter(docs_plain, 'dashboard-layout')), {'projects': '~platform', 'platformNsError': REFUSED}), False)

[root] = [x for x in docs if x['kind'] == 'Flex' and x['metadata']['name'] == 'page-dashboard']
items_expr = [e for e in root['spec']['widgetDataTemplate'] if e['forPath'] == 'items'][0]['expression'].strip()[2:-1]
ids = lambda data: [i['resourceRefId'] for i in jq(items_expr, data)]  # noqa: E731
HEADERS = ('dashboard-first-visit-header', 'dashboard-returning-header', 'dashboard-first-composition-header', 'dashboard-page-header')
VISIBLE = {'sections': [], 'raw': None}
for branch, data in (('first visit', {'firstVisit': True}), ('returning page', {'owned': 2, 'isAdmin': False}), ('operator page', {'isAdmin': True, 'owned': 0})):
    on = ids(dict(data, platformUnread=True))
    off = ids(dict(data, platformUnread=False))
    check(f'{branch}: the sentence stands once, directly under the header', (on.count('dashboard-platform-unread'), on[0] in HEADERS, on[1]), (1, True, 'dashboard-platform-unread'))
    check(f'{branch}: and is not there when nothing was unread (control)', 'dashboard-platform-unread' in off, False)
check('the root declares the paragraph', 'dashboard-platform-unread' in [r['id'] for r in root['spec']['resourcesRefs']['items']], True)
# the three panels no longer carry one each
for widget in ('dashboard-footer', 'dashboard-since', 'dashboard-recent'):
    [w] = [x for x in docs if x['metadata']['name'] == widget and x['kind'] in ('Flex', 'Card')]
    check(f'{widget}: no sentence of its own', [r['id'] for r in w['spec']['resourcesRefs']['items'] if 'platform-unread' in r['id']], [])
[pw] = [x for x in docs if x['kind'] == 'Paragraph' and x['metadata']['name'] == 'dashboard-platform-unread']
check('dashboard-platform-unread: one keyed small warning sentence', (pw['spec']['widgetData']['textKey'], pw['spec']['widgetData']['type'], pw['spec']['widgetData']['size'], pw['spec']['widgetData']['text']),
      ('app.dashboard.platform-namespaces.unread', 'warning', 'small', 'Some platform namespaces couldn\u2019t be read, so entries may be missing.'))
check('no Paragraph of a panel is left over', sorted(x['metadata']['name'] for x in docs if x['kind'] == 'Paragraph' and 'platform-unread' in x['metadata']['name']), ['dashboard-platform-unread'])

# WHAT WAS NOT READ IS NEVER SHOWN AS 0: the compositions stat tile and the health card say "could not be read" while the platform's namespaces were not read.
[strip] = [x for x in docs if x['kind'] == 'Listy' and x['metadata']['name'] == 'dashboard-strip']
strip_expr = [e for e in strip['spec']['widgetDataTemplate'] if e['forPath'] == 'dataSource'][0]['expression'].strip()[2:-1]
cmp_src = {'key': 'compositions', 'inView': True, 'failed': False, 'filterHref': '/dashboard?source=compositions'}
inc_src = {'key': 'incidents', 'inView': True, 'failed': False, 'filterHref': '/dashboard?source=incidents'}
CMP_KEY = 'app.dashboard.strip.title-compositions'
# A strip with the Compositions tile ALONE is left out (the health card beside it says the same), so the tile is read beside a second source, picked by its title key.
cmp_data = {'sources': [inc_src, cmp_src], 'incidents': {'open': 0, 'alerts': 0}, 'compositions': {'notReady': 0, 'total': 0, 'notReadyTone': ''}}
tile_of = lambda data: [t for t in jq(strip_expr, data) if t['titleKey'] == CMP_KEY][0]  # noqa: E731
tile_read = tile_of(dict(cmp_data, platformUnread=False))
tile_unread = tile_of(dict(cmp_data, platformUnread=True))
# Compositions ALONE: no strip at all, and the sentence is not lost: the health card beside it says it could not be read (checked below with the card's own expressions).
alone = {'sources': [cmp_src], 'compositions': {'notReady': 0, 'total': 0, 'notReadyTone': ''}}
check('Compositions alone, read or unread: no strip', (jq(strip_expr, dict(alone, platformUnread=False)), jq(strip_expr, dict(alone, platformUnread=True))), ([], []))
check('with a second source the Compositions tile stays (control)', len(jq(strip_expr, dict(cmp_data, platformUnread=True))), 2)
[health] = [x for x in docs if x['kind'] == 'Card' and x['metadata']['name'] == 'dashboard-health']
hx = {e['forPath']: e['expression'].strip()[2:-1] for e in health['spec']['widgetDataTemplate']}
hdata = {'health': {'summary': '2 in total', 'summaryKey': 'app.dashboard.health.summary', 'summaryParams': {'total': 2}, 'tiles': [{'title': 'Ready'}]}}
check('health card, read: its own summary beside the title (control)', (jq(hx['extraKey'], dict(hdata, platformUnread=False)), jq(hx['extra'], dict(hdata, platformUnread=False))), ('app.dashboard.health.summary', '2 in total'))
check('health card, unread: no summary beside the title', (jq(hx['extraKey'], dict(hdata, platformUnread=True)), jq(hx['extra'], dict(hdata, platformUnread=True))), ('', ''))
# The body: read = the tiles list (also when it is empty: the list as before), unread = ONE paragraph with the sentence and NO list widget at all.
body_read = [i['resourceRefId'] for i in jq(hx['items'], dict(hdata, platformUnread=False))]
body_read_empty = [i['resourceRefId'] for i in jq(hx['items'], {'health': {'tiles': []}, 'platformUnread': False})]
body_unread = [i['resourceRefId'] for i in jq(hx['items'], dict(hdata, platformUnread=True))]
check('health card body: read = the list (also read and empty, control), unread = the sentence and no list', (body_read, body_read_empty, body_unread), (['dashboard-health-tiles'], ['dashboard-health-tiles'], ['dashboard-health-unread']))
check('Compositions alone and unread: no strip, and the health card shows the could-not-be-read sentence instead of its list', (jq(strip_expr, dict(alone, platformUnread=True)), body_unread), ([], ['dashboard-health-unread']))
[unread_p] = [x for x in docs if x['kind'] == 'Paragraph' and x['metadata']['name'] == 'dashboard-health-unread']
check('health card sentence: its own full-sentence key (the tile keeps its fragment), small, declared by the card', (unread_p['spec']['widgetData']['textKey'], unread_p['spec']['widgetData']['size'], 'dashboard-health-unread' in [r['id'] for r in health['spec']['resourcesRefs']['items']], 'paragraphs' in health['spec']['widgetData']['allowedResources']), ('app.dashboard.health.unread', 'small', True, True))
[tiles] = [x for x in docs if x['kind'] == 'Listy' and x['metadata']['name'] == 'dashboard-health-tiles']
tx = [e['expression'].strip()[2:-1] for e in tiles['spec']['widgetDataTemplate'] if e['forPath'] == 'dataSource'][0]
check('health tiles: shown when read (control), none while unread', (len(jq(tx, dict(hdata, platformUnread=False))), len(jq(tx, dict(hdata, platformUnread=True)))), (1, 0))

# THE CLOSING LINE speaks only for what was read: with the platform namespaces unread, no clause about compositions ("no compositions yet", Ready, drifting, paused, blueprints).
needs = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm', 'dashboard-page', 'templates', '_needs.tpl')).read()
m = re.search(r'def needsQuiet:.*?(?=\ndef needsBlock)', needs, re.S).group(0)
helpers = ' '.join(re.search(rf'^def {n}\(.*?;$', needs, re.M).group(0) for n in ('nd_n', 'nd_yn'))
quiet_src = helpers + ' ' + m
base = {'sources': [{'key': 'compositions', 'inView': True, 'failed': False, 'items': 0}, {'key': 'incidents', 'inView': True, 'failed': False, 'items': 0}],
        'compositions': {'total': 0, 'ready': 0, 'drift': 0, 'paused': 0, 'blueprintsReady': 0}, 'incidents': {'open': 0}, 'needs': {'count': 0}}
read_ok = jq(quiet_src + ' needsQuiet', dict(base, platformUnread=False))
unread = jq(quiet_src + ' needsQuiet', dict(base, platformUnread=True))
check('the closing line, platform read: says there are no compositions yet', 'no compositions yet' in read_ok['text'], True)
check('the closing line, platform namespaces unread: says nothing about compositions', ('composition' in unread['text']), False)
check('the closing line, platform namespaces unread: still says what was read (no open incident)', 'no open incident' in unread['text'], True)

# --- the guide: compositions of platform namespaces never count as the person's own on a guess ----------------------------------------------------------------------
gprog, gplain = ra_filter(docs, 'dashboard-guide'), ra_filter(docs_plain, 'dashboard-guide')
def gexpr(prog):
    """The compositionsFailed expression, with the read-failure definitions (portal.readFailureDefs, one `def` per line) the filter opens with: it calls notServed/1."""
    defs = re.findall(r'^[ \t]*(def (?:readCauseKind|readCause|readCauseSlug|errCause|notServed)\b.*;)[ \t]*$', prog, re.M)
    check('the filter carries the read-failure definitions the expression calls', len(defs) >= 5, True)
    return '\n'.join(defs) + '\n' + re.search(r'compositionsFailed: (.*?),\n', prog).group(1)

for label, prog, data, want in (('the platform namespaces refused', gprog, {'platformNsError': REFUSED}, True),
                                ('the platform CRD list failed', gprog, {'platformCrdsError': FAILED}, True),
                                ('the read worked and found nothing (control)', gprog, {'platformNs': []}, False),
                                ('no error at all (control)', gprog, {}, False),
                                ('label mode off: an address that names the error is not believed', gplain, {'platformNsError': REFUSED}, False),
                                ('the compositions read failed, as before', gprog, {'crdsError': REFUSED}, True)):
    check(f'dashboard-guide, {label}: compositionsFailed (the guide cards stay out)', jq(gexpr(prog), data), want)

print(f'{"FAILED" if failures else "ok"}: platform namespaces unread ({len(failures)} failure(s))')
for f in failures:
    print('  ' + f)
sys.exit(len(failures))
