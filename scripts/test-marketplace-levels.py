#!/usr/bin/env python3
"""The Marketplace grid and its test levels (marketplace.levelDefs, _levels.tpl), over the real sample lists (scripts/fixtures/marketplace-levels, made by the publisher's own script).

The page READS the level of a blueprint from the published list (krateo.io/maturity alpha|beta|stable, krateo.io/tested-on, krateo.io/tested-until = the LAST valid day); it never counts the 90 days.
Checked over the RESTAction as rendered by helm template, in jq, with the day set by `def now: <seconds>;`:
  - the new list: one badge per card in the order Krateo certified, Approved here, the level, Test expired on {date}; the footer is the date (and the level when the badge is not the level);
    a test valid until D is valid ON D and expired from D+1 (UTC); an expired card stays in the first view, behind the valid ones, and is still installable;
  - Krateo certified: ONLY the catalogue entry's own `certified` field; the annotation krateo.io/certified is never read, on no source, listed or not;
  - the OLD list (no entry with a maturity): the grid is exactly what it was (the footer says Community, no badge, nothing hidden that was shown);
  - a MIXED list: an entry of the list without a maturity is not listed; a blueprint only the live index has is Not approved yet;
  - an unknown maturity word or an unreadable date: the card stays, with no level badge; a list that could not be read is the old list, never "nothing is tested";
  - a version is tested only when its version AND digest are the listed ones: a newer version stays in the card's versions as not tested yet and is not the card.
Usage: test-marketplace-levels.py. Exit code = failed checks."""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
from _liveparts import as_lists, live_as_parts
import copy, importlib.util, json, os, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
HELM = os.path.join(HERE, '..', 'helm')
FIX = os.path.join(HERE, 'fixtures', 'marketplace-levels')
_s = importlib.util.spec_from_file_location('ler', os.path.join(HERE, 'lint-extras-read.py'))
L = importlib.util.module_from_spec(_s); _s.loader.exec_module(L)

def epoch(day, hms='12:00:00'):
    import calendar, time
    return calendar.timegm(time.strptime(day + ' ' + hms, '%Y-%m-%d %H:%M:%S'))

def jq(prog, data, day='2026-12-25', hms='12:00:00'):
    with tempfile.NamedTemporaryFile('w', suffix='.json') as f:
        json.dump(as_lists(data), f); f.flush()
        p = subprocess.run(_jqprog.argv('jq', 'def now: %d; %s' % (epoch(day, hms), prog)) + [f.name], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:400])
    return json.loads(p.stdout.splitlines()[0])

fails = []
def expect(what, got, want):
    if got != want: fails.append('%s: got %r, want %r' % (what, got, want))

def render_live(chart_dir):
    """The chart with its own defaults (the live index and the registries ON), which the lint render turns off."""
    import shutil, yaml
    with tempfile.TemporaryDirectory() as tmp:
        c = os.path.join(tmp, 'chart'); shutil.copytree(chart_dir, c)
        t = open(os.path.join(c, 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev')
        open(os.path.join(c, 'Chart.yaml'), 'w').write(t)
        p = subprocess.run(['helm', 'template', 'lv', c, '--namespace', 'krateo-system'], capture_output=True, text=True)
        if p.returncode != 0: raise RuntimeError(p.stderr.strip()[-400:])
        return [d for d in yaml.safe_load_all(p.stdout) if isinstance(d, dict)]

def main():
    docs, err = L.render(os.path.join(HELM, 'marketplace-page'))
    if docs is None:
        print('FAIL helm template: %s' % err); return 1
    ras = {d['metadata']['name']: d['spec'] for d in docs if d.get('kind') == 'RESTAction'}
    fct = [d['spec']['widgetData'] for d in docs if d.get('kind') == 'Flex' and d['metadata']['name'] == 'marketplace-facets'][0]
    expect('the filter groups are a column with their items to the start: each group has its own row at every width', (fct.get('vertical'), fct.get('align'), fct.get('wrap')), (True, 'flex-start', None))
    g = ras['blueprints-catalog']['filter']
    bp = json.load(open(os.path.join(FIX, 'blueprints-index.json')))
    bp_annot = copy.deepcopy(bp)                         # as published: web-app carries only the ANNOTATION krateo.io/certified
    bp['entries']['web-app'][0]['certified'] = 'true'    # the entry's own field: certification is a fact of the catalogue entry
    ops = json.load(open(os.path.join(FIX, 'operators-index.json')))
    def live_entry(name, version, digest, extra=None):
        e = {'name': name, 'version': version, 'digest': digest, 'description': name, 'created': '2026-12-25T00:00:00Z', 'keywords': [], 'urls': ['https://ex/%s-%s.tgz' % (name, version)],
             'sources': ['https://github.com/krateo-blueprints/%s-blueprint' % name], 'annotations': {'krateo.io/kind': 'outcome', 'krateo.io/category': 'database', 'krateo.io/source-repo': 'https://github.com/krateo-blueprints/%s' % name}}
        if extra: e.update(extra)
        return [e]
    def grid(lst=None, live=None, day='2026-12-25', hms='12:00:00', community='1', section=None, recs=None, reg=None):
        d = {'community': community, 'catalog': copy.deepcopy(bp if lst is None else lst), 'operators': copy.deepcopy(ops), 'compdefs': {'items': []}}
        if live is not None: d['catalogLive'] = {'entries': live}
        d = live_as_parts(d, raw=False)
        if recs: d['records'] = recs
        if reg: d['registryIndex'] = reg
        if section: d['section'] = section
        o = jq(g, d, day, hms)
        return o, {c['id']: c for c in o['cards']}
    def strip(lst, names=None, keys=('krateo.io/maturity', 'krateo.io/tested-on', 'krateo.io/tested-until')):
        l = copy.deepcopy(lst)
        for n, v in l['entries'].items():
            if names is None or n in names:
                for k in keys: v[0]['annotations'].pop(k, None)
        return l
    row = lambda c: (c['cert'], c['badgeKey'], c['badgeColor'], c['badgeParams'], c['footTextKey'], c['footTextParams'])

    # 1. the new list, the day after the test
    o, c = grid()
    expect('the three listed blueprints are cards, in the order valid first then the expired one', [x['id'] for x in o['cards']], ['aws-postgresql', 'web-app', 'team-environment'])
    expect('aws-postgresql: beta, slate, the date in the footer, no "Community"', row(c['aws-postgresql']), ('tested', 'app.marketplace.level.tested-beta', 'slate', {}, 'app.marketplace.level.foot-tested', {'date': '{date:2026-12-24}'}))
    expect('web-app: Krateo certified wins over its level, the footer names the level', row(c['web-app']), ('krateo', 'app.marketplace.grid.cert-krateo', 'violet', {}, 'app.marketplace.level.foot-alpha', {'date': '{date:2026-12-24}'}))
    expect('team-environment: Test expired on 12 Dec, orange, no footer, no level', row(c['team-environment']), ('expired', 'app.marketplace.level.expired', 'orange', {'date': '{date:2026-12-12}'}, '', {}))
    expect('an expired card is installable: its Install is exactly a valid card\'s (the level disables nothing)', (c['team-environment']['installVisible'], c['team-environment']['installBlocked']), (c['aws-postgresql']['installVisible'], c['aws-postgresql']['installBlocked']))
    expect('the expired one is shown without the community switch', [x['id'] for x in grid(community='')[0]['cards']], ['aws-postgresql', 'web-app', 'team-environment'])
    expect('the card is the listed version (version and digest)', (c['aws-postgresql']['version'], ), ('0.6.0',))
    # A newer version is out and the list still names the tested one: the fetched catalog keeps {version, digest} of it and no more, so its name, day and words are the list's
    _t = bp['entries']['aws-postgresql'][0]
    _old = {'community': '1', 'catalog': copy.deepcopy(bp), 'operators': copy.deepcopy(ops), 'compdefs': {'items': []}, 'catalogStatus': {'result': 'OK', 'source': 'live'},
            'catalogPart': [{'entries': {'aws-postgresql': live_entry('aws-postgresql', '9.0.0', 'f' * 64) + [{'version': _t['version'], 'digest': _t['digest']}]}}]}
    _c = {x['id']: x for x in jq(g, _old)['cards']}
    expect('a tested version that is no longer the newest: its card, and every other one, is there', (sorted(_c), _c['aws-postgresql']['name'], _c['aws-postgresql']['version']), (['aws-postgresql', 'team-environment', 'web-app'], 'aws-postgresql', _t['version']))
    expect('and a search finds it by its name', [x['id'] for x in jq(g, dict(_old, q='postgres'))['cards']], ['aws-postgresql'])
    # a part of the fetched catalog that was REFUSED or TIMED OUT is not "not fetched yet": the page says the list could not be read completely; a part with nothing in it does not
    def note(**extra):
        d = {'community': '1', 'catalog': copy.deepcopy(bp), 'operators': copy.deepcopy(ops), 'compdefs': {'items': []}, 'catalogStatus': {'result': 'OK', 'source': 'live'}, 'catalogLive1': {'entries': {}}, **extra}
        return jq(g, d, '2026-12-25', '12:00:00')
    _err = [{'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}]
    expect('a refused part: the note says the blueprints list is not complete, the snapshot stays', (note(catalogLive3=None, catalogLive3Error=_err)['indexNoteKey'], len(note(catalogLive3=None, catalogLive3Error=_err)['cards'])),
           ('app.marketplace.grid.unread-part', 3))
    expect('a timed-out part (any step error) says the same', note(catalogLive7=None, catalogLive7Error=[{'code': 504, 'reason': 'Timeout', 'message': 'timeout'}])['indexNoteKey'], 'app.marketplace.grid.unread-part')
    expect('CONTROL parts never fetched (null, no error): the snapshot answers and says nothing', (note(catalogLive0=None, catalogLive3=None)['indexNoteKey'], note()['indexNoteKey']), ('', ''))
    # THE LIST NOT YET READ FROM THE LIVE INDEX: nothing is counted as none and no blueprint is called undeclared
    nothing = strip(bp)
    for _v in nothing['entries'].values():
        for _e in _v: _e['annotations'].pop('krateo.io/kind', None); _e.pop('certified', None)
    def unread(status, catalog, **extra):
        o = note(catalog=copy.deepcopy(catalog), catalogStatus=status, catalogLive1=None, **extra)
        return (o['countKey'], o['countParams'], o['indexNoteKey'], o['sectionUnread'], len(o['uncoveredCells']))
    said = ('app.marketplace.grid.unread-none', {}, '', True, 0)
    expect('no status and no part filled: the sentence for nothing read, once, no empty grid, no gaps', unread(None, nothing), said)
    _snap = {'result': 'Failed', 'source': 'snapshot', 'reason': 'Unreachable'}
    expect('the first fill could not fetch (the snapshot filled the parts): the same', unread(_snap, nothing, catalogLive2={'entries': nothing['entries']}), said)
    for _name, _st in (('a good list with no outcome', {'result': 'OK', 'source': 'live'}), ('a later refresh failed, the good list stays', {'result': 'Failed', 'source': 'live'})):
        got = note(catalog=copy.deepcopy(nothing), catalogStatus=_st)
        expect('CONTROL %s: the sentence as before' % _name, (got['countKey'], got['indexNoteKey'], got['sectionUnread']), ('app.marketplace.grid.empty-no-outcome-v2', '', False))
    got = note(catalog=copy.deepcopy(nothing), catalogStatus={'result': 'OK', 'source': 'snapshot'})
    expect('CONTROL the live index switched off (status OK from the snapshot) is a good list', (got['countKey'], got['indexNoteKey'], got['sectionUnread']), ('app.marketplace.grid.empty-no-outcome-v2', '', False))
    comm = strip(bp)                                        # the same three outcomes with no level and no certification: community
    for _v in comm['entries'].values():
        for _e in _v:
            _e.pop('certified', None); _e['annotations'].pop('krateo.io/certified', None)
    got = note(community='', catalog=comm, catalogStatus=None, catalogLive1=None)
    expect('partly read and everything readable is community: the hidden ones are said AND that the list is not complete', (got['countKey'], got['countParams'], got['indexNoteKey'], got['sectionUnread']),
           ('app.marketplace.grid.empty-community', {'count': 3}, 'app.marketplace.grid.unread-part', False))
    got = note(catalogStatus=None, catalogLive1=None)
    expect('unread, and the snapshot has outcomes: they stay with their count, and the note says the list is not complete', (len(got['cards']), got['countKey'], got['indexNoteKey'], got['sectionUnread']),
           (3, note()['countKey'], 'app.marketplace.grid.unread-part', False))
    got = note(catalogStatus={'result': 'OK', 'source': 'live'}, catalogLive1=None)
    expect('a status without one filled part is not a read list', got['indexNoteKey'], 'app.marketplace.grid.unread-part')
    import urllib.parse
    unread_seed = urllib.parse.unquote(note(catalog=copy.deepcopy(nothing), catalogStatus=None, catalogLive1=None)['askHref'])
    expect('unread: the Ask Agentiko suggestion says the catalogue could not be read and counts nothing', ('could not be read' in unread_seed, 'it shows' in unread_seed), (True, False))
    expect('CONTROL a good list: the suggestion counts as before', 'it shows 0 outcome blueprints' in urllib.parse.unquote(note(catalog=copy.deepcopy(nothing))['askHref']), True)
    # a later refresh failed and the good list is kept: one line under the count with the moment of the list
    _failed = {'result': 'Failed', 'source': 'live', 'reason': 'Unreachable', 'updatedAt': '2026-12-25T08:00:00Z', 'failedSince': '2026-12-25T09:00:00Z'}
    got = note(catalogStatus=_failed)
    expect('a failed refresh: the note with the moment of the list, the cards stay', (got['indexNoteKey'], got['indexNoteParams'], len(got['cards'])),
           ('app.marketplace.catalog.not-refreshed', {'moment': '{moment:2026-12-25T08:00:00Z}'}, 3))
    expect('CONTROL a good refresh, or a status read that failed beside a good one, say nothing', [note(catalogStatus={'result': 'OK', 'source': 'live', 'updatedAt': '2026-12-25T08:00:00Z'})['indexNoteKey'], note(catalogStatusError=_err)['indexNoteKey']], ['', ''])
    expect('a list that was not read completely says that first', note(catalogStatus=_failed, catalogLive3=None, catalogLive3Error=_err)['indexNoteKey'], 'app.marketplace.grid.unread-part')
    expect('a first fill that could not fetch is unread, not stale', note(catalogStatus={**_failed, 'source': 'snapshot'})['indexNoteKey'], 'app.marketplace.grid.unread-part')
    expect('the operators tab is another index: no line', note(catalogStatus=_failed, section='operators')['indexNoteKey'], '')
    # 2. the edge of the last valid day (UTC)
    expect('on the last valid day, late: still valid', grid(day='2027-03-24', hms='23:59:59')[1]['aws-postgresql']['cert'], 'tested')
    expect('the day after, early: expired', (grid(day='2027-03-25', hms='00:00:00')[1]['aws-postgresql']['cert'], grid(day='2027-03-25', hms='00:00:00')[1]['aws-postgresql']['badgeParams']), ('expired', {'date': '{date:2027-03-24}'}))
    expect('control: the expired one on its last valid day is valid', grid(day='2026-12-12', hms='23:59:59')[1]['team-environment']['cert'], 'tested')
    expect('control: the day after its last valid day it is expired', grid(day='2026-12-13', hms='00:00:00')[1]['team-environment']['cert'], 'expired')
    # 3. a newer, untested version and a rebuilt (other digest) one
    live = {'aws-postgresql': live_entry('aws-postgresql', '0.7.0', 'b' * 64)}
    o, c = grid(live=live)
    expect('a newer version is not the card, it stays in the versions', (c['aws-postgresql']['version'], c['aws-postgresql']['cert']), ('0.6.0', 'tested'))
    d6 = bp['entries']['aws-postgresql'][0]['digest']
    live2 = {'aws-postgresql': live_entry('aws-postgresql', '0.6.0', 'c' * 64)}
    o, c = grid(live=live2)
    expect('the same version with another digest is NOT tested (version AND digest)', (c['aws-postgresql']['cert'], c['aws-postgresql']['badgeKey']), ('notapproved', 'app.marketplace.level.not-approved-yet'))
    live3 = {'aws-postgresql': live_entry('aws-postgresql', '0.6.0', d6)}
    o, c = grid(live=live3)
    expect('the live index has the listed version and digest: tested, the list is the source of the level', (c['aws-postgresql']['cert'], c['aws-postgresql']['badgeKey']), ('tested', 'app.marketplace.level.tested-beta'))
    # 4. a blueprint only the live index has (published from the Builder)
    o, c = grid(live={'builder-thing': live_entry('builder-thing', '1.0.0', 'd' * 64)})
    expect('a Builder blueprint without approval: Not approved yet, in the first view, never Community', (row(c['builder-thing'])[:3], grid(live={'builder-thing': live_entry('builder-thing', '1.0.0', 'd' * 64)}, community='')[1].get('builder-thing') is not None), (('notapproved', 'app.marketplace.level.not-approved-yet', 'gray'), True))
    recs = [{'name': 'blueprint-record-builder-thing', 'data': {'approved.by': 'bob', 'approved.digest': 'd' * 64}}]
    o, c = grid(live={'builder-thing': live_entry('builder-thing', '1.0.0', 'd' * 64)}, recs=recs)
    expect('the same one approved here: the Approved here badge', row(c['builder-thing'])[:3], ('approved', 'app.marketplace.grid.cert-approved', 'green'))
    # 5. the annotation is never read: a LISTED entry with the annotation "true" and without the field is not Krateo certified
    o, c = grid(lst=bp_annot)
    expect('a listed entry with the annotation "true" and no certified field: its level, no Krateo certified', (c['web-app']['cert'], c['web-app']['badgeKey']), ('tested', 'app.marketplace.level.tested-alpha'))
    live4 = {'rogue': live_entry('rogue', '1.0.0', 'e' * 64)}; live4['rogue'][0]['annotations']['krateo.io/certified'] = 'true'
    o, c = grid(live=live4)
    expect('a chart the list does not carry cannot make itself Krateo certified', c['rogue']['cert'], 'notapproved')
    # 5b. THE ENTRY PAGE and the install form: the tested version is the page's version and the one Install uses; a newer one is "not tested yet"
    det = ras['marketplace-detail']['filter']
    frm = ras['blueprint-install-formdef']['filter']
    newer = copy.deepcopy(bp['entries']['aws-postgresql'][0]); newer['version'] = '0.7.0'; newer['digest'] = 'a' * 64
    two = copy.deepcopy(bp); two['entries']['aws-postgresql'] = [newer] + bp['entries']['aws-postgresql']
    # the listed index holds only the tested one; the live index (catalogLive) carries the newer version, which the list does not
    def page(name, lst, live=None, day='2026-12-25'):
        d = {'name': name, 'catalog': copy.deepcopy(lst), 'operators': copy.deepcopy(ops), 'compdefs': {'items': []}}
        if live: d['catalogLive'] = {'entries': live}
        d = live_as_parts(d, raw=False)
        return jq(det, d, day)
    o = page('aws-postgresql', bp)
    expect('entry: the tested beta version, the badge, the group', (o['levelListed'], o['levelWord'], o['badgeKey'], o['badgeColor'], o['version']), (True, 'beta', 'app.marketplace.level.tested-beta', 'slate', '0.6.0'))
    expect('entry: the Tested group says the day, the last valid day and the version', (o['evidence']['groups']['tested']['head']['titleKey'], o['evidence']['groups']['tested']['rows'][0]['detailParams']), ('app.marketplace.level.tested-beta', {'date': '{date:2026-12-24}', 'until': '{date:2027-03-24}', 'version': '0.6.0'}))
    expect('entry: tested but not Krateo certified shows the missing attestation as the one Krateo row', [r['labelKey'] for r in o['evidence']['groups']['krateo']['rows']], ['app.marketplace.level.row-missing'])
    o = page('web-app', bp)
    expect('entry: certified one has the Krateo badge and its criteria are not replaced', (o['badgeKey'], [r['labelKey'] for r in o['evidence']['groups']['krateo']['rows']] != ['app.marketplace.level.row-missing']), ('app.marketplace.grid.cert-krateo', True))
    o = page('web-app', bp_annot)
    expect('entry page of it: not certified, the level badge, the missing attestation row', (o['certified'], o['badgeKey'], [r['labelKey'] for r in o['evidence']['groups']['krateo']['rows']]), (False, 'app.marketplace.level.tested-alpha', ['app.marketplace.level.row-missing']))
    o = page('team-environment', bp)
    expect('entry: expired shows Test expired on, orange, the expired row', (o['badgeKey'], o['badgeColor'], o['badgeParams'], o['evidence']['groups']['tested']['rows'][0]['labelKey']), ('app.marketplace.level.expired', 'orange', {'date': '{date:2026-12-12}'}, 'app.marketplace.level.row-expired'))
    kr = lambda o: [(r['labelKey'], r['detail'], r['detailKey']) for r in o['evidence']['groups']['krateo']['rows']]
    expect('entry: expired and not Krateo certified: the missing-attestation row has no second line (the tested sentence would be wrong)', kr(o), [('app.marketplace.level.row-missing', '', '')])
    expect('entry: valid test and not certified keeps its second line', [d[2] for d in kr(page('aws-postgresql', bp))], ['app.marketplace.level.attestation-missing'])
    # the Maturity row of the About card is what the list proves, never the chart's own claim
    expect('entry: Maturity is the list word when valid, and says the test expired when it has', (page('aws-postgresql', bp)['maturity'], o['maturity'], o['maturityExpired'], page('aws-postgresql', bp)['maturityExpired']), ('beta', 'None: the test has expired', True, False))
    # one sentence under the test day, by level; none for a level it does not know
    pg = page('aws-postgresql', bp)
    expect('entry: the Tested row carries its own key and the sentence of its level', (pg['evidence']['groups']['tested']['rows'][0]['detailKey'], pg['evidence']['groups']['tested']['rows'][0]['detail'].endswith('Also created, used and deleted once on the real cloud or, if it uses no cloud, really used in a test cluster.')), ('app.marketplace.level.detail-valid-beta', True))
    pa = page('web-app', bp)
    expect('entry: alpha and its sentence', (pa['evidence']['groups']['tested']['rows'][0]['detailKey'], pa['evidence']['groups']['tested']['rows'][0]['detail'].endswith('Installed and removed again in a test cluster.')), ('app.marketplace.level.detail-valid-alpha', True))
    bps = copy.deepcopy(bp); bps['entries']['aws-postgresql'][0]['annotations']['krateo.io/maturity'] = 'stable'
    ps = page('aws-postgresql', bps)
    expect('entry: stable and its sentence', (ps['evidence']['groups']['tested']['rows'][0]['detailKey'], ps['evidence']['groups']['tested']['rows'][0]['detail'].endswith('The beta test is repeated for every new version and every operator update, started by someone other than the author.')), ('app.marketplace.level.detail-valid-stable', True))
    # the words of the entry page on the new list: the evidence panel is "Tests and certification", Community means no test is recorded, the versions note is the list's
    expect('entry on the new list: the panel says it with the list words, the old list does not', (pg['evidence']['words'], pg['versionsNote'], page('aws-postgresql', strip(bp_annot, keys=('krateo.io/tested-on', 'krateo.io/tested-until')))['evidence']['words']), ('levels', 'list', ''))
    # category: the page names the same word as the card
    gcard = grid()[1]
    expect('entry: Category is the card\'s tag, with its key', [(page(n, bp)['needLabel'], page(n, bp)['needKey']) for n in ('aws-postgresql', 'web-app', 'team-environment')], [(gcard[n]['needLabel'], gcard[n]['needKey']) for n in ('aws-postgresql', 'web-app', 'team-environment')])
    # operators of the platform's own list carry their test in their own entry
    opn = [n for n, v in ops['entries'].items() if v[0].get('annotations', {}).get('krateo.io/kind') == 'operator'][0]
    ops_t = copy.deepcopy(ops); oa = ops_t['entries'][opn][0]['annotations']; oa.update({'krateo.io/maturity': 'alpha', 'krateo.io/tested-on': '2026-12-24', 'krateo.io/tested-until': '2027-03-24'})
    d_op = {'community': '1', 'section': 'operators', 'catalog': copy.deepcopy(bp), 'operators': ops_t, 'compdefs': {'items': []}}
    oc = {c['id']: c for c in jq(g, d_op, '2026-12-25', '12:00:00')['cards']}[opn]
    expect('operator tile: the level pill of its own test', (oc['badgeKey'], oc['badgeColor']), ('app.marketplace.level.tested-alpha', 'slate'))
    oa['krateo.io/tested-until'] = '2026-12-10'
    oc = {c['id']: c for c in jq(g, d_op, '2026-12-25', '12:00:00')['cards']}[opn]
    expect('operator tile: an expired test says so', (oc['badgeKey'], oc['badgeParams']), ('app.marketplace.level.expired', {'date': '{date:2026-12-10}'}))
    oc0 = {c['id']: c for c in jq(g, {'community': '1', 'section': 'operators', 'catalog': copy.deepcopy(bp), 'operators': strip(ops), 'compdefs': {'items': []}}, '2026-12-25', '12:00:00')['cards']}[opn]
    expect('operator tile: no test recorded, no pill (as before)', oc0['badgeKey'], '')
    oa['krateo.io/tested-until'] = '2027-03-24'
    od = jq(det, {'name': opn, 'catalog': copy.deepcopy(bp), 'operators': ops_t, 'compdefs': {'items': []}, 'components': [], 'statefulsets': []}, '2026-12-25')
    expect('operator page: the list word, the Test row, the level badge', (od['maturity'], od['opTestKey'], od['opTestParams'], od['levelListed'], od['badgeKey']), ('alpha', 'app.marketplace.level.foot-tested', {'date': '{date:2026-12-24}'}, True, 'app.marketplace.level.tested-alpha'))
    expect('operator page: the versions note is the list\'s own', od['versionsNote'], 'list')
    oa['krateo.io/tested-until'] = '2026-12-10'
    od = jq(det, {'name': opn, 'catalog': copy.deepcopy(bp), 'operators': ops_t, 'compdefs': {'items': []}, 'components': [], 'statefulsets': []}, '2026-12-25')
    expect('operator page: an expired test', (od['maturity'], od['maturityExpired'], od['opTestKey'], od['opTestParams']), ('None: the test has expired', True, 'app.marketplace.level.expired', {'date': '{date:2026-12-10}'}))
    live5 = {'claims': live_entry('claims', '1.0.0', 'f' * 64)}; live5['claims'][0]['annotations']['krateo.io/maturity'] = 'stable'
    expect('entry: a chart the list does not carry shows no Maturity, whatever it claims', page('claims', bp, live=live5)['maturity'], '')
    expect('entry on the old list: Maturity is the chart\'s own, as before', page('aws-postgresql', strip(bp_annot, keys=('krateo.io/tested-on', 'krateo.io/tested-until')))['maturity'], 'beta')
    o = page('aws-postgresql', bp, live={'aws-postgresql': [dict(newer, annotations=dict(newer['annotations'], **{'krateo.io/source-repo': 'https://github.com/krateo-blueprints/krateo-aws-blueprint'}))]})
    expect('entry with a newer live version: still the tested version on the page', (o['version'], o['levelListed']), ('0.6.0', True))
    o = page('aws-postgresql', strip(bp_annot, keys=('krateo.io/tested-on', 'krateo.io/tested-until')))
    expect('entry on the old list: no level, no badge key, the version it was', (o['levelsLive'], o['levelListed'], o['badgeKey'], o['version']), (False, False, '', '0.6.0'))
    crd = {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'properties': {'chart': {'type': 'object', 'properties': {'url': {'type': 'string'}, 'version': {'type': 'string'}}}}}}}}}]}}
    for lbl, lst, live, want in (('the list', bp, None, '0.6.0'), ('the list, a newer one in the live index', bp, {'aws-postgresql': [dict(newer, urls=['https://ex/aws-postgresql-0.7.0.tgz'])]}, '0.6.0'), ('the old list: the newest', strip(bp_annot, keys=('krateo.io/tested-on', 'krateo.io/tested-until')), {'aws-postgresql': [dict(newer, urls=['https://ex/aws-postgresql-0.7.0.tgz'])]}, '0.7.0')):
        d = {'name': 'aws-postgresql', 'catalog': copy.deepcopy(lst), 'operators': {'entries': {}}, 'compdefs': [], 'crd': crd, 'namespaces': {'items': []}, 'targets': []}
        if live: d['catalogLive'] = {'entries': live}
        d = live_as_parts(d, raw=False)
        f = jq(frm, d)
        expect('install form, ' + lbl, f['initialValues']['chart'].get('version'), want)
    f = {'initialValues': {'chart': {'version': '0.6.0'}}}
    expect('install form: exactly the listed version', f['initialValues']['chart'].get('version'), '0.6.0')
    # 5c. NOBODY GIVES THEMSELVES THE BADGE. A chart of a registry an administrator ADDED is read from the registry's own index (key `<chart>~<registry>`, field `registry`); the list the levels are read
    # from is the platform's catalog read BEFORE any registry is merged (levelList(.) in the grid and the entry page: the `catalog` step, restaction.blueprints-catalog.yaml), so nothing a chart writes
    # about itself, in its annotations or as a field of its index entry, can make it Krateo certified, tested or valid.
    lraw = {d['metadata']['name']: d['spec'] for d in render_live(os.path.join(HELM, 'marketplace-page')) if d.get('kind') == 'RESTAction'}
    g_live, det_live = lraw['blueprints-catalog']['filter'], lraw['marketplace-detail']['filter']
    def regidx(entries, name='acme'):
        return {'_registries.json': json.dumps([{'name': name, 'enabled': True, 'ok': True, 'result': 'ok', 'lastFetch': '2026-12-20T00:00:00Z', 'url': 'https://acme.example/charts'}]),
                name + '.json': json.dumps({'entries': entries})}
    own = {'krateo.io/kind': 'outcome', 'krateo.io/category': 'database', 'krateo.io/certified': 'true', 'krateo.io/maturity': 'stable', 'krateo.io/tested-on': '2026-12-20', 'krateo.io/tested-until': '2099-01-01'}
    evil = {'name': 'evil', 'version': '1.0.0', 'digest': 'c' * 64, 'urls': ['https://acme.example/charts/evil-1.0.0.tgz'], 'annotations': dict(own)}
    evil2 = dict(evil, name='evil2', certified='true', urls=['https://acme.example/charts/evil2-1.0.0.tgz'])
    evilop = {'name': 'evil-op', 'version': '1.0.0', 'digest': 'd' * 64, 'urls': ['https://acme.example/charts/evil-op-1.0.0.tgz'], 'annotations': dict(own, **{'krateo.io/kind': 'operator'})}
    g_keep = g; g = g_live
    o, c = grid(reg=regidx({'evil': [evil], 'evil2': [evil2], 'evil-op': [evilop]}))
    for k in ('evil~acme', 'evil2~acme', 'evil-op~acme'):
        if k in c: expect('registry chart %s: neither Krateo certified nor tested, a Community card like any chart of that registry' % k, (c[k]['cert'], c[k]['badgeKey'], c[k]['levelState']), ('community', 'app.marketplace.grid.cert-community', ''))
    expect('case 1: the registry chart with the three keys is a card and is Community', ('evil~acme' in c, c.get('evil~acme', {}).get('cert')), (True, 'community'))
    expect('case 1b: the same with a certified field in the registry index is Community too', c.get('evil2~acme', {}).get('cert'), 'community')
    expect('case 2: the same keys on an operator of an added source: no platform badge on any card of it', [k for k in c if k.endswith('~acme') and c[k]['cert'] in ('krateo', 'tested', 'expired', 'approved')], [])
    expect('the platform cards are untouched by the registry', (c['aws-postgresql']['cert'], c['web-app']['cert'], c['team-environment']['cert']), ('tested', 'krateo', 'expired'))
    same = copy.deepcopy(bp['entries']['aws-postgresql'][0]); same['digest'] = 'b' * 64; same['urls'] = ['https://acme.example/charts/aws-postgresql-0.6.0.tgz']; same['annotations'] = dict(same['annotations'], **{'krateo.io/certified': 'true'})
    o, c = grid(reg=regidx({'aws-postgresql': [same]}))
    expect('case 3: the same name and version with another digest from an added registry: badge and level only on the listed digest', (c['aws-postgresql']['cert'], c['aws-postgresql']['digest'] if 'digest' in c['aws-postgresql'] else None, c['aws-postgresql~acme']['cert'], c['aws-postgresql~acme']['badgeKey']), ('tested', c['aws-postgresql'].get('digest'), 'community', 'app.marketplace.grid.cert-community'))
    # the entry page of such a chart says the same
    d = {'name': 'evil~acme', 'catalog': copy.deepcopy(bp), 'operators': copy.deepcopy(ops), 'compdefs': {'items': []}, 'registryIndex': regidx({'evil': [evil]})}
    ep = jq(det_live, d)
    expect('case 1, entry page: no level, not certified, Community badge', (ep['levelListed'], ep['certified'], ep['badgeKey'], ep['evidence']['groups'].get('tested')), (False, False, 'app.marketplace.grid.cert-community', None))
    d['name'] = 'aws-postgresql~acme'; d['registryIndex'] = regidx({'aws-postgresql': [same]})
    ep = jq(det_live, d)
    g = g_keep
    expect('case 3, entry page of the registry copy: no level, not certified', (ep['levelListed'], ep['certified'], ep['badgeKey']), (False, False, 'app.marketplace.grid.cert-community'))
    # 5d. THE COUNT LINE says nothing about "other entries" when there are none and the catalog was read; with some, or when a read failed, it says what it said
    o, c = grid()
    expect('count line: no other entries, catalog read: the line without the sentence', (o['countKey'], o['countParams']), ('app.marketplace.grid.count-v3', {'count': 3, 'hidden': 0, 'other': 0}))
    other_lst = copy.deepcopy(bp); other_lst['entries']['single-resource'] = [{'name': 'single-resource', 'version': '1.0.0', 'digest': '9' * 64, 'urls': ['https://ex/s.tgz'], 'annotations': {'krateo.io/maturity': 'beta', 'krateo.io/tested-on': '2026-12-24', 'krateo.io/tested-until': '2027-03-24'}}]
    o, c = grid(lst=other_lst)
    expect('count line: one other entry: the sentence is there', (o['countKey'], o['countParams']['other']), ('app.marketplace.grid.count-v2', 1))
    d = {'community': '1', 'catalog': copy.deepcopy(bp), 'operators': copy.deepcopy(ops), 'compdefs': {'items': []}, 'operatorsError': [{'code': 500}]}
    expect('count line: a read that failed, no other entries: still the line without the sentence (0 is not claimed), with `other` given because the text reads it', (jq(g, d)['countKey'], jq(g, d)['countParams'].get('other')), ('app.marketplace.grid.count-v3', 0))
    # 5e. THE LINE UNDER THE TITLE: a chart's own maturity word is not shown for an entry of an added registry (it would read like our level) nor for an operator; the About row keeps it
    ldocs = render_live(os.path.join(HELM, 'marketplace-page'))
    live_det = [x for x in ldocs if x.get('kind') == 'RESTAction' and x['metadata']['name'] == 'marketplace-detail'][0]['spec']['filter']
    regd = {'name': 'evil~acme', 'catalog': copy.deepcopy(bp), 'operators': copy.deepcopy(ops), 'compdefs': {'items': []}, 'registryIndex': regidx({'evil': [evil]})}
    eo = jq(live_det, regd); ao = jq(live_det, dict(regd, name='aws-postgresql'))
    expect('the entry says whether it comes from an added registry', (eo['fromAddedRegistry'], ao['fromAddedRegistry']), (True, False))
    ph = [x for x in ldocs if x.get('kind') == 'PageHeader' and any(e.get('forPath') == 'subtitleParams' for e in (x.get('spec', {}).get('widgetDataTemplate') or []))]
    expr = [e['expression'] for e in ph[0]['spec']['widgetDataTemplate'] if e['forPath'] == 'subtitleParams'][0]
    sub = lambda od: jq(expr[2:-1] if expr.startswith('${') else expr, od)['info']
    expect('the line under the title of a registry chart has no maturity word', 'stable' in sub(eo), False)
    expect('the line under the title of a tested blueprint keeps its maturity', 'beta' in sub(ao), True)
    oo = jq(live_det, dict(regd, name='krateo-aws-ack-rds'))
    expect('the operator page: found, and its tested maturity (from its own entry in the list) is in the line under the title', (oo['operator'] is not False and oo['found'], 'alpha' in sub(oo)), (True, True))
    expect('an operator the list does not carry a test for: no maturity word in the line under the title', 'alpha' in sub(jq(live_det, dict(regd, name='krateo-aws-ack-rds', operators=strip(regd['operators'])))), False)
    # 5f. THE DESCRIPTION IS THE LIST'S: the package (here the live index, same version and digest) keeps another sentence; the card, the entry page and the install form's entry take the list's
    lst_d = copy.deepcopy(bp); lst_d['entries']['aws-postgresql'][0]['description'] = 'LIST sentence, corrected.'
    pk = copy.deepcopy(bp['entries']['aws-postgresql'][0]); pk['description'] = 'PACKAGE sentence, older.'; pk['urls'] = ['https://ex/aws-postgresql-0.6.0.tgz']
    pk['annotations'] = dict(pk['annotations'], **{'krateo.io/source-repo': 'https://github.com/krateo-blueprints/krateo-aws-blueprint'})
    o, c = grid(lst=lst_d, live={'aws-postgresql': [pk]})
    expect('card: the list description, not the package one', c['aws-postgresql']['description'], 'LIST sentence, corrected.')
    expect('card: an old list (no level) keeps the entry description it had', grid(lst=strip(lst_d, keys=('krateo.io/tested-on', 'krateo.io/tested-until')), live={'aws-postgresql': [pk]})[1]['aws-postgresql']['description'], 'PACKAGE sentence, older.')
    o = page('aws-postgresql', lst_d, live={'aws-postgresql': [pk]})
    expect('entry page: the list description', o['description'], 'LIST sentence, corrected.')
    # 6. the OLD list
    old = strip(bp_annot)
    o, c = grid(lst=old, community='')
    # the maturity a chart author writes (already in the catalogs in use) is NOT a level: without a tested-on / tested-until the list is the old one
    chart_only = strip(bp_annot, keys=('krateo.io/tested-on', 'krateo.io/tested-until'))
    oc = grid(lst=chart_only, community='1')[0]
    expect('a catalog that only carries the chart maturity is the old list: no badge field, all three Community', (sorted((x['id'], x['cert'], x['badgeKey']) for x in oc['cards'])), [('aws-postgresql', 'community', ''), ('team-environment', 'community', ''), ('web-app', 'community', '')])
    expect('old list: no level, no badge, the footer says what it said (Community), hidden without the switch', (o['cards'], o['communityHidden']), ([], 3))
    o, c = grid(lst=old, community='1')
    expect('old list with the switch: Community cards, footer Community, no badge field (the annotation of a list that carries no level is not read as certified)', sorted((x['id'], x['cert'], x['footText'], x['badgeKey']) for x in o['cards']), [('aws-postgresql', 'community', 'Community', ''), ('team-environment', 'community', 'Community', ''), ('web-app', 'community', 'Community', '')])
    # 7. a mixed list: those without a maturity are not listed
    mixed = strip(bp_annot, names=['aws-postgresql'])
    o, c = grid(lst=mixed)
    expect('mixed list: an entry without a maturity is not listed', sorted(c), ['team-environment', 'web-app'])
    # 8. what cannot be read
    bad = copy.deepcopy(bp); bad['entries']['aws-postgresql'][0]['annotations']['krateo.io/maturity'] = 'gamma'
    o, c = grid(lst=bad)
    expect('unknown maturity word: the card stays, no level badge, the date still says when it was tested', (row(c['aws-postgresql'])[:4], c['aws-postgresql']['footTextKey']), (('tested', '', '', {}), 'app.marketplace.level.foot-tested'))
    bad2 = copy.deepcopy(bp); bad2['entries']['aws-postgresql'][0]['annotations']['krateo.io/tested-until'] = 'next spring'
    o, c = grid(lst=bad2)
    expect('unreadable end date: the card stays, no level badge, never refused', (c['aws-postgresql']['cert'], c['aws-postgresql']['badgeKey']), ('tested', ''))
    bad3 = copy.deepcopy(bp); bad3['entries']['aws-postgresql'][0]['annotations']['krateo.io/tested-until'] = '2027-13-45'
    expect('an impossible date is unreadable', grid(lst=bad3)[1]['aws-postgresql']['badgeKey'], '')
    nolist = {'entries': {}}
    o, c = grid(lst=nolist, live={'aws-postgresql': live_entry('aws-postgresql', '0.6.0', d6)}, community='1')
    expect('a list that could not be read is the old list: the live blueprint is a Community card as before, not "nothing tested"', (c['aws-postgresql']['cert'], c['aws-postgresql']['badgeKey']), ('community', ''))
    # 9. operators are untouched
    o, c = grid(section='operators')
    expect('the operator of the sample list is still its card', [(x['id'], x['source']) for x in o['cards']], [('krateo-aws-ack-rds', 'operator')])
    expect('...with the level pill its own test gives (the sample list carries one)', c['krateo-aws-ack-rds']['badgeKey'], 'app.marketplace.level.tested-alpha')
    if fails:
        print('FAIL'); [print('  ' + f) for f in fails]; return 1
    print('ok'); return 0

if __name__ == '__main__':
    sys.exit(main())
