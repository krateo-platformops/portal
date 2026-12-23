#!/usr/bin/env python3
"""The agent gateway's verdict is a CODE, and each code has ONE catalog message and ONE English literal.

_agents-gateway.tpl (portal-agents and dashboard-page: byte-identical) decides, per agent, which gateway artefact is missing. It used to return
English words ("not routed · no Allow rule"), which the Agents table, its cards and the dashboard's agents card showed in English in Italian.
It now returns a code (agw_gap_code); the catalog message app.agents.gateway.gap chooses its words by that code; agw_gap_text gives the
English literal beside the key. THIS RUNS the helper's jq for real for every case and pins: the five codes, the code-to-English map, the
not-known reasons as codes, and the two copies being the same bytes.

Usage: test-gateway-gap-codes.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
A = os.path.join(REPO, 'helm', 'dashboard-page', 'templates', '_agents-gateway.tpl')
B = os.path.join(REPO, 'helm', 'portal-agents', 'templates', '_agents-gateway.tpl')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(label)
        print(f'FAIL  {label}: {got!r} != {want!r}')


def defs(path):
    s = open(path).read()
    return re.search(r'\{\{- define "portal.agentsGateway" -\}\}\n(.*?)\{\{- end -\}\}', s, re.S).group(1)


def jq(program, data):
    r = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if r.returncode:
        raise AssertionError('jq failed: ' + r.stderr)
    return json.loads(r.stdout)


check('the two copies are the same bytes', open(A, 'rb').read() == open(B, 'rb').read(), True)
D = defs(A)


def route(host):
    return {'spec': {'rules': [{'matches': [{'headers': [{'name': 'X-Kagent-Host', 'value': host}]}]}]}}


def policy(*exprs):
    return {'spec': {'traffic': {'authorization': {'action': 'Allow', 'policy': {'matchExpressions': list(exprs)}}}}}


HOST = 'a.ns'
CARD = f"request.headers['x-kagent-host'] == '{HOST}' && request.path.endsWith('/.well-known/agent-card.json')"
CALL = f"request.headers['x-kagent-host'] == '{HOST}'"
OTHER = "request.headers['x-kagent-host'] == 'other.ns'"
CASES = [
    ('not routed, no Allow rule', [], [policy(OTHER)], 'unroutedNoAllow', 'not routed · no Allow rule'),
    ('not routed, allowed', [], [policy(CARD, CALL)], 'unrouted', 'not routed'),
    ('routed, no Allow rule', [route(HOST)], [policy(OTHER)], 'noAllow', 'no Allow rule'),
    ('routed, only the card allowed', [route(HOST)], [policy(CARD)], 'noCall', 'calls not allowed'),
    ('routed, only the call allowed', [route(HOST), route('other.ns')], [policy(CALL)], 'noCard', 'agent card refused'),
    ('routed and allowed both ways', [route(HOST)], [policy(CARD, CALL)], '', ''),
]
for label, routes, pols, code, text in CASES:
    data = {'routes': {'items': routes or [route('other.ns')]}, 'policies': {'items': pols}}
    prog = D + f' agw_hosts as $h | agw_allow_exprs as $e | {{code: agw_gap_code("{HOST}"; $h; $e; true), text: agw_gap("{HOST}"; $h; $e; true), t2: agw_gap_text(agw_gap_code("{HOST}"; $h; $e; true)), notKnown: agw_gap_code("{HOST}"; $h; $e; false)}}'
    got = jq(prog, data)
    check(f'{label}: the code', got['code'], code)
    check(f'{label}: the English literal beside the key', (got['text'], got['t2']), (text, text))
    check(f'{label}: not known means no verdict', got['notKnown'], '')

CODES = {c for _l, _r, _p, c, _t in CASES if c}
check('five codes, each with its own English', len(CODES), 5)
check('the codes the catalog message chooses among', sorted(CODES), sorted(['unroutedNoAllow', 'unrouted', 'noAllow', 'noCall', 'noCard']))

# The reasons the verdict is withheld, as codes and the error text; the English clause is built from the same parts.
for label, data, rt, pol, want in [
        ('both reads failed', {'routes': {'items': []}, 'policies': {'items': []}}, 'boom', 'bang', ({'routes': 'failed', 'routeErr': 'boom', 'policies': 'failed', 'policyErr': 'bang'}, 'the HTTPRoute read failed — boom; the AgentgatewayPolicy read failed — bang')),
        ('nothing visible', {'routes': {'items': []}, 'policies': {'items': []}}, '', '', ({'routes': 'none', 'routeErr': '', 'policies': 'none', 'policyErr': ''}, 'no HTTPRoute is visible to you; no gateway Allow policy is visible to you')),
        ('routes fine, no policy visible', {'routes': {'items': [route(HOST)]}, 'policies': {'items': []}}, '', '', ({'routes': '', 'routeErr': '', 'policies': 'none', 'policyErr': ''}, 'no gateway Allow policy is visible to you')),
        ('known', {'routes': {'items': [route(HOST)]}, 'policies': {'items': [policy(CALL)]}}, '', '', ({'routes': '', 'routeErr': '', 'policies': '', 'policyErr': ''}, ''))]:
    got = jq(D + f' {{parts: agw_unknown_parts({json.dumps(rt)}; {json.dumps(pol)}), why: agw_unknown_why({json.dumps(rt)}; {json.dumps(pol)})}}', data)
    check(f'not known, {label}', (got['parts'], got['why']), want)

if failures:
    print(f'FAILED: gateway gap codes ({len(failures)} failure(s))')
    sys.exit(1)
print('ok: gateway gap codes (0 failure(s))')
