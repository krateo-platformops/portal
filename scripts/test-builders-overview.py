#!/usr/bin/env python3
"""
test-builders-overview — /portal-builder, /blueprint-builder and /controller-builder as dashboards (the
/incidents layout, mockup A4), over the charts' own jq.

WHAT IT GUARDS:
  - <builder>-builder-overview joins the caller's drafts and what the builder published, and gives
    each row one lifecycle state: failed, action (a person's step), ready, draft, review, merged,
    live, closed. The source's own status stays the label; the drafts are the caller's only, and
    no username means no drafts, never an error;
  - the Portal Builder lists its own page publishes and the pre-claim change requests that did not
    go to a blueprints repository, never a blueprint's or a controller's, and the Blueprint Builder
    the pre-claim ones that did: each on exactly one page;
  - merged is the provider's word: a change request closed with no merge reported keeps its step,
    worded "if merged"; what the platform does after a merge (reconciling, registering,
    installing) is merged, not "Change request open";
  - a failed row says why, cleaned of any response body, links to the object that says so, and a
    controller's credentials note never stands in for it;
  - a failed read says "could not be read", never zeros;
  - one colour per state everywhere (cards, table, figures, donut); a zero is never red, orange or
    olive, and only a non-zero figure of a state that needs attention stands out;
  - Needs attention (failed, action, ready, draft) is the default chip, then each state something is
    in, in triage order, then All; every route keeps the range, the view and the search;
  - the five figures count their states, link to the chip of a single state, and caption what the
    builder config names (oldest open, merged in the range, drafts ready);
  - the Summary cards come in triage order, split head / drafts / tail, and only the drafts carry
    Discard; the Full list carries every row with its link;
  - ?q= narrows everything before it is counted, the charts included; ?range= sets the trend's
    buckets; Discard deletes the card's own record, after a confirmation;
  - every widget of the three pages declares the page's filter keys and, where it reads the
    overview, the caller's identity.

Usage: test-builders-overview.py [--crds DIR]. JQ=gojq runs the same on snowplow's engine.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import datetime
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
_spec = importlib.util.spec_from_file_location('ctl', os.path.join(HERE, 'test-controller-builder.py'))
ctl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ctl)

NOW = tbi.one_clock('BUILDERS_OVERVIEW_NOW')   # ONE clock for the fixtures, the expectations and the filter's jq `now` (tbi.one_clock; the variable pins it)
KEYS = ['state', 'range', 'view', 'q']
SANDBOX = 'krateo-preview'


def ago(days):
    return (NOW - datetime.timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')


def record(owner, kind, name, previewed=False, state='open', days=1, version='0.2.0'):
    labels = {'krateo.io/purpose': 'draft-record', 'krateo.io/draft-owner': owner, 'krateo.io/draft-kind': kind,
              'krateo.io/draft-state': state}
    if previewed:
        labels['krateo.io/draft-previewed'] = 'true'
    body = {'kind': kind, 'name': name, 'files': {'Chart.yaml': f'version: {version}\n', 'values.yaml': 'x: 1\n'}}
    return {'metadata': {'name': f'draft-{kind}-{owner}-{name}', 'namespace': SANDBOX, 'labels': labels,
                         'annotations': {'krateo.io/draft-name': name, 'krateo.io/draft-updated-at': ago(days)},
                         'creationTimestamp': ago(days)},
            'data': {'draft.json': json.dumps(body)}}


RECORDS = {'items': [
    record('admin', 'page', 'team-costs', previewed=True, days=1),
    record('admin', 'page', 'onboarding-hub', days=0.1, version='CHART_VERSION'),
    record('admin', 'page', 'shipped-page', state='published'),
    record('admin', 'blueprint', 'postgres-ha', days=0.2),
    record('admin', 'controller', 'github-teams', previewed=True, days=0.3),
    record('someone-else', 'page', 'not-mine'),
]}


def local_resource(publish, builder, failed=False, days=3, message='create failed: made-up refusal', reg=False):
    if reg:
        lr = tbi.local_resource(publish, builder, 'compositiondefinition.yaml', '/',
                                tbi.registration_file(publish[8:], f'oci://ghcr.io/krateo-blueprints/{publish[8:]}', '0.1.0'))
    else:
        lr = tbi.local_resource(publish, builder, 'Chart.yaml')
    lr['metadata']['creationTimestamp'] = ago(days)
    if failed:
        lr['status']['conditions'] = [{'type': 'Ready', 'status': 'False', 'reason': 'Creating'},
                                      {'type': 'Synced', 'status': 'False', 'reason': 'ReconcileError', 'message': message}]
    return lr


def pr(publish, number, state, merged=tbi.ABSENT, merged_at=tbi.ABSENT, repo=None, head=None, days=3):
    p = tbi.pull_request(publish, number, state, merged, repo=repo, head=head, merged_at=merged_at)
    p['metadata']['creationTimestamp'] = ago(days)
    return p


# Pages: one failed publish, one open, one merged (no registration file, so nothing to install),
# one closed, and a pre-claim PR to the portal repo. A blueprint and a controller publish, which the
# Portal Builder must not list.
PUBLISHES = [
    local_resource('publish-vendor-contracts', 'page', failed=True, days=0.2),
    local_resource('publish-release-calendar', 'page', days=9),
    local_resource('publish-finops-weekly', 'page', days=6),
    local_resource('publish-old-landing', 'page', days=31),
    local_resource('publish-redis-cache', 'blueprint', days=4),
    local_resource('publish-kafka-topic', 'blueprint', days=20),
    local_resource('publish-pet', 'controller', days=2),
]
PRS = {'items': [
    pr('publish-release-calendar', 209, 'open', days=9),
    pr('publish-finops-weekly', 201, 'closed', merged=True, merged_at=ago(2), days=6),
    pr('publish-old-landing', 160, 'closed', merged=False, days=31),
    pr('publish-redis-cache', 91, 'closed', merged=True, merged_at=ago(1), days=4),
    pr('publish-kafka-topic', 80, 'closed', merged=True, merged_at=ago(15), days=20),
    pr('publish-pet', 44, 'open', days=2),
    pr('', 150, 'open', repo='portal', head='builder/incident-wall', days=12),
    pr('', 70, 'open', repo='krateo-blueprints', head='builder/legacy-bp', days=28),
    pr('', 71, 'open', repo='acme-blueprints', head='builder/acme-bp', days=27),
]}
CDS = {'items': [{'metadata': {'name': 'kafka-topic', 'namespace': tbi.NS}, 'spec': {'chart': {'version': '1.1.0'}},
                  'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]}}]}


def responses():
    return {'records': RECORDS, 'prs': PRS, 'publishes': {'items': PUBLISHES}, 'cds': CDS,
            'catalog': tbi.catalog_configmap(), 'installs': {'items': []}, 'restdefs': {'items': []}}


def overview(key, extras=None, username='admin', **override):
    """The overview as snowplow serves it; `override` replaces whole step responses ('ERROR' fails one)."""
    ex = dict(extras or {})
    if username is not None:
        ex['username'] = username
    return tbi.resolve(CH, f'{key}-builder-overview', {**responses(), **override}, ex)


def rows(out):
    return out['cardsHeadLead'] + out['cardsHead'] + out['cardsDraftsLead'] + out['cardsDrafts'] + out['cardsTailLead'] + out['cardsTail']


def by_name(out):
    return {r['name']: r for r in out['table']}


def expect(f, label, got, want):
    if got != want:
        f.append(f'{label}: got {got!r}, want {want!r}')


def check_states_and_sources():
    f = []
    out = overview('portal', {'state': 'all'})
    t = by_name(out)
    expect(f, 'portal: its own pages, its drafts, the pre-claim portal PR — nothing else',
           sorted(t), sorted(['vendor-contracts', 'release-calendar', 'finops-weekly', 'old-landing', 'feat: incident-wall',
                              'team-costs', 'onboarding-hub']))
    expect(f, 'portal: states', {n: r['color'] for n, r in t.items()},
           {'vendor-contracts': 'orange', 'release-calendar': 'blue', 'finops-weekly': 'violet', 'old-landing': 'magenta',
            'feat: incident-wall': 'blue', 'team-costs': 'olive', 'onboarding-hub': 'gray'})
    expect(f, 'portal: an open change request says so, never PR', t['release-calendar']['label'], 'Change request open')
    expect(f, 'portal: the source keeps its word, and says how far it got', t['vendor-contracts']['label'], 'Waiting · 0 of 1')
    expect(f, 'portal counts', {k: out['counts'][k] for k in ('failed', 'waiting', 'ready', 'draft', 'review', 'merged', 'closed', 'attention', 'all')},
           {'failed': 0, 'waiting': 1, 'ready': 1, 'draft': 1, 'review': 2, 'merged': 1, 'closed': 1, 'attention': 3, 'all': 7})
    bp = by_name(overview('blueprint', {'state': 'all'}))
    expect(f, 'blueprint: merged without a CD and with no registration file is merged; registered is live',
           {n: (r['label'], r['color']) for n, r in bp.items() if n in ('redis-cache', 'kafka-topic', 'postgres-ha')},
           {'redis-cache': ('Merged', 'violet'), 'kafka-topic': ('Registered', 'green'), 'postgres-ha': ('Draft', 'gray')})
    expect(f, 'blueprint: the pre-claim change request on the blueprints repository is the Blueprint Builder\'s',
           'legacy-bp' in bp, True)
    ctl = by_name(overview('controller', {'state': 'all'}))
    expect(f, 'controller: an open change request is blue, a previewed draft is olive',
           {n: r['color'] for n, r in ctl.items()}, {'pet': 'blue', 'github-teams': 'olive'})
    return f


def check_drafts_are_the_callers():
    f = []
    names = {r['name'] for r in overview('portal', {'state': 'all'})['table']}
    expect(f, 'another person\'s draft is not listed', 'not-mine' in names, False)
    expect(f, 'a published draft is not listed twice', 'shipped-page' in names, False)
    metas = {r['name']: r['meta'] for r in overview('portal', {'state': 'all'})['table']}
    expect(f, 'a released version is shown', metas['team-costs'].startswith('v0.2.0'), True)
    expect(f, 'the CHART_VERSION placeholder is not a version', 'CHART_VERSION' in metas['onboarding-hub'], False)
    anon = overview('portal', {'state': 'all'}, username=None)
    expect(f, 'no username: no drafts, and no error', [r['name'] for r in anon['cardsDrafts']], [])
    return f


def check_chips_and_routes():
    f = []
    out = overview('portal', {'range': '7d', 'q': ''})
    chips = [(c['label'], c['count'], c['active']) for c in out['stateChips']]
    expect(f, 'chips: Needs attention by default, then each state in triage order, then All', chips,
           [('Needs attention', 3, True), ('Waiting', 1, False), ('Ready to publish', 1, False), ('Draft', 1, False),
            ('Change request open', 2, False), ('Merged', 1, False), ('Closed', 1, False), ('All', 7, False)])
    expect(f, 'a chip keeps the range', out['stateChips'][1]['route'], '/portal-builder?state=waiting&range=7d')
    expect(f, 'the default range is not written', overview('portal')['stateChips'][-1]['route'], '/portal-builder?state=all')
    table = overview('blueprint', {'view': 'table', 'q': 'redis'})
    expect(f, 'view chips keep the state and the search',
           [(c['label'], c['active'], c['route']) for c in table['viewChips']],
           [('Summary', False, '/blueprint-builder?q=redis'), ('Full list', True, '/blueprint-builder?view=table&q=redis')])
    # The range is a URL-bound Segmented: the frontend writes ?range= and keeps the other params.
    rng = CH.get('Segmented', 'controller-builder-range')['spec']['widgetData']
    expect(f, 'the range: ?range=, 7d 30d 90d, 30d (the overview\'s default) when absent',
           (rng['queryParam'], [o['value'] for o in rng['options']], rng['defaultValue']), ('range', ['7d', '30d', '90d'], '30d'))
    expect(f, 'the overview no longer builds range routes', 'rangeChips' in overview('controller', {'range': '90d'}), False)
    expect(f, 'an unknown state lists nothing and says so', overview('portal', {'state': 'bogus'})['emptyText'],
           'That is not a state a page can be in. Choose a chip above.')
    return f


def check_full_list_shows_all():
    f = []
    vc = lambda o: [(c['label'], c['active'], c['route']) for c in o['viewChips']]
    act = lambda o: [c['label'] for c in o['stateChips'] if c['active']]
    out = overview('portal', {'view': 'table'})
    expect(f, 'Full list with no ?state shows every row', (out['state'], out['matched'], len(out['table'])), ('all', 7, 7))
    expect(f, 'Full list with no ?state: All is the active chip', act(out), ['All'])
    expect(f, 'Full list with no ?state -> Summary drops the implicit all; Summary -> Full list adds none', vc(out),
           [('Summary', False, '/portal-builder'), ('Full list', True, '/portal-builder?view=table')])
    out = overview('portal')
    expect(f, 'Summary with no ?state still defaults to Needs attention', (out['state'], out['matched'], act(out)), ('attention', 3, ['Needs attention']))
    expect(f, 'Summary with no ?state -> Full list: no ?state, so All', vc(out),
           [('Summary', True, '/portal-builder'), ('Full list', False, '/portal-builder?view=table')])
    out = overview('portal', {'view': 'table', 'state': 'waiting'})
    expect(f, 'Full list with ?state=waiting: the picked state applies and is active', (out['matched'], act(out)), (1, ['Waiting']))
    expect(f, 'an explicit state is kept across the switch, both ways', vc(out),
           [('Summary', False, '/portal-builder?state=waiting'), ('Full list', True, '/portal-builder?state=waiting&view=table')])
    out = overview('portal', {'view': 'table', 'state': 'attention'})
    expect(f, 'Full list with ?state=attention: Needs attention applies and is active', (out['matched'], act(out)), (3, ['Needs attention']))
    expect(f, 'Full list -> Summary: an explicit Needs attention is the Summary default, left out', vc(out)[0][2], '/portal-builder')
    chips = {c['label']: c['route'] for c in overview('portal', {'view': 'table'})['stateChips']}
    expect(f, 'Full list: the Needs attention chip names its state, the All chip is the default and leaves it out',
           (chips['Needs attention'], chips['All']), ('/portal-builder?state=attention&view=table', '/portal-builder?view=table'))
    ctl = overview('controller', {'view': 'table'})
    expect(f, 'a builder-added view keeps the Summary default: from the Full list it drops the implicit all', [c[2] for c in vc(ctl)],
           ['/controller-builder', '/controller-builder?view=table', '/controller-builder?view=restdefs'])
    return f


def check_figures():
    f = []
    out = overview('portal')
    stats = {s['title']: (s['value'], s['tone']) for s in out['stats']}
    expect(f, 'portal figures', stats, {'Publish failed': ('0', 'failed'), 'Needs a step': ('0', 'action'), 'Change request open': ('2', 'review'),
                                        'Drafts': ('2', 'draft'), 'Merged': ('1', 'merged')})
    look = {s['title']: (s['color'], s['highlight']) for s in out['stats']}
    expect(f, 'colour and highlight are the data\'s: only a non-zero alarm is coloured and stands out', look,
           {'Publish failed': ('', False), 'Needs a step': ('', False), 'Change request open': ('', False),
            'Drafts': ('', False), 'Merged': ('', False)})
    cap = {s['title']: s['caption'] for s in out['stats']}
    expect(f, 'oldest open', cap['Change request open'], 'oldest open {age:' + ago(12) + '}')
    expect(f, 'merged in the range', cap['Merged'], '1 merged in the last 30 days')
    expect(f, 'a one-state figure opens its chip', out['stats'][0]['route'], '/portal-builder?state=failed')
    bp = {s['title']: s for s in overview('blueprint')['stats']}
    expect(f, 'blueprint: Drafts counts drafts and ready, captioned with the ready', (bp['Drafts']['value'], bp['Drafts']['caption']),
           ('1', '0 ready to publish'))
    expect(f, 'blueprint: with the onboarding records unreadable (none in the fixture) Registered claims no approved figure', (bp['Registered']['value'], bp['Registered']['caption']), ('1', 'Approved here: could not be read'))
    # A caption with a comma in it is one caption (a YAML flow mapping would split it into two keys).
    expect(f, 'blueprint: the five figures of the board', [t for t in bp], ['Failed', 'To onboard', 'Change request open', 'Drafts', 'Registered'])
    expect(f, 'blueprint: To onboard keeps its whole caption', bp['To onboard']['caption'], 'merged, installed, not approved')
    expect(f, 'a figure of several states that all need attention opens Needs attention', bp['Drafts']['route'], '/blueprint-builder')
    return f


def check_a_blocking_reason_is_failed():
    """No provider reason blocks a publish today, so the red path is reached with a made-up one put into the rule."""
    f = []
    spec = CH.get('RESTAction', 'portal-builder-overview')['spec']
    saved = spec['filter']
    expect(f, 'the rule is where the test puts the reason', saved.count('def blockingReasons: [];'), 1)
    spec['filter'] = saved.replace('def blockingReasons: [];', 'def blockingReasons: ["ReconcileError"];')
    try:
        out = overview('portal')
        stat = out['stats'][0]
        expect(f, 'a publish that cannot go on is a red figure that opens its chip',
               (stat['title'], stat['value'], stat['color'], stat['highlight'], stat['route']),
               ('Publish failed', '1', 'red', True, '/portal-builder?state=failed'))
        expect(f, 'and a red card saying how far it got', (out['cardsHead'][0]['label'], out['cardsHead'][0]['color']),
               ('Publish failed · 0 of 1', 'red'))
    finally:
        spec['filter'] = saved
    return f


def check_cards():
    f = []
    out = overview('portal', {'state': 'all'})
    expect(f, 'cards in triage order, newest first within a state', [r['name'] for r in rows(out)],
           ['vendor-contracts', 'team-costs', 'onboarding-hub', 'release-calendar', 'feat: incident-wall', 'finops-weekly', 'old-landing'])
    expect(f, 'only drafts in the drafts list', [r['name'] for r in out['cardsDrafts']], ['team-costs', 'onboarding-hub'])
    d = out['cardsDrafts'][0]
    parts = ('Head', 'Drafts', 'Tail')
    expect(f, 'one card to a row: no list is split', [out[f'cards{p}Lead'] for p in parts], [[], [], []])
    bp = overview('blueprint', {'state': 'all'})
    expect(f, 'two to a row: every list is even, and an odd one gave its first card a row of its own',
           [(len(bp[f'cards{p}']) % 2, len(bp[f'cards{p}Lead']) <= 1) for p in parts], [(0, True)] * 3)
    expect(f, 'CONTROL: the fixture has an odd list', any(bp[f'cards{p}Lead'] for p in parts), True)
    expect(f, 'a draft card resumes its record', (d['href'], d['recordName'], d['cta']),
           ('/portal-builder/compose?resume=draft-page-admin-team-costs', 'draft-page-admin-team-costs', 'Publish'))
    head = out['cardsHead'][0]
    expect(f, 'a waiting publish says why', (head['label'], head['icon'], head['description']),
           ('Waiting · 0 of 1', 'fa-clock', 'Some files couldn’t be written yet. The platform keeps trying.'))
    rest = CH.get('Listy', 'portal-builder-cards-drafts')['spec']['widgetData']['actions']['rest'][0]
    target = next(r for r in CH.get('Listy', 'portal-builder-cards-drafts')['spec']['resourcesRefs']['items'] if r['id'] == rest['resourceRefId'])
    name = tbi.jq(rest['payloadToOverride'][0]['value'][2:-1].strip(), {'json': d})
    expect(f, 'Discard asks first, then deletes the card\'s own record in the sandbox',
           (rest['requireConfirmation'], target['verb'], target['resource'], name, rest['payloadToOverride'][1]['value']),
           (True, 'DELETE', 'configmaps', 'draft-page-admin-team-costs', SANDBOX))
    # BLD-1: every DELETE of a draft carries the same label and opens a confirmation in the action's own words.
    for name in [d['metadata']['name'] for d in CH.docs if d['kind'] == 'Listy' and (d['metadata']['name'].startswith('my-drafts-') or d['metadata']['name'].endswith(('-builder-cards-drafts', '-builder-cards-drafts-lead')))]:
        w = CH.get('Listy', name)['spec']['widgetData']
        act = next(a for a in w['actions']['rest'] if a['id'] == 'discard')
        conf = act.get('confirmation', {})
        expect(f, f'{name}: Discard is the one label', [a['label'] for a in w['itemTemplate']['rowActions'] if a['actionId'] == 'discard'], ['Discard'])
        expect(f, f'{name}: Discard confirms in its own words', (act['requireConfirmation'], conf.get('title'), conf.get('okLabel')),
               (True, 'Discard this draft?', 'Discard'))
        expect(f, f'{name}: the confirmation is keyed', sorted(k for k in conf if k.endswith('Key')), ['messageKey', 'okLabelKey', 'titleKey'])
        expect(f, f'{name}: the title names the clicked draft', conf.get('titleParams'), {'name': '${name}'})
        expect(f, f'{name}: discarding an open draft asks for its name', conf.get('typeToConfirm'), None if name.endswith('-published') else {'value': '${name}'})
    published = CH.get('Listy', 'my-drafts-page-published')['spec']['widgetData']['actions']['rest'][0]['confirmation']['message']
    expect(f, 'a published draft says its change request is not touched', 'change request is not touched' in published, True)
    drafts = CH.get('Listy', 'portal-builder-cards-drafts')['spec']['widgetData']
    expect(f, 'drafts can be resumed and discarded', [a['actionId'] for a in drafts['itemTemplate']['rowActions']], ['resume', 'discard'])
    # A navigate path that starts with ${ is jq over the widget, not the row: Resume must fill a
    # placeholder from the row, and land where the card's own href does.
    for key in ('portal', 'blueprint', 'controller'):
        resume = CH.get('Listy', f'{key}-builder-cards-drafts')['spec']['widgetData']['actions']['navigate'][0]['path']
        expect(f, f'{key}: Resume fills the row\'s record into the path', resume,
               f"/{key}-builder/compose?resume=${{recordName}}")
    expect(f, 'Resume lands where the card does', '/portal-builder/compose?resume=${recordName}'.replace('${recordName}', d['recordName']), d['href'])
    for part in ('head', 'tail'):
        w = CH.get('Listy', f'portal-builder-cards-{part}')['spec']['widgetData']
        expect(f, f'{part}: no row action, a call to action', ('rowActions' in w['itemTemplate'], w['itemTemplate'].get('cardCta')), (False, '{cta}'))
    card = CH.get('Card', 'portal-builder-list-card')
    items = tbi.widget(CH, 'Card', 'portal-builder-list-card', 'items', out, {})
    expect(f, 'the list card mounts the three lists', [i['resourceRefId'] for i in items],
           ['portal-builder-state-chips', 'portal-builder-cards-head', 'portal-builder-cards-drafts', 'drafts-no-timer-note', 'portal-builder-cards-tail',
            'portal-builder-published-label', 'my-drafts-page-published'])
    expect(f, 'the note that nothing is deleted on a timer sits under the drafts, only when there are drafts, and is declared',
           ([i['resourceRefId'] for i in tbi.widget(CH, 'Card', 'portal-builder-list-card', 'items', {**out, 'cardsDrafts': []}, {})].count('drafts-no-timer-note'),
            'drafts-no-timer-note' in [r['id'] for r in card['spec']['resourcesRefs']['items']]), (0, True))
    table = tbi.widget(CH, 'Card', 'portal-builder-list-card', 'items', overview('portal', {'view': 'table'}), {})
    expect(f, 'Full list', [i['resourceRefId'] for i in table], ['portal-builder-state-chips', 'portal-builder-table'])
    empty = tbi.widget(CH, 'Card', 'portal-builder-list-card', 'items', overview('portal', {'state': 'live'}), {})
    expect(f, 'empty', [i['resourceRefId'] for i in empty][:2], ['portal-builder-state-chips', 'portal-builder-empty'])
    expect(f, 'the list card names its pieces', card['spec']['widgetData']['extraRefId'], 'portal-builder-view-chips')
    return f


def check_search_and_charts():
    f = []
    out = overview('portal', {'state': 'all', 'q': 'CALENDAR'})
    expect(f, 'the search narrows before counting', (out['counts']['all'], [r['name'] for r in out['table']]), (1, ['release-calendar']))
    expect(f, 'the search is a substring of the name', overview('portal', {'state': 'all', 'q': 'zzz'})['emptyText'],
           'Nothing matches "zzz". Clear the search to see everything.')
    for rng, n in (('7d', 7), ('30d', 30), ('90d', 13)):
        trend = overview('portal', {'range': rng})['trend']
        expect(f, f'{rng}: two series of {n} buckets', len(trend), 2 * n)
    trend = overview('portal')['trend']
    expect(f, 'published and merged in 30 days', (sum(p['v'] for p in trend if p['series'] == 'Published'),
                                                  sum(p['v'] for p in trend if p['series'] == 'Merged')), (4, 1))
    out = overview('portal')
    expect(f, 'time to merge: finops-weekly, 4 days', ([p['v'] for p in out['ttm']], out['ttmText']), ([4.0], 'median 4 days in the last 30 days'))
    expect(f, 'waiting longest, oldest first', [w['name'] for w in out['waiting']],
           ['feat: incident-wall', 'release-calendar', 'team-costs', 'vendor-contracts'])
    expect(f, 'by state', out['byState'], [{'state': s, 'count': c} for s, c in
                                          (('Waiting', 1), ('Ready to publish', 1), ('Draft', 1), ('Change request open', 2), ('Merged', 1), ('Closed', 1))])
    expect(f, 'the donut\'s legend holds only the states it draws, each in the cards\' colour', out['byStateColors'],
           {'Waiting': 'orange', 'Ready to publish': 'olive', 'Draft': 'gray', 'Change request open': 'blue', 'Merged': 'violet', 'Closed': 'magenta'})
    cards = {r['name']: r['color'] for r in rows(overview('portal', {'state': 'all'}))}
    expect(f, 'one state, one colour: card and slice', (cards['team-costs'], cards['finops-weekly']), ('olive', 'violet'))
    # CHART-1/CHART-3: the bucket that holds now is still filling (partial); time to merge has every bucket
    # of the trend, a bucket with no merge as no data (null, missing), never left out or drawn as 0.
    trend_w = tbi.widget(CH, 'LineChart', 'portal-builder-trend', 'data', out, {})
    last = max(p['t'] for p in trend_w)
    expect(f, 'the trend: the newest bucket partial, the others whole', ({p['t'] for p in trend_w if p.get('slot') == 'partial'},
           len([p for p in trend_w if 'slot' in p])), ({last}, 2))
    ttm_w = tbi.widget(CH, 'LineChart', 'portal-builder-ttm', 'data', out, {})
    merged = {p['t'] for p in out['ttm']}
    # A hatched band over a real point reads as a contradiction: with a median to show, the chart draws only the buckets that have one;
    # with none, every bucket of the trend is no data (null, missing), never left out or drawn as 0.
    expect(f, 'time to merge: with a merge, only the buckets that have a median', ([p['t'] for p in ttm_w], [p['v'] for p in ttm_w], {p.get('slot') for p in ttm_w} - {'partial', None}),
           (sorted(merged), [4.0], set()))
    ttm_none = tbi.widget(CH, 'LineChart', 'portal-builder-ttm', 'data', {**out, 'ttm': []}, {})
    expect(f, 'time to merge: no merge at all, every bucket is no data', ([p['t'] for p in ttm_none], {(p['v'], p.get('slot')) for p in ttm_none if p['t'] != last}),
           (sorted({p['t'] for p in trend}), {(None, 'missing')}))
    for tick, name in (('scale', 'y'), ('axis', 'y')):
        ticks = lambda o: tbi.widget(CH, 'LineChart', 'portal-builder-trend', f'{tick}.{name}.tickCount', o, {})
        expect(f, f'trend {tick}.y.tickCount keeps counts on whole numbers', [ticks({**out, 'trend': [{**p, 'v': v} for p in out['trend'][:1] for v in (0,)]}), ticks({**out, 'trend': [{**out['trend'][0], 'v': 1}]}),
               ticks({**out, 'trend': [{**out['trend'][0], 'v': 2}]}), ticks({**out, 'trend': [{**out['trend'][0], 'v': 9}]})], [1, 1, 2, 4])
    for name in ('portal-builder-trend', 'portal-builder-ttm'):
        spec = CH.get('LineChart', name)['spec']['widgetData']
        expect(f, f'{name}: unsmoothed, with a slot field', (spec.get('shapeField'), spec.get('area'), spec.get('slotField')), (None, None, 'slot'))
    # One body for the three builders (bands across the full width): the list, the charts in one row, then the builder's own last card
    # (the Blueprint Builder's notes, BLD-2; nothing to say for the others).
    main = lambda key, out: [(i['resourceRefId'].replace(f'{key}-builder-', ''), i['size'], i.get('md'), i.get('xs')) for i in tbi.widget(CH, 'Row', f'{key}-builder-main', 'items', out, {})]
    expect(f, 'blueprint: the list full width, four charts in pairs (twelve at medium widths and up, a full row on a phone), the notes full width last',
           main('blueprint', overview('blueprint', {'state': 'all'})),
           [('list-card', 24, None, None), ('by-state-card', 6, 12, 24), ('trend-card', 6, 12, 24), ('ttm-card', 6, 12, 24), ('waiting-card', 6, 12, 24), ('good-card', 24, None, None)])
    expect(f, 'portal: the same bands, the four charts in pairs and the unowned drafts across the full width last',
           main('portal', overview('portal', {'state': 'all'})),
           [('list-card', 24, None, None), ('by-state-card', 6, 12, 24), ('trend-card', 6, 12, 24), ('ttm-card', 6, 12, 24), ('waiting-card', 6, 12, 24), ('unowned-drafts-card', 24, None, None)])
    expect(f, 'controller: the same bands, the RestDefinitions by API group across the full width last',
           [m[0] for m in main('controller', overview('controller', {'state': 'all'}))],
           ['list-card', 'by-state-card', 'trend-card', 'ttm-card', 'waiting-card', 'groups-card'])
    odd = overview('portal', {'state': 'all'}); odd = {**odd, 'waiting': []}
    expect(f, 'an odd number of charts (nothing waits): the last chart takes the full row, no half-empty row',
           [(m[0], m[2]) for m in main('portal', odd)][1:4], [('by-state-card', 12), ('trend-card', 12), ('ttm-card', 24)])
    expect(f, 'the row stretches, so the two cards of a pair are the same height',
           CH.get('Row', 'portal-builder-main')['spec']['widgetData'].get('alignment'), 'stretch')
    for key, own in (('portal', 'unowned-drafts-card'), ('controller', 'controller-builder-groups-card')):
        none = overview(key, {'q': 'zzz-no-match'})
        expect(f, f'{key}: with nothing to chart the body holds the list and the builder\'s own card, full width', [(m[0], m[1]) for m in main(key, none)],
               [('list-card', 24), (own.replace(f'{key}-builder-', ''), 24)])
    expect(f, 'blueprint: the list and the notes, and no chart, when nothing matches',
           [m[0] for m in main('blueprint', overview('blueprint', {'q': 'zzz-no-match'}))], ['list-card', 'good-card'])
    expect(f, 'the Unowned drafts card wears the eyebrow title its siblings do (C17)',
           CH.get('Card', 'unowned-drafts-card')['spec']['widgetData'].get('titleVariant'), 'eyebrow')
    expect(f, 'and its list leaves no \"No data\" body when nothing is left', CH.get('Listy', 'unowned-drafts')['spec']['widgetData'].get('hideWhenEmpty'), True)
    narrowed = overview('portal', {'q': 'calendar'})
    expect(f, 'the search narrows the trend and time to merge',
           (sum(p['v'] for p in narrowed['trend']), narrowed['ttm'], narrowed['ttmText']), (1, [], 'no merge in the last 30 days'))
    return f


def check_widgets_declare_the_page():
    """Every widget reachable from the three page roots declares the filter keys; every one that
    reads an overview asks as the caller. The guides exist, outside the pages."""
    f = []
    for root, key in (('page-portal-builder', 'portal'), ('page-blueprint-builder', 'blueprint'), ('page-kog-builder', 'controller')):
        page = CH.get('Flex', root)
        expect(f, f'{root}: filter keys', page['metadata']['annotations'].get('krateo.io/filter-keys'), ','.join(KEYS))
        seen, todo = set(), [(page['kind'], root)]
        while todo:
            kind, name = todo.pop()
            if (kind, name) in seen:
                continue
            seen.add((kind, name))
            doc = next((d for d in CH.docs if d.get('kind') == kind and d['metadata']['name'] == name), None)
            if doc is None:
                continue
            spec = doc['spec']
            # Resolved as snowplow serves it, for the CRD check (--crds): over the overview of every
            # row, or as authored when it templates nothing.
            src = (spec.get('apiRef') or {}).get('name', '')
            if src.endswith('-builder-overview'):
                tbi.resolved_widget(CH, kind, name, overview(key, {'state': 'all'}), {}, f'{kind} {name}')
            elif not spec.get('widgetDataTemplate'):
                tbi.RESOLVED.append((f'{kind} {name} (as authored)', doc))
            if spec.get('keyExtras') != KEYS:
                f.append(f'{kind} {name}: keyExtras {spec.get("keyExtras")!r}, want {KEYS!r}')
            if (spec.get('apiRef') or {}).get('name', '').endswith('-builder-overview') and spec.get('identityContext') != ['username']:
                f.append(f'{kind} {name} reads the overview without the caller\'s identity')
            for ref in (spec.get('resourcesRefs') or {}).get('items') or []:
                if ref.get('apiVersion', '').startswith('widgets.templates.krateo.io'):
                    kinds = {d['kind'] for d in CH.docs if d['metadata']['name'] == ref['name'] and d.get('kind') != 'RESTAction'}
                    todo += [(k, ref['name']) for k in kinds]
        if not any(n == f'{key}-builder-table' for _, n in seen):
            f.append(f'{root}: the Full list is not reachable')
    expect(f, 'the guides are the Builders\' own (spec.guide), not widgets of this chart',
           [d['metadata']['name'] for d in CH.docs if 'guide' in d['metadata']['name']], [])
    return f


def check_what_the_old_pages_had():
    """The three things the builder pages showed before the dashboards, still there."""
    f = []
    items = lambda key, out: [i['resourceRefId'] for i in tbi.widget(CH, 'Card', f'{key}-builder-list-card', 'items', out, {})]
    # 1. The caller's published drafts, under the Summary, each with Discard (one label for the one DELETE).
    out = overview('portal', {'state': 'all'})
    expect(f, 'the caller\'s published drafts are counted', out['published'], 1)
    expect(f, 'under the Summary: the published drafts', items('portal', out)[-2:],
           ['portal-builder-published-label', 'my-drafts-page-published'])
    expect(f, 'even when the state has nothing', items('portal', overview('portal', {'state': 'live'}))[-2:],
           ['portal-builder-published-label', 'my-drafts-page-published'])
    expect(f, 'not in the Full list', 'my-drafts-page-published' in items('portal', overview('portal', {'view': 'table'})), False)
    expect(f, 'none published: no section', items('blueprint', overview('blueprint', {'state': 'all'}))[-1], 'blueprint-builder-cards-tail')
    pub = CH.get('Listy', 'my-drafts-page-published')['spec']
    expect(f, 'a published draft can be removed, under the label every hub uses', [a['label'] for a in pub['widgetData']['itemTemplate']['rowActions']], ['Discard'])
    expect(f, 'the published list declares the page', pub.get('keyExtras'), ['state', 'range', 'view', 'q'])
    # 2. Every RestDefinition, with why it is not Ready: the Controller Builder's own view.
    rd = overview('controller', {'view': 'restdefs', 'state': 'failed', 'range': '7d'})
    expect(f, 'RestDefinitions is a view of the Controller Builder', [(c['label'], c['active'], c['route']) for c in rd['viewChips']],
           [('Summary', False, '/controller-builder?state=failed&range=7d'), ('Full list', False, '/controller-builder?state=failed&range=7d&view=table'),
            ('RestDefinitions', True, '/controller-builder?state=failed&range=7d&view=restdefs')])
    expect(f, 'the view shows the table alone', items('controller', rd), ['kog-restdefinitions'])
    expect(f, 'a figure leads back to the list', rd['stats'][0]['route'], '/controller-builder?state=failed&range=7d')
    expect(f, 'only the Controller Builder has it', (overview('portal', {'view': 'restdefs'})['view'], len(overview('portal')['viewChips'])), ('', 2))
    expect(f, 'the search narrows the RestDefinitions too', [r['name'] for r in tbi.resolve(CH, 'kog-restdefinitions', {'restdefs': {'items': [
        {'metadata': {'name': 'pets-pet', 'namespace': 'team-a'}, 'spec': {'resourceGroup': 'petstore.example.io'}},
        {'metadata': {'name': 'teams', 'namespace': 'team-b'}, 'spec': {'resourceGroup': 'github.example.io'}}]}}, {'q': 'PETSTORE'})['rows']],
           ['pets-pet'])
    reasons = [c['title'] for c in CH.get('Table', 'kog-restdefinitions')['spec']['widgetData']['columns']]
    expect(f, 'the table says why one is not Ready', 'Reason' in reasons, True)
    bars = CH.get('Listy', 'controller-builder-groups')['spec']['widgetData']['itemTemplate']
    expect(f, 'a bar opens the view', bars.get('navigateTo'), '/controller-builder?view=restdefs')
    # 3. Why a publish failed, in the Full list too.
    why = {r['name']: r['why'] for r in overview('portal', {'state': 'all', 'view': 'table'})['table']}
    expect(f, 'a waiting row says why', why['vendor-contracts'], 'Some files couldn’t be written yet. The platform keeps trying.')
    expect(f, 'any other row is blank', why['release-calendar'], '')
    cols = [c['valueKey'] for c in CH.get('Table', 'portal-builder-table')['spec']['widgetData']['columns']]
    expect(f, 'the Full list has a Why column', cols[:3], ['name', 'status', 'why'])
    return f


def check_what_the_review_asked():
    """portal#510's review: each case the first version got wrong."""
    f = []
    t = lambda out: by_name(out)
    # A publish with no change request yet. Not synced is a wait that needs attention, with the provider's sentence and
    # the file to open; neither that nor publishing is "In review".
    refused = f'/resources/{tbi.NS}/git.krateo.io/v1alpha1/localresources/publish-slow-bp-Chart.yaml-root'
    for what, synced, want in [
        ('not synced yet', [], ('Publishing · 0 of 1', 'The files are being written to the branch.', '', False)),
        ('not synced, the provider keeps trying', [{'type': 'Synced', 'status': 'False', 'reason': 'MadeUp', 'message': 'observe failed: something made up'}],
         ('Waiting · 0 of 1', 'Some files couldn’t be written yet. The platform keeps trying.', refused, True)),
    ]:
        slow = local_resource('publish-slow-bp', 'blueprint', days=0.5)
        slow['status']['conditions'] = [{'type': 'Ready', 'status': 'False', 'reason': 'MadeUp'}] + synced
        pubs = {'items': PUBLISHES + [slow]}
        out = overview('blueprint', {'state': 'all'}, publishes=pubs)
        row = t(out)['slow-bp']
        waits = 'slow-bp' in t(overview('blueprint', {'state': 'attention'}, publishes=pubs))
        expect(f, f'{what}: label, sentence, link, needs attention', (row['label'], row['why'], row['href'], waits), want)
        expect(f, f'{what}: counted under the same word as its pill, not in review',
               [(c['label'], c['count']) for c in out['stateChips'] if c['label'] in ('Publishing', 'Waiting') and c['count']].count((want[0].split(' ')[0], 1)), 1)
    # A failed controller whose Ready kind needs credentials: the failure is its Why, not the note.
    broken = ctl.restdef('pets-store', 'pets', ready='False', gen='Store', synced='False')
    broken['status']['conditions'][-1]['message'] = 'cannot reach https://petstore.example.io: 401 Unauthorized <html><body>denied</body></html>'
    def controller(*restdefs):
        return overview('controller', {'state': 'all'}, cds=ctl.items(ctl.cd('pet', ready='True')),
                        installs=ctl.items(ctl.claim('pets', 'pet')), restdefs=ctl.items(*restdefs), configs=ctl.items())
    out = controller(ctl.restdef('pets-pet', 'pets', auth=True), broken)
    row = t(out)['pet']
    expect(f, 'a failed controller says what failed, never the credentials note, and opens the failing kind',
           (row['label'], row['why'], row['href']),
           ('Failed', 'Cannot reach https://petstore.example.io: 401 Unauthorized.',
            '/resources/team-a/ogen.krateo.io/v1alpha1/restdefinitions/pets-store'))
    # After the merge, the platform's work is merged (violet), not "Change request open".
    out = controller(ctl.restdef('pets-pet', 'pets', ready='False', reason='Unavailable'))
    expect(f, 'an Installed controller is merged, not open', (t(out)['pet']['label'], t(out)['pet']['color'], out['counts']['review']),
           ('Installed', 'violet', 0))
    # NO TWO STATEMENTS CONTRADICT: the RestDefinitions could not be read, so the row says "Not readable"; no figure above it may count it as "Change request open" (or anything else it is not known to be).
    out = overview('controller', {'state': 'all'}, cds=ctl.items(ctl.cd('pet', ready='True')), installs=ctl.items(ctl.claim('pets', 'pet')), restdefs='ERROR', configs=ctl.items())
    expect(f, 'an installed controller whose RestDefinitions could not be read: the row says Not readable and no tile or chip counts it as a change request open',
           (t(out)['pet']['label'], t(out)['pet']['color'], out['counts']['review'], out['counts'].get('unread'), [c['label'] for c in out['stateChips'] if c['key'] == 'unread'], [c['labelKey'] for c in out['stateChips'] if c['key'] == 'unread']),
           ('Not readable', 'orange', 0, 1, ['Not readable'], ['app.builders.state.not-readable']))
    out = controller(ctl.restdef('pets-pet', 'pets'))
    expect(f, 'a Ready controller is live, the only green', (t(out)['pet']['label'], t(out)['pet']['color']), ('Ready', 'green'))
    reconciling = {'metadata': {'name': 'redis-cache', 'namespace': tbi.NS}, 'spec': {'chart': {'version': '0.3.0'}},
                   'status': {'conditions': [{'type': 'Ready', 'status': 'False'}]}}
    out = overview('blueprint', {'state': 'all'}, cds={'items': CDS['items'] + [reconciling]})
    expect(f, 'a Reconciling blueprint is merged, not open', (t(out)['redis-cache']['label'], t(out)['redis-cache']['color']),
           ('Reconciling', 'violet'))
    # A step due, and a close the provider does not call merged: the step stays, never "Merged".
    pubs = {'items': PUBLISHES + [local_resource('publish-new-bp', 'blueprint', reg=True, days=1),
                                  local_resource('publish-maybe-bp', 'blueprint', reg=True, days=1),
                                  local_resource('publish-maybe-page', 'page', reg=True, days=1)]}
    prs = {'items': PRS['items'] + [pr('publish-new-bp', 95, 'closed', merged=True, merged_at=ago(0.5), days=1),
                                    pr('publish-maybe-bp', 96, 'closed', days=1), pr('publish-maybe-page', 210, 'closed', days=1)]}
    out = overview('blueprint', {'state': 'all'}, publishes=pubs, prs=prs)
    rows_ = t(out)
    expect(f, 'needs a step: To install, orange', (rows_['new-bp']['label'], rows_['new-bp']['color'], rows_['new-bp']['next']),
           ('To install', 'orange', 'Install'))
    expect(f, 'closed, merge not reported: the step if merged, no merge date',
           (rows_['maybe-bp']['label'], rows_['maybe-bp']['next'], rows_['maybe-bp']['mergedAt']),
           ('Closed · install if merged', 'Install if merged', ''))
    expect(f, '... and its card does not say Merged',
           next(c for c in rows(out) if c['name'] == 'maybe-bp')['description'].startswith('Closed, and the provider does not report'), True)
    expect(f, 'merged and not installed are the Needs a step chip (no tile: the board draws five)', (out['counts']['action'], [c['label'] for c in out['stateChips'] if c['key'] == 'action']), (2, ['Needs a step']))
    page = overview('portal', {'state': 'all'}, publishes=pubs, prs=prs)
    expect(f, 'a page closed with no merge reported is not counted merged',
           (t(page)['maybe-page']['label'], next(s for s in page['stats'] if s['title'] == 'Merged')['value']),
           ('Closed · merge not reported', '1'))
    # Each pre-claim change request on exactly one page.
    expect(f, 'a pre-claim change request on any blueprints repository is a blueprint, not a page',
           ('acme-bp' in t(overview('blueprint', {'state': 'all'})), 'feat: acme-bp' in t(overview('portal', {'state': 'all'}))), (True, False))
    # A failed read: never zeros.
    out = overview('portal', {'state': 'all'}, publishes='ERROR')
    expect(f, 'a failed read: every figure says so, and opens nothing',
           {(s['value'], s['caption'], s['color'], s['route']) for s in out['stats']}, {('', 'could not be read', 'orange', '')})
    expect(f, '... and readError says why', out['readError'], 'access was denied')
    empty = overview('portal', {'state': 'all'}, username=None, publishes='ERROR', prs='ERROR')
    expect(f, 'nothing read: the list says it could not be read, not "nothing built"', empty['emptyText'],
           'What the Portal Builder built could not be read (access was denied). Reload the page, or ask an administrator for access.')
    missing = tbi.resolve(CH, 'portal-builder-overview', {k: v for k, v in responses().items() if k != 'publishes'},
                          {'username': 'admin', 'publishesError': {'message': 'the server could not find the requested resource (404)'}})
    expect(f, 'a 404 (no git-provider) is none, not a failed read', (missing['readError'], missing['stats'][0]['caption']),
           ('', 'no change request opened'))
    return f


CHECKS = [check_states_and_sources, check_what_the_review_asked, check_what_the_old_pages_had, check_drafts_are_the_callers, check_chips_and_routes, check_full_list_shows_all, check_figures, check_a_blocking_reason_is_failed, check_cards,
          check_search_and_charts, check_widgets_declare_the_page]

CH = None


def tbi_docs_steps():
    return [dict(a, hub=key) for key in ('blueprint', 'portal', 'controller') for a in CH.get('RESTAction', f'{key}-builder-overview')['spec']['api'] if a['name'] == 'docsLinks']


def check_onboarding_and_the_next_step():
    """BLD-2: a registered blueprint nobody approved here is one to onboard; the hub says its path and gives the
    row its one next-step button. Without the records, nothing is claimed."""
    f = []

    def rec(name, approved):
        data = {'chart.version': '0.1.0', **({'approved.digest': 'sha256:' + 'ab' * 32} if approved else {})}
        return {'metadata': {'name': f'blueprint-record-{name}', 'namespace': 'krateo-blueprint-records'}, 'data': data}

    def run(records):
        return tbi.resolve(CH, 'blueprint-builder-overview', {**responses(), 'blueprintRecords': records}, {'username': 'admin', 'state': 'all'})

    # kafka-topic is the registered one in the fixtures.
    known = by_name(run({'items': [rec('redis-cache', True)]}))
    expect(f, 'records read, no approval: registered is to onboard, with Onboard and its route',
           (known['kafka-topic']['label'], known['kafka-topic']['cta'], known['kafka-topic']['href']),
           ('To onboard', 'Onboard', '/blueprints/onboard?name=kafka-topic'))
    expect(f, 'to onboard is its own state: orange and counted as one, and not as registered (the figure and the chip count the same set)',
           (known['kafka-topic']['color'], run({'items': []})['counts']['onboard'], [s['value'] for s in run({'items': []})['stats'] if s['title'] == 'Registered']), ('orange', 1, ['0']))
    expect(f, 'the path of a blueprint to onboard', known['kafka-topic']['path'], 'Onboarding')
    cards_ = {r['name']: r for r in rows(run({'items': [rec('kafka-topic', True)]}))}
    cards_['to-onboard'] = {r['name']: r for r in rows(run({'items': []}))}['kafka-topic']
    expect(f, 'a card\'s call to action names its catalog key (the English word stays the fallback)', [(cards_[n]['cta'], cards_[n]['ctaKey']) for n in ('to-onboard', 'kafka-topic')], [('Onboard', 'app.builders.step.onboard'), ('Open blueprint', 'app.builders.step.open-blueprint')])
    approved = by_name(run({'items': [rec('kafka-topic', True)]}))
    expect(f, 'approved here: still registered, green, path says so, one button to open it',
           (approved['kafka-topic']['label'], approved['kafka-topic']['color'], approved['kafka-topic']['cta'], approved['kafka-topic']['path'], approved['kafka-topic']['ns']),
           ('Registered', 'green', 'Open blueprint', 'Approved here', tbi.NS))
    # THE PATH SAYS Krateo certified only when the catalog entry says so (certified "true"), whatever the onboarding records hold
    def cm(**ents):
        data = {'blueprints-index.json': json.dumps(tbi.index({n: [dict({'name': n, 'version': '1.0.0', 'urls': [f'https://x.example/{n}-1.0.0.tgz']}, **extra)] for n, extra in ents.items()})),
                'operators-index.json': json.dumps(tbi.index({}))}
        return {'apiVersion': 'v1', 'kind': 'ConfigMap', 'data': data}
    def certrun(catalog, records):
        return by_name(tbi.resolve(CH, 'blueprint-builder-overview', {**responses(), 'catalog': catalog, 'blueprintRecords': records}, {'username': 'admin', 'state': 'all'}))
    cert_yes = certrun(cm(**{'kafka-topic': {'certified': 'true'}}), {'items': []})
    expect(f, 'the catalog says certified: the path says Krateo certified, even with no approval record', (cert_yes['kafka-topic']['path'], cert_yes['kafka-topic'].get('pathKey')), ('Krateo certified', 'app.builders.path.certified'))
    expect(f, 'CONTROL: listed in the catalog but not certified: the path is still the onboarding one', certrun(cm(**{'kafka-topic': {}}), {'items': []})['kafka-topic']['path'], 'Onboarding')
    expect(f, 'CONTROL: certified "false" is not certified', certrun(cm(**{'kafka-topic': {'certified': 'false'}}), {'items': [rec('kafka-topic', True)]})['kafka-topic']['path'], 'Approved here')
    expect(f, 'CONTROL: another chart certified does not certify this one', certrun(cm(**{'other': {'certified': 'true'}}), {'items': []})['kafka-topic']['path'], 'Onboarding')
    # The records could not be read: no claim either way (the fixture's default has no records step at all).
    unread = by_name(tbi.resolve(CH, 'blueprint-builder-overview', {**responses()}, {'username': 'admin', 'state': 'all'}))
    expect(f, 'records not read: registered stays registered, path says only that',
           (unread['kafka-topic']['label'], unread['kafka-topic']['cta'], unread['kafka-topic']['path']),
           ('Registered', 'Open blueprint', 'Registered'))
    # THE APPROVED COUNT is approved records only: a certified blueprint with no record is To onboard and not counted; with the records unreadable no number is claimed.
    def regstat(catalog, records):
        resp = {**responses(), 'catalog': catalog}
        if records is not None:
            resp['blueprintRecords'] = records
        return {x['title']: x for x in tbi.resolve(CH, 'blueprint-builder-overview', resp, {'username': 'admin', 'state': 'all'})['stats']}['Registered']
    cert_cat = cm(**{'kafka-topic': {'certified': 'true'}})
    unread_cert = regstat(cert_cat, None)
    expect(f, 'records unreadable and one certified: no "1 Approved here", the caption says what could not be read (the Approved here count), beside a figure that is known',
           (unread_cert['caption'], unread_cert['captionKey']), ('Approved here: could not be read', 'app.builders.tile.caption-approved-unread'))
    cert_norec = regstat(cert_cat, {'items': []})
    expect(f, 'CONTROL: records read, certified with no approval record: not counted as approved here', (cert_norec['caption'], cert_norec['captionParams']), ('0 Approved here', {'count': 0}))
    cert_rec = regstat(cert_cat, {'items': [rec('kafka-topic', True)]})
    expect(f, 'CONTROL: certified and approved: counted once', (cert_rec['caption'], cert_rec['captionParams']), ('1 Approved here', {'count': 1}))
    expect(f, 'the Details cell no longer carries the English "in the marketplace"', ['marketplace' in (r.get('meta') or '') for r in rows(run({'items': []}))], [False] * len(rows(run({'items': []}))))
    tbl = CH.get('Table', 'blueprint-builder-table')['spec']['widgetData']['columns']
    # The publish sentence is long: its two columns wrap at a set width and the table takes the page's, not its content's.
    # (The certification path heading is then whole without a minimum width of its own; seen in Italian at 1240.)
    expect(f, 'the Details column wraps at a set width, and the table is not sized by its content',
           ([(c.get('wrap'), c.get('width')) for c in tbl if c['valueKey'] == 'meta'], CH.get('Table', 'blueprint-builder-table')['spec']['widgetData']['fitContent']),
           ([(True, 340)], False))
    expect(f, 'a merged row with a change request keeps the whole-row link as its step',
           (unread['redis-cache']['cta'], unread['redis-cache']['path']), ('Open change request', 'Community'))
    # The table: one button per row, drawn by the row's own cell.
    w = CH.get('Table', 'blueprint-builder-table')['spec']['widgetData']
    expect(f, 'the blueprint table has a button per next step, each drawn by its own cell',
           [(a['label'], a['visibleWhenKey']) for a in w['rowActions']],
           [('Resume', 'showResume'), ('Publish', 'showPublish'), ('Install', 'showInstall'), ('Onboard', 'showOnboard'), ('Open blueprint', 'showOpenBlueprint'),
            ('Open change request', 'showOpenChangeRequest'), ('See why', 'showSeeWhy'), ('Open', 'showOpenRow')])
    expect(f, 'no path starts with a placeholder (it would be read as jq over the widget, not the row)',
           [n['path'] for n in w['actions']['navigate'] if n.get('path', '').startswith('${')], [])
    expect(f, 'the link buttons follow the row\'s own href cell, and the table has no Next step column',
           ([(n['id'], n.get('pathValueKey')) for n in w['actions']['navigate'] if n.get('pathValueKey')], [c['valueKey'] for c in w['columns']]),
           ([('open-change-request', 'href'), ('see-why', 'href'), ('open-row', 'href')], ['name', 'status', 'meta', 'path', 'at']))
    cells = tbi.widget(CH, 'Table', 'blueprint-builder-table', 'dataSource', overview('blueprint', {'state': 'all'}), {})
    chips = sorted({c['stringValue'] for row in cells for c in row if c['valueKey'] == 'status'})
    expect(f, 'the blueprint table\'s Status chips are short, so they fit on a phone', [c for c in chips if len(c) > 12], [])
    expect(f, 'and the short ones are the ones named', bool({'To publish', 'In review'} & set(chips)), True)
    # BLD-2: first use, the three steps, the guide only when configured; the card of a to-onboard row says Onboard.
    nothing = dict(prs={'items': []}, publishes={'items': []}, cds={'items': []}, records={'items': []})
    empty = tbi.resolve(CH, 'blueprint-builder-overview', {**responses(), **nothing, 'blueprintRecords': {'items': []}}, {'username': 'admin'})
    ids = lambda out, card='blueprint-builder-list-card': [i['resourceRefId'] for i in tbi.widget(CH, 'Card', card, 'items', out, {})]  # noqa: E731
    expect(f, 'first use: the three steps replace the empty line', ids(empty)[-1:], ['blueprint-builder-first-use'])
    expect(f, 'a search that matched nothing keeps the empty line', ids({**empty, 'q': 'zzz'})[-1:], ['blueprint-builder-empty'])
    expect(f, 'a failed read is not first use', ids({**empty, 'readError': 'x'})[-1:], ['blueprint-builder-empty'])
    expect(f, 'the other hubs have no first-use card', [i for i in ids(tbi.resolve(CH, 'portal-builder-overview', {**responses(), **nothing}, {'username': 'admin'}), 'portal-builder-list-card') if 'first-use' in i], [])
    fu = lambda data: [i['resourceRefId'] for i in tbi.widget(CH, 'Card', 'blueprint-builder-first-use', 'items', data, {})]  # noqa: E731
    expect(f, 'no guide URL, no link', fu({}), ['blueprint-builder-first-use-steps'])
    expect(f, 'with a guide URL, the link', fu({'guideUrl': 'https://docs.example.io/builder'}), ['blueprint-builder-first-use-steps', 'blueprint-builder-docs-link'])
    dl = [(a['hub'], a['path']) for a in tbi_docs_steps()]
    expect(f, 'the guide URL is read from the shared portal-docs-links ConfigMap, as the caller, only by the Blueprint Builder', dl, [('blueprint', '/api/v1/namespaces/krateo-system/configmaps/portal-docs-links')])
    http = tbi.resolve(CH, 'blueprint-builder-overview', {**responses(), 'docsLinks': {'data': {'builderGuideUrl': 'https://docs.example.io/g'}}}, {'username': 'admin'})
    expect(f, 'an https guide URL is emitted', http['guideUrl'], 'https://docs.example.io/g')
    expect(f, 'anything else is no link', [tbi.resolve(CH, 'blueprint-builder-overview', {**responses(), 'docsLinks': {'data': {'builderGuideUrl': u}}}, {'username': 'admin'})['guideUrl'] for u in ('javascript:alert(1)', '', '/docs')], ['', '', ''])
    steps = CH.get('Steps', 'blueprint-builder-first-use-steps')['spec']['widgetData']['items']
    expect(f, 'the step descriptions are whole sentences (a comma in a flow mapping would cut them)', [i['description'].endswith('.') for i in steps], [True] * 3)
    expect(f, 'three steps, each keyed', [(i['titleKey'].startswith('app.builders.first-use.'), i['descriptionKey'].startswith('app.builders.first-use.')) for i in steps], [(True, True)] * 3)
    onb = run({'items': []})
    bpo = overview('blueprint', {'state': 'all'})
    expect(f, 'the canvas draws the figure as Change request open and the chip and the row as In review: the chip, the row and the card keep In review',
           (sorted({c['label'] for c in bpo['stateChips'] if 'review' in c['label'].lower() or 'request' in c['label'].lower()}), sorted({r['label'] for r in bpo['table'] if r['label'] in ('In review', 'Change request open')})),
           (['In review'], ['In review']))
    expect(f, 'a to-onboard row is among the first cards and its button says Onboard', [(c['name'], c['cta']) for c in onb['cardsHeadLead'] + onb['cardsHead'] if c['name'] == 'kafka-topic'], [('kafka-topic', 'Onboard')])
    expect(f, 'the other hubs keep their table as it was', 'rowActions' in CH.get('Table', 'portal-builder-table')['spec']['widgetData'], False)
    return f


CHECKS.append(check_onboarding_and_the_next_step)


def check_hub_points_of_the_canvas():
    """Blueprint Builder hub, as the canvas draws it: To onboard opens the onboarding start page and says what it counts;
    the review figure is Change request open (keyed); Registered says how many are approved here; a draft card has Resume and
    Discard only (the row link was the same target as Resume)."""
    f = []
    out = overview('blueprint')
    tiles = {s['title']: s for s in out['stats']}
    expect(f, 'To onboard opens the onboarding start page', tiles['To onboard']['route'], '/blueprints/onboard')
    expect(f, 'To onboard caption, keyed', (tiles['To onboard']['caption'], tiles['To onboard']['captionKey']),
           ('merged, installed, not approved', 'app.builders.tile.caption-onboard'))
    expect(f, 'the review figure is keyed', (tiles['Change request open']['titleKey'], tiles['Change request open']['route']),
           ('app.builders.tile.review-open', '/blueprint-builder?state=review'))
    expect(f, 'the portal hub\'s own Change request open figure is keyed too', {s['title']: s['titleKey'] for s in overview('portal')['stats']}['Change request open'], 'app.builders.tile.review-open')
    expect(f, 'CONTROL: the other tiles still open their chip', (tiles['Failed']['route'], tiles['Registered']['route']),
           ('/blueprint-builder?state=failed', '/blueprint-builder?state=live'))
    # Registered counts the registered blueprints whose path is Approved here or Krateo certified, from the same rows the table shows.
    def rec(name, approved):
        return {'metadata': {'name': f'blueprint-record-{name}', 'namespace': 'krateo-blueprint-records'},
                'data': {'chart.version': '0.1.0', **({'approved.digest': 'sha256:' + 'ab' * 32} if approved else {})}}
    def reg(records):
        return {s['title']: s for s in tbi.resolve(CH, 'blueprint-builder-overview', {**responses(), 'blueprintRecords': records}, {'username': 'admin'})['stats']}['Registered']
    yes, no = reg({'items': [rec('kafka-topic', True)]}), reg({'items': [rec('kafka-topic', False)]})
    expect(f, 'an approved registered blueprint is counted', (yes['value'], yes['caption'], yes['captionKey'], yes['captionParams']),
           ('1', '1 Approved here', 'app.builders.tile.caption-approved', {'count': 1}))
    expect(f, 'CONTROL: a registered blueprint nobody approved is not counted (it is To onboard)', (no['value'], no['caption']), ('0', '0 Approved here'))
    for key in ('portal', 'blueprint', 'controller'):
        w = CH.get('Listy', f'{key}-builder-cards-drafts')['spec']['widgetData']['itemTemplate']
        expect(f, f'{key}: a draft card has no row link, only Resume and Discard', ('navigateTo' in w, [a['actionId'] for a in w['rowActions']]), (False, ['resume', 'discard']))
        for part in ('head', 'tail'):
            w = CH.get('Listy', f'{key}-builder-cards-{part}')['spec']['widgetData']['itemTemplate']
            expect(f, f'CONTROL: {key} {part}: the card still opens its row', w.get('navigateTo'), '{href}')
    return f


CHECKS.append(check_hub_points_of_the_canvas)


def check_no_two_states_share_a_colour_in_the_donut():
    """The ring and its legend tell the states apart by colour alone, so no two states the donut can name share one
    (Draft and Merged were both gray: nobody could say which slice was which). Every hub's own map, as authored."""
    f = []
    for key in ('portal', 'blueprint', 'controller'):
        doc = CH.get('PieChart', f'{key}-builder-by-state')
        cmap = doc['spec']['widgetData']['colorMap']
        by_colour = {}
        for state, colour in cmap.items():
            by_colour.setdefault(colour, []).append(state)
        expect(f, f'{key}: no two donut states share a colour', {c: s for c, s in by_colour.items() if len(s) > 1}, {})
    # CONTROL: the check sees a shared colour when there is one.
    shared = {}
    for state, colour in {'Draft': 'gray', 'Merged': 'gray'}.items():
        shared.setdefault(colour, []).append(state)
    expect(f, 'CONTROL: two states on one colour are reported', {c: s for c, s in shared.items() if len(s) > 1}, {'gray': ['Draft', 'Merged']})
    return f


CHECKS.append(check_no_two_states_share_a_colour_in_the_donut)


def check_state_colours_are_in_the_palette():
    """Every colour a hub draws a state in is a NAME of the palette (hack/design-lint's COLOUR_VOCABULARY, the lint's one definition), not
    a name the frontend happens to draw (`dark` was one): the donut's map, the line chart's map and the colour each overview row and figure carries."""
    f = []
    spec = importlib.util.spec_from_file_location('design_lint', os.path.join(HERE, '..', 'hack', 'design-lint', 'lint-portal-consistency.py'))
    lint = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint)
    vocab = lint.COLOUR_VOCABULARY
    used = {}
    for key in ('portal', 'blueprint', 'controller'):
        for state, colour in CH.get('PieChart', f'{key}-builder-by-state')['spec']['widgetData']['colorMap'].items():
            used.setdefault(colour, []).append(f'{key} donut {state}')
        ov = overview(key, {'state': 'all'})
        for r in ov.get('rows', []) + ov.get('table', []):
            if r.get('color'):
                used.setdefault(r['color'], []).append(f'{key} row')
    for colour, where in used.items():
        expect(f, f'colour {colour} ({where[0]}) is in the palette vocabulary', colour in vocab, True)
    expect(f, 'CONTROL: the check sees a name outside the vocabulary', 'dark' in vocab, False)
    return f


CHECKS.append(check_state_colours_are_in_the_palette)


def check_good_blueprint_card_links_the_guide():
    """"What makes a good blueprint" carries the builder guide link under its points, only when a guide is configured (never a dead link)."""
    f = []
    ids = lambda o: [i['resourceRefId'] for i in tbi.widget(CH, 'Card', 'blueprint-builder-good-card', 'items', o, {})]
    expect(f, 'with a guide: five points and the link', ids({'guideUrl': 'https://docs.example.org/guide'}),
           ['blueprint-builder-good-outcome', 'blueprint-builder-good-ready', 'blueprint-builder-good-prereq', 'blueprint-builder-good-contract', 'blueprint-builder-good-later', 'blueprint-builder-docs-link'])
    expect(f, 'CONTROL: no guide configured, five points and no link', ids({'guideUrl': ''}), ['blueprint-builder-good-outcome', 'blueprint-builder-good-ready', 'blueprint-builder-good-prereq', 'blueprint-builder-good-contract', 'blueprint-builder-good-later'])
    good = CH.get('Card', 'blueprint-builder-good-card')
    expect(f, 'the link is declared on the card', 'blueprint-builder-docs-link' in [r['id'] for r in good['spec']['resourcesRefs']['items']], True)
    return f


CHECKS.append(check_good_blueprint_card_links_the_guide)


def check_blueprint_hub_says_what_a_blueprint_is():
    """The Blueprint Builder header carries the approved canvas line (an outcome, not a resource; published as a change request),
    word for word, by catalog key. The other two hubs have no line in the canvas and keep none."""
    f = []
    wd = CH.get('PageHeader', 'blueprint-builder-page-header')['spec']['widgetData']
    want = ('Build blueprints that deliver an outcome, a working result such as a database or a virtual machine, not a single resource. '
            'Publish them as a change request; nothing merges without review.')
    expect(f, 'the Blueprint Builder subtitle, word for word', wd.get('subtitle'), want)
    expect(f, 'and its catalog key', wd.get('subtitleKey'), 'app.builders.blueprint.subtitle')
    for name in ('portal-builder-page-header', 'controller-builder-page-header'):
        expect(f, f'{name}: no line the canvas does not draw', CH.get('PageHeader', name)['spec']['widgetData'].get('subtitle'), None)
    return f


CHECKS.append(check_blueprint_hub_says_what_a_blueprint_is)


def main():
    global CH
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    CH = tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'builders-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, StopIteration) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
