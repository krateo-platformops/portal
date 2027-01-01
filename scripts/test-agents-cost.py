#!/usr/bin/env python3
"""
test-agents-cost — the Token usage tab's spend (restaction.agents-cost), over the chart's own jq.

WHAT IT GUARDS:
  - who sees spend: no Gateway `get` (a refused call, or a response the caller's RBAC filtered out)
    means no ClickHouse call at all (both iterators yield nothing) and an empty tab that says what to
    ask for;
  - spend over time with five callers or fewer, and with more (the five biggest by name, the rest as
    "others"); every bucket adds up to the Spend figure;
  - a call costs what the gateway charged it when it made it (its recorded cost), whatever the price
    list says now; a call with no recorded cost is priced the way the gateway prices a call: cached
    input at the cache rate, the context tier, and a model missing from the price list counted and
    named, never priced at 0;
  - a gateway query cut at its row limit says so;
  - spend per agent: the agents table (readable agents, the incident comparison, "Other calls") adds
    up to the Spend figure; an agent call with no gateway row is counted from the spans that END
    inside the window, so a call whose gateway row fell just outside it is not called missing;
  - the gateway's access-log rows are counted by call identity, the rule shared with billing's usage writer and
    the budget alerts: one row per (TraceId, SpanId) when both are non-empty; a row with either empty is its own
    call and is never merged. The text of the totals and pairing queries is checked on every run; with
    --clickhouse (needs docker and a ClickHouse image, CLICKHOUSE_IMAGE) the same SQL is EXECUTED on fixtures;
  - a range chip keeps the page's filters and clears a picked range;
  - every widget reading the action resolves (and, with --crds, validates against its CRD).

Usage: test-agents-cost.py [--crds DIR] [--clickhouse]. JQ=gojq runs the same on snowplow's engine.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--clickhouse',), valued=('--crds',))
import importlib.util
import json
import re
import os
import subprocess
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

NS = 'krateo-system'
HOUR = 3600
# A bucket well inside the default 24h window, on the hourly bucket the filter draws.
T = (int(tbi.one_clock('AGENTS_COST_NOW').timestamp()) // HOUR - 2) * HOUR

CATALOG = {'providers': {'gcp.gemini': {'models': {
    'gemini-4-hydrogen': {'rates': {'input': '1.5', 'output': '7.5', 'cacheRead': '0.075'}},
    'gemini-tiered': {'rates': {'input': '2', 'output': '12', 'cacheRead': '0.2'},
                      'tiers': [{'contextOver': 200000, 'rates': {'input': '4', 'output': '18', 'cacheRead': '0.4'}}]}}}}}


def configmap(catalog=CATALOG):
    return {'metadata': {'name': 'agentgateway-policies-model-catalog', 'namespace': NS},
            'data': {'catalog.json': json.dumps(catalog)}}


def agent(name):
    return {'metadata': {'name': name, 'namespace': NS}}


def row(usr, calls=1, inp=1000, cached=0, outp=100, team='devs', principal='human', model='gemini-4-hydrogen',
        cmp=0, tier=0, t=T, rec=None):
    # ClickHouse FORMAT JSON writes UInt64 as strings, UInt8 and Float64 as numbers. `rec` is the cost the
    # gateway recorded on the calls; None = it priced none of them.
    return {'t': str(t), 'usr': usr, 'team': team, 'principal': principal, 'model': model, 'provider': 'gcp.gemini',
            'cmp': cmp, 'tier': tier, 'hc': 0 if rec is None else 1, 'calls': str(calls), 'inp': str(inp), 'cached': str(cached),
            'outp': str(outp), 'reas': '0', 'rec': 0 if rec is None else rec}


def agent_row(k, app, calls=0, inp=0, cached=0, outp=0, spans=0, rec=None, cmp=0):
    return {'k': k, 'app': app, 'model': 'gemini-4-hydrogen' if k == 'm' else '', 'provider': 'gcp.gemini' if k == 'm' else '',
            'tier': 0, 'hc': 0 if rec is None else 1, 'calls': str(calls), 'inp': str(inp), 'cached': str(cached), 'outp': str(outp),
            'reas': '0', 'rec': 0 if rec is None else rec, 'spans': str(spans), 'cmp': cmp}


def responses(gw_rows, ag_rows=(), agents=('agentiko', 'k8s-agent'), access=True, catalog=CATALOG, before_limit=None):
    r = {'gatewayAccess': {'metadata': {'name': NS}} if access is True else access,
         'agents': {'items': [agent(a) for a in agents]}, 'catalog': configmap(catalog)}
    if access is True:
        r['gw'] = {'data': list(gw_rows), 'rows': len(gw_rows), 'rows_before_limit_at_least': before_limit or len(gw_rows)}
        r['ag'] = {'data': list(ag_rows)}
    return r


def resolve(resp, extras=None):
    return tbi.resolve(CH, 'agents-cost', resp, extras or {})


def iterators(resp, extras=None):
    """What the two ClickHouse stages would be asked to run: snowplow evaluates each iterator over the
    dict the apiserver stages left, and an empty list is no call."""
    ra = CH.get('RESTAction', 'agents-cost')
    data = dict(extras or {})
    for step in ra['spec']['api']:
        if step['name'] in resp and 'iterator' not in (step.get('dependsOn') or {}):  # a step that only waits (gatewayAccess, agents, catalog) is an apiserver stage
            raw = resp[step['name']]
            data[step['name']] = tbi.jq(step['filter'], {step['name']: raw}) if step.get('filter') else raw
    return {s['name']: tbi.jq(s['dependsOn']['iterator'], data) for s in ra['spec']['api'] if 'iterator' in (s.get('dependsOn') or {})}


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def close(f, what, got, want, tol=1e-9):
    if got is None or abs(got - want) > tol:
        f.append(f'{what}: got {got!r}, want {want!r}')


def series_names(out):
    return sorted({p['series'] for p in out['series']})


def check_no_access():
    f = []
    for label, access in (('a refused call', 'ERROR'), ('a response RBAC filtered out', None), ('an empty response', {})):
        resp = responses([row('admin')], access=access)
        expect(f, f'{label}: no ClickHouse call', iterators(resp), {'gw': [], 'ag': []})
        out = resolve(resp)
        expect(f, f'{label}: access', out['access'], 'none')
        expect(f, f'{label}: no figure', {(s['caption'], s['tone']) for s in out['stats']}, {('not shared with you', 'hidden')})
        expect(f, f'{label}: the tiles are keyed, the caption by its own key', {(s['titleKey'], s['captionKey']) for s in out['stats']}, {('app.agents.cost.stat-title-' + k, 'app.agents.cost.stat-not-shared') for k in ('spend', 'per-call', 'cached', 'comparison')})
        expect(f, f'{label}: not a fault, so neutral and plain', {(s['color'], s['highlight']) for s in out['stats']}, {('', False)})
        expect(f, f'{label}: no rows', [out['series'], out['agents'], out['users'], out['groups']], [[], [], [], []])
        if access != 'ERROR':
            expect(f, f'{label}: says what to ask for', 'Ask an administrator for read access to Gateways' in out['notice'], True)
            expect(f, f'{label}: and by its key: access denied, the namespace as a param', (out['noticeKey'], out['noticeParams']['access'], out['noticeParams']['namespace']), ('app.agents.cost.notice-2', 'denied', NS))
    it = iterators(responses([row('admin')]))
    expect(f, 'with access: one gateway query', len(it['gw']), 1)
    expect(f, 'with access: one agent query, for the readable agents only', it['ag'][0]['apps'] if it['ag'] else None,
           "'krateo_system__NS__agentiko', 'krateo_system__NS__k8s_agent'")
    return f


def check_spend_over_time():
    f = []
    five = [row(u, inp=1000 * (i + 1)) for i, u in enumerate(['a', 'b', 'c', 'd', 'e'])]
    out = resolve(responses(five))
    expect(f, 'five callers: each by name, no "others"', series_names(out), ['a', 'b', 'c', 'd', 'e'])
    close(f, 'five callers: the bars add up to Spend', sum(p['v'] for p in out['series']), out['totals']['usd'], 1e-3)
    # Seven callers, the alert provider's comparison and a call with no identity among them: the two
    # smallest go to "others". This used to fail the whole action (gojq: expected an object but got: array).
    seven = five + [row('krateo-alert-provider', inp=500, principal='service', cmp=1), row('', inp=200, team='')]
    out = resolve(responses(seven))
    expect(f, 'seven callers: the five biggest and "others"', series_names(out), ['a', 'b', 'c', 'd', 'e', 'others'])
    others = sum(p['v'] for p in out['series'] if p['series'] == 'others')
    close(f, 'seven callers: "others" is the two smallest', others,
          round((500 + 200) * 1.5 / 1e6 + 2 * 100 * 7.5 / 1e6, 4), 1e-4)
    close(f, 'seven callers: the bars add up to Spend', sum(p['v'] for p in out['series']), out['totals']['usd'], 1e-3)
    expect(f, 'seven callers: users table', sorted(u['name'] for u in out['users']),
           ['(no identity)', 'a', 'b', 'c', 'd', 'e', 'krateo-alert-provider'])
    # The rows that are not a name carry a code, so the table words them by key and an agent called "Other calls" is still an agent.
    expect(f, 'special rows carry a code', ({u['name']: u['row'] for u in out['users'] if u['row']}, {g['name']: g['row'] for g in out['groups'] if g['row']},
                                            sorted(a['row'] for a in out['agents'] if a['row'])),
           ({'(no identity)': 'noid'}, {'(no group)': 'nogroup'}, ['comparison', 'other']))
    expect(f, 'nobody knows who the no-identity caller was, so it is no person', [u['kind'] for u in out['users'] if u['row'] == 'noid'], ['—'])
    expect(f, 'the incident comparison row is named without the provider', [x['name'] for x in out['agents'] if x['row'] == 'comparison'], ['Incident comparison (no agent)'])
    return f


def check_pricing():
    f = []
    # The gateway's own worked example (agentgateway-policies#101): gemini-4-hydrogen, 20,922 input of
    # which 17,831 cached, 221 output -> $0.007631325.
    out = resolve(responses([row('admin', inp=20922, cached=17831, outp=221)]))
    close(f, 'cached input at the cache rate', out['totals']['usd'], 0.007631325)
    expect(f, 'Spend figure', out['stats'][0]['value'], '$0.008')
    # Above 200k input the tier's rates apply.
    out = resolve(responses([row('admin', model='gemini-tiered', inp=250000, outp=1000, tier=200000)]))
    close(f, 'the context tier', out['totals']['usd'], (250000 * 4 + 1000 * 18) / 1e6)
    # A model missing from the price list is counted and named, never priced at 0.
    out = resolve(responses([row('admin'), row('bob', model='mystery-model', calls=3)]))
    expect(f, 'unpriced: named', 'mystery-model is not on the gateway\'s price list, so its 3 calls are not counted' in out['notice'], True)
    expect(f, 'unpriced: a figure says so', [s['value'] for s in out['stats'] if s['title'] == 'Not priced'], ['3 calls'])
    expect(f, 'unpriced: the notice by its params (a count is a number, the models a name)', (out['noticeParams']['unpriced'], out['noticeParams']['models'], out['noticeParams']['modelCount'], out['noticeParams']['unpricedCalls']), ('yes', 'mystery-model', 1, 3))
    expect(f, 'unpriced: the tile says it by key, with the count as a number', [(s['valueKey'], s['valueParams'], s['captionKey'], s['captionParams']) for s in out['stats'] if s['title'] == 'Not priced'],
           [('app.agents.cost.stat-unpriced-value', {'calls': 3}, 'app.agents.cost.stat-unpriced-models', {'models': 'mystery-model'})])
    sp = [s for s in out['stats'] if s['title'] == 'Spend'][0]
    expect(f, 'spend: its caption by key, the calls as a number and the range as a word', (sp['captionKey'], sp['captionParams']['calls'], sp['captionParams']['range']), ('app.agents.cost.stat-spend', 4, '24h'))
    pc = [s for s in out['stats'] if s['title'] == 'Per call'][0]
    expect(f, 'per call: the tokens are figures in the params', (pc['captionKey'], sorted(pc['captionParams'])), ('app.agents.cost.stat-per-call-2', ['inUnit', 'outUnit', 'tokensIn', 'tokensOut']))
    expect(f, 'unpriced: a caller with only unpriced calls shows no spend', [u['spend'] for u in out['users'] if u['name'] == 'bob'], ['—'])
    # No price list at all: calls are counted, nothing is priced.
    out = resolve(responses([row('admin')], catalog={}))
    expect(f, 'no price list: Spend', out['stats'][0]['value'], '—')
    return f


def check_recorded_cost():
    f = []
    # The gateway charged $0.50 for a call today's list would price at $0.0023: the charge stands.
    out = resolve(responses([row('admin', rec=0.5)]))
    close(f, 'a recorded cost is what the call cost', out['totals']['usd'], 0.5)
    # Recorded and unrecorded calls together: the recorded charge plus today's price for the rest.
    out = resolve(responses([row('admin', rec=0.5), row('admin', inp=20922, cached=17831, outp=221)]))
    close(f, 'recorded plus priced today', out['totals']['usd'], 0.5 + 0.007631325)
    # A model gone from today's list keeps the cost it was charged.
    out = resolve(responses([row('admin', model='retired-model', rec=0.25)]))
    close(f, 'a retired model keeps its charge', out['totals']['usd'], 0.25)
    expect(f, 'a retired model is not called unpriced', 'retired-model' in out['notice'], False)
    # The price list cannot be read: the recorded calls are still spend, the rest are counted.
    out = resolve(responses([row('admin', rec=0.5), row('bob', calls=2)], catalog={}))
    expect(f, 'no price list, recorded costs: Spend', out['stats'][0]['value'], '$0.50')
    expect(f, 'no price list, recorded costs: said',
           "could not be read, so only the calls the gateway priced when it made them are in the spend" in out['notice'], True)
    expect(f, 'no price list, recorded costs: the rest counted',
           [(s['value'], s['caption']) for s in out['stats'] if s['title'] == 'Not priced'], [('2 calls', 'the price list could not be read')])
    # An agent's call costs what the gateway charged it, too.
    out = resolve(responses([row('admin', rec=0.5)], [agent_row('m', 'krateo_system__NS__agentiko', calls=1, inp=1000, outp=100, spans=1, rec=0.5),
                                                       agent_row('s', 'krateo_system__NS__agentiko', calls=1)]))
    expect(f, 'an agent charged what the gateway charged', [a['spend'] for a in out['agents'] if a['name'] == 'agentiko'], ['0.50'])
    expect(f, 'nothing left over', [a['name'] for a in out['agents']], ['agentiko'])
    return f


def check_row_limit():
    f = []
    out = resolve(responses([row('admin')]))
    expect(f, 'under the limit: nothing said', 'too much activity' in out['notice'], False)
    out = resolve(responses([row('admin')], before_limit=25000))
    expect(f, 'cut at the limit: said', 'This range has too much activity to show in full' in out['notice'], True)
    return f


def check_agents():
    f = []
    agentiko = 'krateo_system__NS__agentiko'
    k8s = 'krateo_system__NS__k8s_agent'
    gw = [row('admin', calls=6, inp=60000, cached=30000, outp=600),
          row('krateo-alert-provider', calls=1, inp=2000, outp=50, principal='service', cmp=1)]
    ag = [agent_row('m', agentiko, calls=2, inp=20000, cached=10000, outp=200, spans=2),
          agent_row('m', k8s, calls=1, inp=10000, cached=5000, outp=100, spans=1),
          # A k8s-agent call whose span ends inside the window and whose gateway row lands just
          # outside it: matched, so not missing, and not in any figure of this window.
          agent_row('m', k8s, calls=0, spans=1),
          # An agent the caller cannot read: the SQL never asks for it; the filter drops it anyway.
          agent_row('m', 'other_ns__NS__secret_agent', calls=1, inp=10000, outp=100, spans=1),
          agent_row('s', agentiko, calls=3), agent_row('s', k8s, calls=2)]
    out = resolve(responses(gw, ag))
    names = [a['name'] for a in out['agents']]
    expect(f, 'agents table rows', sorted(names),
           sorted(['agentiko', 'k8s-agent', 'Incident comparison (no agent)', 'Other calls']))
    expect(f, 'agents table calls', {a['name']: a['calls'] for a in out['agents']},
           {'agentiko': '2', 'k8s-agent': '1', 'Incident comparison (no agent)': '1', 'Other calls': '3'})
    close(f, 'the agents table adds up to Spend', sum(float(a['spend']) for a in out['agents']), out['totals']['usd'], 1e-3)
    expect(f, 'an agent row links to the agent', [(a['routeNs'], a['routeName']) for a in out['agents'] if a['name'] == 'agentiko'], [(NS, 'agentiko')])
    expect(f, 'unmatched: only the agentiko span with no gateway row', out['totals']['unmatchedAgentCalls'], 1)
    expect(f, 'unmatched: said', out['notice'].startswith("1 model call the agents made in this range never reached the gateway's log, so it is missing"), True)
    expect(f, 'unmatched: by its param, a number', out['noticeParams']['unmatched'], 1)
    # The named rows hold MORE output than the gateway counted (200 + 100 against 100): the rest cannot be a negative amount of tokens, so its cell is "—" (not known), and the others stay.
    over = resolve(responses([row('admin', calls=3, inp=3000, outp=100)], [agent_row('m', agentiko, calls=2, inp=2000, outp=200, spans=2), agent_row('m', k8s, calls=1, inp=1000, outp=100, spans=1)]))
    expect(f, 'a rest below zero is a row of its own whose negative cell is "—" (output 100 - 300), never a negative amount and never cut to 0.0', [(a['name'], a['output'], a['input']) for a in over['agents']], [('agentiko', '0.2', '2.0'), ('k8s-agent', '0.1', '1.0'), ('Other calls', '—', '0.0')])
    expect(f, 'no cell of any table is a negative number', [v for t in ('agents', 'users', 'groups') for r in over[t] for v in r.values() if isinstance(v, str) and v.startswith('-')], [])
    expect(f, 'a rest of a few tokens below zero is "—" too, not "-0.0" and not 0.0', resolve(responses([row('admin', calls=1, inp=1000, outp=100)], [agent_row('m', agentiko, calls=1, inp=1000, outp=104, spans=1)]))['agents'][-1]['output'], '—')
    # EVERY CALL IS IN ONE ROW. Three calls by the alert provider (the comparison caller), all of them matched to an agent's span: they are the AGENT's calls (an agent
    # made them), so the comparison row has none and the rows add up to the tile. The agent query reports its matched rows with the same cmp flag the gateway query computes.
    cmp_gw = [row('krateo-alert-provider', calls=3, inp=3000, cached=300, outp=300, principal='service', cmp=1)]
    once = resolve(responses(cmp_gw, [agent_row('m', agentiko, calls=3, inp=3000, cached=300, outp=300, spans=3, cmp=1)]))
    figs = lambda o: tuple(round(sum(float(a[k]) for a in o['agents'] if a[k] != '—'), 6) for k in ('calls', 'input', 'cached', 'output'))
    expect(f, 'a call matched to an agent and flagged as the comparison caller is in the agent row only: calls, input, cached and output add up to the tile', (figs(once), [a['name'] for a in once['agents']]), ((3.0, 3.0, 0.3, 0.3), ['agentiko']))
    close(f, 'and so does the spend (the column is written to four decimals)', sum(float(a['spend']) for a in once['agents']), once['totals']['usd'], 1e-4)
    expect(f, 'and the comparison tile counts none of them', [s['captionParams'].get('calls') for s in once['stats'] if s['title'] == 'Incident comparison'], [0])
    # CONTROL: the same rows with the matched row NOT flagged (what the agent query reported before it carried the flag) count the 3 calls twice: the rows add up to
    # more than the tile and the rest has to be "—". This check fails on that data, so it can tell.
    twice = resolve(responses(cmp_gw, [agent_row('m', agentiko, calls=3, inp=3000, cached=300, outp=300, spans=3, cmp=0)]))
    expect(f, 'CONTROL: unflagged, the same call is in the agent row AND the comparison row, and the rest cannot be known', (sorted(a['name'] for a in twice['agents']), [a['calls'] for a in twice['agents'] if a['name'] == 'Other calls']), (['Incident comparison (no agent)', 'Other calls', 'agentiko'], ['—']))
    expect(f, 'CONTROL: and with that data the rows do NOT add up to the tile', figs(twice)[0] == 3.0, False)
    # A read that is missing makes the difference unknown: the agent read refused or failed, or the gateway read stopped at its row limit. The comparison and the rest are then
    # "—" (the tile says it could not be read), never a number that would be the whole of it.
    base_gw = [row('admin', calls=5, inp=5000, outp=500), row('krateo-alert-provider', calls=3, inp=3000, outp=300, principal='service', cmp=1)]
    base_ag = [agent_row('m', agentiko, calls=2, inp=2000, outp=200, spans=2, cmp=1)]
    ok = resolve(responses(base_gw, base_ag))
    expect(f, 'CONTROL: with both reads the comparison is a number (3 flagged calls, 2 of them an agent\'s: 1) and the rest too (8 - 2 - 1 = 5)',
           ({a['name']: a['calls'] for a in ok['agents']}, [s['captionParams'].get('calls') for s in ok['stats'] if s['title'] == 'Incident comparison']),
           ({'agentiko': '2', 'Incident comparison (no agent)': '1', 'Other calls': '5'}, [1]))
    bad = responses(base_gw, base_ag)
    bad['ag'] = 'ERROR:connection refused'     # the agent read failed (the harness writes it as the stage's errorKey)
    capped = responses(base_gw, base_ag, before_limit=25000)
    for label, r in (('the agent read failed', bad), ('the gateway read stopped at its row limit', capped)):
        o = resolve(r)
        expect(f, f'{label}: the comparison and the rest are "—", never a number',
               ({a['name']: (a['calls'], a['spend']) for a in o['agents'] if a['name'] != 'agentiko'}, [(s['value'], s['captionKey'], s['tone']) for s in o['stats'] if s['title'] == 'Incident comparison']),
               ({'Incident comparison (no agent)': ('—', '—'), 'Other calls': ('—', '—')}, [('—', 'app.agents.cost.stat-unread', 'unread')]))
    # Amounts and counts reach the page as numbers a catalog message writes in the viewer's language; the English text stays beside them.
    one = resolve(responses([row('admin', inp=20922, cached=17831, outp=221)]))
    st = {s['title']: s for s in one['stats']}
    expect(f, 'the Spend tile: a catalog message with the amount as a number (a small one, three decimals), the English text beside it', (st['Spend']['value'], st['Spend']['valueKey'], round(st['Spend']['valueParams']['value'], 6)), ('$0.008', 'app.agents.cost.bar-usd-small', 0.007631))
    big = resolve(responses([row('admin', calls=4, inp=102000, outp=76000, cached=0)]))
    pcb = {s['title']: s for s in big['stats']}['Per call']
    expect(f, 'the per-call caption: numbers and the unit they are written in (102000 / 4 = 25.5 k, 76000 / 4 = 19 k)', (pcb['captionKey'], pcb['captionParams']), ('app.agents.cost.stat-per-call-2', {'tokensIn': 25.5, 'inUnit': 'k', 'tokensOut': 19, 'outUnit': 'k'}))
    expect(f, 'the per-call amount is a message too', pcb['valueKey'] in ('app.agents.cost.bar-usd', 'app.agents.cost.bar-usd-small', 'app.agents.cost.bar-usd-tiny'), True)
    # One number of decimals for the whole spend column: 4 for every row when one is a positive sum under a cent, 2 otherwise.
    small = resolve(responses([row('a', calls=1, inp=100000, outp=10), row('b', calls=1, inp=2, outp=1)], []))
    expect(f, 'the spend column has one number of decimals', [len(r['spend'].split('.')[1]) for r in small['users']], [len(small['users'][0]['spend'].split('.')[1])] * len(small['users']))
    return f


def check_widgets():
    f = []
    seven = [row(u, inp=1000 * (i + 1)) for i, u in enumerate(['a', 'b', 'c', 'd', 'e', 'f', 'g'])]
    out = resolve(responses(seven, [agent_row('m', 'krateo_system__NS__agentiko', calls=2, inp=2000, outp=200, spans=2),
                                    agent_row('s', 'krateo_system__NS__agentiko', calls=2)]))
    for kind, name in (('Listy', 'agents-cost-stats'), ('Listy', 'agents-cost-range-chips'), ('Paragraph', 'agents-cost-notice'),
                       ('BarChart', 'agents-cost-trend'), ('PieChart', 'agents-cost-models'), ('Table', 'agents-cost-agents'),
                       ('Table', 'agents-cost-users'), ('Table', 'agents-cost-groups')):
        tbi.resolved_widget(CH, kind, name, out, {}, f'{kind} {name}')
    # THE SPEND IS ALWAYS IN VIEW: in each table the columns that matter least sit under the name (stackBelow wider than the page), the calls under it only on a phone,
    # and the spend column never stacks, so no sideways scroll hides it at 1240 or at 390 (the three tables sit beside the side cards, at about half the page).
    for name in ('agents-cost-agents', 'agents-cost-users', 'agents-cost-groups'):
        cols = tbi.resolved_widget(CH, 'Table', name, out, {}, f'Table {name}')['spec']['widgetData']['columns']
        by = {c['valueKey']: c.get('stackBelow') for c in cols}
        expect(f, f'{name}: the spend never stacks, the name never stacks', (by['spend'], by['name']), (None, None))
        expect(f, f'{name}: calls stack only on a phone, every other figure stays under the name at 1240', {k: v for k, v in by.items() if k not in ('spend', 'name')},
               {k: (520 if k == 'calls' else 1400) for k in by if k not in ('spend', 'name')})
        ds = tbi.resolved_widget(CH, 'Table', name, out, {}, f'Table {name}')['spec']['widgetData']['dataSource']
        figs = [c for row in ds for c in row if c['valueKey'] in ('calls', 'input', 'cached', 'output', 'spend', 'share')]
        expect(f, f'{name}: every figure is a decimal cell (the frontend writes its digits with the viewer\'s decimal mark), and CONTROL: there are figures',
               ({c['type'] for c in figs}, len(figs) > 0), ({'decimal'}, True))
        expect(f, f'{name}: a decimal cell holds digits only', [c['decimalValue'] for c in figs if 'decimalValue' in c and not re.fullmatch(r'[0-9]+(\.[0-9]+)?', c['decimalValue'])], [])
    # A table whose every row is "—" (no agent is known, and the agent read failed): the Calls column is still typed cells, so it
    # stays on the right with the figures and does not jump to the left as a column of text would. (The Table widget has no
    # `align` at the 1.8.240 floor; the alignment follows the cells' kind.)
    allunk = {k: v for k, v in responses([row('admin', calls=2)], agents=()).items()}
    allunk['ag'] = 'ERROR:connection refused'
    o = resolve(allunk)
    expect(f, 'CONTROL: every row of the agents table is "—"', {a['calls'] for a in o['agents']}, {'—'})
    ds = tbi.resolved_widget(CH, 'Table', 'agents-cost-agents', o, {}, 'Table agents-cost-agents (every row unknown)')['spec']['widgetData']['dataSource']
    expect(f, 'every row unknown: every figure column, Calls included, holds typed empty cells (decimal, no value), never the text "—"',
           {(c['valueKey'], c['type'], 'decimalValue' in c, 'stringValue' in c) for r in ds for c in r if c['valueKey'] in ('calls', 'input', 'cached', 'output', 'spend', 'share')},
           {(k, 'decimal', False, False) for k in ('calls', 'input', 'cached', 'output', 'spend', 'share')})
    # The legend names the series that adds up the smaller spenders by catalog message, as it does "(no identity)".
    legend = {l['value']: l.get('labelKey') for l in tbi.resolved_widget(CH, 'BarChart', 'agents-cost-trend', out, {}, 'BarChart agents-cost-trend')['spec']['widgetData']['legendLabels']}
    expect(f, 'the legend words the "others" series and the no-identity one by key', (legend.get('others'), legend.get('(no identity)')), ('app.agents.cost.series-others', 'app.agents.cost.row-no-identity'))
    expect(f, 'CONTROL: seven callers do produce the "others" series the legend names', 'others' in series_names(out), True)
    cm = tbi.resolved_widget(CH, 'BarChart', 'agents-cost-trend', out, {}, 'BarChart agents-cost-trend')['spec']['widgetData'].get('colorMap')
    # colorMap only recolours (frontend 1.8.240): the series keep the data order, the five biggest by name and "others" last, so the grey one closes the legend and the stack.
    expect(f, '"others" is the one grey series', cm, {'others': 'gray'})
    expect(f, 'CONTROL: "others" is the last series in the data, so recolouring it does not reorder the legend', series_names(out)[-1], 'others')
    rp = tbi.resolved_widget(CH, 'RangePicker', 'agents-cost-days', out, {}, 'RangePicker agents-cost-days')['spec']['widgetData']
    expect(f, 'the day picker has no placeholder of its own: antd writes its own in the app\'s language', 'placeholder' in rp, False)
    ex = {'range': '3d', 'kind': 'Agent', 'q': 'a b', 'group': 'all', 'from': '1', 'to': '2'}
    chips = resolve(responses([row('a')]), ex)['rangeChips']
    expect(f, 'a range chip keeps the filters and the tab, and drops a picked range', [(c['label'], c['active'], c['route']) for c in chips if c['label'] in ('1h', '3d')],
           [('1h', False, '/agents?kind=Agent&q=a%20b&group=all&tab=spend&range=1h'), ('3d', True, '/agents?kind=Agent&q=a%20b&group=all&tab=spend&range=3d')])
    return f


def check_figures_coloured():
    f = []
    gw = [row('admin', calls=2), row('mystery', model='mystery-model')]
    out = resolve(responses(gw))
    expect(f, 'every figure has its own tone', [(s['title'], s['tone']) for s in out['stats']],
           [('Spend', 'spend'), ('Per call', 'percall'), ('Cached input', 'cached'), ('Incident comparison', 'comparison'), ('Not priced', 'warn')])
    tpl = tbi.resolved_widget(CH, 'Listy', 'agents-cost-stats', out, {}, 'Listy agents-cost-stats')['spec']['widgetData']['itemTemplate']
    expect(f, 'the strip takes colour and border from the data (portal.tileDefs)', (tpl['color'], tpl.get('highlight')),
           ({'value': '{color}'}, '{highlight}'))
    expect(f, 'the measures are neutral; Not priced (there only when a call is unpriced) orange and highlighted',
           [(s['title'], s['color'], s['highlight']) for s in out['stats']],
           [('Spend', '', False), ('Per call', '', False), ('Cached input', '', False), ('Incident comparison', '', False), ('Not priced', 'orange', True)])
    priced = resolve(responses([row('admin', calls=2)]))
    expect(f, 'every call priced: no Not priced tile, nothing highlighted', [(s['title'], s['color'], s['highlight']) for s in priced['stats']],
           [('Spend', '', False), ('Per call', '', False), ('Cached input', '', False), ('Incident comparison', '', False)])
    bad = responses(gw)
    bad['gw'] = 'ERROR'
    out = resolve(bad)
    expect(f, 'a failed call log: "—", could not be read, unread', {(s['value'], s['caption'], s['tone']) for s in out['stats']}, {('', 'could not be read', 'unread')})
    expect(f, 'a failed call log: orange and highlighted, as on /incidents', {(s['color'], s['highlight']) for s in out['stats']}, {('orange', True)})
    return f


def check_search():
    f = []
    gw = [row('alice', calls=2, team='devs'), row('bob', team='ops'),
          row('krateo-alert-provider', principal='service', team='', cmp=1)]
    ag = [agent_row('m', 'krateo_system__NS__agentiko', calls=1, inp=1000, outp=100, spans=1),
          agent_row('s', 'krateo_system__NS__agentiko', calls=1)]
    full = resolve(responses(gw, ag))
    out = resolve(responses(gw, ag), {'q': '  ALI '})
    expect(f, 'the search is trimmed and case-insensitive', out['q'], 'ali')
    expect(f, 'users: only the names that match', [u['name'] for u in out['users']], ['alice'])
    expect(f, 'agents: only the names that match', [a['name'] for a in out['agents']], [])
    expect(f, 'groups: only the names that match', [g['name'] for g in out['groups']], [])
    expect(f, 'the figures and the charts stay the range totals', (out['stats'], out['series'], out['byModel'], out['totals']),
           (full['stats'], full['series'], full['byModel'], full['totals']))
    expect(f, 'a matching row keeps its share of the whole', [u['share'] for u in out['users']], [u['share'] for u in full['users'] if u['name'] == 'alice'])
    out = resolve(responses(gw, ag), {'q': 'agentiko'})
    expect(f, 'an agent by name', [a['name'] for a in out['agents']], ['agentiko'])
    out = resolve(responses(gw, ag), {'q': 'OPS'})
    expect(f, 'a group by name', [g['name'] for g in out['groups']], ['ops'])
    expect(f, 'a match says nothing', 'matches' in out['notice'], False)
    out = resolve(responses(gw, ag), {'q': 'zzz'})
    expect(f, 'no match: said', out['notice'], 'No agent, user or group matches "zzz".')
    expect(f, 'no match: by its params', (out['noticeParams']['match'], out['noticeParams']['q']), ('none', 'zzz'))
    expect(f, 'no search: every row', len(full['users']), 3)
    return f


def check_side():
    f = []
    side = lambda out: [i['resourceRefId'] for i in tbi.resolved_widget(CH, 'Flex', 'agents-cost-side', out, {}, 'Flex agents-cost-side')['spec']['widgetData']['items']]
    expect(f, 'calls priced: both charts', side(resolve(responses([row('a')]))), ['agents-cost-trend-card', 'agents-cost-models-card'])
    expect(f, 'no call in the range: no chart', side(resolve(responses([]))), [])
    expect(f, 'no access: no chart', side(resolve(responses([row('a')], access='ERROR'))), [])
    # CHART-4: every chart names its unit on the y axis.
    expect(f, 'Spend over time: in USD', CH.get('BarChart', 'agents-cost-trend')['spec']['widgetData'].get('axis', {}).get('y', {}).get('title'), 'USD')
    return f


def stage_sql(name, apps=()):
    """The SQL a ClickHouse stage sends, the stage's own path expression evaluated and decoded."""
    step = next(s for s in CH.get('RESTAction', 'agents-cost')['spec']['api'] if s['name'] == name)
    path = step['path']
    assert path.startswith('${') and path.endswith('}'), path
    out = tbi.jq(path[2:-1], {'bk': '3600', 'tier': '0', 'from': str(1700000000 - 3600), 'to': str(1700000000 + 10000), 'apps': ', '.join(f"'{a}'" for a in (apps or ('krateo_system__NS__x',)))})
    assert out.startswith('/?query='), out
    return urllib.parse.unquote(out[len('/?query='):])


def check_call_identity_text():
    """What the text of the two queries must say. This does NOT execute them; the --clickhouse checks do."""
    f = []
    gw, ag = stage_sql('gw'), stage_sql('ag')
    expect(f, 'totals: the call identity is (TraceId, SpanId), the id-less key a per-row counter',
           ("TraceId != '' AND SpanId != ''" in gw, "concat(TraceId, '/', SpanId)" in gw, 'rowNumberInAllBlocks()' in gw), (True, True, True))
    expect(f, 'totals: one row per call identity', 'ORDER BY ts LIMIT 1 BY cid' in gw, True)
    cond = re.search(r"\(LogAttributes\['jwt\.sub'\] = '[^']*' AND NOT match\(LogAttributes\['user_agent'\], '[^']*'\)\) AS cmp", gw)
    expect(f, 'pairing: the comparison flag is the gateway query\'s own condition, written the same, so one call is flagged the same way in both', (cond is not None, cond is not None and cond.group(0) in ag), (True, True))
    expect(f, 'totals: the old keys are gone (DISTINCT over the row, the client address)',
           ('SELECT DISTINCT Timestamp' in gw, 'src.addr' in gw, 'client.address' in gw), (False,) * 3)
    expect(f, 'pairing: a gateway row is followed through the trace, gateway span -> HTTP span -> LLM span, one TraceId',
           (ag.count('INNER JOIN'), 'ParentSpanId AS hsid' in ag, 'ParentSpanId AS lsid' in ag, 'g.tid = w.tid AND g.gsid = w.gsid' in ag,
            'w.tid = h.tid AND w.hsid = h.hsid' in ag, 'h.tid = l.tid AND h.lsid = l.lsid' in ag), (3, True, True, True, True, True))
    expect(f, 'pairing: only rows with both ids are followed; the agent is the kagent.app_name of the LLM span',
           ("TraceId != '' AND SpanId != ''" in ag, "SpanAttributes['kagent.app_name'] AS app" in ag), (True, True))
    expect(f, 'pairing: nothing is matched on model, tokens, time or client address',
           ('s.model = g.model' in ag, 'ORDER BY gap' in ag, 'LIMIT 1 BY gcid' in ag, 'LIMIT 1 BY s.sid' in ag, 'client.address' in ag, 'src.addr' in ag), (False,) * 6)
    return f


# The tables the two queries read. A trace is a chain per call: the LLM span of the agent (kagent.app_name, tokens), the
# agent's HTTP client span (ServiceName = the agent), the gateway's own span, and the gateway's access row, which carries
# the gateway span's ids.
BASE = 1700000000
# 26.8-alpine, the multi-arch index digest, through Google's Docker Hub mirror (shared runners get 429 from Docker Hub).
# CI pulls exactly this (scripts/_clickhouse_image.py, shared with test-audit-page.py); CLICKHOUSE_IMAGE overrides it locally.
from _clickhouse_image import CLICKHOUSE_IMAGE  # noqa: E402
TABLES = (
    "CREATE TABLE otel_logs (Timestamp DateTime64(9), TimestampTime DateTime MATERIALIZED toDateTime(Timestamp), TraceId String, SpanId String, ScopeName String, ServiceName String, "
    "LogAttributes Map(String, String)) ENGINE = Memory;\n"
    "CREATE TABLE otel_traces (Timestamp DateTime64(9), TraceId String, SpanId String, ParentSpanId String, ServiceName String, SpanName String, "
    "Duration Int64, SpanAttributes Map(String, String)) ENGINE = Memory;\n")


def access(ts, trace, span, i=104, o=14, model='M', cached=0, sub='u', ua=None):
    # cached=None: the gateway wrote no cache attribute at all
    cache = '' if cached is None else f"'gen_ai.usage.cache_read.input_tokens', '{cached}', "
    ua_attr = '' if ua is None else f", 'user_agent', '{ua}'"
    return (f"(toDateTime64({ts:.3f}, 9), '{trace}', '{span}', 'agentgateway.access', 'krateo-agent-gateway', map('gen_ai.usage.input_tokens', '{i}', {cache}"
            f"'gen_ai.usage.output_tokens', '{o}', 'gen_ai.request.model', '{model}', 'client.address', '10.0.0.1', 'jwt.sub', '{sub}'{ua_attr}))")


def span(ts, trace, sid, parent, service, name, app='', i=104, o=14, model='M', dur=1000000000, cached=None):
    cache = '' if cached is None else f", 'gen_ai.usage.cache_read.input_tokens', '{cached}'"
    attrs = f"map('kagent.app_name', '{app}', 'gen_ai.request.model', '{model}', 'gen_ai.usage.input_tokens', '{i}', 'gen_ai.usage.output_tokens', '{o}'{cache})" if app \
        else "map()"
    return f"(toDateTime64({ts:.3f}, 9), '{trace}', '{sid}', '{parent}', '{service}', '{name}', {dur}, {attrs})"


def chain(n, app, ts, i=104, o=14, hops=3, root=False, model='M', service=None, llm_name='generate_content M', lag=0, cached=0, sub='u', ua=None):
    """One call's rows: (access rows, spans). The LLM span starts 1 s before the gateway logs the call (its end is the call's
    end). hops=2 leaves out the HTTP span (broken at hop 2); root=True makes the gateway span a root (an agent build
    that sent no traceparent)."""
    t, ts_ = f'T{n}', ts
    spans = [span(ts_ - 1, t, f'g{n}', '' if root else f'h{n}', 'krateo-agent-gateway', 'POST /v1/chat/completions', i=i, o=o)]
    if hops >= 2 and not root:
        spans.append(span(ts_ - 1, t, f'h{n}', f'l{n}', service or app.split('__NS__')[-1], 'HTTP POST'))
    if hops >= 3 and not root:
        spans.append(span(ts_ - 1, t, f'l{n}', '', service or app.split('__NS__')[-1], llm_name, app=app, i=i, o=o, model=model))
    return [access(ts_ + lag, t, f'g{n}', i, o, model, cached, sub, ua)], spans


def load(accesses, spans):
    out = TABLES
    if accesses:
        out += f"INSERT INTO otel_logs VALUES {', '.join(accesses)};\n"
    if spans:
        out += f"INSERT INTO otel_traces VALUES {', '.join(spans)};\n"
    return out


def clickhouse_json(tables, query):
    image = os.environ.get('CLICKHOUSE_IMAGE', CLICKHOUSE_IMAGE)
    done = subprocess.run(['docker', 'run', '--rm', '-i', image, 'clickhouse-local', '--multiquery'], input=tables + '\n' + query + '\n',
                          capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f'clickhouse-local exited {done.returncode}: {done.stderr.strip()[:600]}')
    return json.loads(done.stdout)['data']


def pairs(tables, apps):
    """The per-agent calls and spans the pairing query reports (k = m), and the spans each agent has (k = s)."""
    rows = clickhouse_json(tables, stage_sql('ag', apps))
    return ({r['app']: (int(r['calls']), int(r['spans']), int(r['cached'])) for r in rows if r['k'] == 'm'}, {r['app']: int(r['calls']) for r in rows if r['k'] == 's'})


# Rows of the access log for the totals query: (ts offset, TraceId, SpanId, input tokens, output tokens, copies).
FIXTURE_LOGS = (
    (0, 'a1', 's1', 101, 11, 2),       # one call stored twice by a retried export: counted once
    (1000, 'b1', 's1', 102, 12, 1),    # two calls that differ only in SpanId: counted twice
    (1000, 'b1', 's2', 102, 12, 1),
    (2000, '', '', 103, 13, 2),        # two id-less rows, byte-identical: counted twice
    (3000, 'd1', 's1', 104, 14, 1),    # two concurrent calls from one client address, same time: counted twice
    (3000, 'd2', 's2', 104, 14, 1),
)


def check_call_identity_clickhouse():
    f = []
    logs = [access(BASE + off, t, sp, i, o) for off, t, sp, i, o, copies in FIXTURE_LOGS for _ in range(copies)]
    gw = clickhouse_json(load(logs, []), stage_sql('gw'))
    expect(f, 'totals: 1 + 2 + 2 + 2 = 7 calls (the retried copy once; the SpanId-only difference, the id-less pair and the concurrent pair twice)',
           (sum(int(r['calls']) for r in gw), sum(int(r['inp']) for r in gw)), (7, 101 + 2 * 102 + 2 * 103 + 2 * 104))
    return f


A, X, Y = 'krateo_system__NS__a', 'krateo_system__NS__x', 'krateo_system__NS__y'


def check_trace_attribution_clickhouse():
    """A gateway row is attributed through its trace and nothing else."""
    f = []
    acc, sp = [], []

    def add(rows):
        acc.extend(rows[0])
        sp.extend(rows[1])
    t = BASE + 3000
    # the whole chain: gateway span -> HTTP span -> LLM span of A. The gateway logs it 3 s after the span ended, with 7 cached tokens.
    add(chain(1, A, t, lag=3, cached=7))
    # an unrelated call (a root gateway span) with A's model and tokens, logged at the very second A's span ended and with 900 cached
    # tokens: nearer to A's span than A's own row is, so anything that matches on model, tokens and time takes it for A's call
    add(chain(7, A, t, root=True, cached=900))
    add(chain(2, A, t + 10, hops=2))             # broken at hop 2: the HTTP span never arrived
    add(chain(3, A, t + 20, root=True))          # an agent build that sent no traceparent: the gateway span is a root
    acc.append(access(t + 30, '', ''))           # an access row with no ids
    # two concurrent calls in different traces with the same model, tokens and time (to the millisecond): each is its own agent's
    add(chain(4, X, t + 40))
    add(chain(5, Y, t + 40))
    # an LLM span of A whose gateway row never arrived: counted as a span, not as a call
    sp.append(span(t + 50 - 1, 'T6', 'l6', '', 'a', 'generate_content M', app=A))
    got, spans = pairs(load(acc, sp), (A, X, Y))
    expect(f, 'attributed: the 3-hop chain and the two concurrent calls, each to its own agent; the broken, the root and the id-less rows to no one',
           got, {A: (1, 1, 7), X: (1, 1, 0), Y: (1, 1, 0)})
    expect(f, 'spans: A has 2 LLM spans ending in the range (one matched), X and Y one each', spans, {A: 2, X: 1, Y: 1})
    gw = clickhouse_json(load(acc, sp), stage_sql('gw'))
    expect(f, 'totals: every row is a call, attributed or not (the chain, the broken one, two root ones, the id-less row, X, Y)', sum(int(r['calls']) for r in gw), 7)
    return f


# The shape of a real gateway: six callers, each call a one to one chain, one of them the alert provider's incident.compare
# (its LLM-hop span carries no kagent.app_name, so it belongs to no agent). Proportions of a measured week, not its absolute numbers.
DISTRIBUTION = (('krateo_system__NS__incident_agent', 253), ('krateo_system__NS__agentiko', 141), ('krateo_system__NS__core_provider_agent', 38),
                ('krateo_system__NS__clickstack_agent', 12), ('krateo_system__NS__nightly_review_agent', 5), ('', 13))


def check_cached_one_source_clickhouse():
    """The Cached input tile (gateway rows) and the agent rows read the cached tokens from the same place: the gateway's access row."""
    f = []
    t = BASE + 3000
    acc, sp = chain(1, A, t, cached=None)
    # the agent's own LLM span of that call carries a cache attribute the gateway row does not have
    sp = [x.replace("'gen_ai.usage.output_tokens', '14')", "'gen_ai.usage.output_tokens', '14', 'gen_ai.usage.cache_read.input_tokens', '60')") if 'generate_content' in x else x for x in sp]
    tables = load(acc, sp)
    gw = clickhouse_json(tables, stage_sql('gw'))
    got, _ = pairs(tables, (A,))
    expect(f, 'the gateway row has no cache attribute and the agent\'s span has one: the tile and the agent row both say 0, neither contradicts the other',
           (sum(int(r['cached']) for r in gw), got[A][2]), (0, 0))
    expect(f, 'CONTROL: the span really holds the attribute the gateway row lacks', any("'gen_ai.usage.cache_read.input_tokens', '60'" in x for x in sp), True)
    return f


def check_sums_one_source_clickhouse():
    """Input, cached and output: the tile (gateway rows) and the agents' rows come from the same gateway rows, so the agents' rows never add up to more than the tile."""
    f = []
    t = BASE + 3000
    acc, sp = [], []
    for n, (app, i, o, c) in enumerate(((A, 1200, 12, 300), (A, 800, 8, 100), (X, 600, 6, 0))):
        a, s_ = chain(n + 1, app, t + 10 * n, i=i, o=o, cached=c)
        acc += a
        sp += s_
    acc.append(access(t + 100, '', '', i=500, o=50, cached=40))          # a gateway call no agent made
    # an agent's LLM span claims far more tokens than its gateway row (the span's own count is not read)
    sp = [re.sub(r"'gen_ai.usage.output_tokens', '\d+'", "'gen_ai.usage.output_tokens', '9999'", x) if 'generate_content' in x else x for x in sp]
    expect(f, 'CONTROL: the spans really carry the inflated count', any("'9999'" in x for x in sp), True)
    tables = load(acc, sp)
    gw = clickhouse_json(tables, stage_sql('gw'))
    rows = [r for r in clickhouse_json(tables, stage_sql('ag', (A, X))) if r['k'] == 'm']
    tile = tuple(sum(int(r[k]) for r in gw) for k in ('inp', 'cached', 'outp'))
    named = tuple(sum(int(r[k]) for r in rows) for k in ('inp', 'cached', 'outp'))
    expect(f, 'the tile counts every gateway row: input, cached and output', tile, (3100, 440, 76))
    expect(f, 'the agents\' rows read the same gateway rows (never the span\'s own count): input, cached, output', named, (2600, 400, 26))
    expect(f, 'so the rest is the call no agent made, never below zero: input, cached, output', tuple(a - b for a, b in zip(tile, named)), (500, 40, 50))
    return f


def check_comparison_one_row_clickhouse():
    """Every call is in ONE row: a call the agent query matched to an agent and that the gateway query flags as the comparison caller's is the agent's, so the agent query
    reports the same flag and the comparison row is the gateway's flagged calls minus the matched flagged ones."""
    f = []
    t = BASE + 3000
    prov, httpx = 'krateo-alert-provider', 'python-httpx/0.27'
    a1, s1 = chain(1, A, t, sub=prov, ua=httpx)                     # matched to an agent, flagged: the agent's
    a2, s2 = chain(2, A, t + 10, sub=prov, ua='OpenAI/Python 1.0')   # matched, an OpenAI client: never flagged
    acc = a1 + a2 + [access(t + 100, '', '', sub=prov, ua=httpx),    # no agent made it, flagged: the comparison's
                     access(t + 200, '', '', sub='admin', ua=httpx)] # no agent, not the comparison caller: the rest
    tables = load(acc, s1 + s2)
    gw = clickhouse_json(tables, stage_sql('gw'))
    ag = [r for r in clickhouse_json(tables, stage_sql('ag', (A,))) if r['k'] == 'm']
    total = sum(int(r['calls']) for r in gw)
    gw_cmp = sum(int(r['calls']) for r in gw if int(r['cmp']) == 1)
    ag_cmp = sum(int(r['calls']) for r in ag if int(r['cmp']) == 1)
    agents = sum(int(r['calls']) for r in ag)
    expect(f, 'CONTROL: the matched flagged call is flagged by the gateway query too (two flagged calls there), so it WOULD be counted twice without the flag', gw_cmp, 2)
    expect(f, 'the agent query carries the same flag: one flagged matched call, and the OpenAI-client call is not flagged', ag_cmp, 1)
    expect(f, 'agent rows + comparison row + the rest = every call, each in one row', (agents, gw_cmp - ag_cmp, total - agents - (gw_cmp - ag_cmp), total), (2, 1, 1, 4))
    return f


def check_agent_distribution_clickhouse():
    f = []
    acc, sp, n = [], [], 0
    for app, calls in DISTRIBUTION:
        for _ in range(calls):
            n += 1
            a, s_ = chain(n, app or 'krateo-alert-provider', BASE + 3000 + n, llm_name='incident.compare' if not app else 'generate_content M')
            if not app:      # the comparison's top span is not an agent LLM span
                s_[-1] = span(BASE + 3000 + n - 1, f'T{n}', f'l{n}', '', 'krateo-alert-provider', 'incident.compare')
            acc.extend(a)
            sp.extend(s_)
    got, spans = pairs(load(acc, sp), [a for a, _ in DISTRIBUTION if a])
    want = {app: (calls, calls, 0) for app, calls in DISTRIBUTION if app}
    expect(f, 'every agent gets exactly its calls (calls = distinct spans), the comparison none', got, want)
    expect(f, 'every agent has its spans', spans, {app: calls for app, calls in DISTRIBUTION if app})
    return f


def check_cause_words():
    """A failed read reaches the page as a WORD the catalog picks its phrase by (a select), never as the
    raw cause text, so the Italian page carries no English cause. The same word for each of the four reads."""
    f = []
    gw, ag = [row('admin', calls=2)], [agent_row('m', 'krateo_system__NS__agentiko', calls=1, inp=100, outp=10, spans=1)]
    param = {'catalog': 'catCause', 'gw': 'gwCause', 'agents': 'agents', 'ag': 'agentCalls'}
    causes = (('ERROR', 'denied', ' (access was denied)'), ('ERROR:context deadline exceeded', 'timeout', ' (the read timed out)'),
              ('ERROR:connection refused', 'unreachable', ' (the source could not be reached)'),
              ('ERROR:the server could not find the requested resource', 'notfound', ' (it was not found)'),
              ('ERROR:boom', 'other', ''))
    base = resolve(responses(gw, ag))
    expect(f, 'CONTROL: nothing failed, every cause param is none', [base['noticeParams'][k] for k in param.values()], ['none'] * 4)
    english = ('forbidden', 'deadline', 'refused', 'could not find', 'boom', 'access was denied', 'timed out', 'could not be reached', 'not found')
    for step, key in param.items():
        for raw, word, phrase in causes:
            r = responses(gw, ag); r[step] = raw
            o = resolve(r)
            others = [o['noticeParams'][k] for k in param.values() if k != key]
            expect(f, f'{step} {word}: the word, and none for the other reads', (o['noticeParams'][key], others), (word, ['none'] * 3))
            expect(f, f'{step} {word}: no English cause text in any param', [v for v in o['noticeParams'].values() if isinstance(v, str) and any(e in v.lower() for e in english)], [])
            expect(f, f'{step} {word}: the English fallback carries the phrase, and an unknown cause no bracket at all',
                   (phrase in o['notice'], phrase != '' or ' (' not in o['notice']), (True, True))
    # An unknown cause word from the chart is not an English phrase either: raw text never reaches a param.
    r = responses(gw, ag); r['ag'] = 'ERROR:some unusual failure text'
    expect(f, 'an unusual failure text becomes other', resolve(r)['noticeParams']['agentCalls'], 'other')
    return f


def check_gateway_unread():
    """The gateway's call log could not be read: nothing was read there, so no table is drawn empty ("no rows"), and no
    sentence claims anything about what is in that log."""
    f = []
    agentiko = 'krateo_system__NS__agentiko'
    gw = [row('admin', calls=3), row('bob', calls=2)]
    ag = [agent_row('m', agentiko, calls=12, inp=120000, outp=1200, spans=13), agent_row('s', agentiko, calls=14)]
    ok = resolve(responses(gw, ag))
    expect(f, 'CONTROL: the gateway read worked, one agent call never reached its log: said, by its param, and the tables are all three',
           (ok['noticeParams']['unmatched'], ok['notice'].startswith('1 model call the agents made'), ok['gatewayUnread'],
            tbi.widget(CH, 'Flex', 'agents-cost-tables', 'items', ok, {})), (1, True, False, [{'resourceRefId': 'agents-cost-agents-card'}, {'resourceRefId': 'agents-cost-users-card'}, {'resourceRefId': 'agents-cost-groups-card'}]))
    for label, raw in (('refused', 'ERROR'), ('failed', 'ERROR:connection refused')):
        r = responses(gw, ag); r['gw'] = raw
        o = resolve(r)
        expect(f, f'gateway read {label}: flagged, the count is not claimed (0 as a param, no sentence in the fallback), the cause is a word',
               (o['gatewayUnread'], o['noticeParams']['unmatched'], 'never reached' in o['notice'], o['noticeParams']['gateway'], o['noticeParams']['gwCause']),
               (True, 0, False, 'unread', 'denied' if raw == 'ERROR' else 'unreachable'))
        expect(f, f'gateway read {label}: the user and group tables are left out, the agents table stays',
               [i['resourceRefId'] for i in tbi.widget(CH, 'Flex', 'agents-cost-tables', 'items', o, {})], ['agents-cost-agents-card'])
        expect(f, f'gateway read {label}: the comparison and the rest are "—", never a number',
               {a['name']: (a['calls'], a['spend']) for a in o['agents'] if a['name'] in ('Other calls', 'Incident comparison (no agent)')},
               {'Other calls': ('—', '—'), 'Incident comparison (no agent)': ('—', '—')})
        expect(f, f'gateway read {label}: no user or group row is invented', [o['users'], o['groups']], [[], []])
    # Nothing else is left beside the agents table, so it takes the whole row; every other state keeps two thirds and one third.
    r = responses(gw, ag); r['gw'] = 'ERROR'
    expect(f, 'gateway read failed: the agents table alone, the full width', [(i['resourceRefId'], i['size'], i['xs'], i['lg']) for i in tbi.widget(CH, 'Row', 'agents-cost-main', 'items', resolve(r), {})], [('agents-cost-tables', 24, 24, 24)])
    expect(f, 'CONTROL: gateway read, two thirds and one third', [(i['resourceRefId'], i['size'], i['xs'], i['lg']) for i in tbi.widget(CH, 'Row', 'agents-cost-main', 'items', ok, {})], [('agents-cost-tables', 16, 24, 16), ('agents-cost-side', 8, 24, 8)])
    # Another read failing leaves the gateway's tables where they are.
    for step in ('catalog', 'agents', 'ag'):
        r = responses(gw, ag); r[step] = 'ERROR:connection refused'
        o = resolve(r)
        expect(f, f'{step} read failed: the gateway was read, so the user and group tables stay', (o['gatewayUnread'], len(tbi.widget(CH, 'Flex', 'agents-cost-tables', 'items', o, {}))), (False, 3))
    return f


CHECKS = [check_no_access, check_spend_over_time, check_pricing, check_recorded_cost, check_row_limit, check_agents, check_widgets,
          check_figures_coloured, check_search, check_side, check_call_identity_text, check_cause_words, check_gateway_unread]


def main():
    global CH
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    CH = tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'portal-agents')))
    checks = CHECKS + ([check_call_identity_clickhouse, check_trace_attribution_clickhouse, check_cached_one_source_clickhouse, check_sums_one_source_clickhouse, check_comparison_one_row_clickhouse, check_agent_distribution_clickhouse] if '--clickhouse' in args else [])
    failed = 0
    for check in checks:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(checks)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"}{"" if "--clickhouse" in args else "; the SQL was NOT executed (no --clickhouse)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
