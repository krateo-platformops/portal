#!/usr/bin/env python3
"""
test-audit-page — the /audit page (AUDIT-9, installer#415), resolved as a team member, as an admin
and as someone with no namespace, against an audit trail held in a stand-in ClickHouse.

WHAT IT GUARDS. Two RESTActions (audit-records, audit-facets) put request text AND the caller's
namespaces into ClickHouse SQL, and the rows they return are an audit trail: a row in the wrong
reader's table is a disclosure, not a cosmetic bug. `helm template` evaluates none of that jq, and a
check that only compares the SQL to a string cannot tell whether the predicate restricts anything.
So this renders the chart and resolves each RESTAction the way snowplow does:
  - every stage path is rendered by snowplow's own renderer (snowplow-path.py, the tag the
    installer pins), so the request is the one snowplow dials;
  - every userAccessFilter stage is narrowed by a port of snowplow's refilter
    (resolvers/restactions/api/refilter.go applyUserAccessFilterOnPig: resourcesFrom against the
    dict, namespaceFrom per item, a single object for a GET by name, #1124's served-resource rule,
    everything fail-closed) over an RBAC model with snowplow's evaluation rule (rbac/evaluate.go:
    a ClusterRoleBinding applies everywhere, a RoleBinding only when the check names its
    namespace);
  - every ClickHouse request is DECODED ONCE and EXECUTED against fixture rows in sqlite (a few
    ClickHouse functions translated, see FakeClickHouse), so what a reader sees is what the query
    selects, not what a fixture was told to return.
Then the widgets' own jq runs over the result, and with --crds/--floor every widget, as rendered and
as resolved, is validated against the frontend-crds chart the installer pins.

THE ACCEPTANCE TEST (installer#415): a non-admin granted `list` on auditrecords.audit.krateo.io in
team-a only, over rows from team-a, team-b and krateo-system, sees ZERO team-b and krateo-system
rows; the admin sees all three; a caller with no grant sees zero rows and makes no ClickHouse request
at all — including one who may list every composition in team-a, which was the rule this replaced.

THE DASHBOARD (mockup A4): header (no subtitle), toolbar (range/namespace/user chips 18/24, search
6/24), five figures coloured as the outcome tag, then the records card (outcome chips, one card per
record capped at 48, or ?view=table the table) beside the charts (activity by outcome per bucket,
outcomes, top users, top namespaces). Every count follows the range, the chips and the search.
THE SEARCH (?q=) is the one free-text input that reaches ClickHouse: it is a bound query parameter
({q:String} + param_q), never SQL text, and the stand-in BINDS it in sqlite the same way, so the
injection checks execute the query with each hostile value.

THE DEMO PERSONA: the portal chart's `devs` (rbac.cyberjoker-rbac.yaml) may `list` auditrecords in
demo-system and nowhere else, read off the rendered RoleBindings and run through the same stages.

Uses the `jq` binary (JQ=gojq runs the same checks on it). Needs `go` and `git` for snowplow's path
renderer (SNOWPLOW_SRC=<checkout> skips the clone of the pinned tag).
Usage: test-audit-page.py [--crds DIR | --floor] [--print-sql] [--clickhouse [--record]]. Exit code = failed checks.

WITHOUT --clickhouse the page's expressions are evaluated on RECORDED ANSWERS OF THE REAL SERVER (scripts/fixtures/audit-clickhouse-answers.json): every request the
chart sends, with the records it was sent over, answered as ClickHouse answered it. Nothing is skipped and the query is not rewritten. `--clickhouse` compares every
real answer with the recorded one and FAILS when they differ, when a request has no recorded answer, or when a recorded answer is no longer asked for; `--clickhouse
--record` writes the file (run it after the chart's queries or the fixture records change, and review the diff).
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor', '--print-sql', '--clickhouse', '--record'), valued=('--crds',))
import copy
import glob
import importlib.util
import itertools
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import quote, unquote

import yaml


# A namespace as the access stage hands it on: its name and its creation time; a namespace with no creation time is left out (see
# audit.access).
NS_CREATED = '2026-01-01T00:00:00Z'   # before every record of the fixtures
NS_SINCE = 1767225595  # NS_CREATED minus 5 seconds


def nsl(names, created=NS_CREATED):
    return [{'name': n, 'created': created} for n in names]

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(HERE, '..', 'helm', 'audit-page')
PORTAL_CHART = os.path.join(HERE, '..', 'helm', 'portal')   # where the demo persona's grants live


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gates = _load('gates', 'test-ra-input-gates.py')        # dependsOn order, iterator, store
tbi = gates.tbi                                           # render helpers + CRD validation
spath = gates.spath                                       # snowplow's own path renderer
rownav = _load('rownav', 'test-rownavigateto-f8.py')      # Table.tsx buildRowPath, ported
counts = _load('counts', 'chart-counts.py')               # the count charts' shared rules (CHART-3)

NS = 'krateo-audit'                  # the chart's default page namespace
RELEASE_NS = 'krateo-system'
TRACE_NS = 'krateo-observability'
SD_NS = 'krateo-service-desk'
KEY_EXTRAS = ['projects', 'range', 'auditNamespace', 'auditUser', 'auditOutcome', 'auditKind', 'auditName', 'q', 'view', 'auditSignins']
# The record drawer's widgets also take the row's own values, which View record passes as request extras.
REC_EXTRAS = ['recTime', 'recUser', 'recAction', 'recRawAction', 'recResource', 'recResourceBase', 'recResourceServer', 'recMemberGroup', 'recName', 'recNamespace', 'recOutcome', 'recCode', 'recGroup',
              'recDenial', 'recStatus', 'recMethod', 'recGrant', 'recApprover', 'recGrantName', 'recGrantRight', 'recGrantTarget', 'recGrantFrom', 'recGrantTo', 'recGrantFor', 'recIdpClient', 'recIdpCred', 'recIdpFields', 'recIdpBroker', 'recIdpAccount', 'recSubresource', 'recIncomplete', 'recRid', 'recPhase', 'recTraceKept', 'recTraceId', 'recAt', 'recObject']


def render(sets=(), values=None, chart=CHART, release='audit-page', extra=()):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(chart, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        cmd = ['helm', 'template', release, staged, '--namespace', RELEASE_NS, *extra]
        for value in sets:
            cmd += ['--set-string', value]
        if values is not None:
            vf = os.path.join(tmp, 'values.yaml')
            open(vf, 'w', encoding='utf-8').write(yaml.safe_dump(values))
            cmd += ['-f', vf]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode:
            raise SystemExit(f'helm template failed:\n{proc.stderr.strip()}')
        return tbi.Chart([d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)])


# ---------------------------------------------------------------------------------------------
# RBAC, and snowplow's userAccessFilter refilter over it
# ---------------------------------------------------------------------------------------------

class Caller:
    """A requester and the rules bound to it: (verb, group, resource, namespace), namespace '' for a
    ClusterRoleBinding. '*' matches anything, as in a Role rule."""

    def __init__(self, name, rules):
        self.name, self.rules = name, rules

    def can(self, verb, group, resource, namespace):
        for v, g, r, ns in self.rules:
            if v not in ('*', verb) or g not in ('*', group) or r not in ('*', resource):
                continue
            # rbac/evaluate.go:458-462: ClusterRoleBindings apply cluster-wide; RoleBindings are
            # consulted only when the check names a namespace, and only in that namespace.
            if ns == '' or (namespace != '' and ns == namespace):
                return True
        return False


ADMIN = Caller('admin', [('*', '*', '*', '')])                       # cluster-admin, via CRB
# The grant this page reads: `list` on auditrecords.audit.krateo.io, from a RoleBinding in team-a.
TEAM_A = Caller('j.doe', [('list', 'audit.krateo.io', 'auditrecords', 'team-a')])
NOBODY = Caller('nobody', [])
# The same audit grant, and the service desk's Raise a request page in the menu.
TEAM_A_SD = Caller('s.kim', [('list', 'audit.krateo.io', 'auditrecords', 'team-a'),
                             ('get', 'widgets.templates.krateo.io', 'flexes', SD_NS)])
NOBODY_SD = Caller('n.sd', [('get', 'widgets.templates.krateo.io', 'flexes', SD_NS)])
# The same grant in two namespaces, and none on the observability page set, so no trace link
# resolves for it.
TEAM_AB = Caller('m.ross', [('list', 'audit.krateo.io', 'auditrecords', 'team-a'),
                            ('list', 'audit.krateo.io', 'auditrecords', 'team-b')])
# Everything the old rule asked for in team-a — the CompositionDefinitions and every composition
# kind — and broad reads besides, but no audit grant. Sees nothing.
COMPOSITIONS_ONLY = Caller('c.lister', [('list', 'core.krateo.io', 'compositiondefinitions', 'team-a'),
                                         ('list', 'composition.krateo.io', '*', 'team-a'),
                                         ('*', 'apps', '*', 'team-a'), ('*', '', '*', 'team-a')])


def _jq_value(expr, item):
    try:
        out = tbi.jq(expr, item)
    except (RuntimeError, ValueError):
        return None
    return '' if out is None else out


def refilter(step, raw, dict_, caller):
    """snowplow's applyUserAccessFilterOnPig for one stage response (refilter.go:951)."""
    uaf = step.get('userAccessFilter')
    if not uaf:
        return raw
    if uaf.get('resourcesFrom'):
        try:
            res = tbi.jq(uaf['resourcesFrom'], dict_)
        except (RuntimeError, ValueError):
            res = None
        if not isinstance(res, list) or any(x is not None and not isinstance(x, str) for x in res):
            return {'items': []}                                     # unresolved: fail closed
        resources = list(dict.fromkeys(x for x in res if x))
    else:
        resources = [uaf.get('resource', '')]
    parsed = gates.apiserver_path(step.get('path'))
    if parsed:                                                       # #1124 uafItemResources
        prefix, _, served, _ = parsed
        group = '' if prefix.startswith('/api/') else prefix.split('/')[2]
        if group == uaf.get('group') and served in resources:
            resources = [served]
    ns_expr = uaf.get('namespaceFrom') or '.metadata.namespace'
    name_specific = uaf.get('verb') in ('get', 'update', 'patch', 'delete')

    def allowed(item):
        ns = _jq_value(ns_expr, item)
        if ns is None or not isinstance(ns, str):
            return False
        if name_specific and _jq_value(uaf.get('nameFrom') or '.metadata.name', item) is None:
            return False
        return any(caller.can(uaf['verb'], uaf.get('group', ''), r, ns) for r in resources)

    if isinstance(raw, dict) and 'items' not in raw:                 # a GET by name
        return raw if allowed(raw) else {}
    if isinstance(raw, dict):
        return dict(raw, items=[i for i in raw.get('items') or [] if allowed(i)])
    if isinstance(raw, list):
        return [i for i in raw if allowed(i)]
    return raw


class Answer:
    """A step's answer given as it is, whatever its shape (a body that is not ClickHouse's JSON)."""
    def __init__(self, value):
        self.value = value


class Failure:
    """A step that fails the way snowplow records it under its errorKey (a Status-shaped object or a string), not the generic "failed"."""
    def __init__(self, value):
        self.value = value


def resolve(ra, extras, responses, caller=ADMIN):
    """(requests, dict, output) — test-ra-input-gates' resolver, with the refilter above and with a
    response that may be computed from the request: `responses[step]` is a value, or a function of
    the path returning one (None = the call failed)."""
    reserved = {s['name'] for s in ra['spec']['api']} | {s.get('errorKey', 'error') for s in ra['spec']['api']} | {'slice'}
    if reserved & set(extras):
        # snowplow #1116 (reserved_extras.go) refuses the request with a 400: nothing is resolved.
        raise PermissionError(f'reserved extras {sorted(reserved & set(extras))}')
    d, requests = copy.deepcopy(extras), []
    for step in gates.ordered(ra['spec']['api']):
        name, it = step['name'], (step.get('dependsOn') or {}).get('iterator')
        if 'access' in step:
            # An `access` stage (snowplow 1.12.92) dials nothing: the CALLER's own RBAC is asked, and the answer is a list of {..., allowed}. A response given for the stage
            # (None, a Failure) stands for a stage that failed.
            requests.append((name, ''))
            resp = responses.get(name)
            resp = resp('') if callable(resp) else resp
            if isinstance(resp, Failure) or (name in responses and resp is None):
                assert step.get('continueOnError'), name
                d.setdefault(step.get('errorKey', 'error'), []).append(resp.value if isinstance(resp, Failure) else f'{name}: failed')
                continue
            acc = step['access']
            gates.store(d, name, [dict(acc, allowed=caller.can(acc['verb'], acc['group'], acc['resource'], acc.get('namespace', '')))], False)
            continue
        if it:
            items = tbi.jq(it, d)
            items = items if isinstance(items, list) else []
        else:
            items = [d]
        for item in items:
            try:
                path = spath.render(step.get('path'), item)
            except spath.Refused:
                continue
            requests.append((name, path))
            resp = responses.get(name)
            resp = resp(path) if callable(resp) else copy.deepcopy(resp)
            if isinstance(resp, Answer):
                resp = resp.value
            if isinstance(resp, Failure):
                assert step.get('continueOnError'), name
                d.setdefault(step.get('errorKey', 'error'), []).append(resp.value)
                continue
            if resp is None:
                if not step.get('continueOnError'):
                    return requests, d, None
                d.setdefault(step.get('errorKey', 'error'), []).append(f'{path}: failed')
                continue
            pig = {name: refilter(step, resp, d, caller)}
            if extras:
                pig['extras'] = extras
            gates.store(d, name, tbi.jq(step['filter'], pig) if step.get('filter') else pig[name],
                        bool(step.get('filter')))
    return requests, d, tbi.jq(ra['spec']['filter'], d)


# ---------------------------------------------------------------------------------------------
# A stand-in ClickHouse: the decoded SQL, executed in sqlite
# ---------------------------------------------------------------------------------------------

NOW_MS = 1794218652000                    # 2026-11-09 10:04:12 UTC
# THE CLOCK IS FIXED, on a real server too: the records are stored at the times written here, and `now()` in a request is sent as this second (RealClickHouse), so no answer depends on
# when the test runs. check_the_servers_own_clock sends the requests as the page writes them.
ANSWERS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'audit-clickhouse-answers.json')
RECORD = '--record' in sys.argv
H = 3600 * 1000
SNOW = 'github.com/krateo-platformops/snowplow/audit'
RDC = 'rest-dynamic-controller/audit'
RDC_FULL = 'github.com/krateo-platformops/rest-dynamic-controller/audit'      # demo's spelling
IDENT = 'github.com/krateo-platformops/identity-lifecycle/audit'
# The words the table shows for the krateo.action of the scopes read (app.audit.action.*); a test reads a row by its raw action through RAWACT.
ACTW = {'login': 'Sign-in', 'session.logout': 'Sign-out', 'deactivate.user': 'User deactivated', 'revoke.binding': 'Access revoked', 'grant.exchange': 'Privileged access used',
        'pam.request': 'Privileged request', 'pam.stream': 'Privileged stream', 'pam.replay': 'Privileged replay'}
RAWACT = {v: k for k, v in ACTW.items()}
ACTION = 'github.com/krateo-platformops/identity-lifecycle/audit/action'   # the group service's scope: the only one that pairs
ACCESS_REVIEW = 'github.com/krateo-platformops/access-review/audit'
AUTHN = 'github.com/krateo-platformops/authn/audit'      # audit v0.22.0 schema_gen.go:1387 (schemaPopulations); To confirm
PAM_HOP = 'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit'      # audit v0.22.0 schema_gen.go:1400; To confirm against agentgateway-policies 0.8.25
TRACE_KEPT_A = '4f1c9e2a7b3d4c5e8f9a0b1c2d3ea07e'
TRACE_KEPT_SYS = '9b30aa55c1d24e6f8a7b6c5d4e3f11c2'
TRACE_GONE = 'e7d24c1b9a8f4e3d2c1b0a9f8e7d5a19'      # sampled out: not in otel_traces
TRACE_OLD = '71b5e2d3c4b5a69788776655443309de'       # kept, but 9 days ago


def rec(ago_ms, ns, user, method, resource, name, outcome, code, group='', kind='', action='call',
        trace='', scope=SNOW, extra=None):
    attrs = {'event.name': 'audit', 'user.name': user, 'k8s.namespace.name': ns, 'k8s.resource.group': group,
             'k8s.resource.resource': resource, 'k8s.resource.kind': kind, 'k8s.resource.name': name,
             'krateo.action': action, 'http.request.method': method, 'outcome': outcome,
             'http.response.status_code': str(code) if code else ''}
    attrs = {k: v for k, v in attrs.items() if v != ''}      # the library omits an unset field
    if not trace:
        attrs['krateo.audit.no_trace_context'] = 'true'
    attrs.update(extra or {})
    return {'ScopeName': scope, 'Timestamp': NOW_MS - ago_ms, 'TraceId': trace, 'LogAttributes': attrs}


# The mockup's rows, plus every population this page must keep out. Newest first.
AUDIT = [
    rec(0, 'krateo-system', 'admin', 'PATCH', 'alerts', 'example-new-alert-check', 'success', 200,
        group='observability.krateo.io', trace=TRACE_KEPT_SYS),
    rec(22 * 60 * 1000 + 17000, 'team-a', 'j.doe', 'POST', 'githubrepos', 'storefront-web', 'success', 201,
        group='github.krateo.io', trace=TRACE_KEPT_A),
    rec(24 * 60 * 1000 + 10000, 'team-a', 'j.doe', 'POST', 'githubrepos', 'storefront-web', 'failure', 409,
        group='github.krateo.io', trace=TRACE_GONE),
    # rest-dynamic-controller, as it writes on the demo cluster: Kind only, an external host, NO user.name and
    # no trace context.
    rec(2 * H, 'team-a', '', 'POST', '', 'storefront-web',
        'success', 201, group='github.krateo.io', kind='Repo', action='rest.write', scope=RDC,
        extra={'server.address': 'api.github.com'}),
    rec(3 * H, 'team-b', 'ci-bot', 'PATCH', 'labels', 'release-tag', 'failure', 403),
    rec(4 * H, 'demo-system', 'admin', 'DELETE', 'compositions', 'old-demo', 'success', 200,
        group='composition.krateo.io', trace=TRACE_GONE),
    rec(5 * H, '', 'admin', 'POST', 'clusterroles', 'audit-reader', 'success', 201,
        group='rbac.authorization.k8s.io', trace=TRACE_GONE),            # cluster-scoped: no namespace
    rec(6 * H, 'old-team', 'admin', 'DELETE', 'githubrepos', 'gone', 'success', 200,
        group='github.krateo.io'),                                       # a namespace deleted since
    rec(7 * H, 'team-a', 'j.doe', 'GET', 'tables', 'audit-records', 'success', 200,
        group='widgets.templates.krateo.io', action='export'),           # an export: a read
    rec(8 * H, 'team-a', 'j.doe', '', 'githubrepos', 'storefront-web', 'denied', 0,
        group='github.krateo.io'),                                       # no method recorded
    # Previews: never shown, counted in the note.
    rec(9 * H, 'team-a', 'j.doe', 'POST', 'githubrepos', 'preview-repo', 'success', 201,
        group='github.krateo.io', action='call.dryRun'),
    rec(10 * H, 'team-b', 'ci-bot', 'POST', 'labels', 'preview-tag', 'success', 201,
        extra={'krateo.audit.dry_run': 'true'}),
    # Not audit records: the gateway access log and the c8 test rows. Never shown.
    {'ScopeName': 'request', 'Timestamp': NOW_MS - 11 * H, 'TraceId': TRACE_KEPT_A,
     'LogAttributes': {'user': 'admin', 'k8s.namespace.name': 'team-a', 'http.request.method': 'POST'}},
    rec(12 * H, 'team-a', 'tester', 'POST', 'githubrepos', 'c8-probe', 'success', 201, scope='krateo-example/c8'),
    # Outside every window this page offers, and one only the 7d and 30d windows reach.
    rec(40 * 24 * H, 'team-a', 'j.doe', 'POST', 'githubrepos', 'ancient', 'success', 201, group='github.krateo.io'),
    rec(9 * 24 * H, 'team-a', 'j.doe', 'PUT', 'githubrepos', 'last-week', 'success', 200,
        group='github.krateo.io', trace=TRACE_OLD),
    # A record missing user.name: shown, with "—", and counted as incomplete.
    rec(13 * H, 'team-b', '', 'PATCH', 'labels', 'nameless', 'success', 200),
]
# identity-lifecycle membership records, kept apart from AUDIT (every count of that list is pinned): served to the check that reads them.
MEMBERSHIP = [
    # identity-lifecycle membership records. NEW shape (audit v0.15.0): the object is krateo.audit.object_ref.*, no server.address, no
    # k8s.resource.*; the SAME object under the deprecated k8s.resource.* only (the fallback); and the OLD shape (a PUT on a server).
    rec(14 * H, 'team-a', 'system:serviceaccount:krateo-system:identity-lifecycle', 'POST', '', '', 'success', 201, scope=IDENT, action='membership.join',
        extra={'krateo.audit.object_ref.api_group': 'keycloak.ogen.krateo.io', 'krateo.audit.object_ref.resource': 'keycloakusergroupmemberships',
               'krateo.audit.object_ref.kind': 'KeycloakUserGroupMembership', 'krateo.audit.object_ref.name': 'ada-devs',
               'krateo.audit.membership.group': '/org/devs', 'krateo.audit.affected_user.name': 'ada'}),
    rec(15 * H, 'team-a', 'system:serviceaccount:krateo-system:identity-lifecycle', 'DELETE', 'keycloakusergroupmemberships', 'bob-devs', 'success', 200,
        group='keycloak.ogen.krateo.io', kind='KeycloakUserGroupMembership', scope=IDENT, action='membership.leave',
        extra={'krateo.audit.affected_user.name': 'bob'}),
    rec(16 * H, 'team-a', 'system:serviceaccount:krateo-system:identity-lifecycle', 'PUT', '', '', 'success', 200, scope=IDENT, action='membership.join',
        extra={'server.address': 'keycloak.example.test', 'krateo.audit.affected_user.name': 'cy'}),
]

TRACES = [TRACE_KEPT_A, TRACE_KEPT_SYS, TRACE_OLD]
TRACES_AGE = {TRACE_OLD: 9 * 24 * H}

NO_GRANT_NOTE = ("No namespace’s audit trail has been shared with you, so there are no records to show. "
                 "Ask an administrator for access to a namespace.")
INT64 = {'ts_ms', 'matched', 'n', 'total', 'previews', 'unread', 'linked', 'untraced'}   # b and now_s are UInt32: bare


def _balanced(s, start):
    """The index of the parenthesis closing the one at `start`, skipping string literals."""
    depth, i = 0, start
    while i < len(s):
        if s[i] == "'":
            i = s.index("'", i + 1)
        elif s[i] == '(':
            depth += 1
        elif s[i] == ')':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError(f'unbalanced: {s[start:]}')


# The setting every query that can filter by user or search ends with (_audit-a4.tpl, audit.sql.settings).
SQL_SETTINGS = ' SETTINGS query_plan_direct_read_from_text_index = 0'


def to_sqlite(sql):
    """The handful of ClickHouse spellings these queries use, in sqlite. Anything else is sent as
    written, so a query this cannot translate fails here rather than passing on a guess. A query
    parameter ({q:String}) becomes a sqlite named parameter, bound — never spliced — by the caller."""
    assert sql.endswith(' FORMAT JSON'), sql
    s = sql[:-len(' FORMAT JSON')].removesuffix(SQL_SETTINGS)      # a setting of the server changes how it reads, not what it answers
    # A namespace's start: `Timestamp >= toDateTime64(<seconds>, 9)`, and the
    # same per namespace as arrayExists over two lists in step. Timestamp is milliseconds here, so a bound in seconds is x 1000, and the lists become a
    # table of (name, second) pairs. Anything of this shape that does not match is sent as written and fails in sqlite.
    def _pairs(m):
        names, secs = re.findall(r"'([^']*)'", m.group(2)), re.findall(r'\d+', m.group(3))
        assert len(names) == len(secs), m.group(0)
        rows = ' UNION ALL '.join(f"SELECT '{n}' AS n, {x} AS s" for n, x in zip(names, secs))
        return f"EXISTS (SELECT 1 FROM ({rows}) WHERE {m.group(1)} = n AND Timestamp >= s * 1000)"
    s = re.sub(r"arrayExists\(\(n, s\) -> (LogAttributes\['k8s.namespace.name'\]) = n AND Timestamp >= toDateTime64\(s, 9\), \[([^\]]*)\], \[([^\]]*)\]\)", _pairs, s)
    s = re.sub(r'Timestamp >= toDateTime64\((\d+), 9\)', lambda m: f'Timestamp >= {int(m.group(1)) * 1000}', s)
    # ONE scan with GROUPING SETS is what ClickHouse is sent; sqlite has none, so the stand-in answers the three groupings it is equal to (a branch per dimension).
    # That the single scan equals the three is proven on the real ClickHouse (scripts/bench-audit-pairing.sh), NOT here: this test checks the TEXT of the query
    # (facets_sql, breakdown_sql) and the shape of the answer.
    g = re.fullmatch(r"WITH (.+?) AS gns, (.+?) AS gusr, (.+?) AS goc SELECT .*? AS val, (.+?) AS n FROM krateo_audit WHERE (.+) GROUP BY GROUPING SETS .*", s, re.S)
    if g:
        # The chips' count is one multiIf of three counts, each already narrowed by the OTHER filters (the dimension's own is left out): the branch of a
        # dimension takes its own count. The breakdown's is the plain count, the same for all three.
        n_expr = g.group(4)
        if n_expr.startswith('multiIf(grouping(gns) = 0, '):
            args, depth, cur, i, body = [], 0, '', 0, n_expr[len('multiIf('):-1]
            while i < len(body):
                ch = body[i]
                if ch == "'":
                    j = body.index("'", i + 1)
                    cur += body[i:j + 1]
                    i = j
                elif ch == '(':
                    depth += 1
                    cur += ch
                elif ch == ')':
                    depth -= 1
                    cur += ch
                elif ch == ',' and depth == 0:
                    args.append(cur.strip())
                    cur = ''
                else:
                    cur += ch
                i += 1
            args.append(cur.strip())
            assert len(args) == 5, args
            per = {'ns': args[1], 'user': args[3], 'outcome': args[4]}
        else:
            per = {'ns': n_expr, 'user': n_expr, 'outcome': n_expr}
        having = ' HAVING n > 0' if ' HAVING n > 0 ' in s else ''
        s = ' UNION ALL '.join(f"SELECT * FROM (SELECT '{d}' AS dim, {k} AS val, {per[d]} AS n FROM krateo_audit WHERE {g.group(5)} GROUP BY val{having} ORDER BY n DESC, val LIMIT 12)"
                               for d, k in (('ns', g.group(1)), ('user', g.group(2)), ('outcome', g.group(3))))
    s = s.replace('toUnixTimestamp64Milli(Timestamp)', 'Timestamp')
    # The activity buckets: toStartOfInterval in UTC, in seconds — for these sizes a multiple of the
    # size since the epoch (Timestamp is milliseconds here; sqlite integer division floors).
    s = re.sub(r"toUnixTimestamp\(toStartOfInterval\((Timestamp|first_at), INTERVAL (\d+) (MINUTE|HOUR|DAY), 'UTC'\)\)",
               lambda m: f'(({m.group(1)} / 1000) / {int(m.group(2)) * BUCKET_UNIT[m.group(3)]} * {int(m.group(2)) * BUCKET_UNIT[m.group(3)]})', s)
    s = s.replace('toUnixTimestamp(now())', f'({NOW_MS} / 1000)')
    s = re.sub(r'toUnixTimestamp\((min|max)\(Timestamp\)\)', r'(\1(Timestamp) / 1000)', s)
    s = re.sub(r'\{(\w+):(?:String|Int64)\}', r':\1', s)
    s = s.replace('toUnixTimestamp64Milli(', '(')
    s = re.sub(r"\bif\(", 'iif(', s)
    s = re.sub(r"LogAttributes\['([^']*)'\]", r"attr(LogAttributes, '\1')", s)
    s = re.sub(r'now\(\) - INTERVAL (\d+) (HOUR|DAY) - INTERVAL 1 MINUTE',
               lambda m: f'({NOW_MS} - {int(m.group(1)) * (H if m.group(2) == "HOUR" else 24 * H)} - 60000)', s)
    s = re.sub(r'now\(\) - INTERVAL (\d+) (HOUR|DAY)',
               lambda m: f'({NOW_MS} - {int(m.group(1)) * (H if m.group(2) == "HOUR" else 24 * H)})', s)
    s = s.replace('_part_index', '0').replace('_part_offset', 'rowid')
    s = re.sub(r'\b_part\b', '0', s)
    # `ORDER BY x LIMIT 1 BY <key>`: the first row per key in that order. sqlite has no LIMIT BY, so it is a GROUP BY on the key (a bare column of a
    # group is one of its rows; the stand-in's repeated deliveries are identical, so which one does not matter).
    def limit_by(m):
        end, i = None, m.end()
        depth = 0
        while i < len(s):
            c = s[i]
            if c == "'":
                i = s.index("'", i + 1)
            elif c == '(':
                depth += 1
            elif c == ')':
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and s.startswith(' LIMIT ', i):
                break
            i += 1
        return m, i
    while True:
        m = re.search(r'(ORDER BY [^()]*?) LIMIT 1 BY ', s)
        if not m:
            break
        _, stop = limit_by(m)
        s = s[:m.start()] + 'GROUP BY ' + s[m.end():stop] + ' ' + m.group(1) + s[stop:]
    s = s.replace('count() OVER ()', 'count(*) OVER ()').replace('count()', 'count(*)')
    while 'countIf(' in s:
        i = s.index('countIf(')
        j = _balanced(s, i + len('countIf'))
        s = s[:i] + f'sum(CASE WHEN {s[i + len("countIf("):j]} THEN 1 ELSE 0 END)' + s[j + 1:]
    return s


BUCKET_UNIT = {'MINUTE': 60, 'HOUR': 3600, 'DAY': 86400}


def ch_param(value):
    r"""A query parameter as ClickHouse reads it: the escaped format, so a backslash escapes the
    next character (\\ is one backslash, \t a tab, \n a newline, \' a quote)."""
    return re.sub(r'\\(.)', lambda m: {'t': '\t', 'n': '\n', '0': '\0'}.get(m.group(1), m.group(1)), value)


def split_request(path):
    """(the decoded SQL, {name: decoded value} of every param_<name>). The query string is split on
    `&` before any decoding: a `&` inside a value arrives as %26."""
    assert path.startswith('/?'), path
    sql, params = None, {}
    for part in path[2:].split('&'):
        key, _, raw = part.partition('=')
        if key == 'query':
            sql = unquote(raw)
        elif key.startswith('param_'):
            params[key[len('param_'):]] = unquote(raw)
        else:
            raise AssertionError(f'unexpected query parameter {key!r} in {path}')
    assert sql is not None, path
    return sql, params


def position_ci(haystack, needle):
    """ClickHouse positionCaseInsensitiveUTF8: 1-based, 0 when absent (1 for an empty needle)."""
    return (haystack or '').lower().find((needle or '').lower()) + 1


def service_of(r):
    """The `ServiceName` a record is stored with: snowplow writes every record of a change made in the portal (a cluster's refusal and an agent's change included); the other writers have their own."""
    return r.get('ServiceName') or ('snowplow' if r['ScopeName'] == SNOW else r['ScopeName'].split('/')[-2 if '/' in r['ScopeName'] else 0])


class FakeClickHouse:
    def __init__(self, rows=AUDIT, traces=TRACES, quoted=True):
        self.db = sqlite3.connect(':memory:')
        self.db.create_function('attr', 2, lambda js, k: json.loads(js).get(k, ''))
        self.db.create_function('positionCaseInsensitiveUTF8', 2, position_ci)
        self.db.create_function('endsWith', 2, lambda a, b: int((a or '').endswith(b)))
        self.db.create_function('startsWith', 2, lambda a, b: int((a or '').startswith(b)))
        self.db.create_function('concat', -1, lambda *a: ''.join('' if x is None else str(x) for x in a))

        class UniqExactIf:
            def __init__(self):
                self.seen = set()

            def step(self, value, cond):
                if cond:
                    self.seen.add(value)

            def finalize(self):
                return len(self.seen)
        self.db.create_aggregate('uniqExactIf', 2, UniqExactIf)

        class ArgMin:
            def __init__(self):
                self.best = None

            def step(self, value, by):
                if self.best is None or by < self.best[0]:
                    self.best = (by, value)

            def finalize(self):
                return self.best and self.best[1]
        self.db.create_aggregate('argMin', 2, ArgMin)

        class ExtremeIf:
            pick = min

            def __init__(self):
                self.v = None

            def step(self, value, cond):
                if cond and (self.v is None or self.pick(value, self.v) == value):
                    self.v = value

            def finalize(self):
                return self.v or 0
        self.db.create_function('toUInt64OrZero', 1, lambda v: int(v) if isinstance(v, str) and v.isdigit() else (v if isinstance(v, int) and v >= 0 else 0))
        self.db.create_aggregate('minIf', 2, type('MinIf', (ExtremeIf,), {'pick': staticmethod(min)}))
        self.db.create_aggregate('maxIf', 2, type('MaxIf', (ExtremeIf,), {'pick': staticmethod(max)}))
        self.db.execute('CREATE TABLE krateo_audit (ScopeName TEXT, Timestamp INTEGER, TraceId TEXT, LogAttributes TEXT, ServiceName TEXT, Body TEXT)')
        self.db.execute('CREATE TABLE otel_traces (TraceId TEXT, Timestamp INTEGER)')
        for r in rows:
            self.db.execute('INSERT INTO krateo_audit VALUES (?, ?, ?, ?, ?, ?)',
                            (r['ScopeName'], r['Timestamp'], r['TraceId'], json.dumps(r['LogAttributes']), service_of(r), r.get('Body', '')))
        for t in traces:
            self.db.execute('INSERT INTO otel_traces VALUES (?, ?)', (t, NOW_MS - TRACES_AGE.get(t, H)))
        self.quoted, self.queries, self.params = quoted, [], []

    def audit_rows(self):
        return self.db.execute('SELECT count(*) FROM krateo_audit').fetchone()[0]

    def __call__(self, path):
        sql, params = split_request(path)
        self.queries.append(sql)
        self.params.append(params)
        bound = {k: ch_param(v) for k, v in params.items()}
        if set(re.findall(r'\{(\w+):(?:String|Int64)\}', sql)) != set(bound):
            raise AssertionError(f'{{x:String}} and param_x must come together: {path}')
        cur = self.db.execute(to_sqlite(sql), bound)
        cols = [c[0] for c in cur.description]
        data = []
        for row in cur.fetchall():
            data.append({c: (str(v) if (self.quoted and c in INT64 and isinstance(v, int)) else v)
                         for c, v in zip(cols, row)})
        return {'meta': [{'name': c} for c in cols], 'data': data, 'rows': len(data)}


def _digest(obj):
    import hashlib
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def answer_key(rows, traces, quoted, path):
    """The identity of one request: the records it was sent over, how 64-bit integers are sent, and the request as the chart wrote it."""
    return _digest([_digest(rows), _digest(traces), bool(quoted), path])


def comparable(answer):
    """What two runs of the same request must agree on: everything but how much the server read for it and how long it took. Which records lie together in the table, and with them how
    many are read, is the server's own matter, and no page reads it."""
    return {k: v for k, v in answer.items() if k != 'statistics'}


RECORDED = {}                                  # key -> answer, loaded (plain run, verify) or built (--record)
REAL_SEEN, REAL_MISMATCH = set(), []


def _load_recorded():
    if not RECORDED and os.path.exists(ANSWERS_FILE) and not RECORD:
        RECORDED.update(json.load(open(ANSWERS_FILE))['answers'])


def at_fixed_now(path):
    """The request with the clock of these tests in place of the server's: each `now()` is the second of NOW_MS, nothing else changes."""
    parts = path.split('&')
    sql = unquote(parts[0].partition('=')[2])
    assert parts[0].startswith('/?query='), path[:200]
    left = re.findall(r'\b(?:now64|today|yesterday|current_?timestamp|utc_?timestamp)\b|\bnow\((?!\))', sql, re.I)
    assert not left, f'the request reads the clock in another way ({left}): {sql[:200]}'
    return '&'.join(['/?query=' + quote(sql.replace('now()', f'toDateTime({NOW_MS // 1000})'), safe='')] + parts[1:])


class RealClickHouse:
    """A real ClickHouse server in the stand-in's place (AUDIT_TEST_CLICKHOUSE=http://host:8123): the request the chart sends is forwarded as it is, the table is
    emptied and filled for each case, and `now()` in the request is the fixture's NOW_MS. Only the identity-provider checks use it (Store), to show the query means on a real
    server what it means in sqlite."""
    created = False
    unrecorded = False  # True: a check that runs on a real server only, so its answers are not kept in the recorded file
    own_clock = False   # True: the records are moved to the server's own time and the request is sent exactly as the page writes it (its answers are never kept)
    owner = None        # the store whose records are in the table now: every store is its own database (as in the stand-in), so a store loads its records when it is asked

    def __init__(self, rows=AUDIT, traces=TRACES, quoted=True):
        self.base = os.environ['AUDIT_TEST_CLICKHOUSE'].rstrip('/')
        self.queries, self.params = [], []
        self.rows, self.traces, self.quoted = list(rows), list(traces), quoted

    def audit_rows(self):
        """How many records the table holds now (its own, loaded if another store had the table)."""
        if RealClickHouse.owner is not self:
            self._load()
        return int(self._run('SELECT count() FROM krateo_audit').strip())

    def _load(self):
        import datetime
        import time
        rows, traces = self.rows, self.traces
        RealClickHouse.owner = self
        if not RealClickHouse.created:
            # the platform's own tables, never a simplified one: a query that the real table refuses (its maps, its text indexes) has to fail here too
            ddl = '\n'.join(l for l in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'audit-clickhouse-tables.sql')).read().split('\n') if not l.startswith('--'))
            for statement in filter(str.strip, ddl.split(';\n')):
                self._run(statement.strip())
            print('ClickHouse', self._run('SELECT version()').strip() + ', the platform\'s tables, the login of the page:', self._ask('/?query=SELECT%20currentUser()').strip())
            RealClickHouse.created = True
        self._run('TRUNCATE TABLE krateo_audit')
        self._run('TRUNCATE TABLE otel_traces')
        shift = int(time.time()) * 1000 - NOW_MS if self.own_clock else 0

        def stamp(ms):
            d = datetime.datetime.fromtimestamp((ms + shift) / 1000, datetime.timezone.utc)
            return d.strftime('%Y-%m-%d %H:%M:%S.') + f'{d.microsecond // 1000:03d}000000'
        body = '\n'.join(json.dumps({'ScopeName': r['ScopeName'], 'Timestamp': stamp(r['Timestamp']), 'TraceId': r['TraceId'], 'LogAttributes': r['LogAttributes'], 'ServiceName': service_of(r), 'Body': r.get('Body', '')}) for r in rows)
        if body:
            self._run('INSERT INTO krateo_audit FORMAT JSONEachRow', body, 'date_time_input_format=best_effort')
        tbody = '\n'.join(json.dumps({'TraceId': t, 'Timestamp': stamp(NOW_MS - TRACES_AGE.get(t, H))}) for t in traces)
        if tbody:
            self._run('INSERT INTO otel_traces FORMAT JSONEachRow', tbody, 'date_time_input_format=best_effort')

    def _run(self, query, body=None, settings=''):
        import urllib.request
        from urllib.parse import quote as q
        settings = f'&{settings}' if settings else ''
        # a long statement (the tables) is the body of the request; an INSERT has its records there
        create = query.startswith('CREATE')
        url = f'{self.base}/?' + ('' if create else f'query={q(query)}') + settings
        req = urllib.request.Request(url, data=query.encode() if create else body.encode() if body is not None else (b'' if query.startswith('TRUNCATE') else None))
        try:
            return urllib.request.urlopen(req, timeout=60).read().decode()
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'ClickHouse refused: {exc.read().decode()[:600]}') from exc

    def _ask(self, path):
        """A query of the page: as the page's own login, with the limits that login has on the platform."""
        import urllib.request
        if not self.own_clock:
            path = at_fixed_now(path)
        return urllib.request.urlopen(urllib.request.Request(f'{self.base}{path}', headers={'X-ClickHouse-User': 'snowplow_reader'}), timeout=120).read().decode()

    def __call__(self, path):
        import urllib.error
        self.queries.append(split_request(path)[0])
        if RealClickHouse.owner is not self:
            self._load()
        # 64-bit integers as the server is told to send them: quoted ("42") or bare (42). The page must read both.
        path += f'&output_format_json_quote_64bit_integers={int(bool(self.quoted))}'
        try:
            answer = json.loads(self._ask(path))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'ClickHouse refused: {exc.read().decode()[:800]}') from exc
        if self.unrecorded or self.own_clock:
            return answer
        key = answer_key(self.rows, self.traces, self.quoted, path[:path.rindex('&output_format_json_quote_64bit_integers')])
        asked = split_request(path[:path.rindex('&output_format_json_quote_64bit_integers')])[0][:160]
        if RECORD:
            if comparable(RECORDED.setdefault(key, comparable(answer))) != comparable(answer):
                REAL_MISMATCH.append(f'the same request over the same records was answered in two ways: {asked}')
        else:
            _load_recorded()
            REAL_SEEN.add(key)
            if key not in RECORDED:
                REAL_MISMATCH.append(f'no recorded answer for: {asked}')
            elif comparable(RECORDED[key]) != comparable(answer):
                REAL_MISMATCH.append(f'the real answer differs from the recorded one for: {asked}')
        return answer


def Store(rows):
    """The stand-in, or a real server when AUDIT_TEST_CLICKHOUSE is set."""
    return RealClickHouse(rows=rows) if os.environ.get('AUDIT_TEST_CLICKHOUSE') else FakeClickHouse(rows=rows)


def _start_clickhouse():
    """--clickhouse: ONE server container, started here and always stopped (also on a failure or Ctrl-C), on the image test-agents-cost.py runs, pinned by digest
    (scripts/_clickhouse_image.py). Every check then reads from it: the stand-in cannot run the one-pass query (arrays, lambdas, sipHash128). Bound to 127.0.0.1
    on a free port; AUDIT_TEST_CLICKHOUSE=<url> uses a server that is already there instead (it needs fixtures/audit-clickhouse-users.xml in its users.d)."""
    import atexit
    import socket
    import time
    import urllib.request
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from _clickhouse_image import CLICKHOUSE_IMAGE
    with socket.socket() as sk:
        sk.bind(('127.0.0.1', 0))
        port = sk.getsockname()[1]
    name = f'audit-test-ch-{os.getpid()}'
    done = subprocess.run(['docker', 'run', '-d', '--rm', '--name', name, '-p', f'127.0.0.1:{port}:8123', '-e', 'CLICKHOUSE_SKIP_USER_SETUP=1',
                           '-v', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'audit-clickhouse-users.xml') + ':/etc/clickhouse-server/users.d/audit-page.xml:ro',
                           '--ulimit', 'nofile=262144:262144', CLICKHOUSE_IMAGE], capture_output=True, text=True)
    if done.returncode:
        sys.exit(f'--clickhouse: the server did not start: {done.stderr.strip()[:600]}')
    atexit.register(lambda: subprocess.run(['docker', 'rm', '-f', name], capture_output=True))
    for _ in range(90):
        try:
            if urllib.request.urlopen(f'http://127.0.0.1:{port}/ping', timeout=2).read().strip() == b'Ok.':
                return f'http://127.0.0.1:{port}'
        except OSError:
            time.sleep(1)
    sys.exit('--clickhouse: the server did not answer in 90 seconds')


if '--clickhouse' in sys.argv and not os.environ.get('AUDIT_TEST_CLICKHOUSE'):
    os.environ['AUDIT_TEST_CLICKHOUSE'] = _start_clickhouse()
if '--clickhouse' in sys.argv:
    os.environ['AUDIT_TEST_ALL_REAL'] = '1'

class RecordedClickHouse(FakeClickHouse):
    """The plain run's server: the answers the REAL ClickHouse gave to exactly these requests over exactly these records (--clickhouse --record writes them,
    --clickhouse compares against them). A request with no recorded answer fails the check that asked: it is never answered by guessing."""

    def __init__(self, rows=AUDIT, traces=TRACES, quoted=True):
        super().__init__(rows=rows, traces=traces, quoted=quoted)
        self.rows, self.traces = list(rows), list(traces)
        _load_recorded()

    def __call__(self, path):
        sql, params = split_request(path)
        self.queries.append(sql)
        self.params.append(params)
        if set(re.findall(r'\{(\w+):(?:String|Int64)\}', sql)) != set(params):
            raise AssertionError(f'{{x:String}} and param_x must come together: {path}')
        key = answer_key(self.rows, self.traces, self.quoted, path)
        if key not in RECORDED:
            raise AssertionError(f'no recorded answer of the real server for this request (run test-audit-page.py --clickhouse --record and review the diff): {sql[:200]}')
        return copy.deepcopy(RECORDED[key])


if not (os.environ.get('AUDIT_TEST_CLICKHOUSE') and os.environ.get('AUDIT_TEST_ALL_REAL')):
    FakeClickHouse_sqlite = FakeClickHouse  # noqa: F811 -- the sqlite stand-in stays reachable by this name; every plain check now reads the recorded answers
    FakeClickHouse = RecordedClickHouse  # noqa: F811

# AUDIT_TEST_ALL_REAL=1 (with AUDIT_TEST_CLICKHOUSE): EVERY check reads from the real server, not only the identity-provider ones. A query that sqlite cannot run (arrays,
# lambdas, sipHash128: the one-pass sign-in query) is then run as it is. A few checks lean on the stand-in's own database handle (`.db`) and stay with it.
if os.environ.get('AUDIT_TEST_CLICKHOUSE') and os.environ.get('AUDIT_TEST_ALL_REAL'):
    FakeClickHouse = RealClickHouse  # noqa: F811 -- deliberate: the same name, the server behind it


# ---------------------------------------------------------------------------------------------
# apiserver fixtures, as snowplow's ServiceAccount reads them (unnarrowed)
# ---------------------------------------------------------------------------------------------

APISERVER = {
    'namespaces': {'items': [{'metadata': {'name': n, 'creationTimestamp': NS_CREATED}} for n in
                             ['team-a', 'team-b', 'krateo-system', 'demo-system', NS, TRACE_NS, SD_NS]]},
    'allNamespaces': {'metadata': {'name': NS}},
    'tracePage': {'items': [{'metadata': {'name': 'page-trace-detail', 'namespace': TRACE_NS}}]},
    'raisePage': {'items': [{'metadata': {'name': 'page-request-new', 'namespace': SD_NS}}]},
}


def served(ch=None):
    out = dict(APISERVER)
    ch = ch or FakeClickHouse()
    out.update({'rows': ch, 'summary': ch, 'facets': ch, 'trend': ch, 'breakdown': ch, 'portalChanges': ch})
    return out, ch


def records(c, extras, caller=ADMIN, ch=None):
    responses, ch = served(ch)
    reqs, _, out = resolve(c.get('RESTAction', 'audit-records'), extras, responses, caller)
    return [r for r in reqs if r[0] in ('rows', 'summary')], out, ch


def scope_of(c, extras, caller=ADMIN):
    """The output of audit-scope for a caller (the page's frame and the filters: access stages only)."""
    return resolve(c.get('RESTAction', 'audit-scope'), extras, dict(APISERVER), caller)[2]


def raise_page(c, caller, page='yes'):
    """The output of audit-raise-page for a caller. `page`: "yes" the page root is there (the caller's rights decide), "missing" it is not installed (an empty list, a definite answer),
    "refused" the apiserver refused it, "error" a read that failed without saying either (a timeout, a server error)."""
    responses = dict(APISERVER)
    responses['raisePage'] = {'yes': APISERVER['raisePage'],
                              'missing': {'items': []},
                              'refused': Failure({'code': 403, 'message': 'forbidden'}),
                              'error': Failure({'code': 500, 'message': 'the server was unable to return a response'})}[page]
    return resolve(c.get('RESTAction', 'audit-raise-page'), {}, responses, caller)[2]


def drawn(c, widget, out, label):
    """The ids a flex draws, from the data its own RESTAction gave it."""
    return [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Flex', widget, out, {}, label)['spec']['widgetData']['items']]


def unclocked(out):
    """A page's answer without `readAt`: the server's clock, which two asks of the same page do not share."""
    return {k: v for k, v in out.items() if k != 'readAt'} if isinstance(out, dict) else out


def records_all(c, extras, caller=ADMIN, ch=None, broken=()):
    """Every ClickHouse request of audit-records ({stage: path}), its output and the stand-in. A stage
    in `broken` fails (snowplow's continueOnError)."""
    responses, ch = served(ch)
    for name in broken:
        fail = broken[name] if isinstance(broken, dict) else None
        responses[name] = (lambda path, fail=fail: fail if isinstance(fail, Answer) else Failure(fail)) if fail is not None else (lambda path: None)
    reqs, _, out = resolve(c.get('RESTAction', 'audit-records'), extras, responses, caller)
    return {n: pth for n, pth in reqs if n in ('rows', 'summary', 'trend', 'breakdown')}, out, ch


def facets(c, extras, caller=ADMIN, ch=None):
    responses, ch = served(ch)
    reqs, _, out = resolve(c.get('RESTAction', 'audit-facets'), extras, responses, caller)
    return [r for r in reqs if r[0] == 'facets'], out


def table(c, out, extras, label):
    return tbi.resolved_widget(c, 'Table', 'audit-records', out, extras, label)['spec']['widgetData']['dataSource']


def cells(row):
    return {x['valueKey']: x for x in row}


def col(rows, key):
    return [cells(r)[key]['stringValue'] for r in rows]


def expect(problems, label, got, want):
    if got != want:
        problems.append(f'{label}: got {got!r}, want {want!r}')


def sql_of(path):
    return split_request(path)[0]


BREAKGLASS = 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit'      # emergency access
WRITTEN = ("if(LogAttributes['krateo.audit.record_phase'] = 'intent', 'started', "
           "if(LogAttributes['krateo.audit.outcome'] != '', LogAttributes['krateo.audit.outcome'], LogAttributes['outcome']))")
# A refused request (emergency access, or an account request, DECISION: its own attribute first, the body of an older record else) is written as a success of the refusal: it reads as no outcome.
DECISION = ("if(LogAttributes['krateo.action'] != 'accessrequest.decision', '', if(LogAttributes['krateo.audit.decision'] != '', LogAttributes['krateo.audit.decision'], "
            "if(Body = 'access request approved', 'approved', if(Body = 'access request rejected', 'rejected', ''))))")
OUTCOME = f"if(((ScopeName = '{BREAKGLASS}' AND LogAttributes['krateo.action'] = 'grant.deny') OR (ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit' AND {DECISION} = 'rejected')) AND {WRITTEN} = 'success', 'none', {WRITTEN})"
# WHO: the person who took an emergency step is acted_by.name, never the controller that wrote it.
ACTOR = (f"multiIf(ScopeName != '{BREAKGLASS}', LogAttributes['user.name'], LogAttributes['krateo.audit.acted_by.name'] != '', LogAttributes['krateo.audit.acted_by.name'], "
         "LogAttributes['krateo.audit.acted_by.program'] = 'true' OR LogAttributes['krateo.action'] = 'grant.expire', 'krateo:platform', 'krateo:unknown')")
# The SQL this page sends, written out independently of the chart's defines.
SCOPES = ("(ScopeName IN ('github.com/krateo-platformops/snowplow/audit', 'rest-dynamic-controller/audit', "
          "'github.com/krateo-platformops/rest-dynamic-controller/audit', "
          "'github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/access-review/audit', "
          "'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/idp', "
          "'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit') OR "
          "(ScopeName = 'github.com/krateo-platformops/authn/audit' AND LogAttributes['krateo.action'] IN "
          "('authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc', 'grant.exchange')))")
PAIRED = "'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/identity-lifecycle/audit'"  # the scopes that write intent/result pairs (audit.scopes.paired)
RID = "LogAttributes['krateo.audit.request_id']"
# what names one change: in the controllers' scope the id AND the action (an expiry and the deletion after it share an id), else the id alone (audit.attr.changeId)
CHANGE = f"if(ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit', concat({RID}, '|', LogAttributes['krateo.action']), {RID})"
PHASE = "LogAttributes['krateo.audit.record_phase']"
AFFECTED_KEY = "if(LogAttributes['krateo.audit.affected_user.uid'] != '', LogAttributes['krateo.audit.affected_user.uid'], LogAttributes['krateo.audit.affected_user.name'])"
# WHICH RECORDS COUNT (portal#1058), written out here independently of the chart: not an intent, or an intent without an id, or an intent whose id has no
# result anywhere (a bounded lookup that no chip filter reaches) and that is the group.* one of its id (or whose id has no group.* intent).
# ONE PASS reads both lookups (the results and group intents of an id, the sign-ins the platform already shows) in one scalar of three arrays, `LINKS`, written out here
# independently of the chart (audit.sql.links); the two conditions below read a slot of it.
LINKS_FIELDS = "(SELECT arrayConcat(a, arrayMap(x -> concat(x.1, '|', toString(x.2)), arrayFilter((x, i) -> s[i + 1].1 = x.1, s, arrayEnumerate(s)))), g, h FROM (SELECT groupArrayArray(res_ids) AS a, arraySort(arrayDistinct(groupArrayArray(res_at))) AS s, groupArrayArray(gint_ids) AS g, groupArrayArray(hidden) AS h FROM (SELECT hh, cc, groupArrayIf(rid, is_res) AS res_ids, groupArrayIf(tuple(rid, tns), is_res AND sc = 'github.com/krateo-platformops/identity-lifecycle/audit') AS res_at, groupArrayIf(rid, is_gint) AS gint_ids, groupArrayIf(tuple(tms, rr, ee), is_idp) AS idps, groupArrayIf(tms, is_authn) AS atimes, arrayMap(i -> sipHash128(i.1, hh, cc, i.2, i.3), arrayFilter(i -> arrayExists(x -> x >= i.1 - 60000 AND x <= i.1 + 600000, atimes), idps)) AS hidden FROM (SELECT tms, tns, sc, hh, cc, rr, ee, rid, "
LINKS_TAIL = ") GROUP BY hh, cc)))"
COUNTED = (f"(ScopeName NOT IN ({PAIRED}) OR {RID} = '' OR {PHASE} NOT IN ('intent', 'result') OR (if({PHASE} = 'intent', {CHANGE}, concat({CHANGE}, '|', toString(toUnixTimestamp64Nano(Timestamp)))) NOT IN (SELECT arrayJoin(tupleElement({{links}}, 1))) "
           f"AND ({PHASE} = 'result' OR startsWith(LogAttributes['krateo.action'], 'group.') OR {RID} NOT IN (SELECT arrayJoin(tupleElement({{links}}, 2))))))")
# THE IDENTITY PROVIDER'S SIGN-IN THE PLATFORM'S OWN SIGN-IN ALREADY SHOWS, written out independently of the chart: hidden only when it succeeded and an authn sign-in or
# step-up that succeeded carries the same non-empty session hash and client id, from one minute before to ten minutes after it.
IDP = 'github.com/krateo-platformops/identity-lifecycle/audit/idp'
EVID = "LogAttributes['krateo.audit.source_event.id']"      # the provider's event id (with the realm: one event, however often delivered)
IDP_HASH, IDP_CLIENT = "LogAttributes['krateo.audit.identity_provider.session_sha256']", "LogAttributes['krateo.audit.identity_provider.client_id']"
IDP_REALM = "LogAttributes['krateo.audit.identity_provider.realm']"
_T = 'toUnixTimestamp64Milli(Timestamp)'
_ACT = "LogAttributes['krateo.action']"
_AUTHN_ACTS = "'authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc'"
_AUTHN = 'github.com/krateo-platformops/authn/audit'
LINKS = (LINKS_FIELDS + f"(sc = '{IDP}' AND act = 'idp.signin' AND oc = 'success') AS is_idp, (sc = '{_AUTHN}' AND act IN ({_AUTHN_ACTS}) AND oc = 'success') AS is_authn, (sc IN ({PAIRED}) AND ph = 'result') AS is_res, "
         f"(sc IN ({PAIRED}) AND ph = 'intent' AND startsWith(act, 'group.')) AS is_gint FROM (SELECT {_T} AS tms, toUnixTimestamp64Nano(Timestamp) AS tns, ScopeName AS sc, {_ACT} AS act, {OUTCOME} AS oc, {IDP_HASH} AS hh, {IDP_CLIENT} AS cc, {IDP_REALM} AS rr, {EVID} AS ee, {CHANGE} AS rid, {PHASE} AS ph "
         f"FROM krateo_audit WHERE Timestamp > now() - INTERVAL {{window}} - INTERVAL 1 MINUTE AND ((ScopeName IN ('{IDP}', '{_AUTHN}') AND {_ACT} IN ('idp.signin', {_AUTHN_ACTS}) AND {IDP_HASH} != '' AND {IDP_CLIENT} != '') "
         f"OR (ScopeName IN ({PAIRED}) AND {RID} != '' AND Timestamp > now() - INTERVAL {{window}} AND ({PHASE} = 'result' OR ({PHASE} = 'intent' AND startsWith({_ACT}, 'group.'))))))" + LINKS_TAIL)
COUNTED = COUNTED.replace('{links}', LINKS)
IDP_SHOWN = (f"(ScopeName != '{IDP}' OR {_ACT} != 'idp.signin' OR {OUTCOME} != 'success' OR {IDP_HASH} = '' OR {IDP_CLIENT} = '' OR "
             f"sipHash128({_T}, {IDP_HASH}, {IDP_CLIENT}, {IDP_REALM}, {EVID}) NOT IN (SELECT arrayJoin(tupleElement({LINKS}, 3))))")
POP = SCOPES + ' AND ' + COUNTED + ' AND ' + IDP_SHOWN
DEDUPE_KEY = (f"if({RID} != '', concat({RID}, '|', {PHASE}, '|', LogAttributes['krateo.action'], '|', {AFFECTED_KEY}), "
              f"if({EVID} != '', concat('idp|', LogAttributes['krateo.audit.identity_provider.realm'], '|', {EVID}, '|', LogAttributes['krateo.action']), ''))")
DK = f"{DEDUPE_KEY}, if({RID} != '' OR {EVID} != '', 0, _part_index), if({RID} != '' OR {EVID} != '', 0, _part_offset)"
N = f"(countIf({RID} = '' AND {EVID} = '') + uniqExactIf({DEDUPE_KEY}, {RID} != '' OR {EVID} != ''))"
DRY = "(LogAttributes['krateo.audit.dry_run'] = 'true' OR endsWith(LogAttributes['krateo.action'], '.dryRun'))"
def oref(attr, legacy):
    """The SQL the chart reads an object's `attr` with (_audit.tpl audit.attr.*): object_ref first, the deprecated k8s.resource.<legacy> else."""
    return (f"if(LogAttributes['krateo.audit.object_ref.{attr}'] != '', LogAttributes['krateo.audit.object_ref.{attr}'], "
            f"LogAttributes['k8s.resource.{legacy}'])")


OBJ_RESOURCE, OBJ_KIND, OBJ_GROUP, OBJ_NAME = oref('resource', 'resource'), oref('kind', 'kind'), oref('api_group', 'group'), oref('name', 'name')


KEPT = ("(TraceId != '' AND TraceId IN (SELECT TraceId FROM otel_traces WHERE Timestamp > now() - INTERVAL 7 DAY "
        "AND TraceId IN (SELECT TraceId FROM krateo_audit WHERE " + SCOPES +
        " AND Timestamp > now() - INTERVAL 7 DAY AND TraceId != '')))")
UNREAD = ("((LogAttributes['krateo.audit.incomplete'] != '' AND NOT (" + OUTCOME + " = 'denied' AND LogAttributes['krateo.audit.denial_reason'] IN ('no_mapping', 'ambiguous_mapping', 'not_a_service_account') AND LogAttributes['krateo.audit.incomplete'] = 'actor_class,verb,method') AND NOT (ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit/action' AND LogAttributes['krateo.action'] IN ('user.deactivate', 'user.reactivate', 'user.read') AND " + OUTCOME + " = 'denied' AND LogAttributes['krateo.audit.incomplete'] = 'refused_value')) OR (NOT (ScopeName = 'github.com/krateo-platformops/authn/audit' AND LogAttributes['krateo.action'] IN ('grant.exchange', 'token.exchange') AND LogAttributes['krateo.audit.denial_reason'] IN ('subject_token_invalid', 'subject_token_expired')) AND ((LogAttributes['user.name'] = '' AND ScopeName NOT IN ('rest-dynamic-controller/audit', "
          "'github.com/krateo-platformops/rest-dynamic-controller/audit') AND NOT (ScopeName = 'github.com/krateo-platformops/authn/audit' AND " + OUTCOME + " = 'denied' AND ("
          "(LogAttributes['krateo.action'] IN ('authn.login.basic', 'authn.login.ldap') AND LogAttributes['krateo.audit.denial_reason'] IN ('bad_credentials', 'unknown_account')) OR "
          "(LogAttributes['krateo.action'] = 'authn.login.ldap' AND LogAttributes['krateo.audit.denial_reason'] = 'ambiguous_account') OR "
          "(LogAttributes['krateo.action'] IN ('authn.login.oidc', 'authn.login.oauth', 'authn.stepup.oidc') AND LogAttributes['krateo.audit.denial_reason'] = 'code_rejected') OR "
          "(LogAttributes['krateo.action'] IN ('authn.login.oidc', 'authn.stepup.oidc') AND LogAttributes['krateo.audit.denial_reason'] = 'id_token_rejected') OR "
          "(LogAttributes['krateo.audit.repeated.count'] != '' AND LogAttributes['krateo.action'] IN ('authn.login.basic', 'authn.login.ldap', 'authn.login.oidc', 'authn.login.oauth', 'authn.stepup.oidc', 'grant.exchange', 'token.exchange')))) AND "
          "NOT (ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit/idp' AND ((LogAttributes['krateo.action'] = 'idp.signin' AND " + OUTCOME + " IN ('failure', 'denied')) OR LogAttributes['krateo.action'] = 'idp.account.reset_requested' OR (LogAttributes['krateo.action'] = 'idp.account.created' AND " + OUTCOME + " IN ('failure', 'denied'))))) OR "
          "(LogAttributes['k8s.namespace.name'] = '' AND ScopeName NOT IN ('github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/access-review/audit', 'github.com/krateo-platformops/authn/audit', 'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/idp', 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit') AND NOT (LogAttributes['krateo.audit.object_ref.scope'] = 'cluster')) OR "
          "(" + OBJ_RESOURCE + " = '' AND " + OBJ_KIND + " = '' AND "
          "LogAttributes['server.address'] = '' AND LogAttributes['url.path'] = '' AND LogAttributes['krateo.audit.repeated.count'] = '' AND ScopeName != 'github.com/krateo-platformops/identity-lifecycle/audit/idp') OR " + OUTCOME + " NOT IN ('none', 'success', 'failure', 'denied', 'unknown', 'started'))))")
ROWS_COLS = ("SELECT toUnixTimestamp64Milli(Timestamp) AS ts_ms, ScopeName AS scope, " + ACTOR + " AS usr, "
            "LogAttributes['krateo.action'] AS act, LogAttributes['http.request.method'] AS method, LogAttributes['krateo.audit.verb'] AS verb, "
            + OBJ_RESOURCE + " AS res, " + OBJ_KIND + " AS kind, "
            + OBJ_GROUP + " AS grp, " + OBJ_NAME + " AS name, "
            "LogAttributes['k8s.namespace.name'] AS ns, " + OUTCOME + " AS outcome, "
            "LogAttributes['http.response.status_code'] AS code, LogAttributes['server.address'] AS server, "
            "LogAttributes['krateo.audit.membership.group'] AS mgroup, "
            "LogAttributes['krateo.audit.affected_user.name'] AS affected, LogAttributes['krateo.audit.affected_user.uid'] AS affected_uid, "
            "if(LogAttributes['krateo.audit.denial_reason'] != '', LogAttributes['krateo.audit.denial_reason'], LogAttributes['krateo.audit.identity_provider.error_code']) AS denial, LogAttributes['krateo.audit.status_reason'] AS status_reason, "
            "LogAttributes['krateo.audit.pam.grant_id'] AS grant_id, LogAttributes['krateo.audit.approver.user.name'] AS approver, "
            "LogAttributes['krateo.audit.identity_provider.client_id'] AS idp_client, LogAttributes['krateo.audit.credential.type'] AS idp_cred, "
            "LogAttributes['krateo.audit.changed_fields'] AS idp_fields, LogAttributes['krateo.audit.identity_provider.broker'] AS idp_broker, "
            "LogAttributes['krateo.audit.affected_user.name'] AS idp_account, "
            "LogAttributes['krateo.audit.object_ref.subresource'] AS subres, LogAttributes['krateo.audit.incomplete'] AS incomplete, LogAttributes['url.path'] AS upath, LogAttributes['krateo.audit.repeated.count'] AS rcount, "
            "LogAttributes['krateo.audit.no_trace_context'] AS no_trace, LogAttributes['krateo.audit.grant.scope_name'] AS g_name, LogAttributes['krateo.audit.grant.scope'] AS g_right, "
            "LogAttributes['krateo.audit.grant.target_namespace'] AS g_target, LogAttributes['krateo.audit.grant.not_before'] AS g_from, LogAttributes['krateo.audit.grant.expires_at'] AS g_to, "
            "if(ScopeName = '" + BREAKGLASS + "', LogAttributes['krateo.audit.affected_user.name'], '') AS g_for, TraceId AS trace_id, "
            + RID + " AS rid, " + PHASE + " AS phase, "
            + KEPT + " AS kept, LogAttributes['krateo.audit.object_ref.scope'] AS scopekind"
            ", toString(toUnixTimestamp64Nano(Timestamp)) AS ts_ns, LogAttributes['krateo.audit.access.role_kind'] AS a_role_kind, LogAttributes['krateo.audit.access.role_name'] AS a_role_name, LogAttributes['krateo.audit.access.recipients'] AS a_to, LogAttributes['krateo.audit.access.recipients_count'] AS a_to_n, LogAttributes['krateo.audit.access.recipients_before'] AS a_before, LogAttributes['krateo.audit.access.recipients_before_count'] AS a_before_n, LogAttributes['krateo.audit.access.rules_added_count'] AS a_added_n, LogAttributes['krateo.audit.access.rules_removed_count'] AS a_removed_n, LogAttributes['krateo.audit.access.basis'] AS a_basis, LogAttributes['krateo.audit.approval.state'] AS a_approval, LogAttributes['krateo.audit.account.groups'] AS a_groups, LogAttributes['krateo.audit.account.groups_count'] AS a_groups_n, LogAttributes['krateo.audit.account.groups_before'] AS a_groups_before, LogAttributes['krateo.audit.account.groups_before_count'] AS a_groups_before_n, " + DECISION + " AS a_decision")
# The page FIRST: the ids of the (at most 200) rows that survive the dedupe, found from the columns the filter needs only, then the 25 columns for those rows alone, and the
# number of matches as an aggregate of its own: no window function holds every matching row with all its columns.
ROWS_WHERE = POP + " AND Timestamp > now() - INTERVAL {window} AND NOT " + DRY + "{access}{cond}"
ROWS_SQL = ("SELECT *, (SELECT " + N + " FROM krateo_audit WHERE " + ROWS_WHERE + ") AS matched, toUnixTimestamp(now()) AS now_s FROM (" + ROWS_COLS + " FROM krateo_audit WHERE " + ROWS_WHERE +
            " AND Timestamp >= (SELECT min(Timestamp) FROM (SELECT Timestamp FROM krateo_audit WHERE " + ROWS_WHERE +
            " ORDER BY Timestamp DESC LIMIT 1 BY " + DK + " LIMIT 200)) ORDER BY Timestamp DESC LIMIT 1 BY " + DK + ") ORDER BY ts_ms DESC LIMIT 200" + SQL_SETTINGS + " FORMAT JSON")
SUMMARY_SQL = ("SELECT " + N + " AS total, toUnixTimestamp(now()) AS now_s, countIf(" + DRY + ") AS previews, countIf(NOT " + DRY + " AND " + UNREAD +
               ") AS unread, countIf(NOT " + DRY + " AND " + KEPT + ") AS linked, countIf(NOT " + DRY +
               " AND LogAttributes['krateo.audit.no_trace_context'] = 'true') AS untraced FROM krateo_audit WHERE " +
               POP + " AND Timestamp > now() - INTERVAL {window}{access}{cond}" + SQL_SETTINGS + " FORMAT JSON")


def facets_text(window, access):
    """The chips and the breakdown: ONE scan of the table, grouped three ways at once (GROUPING SETS), the 12 largest values of each dimension."""
    return (f"WITH LogAttributes['k8s.namespace.name'] AS gns, {ACTOR} AS gusr, {OUTCOME} AS goc SELECT "
            "multiIf(grouping(gns) = 0, 'ns', grouping(gusr) = 0, 'user', 'outcome') AS dim, multiIf(grouping(gns) = 0, gns, grouping(gusr) = 0, gusr, goc) AS val, "
            f"{N} AS n, max(toUnixTimestamp(now())) AS now_s FROM krateo_audit WHERE {POP.replace('{window}', window)} AND Timestamp > now() - INTERVAL {window} AND NOT {DRY}{access}"
            " GROUP BY GROUPING SETS ((gns), (gusr), (goc)) ORDER BY dim, n DESC, val LIMIT 12 BY dim" + SQL_SETTINGS + " FORMAT JSON")


def n_if(cond=''):
    """The chips' count with a condition: only the records that also meet it (the filters the chip does not itself stand for)."""
    return f"(countIf({RID} = '' AND {EVID} = ''{cond}) + uniqExactIf({DEDUPE_KEY}, ({RID} != '' OR {EVID} != ''){cond}))"


def facets_sql(window='24 HOUR', access='', ns='', usr='', oc='', rest=''):
    """What the chips ask: ONE scan, three counts at once, each one narrowed by the filters set on the OTHER two chips and by the kind and name filters
    (`ns`, `usr`, `oc` and `rest` are the SQL fragments of those filters, each starting with ' AND '). A value no record has is not asked for (HAVING)."""
    n = ("multiIf(grouping(gns) = 0, " + n_if(usr + oc + rest) + ", grouping(gusr) = 0, " + n_if(ns + oc + rest) + ", " + n_if(ns + usr + rest) + ")")
    return (f"WITH LogAttributes['k8s.namespace.name'] AS gns, {ACTOR} AS gusr, {OUTCOME} AS goc SELECT "
            "multiIf(grouping(gns) = 0, 'ns', grouping(gusr) = 0, 'user', 'outcome') AS dim, multiIf(grouping(gns) = 0, gns, grouping(gusr) = 0, gusr, goc) AS val, "
            f"{n} AS n FROM krateo_audit WHERE {POP.replace('{window}', window)} AND Timestamp > now() - INTERVAL {window} AND NOT {DRY}{access}"
            " GROUP BY GROUPING SETS ((gns), (gusr), (goc)) HAVING n > 0 ORDER BY dim, n DESC, val LIMIT 12 BY dim" + SQL_SETTINGS + " FORMAT JSON")


SEARCHED = [ACTOR, "LogAttributes['krateo.audit.grant.scope_name']",
            "CASE WHEN ScopeName = 'github.com/krateo-platformops/authn/audit' AND LogAttributes['krateo.action'] LIKE 'authn.login.%' THEN 'Sign-in' "
            "WHEN ScopeName = 'github.com/krateo-platformops/authn/audit' AND LogAttributes['krateo.action'] = 'authn.stepup.oidc' THEN 'Step-up' "
            "WHEN ScopeName IN ('github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/access-review/audit', 'github.com/krateo-platformops/authn/audit', 'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/idp', 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit') AND LogAttributes['krateo.action'] != '' "
            "THEN LogAttributes['krateo.action'] WHEN LogAttributes['krateo.action'] = 'export' THEN 'Export' "
            "WHEN LogAttributes['krateo.audit.verb'] != '' THEN multiIf(LogAttributes['krateo.audit.verb'] IN ('create', 'post'), 'Create', LogAttributes['krateo.audit.verb'] IN ('update', 'put', 'patch'), 'Update', LogAttributes['krateo.audit.verb'] = 'delete', 'Delete', LogAttributes['krateo.audit.verb'] = 'get', 'Read', LogAttributes['krateo.audit.verb'] = 'list', 'List', LogAttributes['krateo.audit.verb'] = 'watch', 'Watch', LogAttributes['krateo.audit.verb'] = 'deletecollection', 'Delete several', LogAttributes['krateo.audit.verb'] = 'head', 'Read headers', LogAttributes['krateo.audit.verb'] = 'options', 'Options', concat(upper(substring(LogAttributes['krateo.audit.verb'], 1, 1)), substring(LogAttributes['krateo.audit.verb'], 2))) WHEN LogAttributes['http.request.method'] = 'POST' "
            "THEN 'Create' WHEN LogAttributes['http.request.method'] IN ('PATCH', 'PUT') THEN 'Update' "
            "WHEN LogAttributes['http.request.method'] = 'DELETE' THEN 'Delete' ELSE '' END",
            "LogAttributes['krateo.audit.affected_user.name']", "LogAttributes['krateo.audit.affected_user.uid']",
            "LogAttributes['krateo.action']", "LogAttributes['http.request.method']", OBJ_RESOURCE,
            OBJ_KIND, OBJ_GROUP, OBJ_NAME,
            "LogAttributes['k8s.namespace.name']", OUTCOME, "LogAttributes['server.address']"]
SEARCH = ' AND (' + ' OR '.join(f'positionCaseInsensitiveUTF8({f}, {{q:String}}) > 0' for f in SEARCHED) + ')'
ID_KEY = re.search(r"uniqExactIf\((if\(.*, ''\)\)), ", N).group(1)
TREND_SQL = ("SELECT toUnixTimestamp(toStartOfInterval(first_at, INTERVAL {bucket}, 'UTC')) AS b, outcome, sum(if(change_key = '', copies, 1)) AS n, max(toUnixTimestamp(now())) AS now_s "
             "FROM (SELECT " + ID_KEY + " AS change_key, min(Timestamp) AS first_at, argMin(" + OUTCOME + ", Timestamp) AS outcome, count() AS copies FROM krateo_audit WHERE " + POP +
             " AND Timestamp > now() - INTERVAL {window} AND NOT " + DRY + "{access}{cond} GROUP BY change_key, if(change_key != '', 0, toUnixTimestamp(toStartOfInterval(Timestamp, INTERVAL {bucket}, 'UTC'))), "
             "if(change_key != '', '', " + OUTCOME + ")) GROUP BY b, outcome ORDER BY b" + SQL_SETTINGS + " FORMAT JSON")


def breakdown_sql(window='24 HOUR', access='', cond=''):
    return facets_text(window, access + cond)


def acc(*names, since=None):
    """The access predicate for a caller allowed in `names`: the names, the earliest start, and the start of each, in step.
    `since` maps a name to its own second."""
    secs = [(since or {}).get(n, NS_SINCE) for n in names]
    q = ', '.join("'" + n + "'" for n in names)
    qt = ','.join("'" + n + "'" for n in names)
    st = ','.join(str(x) for x in secs)
    return (f" AND ScopeName != '{BREAKGLASS}' AND LogAttributes['k8s.namespace.name'] IN ({q}) AND Timestamp >= toDateTime64({min(secs)}, 9)"
            f" AND arrayExists((n, s) -> LogAttributes['k8s.namespace.name'] = n AND Timestamp >= toDateTime64(s, 9), [{qt}], [{st}])")


# ---------------------------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------------------------

def check_namespace_since(c):
    """The start of each namespace's records. For a caller who may not read every namespace, each namespace
    they may read carries its own start (the administrators' date for it if one is set in `auditNamespaceSince`, else the namespace's
    creation time minus 5 seconds); a namespace with no readable start is left out; a caller who reads every namespace has no bound."""
    p = []
    created = '2026-12-22T10:00:00Z'        # 1797933600
    later = '2026-12-22T11:00:00Z'          # an hour after
    base = 1797933595
    T_MS = 1797933600 * 1000            # the creation time

    def items(pairs):
        return {'items': [{'metadata': dict({'name': n}, **({'creationTimestamp': t} if t is not None else {}))} for n, t in pairs]}

    def row(off_ms, ns, name):
        r = rec(0, ns, 'j.doe', 'POST', 'githubrepos', name, 'success', 201, group='github.krateo.io')
        r['Timestamp'] = T_MS + off_ms
        return r

    def run(chart, caller, pairs, extras=None, rows=()):
        responses, ch = served(FakeClickHouse(rows=list(rows)))
        responses['namespaces'] = items(pairs)
        reqs, _, out = resolve(chart.get('RESTAction', 'audit-records'), extras or {}, responses, caller)
        shown = [[d['name'] for d in ch(path)['data']] for stage, path in reqs if stage == 'rows']
        return [sql_of(path) for stage, path in reqs if stage == 'rows'], shown, out

    def acc_with(names, secs):
        return acc(*names, since=dict(zip(names, secs)))

    # The four positions in time against one creation time (1 day before, 6 s before, 4 s before, the same second as it, after it).
    rows = [row(-86400000, 'team-a', 'day-before'), row(-6000, 'team-a', 'six-before'), row(-5000, 'team-a', 'at-bound'),
            row(-4000, 'team-a', 'four-before'), row(5000, 'team-a', 'same-second'), row(3600000, 'team-a', 'hour-after')]
    sqls, shown, _ = run(c, TEAM_A, [('team-a', created)], rows=rows)
    expect(p, 'one namespace: the start is its creation time minus 5 seconds, in the SQL', [acc_with(['team-a'], [base]) in q for q in sqls], [True])
    expect(p, 'one namespace: records from 5 s before its creation on, none before (a day before, 6 s before are hidden)',
           sorted(shown[0]), sorted(['at-bound', 'four-before', 'same-second', 'hour-after']))
    # Two namespaces, each by its own time, in step with the names.
    both = [row(-6000, 'team-a', 'a-early'), row(-4000, 'team-a', 'a-ok'), row(3600000 - 6000, 'team-b', 'b-early'), row(3600000 - 4000, 'team-b', 'b-ok')]
    sqls, shown, _ = run(c, TEAM_AB, [('team-a', created), ('team-b', later)], rows=both)
    expect(p, 'two namespaces: each name has its own start, the earliest bounds the whole',
           [acc_with(['team-a', 'team-b'], [base, base + 3600]) in q for q in sqls], [True])
    expect(p, 'two namespaces: each is cut at its own start', sorted(shown[0]), ['a-ok', 'b-ok'])
    # A namespace with no readable creation time and no date is left out, whatever else the caller may read.
    for label, missing in (('no creation time', None), ('an empty one', ''), ('one that is not a time', 'last week')):
        sqls, shown, _ = run(c, TEAM_AB, [('team-a', created), ('team-b', missing)], rows=both)
        expect(p, f'{label}: that namespace is left out, the other is read', [acc_with(['team-a'], [base]) in q for q in sqls], [True])
        expect(p, f'{label}: none of its records', [n for n in shown[0] if n.startswith('b-')], [])
        sqls, shown, out = run(c, TEAM_A, [('team-a', missing)], rows=both)
        expect(p, f'{label}, the only namespace: no query at all, nothing shown', (sqls, out['scope']), ([], 'none'))
    # A caller who may read every namespace has no bound (and sees a namespace outside the list).
    sqls, shown, out = run(c, ADMIN, [('team-a', created)], rows=both + [row(-86400000, 'team-z', 'unlisted-ns')])
    expect(p, 'every namespace: no namespace predicate, no start', [("k8s.namespace.name'] IN" in q, 'toDateTime64' in q) for q in sqls], [(False, False)])
    expect(p, 'every namespace: nothing is cut', 'unlisted-ns' in shown[0] and 'a-early' in shown[0], True)
    # The namespace the caller chooses is held to the same start.
    sqls, shown, _ = run(c, TEAM_A, [('team-a', created)], {'auditNamespace': 'team-a'}, rows=rows)
    expect(p, 'a chosen namespace: the same start applies, and the choice narrows beside it',
           [(acc_with(['team-a'], [base]) in q, "k8s.namespace.name'] = 'team-a'" in q) for q in sqls], [(True, True)])
    expect(p, 'a chosen namespace: the same records', sorted(shown[0]), sorted(['at-bound', 'four-before', 'same-second', 'hour-after']))
    # A date set by the administrators is read as written (no 5 seconds taken off), and wins over the creation time, earlier or later.
    configured = render(values={'auditNamespaceSince': {'team-a': '2026-12-20T10:00:00Z'}})
    sqls, shown, _ = run(configured, TEAM_A, [('team-a', created)], rows=rows)
    expect(p, 'a configured date: used as written, in place of the creation time', [acc_with(['team-a'], [1797760800]) in q for q in sqls], [True])
    expect(p, 'a configured date: records from that date on (it is two days before the creation, so the day before shows)', 'day-before' in shown[0], True)
    configured = render(values={'auditNamespaceSince': {'team-a': '2026-12-22T12:00:00Z'}})
    sqls, shown, _ = run(configured, TEAM_A, [('team-a', created)], rows=rows)
    expect(p, 'a configured date later than the creation: that one holds', [acc_with(['team-a'], [1797940800]) in q for q in sqls], [True])
    other = run(render(values={'auditNamespaceSince': {'team-z': '2026-12-01T00:00:00Z'}}), TEAM_A, [('team-a', created)], rows=rows)[0]
    expect(p, 'a configured date for a namespace the caller may not read changes nothing', other, run(c, TEAM_A, [('team-a', created)], rows=rows)[0])
    # A date that is not `YYYY-MM-DDThh:mm:ssZ` is refused when the chart is installed; where that check is skipped, the namespace is left out.
    for bad in ('yesterday', '2026-12-20', '2026-12-20T10:00:00+01:00', '2026-12-20 10:00:00', "2026-12-20T10:00:00Z' OR '1'='1"):
        try:
            render(values={'auditNamespaceSince': {'team-a': bad}})
            p.append(f'a configured date {bad!r}: the chart installed')
        except SystemExit:
            pass
        loose = render(values={'auditNamespaceSince': {'team-a': bad}}, extra=('--skip-schema-validation',))
        sqls, shown, _ = run(loose, TEAM_A, [('team-a', created)], rows=rows)
        expect(p, f'a configured date {bad!r} (schema check skipped): the namespace is left out, never read from the start', (sqls, shown), ([], []))
    try:
        render(values={'auditNamespaceSince': {"x' OR '1'='1": '2026-12-20T10:00:00Z'}})
        p.append('a namespace name with a quote: the chart installed')
    except SystemExit:
        pass
    return p


def check_negative_test(c):
    """THE ACCEPTANCE TEST. Rows from team-a, team-b and krateo-system (and more) are in the trail;
    each caller's table holds exactly the namespaces whose audit trail its own RBAC grants it."""
    p = []
    _, out, _ = records(c, {}, TEAM_A)
    member = col(table(c, out, {}, 'audit-records (team-a member)'), 'namespace')
    expect(p, 'team-a member: namespaces in the table', sorted(set(member)), ['team-a'])
    expect(p, 'team-a member: team-b rows', member.count('team-b'), 0)
    expect(p, 'team-a member: krateo-system rows', member.count('krateo-system'), 0)
    if not member:
        p.append('team-a member: no rows at all — a pass on an empty table measures nothing')
    expect(p, 'team-a member: scope', out['scope'], 'namespaces')
    _, out, _ = records(c, {}, ADMIN)
    admin = col(table(c, out, {}, 'audit-records (admin)'), 'namespace')
    for ns in ('team-a', 'team-b', 'krateo-system'):
        if ns not in admin:
            p.append(f'admin: no {ns} row')
    expect(p, 'admin: a cluster-scoped record and one of a deleted namespace are theirs too',
           ('—' in admin, 'old-team' in admin), (True, True))
    expect(p, 'admin: scope', out['scope'], 'all')
    reqs, out, ch = records(c, {}, NOBODY)
    expect(p, 'no namespace: ClickHouse requests', reqs, [])
    expect(p, 'no namespace: rows', table(c, out, {}, 'audit-records (no namespace)'), [])
    expect(p, 'no namespace: the note says why', out['note'],
           NO_GRANT_NOTE)
    # Choosing another namespace in the URL narrows further; it never widens.
    _, out, _ = records(c, {'auditNamespace': 'team-b'}, TEAM_A)
    expect(p, 'team-a member asking for team-b: rows', out['rows'], [])
    _, out, _ = records(c, {'auditNamespace': 'team-a'}, TEAM_A)
    expect(p, 'team-a member asking for team-a', sorted({r['namespace'] for r in out['rows']}), ['team-a'])
    # The chips can say nothing about namespaces the member cannot read.
    _, fac = facets(c, {}, TEAM_A)
    expect(p, 'team-a member: namespace chips counted', [x['name'] for x in fac['facets']['namespaces']], ['team-a'])
    if 'ci-bot' in [x['name'] for x in fac['facets']['users']]:
        p.append('team-a member: the user chips name a team-b user')
    _, fac = facets(c, {}, NOBODY)
    expect(p, 'no namespace: facets', (fac['scope'], fac['facets']['namespaces']), ('none', []))
    return p


def check_access_predicate_is_the_callers_own(c):
    p = []
    reqs, _, _ = records(c, {}, TEAM_A)
    expect(p, 'team-a member: rows SQL', sql_of(reqs[0][1]),
           ROWS_SQL.format(window='24 HOUR', access=acc('team-a'), cond=''))
    expect(p, 'team-a member: summary SQL', sql_of(reqs[1][1]),
           SUMMARY_SQL.format(window='24 HOUR', access=acc('team-a'), cond=''))
    reqs, _, _ = records(c, {}, TEAM_AB)
    expect(p, 'two namespaces: one IN list', sql_of(reqs[0][1]),
           ROWS_SQL.format(window='24 HOUR', access=acc('team-a', 'team-b'), cond=''))
    reqs, _, _ = records(c, {}, ADMIN)
    expect(p, 'admin: no namespace predicate', sql_of(reqs[0][1]), ROWS_SQL.format(window='24 HOUR', access='', cond=''))
    reqs, _ = facets(c, {}, TEAM_A)
    expect(p, 'team-a member: facets SQL', [sql_of(r[1]) for r in reqs], [facets_sql(access=acc('team-a'))])
    # Every access stage fails closed: a failing namespaces stage leaves a member with nothing to
    # read and no request made.
    for broken in ('namespaces',):
        responses, _ = served()
        responses[broken] = lambda path: None
        r, _, out = resolve(c.get('RESTAction', 'audit-records'), {}, responses, TEAM_A)
        expect(p, f'{broken} failing: ClickHouse requests', [x for x in r if x[0] in ('rows', 'summary')], [])
        expect(p, f'{broken} failing: scope', out['scope'], 'none')
    responses, _ = served()
    responses['allNamespaces'] = lambda path: None
    r, _, out = resolve(c.get('RESTAction', 'audit-records'), {}, responses, ADMIN)
    expect(p, 'allNamespaces failing for an admin: narrowed to the namespaces it holds the grant in, not widened',
           sql_of([x for x in r if x[0] == 'rows'][0][1]),
           ROWS_SQL.format(window='24 HOUR', access=acc('demo-system', 'krateo-audit', 'krateo-observability',
                                                        'krateo-service-desk', 'krateo-system', 'team-a', 'team-b'), cond=''))
    # A request cannot stand in for a stage: snowplow refuses extras that name one (#1116).
    for key in ('namespaces', 'allNamespaces', 'tracePage', 'rows', 'summary'):
        try:
            records(c, {key: True}, TEAM_A)
            p.append(f'extras {key}: resolved')
        except PermissionError:
            pass
    # A namespace name is checked again before it goes into SQL.
    responses, _ = served()
    responses['namespaces'] = {'items': [{'metadata': {'name': "team-a') OR ('1'='1", 'creationTimestamp': NS_CREATED}}, {'metadata': {'name': 'team-a', 'creationTimestamp': NS_CREATED}}]}
    r, _, _ = resolve(c.get('RESTAction', 'audit-records'), {}, responses, Caller('x', [('*', '*', '*', "team-a') OR ('1'='1"),
                                                                                       ('*', '*', '*', 'team-a')]))
    r = [x for x in r if x[0] == 'rows']
    expect(p, 'a namespace name that is not one is dropped before SQL', sql_of(r[0][1]) if r else None,
           ROWS_SQL.format(window='24 HOUR', access=acc('team-a'), cond=''))
    return p


def check_scope_is_the_explicit_audit_grant(c):
    """The rule (installer#415, 2026-11-09): a namespace is in the caller's list iff the caller
    may `list` auditrecords.audit.krateo.io there, and "all" iff it may do so cluster-wide. Nothing
    else counts — not compositions, not broad reads."""
    p = []
    reqs, out, _ = records(c, {}, COMPOSITIONS_ONLY)
    expect(p, 'compositions but no audit grant in team-a: ClickHouse requests', reqs, [])
    expect(p, 'compositions but no audit grant in team-a: rows', out['rows'], [])
    expect(p, 'compositions but no audit grant in team-a: the note', out['note'], NO_GRANT_NOTE)
    freqs, fac = facets(c, {}, COMPOSITIONS_ONLY)
    expect(p, 'compositions but no audit grant: facets', (freqs, fac['scope']), ([], 'none'))
    pill = tbi.resolved_widget(c, 'Tag', 'audit-scope-pill', out, {}, 'scope pill (compositions, no grant)')['spec']['widgetData']
    expect(p, 'what the scope pill says to someone with no grant', (pill['label'], pill['labelKey'], pill['color']),
           ('Your scope', 'app.audit.scope.none', 'warning'))
    bar = lambda o, label: [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Flex', 'audit-scope-bar', o, {}, label)['spec']['widgetData']['items']]
    expect(p, 'no grant: the bar is the pill and the flex that offers the way to ask, whatever the menu says (the bar reads the audit trail and not the menu)',
           bar(out, 'scope bar (no grant)'), ['audit-scope-pill', 'audit-scope-ask-access'])
    expect(p, 'no grant, Raise a request not in the menu: nothing drawn, no button to nowhere',
           drawn(c, 'audit-scope-ask-access', raise_page(c, NOBODY), 'ask for access (no grant, no menu)'), [])
    out_sd = raise_page(c, NOBODY_SD)
    req = tbi.resolved_widget(c, 'Button', 'audit-scope-request', {}, {}, 'request access (no grant)')['spec']['widgetData']
    expect(p, 'no grant, Raise a request in the menu: Request access (not "another": there is none yet), to the service desk form',
           (drawn(c, 'audit-scope-ask-access', out_sd, 'ask for access (no grant, menu)'), req['label'], req['labelKey'], req['actions']['navigate'][0]['path']),
           (['audit-scope-request'], 'Request access', 'app.audit.scope.request', '/service-desk/new'))
    expect(p, 'no grant: asking for access, so no topic is chosen for it', req['actions']['navigate'][0]['path'], '/service-desk/new')
    expect(p, 'no grant: the records card says why once (the empty line), then the way to ask for access, which the flex itself draws or leaves out',
           [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Card', 'audit-list-card', out, {}, 'records card (no grant)')['spec']['widgetData']['items']],
           ['audit-outcome-chips', 'audit-signins-chip', 'audit-empty', 'audit-scope-ask-access', 'audit-completeness'])
    expect(p, 'no grant: the empty line is the note', tbi.widget(c, 'Paragraph', 'audit-empty', 'text', out, {}), NO_GRANT_NOTE)
    lister = Caller('composition-lister', [('list', 'core.krateo.io', 'compositiondefinitions', ''),
                                           ('list', 'composition.krateo.io', '*', '')])
    reqs, out, _ = records(c, {}, lister)
    expect(p, 'every composition kind cluster-wide, no audit grant', (out['scope'], reqs), ('none', []))
    auditor = Caller('auditor', [('list', 'audit.krateo.io', 'auditrecords', '')])
    reqs, out, _ = records(c, {}, auditor)
    expect(p, 'auditrecords cluster-wide: "all", no namespace predicate', (out['scope'], sql_of(reqs[0][1]) if reqs else None),
           ('all', ROWS_SQL.format(window='24 HOUR', access='', cond='')))
    ns_auditor = Caller('ns-auditor', [('list', 'audit.krateo.io', 'auditrecords', 'team-b')])
    reqs, out, _ = records(c, {}, ns_auditor)
    expect(p, 'auditrecords in team-b only: team-b, not "all"', (out['scope'], sql_of(reqs[0][1]) if reqs else None),
           ('namespaces', ROWS_SQL.format(window='24 HOUR', access=acc('team-b'), cond='')))
    other_verb = Caller('getter', [('get', 'audit.krateo.io', 'auditrecords', 'team-a'),
                                   ('list', 'audit.krateo.io', 'otherrecords', 'team-a')])
    reqs, out, _ = records(c, {}, other_verb)
    expect(p, 'get (not list) on auditrecords, or list on another kind: nothing', (out['scope'], reqs), ('none', []))
    # The admin needs no composition and no namespaced grant: cluster-admin covers the cluster-scope check.
    responses, _ = served()
    reqs, _, out = resolve(c.get('RESTAction', 'audit-records'), {}, responses, ADMIN)
    expect(p, 'admin: every record', len(out['rows']), 11)
    return p


def group_rules(docs, group):
    """Every rule bound to `group` in a rendered chart, as Caller rules (verb, apiGroup, resource,
    namespace) with namespace '' for a ClusterRoleBinding — the same shape snowplow's RBAC model
    evaluates. A RoleBinding may reference a ClusterRole; it still applies only in its namespace."""
    roles = {(d['kind'], (d['metadata'].get('namespace') or ''), d['metadata']['name']): d
             for d in docs if d.get('kind') in ('Role', 'ClusterRole')}
    out = []
    for b in docs:
        if b.get('kind') not in ('RoleBinding', 'ClusterRoleBinding'):
            continue
        if not any(s.get('kind') == 'Group' and s.get('name') == group for s in b.get('subjects') or []):
            continue
        ns = (b['metadata'].get('namespace') or '') if b['kind'] == 'RoleBinding' else ''
        ref = b['roleRef']
        role = roles.get((ref['kind'], ns if ref['kind'] == 'Role' else '', ref['name']))
        if role is None:
            raise LookupError(f'{b["kind"]} {b["metadata"]["name"]} references {ref["kind"]} {ref["name"]}, which the chart does not render')
        for rule in role.get('rules') or []:
            for v in rule.get('verbs') or []:
                for g in rule.get('apiGroups') or []:
                    for r in rule.get('resources') or []:
                        out.append((v, g, r, ns))
    return out


def check_portal_grants_devs_the_demo_audit_trail(c):
    """The portal chart's demo persona (group `devs`, rbac.cyberjoker-rbac.yaml) may `list`
    auditrecords.audit.krateo.io in demo-system and nowhere else, so /audit shows a dev demo-system's
    records and only those. Read off the RENDERED RoleBindings and the Roles they reference, any rule
    that could reach auditrecords counted (a '*' verb, group or resource included), then run through
    the page's own access stages as that persona."""
    p = []
    on = render(values={'enableCyberjokerUser': True}, chart=PORTAL_CHART, release='portal')
    rules = group_rules(on.docs, 'devs')
    reach = sorted(r for r in rules if r[1] in ('*', 'audit.krateo.io') and r[2] in ('*', 'auditrecords'))
    expect(p, 'what devs may do on auditrecords: list, in demo-system only',
           reach, [('list', 'audit.krateo.io', 'auditrecords', 'demo-system')])
    expect(p, 'devs bound cluster-wide by the portal chart', sorted(r for r in rules if r[3] == ''), [])
    role = on.get('Role', 'devs-list-auditrecords-in-demo-namespace')
    expect(p, 'the Role, exactly', (role['metadata']['namespace'], role['rules']),
           ('demo-system', [{'apiGroups': ['audit.krateo.io'], 'resources': ['auditrecords'], 'verbs': ['list']}]))
    rb = on.get('RoleBinding', 'devs-list-auditrecords-in-demo-namespace')
    expect(p, 'the RoleBinding, exactly', (rb['metadata']['namespace'], rb['roleRef'], rb['subjects']),
           ('demo-system', {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': 'devs-list-auditrecords-in-demo-namespace'},
            [{'kind': 'Group', 'name': 'devs', 'apiGroup': 'rbac.authorization.k8s.io'}]))
    dev = Caller('cyberjoker', rules)
    reqs, out, _ = records(c, {}, dev)
    expect(p, 'a dev on /audit: demo-system\'s records, by the namespace predicate',
           (out['scope'], [sql_of(r[1]) for r in reqs if r[0] == 'rows']),
           ('namespaces', [ROWS_SQL.format(window='24 HOUR', access=acc('demo-system'), cond='')]))
    # Driven by the same switches as the other demo-system grants: off with either of them.
    for label, values in (('enableCyberjokerUser off (the chart default)', {}),
                          ('enableDemoSystemNamespace off', {'enableCyberjokerUser': True, 'enableDemoSystemNamespace': False})):
        off = render(values=values, chart=PORTAL_CHART, release='portal')
        expect(p, f'{label}: devs on auditrecords', sorted(r for r in group_rules(off.docs, 'devs')
                                                           if r[1] in ('*', 'audit.krateo.io') and r[2] in ('*', 'auditrecords')), [])
    return p


def check_population_and_previews(c):
    p = []
    _, out, ch = records(c, {}, ADMIN)
    names = [r['name'] for r in out['rows']]
    for gone, why in [('c8-probe', 'krateo-example/c8'), ('preview-repo', 'a call.dryRun preview'),
                      ('preview-tag', 'a krateo.audit.dry_run preview'), ('ancient', 'a 40-day-old record'),
                      ('last-week', 'a 9-day-old record in the 24h window')]:
        if gone in names:
            p.append(f'{why} is in the table')
    if any(r['user'] == '' and r['namespace'] == 'team-a' and r['method'] == 'POST' and r['action'] == '' for r in out['rows']):
        p.append('the gateway access log (ScopeName request) is in the table')
    expect(p, 'rows: the two audit scopes', len(out['rows']), 11)
    expect(p, 'previews counted', out['counts']['previews'], 2)
    if '2 previews (dry runs) are not shown.' not in out['noteDetail']:
        p.append(f'the note detail does not count the previews: {out["noteDetail"]!r}')
    _, out7, _ = records(c, {'range': '7d'}, ADMIN)
    _, out30, _ = records(c, {'range': '30d'}, ADMIN)
    expect(p, '7d does not reach 9 days', 'last-week' in [r['name'] for r in out7['rows']], False)
    expect(p, '30d reaches 9 days, not 40', ('last-week' in [r['name'] for r in out30['rows']],
                                             'ancient' in [r['name'] for r in out30['rows']]), (True, False))
    return p


# identity-lifecycle's offboarding records, as its source writes them (internal/controllers/userlifecycle/audit.go,
# audit library schema v1): the actor is the controller's ServiceAccount (user.name), the person offboarded is
# krateo.audit.affected_user.name, and an identity-provider write has the provider's host in server.address,
# its HTTP method, and NO namespace and NO k8s.resource.* (deactivate.user is a PUT, session.logout a POST).
# revoke.binding is a delete sent to the apiserver: the object's namespace, resource and name.
CTRL = 'system:serviceaccount:krateo-system:identity-lifecycle'


def ident(ago_ms, action, method, outcome, ns='', resource='', name='', group='', extra=None):
    return rec(ago_ms, ns, CTRL, method, resource, name, outcome, 204 if outcome == 'success' else 500, group=group,
               action=action, scope=IDENT, extra={'krateo.audit.affected_user.name': 'leaver', **(extra or {})})


IDENT_ROWS = [
    ident(30 * 60 * 1000, 'deactivate.user', 'PUT', 'success', extra={'server.address': 'keycloak.example.com'}),
    ident(29 * 60 * 1000, 'session.logout', 'POST', 'success', extra={'server.address': 'keycloak.example.com'}),
    ident(28 * 60 * 1000, 'revoke.binding', 'DELETE', 'success', ns='team-a', resource='rolebindings',
          name='leaver-edit', group='rbac.authorization.k8s.io'),
]


def check_identity_lifecycle_scope(c):
    """The offboarding trail (identity-lifecycle) is in the population; its cluster-scoped rows reach only a
    caller who may read every namespace; a missing namespace there is expected, not unread; and the rows read as
    what they are (the krateo.action as written, the person acted on, the identity provider's host)."""
    p = []
    ch = FakeClickHouse(rows=AUDIT + IDENT_ROWS)
    _, out, _ = records(c, {}, ADMIN, ch)
    got = {r['action']: r for r in out['rows'] if r['scope'] == IDENT}
    expect(p, 'admin sees the three offboarding actions', sorted(got), ['deactivate.user', 'revoke.binding', 'session.logout'])
    expect(p, 'the cluster-scoped identity events carry no namespace', (got['deactivate.user']['namespace'], got['session.logout']['namespace']), ('', ''))
    # Not unread: the two namespace-less identity rows are conforming; the one namespace-less snowplow row
    # (clusterroles) and the nameless one still are.
    expect(p, 'identity rows conform without a namespace', [got[a]['conforming'] for a in sorted(got)], [True, True, True])
    base = records(c, {}, ADMIN)[1]['counts']['unread']
    expect(p, 'identity rows add nothing to the unread count', out['counts']['unread'], base)
    expect(p, 'the shown count grows by exactly the three rows', out['counts']['shown'], records(c, {}, ADMIN)[1]['counts']['shown'] + 3)
    rows = table(c, out, {}, 'audit-records (identity)')
    by = {RAWACT.get(cells(r)['action']['stringValue'], cells(r)['action']['stringValue']): cells(r) for r in rows if RAWACT.get(cells(r)['action']['stringValue'], cells(r)['action']['stringValue']) in got}
    expect(p, 'Action is the krateo.action, never "Update"/"Create" from the IdP method',
           sorted(by), ['deactivate.user', 'revoke.binding', 'session.logout'])
    expect(p, 'the actor is the controller, the target the person offboarded and the host',
           (by['deactivate.user']['user']['stringValue'], by['deactivate.user']['name']['stringValue'],
            by['deactivate.user']['resource']['stringValue'], by['deactivate.user']['namespace']['stringValue']),
           (CTRL, 'leaver', 'on keycloak.example.com', '—'))
    expect(p, 'session.logout names the person and the host', (by['session.logout']['name']['stringValue'], by['session.logout']['resource']['stringValue']),
           ('leaver', 'on keycloak.example.com'))
    expect(p, 'revoke.binding names the person and the binding it removed, in its namespace',
           (by['revoke.binding']['name']['stringValue'], by['revoke.binding']['resource']['stringValue'], by['revoke.binding']['namespace']['stringValue']),
           ('leaver · leaver-edit', 'rolebindings · rbac.authorization.k8s.io', 'team-a'))
    # ONE Object column (frame 7): the name, the resource muted beneath it. The resource and name cells stay as data the drawer reads.
    cols = [x['valueKey'] for x in tbi.resolved_widget(c, 'Table', 'audit-records', out, {}, 'audit-records (columns)')['spec']['widgetData']['columns']]
    expect(p, 'the table draws one Object column; Resource and Name are export-only columns', ('object' in cols, 'resource' in cols, 'name' in cols), (True, True, True))
    obj = lambda a: by[a]['object']
    expect(p, 'the Object cell: the name, with the resource under it', (obj('revoke.binding')['stringValue'], obj('revoke.binding')['secondaryText']),
           ('leaver · leaver-edit', 'rolebindings · rbac.authorization.k8s.io'))
    expect(p, 'the drawer still gets the resource and the name', (by['revoke.binding']['resource']['stringValue'], by['revoke.binding']['name']['stringValue']),
           ('rolebindings · rbac.authorization.k8s.io', 'leaver · leaver-edit'))
    # A caller who is not cluster-wide never sees the cluster-scoped events (their namespace-less rows fall
    # outside `namespace IN (...)`), and sees a namespaced one only in a namespace they may read.
    for who, ns_rows in ((TEAM_A, ['revoke.binding']), (TEAM_AB, ['revoke.binding'])):
        _, o, _ = records(c, {}, who, FakeClickHouse(rows=AUDIT + IDENT_ROWS))
        expect(p, f'{who.name}: identity rows seen', sorted(r['action'] for r in o['rows'] if r['scope'] == IDENT), ns_rows)
    team_b_only = Caller('b.only', [('list', 'audit.krateo.io', 'auditrecords', 'team-b')])
    _, o, _ = records(c, {}, team_b_only, FakeClickHouse(rows=AUDIT + IDENT_ROWS))
    expect(p, 'a reader of another namespace sees no identity row', [r for r in o['rows'] if r['scope'] == IDENT], [])
    # The search finds what is on screen: the displayed action (the krateo.action) and the person acted on, and
    # not the IdP method's "Update"/"Create" that the row does not show.
    sch = FakeClickHouse(rows=AUDIT + IDENT_ROWS)
    for q, want in (('deactivate.user', ['deactivate.user']), ('DEACTIVATE', ['deactivate.user']), ('session.logout', ['session.logout']),
                    ('leaver', ['deactivate.user', 'revoke.binding', 'session.logout']), ('keycloak.example', ['deactivate.user', 'session.logout']),
                    ('revoke.binding', ['revoke.binding'])):
        _, o, _ = records_all(c, {'q': q}, ADMIN, sch)
        expect(p, f'?q={q}: identity rows by what they show',
               sorted(r['action'] for r in o['rows'] if r['scope'] == IDENT), want)
    # "Update" is the method of a deactivate.user write, which the row does not display: it does not match it.
    _, o, _ = records_all(c, {'q': 'update'}, ADMIN, sch)
    expect(p, '?q=update does not find an identity row (its Action reads deactivate.user)',
           [r for r in o['rows'] if r['scope'] == IDENT], [])
    # The kept subquery admits the same scopes, so an identity record's own trace can be linked.
    # the population, the kept subquery and the two pairing lookups (audit.scopes.paired) name the identity scope
    _q = sql_of(records(c, {}, ADMIN, ch)[0][0][1])
    # the property, not a count of its text: EVERY scope list that selects the population (the `ScopeName IN (...)` lists that hold the snowplow scope: the
    # population of each read the request makes, and the kept subquery) names the scope, and the pairing lookups name the group service's
    def pop_lists(q): return [m for m in re.findall(r"ScopeName IN \(([^)]*)\)", q) if "github.com/krateo-platformops/snowplow/audit" in m]
    def missing(q, scope): return [i for i, m in enumerate(pop_lists(q)) if "'" + scope + "'" not in m]
    expect(p, 'the request has population lists (the count of rows, the page, its time boundary, each with its kept subquery)', len(pop_lists(_q)) >= 4, True)
    expect(p, 'the controllers\' scope is in every population list and every kept subquery', missing(_q, IDENT), [])
    expect(p, 'the group service\'s scope is in every population list and every kept subquery', missing(_q, ACTION), [])
    expect(p, 'the group service\'s scope is also named by the not-paired test and the two pairing lookups', _q.count("'" + ACTION + "'") - len(pop_lists(_q)) >= 3, True)
    # CONTROL: the check sees a list that lost the scope
    _lost = _q.replace("'" + IDENT + "', ", "", 1) if ("'" + IDENT + "', ") in _q else _q.replace(", '" + IDENT + "'", "", 1)
    expect(p, 'CONTROL: a population list without the controllers\' scope is caught', missing(_lost, IDENT) != [], True)
    return p

# access-review's records, as its source writes them (internal/controllers/campaign/audit.go, audit library schema
# v1, writer class controller): the actor is the controller's ServiceAccount (user.name), the person losing access is
# krateo.audit.affected_user.name, and revoke.binding is a delete on a RoleBinding (its namespace) or a
# ClusterRoleBinding (NO k8s.namespace.name). A refused revocation (denied) has no HTTP method.
AR_CTRL = 'system:serviceaccount:krateo-system:access-review'


def access_review(ago_ms, action, method, outcome, ns='', resource='', name='', group='rbac.authorization.k8s.io'):
    return rec(ago_ms, ns, AR_CTRL, method, resource, name, outcome, 204 if outcome == 'success' else 0, group=group,
               action=action, scope=ACCESS_REVIEW, extra={'krateo.audit.affected_user.name': 'leaver'})


AR_ROWS = [
    access_review(30 * 60 * 1000, 'revoke.binding', 'DELETE', 'success', ns='team-a', resource='rolebindings', name='leaver-edit'),
    access_review(29 * 60 * 1000, 'revoke.binding', 'DELETE', 'success', resource='clusterrolebindings', name='leaver-admin'),
    access_review(28 * 60 * 1000, 'revoke.binding', '', 'denied', ns='team-a', resource='rolebindings', name='leaver-view'),
]


# authn's records (internal/auditlog, audit library v0.20.0 which writes `outcome` and `krateo.audit.outcome` both): a sign-in is
# `authn.login.<strategy>`, the step-up `authn.stepup.oidc`, a delegation `authn.delegate`. The object is the credential Secret in
# the platform's namespace; a refusal has no HTTP status, and one refused before any Secret is known names no namespace.
AUTHN = 'github.com/krateo-platformops/authn/audit'


def authn_rec(ago_ms, action, outcome, user='alice', ns='krateo-system', denial='', code=0, name=None):
    """As authn 0.79.0 writes it: the object is the credential Secret (`<user>-clientconfig`, `-stepup` for a step-up), the
    method PUT on a write, no status on a refusal, `outcome` and `krateo.audit.outcome` both."""
    name = name if name is not None else (f'{user}-clientconfig' + ('-stepup' if action == 'authn.stepup.oidc' else '') if ns else '')
    extra = {'krateo.audit.outcome': outcome, 'krateo.audit.object_ref.name': name, 'krateo.audit.object_ref.resource': 'secrets' if ns else '',
             'krateo.audit.object_ref.kind': 'Secret' if ns else '', 'krateo.request.uri': '/oidc/login?name=keycloak', 'session.id': 's-1'}
    if denial:
        extra['krateo.audit.denial_reason'] = denial
    extra = {k: v for k, v in extra.items() if v != ''}
    return rec(ago_ms, ns, user, 'PUT' if outcome in ('success', 'failure') else '', 'secrets' if ns else '', name, outcome, code,
               kind='Secret' if ns else '', action=action, scope=AUTHN, extra=extra)


# The people's records, and the services' and other records the page must keep out (planted controls).
AUTHN_ROWS = [
    authn_rec(30 * 60 * 1000, 'authn.login.oidc', 'success', code=200),
    authn_rec(29 * 60 * 1000, 'authn.login.basic', 'denied', user='kim', denial='group_not_allowed'),
    authn_rec(28 * 60 * 1000, 'authn.stepup.oidc', 'success', code=200),
    authn_rec(27 * 60 * 1000, 'authn.stepup.oidc', 'denied', denial='stale_authentication'),
    authn_rec(26 * 60 * 1000, 'authn.login.ldap', 'failure', user='lee', code=500),
    authn_rec(25 * 60 * 1000, 'authn.login.ldap', 'denied', user='', ns='', denial='name_missing'),
]
AUTHN_KEPT_OUT = [
    authn_rec(24 * 60 * 1000, 'authn.login.serviceaccount', 'success', user='system:serviceaccount:team-a:ci', code=200),
    authn_rec(23 * 60 * 1000, 'authn.delegate', 'success', code=200),
    authn_rec(22 * 60 * 1000, 'authn.delegate.credential', 'success', code=200),
    authn_rec(21 * 60 * 1000, 'authn.username.check', 'success', code=200),
    authn_rec(20 * 60 * 1000, 'token.exchange', 'success', code=200),
]


# authn's records as authn 0.95.0 writes them (read from its own tests, signin_test.go TestRefusedRecords and limiter.go): the person is
# absent on a refusal whose caller is unknown, the object is the endpoint's url.path, and a flood of refusals is one summary with
# krateo.audit.repeated.count and nothing else about the request. `label` rides in affected_user.name so each row can be found.
def authn_real(ago_min, action, reason, label, user='', path='/x', summary=0, outcome='denied', extra=None):
    e = {'krateo.audit.outcome': outcome, 'krateo.audit.verb': 'post', 'krateo.audit.affected_user.name': label, 'krateo.audit.preview': 'false'}
    if reason:
        e['krateo.audit.denial_reason'] = reason
    if summary:
        e['krateo.audit.repeated.count'] = str(summary)
    else:
        e['url.path'] = path
        e['http.request.method'] = 'POST'
    e.update(extra or {})
    return rec(ago_min * 60 * 1000, '', user, '' if summary else 'POST', '', '', outcome, 0, action=action, scope=AUTHN, extra=e)


AUTHN_COMPLETE = [
    # (1) the object only in url.path
    authn_real(40, 'authn.login.basic', 'bad_credentials', 'c-basic-bad'),
    authn_real(41, 'authn.login.ldap', 'unknown_account', 'c-ldap-unknown'),
    authn_real(42, 'authn.login.ldap', 'ambiguous_account', 'c-ldap-ambiguous'),
    authn_real(43, 'authn.login.oidc', 'code_rejected', 'c-oidc-code'),
    authn_real(44, 'authn.login.oauth', 'code_rejected', 'c-oauth-code'),
    authn_real(45, 'authn.stepup.oidc', 'id_token_rejected', 'c-stepup-id'),
    authn_real(46, 'authn.login.oidc', 'id_token_rejected', 'c-oidc-id'),
    authn_real(47, 'grant.exchange', 'subject_token_expired', 'c-grant-expired'),
    # the caller IS known (the right password of a disabled account): a person and an object
    authn_real(48, 'authn.login.basic', 'account_disabled', 'c-disabled', user='bob'),
    # (2) a summary of a flood: no person, no object, no path, nothing but the count
    authn_real(49, 'authn.login.basic', 'bad_credentials', 'c-summary-basic', summary=7),
    authn_real(50, 'authn.login.oidc', 'code_rejected', 'c-summary-oidc', summary=12),
    # the one marked refusal: a kind named, no name; marked exactly `actor_class,verb,method`, for each of the three reasons
    authn_real(51, 'authn.login.basic', 'no_mapping', 'c-map-none', user='kim', extra={'krateo.audit.incomplete': 'actor_class,verb,method'}),
    authn_real(52, 'authn.login.basic', 'ambiguous_mapping', 'c-map-ambiguous', user='kim', extra={'krateo.audit.incomplete': 'actor_class,verb,method'}),
    authn_real(53, 'authn.login.basic', 'not_a_service_account', 'c-map-notsa', user='kim', extra={'krateo.audit.incomplete': 'actor_class,verb,method'}),
]
AUTHN_GAPS = [
    # (3) a real gap, still counted: the one reason authn names as a gap, then every record a rule must not swallow
    authn_real(60, 'authn.login.ldap', 'name_missing', 'g-name-missing'),
    authn_real(61, 'authn.login.basic', 'account_disabled', 'g-disabled-no-person'),           # this one needs its person
    authn_real(62, 'authn.login.oidc', 'bad_credentials', 'g-wrong-reason-for-action'),         # bad_credentials is a basic/ldap reason
    authn_real(63, 'authn.login.basic', 'ambiguous_account', 'g-ambiguous-is-ldap-only'),
    authn_real(64, 'authn.login.oidc', 'code_rejected', 'g-no-path', path=''),                  # none of the three targets, no count
    authn_real(65, 'authn.login.oidc', 'code_rejected', 'g-summary-success', summary=3, outcome='success'),
    authn_real(66, 'authn.login.basic', 'account_disabled', 'g-names-its-gap', user='kim', extra={'krateo.audit.incomplete': 'actor'}),
    authn_real(67, 'authn.login.basic', 'account_disabled', 'g-gap-and-verb', user='kim', extra={'krateo.audit.incomplete': 'verb,target'}),
    authn_real(68, 'authn.login.basic', 'account_disabled', 'g-verb-alone', user='kim', extra={'krateo.audit.incomplete': 'verb'}),
    authn_real(69, 'authn.login.basic', 'no_mapping', 'g-map-plus-word', user='kim', extra={'krateo.audit.incomplete': 'actor_class,verb,method,actor'}),
    authn_real(72, 'authn.login.basic', '', 'g-failure-no-reason', user='kim', outcome='failure', extra={'krateo.audit.incomplete': 'actor_class,verb,method'}),
    authn_real(73, 'authn.login.basic', '', 'g-allowed', user='kim', outcome='success', extra={'krateo.audit.incomplete': 'actor_class,verb,method'}),
    authn_real(74, 'authn.login.basic', 'account_disabled', 'g-other-reason', user='kim', extra={'krateo.audit.incomplete': 'actor_class,verb,method'}),
    authn_real(78, 'authn.login.basic', 'no_mapping', 'g-shorter-text', user='kim', extra={'krateo.audit.incomplete': 'verb,method'}),
    authn_real(75, 'authn.login.basic', 'no_mapping', 'g-order-not-sorted', user='kim', extra={'krateo.audit.incomplete': 'actor_class,method,verb'}),
]
# The three targets are for every scope, not authn's: a snowplow-scope record with a user, a namespace and only a url.path is whole.
OTHER_SCOPE_PATH = rec(76 * 60 * 1000, 'team-a', 'j.doe', 'GET', '', '', 'success', 200, action='call', extra={'url.path': '/health', 'krateo.audit.affected_user.name': 'c-other-path'})
OTHER_SCOPE_NONE = rec(77 * 60 * 1000, 'team-a', 'j.doe', 'GET', '', '', 'success', 200, action='call', extra={'krateo.audit.affected_user.name': 'g-other-none'})


def check_authn_real_records(c):
    """The page's count of records it cannot read, on the records authn writes: one real shape per action, the three target keys for every scope,
    a summary complete, a named gap counted, name_missing a gap; the SQL count and the table's own flag agree row by row."""
    p = []
    base = records(c, {}, ADMIN, FakeClickHouse(rows=AUDIT))[1]['counts']['unread']
    rows = AUDIT + AUTHN_COMPLETE + AUTHN_GAPS + [OTHER_SCOPE_PATH, OTHER_SCOPE_NONE]
    _, out, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=rows))
    mine = {r['affected']: r for r in out['rows'] if r['affected'].startswith(('c-', 'g-'))}
    expect(p, 'every planted row is on the page', len(mine), len(AUTHN_COMPLETE) + len(AUTHN_GAPS) + 2)
    expect(p, 'complete: the table flags none of them', sorted(k for k, r in mine.items() if k.startswith('c-') and not r['conforming']), [])
    expect(p, 'gaps: the table flags every one', sorted(k for k, r in mine.items() if k.startswith('g-') and r['conforming']), [])
    expect(p, 'the SQL count and the flag agree: the unread count is the number of gaps',
           out['counts']['unread'] - base, len(AUTHN_GAPS) + 1)
    # ROW BY ROW: each planted record alone, through the SQL count and through the table's own flag; the two must give the same answer.
    disagree = []
    for r in AUTHN_COMPLETE + AUTHN_GAPS + [OTHER_SCOPE_PATH, OTHER_SCOPE_NONE]:
        _, o, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=[r]))
        flag = [x['conforming'] for x in o['rows']]
        if len(flag) != 1 or o['counts']['unread'] != (0 if flag[0] else 1):
            disagree.append((r['LogAttributes']['krateo.audit.affected_user.name'], flag, o['counts']['unread']))
    expect(p, 'row by row, the SQL count and the table flag say the same', disagree, [])
    return p


class OnlyColumns:
    """The rows answer cut to the given columns (the stand-in or the real server behind it): a row of the rows statement, nothing else of it."""
    def __init__(self, ch, keep):
        self.ch, self.keep = ch, keep

    def __getattr__(self, name):
        return getattr(self.ch, name)

    def __call__(self, path):
        r = self.ch(path)
        cols = [m['name'] for m in r.get('meta', [])]
        if 'ts_ms' not in cols or 'scope' not in cols:
            return r
        return {'meta': [m for m in r['meta'] if m['name'] in self.keep], 'data': [{k: v for k, v in d.items() if k in self.keep} for d in r['data']], 'rows': r['rows']}


def check_rows_fields(c):
    """WHICH FIELDS OF A ROW the page reads, in the table and in the opened detail. The rows statement answers a fixed list of columns (ROWS_COLS, plus `matched`),
    never the LogAttributes map; the detail reads NOTHING from ClickHouse for the record: it is handed the values of the row the table drew (the View record action's
    extras), so the table's list is the detail's too. Proved two ways: the list the chart's own jq names, read from the template text, is exactly the list of columns
    that is selected, and a rows answer cut to that list gives the same page as the whole answer, while cutting any ONE of those columns changes it (the control)."""
    p = []
    text = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm', 'audit-page', 'templates', 'restaction.audit-records.yaml')).read()
    a = text.index('| { tsMs:')
    b = text.index('matched: (.matched | num) }', a) + len('matched: (.matched | num) }')
    rights = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm', 'audit-page', 'templates', '_audit-rights.tpl')).read()
    named = set(re.findall(r'(?<![\w"])\.([a-z_]+)\b', text[a:b])) | set(re.findall(r'\.(a_[a-z_]+)\b', rights))
    cols = re.findall(r' AS ([a-z_]+)', ROWS_COLS) + ['matched']
    used = [k for k in cols if k in named]
    expect(p, 'every selected column is read by the page, none is selected for nothing', sorted(set(cols) - set(used)), [])
    rows = AUDIT + AUTHN_ROWS + AUTHN_KEPT_OUT + AUTHN_COMPLETE + AUTHN_GAPS
    full = records_all(c, {}, ADMIN, Store(rows))[1]
    cut = records_all(c, {}, ADMIN, OnlyColumns(Store(rows), set(used) | {'now_s'}))[1]
    expect(p, 'a rows answer with ONLY those columns gives the same page', unclocked(cut) == unclocked(full), True)
    moved = []
    for k in used:
        out = records_all(c, {}, ADMIN, OnlyColumns(Store(rows), (set(used) - {k}) | {'now_s'}))[1]
        if unclocked(out) != unclocked(full):
            moved.append(k)
    expect(p, 'control: cutting one column of the list changes the page for the columns the fixture exercises (user, resource, outcome, time, scope, namespace, name)',
           all(k in moved for k in ('usr', 'res', 'outcome', 'ts_ms', 'scope', 'ns', 'name', 'upath', 'rcount', 'incomplete')), True)
    return p


def check_authn_scope(c):
    """authn's sign-ins are in the population and read as what they are: Sign-in and Step-up, with the raw name in the search and
    the drawer; a refusal reads as a sentence, a reason the page does not know yet too; a record refused before any Secret is known
    (no namespace) is expected, not unread; and only a cluster-wide reader sees any of it: the Secret is in the platform's
    namespace, so a tenant gets no sign-in record."""
    p = []
    ch = FakeClickHouse(rows=AUDIT + AUTHN_ROWS + AUTHN_KEPT_OUT)
    _, out, _ = records(c, {}, ADMIN, ch)
    got = [r for r in out['rows'] if r['scope'] == AUTHN]
    expect(p, 'a service sign-in, a delegation, a username check and the token exchange are not on the page',
           sorted(r['action'] for r in got if r['action'] not in ('authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.stepup.oidc')), [])
    expect(p, 'admin sees the six records of people', len(got), 6)
    # name_missing is a request with no username: it names no Secret (no namespace, which authn may omit) and has no user.name either,
    # which the page counts as a record it cannot fully read, as it does on any scope but rest-dynamic-controller's.
    expect(p, 'five conform; the one with no username does not', sorted(r['conforming'] for r in got), [False] + [True] * 5)
    base = records(c, {}, ADMIN)[1]['counts']['unread']
    expect(p, 'only that one adds to the unread count (its namespace is not what makes it)', out['counts']['unread'], base + 1)
    rows = table(c, out, {}, 'audit-records (authn)')
    seen = [(cells(r)['rawAction']['stringValue'], cells(r)['action']['stringValue']) for r in rows if cells(r)['rawAction']['stringValue'].startswith('authn.')]
    expect(p, 'Action: Sign-in and Step-up, the delegation as written',
           sorted(seen), sorted([('authn.login.oidc', 'Sign-in'), ('authn.login.basic', 'Sign-in'), ('authn.login.ldap', 'Sign-in'),
                                 ('authn.stepup.oidc', 'Step-up'), ('authn.stepup.oidc', 'Step-up'), ('authn.login.ldap', 'Sign-in')]))
    expect(p, 'success, a refusal and a failure each read as their own outcome', sorted({r['outcome'] for r in got}), ['denied', 'failure', 'success'])
    # The search finds the word on screen and the raw name.
    sch = FakeClickHouse(rows=AUDIT + AUTHN_ROWS + AUTHN_KEPT_OUT)
    for q, n in (('authn.login.oidc', 1), ('authn.login', 4), ('sign-in', 4), ('SIGN-IN', 4), ('step-up', 2), ('authn.stepup', 2), ('authn.delegate', 0), ('serviceaccount', 0)):
        _, o, _ = records_all(c, {'q': q}, ADMIN, sch)
        expect(p, f'?q={q}: authn rows by what they show or what was written', sum(r['scope'] == AUTHN for r in o['rows']), n)
    # The drawer names the word and the raw action; an ordinary row shows no raw name.
    row = {'recTime': '2026-12-14 09:30:11', 'recUser': 'j.doe', 'recAction': 'Sign-in', 'recRawAction': 'authn.login.oidc', 'recResource': 'secrets',
           'recNamespace': 'krateo-system', 'recOutcome': 'success', 'recCode': '201'}
    facts = {f['label']: f['value'] for f in drawer(c, row, ADMIN)['facts']}
    expect(p, 'the drawer: the word and the raw name', facts['Action'], 'Sign-in (authn.login.oidc)')
    facts = {f['label']: f['value'] for f in drawer(c, dict(row, recAction='Delete', recRawAction='call'), ADMIN)['facts']}
    expect(p, 'the drawer: an ordinary action stays as it was', facts['Action'], 'Delete')
    # Refusals: a reason the drawer knows is keyed; one it does not know is still a sentence, never empty.
    r = drawer(c, dict(row, recOutcome='denied', recCode='', recDenial='stale_authentication'), ADMIN)['reason']
    expect(p, 'a known authn refusal is keyed', (r['key'], r['text']), ('app.audit.drawer.reason-denial-stale-authentication', 'The sign-in is too old for this action.'))
    r = drawer(c, dict(row, recOutcome='denied', recCode='', recDenial='session_ended'), ADMIN)['reason']
    expect(p, 'a refusal because the sign-in was ended (session_ended) is keyed; the older session_credential_missing keeps its own sentence',
           (r['key'], r['text'], drawer(c, dict(row, recOutcome='denied', recCode='', recDenial='session_credential_missing'), ADMIN)['reason']['key']),
           ('app.audit.drawer.reason-denial-session-ended', 'The sign-in had been ended (signed out, or ended by an administrator).', 'app.audit.drawer.reason-denial-session-credential-missing'))
    def missing(incomplete):
        return [(f['value'], f.get('valueKey')) for f in drawer(c, dict(row, recIncomplete=incomplete), ADMIN)['facts'] if f['labelKey'] == 'app.audit.drawer.field-incomplete']
    expect(p, 'what the writer itself could not record (method,preview,session) is one calm sentence by key, not the words',
           missing('method,preview,session'), [('Some details of this record weren’t recorded.', 'app.audit.drawer.details-not-recorded')])
    expect(p, 'the page\'s own words stay as they are and win; nothing recorded, nothing said', (missing('user'), missing('method,user'), missing('')), ([('user', None)], [('user', None)], []))
    r = drawer(c, dict(row, recOutcome='denied', recCode='', recDenial='some_future_reason'), ADMIN)['reason']
    expect(p, 'a refusal the page does not know yet is still a reason: refused, with the word given (its own key), never the failure sentence', (r['code'], r['key'], r['text'], r['params']),
           ('denial_unknown', 'app.audit.drawer.reason-denial-unknown', 'The request was refused. Reason given: some_future_reason.', {'code': 'some_future_reason'}))
    expect(p, 'it rides in Copy record', 'Reason: The request was refused. Reason given: some_future_reason.' in
           drawer(c, dict(row, recOutcome='denied', recCode='', recDenial='some_future_reason'), ADMIN)['copyText'], True)
    expect(p, 'a denial value that is no word is not echoed: refused, the record does not say why', drawer(c, dict(row, recOutcome='denied', recDenial='<b>x</b>'), ADMIN)['reason']['code'], 'denial_none')
    # Who sees it: the Secret is in the platform's namespace, so a tenant gets no sign-in record, whatever namespaces they read.
    team_b_only = Caller('b.only', [('list', 'audit.krateo.io', 'auditrecords', 'team-b')])
    for who in (TEAM_A, TEAM_AB, team_b_only):
        _, o, _ = records(c, {}, who, FakeClickHouse(rows=AUDIT + AUTHN_ROWS + AUTHN_KEPT_OUT))
        expect(p, f'{who.name}: no sign-in record', [r for r in o['rows'] if r['scope'] == AUTHN], [])
        _, o, _ = records_all(c, {'q': 'sign-in'}, who, FakeClickHouse(rows=AUDIT + AUTHN_ROWS + AUTHN_KEPT_OUT))
        expect(p, f'{who.name}: and none by search', [r for r in o['rows'] if r['scope'] == AUTHN], [])
    # CONTROL: the chart before this change leaves every authn record out, which is what the fixture would show if it were broken.
    old = os.environ.get('AUDIT_OLD_CHART')
    if old:
        _, o, _ = records(render(chart=old), {}, ADMIN, FakeClickHouse(rows=AUDIT + AUTHN_ROWS + AUTHN_KEPT_OUT))
        expect(p, 'control: the old chart shows no authn record', [r for r in o['rows'] if r['scope'] == AUTHN], [])
    return p


# ---------------------------------------------------------------------------------------------
# The identity provider's own records (idp scope): a sign-in the platform already shows is left out, nothing else is
# ---------------------------------------------------------------------------------------------

IDP_B = 3 * H            # how long ago the provider's sign-in is written in every case below
SEC = 1000


def idp_rec(ago_ms, action, outcome, user, h='', client='', realm='demo', ev='', extra=None):
    """As the provider's writer lays a record out (audit v0.32.0): no namespace, no object; the session hash, the application's id and the realm
    under krateo.audit.identity_provider.*, the provider's own event id under krateo.audit.source_event.id. A refused sign-in with an unknown name
    carries no user.name; one through an outside provider also names its broker."""
    attrs = {'krateo.audit.outcome': outcome, 'krateo.audit.identity_provider.session_sha256': h, 'krateo.audit.identity_provider.client_id': client,
             'krateo.audit.identity_provider.realm': realm, 'krateo.audit.source_event.id': ev}
    attrs.update(extra or {})
    return rec(ago_ms, '', user, '', '', '', outcome, 0, action=action, scope=IDP, extra={k: v for k, v in attrs.items() if v != ''})


def authn_hashed(ago_ms, user, h='', client='', outcome='success', action='authn.login.oidc'):
    r = authn_rec(ago_ms, action, outcome, user=user, code=200 if outcome == 'success' else 0)
    r['LogAttributes'].update({k: v for k, v in {'krateo.audit.identity_provider.session_sha256': h, 'krateo.audit.identity_provider.client_id': client}.items() if v != ''})
    return r


def idp_lines(c, rows, chart=None):
    """What the table holds for these records alone: (person, which writer, outcome) of every row, sorted."""
    _, out, _ = records(chart or c, {}, ADMIN, FakeClickHouse(rows=rows))
    return sorted((r['user'], 'idp' if r['scope'] == IDP else 'authn', r['outcome']) for r in out['rows'])


def with_text(*changes):
    """The chart with sentences of _audit.tpl changed ((old, new) pairs): a rule that is too wide (or too narrow) must fail the case that pins it."""
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'audit-page')
        shutil.copytree(CHART, staged)
        path = os.path.join(staged, 'templates', '_audit.tpl')
        text = open(path, encoding='utf-8').read()
        for old, new in changes:
            assert text.count(old) == 1, f'the control text appears {text.count(old)} times: {old[:60]}'
            text = text.replace(old, new)
        open(path, 'w', encoding='utf-8').write(text)
        return render(chart=staged)


def check_access_read_failed(c):
    """Which namespaces may be read is asked by two stages that fail closed. A stage that FAILED and named nothing is "the audit trail could not be read", never the sentence
    about the caller ("No namespace's audit trail has been shared with you. Ask an administrator"): that is true only when both stages answered and named nothing."""
    p = []
    UNREAD_NOTE = 'The audit trail couldn’t be read.'

    def view(chart, caller, broken):
        responses, _ = served()
        for name in broken:
            responses[name] = lambda path: None
        r, _, out = resolve(chart.get('RESTAction', 'audit-records'), {}, responses, caller)
        shown = ids(tbi.resolved_widget(chart, 'Flex', 'page-audit', out, {}, 'page')['spec']['widgetData']['items'])[-1]     # with nothing to read, the page's last widget says it
        if out['scope'] != 'none':
            return [x for x in r if x[0] in ('rows', 'summary')], out, None
        sentence = tbi.resolved_widget(chart, 'Paragraph', shown, {}, {}, f'{shown}')['spec']['widgetData']
        return [x for x in r if x[0] in ('rows', 'summary')], out, (sentence['text'], sentence['textKey'])
    for who, broken, want in ((TEAM_A, ('namespaces',), (True, UNREAD_NOTE, 'app.audit.note.unreadable')),
                              (NOBODY, ('namespaces',), (True, UNREAD_NOTE, 'app.audit.note.unreadable')),
                              (NOBODY, ('allNamespaces',), (True, UNREAD_NOTE, 'app.audit.note.unreadable')),
                              (NOBODY, ('namespaces', 'allNamespaces'), (True, UNREAD_NOTE, 'app.audit.note.unreadable')),
                              (NOBODY, (), (False, NO_GRANT_NOTE, 'app.audit.note.no-access')),
                              (TEAM_A, (), (False, None, None))):
        reqs, out, sentence = view(c, who, broken)
        if want[1] is None:
            expect(p, f'{who.name}, nothing broken: the records are read, no failure', (out['accessFailed'], len(reqs) > 0, out['scope']), (False, True, 'namespaces'))
            continue
        expect(p, f'{who.name}, {"+".join(broken) or "nothing"} failing: no read is made, the scope stays none', (len(reqs), out['scope']), (0, 'none'))
        expect(p, f'{who.name}, {"+".join(broken) or "nothing"} failing: the failure is said as one ({want[0]})', out['accessFailed'], want[0])
        expect(p, f'{who.name}, {"+".join(broken) or "nothing"} failing: the note, its key and the page\'s sentence', (out['note'], out['noteKey'], sentence),
               (want[1], want[2], (want[1], want[2])))
    # An administrator whose cluster-wide stage failed still reads the namespaces it holds, and says nothing of a failure.
    reqs, out, _ = view(c, ADMIN, ('allNamespaces',))
    expect(p, 'an administrator whose cluster-wide stage failed reads the namespaces it holds: no failure said', (out['accessFailed'], len(reqs) > 0), (False, True))
    # CONTROL: the chart without the rule says the caller's sentence for a failed stage, so the cases above must fail it.
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'audit-page')
        shutil.copytree(CHART, staged)
        path = os.path.join(staged, 'templates', 'restaction.audit-records.yaml')
        text = open(path, encoding='utf-8').read()
        old = '(.namespacesError != null or .allNamespacesError != null)'
        assert text.count(old) == 1, text.count(old)
        open(path, 'w', encoding='utf-8').write(text.replace(old, 'false'))
        wide = render(chart=staged)
    _, out, sentence = view(wide, TEAM_A, ('namespaces',))
    expect(p, 'CONTROL: without the rule a failed stage says the caller has no grant, so "failing: the failure is said" fails it', (out['accessFailed'], out['note']), (False, NO_GRANT_NOTE))
    return p


def staged_text(file, old, new):
    """The chart with one sentence of a template file changed: the rule taken out, the case that pins it must fail."""
    with tempfile.TemporaryDirectory() as tmp:
        st = os.path.join(tmp, 'audit-page')
        shutil.copytree(CHART, st)
        path = os.path.join(st, 'templates', file)
        t = open(path, encoding='utf-8').read()
        assert t.count(old) == 1, (file, t.count(old))
        open(path, 'w', encoding='utf-8').write(t.replace(old, new))
        return render(chart=st)


def check_failed_reads_are_not_none(c):
    """A read that failed is never shown as "none", 0 or "no namespace": the scope pill says the scope could not be read; the drawer of a change leaves out "Result: None
    recorded" when the moments could not be read and "People" when they or the people could not. The line "one sign-in can appear twice" is on the page only while the
    button All sign-in records is on."""
    p = []
    UN = 'app.audit.scope.unreadable'
    for broken, want in (('namespaces', UN), ('allNamespaces', UN)):
        responses, _ = served()
        responses[broken] = lambda path: None
        _, _, out = resolve(c.get('RESTAction', 'audit-records'), {}, responses, NOBODY)
        key = tbi.resolved_widget(c, 'Tag', 'audit-scope-pill', out, {}, 'pill')['spec']['widgetData']['labelKey']
        expect(p, f'{broken} failing: the pill says the scope could not be read', key, want)
    _, out, _ = records_all(c, {}, NOBODY)
    expect(p, 'nothing granted and nothing failing: the pill still says no namespace', tbi.resolved_widget(c, 'Tag', 'audit-scope-pill', out, {}, 'pill')['spec']['widgetData']['labelKey'], 'app.audit.scope.none')

    M = 60 * 1000

    def drawer(chart, broken):
        rows = [pair_rec(20 * M, 'group.delete', 'intent', 'd1', affected='', group='')] + [pair_rec((19 * M) - i * 1000, 'membership.leave', 'intent', 'd1', affected=f'person-{i}', uid=f'u-{i}', group='/org/team') for i in range(2)]
        responses, _ = served(paired_ch(*rows))
        responses['moments'] = responses['people'] = responses['rows']
        for name in broken:
            responses[name] = lambda path: None
        ex = {'recTime': '2026-11-09 09:54:12', 'recRid': 'd1', 'recPhase': 'intent', 'recOutcome': 'started', 'recAction': 'Group deleted'}
        _, _, o = resolve(chart.get('RESTAction', 'audit-record'), ex, responses, ADMIN)
        drawer.last = (o, ex)
        return [f['label'] for f in o['facts'] if f['label'] in ('Result', 'People')]
    expect(p, 'drawer, everything read: the outcome alone says no result was recorded, no second line does', drawer(c, ()), ['People'])
    expect(p, 'drawer, the moments failed: no count is said', drawer(c, ('moments',)), [])
    expect(p, 'drawer, the people failed: no count that the table would contradict', drawer(c, ('people',)), [])
    # the calm line in the drawer when a read behind it failed: without it the record looks complete
    def drawer_items(chart, broken):
        drawer(chart, broken)
        o, ex = drawer.last
        return ids(tbi.resolved_widget(chart, 'Card', 'audit-record', o, ex, 'record drawer')['spec']['widgetData']['items'])
    for broken, want in (((), False), (('moments',), True), (('people',), True)):
        expect(p, f'drawer, {"+".join(broken) or "everything read"}: the line "some details couldn\'t be read" is {"there" if want else "absent"}', 'audit-record-unread' in drawer_items(c, broken), want)
    note = wd(c, 'Paragraph', 'audit-record-unread', {}, {})
    expect(p, 'the line, keyed', (note['text'], note['textKey']), ('Some details of this record couldn’t be read.', 'app.audit.drawer.details-unread'))
    w = staged_text('card.audit-record.yaml', 'if .peopleRead == false then', 'if false then')
    expect(p, 'CONTROL: without the rule a failed read leaves the drawer with no line', 'audit-record-unread' in drawer_items(w, ('moments',)), False)
    # the line under the figures
    for state, ex, want in (('off', {}, False), ('on', {'auditSignins': 'all'}, True)):
        _, out, _ = records_all(c, ex, ADMIN)
        items = ids(tbi.resolved_widget(c, 'Flex', 'page-audit', out, ex, 'page')['spec']['widgetData']['items'])
        expect(p, f'the double sign-in line is there only with the button on ({state})', 'audit-signins-note' in items, want)
        if want:
            expect(p, 'it follows the figures', items[items.index('audit-stats') + 1], 'audit-signins-note')
    note = wd(c, 'Paragraph', 'audit-signins-note', {}, {})
    expect(p, 'the line, keyed', (note['text'], note['textKey']), ('Includes the identity provider’s own records; one sign-in can appear twice.', 'app.audit.records.all-sign-ins-note'))
    # CONTROLS
    staged = staged_text
    def _unused(file, old, new):
        with tempfile.TemporaryDirectory() as tmp:
            st = os.path.join(tmp, 'audit-page')
            shutil.copytree(CHART, st)
            path = os.path.join(st, 'templates', file)
            t = open(path, encoding='utf-8').read()
            assert t.count(old) == 1, (file, t.count(old))
            open(path, 'w', encoding='utf-8').write(t.replace(old, new))
            return render(chart=st)
    w = staged('tag.audit-scope-pill.yaml', 'if .accessFailed == true then "app.audit.scope.unreadable" elif', 'if false then "x" elif')
    responses, _ = served()
    responses['namespaces'] = lambda path: None
    _, _, out = resolve(w.get('RESTAction', 'audit-records'), {}, responses, NOBODY)
    expect(p, 'CONTROL: without the rule the pill says no namespace for a failed read', tbi.resolved_widget(w, 'Tag', 'audit-scope-pill', out, {}, 'pill')['spec']['widgetData']['labelKey'], 'app.audit.scope.none')
    w = staged('restaction.audit-record.yaml', 'and .peopleError == null and .momentsError == null and (($memberKnown', 'and (($memberKnown')
    expect(p, 'CONTROL: without the rule the drawer counts people for a failed read', 'People' in drawer(w, ('people',)), True)
    return p


def check_action_comes_from_the_verb(c):
    """The audit library writes krateo.audit.verb (get, list, watch, create, update, patch, delete, deletecollection, head, post, put, options). The Action shows it first, then the
    HTTP method as before (records of snowplow and the gateway keep the method; a controller's record can come without it), then a dash. Same words for the same action."""
    p = []
    WORDS = {'create': 'Create', 'post': 'Create', 'update': 'Update', 'put': 'Update', 'patch': 'Update', 'delete': 'Delete', 'get': 'Read', 'list': 'List', 'watch': 'Watch',
             'deletecollection': 'Delete several', 'head': 'Read headers', 'options': 'Options'}
    rows = [rec(1000 + i, 'team-a', 'ctrl', '', 'configmaps', f'cm-{v}', 'success', 200, extra={'krateo.audit.verb': v}) for i, v in enumerate(WORDS)]
    _, out, _ = records(c, {}, ADMIN, FakeClickHouse(rows=rows))
    def shown(o):
        cs = [cells(x) for x in table(c, o, {}, 'verb')]
        return {x['name']['stringValue']: x['action']['stringValue'] for x in cs}, {x['name']['stringValue']: x['action'].get('stringValueKey') for x in cs}
    got, keys = shown(out)
    expect(p, 'all twelve verbs read as a word, with no method on the record', got, {f'cm-{v}': w for v, w in WORDS.items()})
    expect(p, 'each word has its catalogue key', sorted(set(k for k in keys.values() if k)), sorted({'app.audit.action.' + k for k in ('create', 'update', 'delete', 'read', 'list', 'watch', 'delete-collection', 'head', 'options')}))
    mixed = [rec(1, 'team-a', 'admin', 'GET', 'configmaps', 'list-over-get', 'success', 200, extra={'krateo.audit.verb': 'list'}),
             rec(2, 'team-a', 'admin', 'POST', 'configmaps', 'method-only-post', 'success', 201),
             rec(3, 'team-a', 'admin', 'GET', 'configmaps', 'method-only-get', 'success', 200),
             rec(4, 'team-a', 'ctrl', '', 'configmaps', 'neither', 'success', 200),
             rec(5, 'team-a', 'ctrl', '', 'configmaps', 'unknown-verb', 'success', 200, extra={'krateo.audit.verb': 'frobnicate'}),
             rec(6, 'team-a', 'admin', 'POST', 'configmaps', 'verb-over-post', 'success', 201, extra={'krateo.audit.verb': 'update'})]
    _, o2, _ = records(c, {}, ADMIN, FakeClickHouse(rows=mixed))
    expect(p, 'the verb wins over the method (it tells list from get); the method alone reads as before; neither is a dash; an unknown verb is a readable word, never a dash',
           shown(o2)[0],
           {'list-over-get': 'List', 'method-only-post': 'Create', 'method-only-get': 'GET', 'neither': '—', 'unknown-verb': 'Frobnicate', 'verb-over-post': 'Update'})
    # CONTROL: without the verb branch a verb-only record reads as a dash
    off_c = with_text(('elif (.verb // "") != "" then (auditVerbWords[.verb] // (.verb[0:1] | ascii_upcase) + .verb[1:]) ', ''))
    _, off, _ = records(off_c, {}, ADMIN, FakeClickHouse(rows=rows))
    cs_off = {cells(x)['action']['stringValue'] for x in table(off_c, off, {}, 'verb off')}
    expect(p, 'CONTROL, without the verb branch the verb-only records show a dash', sorted(cs_off), ['—'])
    return p


def check_cluster_scoped_key(c):
    """A record of an object that has no namespace (a ClusterRoleBinding) is complete when the audit library marks it cluster-scoped; the mark never excuses a namespaced
    object, and a record without the mark (every older one) keeps the old rule. One rule in two places: the SQL of `unread` and the page's own `conforming` / `incomplete`."""
    p = []
    CL = {'krateo.audit.object_ref.scope': 'cluster'}
    NSD = {'krateo.audit.object_ref.scope': 'namespaced'}
    rows = [
        rec(1000, '', 'admin', 'POST', 'clusterrolebindings', 'cluster-binding-marked', 'success', 201, group='rbac.authorization.k8s.io', extra=CL),
        rec(2000, '', 'admin', 'POST', 'clusterrolebindings', 'cluster-binding-unmarked', 'success', 200, group='rbac.authorization.k8s.io'),
        rec(3000, '', 'admin', 'POST', 'rolebindings', 'namespaced-no-namespace', 'success', 201, group='rbac.authorization.k8s.io', extra=NSD),
        rec(4000, 'team-a', 'admin', 'POST', 'rolebindings', 'plain-binding', 'success', 201, group='rbac.authorization.k8s.io'),
        rec(5000, 'team-a', 'admin', 'POST', 'namespaces', 'team-a', 'success', 201, extra=CL),
    ]
    def read(chart=None):
        _, out, _ = records(chart or c, {}, ADMIN, FakeClickHouse(rows=rows))
        return {r['name']: r for r in out['rows']}, out['counts']['unread']
    got, unread = read()
    expect(p, 'the four records are listed', sorted(got), ['cluster-binding-marked', 'cluster-binding-unmarked', 'namespaced-no-namespace', 'plain-binding', 'team-a'])
    expect(p, 'complete: the marked cluster-scoped one, the normal one and a Namespace object (cluster, with a namespace)',
           sorted(n for n, r in got.items() if r['conforming']), ['cluster-binding-marked', 'plain-binding', 'team-a'])
    expect(p, 'incomplete: without the mark it is not known whether a namespace belongs; a namespaced object with none lacks it',
           sorted((n, r['incomplete']) for n, r in got.items() if not r['conforming']),
           [('cluster-binding-unmarked', 'namespace not known'), ('namespaced-no-namespace', 'namespace')])
    # The drawer: the not-known one says so in its Namespace fact (a catalogue key) and not under Missing facts; the missing one stays under Missing facts.
    def facts(incomplete):
        row = {'recTime': '2026-12-14 09:30:11', 'recUser': 'admin', 'recAction': 'Created', 'recResource': 'clusterrolebindings', 'recResourceBase': 'clusterrolebindings',
               'recName': 'x', 'recNamespace': '', 'recOutcome': 'success', 'recCode': '201', 'recIncomplete': incomplete}
        return {f['labelKey']: f for f in drawer(c, row, ADMIN)['facts']}
    nk = facts('namespace not known')
    expect(p, 'the drawer says it is not known, by catalogue key, and has no Missing facts line',
           (nk['app.audit.table.column-namespace'].get('valueKey'), nk['app.audit.table.column-namespace']['value'], 'app.audit.drawer.field-incomplete' in nk),
           ('app.audit.drawer.namespace-unknown', 'It isn’t known whether a namespace belongs here.', False))
    ms = facts('namespace')
    expect(p, 'a namespaced object with none keeps "Missing facts: namespace"', (ms['app.audit.drawer.field-incomplete']['value'], ms['app.audit.table.column-namespace'].get('valueKey')), ('namespace', None))
    mixed = facts('user, namespace not known')
    expect(p, 'with another missing fact both are said', (mixed['app.audit.drawer.field-incomplete']['value'], mixed['app.audit.table.column-namespace'].get('valueKey')), ('user', 'app.audit.drawer.namespace-unknown'))
    expect(p, 'the SQL counts the same two as unread', unread, 2)
    # CONTROLS: without the rule in the SQL the marked one is unread too; without it in the page's own judgement it is neither conforming nor complete.
    _, off_sql = read(chart=with_text(("AND NOT ({{ include \"audit.attr.clusterScoped\" . }}))", ")")))
    expect(p, 'CONTROL, without the mark in the SQL the marked record is unread too', off_sql, 3)
    cf = 'and (.namespace != "" or .cluster or (.scope | IN('
    off_page, _ = read(chart=with_records_text((cf, 'and (.namespace != "" or (.scope | IN(')))
    expect(p, 'CONTROL, without the mark in `conforming` the marked record does not conform', off_page['cluster-binding-marked']['conforming'], False)
    inc = '(if (.namespace != "" or .cluster or (.scope | IN('
    off_inc, _ = read(chart=with_records_text((inc, '(if (.namespace != "" or (.scope | IN(')))
    expect(p, 'CONTROL, without the mark in `incomplete` the marked record is named incomplete', off_inc['cluster-binding-marked']['incomplete'], 'namespace')
    off_id = read(chart=with_records_text(('elif .scopekind == "" then "namespace not known" else "namespace" end', 'else "namespace" end')))[0]
    expect(p, 'CONTROL, without the not-known word a record that does not say reads "namespace"', off_id['cluster-binding-unmarked']['incomplete'], 'namespace')
    return p



def check_all_signins_button(c):
    """The button "All sign-in records" (?auditSignins=all), off by default: with it on, the provider's record of a sign-in the platform already shows is in the list, in
    the figures and in the facets; off, it is left out as ever. Any other value is off. The chip keeps every other filter and flips only this one. One text for on and off."""
    p = []
    B, H1, WEB = IDP_B, 'a1' * 32, 'storefront'
    pair = [idp_rec(B, 'idp.signin', 'success', 'sg1', H1, WEB, ev='sg-e1'), authn_hashed(B - 30 * SEC, 'sg1', H1, WEB)]

    def read(chart, extras):
        reqs, out, _ = records_all(chart, extras, ADMIN, Store(rows=pair))
        return reqs, out, sorted((r['user'], 'idp' if r['scope'] == IDP else 'authn', r['outcome']) for r in out['rows'])
    _, off, got_off = read(c, {})
    reqs_on, on, got_on = read(c, {'auditSignins': 'all'})
    expect(p, 'off (the default): the provider\'s line is left out, the platform\'s stays', got_off, [('sg1', 'authn', 'success')])
    expect(p, 'on: both records are in the list', got_on, [('sg1', 'authn', 'success'), ('sg1', 'idp', 'success')])
    expect(p, 'the figures follow: one record off, two on', (off['counts']['total'], on['counts']['total']), (1, 2))
    for other in ('', 'ALL', 'true', '1', "all' OR 1=1 --", 'all,all'):
        _, o, got = read(c, {'auditSignins': other})
        expect(p, f'auditSignins={other!r} is off', (got, o['counts']['total']), ([('sg1', 'authn', 'success')], 1))
    for stage in ('rows', 'summary'):
        text = sql_of(reqs_on[stage])
        expect(p, f'on: the {stage} read carries no sign-in condition and the rest of the population as ever', ('1 = 1 AND Timestamp > now() - INTERVAL 24 HOUR' in text, 'sipHash128(toUnixTimestamp64Milli' in text), (True, False))
    _, fac_off = facets(c, {}, ADMIN, Store(rows=pair))
    _, fac_on = facets(c, {'auditSignins': 'all'}, ADMIN, Store(rows=pair))
    expect(p, 'the facets follow: the same sign-ins off and on as the list', (sum(o['count'] for o in fac_off['facets']['outcomes']), sum(o['count'] for o in fac_on['facets']['outcomes'])), (1, 2))
    # THE CHIP: a Listy of one chip under the outcome chips, its route flips only this one filter.
    for state, extras, want in (('off', {'range': '7d', 'auditOutcome': 'success', 'q': 'x'}, ('/audit?range=7d&auditOutcome=success&auditSignins=all&q=x', False)),
                                ('on', {'range': '7d', 'auditOutcome': 'success', 'q': 'x', 'auditSignins': 'all'}, ('/audit?range=7d&auditOutcome=success&q=x', True))):
        chip = wd(c, 'Listy', 'audit-signins-chip', facets(c, extras, ADMIN, Store(rows=pair))[1], extras, f'signins chip ({state})')
        item = chip['dataSource']
        expect(p, f'the chip ({state}): one chip, one text for on and off, filled when on, the route flips only this filter and keeps the rest',
               [(i['label'], i['labelKey'], i['active'], i['route']) for i in item], [('All sign-in records', 'app.audit.records.all-sign-ins', want[1], want[0])])
    # it sits under the outcome chips in the records card, with or without records
    for rows in (pair, []):
        _, o, _ = records_all(c, {}, ADMIN, Store(rows=rows))
        card = wd(c, 'Card', 'audit-list-card', o, {}, 'records card')
        listed = ids(card['items'])
        expect(p, f'the card puts the chip right after the outcome chips ({len(rows)} records)', [i for i in listed if i not in ('audit-read-at', 'audit-no-changes', 'audit-unknown-sources')][:2], ['audit-outcome-chips', 'audit-signins-chip'])
    # every widget of the page declares the param (F6): the list card and the chip itself
    # CONTROL: a chart that does not read the param gives the off answer for "on", so the checks above must fail.
    wide = with_text(('(if .sg == "all" then', '(if false then'))
    _, _, got = read(wide, {'auditSignins': 'all'})
    expect(p, 'CONTROL: a chart that ignores the param shows one record with the button on, so "on: both records" fails it', got != [('sg1', 'authn', 'success'), ('sg1', 'idp', 'success')], True)
    return p


def check_identity_provider_events(c):
    p = []
    B = IDP_B
    H1, H2, WEB, OTHER = 'a1' * 32, 'b2' * 32, 'storefront', 'wiki'
    cases = {
        # name: (records, what the page must hold)
        'a pair is joined: the provider\'s line goes, the platform\'s stays':
            ([idp_rec(B, 'idp.signin', 'success', 'p1', H1, WEB, ev='e1'), authn_hashed(B - 30 * SEC, 'p1', H1, WEB)], [('p1', 'authn', 'success')]),
        'the same session to ANOTHER application is not joined':
            ([idp_rec(B, 'idp.signin', 'success', 'p2', H2, WEB, ev='e2'), authn_hashed(B - 30 * SEC, 'p2', H2, OTHER)], [('p2', 'authn', 'success'), ('p2', 'idp', 'success')]),
        'another session to the same application is not joined':
            ([idp_rec(B, 'idp.signin', 'success', 'p3', H1, WEB, ev='e3'), authn_hashed(B - 30 * SEC, 'p3', H2, WEB)], [('p3', 'authn', 'success'), ('p3', 'idp', 'success')]),
        'the platform one minute before is still the same sign-in':
            ([idp_rec(B, 'idp.signin', 'success', 'p4', H1, WEB, ev='e4'), authn_hashed(B + 59 * SEC, 'p4', H1, WEB)], [('p4', 'authn', 'success')]),
        'the platform more than one minute before is not':
            ([idp_rec(B, 'idp.signin', 'success', 'p5', H1, WEB, ev='e5'), authn_hashed(B + 61 * SEC, 'p5', H1, WEB)], [('p5', 'authn', 'success'), ('p5', 'idp', 'success')]),
        'the platform ten minutes after is still the same sign-in':
            ([idp_rec(B, 'idp.signin', 'success', 'p6', H1, WEB, ev='e6'), authn_hashed(B - 599 * SEC, 'p6', H1, WEB)], [('p6', 'authn', 'success')]),
        'the platform more than ten minutes after is not':
            ([idp_rec(B, 'idp.signin', 'success', 'p7', H1, WEB, ev='e7'), authn_hashed(B - 601 * SEC, 'p7', H1, WEB)], [('p7', 'authn', 'success'), ('p7', 'idp', 'success')]),
        'no hash on either side: nothing is joined (an empty value never equals an empty value)':
            ([idp_rec(B, 'idp.signin', 'success', 'p8', '', WEB, ev='e8'), authn_hashed(B - 30 * SEC, 'p8', '', WEB)], [('p8', 'authn', 'success'), ('p8', 'idp', 'success')]),
        'no hash on the provider\'s side only':
            ([idp_rec(B, 'idp.signin', 'success', 'p9', '', WEB, ev='e9'), authn_hashed(B - 30 * SEC, 'p9', H1, WEB)], [('p9', 'authn', 'success'), ('p9', 'idp', 'success')]),
        'no application on either side: nothing is joined':
            ([idp_rec(B, 'idp.signin', 'success', 'q1', H1, '', ev='f1'), authn_hashed(B - 30 * SEC, 'q1', H1, '')], [('q1', 'authn', 'success'), ('q1', 'idp', 'success')]),
        'a platform sign-in that failed does not stand for the provider\'s success':
            ([idp_rec(B, 'idp.signin', 'success', 'q2', H1, WEB, ev='f2'), authn_hashed(B - 30 * SEC, 'q2', H1, WEB, outcome='failure')], [('q2', 'authn', 'failure'), ('q2', 'idp', 'success')]),
        'a refused provider sign-in is never hidden, with a platform success of the same session and application':
            ([idp_rec(B, 'idp.signin', 'failure', 'q3', H1, WEB, ev='f3'), authn_hashed(B - 30 * SEC, 'q3', H1, WEB)], [('q3', 'authn', 'success'), ('q3', 'idp', 'failure')]),
        'a failure, then a success two minutes later: the failure stays, the success is the platform\'s line':
            ([idp_rec(B + 120 * SEC, 'idp.signin', 'failure', 'q4', H1, WEB, ev='f4'), idp_rec(B, 'idp.signin', 'success', 'q4', H1, WEB, ev='f5'),
              authn_hashed(B - 20 * SEC, 'q4', H1, WEB)], [('q4', 'authn', 'success'), ('q4', 'idp', 'failure')]),
        'a step-up joins like a sign-in':
            ([idp_rec(B, 'idp.signin', 'success', 'q5', H1, WEB, ev='f6'), authn_hashed(B - 30 * SEC, 'q5', H1, WEB, action='authn.stepup.oidc')], [('q5', 'authn', 'success')]),
        'two sign-ins to the application in one session, one platform line: each is judged on its own, so both go':
            ([idp_rec(B, 'idp.signin', 'success', 'q6', H1, WEB, ev='f7'), idp_rec(B - 5 * 60 * SEC, 'idp.signin', 'success', 'q6', H1, WEB, ev='f8'),
              authn_hashed(B - 4 * 60 * SEC, 'q6', H1, WEB)], [('q6', 'authn', 'success')]),
        'a sign-out and an account change are never joined':
            ([idp_rec(B, 'idp.signout', 'success', 'q7', H1, WEB, ev='f9'), idp_rec(B, 'idp.account.credential_set', 'success', 'q7', H1, WEB, ev='g1', extra={'krateo.audit.credential.type': 'password'}),
              authn_hashed(B - 30 * SEC, 'q7', H1, WEB)], [('q7', 'authn', 'success'), ('q7', 'idp', 'success'), ('q7', 'idp', 'success')]),
    }
    for name, (rows, want) in cases.items():
        expect(p, name, idp_lines(c, rows), sorted(want))
    # CONTROLS: the rule with one condition taken out must fail the case that pins that condition (a too-wide rule hides what it must not).
    controls = [
        ('without the outcome of the provider\'s sign-in', (("act = 'idp.signin' AND oc = 'success') AS is_idp", "act = 'idp.signin') AS is_idp"), ("{{ include \"audit.attr.outcome\" . }} != 'success' OR LogAttributes['krateo.audit.identity_provider.session_sha256'] = ''", "0 OR LogAttributes['krateo.audit.identity_provider.session_sha256'] = ''")),
         'a refused provider sign-in is never hidden, with a platform success of the same session and application'),
        ('without the outcome of the platform\'s sign-in', (("act IN ({{ $authnActs }}) AND oc = 'success') AS is_authn", "act IN ({{ $authnActs }})) AS is_authn"),),
         'a platform sign-in that failed does not stand for the provider\'s success'),
        ('without the application', (("SELECT hh, cc, groupArrayIf(rid, is_res)", "SELECT hh, groupArrayIf(rid, is_res)"), ("groupArrayIf(tuple(tms, rr, ee), is_idp)", "groupArrayIf(tuple(tms, rr, ee, cc), is_idp)"), ("GROUP BY hh, cc", "GROUP BY hh"), ("sipHash128(i.1, hh, cc, i.2, i.3)", "sipHash128(i.1, hh, i.4, i.2, i.3)")), 'the same session to ANOTHER application is not joined'),
        ('without the session', (("SELECT hh, cc, groupArrayIf(rid, is_res)", "SELECT cc, groupArrayIf(rid, is_res)"), ("groupArrayIf(tuple(tms, rr, ee), is_idp)", "groupArrayIf(tuple(tms, rr, ee, hh), is_idp)"), ("GROUP BY hh, cc", "GROUP BY cc"), ("sipHash128(i.1, hh, cc, i.2, i.3)", "sipHash128(i.1, i.4, cc, i.2, i.3)")), 'another session to the same application is not joined'),
        ('one more minute before', (("i.1 - 60000", "i.1 - 70000"),), 'the platform more than one minute before is not'),
        ('one more minute after', (("i.1 + 600000", "i.1 + 660000"),), 'the platform more than ten minutes after is not'),
    ]
    for label, old, case in controls:
        got = idp_lines(c, cases[case][0], chart=with_text(*old))
        expect(p, f'CONTROL, the rule {label} must fail "{case}"', got != sorted(cases[case][1]), True)
    # An empty hash or application is no key: the two guards that say so (the provider's own record and the lookup), taken out, join two records that share nothing.
    wide = with_text(("OR LogAttributes['krateo.audit.identity_provider.session_sha256'] = '' OR LogAttributes['krateo.audit.identity_provider.client_id'] = '' OR sipHash128", "OR sipHash128"), ("AND {{ $h }} != '' AND {{ $c }} != '') OR", ") OR"))
    for case in ('no hash on either side: nothing is joined (an empty value never equals an empty value)', 'no application on either side: nothing is joined'):
        expect(p, f'CONTROL, joining on an empty value must fail "{case}"', idp_lines(c, cases[case][0], chart=wide) != sorted(cases[case][1]), True)
    # A refused sign-in with no person, through an outside provider: shown, complete, with no empty "by".
    refused = idp_rec(B, 'idp.signin', 'failure', '', '', 'storefront', ev='h1', extra={'krateo.audit.identity_provider.error_code': 'identity_provider_not_found',
                                                                                     'krateo.audit.identity_provider.broker': 'outside-a'})
    _, out, _ = records(c, {}, ADMIN, Store(rows=[refused]))
    expect(p, 'a refused sign-in with no person is one row', len(out['rows']), 1)
    if out['rows']:
        row = out['rows'][0]
        expect(p, 'it names no person, and the page does not count it as a record it cannot read', (row['user'], row['conforming'], row['incomplete']), ('', True, ''))
        expect(p, 'and is the provider\'s sign-in, refused', (row['scope'], row['action'], row['outcome']), (IDP, 'idp.signin', 'failure'))
    expect(p, 'no unread record', out['counts']['unread'], 0)
    # The same event delivered twice counts once; the same event id of ANOTHER realm is another event.
    twice = [idp_rec(B, 'idp.signin', 'failure', 'r1', H1, WEB, ev='dup-1'), idp_rec(B, 'idp.signin', 'failure', 'r1', H1, WEB, ev='dup-1')]
    expect(p, 'the same record twice is one line', idp_lines(c, twice), [('r1', 'idp', 'failure')])
    _, out, _ = records(c, {}, ADMIN, Store(rows=twice))
    expect(p, 'and one in the count', out['rows'][0]['matched'], 1)
    other = [idp_rec(B, 'idp.signin', 'failure', 'r2', H1, WEB, realm='one', ev='dup-2'), idp_rec(B, 'idp.signin', 'failure', 'r2', H1, WEB, realm='two', ev='dup-2')]
    expect(p, 'the same id in two realms is two lines', idp_lines(c, other), [('r2', 'idp', 'failure')] * 2)
    # Nobody but a cluster-wide reader sees the provider's records: they have no namespace to be granted.
    for who in (TEAM_A, TEAM_AB):
        _, o, _ = records(c, {}, who, Store(rows=twice + other))
        expect(p, f'{who.name} sees none of them', o['rows'], [])
    return p


def sample_records(*numbers, hash_of=None):
    """The identity provider's example records (scripts/fixtures/idp-events, made-up people), as the table is read: each file's records,
    placed in the 24 hour window in the order and at the distances they have. `hash_of` adds a session hash to the records of the files named
    (the writer does not write one yet, so any hash is CONSTRUCTED here, never a sample)."""
    import datetime
    base = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
    out = []
    for n in numbers:
        path = [f for f in sorted(os.listdir(os.path.join(HERE, 'fixtures', 'idp-events'))) if f.startswith(f'{n:02d}-')][0]
        for r in json.load(open(os.path.join(HERE, 'fixtures', 'idp-events', path)))['records']:
            at = datetime.datetime.fromisoformat(r['timestamp'].replace('Z', '+00:00'))
            attrs = {k: (json.dumps(v) if isinstance(v, list) else v) for k, v in r['attributes'].items()}      # a list is stored as its JSON text (the map holds strings)
            if hash_of and n in hash_of:
                attrs['krateo.audit.identity_provider.session_sha256'] = hash_of[n]
            out.append({'ScopeName': IDP, 'Timestamp': NOW_MS - 20 * H + int((at - base).total_seconds() * 1000), 'TraceId': '', 'LogAttributes': attrs})
    return out


def authn_at(sample, seconds_after, h, client='example-portal', user='alice', outcome='success'):
    """A CONSTRUCTED platform sign-in `seconds_after` the first record of a sample, in the same session."""
    t = sample_records(sample)[0]['Timestamp'] + seconds_after * SEC
    r = authn_hashed(NOW_MS - t, user, h, client, outcome=outcome)
    return r


def sample_lines(c, rows, chart=None):
    _, out, _ = records(chart or c, {}, ADMIN, Store(rows=rows))
    return out['rows'], sorted((r['user'], 'idp' if r['scope'] == IDP else 'authn', r['action'], r['outcome']) for r in out['rows'])


def check_identity_provider_samples(c):
    """The provider's own example records, through the page. Records WITH a session hash are constructed (the writer does not write one yet)."""
    p = []
    HS = 'c3' * 32
    every = sample_records(*range(1, 29))
    rows, _ = sample_lines(c, every)
    expect(p, 'with no session hash on any record nothing is hidden: 21 records, one of them a repeat of another, so 20 lines... counted by event', len(rows), len({r['LogAttributes']['krateo.audit.source_event.id'] for r in every}))
    expect(p, 'every one reads as complete (a refused sign-in of a name nobody has, a reset nobody signed in to ask for and a refused registration name no person)', [r['action'] for r in rows if not r['conforming']], [])
    by_ev = {r['LogAttributes']['krateo.audit.source_event.id'][-2:]: r for r in every}
    # who is named: nobody for an unknown name; nobody for a reset (the account is the affected one, never the one who did it)
    named = {r['action'] + ':' + r['outcome']: r['user'] for r in rows}
    expect(p, 'a refused sign-in of a name nobody has names nobody', [r['user'] for r in rows if r['action'] == 'idp.signin' and r['outcome'] == 'denied' and r['code'] == '' and r['user'] == ''], [''])
    reset = [r for r in rows if r['action'] == 'idp.account.reset_requested']
    expect(p, 'a password reset names no person as the one who did it', [(r['user'], r['incomplete']) for r in reset], [('', '')])
    # file 05: one event written twice is one line
    rows, got = sample_lines(c, sample_records(5))
    expect(p, 'file 05: the same event written twice is one line', len(rows), 1)
    # THE JOIN, with a hash constructed on both sides. 01 + 05 (the same event twice) and a platform line 20 s later; 17 is the same session again 4 minutes after 01.
    base = sample_records(1, 5, 17, hash_of={1: HS, 5: HS, 17: HS})
    _, got = sample_lines(c, base + [authn_at(1, 20, HS)])
    expect(p, 'files 01, 05: the portal sign-in is the platform\'s line, so the provider\'s (written twice) goes; file 17, 4 minutes after the platform line, stays',
           got, [('alice', 'authn', 'authn.login.oidc', 'success'), ('alice', 'idp', 'idp.signin', 'success')])
    # a platform line 59 s BEFORE 17 would hide it (inside the minute); the sample's real distance is 3 min 40 s
    # file 02: another application of the same session is not joined, nor is 01 hidden by a platform line of the other client
    _, got = sample_lines(c, sample_records(1, 2, hash_of={1: HS, 2: HS}) + [authn_at(1, 20, HS)])
    expect(p, 'files 01 and 02: the other application keeps its line', got, [('alice', 'authn', 'authn.login.oidc', 'success'), ('alice', 'idp', 'idp.signin', 'success')])
    # file 18: no session, never hidden, even with a platform line of another hash a moment later
    _, got = sample_lines(c, sample_records(18) + [authn_at(18, 20, HS)])
    expect(p, 'file 18: a sign-in with no session is never hidden', sorted(g[1] for g in got), ['authn', 'idp'])
    # files 19 and 20 (your rule): the failure always stays; the success goes only with a matching platform success
    pair = sample_records(19, 20, hash_of={19: HS, 20: HS})
    _, got = sample_lines(c, pair)
    expect(p, 'files 19 and 20 with no platform record: both stay', got, [('alice', 'idp', 'idp.signin', 'failure'), ('alice', 'idp', 'idp.signin', 'success')])
    _, got = sample_lines(c, pair + [authn_at(20, 20, HS)])
    expect(p, 'files 19 and 20 with a matching platform success: the failure stays, the success goes', got, [('alice', 'authn', 'authn.login.oidc', 'success'), ('alice', 'idp', 'idp.signin', 'failure')])
    # CONTROL: the rule without the provider-outcome condition hides the failure too, so this case fails it
    wide = with_text(("act = 'idp.signin' AND oc = 'success') AS is_idp", "act = 'idp.signin') AS is_idp"), ("{{ include \"audit.attr.outcome\" . }} != 'success' OR LogAttributes['krateo.audit.identity_provider.session_sha256'] = ''", "0 OR LogAttributes['krateo.audit.identity_provider.session_sha256'] = ''"))
    _, got = sample_lines(c, pair + [authn_at(20, 20, HS)], chart=wide)
    expect(p, 'CONTROL: without the outcome condition file 19 would go too', got != sorted([('alice', 'authn', 'authn.login.oidc', 'success'), ('alice', 'idp', 'idp.signin', 'failure')]), True)
    # CONTROL for 17: a window that looked 4 minutes back would hide it
    wide = with_text(("i.1 - 60000", "i.1 - 300000"))
    _, got = sample_lines(c, base + [authn_at(1, 20, HS)], chart=wide)
    expect(p, 'CONTROL: a window of five minutes before would hide file 17', len(got) == 1, True)
    # who sees them: no wider than the platform's sign-ins. A reader of one namespace sees neither; a reader of the platform namespace sees the platform's, not these (no namespace).
    plat = Caller('p.reader', [('list', 'audit.krateo.io', 'auditrecords', 'krateo-system')])
    _, o, _ = records(c, {}, plat, Store(rows=every + [authn_at(1, 20, HS)]))
    expect(p, 'a reader of the platform namespace sees the platform sign-in and no provider line', sorted({r['scope'] for r in o['rows']}), [AUTHN])
    _, o, _ = records(c, {}, TEAM_A, Store(rows=every))
    expect(p, 'a tenant sees no provider line', o['rows'], [])
    return p


TIMEOUT = {'kind': 'Status', 'code': 504, 'reason': 'GatewayTimeout', 'message': 'the read timed out'}
# Measured on ClickHouse 26.10.3: status 408, X-ClickHouse-Exception-Code 159, this body.
CH_TIMEOUT_TEXT = 'Code: 159. DB::Exception: Timeout exceeded: elapsed 2014.934 ms, maximum: 2000.000 ms. (TIMEOUT_EXCEEDED) (version 26.10.3.7 (official build))'
CH_TIMEOUT_408 = {'kind': 'Status', 'code': 408, 'message': CH_TIMEOUT_TEXT}
SNOWPLOW_504 = {'kind': 'Status', 'code': 504, 'reason': 'GatewayTimeout', 'message': 'the page budget of 10 seconds was used up'}      # snowplow's own limit
BROKE_OFF_422 = {'kind': 'Status', 'code': 422, 'reason': 'UnprocessableEntity', 'message': 'the body broke off'}                            # a body cut after its first bytes
UNAVAILABLE = {'kind': 'Status', 'code': 503, 'reason': 'ServiceUnavailable', 'message': 'dial tcp: connection refused'}


def with_records_text(*changes):
    """The chart with sentences of restaction.audit-records.yaml changed ((old, new) pairs): the old rule, restored, must fail the case that pins the new one."""
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'audit-page')
        shutil.copytree(CHART, staged)
        path = os.path.join(staged, 'templates', 'restaction.audit-records.yaml')
        text = open(path, encoding='utf-8').read()
        for old, new in changes:
            assert text.count(old) == 1, f'the control text appears {text.count(old)} times: {old[:60]}'
            text = text.replace(old, new)
        open(path, 'w', encoding='utf-8').write(text)
        return render(chart=staged)


def too_many_view(c, extras, broken):
    """What the page shows when the stages in `broken` fail: the records' answer, the list card's children, the note, the button."""
    _, out, _ = records_all(c, extras, ADMIN, broken=broken)
    items = [i.get('resourceRefId') for i in tbi.resolved_widget(c, 'Card', 'audit-list-card', out, extras, 'list card')['spec']['widgetData']['items']]
    empty = tbi.resolved_widget(c, 'Paragraph', 'audit-empty', out, extras, 'empty')['spec']['widgetData']
    btn = tbi.resolved_widget(c, 'Button', 'audit-shorter-range', out, extras, 'shorter')['spec']['widgetData']
    figures = [(x['title'], x['value'], x['tone']) for x in out['stats']]
    return out, items, empty, btn, figures


def check_period_too_many(c):
    """A period whose rows time out says so in place of the list and offers the next shorter period; the figures follow their own source; any other failure keeps its sentence."""
    p = []
    ex30 = {'range': '30d', 'auditOutcome': 'failure'}
    out, items, empty, btn, figures = too_many_view(c, ex30, {'rows': TIMEOUT})
    expect(p, 'rows time out: a note in place of the list, a button after it', (out['rows'], out['tooMany'], 'audit-empty' in items, 'audit-shorter-range' in items), ([], True, True, True))
    expect(p, 'the shorter period is the lesser action: an outlined button, never a second filled one in the card', btn.get('type'), 'default')
    expect(p, 'rows time out: the sentence (keyed, with its second half)', (out['emptyKey'], out['empty'], empty['textKey']),
           ('app.audit.note.too-many', 'This period holds too many records to show at once. Choose a shorter period.', 'app.audit.note.too-many'))
    expect(p, 'rows time out: the note is a warning', empty['type'], 'warning')
    expect(p, 'rows time out: the figures from the summary stay', [f for f in figures if f[0] == 'Records'], [('Records', '2', 'records')])
    expect(p, 'rows time out: the row-count check is left unanswered', out['check'], None)
    expect(p, 'rows time out: 30 days to 7 days, every other filter kept', (out['shorterRange'], btn['labelKey'], btn['label']), ('7d', 'app.audit.note.show-7d', 'Show the last 7 days'))
    route = btn['actions']['navigate'][0]['path']
    expect(p, 'rows time out: the button writes the route with range 7d and the outcome filter', ('range=7d' in route, 'auditOutcome=failure' in route, 'range=30d' in route), (True, True, False))
    for rng, want, key in (('7d', '24h', 'show-24h'), ('24h', '1h', 'show-1h')):
        o, it, em, b, _ = too_many_view(c, {'range': rng}, {'rows': TIMEOUT})
        expect(p, f'{rng}: the next shorter is {want}', (o['shorterRange'], b['labelKey'], f'range={want}' in b['actions']['navigate'][0]['path'], 'audit-shorter-range' in it),
               (want, f'app.audit.note.{key}', True, True))
    o, it, em, b, _ = too_many_view(c, {'range': '1h'}, {'rows': TIMEOUT})
    expect(p, '1h: no button, the sentence that advises the search or a filter', (o['tooMany'], o['shorterRange'], 'audit-shorter-range' in it, o['emptyKey'], o['empty']),
           (True, '', False, 'app.audit.note.too-many-shortest', 'This period contains too many records to show together. Narrow the list with the search or a filter.'))
    o, it, em, b, fg = too_many_view(c, {'range': '30d'}, {'summary': TIMEOUT})
    expect(p, 'summary alone times out: the list stays, the figures it feeds say so, the others stand', (len(o['rows']) > 0, o['tooMany'], 'audit-shorter-range' in it,
           [f[1] for f in fg if f[0] == 'Records'], [f[2] for f in fg if f[0] == 'Success']), (True, False, False, [''], ['success']))
    o, it, em, b, fg = too_many_view(c, {'range': '30d'}, {'rows': TIMEOUT, 'summary': TIMEOUT})
    expect(p, 'both time out: the note about too many, the figures from the summary unread', (o['tooMany'], [f[1] for f in fg if f[0] == 'Records'], 'audit-shorter-range' in it), (True, [''], True))
    o, it, em, b, fg = too_many_view(c, {'range': '30d'}, {'rows': UNAVAILABLE})
    expect(p, 'rows fail another way: today\'s sentence, no button, the summary figures stand', (o['tooMany'], o['emptyKey'], 'audit-shorter-range' in it, [f[1] for f in fg if f[0] == 'Records']),
           (False, 'app.audit.note.unreadable', False, ['12']))
    for label, err in (('code 408 with the measured text', CH_TIMEOUT_408), ('the measured text only (no code)', CH_TIMEOUT_TEXT)):
        o, it, em, b, fg = too_many_view(c, {'range': '30d'}, {'rows': err})
        expect(p, f'ClickHouse\'s own timeout, {label}: too many', (o['tooMany'], o['emptyKey'], 'audit-shorter-range' in it), (True, 'app.audit.note.too-many', True))
    for label, err, want in (('snowplow\'s own 504', SNOWPLOW_504, True), ('a body that broke off (422)', BROKE_OFF_422, False)):
        o, it, em, b, fg = too_many_view(c, {'range': '30d'}, {'rows': err})
        expect(p, f'{label}: {"the note about too many and the shorter period" if want else "the general sentence, no button"}; the summary figures stay',
               (o['tooMany'], o['emptyKey'], 'audit-shorter-range' in it, [f[1] for f in fg if f[0] == 'Records']),
               (want, 'app.audit.note.too-many' if want else 'app.audit.note.unreadable', want, ['12']))
    for label, body in (('a string', 'Code: 159. __exception__'), ('an answer without rows', {}), ('rows that are not a list', {'data': 'broken'})):
        o, it, em, b, fg = too_many_view(c, {'range': '30d'}, {'rows': Answer(body)})
        expect(p, f'the rows answer is {label} and no error was recorded: could not be read, never an empty list',
               (o['rowsFailed'], o['failed'], o['tooMany'], o['emptyKey'], o['emptyWarn'], o['check']), (True, True, False, 'app.audit.note.unreadable', True, None))
        expect(p, f'the rows answer is {label}: the figures from the summary stay', [f[1] for f in fg if f[0] == 'Records'], ['12'])
    o, it, em, b, fg = too_many_view(c, {'range': '30d'}, {'rows': None})
    expect(p, 'rows fail with no detail: today\'s sentence', (o['tooMany'], o['emptyKey']), (False, 'app.audit.note.unreadable'))
    o, it, em, b, fg = too_many_view(c, {'range': '30d'}, {})
    expect(p, 'nothing fails: no note about too many, no button', (o['tooMany'], o['shorterRange'], 'audit-shorter-range' in it, len(o['rows']) > 0), (False, '', False, True))
    # Controls: the old rule (one failure flag for everything) and a page that never names a timeout must both fail the first case.
    old = with_records_text(('| ($queried and (.summaryError != null or $s == null)) as $summaryFailed', '| ($queried and (.rowsError != null or .summaryError != null or $s == null)) as $summaryFailed'))
    _, _, _, _, fg_old = too_many_view(old, ex30, {'rows': TIMEOUT})
    expect(p, 'control: with one failure flag, a rows timeout takes the summary figures with it (the figures case above would fail)', [f[1] for f in fg_old if f[0] == 'Records'], [''])
    blind = with_records_text(('((.rowsError | readCauseKind) == "timeout")', 'false'))
    o_b, _, _, _, _ = too_many_view(blind, ex30, {'rows': TIMEOUT})
    expect(p, 'control: a page that does not recognise a timeout shows no note about too many (the note case above would fail)', o_b['tooMany'], False)
    return p


def check_unreadable_answers(c):
    """An answer the page cannot read is "could not be read", never an empty list: a rows body that broke off after its first bytes, a string, nothing, rows that are
    not a list; the figures follow their own read, so a good summary still shows its figures when the rows failed, and a failed summary leaves the list."""
    p = []
    ex = {'range': '30d'}

    def view(chart, broken):
        _, out, _ = records_all(chart, ex, ADMIN, broken=broken)
        return out, [(x['title'], x['value'], x['tone']) for x in out['stats']]
    for label, body in (('a string (a body that broke off)', 'Code: 159. __exception__'), ('an answer without rows', {}), ('rows that are not a list', {'data': 'broken'})):
        o, fg = view(c, {'rows': Answer(body)})
        expect(p, f'the rows answer is {label} and no error was recorded: could not be read, never an empty list',
               (o['rowsFailed'], o['failed'], o['emptyKey'], o['emptyWarn'], o['check']), (True, True, 'app.audit.note.unreadable', True, None))
        expect(p, f'the rows answer is {label}: the figures from the summary stay', [f[1] for f in fg if f[0] == 'Records'], ['12'])
    o, fg = view(c, {'rows': UNAVAILABLE})
    expect(p, 'rows fail with an error recorded: the same sentence, the summary figures stand', (o['rowsFailed'], o['emptyKey'], [f[1] for f in fg if f[0] == 'Records']), (True, 'app.audit.note.unreadable', ['12']))
    o, fg = view(c, {'summary': UNAVAILABLE})
    expect(p, 'the summary alone fails: the list stays, the figures it feeds say so, the outcome figures stand', (o['rowsFailed'], o['summaryFailed'], len(o['rows']) > 0,
           [f[1] for f in fg if f[0] == 'Records'], [f[2] for f in fg if f[0] == 'Success']), (False, True, True, [''], ['success']))
    o, fg = view(c, {'summary': Answer({'data': 'broken'})})
    expect(p, 'a summary that is not a list is the same: unread, not zero', (o['summaryFailed'], [f[1] for f in fg if f[0] == 'Records']), (True, ['']))
    o, fg = view(c, {})
    expect(p, 'nothing fails: nothing is unreadable', (o['rowsFailed'], o['summaryFailed'], o['failed'], len(o['rows']) > 0), (False, False, False, True))
    # CONTROLS: the chart as it was (an answer that is not an object or has no list is "no rows"; one failure flag for everything) must fail the cases above.
    old = with_records_text(('| ($queried and (.rowsError != null or ((.rows | type) != "object") or ((.rows.data | type) != "array"))) as $rowsFailed', '| ($queried and .rowsError != null) as $rowsFailed'))
    o_old, _ = view(old, {'rows': Answer('Code: 159. __exception__')})
    expect(p, 'control: without the rule a body that broke off is not recognised as unreadable (the case above would fail)', (o_old['rowsFailed'], o_old['emptyKey'] == 'app.audit.note.unreadable'), (False, False))
    one = with_records_text(('| ($queried and (.summaryError != null or $s == null)) as $summaryFailed', '| ($queried and (.rowsError != null or .summaryError != null or $s == null)) as $summaryFailed'))
    _, fg_old = view(one, {'rows': UNAVAILABLE})
    expect(p, 'control: with one failure flag, a rows failure takes the summary figures with it', [f[1] for f in fg_old if f[0] == 'Records'], [''])
    return p


def check_identity_provider_all_samples(c):
    """All 28 of the provider's example records through the page: every one has its own word (never a raw name, never "Unknown"), a keyed outcome, the person it
    names (nobody for a refused sign-in of an unknown name, a reset, a refused registration), and a refusal's reason in a sentence; a record that proves nothing about
    a replaced link says nothing about one."""
    p = []
    every = sample_records(*range(1, 29))
    _, out, _ = records(c, {}, ADMIN, Store(rows=every))
    rows = out['rows']
    expect(p, 'one line per event (file 05 is written twice)', len(rows), len({r['LogAttributes']['krateo.audit.source_event.id'] for r in every}))
    refused_reg = [r for r in rows if r['action'] == 'idp.account.created' and r['outcome'] in ('denied', 'failure')]
    expect(p, 'every one reads as complete, a refused registration too (it names nobody)', sorted((r['action'], r['outcome']) for r in rows if not r['conforming']),
           [])
    expect(p, 'the two refused registrations are there to be read as complete', len(refused_reg), 2)
    t = table(c, out, {}, 'audit-records (all samples)')
    cs = [cells(r) for r in t]
    expect(p, 'every action is a word with its catalog key, not a raw name',
           sorted({(x['action']['stringValue'], x['action'].get('stringValueKey')) for x in cs}),
           sorted({(w, 'app.audit.action.' + k) for w, k in (('Sign-in to an application', 'idp-signin'), ('Sign-out from an application', 'idp-signout'), ('Sign-in method set', 'idp-credential-set'),
                    ('Sign-in method removed', 'idp-credential-removed'), ('Password reset requested', 'idp-reset-requested'), ('Email address changed', 'idp-email-changed'),
                    ('Email address verified', 'idp-email-verified'), ('Profile changed', 'idp-profile-changed'), ('Set-up link used', 'idp-setup-link-used'),
                    ('Linking an outside sign-in', 'idp-provider-linked'), ('Outside sign-in removed', 'idp-provider-unlinked'), ('Account creation', 'idp-account-created'))}))
    expect(p, 'every outcome is a keyed word', [x['outcome']['stringValue'] for x in cs if not x['outcome'].get('stringValueKey')], [])
    expect(p, 'no cell shows "Unknown" or a raw dotted name', [v for x in cs for v in (x['action']['stringValue'], x['outcome']['stringValue']) if v.lower().startswith('unknown') or re.match(r'^idp\.', v)], [])
    by = {}
    for r in rows:
        by.setdefault((r['action'], r['outcome']), []).append(r)
    expect(p, 'the links: linked and its failure, unlinked (replaced and by the person)', {k: len(v) for k, v in by.items() if 'provider_' in k[0]},
           {('idp.account.provider_linked', 'success'): 1, ('idp.account.provider_linked', 'failure'): 1, ('idp.account.provider_unlinked', 'success'): 2})
    expect(p, 'accounts created: through an outside provider, by self-registration, and two refusals',
           sorted((k[1], len(v)) for k, v in by.items() if k[0] == 'idp.account.created'), [('denied', 1), ('failure', 1), ('success', 2)])
    created_refused = [r for r in rows if r['action'] == 'idp.account.created' and r['outcome'] in ('denied', 'failure')]
    expect(p, 'a refused registration names nobody and is not counted as lacking its user', [(r['user'], r['incomplete']) for r in created_refused], [('', '')] * 2)
    # CONTROL for `incomplete`: the row's own rule (restaction.audit-records.yaml, $noPerson) without the account-creation clause counts a refused registration as lacking its user.
    clause = ' or (.action == \\"idp.account.created\\" and (.outcome | IN(\\"failure\\", \\"denied\\")))'
    old_chart = with_records_text((clause, ''))
    _, oo, _ = records(old_chart, {}, ADMIN, Store(rows=sample_records(*range(1, 29))))
    expect(p, 'CONTROL: without the clause in the row rule a refused registration is counted as lacking its user',
           sorted(r['incomplete'] for r in oo['rows'] if r['action'] == 'idp.account.created' and r['outcome'] in ('denied', 'failure')), ['user', 'user'])
    created_ok = [r for r in rows if r['action'] == 'idp.account.created' and r['outcome'] == 'success']
    expect(p, 'a created account names the person', sorted(r['user'] for r in created_ok), ['alice', 'alice'])

    def reason_of(row):
        extras = {'recTime': '2026-12-01 10:00:00', 'recUser': row['user'] or '—', 'recAction': row['action'], 'recRawAction': row['action'], 'recOutcome': row['outcome'],
                  'recDenial': row['denial'], 'recIdpClient': row['idpClient'], 'recIdpCred': row['idpCred'], 'recIdpFields': row['idpFields'],
                  'recIdpBroker': row['idpBroker'], 'recIdpAccount': row['idpAccount']}
        d = drawer(c, extras, ADMIN)
        return d['reason'], {f['label']: f['value'] for f in d['facts']}
    refused = {r['denial']: r for r in rows if r['denial']}
    for code, key in (('session_expired', 'session-expired'), ('registration_disabled', 'registration-disabled'), ('email_in_use', 'email-in-use')):
        expect(p, f'{code}: a sentence of its own, not the general one', reason_of(refused[code])[0]['key'], f'app.audit.drawer.reason-denial-{key}')
    expect(p, 'every refusal in the samples has a sentence of its own', sorted(c for c in refused if reason_of(refused[c])[0]['key'] == 'app.audit.drawer.reason-denial-unknown'), [])
    # a replaced link and a link removed by the person read the same: nothing in what the page reads tells them apart, so the page says nothing about it
    two = by[('idp.account.provider_unlinked', 'success')]
    expect(p, 'the two removed links read alike (the page does not guess that one was replaced)', len({(r['action'], r['outcome'], r['idpBroker'], r['user']) for r in two}), 1)
    # CONTROL: without the word for a created account the action would show its raw name
    raw = with_text(('"idp.account.created": "Account creation"', '"idp.account.created_x": "Account creation"'))
    _, ro, _ = records(raw, {}, ADMIN, Store(rows=every))
    raw_t = table(raw, ro, {}, 'audit-records (control)')
    keys = [cells(x)['action'].get('stringValueKey') for r, x in zip(ro['rows'], raw_t) if r['action'] == 'idp.account.created']
    expect(p, 'CONTROL: without the word a created account has no keyed action (the keyed-words check above would fail)', (bool(keys), any(keys)), (True, False))
    return p


def check_identity_provider_cards(c):
    """A provider record's card names the application on the line where other cards name the resource; no application in the record, no line;
    the platform's own cards keep their resource line."""
    p = []
    every = sample_records(*range(1, 29)) + AUDIT + [idp_rec(5 * H, 'idp.email_verified', 'success', 'alice', ev='no-app-1')]      # one that names no application
    _, out, _ = records(c, {}, ADMIN, Store(rows=every))
    rows = out['rows']
    cards = wd(c, 'Listy', 'audit-cards', out)['dataSource']
    expect(p, 'one card per record', len(cards), len(rows))
    idp = [(r, k) for r, k in zip(rows, cards) if r['scope'] == IDP]
    account_line = lambda r: not r['user'] and r['idpAccount']          # nobody acting, an account named: that line takes the place of the application's
    withapp = [(r, k) for r, k in idp if r['idpClient'] and not account_line(r)]
    without = [(r, k) for r, k in idp if not r['idpClient']]
    expect(p, 'the samples hold records with and without an application', bool(withapp) and bool(without), True)
    expect(p, 'with an application: "Application: id", keyed with the id as its parameter',
           sorted({(k['resourceShown'], k['resourceKey'], json.dumps(k['resourceParams'], sort_keys=True)) for r, k in withapp}),
           sorted({(f"Application: {r['idpClient']}", 'app.audit.cards.application', json.dumps({'application': r['idpClient']}, sort_keys=True)) for r, k in withapp}))
    expect(p, 'with none: no line at all, and no key', sorted({(k['resourceShown'], k['resourceKey']) for r, k in without}), [('', '')])
    others = [(r, k) for r, k in zip(rows, cards) if r['scope'] != IDP and r['resource']]
    expect(p, 'the platform\'s cards keep the resource line', [k['resourceShown'] for r, k in others if k['resourceKey'] == 'app.audit.cards.application'], [])
    # THE TITLE of an identity-provider card is the action's word with its key, never "<word> <person>" (that has no key, so an Italian page would show English):
    # the person is in the user chip, and a record nobody acted on (a reset asked from outside) names the account on the line instead.
    every28 = sample_records(*range(1, 29))
    _, o28, _ = records(c, {}, ADMIN, Store(rows=every28))
    k28 = wd(c, 'Listy', 'audit-cards', o28)['dataSource']
    pairs = [(r, k) for r, k in zip(o28['rows'], k28) if r['scope'] == IDP]
    def bad_titles(cards_of):
        return [(k['title'], k['titleKey']) for r, k in cards_of if not k['titleKey'].startswith('app.audit.action.idp-') or any(n and n in k['title'] for n in (r['user'], r['idpAccount']))]
    expect(p, 'all 28 samples: the title is the action word with the key of that word, no person after it', bad_titles(pairs), [])
    expect(p, 'every card of a sample names whom it is about: by the user chip, or (nobody acting) by the account line',
           [(r['action'], r['user'], r['idpAccount'], k['user'], k['resourceShown']) for r, k in pairs if account_line(r) and f"Account: {r['idpAccount']}" != k['resourceShown']], [])
    expect(p, 'and where somebody acted, the one acting is the one affected (the card names no second person)', [(r['action'], r['user'], r['idpAccount']) for r, k in pairs if r['user'] and r['idpAccount'] and r['user'] != r['idpAccount']], [])
    expect(p, 'a record nobody acted on shows "Account: <name>" with its key and parameter', sorted({(k['resourceShown'], k['resourceKey'], json.dumps(k['resourceParams'])) for r, k in pairs if not r['user'] and r['idpAccount']}),
           [('Account: alice', 'app.audit.cards.account', '{"account": "alice"}')])
    # Control: without the rule (an application is never named) the same records give no line, so the expectation above must fail.
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'audit-page')
        shutil.copytree(CHART, staged)
        path = os.path.join(staged, 'templates', 'listy.audit-cards.yaml')
        text = open(path, encoding='utf-8').read()
        assert text.count('if $app != "" and auditResource == "—"') == 1
        open(path, 'w', encoding='utf-8').write(text.replace('if $app != "" and auditResource == "—"', 'if false'))
        broken = render(chart=staged)
    _, bout, _ = records(broken, {}, ADMIN, Store(rows=every))
    bcards = wd(broken, 'Listy', 'audit-cards', bout)['dataSource']
    expect(p, 'control: without the rule no card names an application (the test above would fail)',
           [k['resourceKey'] for r, k in zip(bout['rows'], bcards) if k['resourceKey'] == 'app.audit.cards.application'], [])
    with tempfile.TemporaryDirectory() as tmp:                         # CONTROL: the old title (the person after the word, no key for the whole) is what the test above refuses
        staged = os.path.join(tmp, 'audit-page')
        shutil.copytree(CHART, staged)
        path = os.path.join(staged, 'templates', 'listy.audit-cards.yaml')
        text = open(path, encoding='utf-8').read()
        marker = '(if .scope == "{{ include "audit.scope.idp" . }}" or auditNobody then "" elif auditTarget'
        assert text.count(marker) == 1
        open(path, 'w', encoding='utf-8').write(text.replace(marker, '(if false then "" elif auditTarget'))
        old_titles = render(chart=staged)
    _, oo, _ = records(old_titles, {}, ADMIN, Store(rows=every28))
    ok = wd(old_titles, 'Listy', 'audit-cards', oo)['dataSource']
    expect(p, 'control: with the old title the same records name the person after the word (the test above would fail)', bool(bad_titles([(r, k) for r, k in zip(oo['rows'], ok) if r['scope'] == IDP])), True)
    expect(p, 'control: and the same records have cards that do, with the rule', bool([k for k in cards if k['resourceKey'] == 'app.audit.cards.application']), True)
    return p


def with_file(rel, old, new):
    """The chart with one sentence of one template changed: a control for a rule that lives in a template other than _audit.tpl."""
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'audit-page')
        shutil.copytree(CHART, staged)
        path = os.path.join(staged, 'templates', rel)
        text = open(path, encoding='utf-8').read()
        assert text.count(old) == 1, f'the control text appears {text.count(old)} times in {rel}: {old[:60]}'
        open(path, 'w', encoding='utf-8').write(text.replace(old, new))
        return render(chart=staged)


def check_identity_table_to_drawer(c):
    """From the table row to the drawer, for the provider's example records: the Action line is the word the row shows (the technical name stays in the
    copied text only), and Resource, Name and Namespace are left out of a record that has no Kubernetes object; a record that has one keeps them, with
    "—" where a value is missing. The table folds every column but the time under it on a phone."""
    p = []
    every = sample_records(*range(1, 29))

    def lines(chart):
        _, out, _ = records(chart, {}, ADMIN, Store(rows=every))
        rows = table(chart, out, {}, 'audit-records (identity, table to drawer)')
        res = []
        for r in rows:
            x = cells(r)
            if not x['rawAction']['stringValue'].startswith('idp.'):
                continue
            extras = {'recTime': x['time']['stringValue'], 'recUser': x['user']['stringValue'], 'recAction': x['action']['stringValue'], 'recRawAction': x['rawAction']['stringValue'],
                      'recResource': x['resource']['stringValue'], 'recName': x['name']['stringValue'], 'recNamespace': x['namespace']['stringValue'],
                      'recOutcome': x['outcome']['stringValue']}
            d = drawer(chart, extras, ADMIN)
            res.append((x['rawAction']['stringValue'], x['action']['stringValue'], d))
        return res
    got = lines(c)
    expect(p, 'every one of the 28 samples reaches the drawer through its table row', len(got) > 0, True)
    expect(p, 'the Action line is the word the row shows, never the technical name', sorted({(raw, [f['value'] for f in d['facts'] if f['label'] == 'Action'][0]) for raw, word, d in got if 'Action' in [f['label'] for f in d['facts']]}),
           sorted({(raw, word) for raw, word, d in got}))
    expect(p, 'no Action line in an identity drawer carries a name that begins idp.', [raw for raw, word, d in got if any(f['label'] == 'Action' and 'idp.' in f['value'] for f in d['facts'])], [])
    expect(p, 'the copied text carries the Action word as the drawer shows it (the technical name is not needed there)', [raw for raw, word, d in got if 'Action: ' + word not in d['copyText']], [])
    expect(p, 'no Resource, Name or Namespace line in an identity drawer', sorted({f['label'] for raw, word, d in got for f in d['facts'] if f['label'] in ('Resource', 'Name', 'Namespace')}), [])
    # a record that should have an object keeps the three lines, with a dash for what is missing
    _, kout, _ = records(c, {}, ADMIN)
    ksample = [r for r in table(c, kout, {}, 'audit-records (kubernetes)') if not cells(r)['rawAction']['stringValue'].startswith('idp.')][0]
    kd = drawer(c, {'recTime': 't', 'recUser': 'u', 'recAction': 'Create', 'recRawAction': 'create', 'recResource': '', 'recName': '—', 'recNamespace': '—'}, ADMIN)
    expect(p, 'a record with no object but not an identity event keeps Resource, Name and Namespace, with the dash', sorted((f['label'], f['value']) for f in kd['facts'] if f['label'] in ('Resource', 'Name', 'Namespace')),
           [('Name', '—'), ('Namespace', '—'), ('Resource', '')])
    # the table folds Action, Object, Namespace, Outcome and Trace under the first column below 640 px; time and user stay
    cols = tbi.resolved_widget(c, 'Table', 'audit-records', kout, {}, 'audit-records (columns)')['spec']['widgetData']['columns']
    expect(p, 'every column but the time folds below 640 px, in the order they read under it: user first, then action, object, namespace, outcome, trace',
           [x['valueKey'] for x in cols if x.get('stackBelow') == 640], ['user', 'action', 'object', 'namespace', 'outcome', 'trace'])
    expect(p, 'the time is the column that stays (the first one, never folded)', [(x['valueKey'], x.get('stackBelow')) for x in cols[:1]], [('time', None)])
    # CONTROLS: without the rules the same checks are red
    old_rule = '    | (s("recRawAction") | startswith("idp.")) as $noObject\n'
    cc = with_file('restaction.audit-record.yaml', old_rule, '    | false as $noObject\n')
    kept = sorted({f['label'] for raw, word, d in lines(cc) for f in d['facts'] if f['label'] in ('Resource', 'Name', 'Namespace')})
    expect(p, 'CONTROL: without the rule an identity drawer shows Resource, Name and Namespace', kept, ['Name', 'Namespace', 'Resource'])
    cs = with_file('table.audit-records.yaml', '    - valueKey: outcome\n      title: Outcome\n      titleKey: app.audit.table.column-outcome\n      sizeToContent: true\n      stackBelow: 640\n',
                   '    - valueKey: outcome\n      title: Outcome\n      titleKey: app.audit.table.column-outcome\n      sizeToContent: true\n')
    cols2 = tbi.resolved_widget(cs, 'Table', 'audit-records', kout, {}, 'audit-records (columns, control)')['spec']['widgetData']['columns']
    expect(p, 'CONTROL: a column left out of the fold is caught', [x['valueKey'] for x in cols2 if x.get('stackBelow')], ['user', 'action', 'object', 'namespace', 'trace'])
    return p


def check_identity_provider_drawer(c):
    """The drawer of the provider's example records: the application, the kind of sign-in method, the changed fields, the outside provider and
    the account, as plain text; a refusal's code in a sentence, a code with no sentence in the general one with the code itself."""
    p = []
    every = sample_records(*range(1, 29))
    rows, _ = sample_lines(c, every)
    by = {(r['action'], r['outcome'], r['user']): r for r in rows}
    one = lambda action, outcome=None: [r for r in rows if r['action'] == action and (outcome is None or r['outcome'] == outcome)][0]

    def facts_of(row):
        extras = {'recTime': '2026-12-01 10:00:00', 'recUser': row['user'] or '—', 'recAction': row['action'], 'recRawAction': row['action'], 'recOutcome': row['outcome'],
                  'recDenial': row['denial'], 'recIdpClient': row['idpClient'], 'recIdpCred': row['idpCred'], 'recIdpFields': row['idpFields'],
                  'recIdpBroker': row['idpBroker'], 'recIdpAccount': row['idpAccount']}
        d = drawer(c, extras, ADMIN)
        shown = {}
        for f in d['facts']:                                           # one line per changed field: the lines of one label are read as a list
            shown[f['label']] = shown[f['label']] + ', ' + f['value'] if f['label'] in shown else f['value']
        return shown, d['reason']
    f, r = facts_of(one('idp.signin', 'success'))
    expect(p, 'a sign-in: the application is the client id, as written', f.get('Application'), 'example-portal')
    expect(p, 'a sign-in names no sign-in method, no changed fields, no outside provider, no account', [k for k in ('Sign-in method', 'Changed fields', 'Outside provider', 'Account') if k in f], [])
    f, _ = facts_of(one('idp.account.credential_set'))
    expect(p, 'a credential set: only its kind, and the account', (f.get('Sign-in method'), f.get('Account')), ('Code from an app', 'alice'))
    f, _ = facts_of(one('idp.account.profile_changed'))
    expect(p, 'a profile change: the names of the fields only', f.get('Changed fields'), 'First name')
    f, r = facts_of([x for x in rows if x['action'] == 'idp.signin' and x['outcome'] == 'failure' and x['idpBroker']][0])
    expect(p, 'a refused sign-in through an outside provider: the alias, and the code in a sentence', (f.get('Outside provider'), r['key']),
           ('corp', 'app.audit.drawer.reason-denial-federated-identity-account-exists'))
    f, r = facts_of(one('idp.account.reset_requested'))
    expect(p, 'a reset: the account is named, nobody did it', (f.get('Account'), f.get('User')), ('alice', '—'))
    for code, key in (('invalid_user_credentials', 'invalid-user-credentials'), ('user_not_found', 'user-not-found'), ('invalid_code', 'invalid-code'), ('expired_code', 'expired-code')):
        _, r = facts_of(dict(one('idp.signin', 'denied'), denial=code))
        expect(p, f'{code}: a sentence of its own', r['key'], f'app.audit.drawer.reason-denial-{key}')
    _, r = facts_of(dict(one('idp.signin', 'denied'), denial='invalid_user_credentials'))
    expect(p, 'invalid_user_credentials: the sentence covers a password, a code and a security key (the same code comes for all three)', r['text'], 'The password, the code or the security key was not accepted.')
    _, r = facts_of(dict(one('idp.signin', 'denied'), denial='something_new'))
    expect(p, 'a code nobody has written a sentence for: the general one, and the code as plain text', (r['key'], r['params']), ('app.audit.drawer.reason-denial-unknown', {'code': 'something_new'}))
    # THE FIVE COLUMNS, ONE BY ONE, ON ALL 28 SAMPLES: what each drawer SHOWS equals what its own record holds (compared as lists, so a value on the wrong record fails),
    # and each column is filled by at least one sample (a column no sample fills would be tested on nothing).
    labels = (('Application', 'krateo.audit.identity_provider.client_id'), ('Sign-in method', 'krateo.audit.credential.type'), ('Changed fields', 'krateo.audit.changed_fields'),
              ('Outside provider', 'krateo.audit.identity_provider.broker'), ('Account', 'krateo.audit.affected_user.name'))

    methods = {'otp': 'Code from an app', 'webauthn': 'Security key'}      # the two kinds the samples hold, as words
    fieldwords = {'firstName': 'First name', 'lastName': 'Last name', 'email': 'Email address', 'username': 'Username'}

    def own(a):
        return tuple((lab, ', '.join(fieldwords.get(x, x) for x in json.loads(a[k])) if k.endswith('changed_fields') else methods[a[k]] if k.endswith('credential.type') else a[k]) for lab, k in labels if a.get(k))
    sources = {r['LogAttributes']['krateo.audit.source_event.id']: own(r['LogAttributes']) for r in every}
    shown = [tuple((lab, facts_of(row)[0][lab]) for lab, _ in labels if lab in facts_of(row)[0]) for row in rows]
    expect(p, 'every drawer shows, per column, its own record\'s value and no row for a column the record leaves empty', sorted(shown), sorted(sources.values()))
    expect(p, 'the samples fill every one of the five columns (none goes untested)', sorted(lab for lab, _ in labels if not any(lab == l for t in sources.values() for l, _ in t)), [])
    expect(p, 'with more than one application and more than one kind of sign-in method among them', (len({v for t in sources.values() for l, v in t if l == 'Application'}) > 1, len({v for t in sources.values() for l, v in t if l == 'Sign-in method'}) > 1), (True, True))
    # CONTROL: a drawer that left one column out (here the account) would not equal its records
    expect(p, 'CONTROL: dropping a column from what is shown would be seen', sorted(tuple(x for x in t if x[0] != 'Account') for t in shown) != sorted(sources.values()), True)
    # MADE UP (no sample has them): all six kinds of sign-in method as words with their keys, a kind nobody knows, none at all, and three changed fields
    kinds = (('password', 'Password', 'password'), ('otp', 'Code from an app', 'otp'), ('webauthn', 'Security key', 'webauthn'), ('webauthn-passwordless', 'Passkey', 'passkey'),
             ('recovery-authn-codes', 'Recovery codes', 'recovery-codes'), ('other', 'Another sign-in method', 'other'), ('something-new', 'Another sign-in method', 'other'))
    made = [idp_rec((i + 1) * 60000, 'idp.account.credential_set', 'success', 'alice', ev=f'made-{i}', extra={'krateo.audit.credential.type': k}) for i, (k, _, _) in enumerate(kinds)]
    made.append(idp_rec(9 * 60000, 'idp.account.credential_set', 'success', 'alice', ev='made-none'))
    made.append(idp_rec(10 * 60000, 'idp.account.profile_changed', 'success', 'alice', ev='made-fields', extra={'krateo.audit.changed_fields': json.dumps(['firstName', 'lastName', 'email', 'username', 'department'])}))
    mrows, _ = sample_lines(c, made)

    def dfacts(row):
        extras = {'recTime': '2026-12-01 10:00:00', 'recUser': row['user'] or '—', 'recAction': row['action'], 'recRawAction': row['action'], 'recOutcome': row['outcome'],
                  'recDenial': row['denial'], 'recIdpClient': row['idpClient'], 'recIdpCred': row['idpCred'], 'recIdpFields': row['idpFields'],
                  'recIdpBroker': row['idpBroker'], 'recIdpAccount': row['idpAccount']}
        return {f['label']: f for f in drawer(c, extras, ADMIN)['facts']}, [f for f in drawer(c, extras, ADMIN)['facts'] if f['label'] == 'Changed fields']
    got = sorted((r['idpCred'], dfacts(r)[0].get('Sign-in method', {}).get('value'), dfacts(r)[0].get('Sign-in method', {}).get('valueKey')) for r in mrows if r['action'] == 'idp.account.credential_set')
    want = sorted([(k, w, 'app.audit.drawer.method-' + key) for k, w, key in kinds] + [('', None, None)])
    expect(p, 'every kind of sign-in method is a word with its key; a kind nobody knows is the general word, never raw; none at all, no line', got, want)
    lines = [dfacts(r)[1] for r in mrows if r['action'] == 'idp.account.profile_changed'][0]
    expect(p, 'changed fields: one line each, in order, a known one as a word with its key, an unknown one as written with no key',
           [(f['value'], f.get('valueKey')) for f in lines],
           [('First name', 'app.audit.drawer.changed-first-name'), ('Last name', 'app.audit.drawer.changed-last-name'), ('Email address', 'app.audit.drawer.changed-email'),
            ('Username', 'app.audit.drawer.changed-username'), ('department', None)])
    # what the table row carries: the same values, and nothing from the records of other writers
    ordinary = [r for r in records(c, {}, ADMIN)[1]['rows']]
    expect(p, 'a record of another writer carries none of them', [(r['idpClient'], r['idpCred'], r['idpFields'], r['idpBroker'], r['idpAccount']) for r in ordinary if (r['idpClient'] or r['idpCred'] or r['idpFields'] or r['idpBroker'] or r['idpAccount'])], [])
    return p


def check_access_review_scope(c):
    """access-review's revocations are in the population; a ClusterRoleBinding revoke has no namespace by design
    (conforming, not unread) and reaches only a cluster-wide reader; the row shows the krateo.action, the person
    losing access and the binding; and the search finds what is shown."""
    p = []
    ch = FakeClickHouse(rows=AUDIT + AR_ROWS)
    _, out, _ = records(c, {}, ADMIN, ch)
    got = [r for r in out['rows'] if r['scope'] == ACCESS_REVIEW]
    expect(p, 'admin sees the three revocations', sorted((r['namespace'], r['outcome']) for r in got),
           [('', 'success'), ('team-a', 'denied'), ('team-a', 'success')])
    expect(p, 'all three conform, the namespace-less one included', [r['conforming'] for r in got], [True] * 3)
    base = records(c, {}, ADMIN)[1]['counts']['unread']
    expect(p, 'access-review rows add nothing to the unread count', out['counts']['unread'], base)
    rows = table(c, out, {}, 'audit-records (access-review)')
    by = {cells(r)['name']['stringValue']: cells(r) for r in rows if RAWACT.get(cells(r)['action']['stringValue'], cells(r)['action']['stringValue']) == 'revoke.binding'}
    expect(p, 'Action is the krateo.action, never Delete, nor the dash of a denied one',
           sorted(RAWACT.get(cells(r)['action']['stringValue'], cells(r)['action']['stringValue']) for r in rows if cells(r)['user']['stringValue'] == AR_CTRL), ['revoke.binding'] * 3)
    expect(p, 'the target is the person and the binding, the actor the controller',
           (sorted(by), by['leaver · leaver-admin']['user']['stringValue'], by['leaver · leaver-admin']['namespace']['stringValue']),
           (['leaver · leaver-admin', 'leaver · leaver-edit', 'leaver · leaver-view'], AR_CTRL, '—'))
    for who, n in ((TEAM_A, 2), (TEAM_AB, 2)):
        _, o, _ = records(c, {}, who, FakeClickHouse(rows=AUDIT + AR_ROWS))
        expect(p, f'{who.name}: namespaced revocations only', sum(r['scope'] == ACCESS_REVIEW for r in o['rows']), n)
    sch = FakeClickHouse(rows=AUDIT + AR_ROWS)
    for q, n in (('revoke.binding', 3), ('leaver', 3), ('create', 0)):
        _, o, _ = records_all(c, {'q': q}, ADMIN, sch)
        expect(p, f'?q={q}: access-review rows by what they show', sum(r['scope'] == ACCESS_REVIEW for r in o['rows']), n)
    return p


def check_pam_scopes(c):
    """The privileged-access hop's pam.* records are in the population, show their krateo.action and need no namespace;
    authn's grant.exchange IS (from authn the page reads people's sign-ins, the step-up and the use of a privileged access: audit.authn.actions;
    token.exchange, the delegations, the username check and service-account sign-ins stay out);
    and every denial_reason those writers can write has a keyed sentence."""
    p = []
    rows = [rec(30 * 60 * 1000, '', 'ana', '', '', 'grant-1', 'success', 0, group='pam.krateo.io', kind='Grant',
                action='grant.exchange', scope=AUTHN, extra={'krateo.audit.pam.grant_id': 'grant-1', 'krateo.audit.approver.user.name': 'bob'}),
            rec(29 * 60 * 1000, '', 'ana', '', 'pods', 'shell', 'denied', 0, action='pam.stream', scope=PAM_HOP,
                extra={'krateo.audit.denial_reason': 'subresource_not_allowed'})]
    _, out, _ = records(c, {}, ADMIN, FakeClickHouse(rows=AUDIT + rows))
    got = {r['action']: r for r in out['rows'] if r['scope'] in (AUTHN, PAM_HOP)}
    expect(p, 'the hop and authn\'s grant.exchange reach the population', sorted(got), ['grant.exchange', 'pam.stream'])
    expect(p, 'both conform without a namespace', [got[k]['conforming'] for k in sorted(got)], [True, True])
    shown = table(c, out, {}, 'audit-records (pam)')
    expect(p, 'the Action is the krateo.action', sorted(RAWACT.get(cells(r)['action']['stringValue'], cells(r)['action']['stringValue']) for r in shown if cells(r)['user']['stringValue'] == 'ana'),
           ['grant.exchange', 'pam.stream'])
    # Rows as the two writers write them (audit v0.22.0): pam writes NO legacy `outcome` or k8s.resource.*; authn's grant.exchange
    # names the Grant as object_ref.name (resource grants, api_group breakglass.krateo.io) and has no pam.grant_id.
    def raw(scope, ago, attrs, ns=''):
        a = {'event.name': 'audit', 'k8s.namespace.name': ns, **attrs}
        return {'ScopeName': scope, 'Timestamp': NOW_MS - ago, 'TraceId': '', 'LogAttributes': {k: v for k, v in a.items() if v != ''} | {'krateo.audit.no_trace_context': 'true'}}
    ex = raw(AUTHN, 20 * 60 * 1000, {'user.name': 'ana', 'krateo.action': 'grant.exchange', 'http.request.method': 'POST', 'krateo.audit.outcome': 'success',
                                    'krateo.audit.object_ref.resource': 'grants', 'krateo.audit.object_ref.api_group': 'breakglass.krateo.io',
                                    'krateo.audit.object_ref.name': 'g-7', 'krateo.audit.approver.user.name': 'bob'})
    hop = raw(PAM_HOP, 19 * 60 * 1000, {'user.name': 'krateo:pam:user:ana', 'krateo.action': 'pam.stream', 'krateo.audit.outcome': 'denied',
                                       'krateo.audit.denial_reason': 'subresource_not_allowed', 'krateo.audit.pam.grant_id': 'g-7',
                                       'krateo.audit.object_ref.resource': 'pods', 'krateo.audit.object_ref.name': 'web-0',
                                       'krateo.audit.object_ref.subresource': 'exec', 'krateo.audit.incomplete': 'content_hash'}, ns='team-a')
    ch2 = FakeClickHouse(rows=[ex, hop])
    _, o2, _ = records(c, {}, ADMIN, ch2)
    by2 = {r['action']: r for r in o2['rows']}
    expect(p, 'a record that has only krateo.audit.outcome shows it', (sorted(by2), by2['pam.stream']['outcome']), (['grant.exchange', 'pam.stream'], 'denied'))
    t2 = {RAWACT.get(cells(r)['action']['stringValue'], cells(r)['action']['stringValue']): cells(r) for r in table(c, o2, {}, 'audit-records (pam raw)')}
    expect(p, 'the Grant of a hop row is pam.grant_id', t2['pam.stream']['grantId']['stringValue'], 'g-7')
    expect(p, 'a denied hop row names its subresource in the resource and the proxy\'s person as such, not as a plain user of the same name',
           (t2['pam.stream']['resource']['stringValue'], t2['pam.stream']['user']['stringValue']),
           ('pods/exec · core', 'ana (privileged access)'))
    _, o3, _ = records_all(c, {'auditOutcome': 'denied'}, ADMIN, FakeClickHouse(rows=[ex, hop]))
    expect(p, 'the outcome filter finds a pam-only record', [r['action'] for r in o3['rows']], ['pam.stream'])
    hr = {'recTime': '2026-12-14 09:30:11', 'recUser': 'ana', 'recAction': 'pam.stream', 'recResource': 'pods/exec', 'recName': 'web-0',
          'recNamespace': 'team-a', 'recOutcome': 'denied', 'recDenial': 'subresource_not_allowed', 'recSubresource': 'exec',
          'recGrant': 'g-7', 'recIncomplete': 'content_hash'}
    dr = drawer(c, hr, ADMIN)
    expect(p, 'a denied row with a grant and a refused subresource: Grant shown, the reason names the subresource, the gap is a fact',
           ([(f['labelKey'], f['value']) for f in dr['facts'] if f['labelKey'] in ('app.audit.drawer.field-grant', 'app.audit.drawer.field-incomplete')],
            dr['reason']['key'], dr['reason']['text'], dr['reason']['params']),
           ([('app.audit.drawer.field-grant', 'g-7'), ('app.audit.drawer.field-incomplete', 'Some details of this record weren’t recorded.')],
            'app.audit.drawer.reason-denial-subresource-not-allowed',
            'The exec subresource is not allowed through the privileged-access proxy.', {'subresource': 'exec'}))
    # PRIVACY: a record with NO namespace (another person's login, a Grant exchange, a hop stream) is read only by a caller who may
    # list every namespace; the namespace predicate `k8s.namespace.name IN (<the caller's>)` never matches an empty namespace.
    login = raw(AUTHN, 18 * 60 * 1000, {'user.name': 'other', 'krateo.action': 'authn.login.basic', 'http.request.method': 'POST', 'krateo.audit.outcome': 'success'})
    nsless = [ex, login, raw(PAM_HOP, 17 * 60 * 1000, {'user.name': 'krateo:pam:user:other', 'krateo.action': 'pam.request', 'krateo.audit.outcome': 'success',
                                                      'krateo.audit.object_ref.resource': 'nodes'})]
    seen = lambda who, broken=(): sorted(r['action'] for r in records_all(c, {}, who, FakeClickHouse(rows=AUDIT + nsless), broken)[1]['rows'] if r['scope'] in (AUTHN, PAM_HOP))
    expect(p, 'the admin reads the namespace-less rows of a sign-in, of a grant exchange and of the hop', seen(ADMIN), ['authn.login.basic', 'grant.exchange', 'pam.request'])
    expect(p, 'a namespace-scoped caller reads none of them', (seen(TEAM_A), seen(TEAM_AB)), ([], []))
    expect(p, 'an admin whose all-namespaces stage fails is narrowed to namespaces, so reads none either', seen(ADMIN, broken=('allNamespaces',)), [])
    # agp 0.8.25: a DENIED hop row carries NO krateo.audit.pam.grant_id. No Grant fact then, no placeholder, no dash; the Reason still shows.
    old = raw(PAM_HOP, 5 * 60 * 1000, {'user.name': 'krateo:pam:user:ana', 'krateo.action': 'pam.request', 'http.request.method': 'GET',
                                        'krateo.audit.outcome': 'denied', 'krateo.audit.denial_reason': 'requester_mismatch',
                                        'krateo.audit.object_ref.resource': 'pods', 'krateo.audit.object_ref.name': 'db-0'}, ns='prod')
    _, o4, _ = records(c, {}, ADMIN, FakeClickHouse(rows=[old]))
    r4 = cells(table(c, o4, {}, 'audit-records (0.8.25 denial)')[0])
    expect(p, 'a 0.8.25 denied hop row has an empty Grant cell, not a placeholder', r4['grantId']['stringValue'], '')
    # The drawer's Action fact is keyed for every word the table keys (it was English in Italian for all but Export/Create/Update/Delete).
    keys = {'Group created': 'app.audit.action.group-create', 'Group deleted': 'app.audit.action.group-delete', 'Added to group': 'app.audit.action.membership-join',
            'Privileged access used': 'app.audit.action.grant-exchange', 'Privileged request': 'app.audit.action.pam-request', 'Sign-in': 'app.audit.action.login',
            'Create': 'app.audit.action.create', 'Export': 'app.audit.action.export'}
    got = {w: next((f.get('valueKey') for f in drawer(c, {'recAction': w}, ADMIN)['facts'] if f['labelKey'] == 'app.audit.table.column-action'), None) for w in keys}
    expect(p, 'the drawer\'s Action fact names the same catalog key as the table for every word', got, keys)
    # authn refuses a grant.exchange whose token did not verify before it knows who asked or what for: no user.name, no object. The row shows "—" and
    # the reason, and is NOT a record the page cannot fully read (not in the unread count, no "Missing facts"). The same record with an expected field
    # missing for another reason (here: no outcome) still is, so the exemption is only for that refusal.
    refused = raw(AUTHN, 4 * 60 * 1000, {'krateo.action': 'grant.exchange', 'http.request.method': 'POST', 'krateo.audit.outcome': 'denied',
                                         'krateo.audit.denial_reason': 'subject_token_invalid'})
    other = raw(AUTHN, 3 * 60 * 1000, {'krateo.action': 'grant.exchange', 'http.request.method': 'POST', 'krateo.audit.outcome': 'denied',
                                       'krateo.audit.denial_reason': 'invalid_request'})
    _, o5, _ = records(c, {}, ADMIN, FakeClickHouse(rows=[refused, other]))
    by5 = {r['denial']: r for r in o5['rows']}
    expect(p, 'a refusal of an unverified token reads in full; any other refusal with no user and no object does not', {k: (v['conforming'], v['incomplete']) for k, v in by5.items()},
           {'subject_token_invalid': (True, ''), 'invalid_request': (False, 'user, target')})
    expect(p, 'only the second one is unread', o5['counts']['unread'], 1)
    expect(p, 'the refusal row shows "—" for the person', [cells(r)['user']['stringValue'] for r in table(c, o5, {}, 'audit-records (unverified token 2)')], ['—', '—'])
    d4 = drawer(c, {'recTime': '2026-12-14 09:30:11', 'recUser': 'ana', 'recAction': 'pam.request', 'recResource': 'pods', 'recName': 'db-0',
                    'recNamespace': 'prod', 'recOutcome': 'denied', 'recDenial': 'requester_mismatch', 'recGrant': r4['grantId']['stringValue']}, ADMIN)
    expect(p, 'its drawer has no Grant fact (no dash, no empty value) and still shows the Reason',
           ([f for f in d4['facts'] if f['labelKey'] == 'app.audit.drawer.field-grant'], [f for f in d4['facts'] if f['value'] in ('', '—')],
            d4['reason']['key']), ([], [], 'app.audit.drawer.reason-denial-requester-mismatch'))
    nm = drawer(c, dict(hr, recSubresource=''), ADMIN)['reason']
    expect(p, 'a refused subresource that is not named has its own key and no parameter',
           (nm['key'], nm['text'], nm['params']), ('app.audit.drawer.reason-denial-subresource-not-allowed-unnamed',
            'This subresource is not allowed through the privileged-access proxy.', {}))
    NEW = ['grant_not_found', 'grant_expired', 'grant_revoked', 'grant_not_active', 'grant_not_approved', 'requester_mismatch',
           'credential_grant_mismatch', 'audience_missing', 'subject_invalid', 'grant_claim_invalid', 'credential_invalid',
           'credential_mismatch', 'delegation_refused', 'path_not_canonical', 'protocol_not_allowed', 'subresource_not_allowed',
           'upgrade_not_allowed']
    row = {'recTime': '2026-12-14 09:30:11', 'recUser': 'ana', 'recAction': 'pam.stream', 'recResource': 'pods', 'recName': 'shell',
           'recNamespace': 'team-a', 'recOutcome': 'denied'}
    expect(p, 'each new denial reason renders its own key and a sentence',
           [(drawer(c, dict(row, recDenial=d), ADMIN)['reason']['key'], bool(drawer(c, dict(row, recDenial=d), ADMIN)['reason']['text'])) for d in NEW],
           [('app.audit.drawer.reason-denial-' + d.replace('_', '-') + ('-unnamed' if d == 'subresource_not_allowed' else ''), True) for d in NEW])
    return p


# Three kinds of record that name no namespace by design (the group service's, the privileged-access proxy's and authn's grant.exchange), each also
# once with a namespace nobody in the ordinary caller's scope owns. Every name below carries "zed" so one search proves nothing leaks anywhere.
ZED = 'zed'


def zed_rows():
    def deletion(rid, ago, ns=''):
        # the audit library's own example of a group's deletion, made-up names in place of its own
        rows = otlp_rows(os.path.join(GROUP_EXAMPLES, 'deletion-three-people.json'), end_ago_ms=ago)
        for r in rows:
            at = r['LogAttributes']
            at['krateo.audit.request_id'] = rid
            at['user.name'] = 'zed-groupadmin'
            for k in ('krateo.audit.affected_user.name', 'krateo.audit.affected_user.uid'):
                if k in at:
                    at[k] = 'zed-' + at[k]
            if 'krateo.audit.membership.group' in at:
                at['krateo.audit.membership.group'] = '/tenants/zed-secret-group'
            if ns:
                at['k8s.namespace.name'] = ns
        return rows
    group_none, group_ns = deletion('zed-rid-1', 26 * 60 * 1000), deletion('zed-rid-2', 25 * 60 * 1000, 'zed-ns')
    pam_none = rec(24 * 60 * 1000, '', 'krateo:pam:user:zed-ana', 'GET', 'nodes', 'zed-node', 'success', 0, action='pam.request', scope=PAM_HOP,
                   extra={'krateo.audit.pam.grant_id': 'zed-grant-1'})
    pam_ns = rec(23 * 60 * 1000, 'zed-ns', 'krateo:pam:user:zed-ana', 'GET', 'pods', 'zed-pod', 'success', 0, action='pam.request', scope=PAM_HOP,
                 extra={'krateo.audit.pam.grant_id': 'zed-grant-1'})
    gx_none = rec(22 * 60 * 1000, '', 'zed-ana', 'POST', 'grants', 'zed-grant-1', 'success', 0, group='breakglass.krateo.io', kind='Grant',
                  action='grant.exchange', scope=AUTHN, extra={'krateo.audit.approver.user.name': 'zed-approver'})
    gx_ns = rec(21 * 60 * 1000, 'zed-ns', 'zed-ana', 'POST', 'grants', 'zed-grant-2', 'success', 0, group='breakglass.krateo.io', kind='Grant',
                action='grant.exchange', scope=AUTHN, extra={'krateo.audit.approver.user.name': 'zed-approver'})
    return group_none + group_ns + [pam_none, pam_ns, gx_none, gx_ns]


def check_three_kinds_visibility(c):
    """RIGHTS. The records of the group service, of the privileged-access proxy and of authn's grant.exchange (each once with no namespace and once with
    a namespace outside the caller's) are read by a caller who may list every namespace and by nobody else. For an ordinary caller (own namespaces
    only) the page is exactly what it is without those records: no row, no count, no card, no name in the chips, the top lists or the search, and
    nothing when the record is opened by its address. An administrator sees all six in the same test (the control: the test can see them)."""
    p = []
    base = FakeClickHouse(rows=AUDIT)
    full = FakeClickHouse(rows=AUDIT + zed_rows())
    dump = lambda o: json.dumps(unclocked(o), sort_keys=True, default=str)
    for who in (TEAM_A, TEAM_AB):
        _, out0, _ = records_all(c, {}, who, base)
        _, out1, _ = records_all(c, {}, who, full)
        expect(p, f'{who.name}: the records page is the same with and without them', dump(out1) == dump(out0), True)
        expect(p, f'{who.name}: no name of them anywhere in the records output', ZED in dump(out1), False)
        for name in ('audit-cards', 'audit-top-users', 'audit-top-namespaces'):
            try:
                w = dump(wd(c, 'Listy', name, out1))
            except Exception:
                continue
            expect(p, f'{who.name}: no name of them in {name}', ZED in w, False)
        _, f0 = facets(c, {}, who, base)
        _, f1 = facets(c, {}, who, full)
        expect(p, f'{who.name}: the facets (user, namespace, outcome chips) are the same, with no name of them', (dump(f1) == dump(f0), ZED in dump(f1)), (True, False))
        for chips in ('audit-user-chips', 'audit-namespace-chips'):
            expect(p, f'{who.name}: no name of them in {chips}', ZED in dump(tbi.resolved_widget(c, 'Listy', chips, f1, {}, chips)['spec']['widgetData']), False)
        _, hit, _ = records_all(c, {'q': ZED}, who, full)
        expect(p, f'{who.name}: a search for their names finds nothing', (hit['rows'], hit['counts']['total']), ([], 0))
        for rid in ('zed-rid-1', 'zed-rid-2'):
            responses, chs = served(full)
            responses.update({'moments': chs, 'people': chs})
            d = resolve(c.get('RESTAction', 'audit-record'), {'recRid': rid, 'recAction': 'Group deleted'}, responses, who)[2]
            expect(p, f'{who.name}: opening {rid} by its address shows nothing of it (people, moments)', ZED in dump(d), False)
    # The administrator sees them all, in the same test.
    _, adm, _ = records_all(c, {}, ADMIN, full)
    kinds = sorted((r['scope'], r['action'], r['namespace']) for r in adm['rows'] if ZED in dump(r))
    responses, chs = served(full)
    responses.update({'moments': chs, 'people': chs})
    d = resolve(c.get('RESTAction', 'audit-record'), {'recRid': 'zed-rid-1', 'recAction': 'Group deleted'}, responses, ADMIN)[2]
    expect(p, 'the administrator opening the same record by its address does read the people (the control: the test can see them)', ZED in dump(d), True)
    expect(p, 'the administrator reads all six records, the three kinds, each with and without a namespace', kinds,
           sorted([(ACTION, 'group.delete', ''), (ACTION, 'group.delete', 'zed-ns'), (PAM_HOP, 'pam.request', ''), (PAM_HOP, 'pam.request', 'zed-ns'),
                   (AUTHN, 'grant.exchange', ''), (AUTHN, 'grant.exchange', 'zed-ns')]))
    expect(p, 'the administrator\'s counts include them', adm['counts']['total'] - records_all(c, {}, ADMIN, base)[1]['counts']['total'], 6)
    # audit-recent-by-resource: the same rows with and without them, for an administrator and for an ordinary caller.
    two = {'resources': 'rolebindings,clusterroles', 'limit': '20'}
    for who in (ADMIN, TEAM_A):
        rows = {}
        for label, extra in (('without', []), ('with', zed_rows())):
            responses = dict(APISERVER)
            responses['recent'] = FakeClickHouse(rows=ROLE_ROWS + extra)
            _, _, o = resolve(c.get('RESTAction', 'audit-recent-by-resource'), two, responses, who)
            rows[label] = dump(o)
        expect(p, f'audit-recent-by-resource ({who.name}): the same output with and without them', rows['with'] == rows['without'], True)
    return p


def check_members_see_privileged_requests_without_the_grant(c):
    """A person who may not read every namespace sees a privileged request in their OWN namespace with only who, what, when and the result: no grant,
    no reason, no approver, in the rows the RESTAction answers (so in no widget and no drawer). An administrator reads all of it from the same record."""
    p = []
    mine = rec(20 * 60 * 1000, 'team-a', 'krateo:pam:user:zed-ana', 'GET', 'pods', 'web-0', 'success', 0, action='pam.request', scope=PAM_HOP,
               extra={'krateo.audit.pam.grant_id': 'zgrant-77', 'krateo.audit.approver.user.name': 'zapprover'})
    refused = rec(10 * 60 * 1000, 'team-a', 'krateo:pam:user:zed-ana', 'GET', 'pods', 'web-1', 'denied', 0, action='pam.stream', scope=PAM_HOP,
                  extra={'krateo.audit.pam.grant_id': 'zgrant-77', 'krateo.audit.denial_reason': 'subresource_not_allowed', 'krateo.audit.approver.user.name': 'zapprover'})
    ch = FakeClickHouse(rows=[mine, refused])
    dump = lambda o: json.dumps(o, sort_keys=True, default=str)
    # POSITIVE: the member sees both, with who, what, when, result (and the target).
    _, out, _ = records_all(c, {}, TEAM_A, ch)
    rows = table(c, out, {}, 'audit-records (member, privileged)')
    seen = sorted((cells(r)['user']['stringValue'], RAWACT.get(cells(r)['action']['stringValue'], cells(r)['action']['stringValue']), cells(r)['object']['stringValue'], cells(r)['outcome']['stringValue'],
                   bool(cells(r)['time']['stringValue'])) for r in rows)
    expect(p, 'POSITIVE: a member sees both privileged requests of their namespace: who, what, target, result, when',
           seen, [('zed-ana (privileged access)', 'pam.request', 'web-0', 'success', True), ('zed-ana (privileged access)', 'pam.stream', 'web-1', 'denied', True)])
    # NEGATIVE 1: no grant anywhere in the answer; NEGATIVE 2: no reason; NEGATIVE 3: no approver.
    expect(p, 'NEGATIVE grant: no grant in the rows, the cells, the cards or anywhere in the answer', ('zgrant-77' in dump(out), [cells(r)['grantId']['stringValue'] for r in rows]), (False, ['', '']))
    expect(p, 'NEGATIVE reason: no denial reason, as a word or as a sentence', ('subresource_not_allowed' in dump(out), sorted(r['denial'] for r in out['rows']), 'not allowed through the privileged-access proxy' in dump(out)), (False, ['', 'withheld'], False))
    expect(p, 'NEGATIVE approver: no approver anywhere in the answer', 'zapprover' in dump(out), False)
    # The drawer fed by the row the member sees carries none of it either.
    od = c.get('Table', 'audit-records')['spec']['widgetData']['actions']['openDrawer'][0]['extras']
    for r in rows:
        x = cells(r)
        d = drawer(c, {e: x[v]['stringValue'] for e, v in od.items() if v in x}, TEAM_A)
        expect(p, 'NEGATIVE (drawer): the drawer of a member\'s privileged request shows no grant, reason or approver',
               ([f for f in d['facts'] if f['labelKey'] in ('app.audit.drawer.field-grant', 'app.audit.drawer.field-approver')], (d.get('reason') or {}).get('text', ''), 'does not say why' in dump(d)), ([], '', False))
    # Only records of exactly the member's namespace: a member of another namespace sees none; a record without a namespace is seen by no member.
    other = Caller('b.only', [('list', 'audit.krateo.io', 'auditrecords', 'team-b')])
    nons = rec(5 * 60 * 1000, '', 'krateo:pam:user:zed-ana', 'GET', 'nodes', 'zed-node', 'success', 0, action='pam.request', scope=PAM_HOP, extra={'krateo.audit.pam.grant_id': 'zgrant-77'})
    both = FakeClickHouse(rows=[mine, refused, nons])
    _, o_other, _ = records_all(c, {}, other, both)
    expect(p, 'NEGATIVE namespace: a member of another namespace sees none of them', (o_other['rows'], 'zgrant-77' in dump(o_other)), ([], False))
    _, o_mem, _ = records_all(c, {}, TEAM_A, both)
    expect(p, 'NEGATIVE no namespace: a member sees none of the record without a namespace, and the grant is not in the answer', (sorted(r['name'] for r in o_mem['rows']), 'zgrant-77' in dump(o_mem)), (['web-0', 'web-1'], False))
    # UNCLEAR RIGHTS: when the check for "every namespace" fails, an administrator is treated as a member: the four fields are blank.
    _, o_unclear, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=[mine, refused]), broken=('allNamespaces',))
    expect(p, 'UNCLEAR rights (the all-namespaces check fails): treated as a member, no grant, reason or approver in the answer',
           [('zgrant-77' in dump(o_unclear)), ('subresource_not_allowed' in dump(o_unclear)), ('zapprover' in dump(o_unclear))], [False, False, False])
    # CONTROL: an administrator reads the same records with all of it.
    _, adm, _ = records_all(c, {}, ADMIN, ch)
    expect(p, 'CONTROL: an administrator reads the grant, the reason and the approver of the same records', ('zgrant-77' in dump(adm), 'subresource_not_allowed' in dump(adm), 'zapprover' in dump(adm)), (True, True, True))
    return p


def admin_membership_rows(action, rid, ago):
    """An administrator adding or removing ANOTHER person and it succeeding: the library's own example of an administrator's removal (unknown.json, the
    result of which ends `unknown`) with the result's outcome `success`, and for an addition its action and verb as the writer gives them."""
    rows = otlp_rows(os.path.join(GROUP_EXAMPLES, 'unknown.json'), end_ago_ms=ago)
    for r in rows:
        at = r['LogAttributes']
        at['krateo.audit.request_id'] = rid
        at['krateo.action'] = action
        at['krateo.audit.verb'] = 'create' if action == 'membership.join' else 'delete'
        if at.get('krateo.audit.record_phase') == 'result':
            at['krateo.audit.outcome'] = 'success'
    return rows


def check_administrator_adds_and_removes_a_person(c):
    """An administrator adds a person to a group, and removes one, each succeeding: one line each, the administrator as the person, the added or removed
    person and the group as the target, the outcome, nothing unread, and the details say the same."""
    p = []
    ch = FakeClickHouse(rows=admin_membership_rows('membership.join', 'adm-join-1', 30 * 60 * 1000) + admin_membership_rows('membership.leave', 'adm-leave-1', 20 * 60 * 1000))
    _, out, _ = records_all(c, {}, ADMIN, ch)
    rows = table(c, out, {}, 'audit-records (admin adds and removes)')
    got = sorted((cells(r)['user']['stringValue'], cells(r)['action']['stringValue'], cells(r)['object']['stringValue'], cells(r)['outcome']['stringValue']) for r in rows)
    expect(p, 'one line each: who, what, whom and in which group, result', got,
           [('example-admin', 'Added to group', 'example-user, group /tenants/test', 'success'), ('example-admin', 'Removed from group', 'example-user, group /tenants/test', 'success')])
    expect(p, 'nothing unread, counted once each', (out['counts']['unread'], out['counts']['total']), (0, 2))
    od = c.get('Table', 'audit-records')['spec']['widgetData']['actions']['openDrawer'][0]['extras']
    for r in rows:
        x = cells(r)
        responses, chs = served(ch)
        responses.update({'moments': chs, 'people': chs})
        d = resolve(c.get('RESTAction', 'audit-record'), {e: x[v]['stringValue'] for e, v in od.items() if v in x}, responses, ADMIN)[2]
        f = {fa['label']: fa['value'] for fa in d['facts']}
        expect(p, 'the details say the same', (f['User'], f['Action'], f['Name'], f['Outcome']), (x['user']['stringValue'], x['action']['stringValue'], x['object']['stringValue'], 'success'))
        expect(p, 'the one person was recorded at the record\'s own moment: no time column of their own', (d['peopleCount'], d['peopleAtRecordTime']), (1, True))
    return p


def check_stats_grid_and_people_table(c):
    """Six tiles stand three and three (never five and one), five stay in one row; the people under a change name their action with the catalog key, and the
    time column goes when it only repeats the record's time."""
    p = []
    _, out, _ = records(c, {}, ADMIN)
    n = len(wd(c, 'Listy', 'audit-stats', out)['dataSource'])
    g = wd(c, 'Listy', 'audit-stats', out)['grid']
    expect(p, 'the stats grid follows how many tiles there are', (n, g['column'], g['xl']), (n, 3, 3) if n >= 6 else (n, n, 5))
    six = dict(out, stats=out['stats'] + [{'title': 'Extra', 'value': '1', 'detail': '', 'route': '', 'color': '', 'highlight': False}])
    five = dict(out, stats=out['stats'][:5])
    expect(p, 'six tiles: three and three, six in one row only from 1600', [(wd(c, 'Listy', 'audit-stats', six)['grid'][k]) for k in ('column', 'xl', 'xxl')], [3, 3, 6])
    expect(p, 'five tiles: one row', [(wd(c, 'Listy', 'audit-stats', five)['grid'][k]) for k in ('column', 'lg', 'xl')], [5, 5, 5])
    rows = otlp_rows(os.path.join(GROUP_EXAMPLES, 'deletion-three-people.json'))
    responses, chs = served(FakeClickHouse(rows=rows, traces=[]))
    responses.update({'moments': chs, 'people': chs})
    d = resolve(c.get('RESTAction', 'audit-record'), {'recRid': rows[0]['LogAttributes']['krateo.audit.request_id'], 'recAction': 'Group deleted', 'recTime': '2026-11-09 09:34:12'}, responses, ADMIN)[2]
    expect(p, 'every person names its action with the catalog key of the word', sorted({x['actionKey'] for x in d['people']}), ['app.audit.action.membership-leave'])
    _, gout, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=rows, traces=[]))
    gcards = wd(c, 'Listy', 'audit-cards', gout)['dataSource']
    expect(p, 'a group record\'s card has no line of only a dash (the drawer still gets the record\'s own resource)', [(x['title'], x['resourceShown']) for x in gcards if x['title'] == 'Group deleted'], [('Group deleted', '')] * len([x for x in gcards if x['title'] == 'Group deleted']))
    expect(p, 'there is a deleted-group card in this data', len([x for x in gcards if x['title'] == 'Group deleted']) > 0, True)
    labels = [x['label'] for x in d['facts']]
    expect(p, 'a deleted group names its people once: "People in the group", not also "People" with the same number', ('People in the group' in labels, 'People' in labels), (True, False))
    _, o0, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=[rec(5 * 60 * 1000, 'team-a', 'j.doe', 'POST', 'secrets', 'a', 'success', 201), rec(6 * 60 * 1000, 'team-a', 'j.doe', 'POST', 'secrets', 'b', 'success', 201)]))
    zero = [(x['title'], x['value'], x.get('detail'), x.get('detailKey')) for x in wd(c, 'Listy', 'audit-stats', o0)['dataSource'] if str(x['value']) == '0' and x['title'] != 'Untraced']
    expect(p, 'the data has a tile at 0 (the check below is not empty)', len(zero) > 0, True)
    expect(p, 'a tile at 0 says "0% of records" like the others, so the tiles of a row are equally high', [(z[2], z[3]) for z in zero], [('0% of records', 'app.audit.stats.detail-share')] * len(zero))
    t = tbi.resolved_widget(c, 'Table', 'audit-record-people', d, {}, 'people')['spec']['widgetData']
    cols = [x['valueKey'] for x in t['columns']]
    expect(p, 'the table has two columns, so it fits the drawer without scrolling sideways', (cols, d['peopleAtRecordTime']), (['person', 'action'], False))
    expect(p, 'people recorded at their own times (a deletion of three) carry the time under their name', [r[0].get('secondaryText', '') != '' for r in t['dataSource']], [True, True, True])
    same = dict(d, peopleAtRecordTime=True)
    ts = tbi.resolved_widget(c, 'Table', 'audit-record-people', same, {}, 'people')['spec']['widgetData']
    expect(p, 'when they repeat the record\'s time, the line under the name goes', [r[0].get('secondaryText') for r in ts['dataSource']], [None, None, None])
    expect(p, 'every row has a person and an action cell', sorted({len(r) for r in t['dataSource']}), [2])
    expect(p, 'the action cell carries the catalog key', {r[1].get('stringValueKey') for r in t['dataSource']}, {'app.audit.action.membership-leave'})
    # More people than a page: the card asks for a page (without it the request carries none and the pager is not drawn), and the next page holds the next people.
    def people_ref(docs):
        return next(i for i in docs.get('Card', 'audit-record')['spec']['resourcesRefs']['items'] if i['id'] == 'audit-record-people')
    size = c.get('Table', 'audit-record-people')['spec']['widgetData']['pagination']['pageSize']
    expect(p, 'the drawer asks for the people a page at a time, a page being the table\'s own', people_ref(c).get('slice'), {'page': 1, 'perPage': size})
    expect(p, 'CONTROL: a card that asks for no page is seen by this check', people_ref(staged_text('card.audit-record.yaml', 'resource: tables\n      verb: GET\n      slice:\n        page: 1\n        perPage: 50\n', 'resource: tables\n      verb: GET\n')).get('slice'), None)
    many = dict(d, peopleCount=120, people=[dict(d['people'][0], name=f'person-{n:03d}') for n in range(120)])
    for page, first, count in ((1, 'person-000', 50), (2, 'person-050', 50), (3, 'person-100', 20)):
        tp = tbi.resolved_widget(c, 'Table', 'audit-record-people', dict(many, slice={'page': page, 'perPage': size, 'offset': (page - 1) * size}), {}, 'people')['spec']['widgetData']
        expect(p, f'page {page} of 120 people', (tp['dataSource'][0][0]['stringValue'], len(tp['dataSource']), tp['pagination']), (first, count, {'total': 120, 'pageSize': size, 'current': page}))
    return p


def undecided_scopes(population, excluded, vendored):
    return sorted(set(vendored) - set(population) - set(excluded))


def check_scopes_follow_the_library(c):
    """Every scope of the audit library's populations (v0.25.0, vendored) is in the page's population or in the chart's
    exclusions; the control: drop one from either and the check names it."""
    import re
    p = []
    here = os.path.dirname(os.path.abspath(__file__))
    vend = open(os.path.join(here, 'fixtures', 'audit-populations.v0.25.0.yaml')).read()
    vend = vend.split('populations:', 1)[1].split('legacy_controls:', 1)[0]
    vendored = re.findall(r'^\s*- scope: (\S+)', vend, re.M)
    tpl = open(os.path.join(here, '..', 'helm', 'audit-page', 'templates', '_audit.tpl')).read()
    block = tpl.split('{{- define "audit.scopes.excluded" -}}', 1)[1].split('{{- end }}', 1)[0]
    excl = {}
    for line in block.strip().splitlines():
        scope, _, reason = line.partition(' | ')
        excl[scope.strip()] = reason.strip()
    expect(p, 'every exclusion states its reason', sorted(k for k, v in excl.items() if not v), [])
    reqs, _, _ = records(c, {}, ADMIN)
    sql = sql_of(reqs[0][1])
    population = re.findall(r"'([^']+)'", re.search(r'ScopeName IN \(([^)]*)\)', sql).group(1))
    # authn is read IN PART: its sign-ins and step-up only (ScopeName = authn AND krateo.action IN (the actions)), so it is a read scope, with that condition
    partial = re.search(r"ScopeName = '" + re.escape(AUTHN) + r"' AND LogAttributes\['krateo.action'\] IN \(([^)]*)\)", sql)
    expect(p, 'authn\'s scope is read only for its listed actions (people\'s sign-ins, the step-up and the use of a privileged access), never as a whole scope',
           (AUTHN in population, sorted(re.findall(r"'([^']+)'", partial.group(1))) if partial else None),
           (False, ['authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.login.oidc', 'authn.stepup.oidc', 'grant.exchange']))
    population = population + ([AUTHN] if partial else [])
    expect(p, 'the page reads no scope the library does not list, but the spelling demo writes and the identity provider\'s scope of a newer library', sorted(set(population) - set(vendored)), sorted([RDC_FULL, IDP, BREAKGLASS]))      # BREAKGLASS: emergency access, newer than the vendored list. IDP: the provider's writer, in the library from v0.32.0 (the vendored list is v0.25.0)
    expect(p, 'every library scope is read or excluded with a reason', undecided_scopes(population, excl, vendored), [])
    expect(p, 'an excluded scope is not also read', sorted(set(population) & set(excl)), [])
    gone = AUTHN
    expect(p, 'CONTROL: dropping a read scope is caught', undecided_scopes([x for x in population if x != gone], excl, vendored), [gone])
    gone = 'github.com/krateo-platformops/core-provider/audit'
    expect(p, 'CONTROL: dropping an exclusion is caught', undecided_scopes(population, {k: v for k, v in excl.items() if k != gone}, vendored), [gone])
    return p


def sentenceless(reasons, have):
    return sorted(set(reasons) - set(have))


def check_reasons_follow_the_library(c):
    """Every denial_reason a writer class the page reads can write (audit v0.22.0 schema/v1.yaml, vendored) has a sentence entry in the
    record RA, so a new library reason fails here instead of showing a blank Reason; the control: remove one entry and it is named."""
    import re
    p = []
    here = os.path.dirname(os.path.abspath(__file__))
    pops = open(os.path.join(here, 'fixtures', 'audit-populations.v0.25.0.yaml')).read().split('populations:', 1)[1].split('legacy_controls:', 1)[0]
    writer_of = dict(re.findall(r'- scope: (\S+)\n\s+writer: (\w+)', pops))
    reqs, _, _ = records(c, {}, ADMIN)
    population = re.findall(r"'([^']+)'", re.search(r'ScopeName IN \(([^)]*)\)', sql_of(reqs[0][1])).group(1))
    writers = sorted({writer_of.get(sc, 'controller') for sc in population})      # rdc's long spelling is not in the library: a controller
    expect(p, 'the page reads the request, action, controller and pam writers', writers, ['action', 'controller', 'pam', 'request'])
    lines = open(os.path.join(here, 'fixtures', 'audit-denial-reasons.v0.25.0.yaml')).read().splitlines()
    reasons = set()
    for w in writers:
        line = next(l for l in lines if l.strip().startswith(w + ':'))
        reasons |= set(re.findall(r'[a-z][a-z_]+', re.sub(r'(level|when|check|not_when|actions|values): ?', '', line.split(':', 1)[1].replace('conditional', '').replace('optional', '')))) - {
            'the', 'record', 'is', 'denied', 'pam_reason_contradicts_path', 'denied', 'pam', 'request', 'stream', 'replay'}
    ra = open(os.path.join(here, '..', 'helm', 'audit-page', 'templates', 'restaction.audit-record.yaml')).read()
    have = re.findall(r'"([a-z_]+)": \["app\.audit\.drawer\.reason-denial-', ra)
    expect(p, 'every reason of the writers the page reads has a sentence', sentenceless(reasons, have), [])
    expect(p, 'the reason set is the library\'s (a count, so a bad parse cannot pass empty)', len(reasons) >= 60, True)
    expect(p, 'CONTROL: a reason with no entry is named', sentenceless(reasons, [h for h in have if h != 'grant_expired']), ['grant_expired'])
    return p


def check_rest_dynamic_controller_both_spellings(c):
    """demo writes the scope as github.com/krateo-platformops/rest-dynamic-controller/audit (123 rows in 30 days);
    an older cluster as the bare rest-dynamic-controller/audit. Both are in the population, both are exempt from the
    user.name rule, and neither is counted unread for it."""
    p = []
    rows = [rec(i * 60000 + 1000, 'team-a', '', 'POST', '', 'repo-' + tag, 'success', 201, group='github.krateo.io',
                kind='Repo', action='rest.write', scope=sc, extra={'server.address': 'api.github.com'})
            for i, (tag, sc) in enumerate((('bare', RDC), ('full', RDC_FULL)))]
    ch = FakeClickHouse(rows=rows)
    _, out, _ = records(c, {}, ADMIN, ch)
    expect(p, 'both spellings are in the table', sorted(r['name'] for r in out['rows']), ['repo-bare', 'repo-full'])
    expect(p, 'a blank user is expected on both: nothing unread', (out['counts']['unread'], out['counts']['classifiedUnread']), (0, 0))
    expect(p, 'both conform', [r['conforming'] for r in out['rows']], [True, True])
    # and a snowplow row with no user is still a gap
    ch = FakeClickHouse(rows=rows + [rec(500, 'team-a', '', 'PATCH', 'labels', 'nameless', 'success', 200)])
    _, out, _ = records(c, {}, ADMIN, ch)
    expect(p, 'a snowplow record without user.name is still unread', out['counts']['unread'], 1)
    return p


def check_columns_map_to_the_record(c):
    p = []
    _, out, _ = records(c, {}, ADMIN)
    tbl = c.get('Table', 'audit-records')['spec']['widgetData']
    expect(p, 'columns', [x['title'] for x in tbl['columns']],
           ['Time', 'User', 'Action', 'Object', 'Resource', 'Name', 'Namespace', 'Outcome', 'Trace', 'Role', 'Recipients', 'Recipients before', 'Permissions added', 'Permissions removed',
            'Role and permissions as', 'Approval', 'Account request', 'Groups', 'Groups before', 'Access for', 'Emergency access', 'Where', 'From (UTC)', 'Until (UTC)', 'Emergency access level'])
    # What is drawn is the Object column; what an auditor takes away is Resource and Name, each a column of its own, in their old order, without Object.
    expect(p, 'drawn / export-only / not exported', ([x['valueKey'] for x in tbl['columns'] if not x.get('exportOnly')], [x['valueKey'] for x in tbl['columns'] if x.get('exportOnly')], [x['valueKey'] for x in tbl['columns'] if x.get('notExported')]),
           (['time', 'user', 'action', 'object', 'namespace', 'outcome', 'trace'], ['resource', 'name', 'role', 'recipients', 'recipientsBefore', 'permissionsAdded', 'permissionsRemoved', 'basis', 'approval', 'decision', 'groups', 'groupsBefore', 'emergencyFor', 'emergencyName', 'emergencyWhere', 'emergencyFrom', 'emergencyUntil', 'emergencyRight'], ['object']))
    expect(p, 'pages of 25', tbl['pagination'], {'pageSize': 25, 'hideOnSinglePage': True})
    rows = table(c, out, {}, 'audit-records (mapping)')
    by = {cells(r)['name']['stringValue'] + '/' + cells(r)['outcome']['stringValue']: cells(r) for r in rows}
    first = cells(rows[0])
    expect(p, 'newest first, an ISO time the browser writes in the viewer\'s zone', col(rows, 'time')[:2], ['2026-11-09T10:04:12Z', '2026-11-09T09:41:55Z'])
    expect(p, 'the Time cell is a moment, and its column offers the UTC toggle',
           ({cells(r)['time']['format'] for r in rows}, [(x['title'], x['titleKey'], x.get('timeZoneToggle')) for x in c.get('Table', 'audit-records')['spec']['widgetData']['columns']][:1]),
           ({'moment'}, [('Time', 'app.audit.table.column-time-zoned', True)]))
    expect(p, 'the UTC text rides in a hidden cell, for the drawer', col(rows, 'timeUtc')[:2], ['2026-11-09 10:04:12', '2026-11-09 09:41:55'])
    expect(p, 'times descend', col(rows, 'time'), sorted(col(rows, 'time'), reverse=True))
    expect(p, 'PATCH is Update; plural and group', (first['user']['stringValue'], first['action']['stringValue'],
                                                    first['resource']['stringValue'], first['name']['stringValue'],
                                                    first['namespace']['stringValue']),
           ('admin', 'Update', 'alerts · observability.krateo.io', 'example-new-alert-check', 'krateo-system'))
    expect(p, 'outcome pill', (first['outcome']['kind'], first['outcome']['stringValue'], first['outcome']['color']),
           ('tag', 'success · 200', 'gray'))
    expect(p, 'POST is Create; failure is red', (by['storefront-web/failure · 409']['action']['stringValue'],
                                                 by['storefront-web/failure · 409']['outcome']['color']), ('Create', 'red'))
    rdc = [cells(r) for r in rows if cells(r)['resource']['stringValue'].startswith('Repo ')][0]
    expect(p, 'rest-dynamic-controller: no user.name shows "—"', rdc['user']['stringValue'], '—')
    expect(p, 'rest-dynamic-controller: the Kind, its group and the host it wrote to', rdc['resource']['stringValue'],
           'Repo · github.krateo.io, on api.github.com')
    expect(p, 'a core resource names its group "core"', by['release-tag/failure · 403']['resource']['stringValue'], 'labels · core')
    expect(p, 'denied is orange; no method is "—", never a guess',
           (by['storefront-web/denied']['outcome']['color'], by['storefront-web/denied']['action']['stringValue'],
            by['storefront-web/denied']['outcome']['stringValue']), ('orange', '—', 'denied'))
    expect(p, 'DELETE is Delete', by['old-demo/success · 200']['action']['stringValue'], 'Delete')
    expect(p, 'an export is named for what it is, not by its method', by['audit-records/success · 200']['action']['stringValue'], 'Export')
    expect(p, 'a cluster-scoped record shows "—" for its namespace', by['audit-reader/success · 201']['namespace']['stringValue'], '—')
    expect(p, 'a record with no user.name shows "—"', by['nameless/success · 200']['user']['stringValue'], '—')
    return p


def drawer(c, extras, caller=ADMIN):
    """audit-record resolved as `caller`, with the row's own values as request extras."""
    responses, _ = served()
    return resolve(c.get('RESTAction', 'audit-record'), extras, responses, caller)[2]


def check_cell_words_are_keyed(c):
    """The table's action, resource ("on <server>") and outcome words are catalog keys with params; a word the page does not know has none."""
    p = []
    _, out, _ = records(c, {}, ADMIN)
    rows = table(c, out, {}, 'audit-records (keyed words)')
    seen = {}
    for r in rows:
        cs = cells(r)
        seen[(cs['action']['stringValue'], cs['outcome']['stringValue'])] = (cs['action'].get('stringValueKey'), cs['outcome'].get('stringValueKey'), cs['outcome'].get('stringValueParams'))
        if cs['resourceServer']['stringValue']:
            expect(p, 'a resource with a server says "on" by key, and the drawer is given the parts',
                   (cs['resource'].get('stringValueKey'), cs['resource'].get('stringValueParams', {}).get('server'), cs['resourceBase']['stringValue'] != '' or cs['resource']['stringValueKey'] == 'app.audit.table.on-server'),
                   (cs['resource'].get('stringValueKey'), cs['resourceServer']['stringValue'], True))
            expect(p, 'its key is one of the two sentences', cs['resource']['stringValueKey'] in ('app.audit.table.on-server', 'app.audit.table.resource-on-server'), True)
            break
    else:
        p.append('no row with a server in the fixture')
    expect(p, 'Create, Delete and Update are keyed', sorted({v[0] for k, v in seen.items() if k[0] in ('Create', 'Update', 'Delete')}),
           sorted({'app.audit.action.create', 'app.audit.action.update', 'app.audit.action.delete'} & {v[0] for v in seen.values()}))
    expect(p, 'every outcome is keyed, with the code as a param', sorted({(v[1], v[2]['suffix'][:3]) for v in seen.values()}),
           sorted({(v[1], v[2]['suffix'][:3]) for v in seen.values() if v[1]}))
    expect(p, 'and none lacks one', [k for k, v in seen.items() if not v[1]], [])
    return p


def check_trace_link_only_when_kept(c):
    p = []
    _, out, _ = records(c, {}, ADMIN)
    rows = table(c, out, {}, 'audit-records (traces)')
    tbl = c.get('Table', 'audit-records')['spec']['widgetData']
    trace = {cells(r)['name']['stringValue'] + '/' + cells(r)['outcome']['stringValue']:
             (cells(r)['trace']['stringValue'], cells(r)['trace'].get('stringValueKey'), cells(r)['traceKept']['stringValue'],
              cells(r)['traceId']['stringValue']) for r in rows}
    LINKED = ('Trace linked', 'app.audit.table.trace-linked', '1')
    NONE = ('No trace arrived', 'app.audit.table.trace-not-arrived', '')
    got = trace['example-new-alert-check/success · 200']
    expect(p, 'a kept trace: "Trace linked", its id rides in a hidden cell', (got[:3], got[3]), (LINKED, TRACE_KEPT_SYS))
    expect(p, 'a TraceId not in otel_traces: "No trace arrived", no id', trace['storefront-web/failure · 409'], NONE + ('',))
    expect(p, 'written with no trace context: "No trace arrived"', trace['release-tag/failure · 403'][:3], NONE)
    rdc = [cells(r)['trace']['stringValue'] for r in rows if cells(r)['resource']['stringValue'].startswith('Repo ')]
    expect(p, 'the rest-dynamic-controller write', rdc, ['No trace arrived'])
    expect(p, 'linked count', out['counts']['linked'], 2)
    for sentence in ['"Trace linked" means the request’s trace was kept. In this range, 2 of 11 records link to a trace.',
                     'Traces are kept for 7 days, so older records have no link.',
                     'External-system writes (rest-dynamic-controller) usually have no trace yet.']:
        if sentence not in out['noteDetail']:
            p.append(f'the note detail lacks {sentence!r}: {out["noteDetail"]!r}')
    # A reader who cannot open the trace page: the same cells (a trace was kept), the note says so.
    _, out, _ = records(c, {}, TEAM_AB)
    if 'It opens on the trace page, which your groups cannot read.' not in out['noteDetail']:
        p.append(f'no-trace-page note: {out["noteDetail"]!r}')
    # A trace kept 9 days ago is past otel_traces' 7 days: the 30d view does not link it.
    _, out, _ = records(c, {'range': '30d'}, ADMIN)
    old = [r for r in out['rows'] if r['name'] == 'last-week'][0]
    expect(p, 'a 9-day-old trace is not linked', (old['kept'], old['link']), (False, ''))
    return p


def check_keyed_text(c):
    """AUD-2: the sentences a viewer reads under the records and on the tiles are catalog messages with the
    facts as parameters, so they read in the viewer's language."""
    p = []
    _, out, _ = records(c, {}, ADMIN)
    pn = tbi.resolved_widget(c, 'Paragraph', 'audit-note-keyed', out, {}, 'keyed note')['spec']['widgetData']
    expect(p, 'the note is a message with its facts', (pn['textKey'], sorted(pn['textParams']), pn['textParams']['range'], pn['textParams']['filtered']),
           ('app.audit.note.summary', ['caveat', 'count', 'filtered', 'over', 'range'], '24h', 'false'))
    _, out, _ = records(c, {'auditOutcome': 'failure', 'range': '7d'}, ADMIN)
    pn = tbi.resolved_widget(c, 'Paragraph', 'audit-note-keyed', out, {'auditOutcome': 'failure', 'range': '7d'}, 'keyed note (filtered)')['spec']['widgetData']
    expect(p, 'filtered, 7d', (pn['textParams']['filtered'], pn['textParams']['range']), ('true', '7d'))
    _, fac = facets(c, {}, ADMIN)
    for name in ('audit-namespace-chips', 'audit-user-chips'):
        first = tbi.widget(c, 'Listy', name, 'dataSource', fac, {})[0]
        expect(p, f'{name}: the All chip is a keyed message', (first['label'], first.get('labelKey')), ('All', 'app.audit.toolbar.chip-all'))
    stats = {x['title']: x for x in tbi.widget(c, 'Listy', 'audit-stats', 'dataSource', out, {})}
    shares = [x for x in stats.values() if str(x.get('detailKey', '')).startswith('app.audit.stats.detail-share')]
    expect(p, 'a share tile names its message and the percent', bool(shares) and all(
        (x['detailKey'] == 'app.audit.stats.detail-share' and sorted(x['detailParams']) == ['percent']) or
        (x['detailKey'] == 'app.audit.stats.detail-share-under-one' and x['detailParams'] == {}) for x in shares), True)
    return p


# The English of the catalog messages (the catalog keys). The chart ships the same sentences as the widgets' text; formatting these with
# the real ICU formatter must give that text back byte for byte, or the fallback and the key disagree.
NOTE_MESSAGES_EN = {
    'app.audit.note.search-refused': 'The search is longer than 200 characters or holds a control character, so nothing was read.',
    'app.audit.note.filter-refused': '{which, select, namespace {The namespace filter holds} user {The user filter holds} outcome {The outcome filter holds} kind {The kind filter holds} name {The name filter holds} other {{count, plural, one {# filter contains} other {# filters contain}}}} characters this page does not accept, so nothing was read.',
    'app.audit.note.no-access': "No namespace’s audit trail has been shared with you, so there are no records to show. Ask an administrator for access to a namespace.",
    'app.audit.note.unreadable': 'The audit trail couldn’t be read.',
    'app.audit.empty.search': 'No record matches "{q}".',
    'app.audit.empty.filtered': 'No record in {range, select, 1h {the last hour} 7d {the last 7 days} 30d {the last 30 days} other {the last 24 hours}} matches these filters.',
    'app.audit.empty.none': 'No record in {range, select, 1h {the last hour} 7d {the last 7 days} 30d {the last 30 days} other {the last 24 hours}}.',
    'app.audit.more.summary': '48 of {matched} shown here. Full list has {over, select, true {the latest 200.} other {all {matched}.}}',
    'app.audit.note.detail': ('{previews, plural, =0 {} one {# preview (a dry run) is not shown. } other {# previews (dry runs) are not shown. }}'
                              '{canOpen, select, true {"Trace linked" means the request’s trace was kept. In this range, {linked} of {shown} {shown, plural, one {record links} other {records link}} to a trace.} other {In this range, {linked} of {shown} {shown, plural, one {record has} other {records have}} a kept trace ("Trace linked"). It opens on the trace page, which your groups cannot read.}}'
                              ' Traces are kept for 7 days, so older records have no link. External-system writes (rest-dynamic-controller) usually have no trace yet.'
                              '{untraced, plural, =0 {} one { # record was written with no trace context.} other { # records were written with no trace context.}}'
                              '{unread, plural, =0 {} one { # record lacks a field this page reads, or doesn’t say whether it applies (user, namespace, target or outcome); the missing cells show \u2014.} other { # records lack a field this page reads, or don’t say whether it applies (user, namespace, target or outcome); the missing cells show \u2014.}}'
                              '{checkOk, select, false { Row-count check: the window holds {shown} records, the table query matched {matched} and classified {classified} of its rows as incomplete against {unread} counted. A record may follow a convention this page does not read.} other {}}'),
}


def check_notes_are_keyed(c):
    """Every sentence the audit RA writes under or instead of the records (the note, its detail, the empty line, the
    "48 of N" line) is also a catalog key with params, so it reads in the viewer's language. The English literal stays
    as `text`; formatting the English message with the params gives that literal back."""
    p = []
    cases = []   # (label, widget, resolved widgetData, expected key)

    def add(label, kind, name, out, extras, key):
        wdata = tbi.resolved_widget(c, 'Paragraph', name, out, extras, label)['spec']['widgetData']
        cases.append((label, wdata, key))
        expect(p, f'{label}: the key', wdata['textKey'], key)

    _, out, _ = records(c, {}, ADMIN)
    add('detail', 'p', 'audit-note-detail', out, {}, 'app.audit.note.detail')
    expect(p, 'detail params', sorted(cases[-1][1]['textParams']), ['canOpen', 'checkOk', 'classified', 'linked', 'matched', 'previews', 'shown', 'unread', 'untraced'])
    responses, _ = served()
    real = responses['summary']

    def summary_plus_one(path):
        body = real(path)
        if 'AS total' in sql_of(path) and 'AS previews' in sql_of(path):
            body['data'][0]['total'] = str(int(body['data'][0]['total']) + 1)
        return body
    responses['summary'] = summary_plus_one
    _, _, out = resolve(c.get('RESTAction', 'audit-records'), {}, responses, ADMIN)
    add('detail (counts disagree)', 'p', 'audit-note-detail', out, {}, 'app.audit.note.detail')
    _, out, _ = records_all(c, {'auditOutcome': 'failure'}, ADMIN)
    add('detail (can open traces, failure filter)', 'p', 'audit-note-detail', out, {'auditOutcome': 'failure'}, 'app.audit.note.detail')
    for n in (60, 250):
        many = [rec(i * 60 * 1000, 'team-a', 'j.doe', 'PATCH', 'githubrepos', f'r{i}', 'success', 200, group='github.krateo.io') for i in range(n)]
        _, big, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=many))
        add(f'more ({n})', 'p', 'audit-more', big, {}, 'app.audit.more.summary')
        expect(p, f'more ({n}): params', cases[-1][1]['textParams'], {'matched': n if n <= 200 else 250, 'over': 'true' if n > 200 else 'false'})
    for label, extras, who, key, params in (
            ('no match for a search', {'q': 'zzz'}, ADMIN, 'app.audit.empty.search', {'q': 'zzz'}),
            ('no match for a filter, 7d', {'auditUser': 'nobody-here', 'range': '7d'}, ADMIN, 'app.audit.empty.filtered', {'range': '7d'}),
            ('refused search', {'q': 'x' * 201}, ADMIN, 'app.audit.note.search-refused', {}),
            ('refused filter', {'auditNamespace': 'A B'}, ADMIN, 'app.audit.note.filter-refused', {'which': 'namespace'}),
            ('two refused filters', {'auditNamespace': 'A B', 'auditUser': 'a b'}, ADMIN, 'app.audit.note.filter-refused', {'which': 'several', 'count': 2}),
            ('no namespace shared', {}, NOBODY, 'app.audit.note.no-access', {})):
        _, o, _ = records_all(c, extras, who)
        add(label, 'p', 'audit-empty', o, extras, key)
        expect(p, f'{label}: params', cases[-1][1]['textParams'], params)
    responses, _ = served()
    responses['rows'] = responses['summary'] = lambda path: None
    _, _, down = resolve(c.get('RESTAction', 'audit-records'), {}, responses, ADMIN)
    add('ClickHouse down (empty line)', 'p', 'audit-empty', down, {}, 'app.audit.note.unreadable')
    add('ClickHouse down (note)', 'p', 'audit-note', down, {}, 'app.audit.note.unreadable')
    _, o, _ = records_all(c, {}, ADMIN)
    expect(p, 'a records-note on rows is the summary, not a state', o['noteKey'], 'app.audit.note.summary')
    # The catalog guard wants the typographic apostrophe in English too: a straight one between letters in any EN literal the RA writes is a mismatch with the key.
    ra = json.dumps(c.get('RESTAction', 'audit-records')['spec'].get('filter', ''))
    straight = sorted(set(re.findall(r"[A-Za-z]'[a-z]+", ra)) | {m for v in NOTE_MESSAGES_EN.values() for m in re.findall(r"[A-Za-z]'[a-z]+", v)})
    expect(p, 'no straight apostrophe between letters in the RA or in the English messages', straight, [])
    # English round trip through the real ICU formatter (intl-messageformat, from node_modules or $INTL_MESSAGEFORMAT).
    probe = subprocess.run(['node', '-e', "console.log(require.resolve(process.env.INTL_MESSAGEFORMAT || 'intl-messageformat'))"], capture_output=True, text=True)
    if probe.returncode != 0:
        print('  NOTE: intl-messageformat not found (set INTL_MESSAGEFORMAT): the English round trip was NOT run')
        return p
    jobs = [{'m': NOTE_MESSAGES_EN[k], 'v': w['textParams']} for _, w, k in cases]
    js = ("const M=require(process.env.INTL_MESSAGEFORMAT||'intl-messageformat'); const F=M.IntlMessageFormat||M.default||M; "
          "const jobs=JSON.parse(require('fs').readFileSync(0,'utf8')); console.log(JSON.stringify(jobs.map(j=>new F(j.m,'en').format(j.v))));")
    res = subprocess.run(['node', '-e', js], input=json.dumps(jobs), capture_output=True, text=True)
    if res.returncode != 0:
        p.append(f'the ICU formatter failed: {res.stderr[:300]}')
        return p
    for (label, w, k), got in zip(cases, json.loads(res.stdout)):
        expect(p, f'{label}: the English message formats to the literal', got, w['text'])
    return p


def check_kind_and_name_filters(c):
    """AUD-2: ?auditKind= (the record's kind or its resource, exact, case-insensitive) and ?auditName= (exact),
    each a checked value spliced encoded, narrowing inside the caller's namespaces and never widening them."""
    p = []
    _, out, _ = records(c, {'auditName': 'storefront-web'}, ADMIN)
    expect(p, 'auditName: exactly that object', sorted({r['name'] for r in out['rows']}), ['storefront-web'])
    _, out, _ = records(c, {'auditKind': 'githubrepos'}, ADMIN)
    expect(p, 'auditKind by resource: only that resource', sorted({r['resource'] for r in out['rows']}), ['githubrepos'])
    _, out2, _ = records(c, {'auditKind': 'GITHUBREPOS'}, ADMIN)
    expect(p, 'auditKind is case-insensitive', [r['name'] for r in out2['rows']], [r['name'] for r in out['rows']])
    _, out, _ = records(c, {'auditName': 'storefront-web', 'auditNamespace': 'team-a'}, TEAM_AB)
    expect(p, 'combined with a namespace, still inside the caller\'s own', sorted({r['namespace'] for r in out['rows']}), ['team-a'])
    _, out, _ = records(c, {'auditName': 'storefront-web', 'auditNamespace': 'krateo-system'}, TEAM_A)
    expect(p, 'a namespace the caller cannot read stays empty', out['rows'], [])
    for key in ('auditKind', 'auditName'):
        for bad in ("x' OR 1=1", 'a b', 'a;b', 'x' * 300):
            reqs, out, _ = records(c, {key: bad}, ADMIN)
            expect(p, f'{key}={bad[:12]!r} is refused and nothing is dialled', (reqs, out['rejected']), ([], ['kind' if key == 'auditKind' else 'name']))
    return p


def check_object_ref_shapes(c):
    """identity-lifecycle (audit v0.15.0): a membership record names its object by krateo.audit.object_ref.* and has no server address. The
    read takes object_ref first and the deprecated k8s.resource.* else, so the Target reads "<resource> · <group>" for the new shape, the
    fallback-only shape and (with a server) the old shape, and a record with only object_ref is a record of a resource, not an incomplete one."""
    p = []
    ch = FakeClickHouse(rows=MEMBERSHIP)
    _, out, _ = records(c, {'view': 'table'}, ADMIN, ch)
    by_user = {r['affected']: r for r in out['rows']}
    new, fallback, old = by_user['ada'], by_user['bob'], by_user['cy']
    expect(p, 'new shape (object_ref only, no server, no k8s.resource): the object, and conforming',
           (new['resource'], new['kind'], new['group'], new['name'], new['server'], new['conforming']),
           ('keycloakusergroupmemberships', 'KeycloakUserGroupMembership', 'keycloak.ogen.krateo.io', 'ada-devs', '', True))
    expect(p, 'fallback only (k8s.resource.*, no object_ref): the same object, conforming',
           (fallback['resource'], fallback['kind'], fallback['group'], fallback['name'], fallback['conforming']),
           ('keycloakusergroupmemberships', 'KeycloakUserGroupMembership', 'keycloak.ogen.krateo.io', 'bob-devs', True))
    expect(p, 'old shape (a server, no object): kept working, conforming, the server stays the target\'s',
           (old['resource'], old['server'], old['conforming']), ('', 'keycloak.example.test', True))
    texts = {}
    for row in table(c, out, {'view': 'table'}, 'membership rows'):
        text = {x['valueKey']: (x.get('stringValue') or '') for x in row}
        texts[text.get('name', '').split(' · ')[0]] = text        # the Name cell is "<person> · <object name>"
    expect(p, 'the Resource cell says the Kind of a membership record without a server (not the plural and an API group), in the new and the fallback shapes',
           (texts['ada']['resource'], texts['bob']['resource']), ('KeycloakUserGroupMembership', 'KeycloakUserGroupMembership'))
    expect(p, 'the Name cell: the person and the object, with the group path after it when the record has one, and nothing when it has none',
           (texts['ada']['name'], texts['bob']['name']), ('ada · ada-devs, group /org/devs', 'bob · bob-devs'))
    named = {}
    for row in table(c, out, {'view': 'table'}, 'membership rows'):
        cell = {x['valueKey']: x for x in row}
        named[cell['nameBase']['stringValue'].split(' · ')[0]] = cell['name']
    expect(p, 'the group is keyed with its params, and only where there is one',
           (named['ada'].get('stringValueKey'), named['ada'].get('stringValueParams'), named['bob'].get('stringValueKey')),
           ('app.audit.table.name-in-group', {'name': 'ada · ada-devs', 'group': '/org/devs'}, None))
    expect(p, 'the old shape keeps "on <host>"', texts['cy']['resource'], 'on keycloak.example.test')
    expect(p, 'the drawer is given the target as the table words it (base and server apart), the bare name and the group',
           [(texts[u]['resourceBase'], texts[u]['resourceServer'], texts[u]['nameBase'].split(' · ')[-1], texts[u]['memberGroup']) for u in ('ada', 'bob', 'cy')],
           [('KeycloakUserGroupMembership', '', 'ada-devs', '/org/devs'), ('KeycloakUserGroupMembership', '', 'bob-devs', ''), ('', 'keycloak.example.test', 'cy', '')])
    expect(p, 'the group path is read as written; absent on the old shape and on a record that has none',
           (new['mgroup'], fallback['mgroup'], old['mgroup']), ('/org/devs', '', ''))
    expect(p, 'the read asks for the group key', 'krateo.audit.membership.group' in split_request(records_all(c, {'view': 'table'}, ADMIN, ch)[0]['rows'])[0], True)
    row = {'recTime': '2026-12-14 09:30:11', 'recUser': 'system:serviceaccount:krateo-system:identity-lifecycle', 'recAction': 'membership.join',
           'recResourceBase': 'KeycloakUserGroupMembership', 'recResource': 'KeycloakUserGroupMembership', 'recName': 'ada · ada-devs', 'recNamespace': 'team-a',
           'recOutcome': 'success', 'recCode': '201'}
    with_group = drawer(c, dict(row, recMemberGroup='/org/devs'), ADMIN)
    without = drawer(c, row, ADMIN)
    name_fact = lambda o: next(f for f in o['facts'] if f['labelKey'].endswith('column-name'))
    expect(p, 'the drawer: the name with the group path after it, keyed with its params, when the record has a group',
           (name_fact(with_group)['value'], name_fact(with_group).get('valueKey'), name_fact(with_group).get('valueParams')),
           ('ada · ada-devs, group /org/devs', 'app.audit.table.name-in-group', {'name': 'ada · ada-devs', 'group': '/org/devs'}))
    expect(p, 'the drawer: nothing about a group when the record has none', (name_fact(without)['value'], name_fact(without).get('valueKey')), ('ada · ada-devs', None))
    # The query reads object_ref first, with the deprecated attribute as the fallback, in every place the object is named.
    reqs = records_all(c, {'view': 'table', 'auditKind': 'KeycloakUserGroupMembership', 'auditName': 'ada-devs', 'q': 'ada'}, ADMIN, ch)[0]
    for stage in ('rows', 'summary'):
        sql = split_request(reqs[stage])[0]
        expect(p, f'{stage}: the kind and name filters read object_ref first',
               (oref('kind', 'kind') in sql, oref('name', 'name') in sql), (True, True))
    expect(p, 'rows: all four attributes of the object, object_ref first',
           all(x in split_request(reqs['rows'])[0] for x in (OBJ_RESOURCE, OBJ_KIND, OBJ_GROUP, OBJ_NAME)), True)
    expect(p, 'summary: a row with only object_ref is not unread', OBJ_RESOURCE in split_request(reqs['summary'])[0], True)
    return p


def check_record_drawer(c):
    """AUD-2: the row opens a drawer (a row action, extras from the row's cells); Open trace only for
    a caller who may open the trace page; the Table exports; no row navigates."""
    p = []
    tbl = c.get('Table', 'audit-records')['spec']['widgetData']
    expect(p, 'no row navigates any more', 'rowNavigateTo' in tbl, False)
    expect(p, 'the table exports', tbl.get('exportable'), True)
    expect(p, 'a click on the row opens the record (no row action, no row navigation)', (tbl.get('rowClickActionId'), 'rowActions' in tbl),
           ('view-record', False))
    od = tbl['actions']['openDrawer'][0]
    # The drawer's head names the record (frame 7): the row's own words, filled when it opens (frontend, a title from the row).
    expect(p, 'the row click opens the record card, headed by the record', (od['id'], od['type'], od['resourceRefId'], od['title'], od.get('titleKey')),
           ('view-record', 'openDrawer', 'audit-record', '${action} ${resourceWord} · ${nameBase}', None))
    cd = c.get('Listy', 'audit-cards')['spec']['widgetData']['actions']['openDrawer'][0]
    expect(p, 'the Summary cards open it with the card\'s own words (its titleKey and titleParams), the title without the name as the fallback',
           (cd['title'], cd.get('titleKeyField'), cd.get('titleParamsField'), od.get('titleKeyField')), ('${action} ${resourceWord}', 'titleKey', 'titleParams', 'drawerTitleKey'))
    _, out, _ = records(c, {}, ADMIN)
    cell_keys = {x['valueKey'] for x in table(c, out, {}, 'audit-records (drawer)')[0]}
    expect(p, 'the drawer is given the UTC text', od['extras']['recTime'], 'timeUtc')
    expect(p, 'every extra names a cell the row carries', sorted(set(od['extras'].values()) - cell_keys), [])
    for widget in ('audit-record',):
        ks = set(c.get('Card', widget)['spec']['keyExtras'])
        expect(p, f'{widget} declares every extra the action passes', sorted(set(od['extras']) - ks), [])
    row = {'recTime': '2026-12-14 09:30:11', 'recUser': 'sam', 'recAction': 'Delete', 'recResource': 'secrets', 'recName': 'db',
           'recNamespace': 'team-a', 'recOutcome': 'denied', 'recCode': '403'}
    out = drawer(c, dict(row, recTraceKept='1', recTraceId=TRACE_KEPT_SYS), ADMIN)
    expect(p, 'admin: Open trace to the trace page', (out['found'], out['trace'], out['traceHref']),
           (True, 'open', f'/observability/traces/{TRACE_KEPT_SYS}'))
    expect(p, 'the facts, the outcome with its code', [(f['labelKey'], f['value']) for f in out['facts']],
           [('app.audit.table.column-time', '2026-12-14 09:30:11'), ('app.audit.table.column-user', 'sam'),
            ('app.audit.table.column-action', 'Delete'), ('app.audit.table.column-resource', 'secrets'),
            ('app.audit.table.column-name', 'db'), ('app.audit.table.column-namespace', 'team-a'),
            ('app.audit.table.column-outcome', 'denied · 403')])
    keyed = lambda o: [(f['labelKey'], f.get('valueKey'), f.get('valueParams')) for f in o['facts'] if f['labelKey'].rsplit('-', 1)[-1] in ('action', 'resource', 'outcome')]
    out = drawer(c, dict(row, recResourceBase='repos · github.krateo.io', recResourceServer='api.github.com'), ADMIN)
    expect(p, 'the drawer says its action, outcome and the "on" by key, with params',
           keyed(out), [('app.audit.table.column-action', 'app.audit.action.delete', None),
                        ('app.audit.table.column-resource', 'app.audit.table.resource-on-server', {'resource': 'repos · github.krateo.io', 'server': 'api.github.com'}),
                        ('app.audit.table.column-outcome', 'app.audit.table.outcome-denied', {'suffix': ' · 403'})])
    out = drawer(c, dict(row, recAction='Approve', recOutcome='partial', recCode='', recResourceServer='api.github.com'), ADMIN)
    expect(p, 'a word the page does not know stays as the record has it, with no key; the HTTP code stays a number',
           keyed(out), [('app.audit.table.column-action', None, None), ('app.audit.table.column-resource', 'app.audit.table.on-server', {'server': 'api.github.com'}),
                        ('app.audit.table.column-outcome', None, None)])
    expect(p, 'and its text is the record\'s own', [(f['value']) for f in out['facts'] if f['labelKey'].endswith(('action', 'outcome'))], ['Approve', 'partial'])
    out = drawer(c, dict(row, recTraceKept='1', recTraceId=TRACE_KEPT_SYS), TEAM_A)
    expect(p, 'a caller without the trace page: kept, not openable, no href', (out['trace'], out['traceHref'], out['traceId']),
           ('restricted', '', ''))
    expect(p, 'no trace kept', drawer(c, dict(row), ADMIN)['trace'], 'none')
    expect(p, 'a trace id that is not one never links', drawer(c, dict(row, recTraceKept='1', recTraceId="x/../y"), ADMIN)['trace'], 'none')
    expect(p, 'an empty drawer says so', drawer(c, {}, ADMIN)['found'], False)
    # The trace link rides a LIST of the page roots narrowed to one name, not a read of the page by name: a page that is not installed (or not the caller's) answers 200 with an empty list,
    # which is no failed step beside the ClickHouse reads.
    row_kept = dict(row, recTraceKept='1', recTraceId=TRACE_KEPT_SYS)
    for name in ('audit-record', 'audit-records'):
        stage = [s_ for s_ in c.get('RESTAction', name)['spec']['api'] if s_['name'] == 'tracePage']
        expect(p, f'{name}: the trace page check is one list narrowed to the page name, read as the caller, continueOnError',
               [(s_['path'].split('?')[1], s_['verb'], s_['userAccessFilter']['verb'], s_.get('continueOnError')) for s_ in stage], [('fieldSelector=metadata.name%3Dpage-trace-detail', 'GET', 'get', True)])
        reads = [s_['name'] for s_ in c.get('RESTAction', name)['spec']['api'] if 'path' in s_ and re.search(r'/flexes/[^/?]+$', str(s_['path']))]
        expect(p, f'{name} reads no page root by name beside its ClickHouse steps', reads, [])
    def traced(who, tracePage):
        resp = dict(served()[0]); resp['tracePage'] = tracePage
        _, d, out = resolve(c.get('RESTAction', 'audit-record'), row_kept, resp, who)
        return out['trace'], 'tracePageError' in d
    expect(p, 'the trace page: installed and the caller\'s (open, no error); not installed and not the caller\'s (restricted, and NO error recorded: a definite empty answer, not a failed step)',
           (traced(ADMIN, APISERVER['tracePage']), traced(ADMIN, {'items': []}), traced(TEAM_A, APISERVER['tracePage'])),
           (('open', False), ('restricted', False), ('restricted', False)))
    other_page = {'items': [{'metadata': {'name': 'page-other', 'namespace': TRACE_NS}}]}
    expect(p, 'a list that came back with other pages (the selector ignored) opens nothing: the filter selects the name again', traced(ADMIN, other_page), ('restricted', False))
    expect(p, 'a trace page check that FAILED is not a no: the trace stays openable (the page decides), and the failure is recorded (so the answer is not stored)',
           (traced(TEAM_A, None), traced(ADMIN, Failure({'code': 500, 'message': 'the server was unable to return a response'}))), (('open', True), ('open', True)))
    expect(p, 'CONTROL: a refusal or a missing page of the old kind (404) is the only error that closes it', traced(ADMIN, Failure({'code': 404, 'message': 'not found'})), ('restricted', True))
    nothing = lambda path: {'data': []}     # the trace link is decided before any row is read: no ClickHouse answer is needed (and none is asked of the recorded ones)
    expect(p, 'audit-records: the same three cases (granted, refused, check failed) in canOpenTraces',
           (records_all(c, {}, ADMIN, ch=nothing)[1]['canOpenTraces'], records_all(c, {}, TEAM_A, ch=nothing)[1]['canOpenTraces'],
            records_all(c, {}, TEAM_A, ch=nothing, broken=('tracePage',))[1]['canOpenTraces']), (True, False, True))
    card = lambda o: [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Card', 'audit-record', o, {}, 'record card')['spec']['widgetData']['items']]
    expect(p, 'the card: facts, the reason of a refused record, and the Open trace + Copy row for admin; facts, reason and the note for the rest',
           (card(drawer(c, dict(row, recTraceKept='1', recTraceId=TRACE_KEPT_SYS), ADMIN)),
            card(drawer(c, dict(row, recTraceKept='1', recTraceId=TRACE_KEPT_SYS), TEAM_A)), card(drawer(c, {}, ADMIN))),
           (['audit-record-facts', 'audit-record-reason', 'audit-record-actions'], ['audit-record-facts', 'audit-record-reason', 'audit-record-trace-restricted', 'audit-record-actions-plain'], ['audit-record-gone', 'audit-record-close']))
    acts = tbi.resolved_widget(c, 'Flex', 'audit-record-actions', {}, {}, 'record actions')['spec']['widgetData']
    expect(p, 'Open trace and Copy record sit in one horizontal row', (acts['items'], acts.get('vertical', False)), ([{'resourceRefId': 'audit-record-open-trace'}, {'resourceRefId': 'audit-record-copy'}, {'resourceRefId': 'audit-record-close'}], False))
    cl = tbi.resolved_widget(c, 'Button', 'audit-record-close', {}, {}, 'close record')['spec']['widgetData']
    expect(p, 'Close dismisses the drawer: the dismiss action, a neutral dismiss button, nothing sent',
           (cl['clickActionId'], cl['actions'], cl['intent'], cl['labelKey']),
           ('close-record', {'dismiss': [{'id': 'close-record', 'type': 'dismiss'}]}, 'dismiss', 'app.audit.drawer.close'))
    withg = drawer(c, dict(row, recGroup='github.krateo.io'), ADMIN)
    expect(p, 'the API group is a fact when the record has one', [f['value'] for f in withg['facts'] if f['labelKey'] == 'app.audit.drawer.field-group'], ['github.krateo.io'])
    PAM = ['app.audit.drawer.field-method', 'app.audit.drawer.field-grant', 'app.audit.drawer.field-approver']
    pamf = lambda o: [(f['labelKey'], f['value']) for f in drawer(c, o, ADMIN)['facts'] if f['labelKey'] in PAM]
    expect(p, 'method, grant and approver are facts when the record carries them, in order, after Outcome',
           pamf(dict(row, recCode='200', recMethod='POST', recGrant='g-1', recApprover='ana')),
           [(PAM[0], 'POST'), (PAM[1], 'g-1'), (PAM[2], 'ana')])
    expect(p, 'the three PAM facts are absent when empty', pamf(dict(row, recCode='', recMethod='', recGrant='', recApprover='')), [])
    keys = [f['labelKey'] for f in drawer(c, dict(row, recCode='200', recMethod='POST', recGrant='g', recApprover='a'), ADMIN)['facts']]
    expect(p, 'they follow Outcome', keys[keys.index('app.audit.table.column-outcome') + 1:], PAM)
    expect(p, 'Copy record: the facts, a line each', drawer(c, row, ADMIN)['copyText'].split('\n')[:3],
           ['Time (UTC): 2026-12-14 09:30:11', 'User: sam', 'Action: Delete'])
    cp = tbi.resolved_widget(c, 'Button', 'audit-record-copy', drawer(c, row, ADMIN), {}, 'copy record')['spec']['widgetData']
    expect(p, 'Copy record fires the copy action with that text and sends nothing',
           (cp['clickActionId'], cp['actions']['copy'][0]['type'], cp['actions']['copy'][0]['text'].startswith('Time (UTC): '), list(cp['actions'])),
           ('copy-record', 'copy', True, ['copy']))
    # The Reason: closed sets only. A snowplow refusal maps its denial_reason; an apiserver failure composes
    # status_reason + action + resource + namespace; anything outside the sets shows no reason.
    r = drawer(c, dict(row, recDenial='rbac_not_allowed'), ADMIN)['reason']
    expect(p, 'a denial reason maps to its keyed sentence', (r['key'], r['text']),
           ('app.audit.drawer.reason-denial-rbac-not-allowed', 'Your permissions do not allow this.'))
    row403 = dict(row, recOutcome='denied', recCode='403')
    r = drawer(c, dict(row403, recStatus='Forbidden'), ADMIN)['reason']
    expect(p, 'a Forbidden status composes the action, resource and namespace', (r['key'], r['text'], r['params']),
           ('app.audit.drawer.reason-status-forbidden', 'Forbidden: you cannot delete secrets in team-a.',
            {'action': 'delete', 'resource': 'secrets', 'namespace': 'team-a'}))
    expect(p, 'the sentence names the resource, without its API group suffix',
           drawer(c, dict(row403, recStatus='Forbidden', recResource='alerts · observability.krateo.io'), ADMIN)['reason']['text'],
           'Forbidden: you cannot delete alerts in team-a.')
    expect(p, 'Forbidden on a cluster-scoped object drops the namespace',
           drawer(c, dict(row403, recStatus='Forbidden', recNamespace=''), ADMIN)['reason']['text'], 'Forbidden: you cannot delete secrets.')
    for status, code, want in (('Forbidden', '500', 'The request failed.'), ('NotFound', '404', 'Not found: the secrets to delete does not exist.'),
                               ('NotFound', '403', 'The request failed.'), ('Conflict', '409', 'Conflict: the secrets was changed meanwhile, so delete did not apply.'),
                               ('Invalid', '500', 'The request failed.'), ('Forbidden', '', 'Forbidden: you cannot delete secrets in team-a.')):
        # a FAILED record with a status that does not fit its code says it failed; a record the library marks DENIED says it was refused, and that it
        # does not say why (a denial never reads as a failure, and a failure is never called a refusal).
        fail = dict(row, recOutcome='failure', recStatus=status, recCode=code)
        expect(p, f'a {status} status on a failed record with code {code or "none"} reads: {want[:20]}',
               drawer(c, fail, ADMIN)['reason']['text'], want)
        if want == 'The request failed.':
            expect(p, f'the same {status}/{code or "none"} on a record marked denied says refused, not why',
                   (drawer(c, dict(fail, recOutcome='denied'), ADMIN)['reason']['key'], drawer(c, dict(fail, recOutcome='denied'), ADMIN)['reason']['text']),
                   ('app.audit.drawer.reason-denial-none', 'The request was refused. The record does not say why.'))
    expect(p, 'a status outside the set on a failed record is the plain failure sentence, never echoed',
           drawer(c, dict(row, recOutcome='failure', recStatus='<b>Teapot</b>'), ADMIN)['reason']['text'], 'The request failed.')
    expect(p, 'a status outside the set on a denied record is never echoed either',
           '<b>' in json.dumps(drawer(c, dict(row, recOutcome='denied', recStatus='<b>Teapot</b>'), ADMIN)['reason']), False)
    expect(p, 'a denial value outside the set shows no reason on a failed record', drawer(c, dict(row, recOutcome='failure', recDenial='<b>x</b>'), ADMIN)['reason']['key'], '')
    expect(p, 'a denial value outside the set on a denied record says refused, never the value',
           (drawer(c, dict(row, recDenial='<b>x</b>'), ADMIN)['reason']['key'], '<b>' in json.dumps(drawer(c, dict(row, recDenial='<b>x</b>'), ADMIN)['reason'])),
           ('app.audit.drawer.reason-denial-none', False))
    expect(p, 'no reason on a failed record that has none', drawer(c, dict(row, recOutcome='failure'), ADMIN)['reason']['key'], '')
    expect(p, 'a denied record with none says it was refused and that the record does not say why', drawer(c, row, ADMIN)['reason']['key'], 'app.audit.drawer.reason-denial-none')
    expect(p, 'the reason rides in Copy record', 'Reason: Your permissions do not allow this.' in drawer(c, dict(row, recDenial='rbac_not_allowed'), ADMIN)['copyText'], True)
    expect(p, 'the card draws the reason between the facts and the trace',
           card(drawer(c, dict(row, recDenial='rbac_not_allowed'), ADMIN)),
           ['audit-record-facts', 'audit-record-reason', 'audit-record-trace', 'audit-record-actions-plain'])
    note = c.get('Paragraph', 'audit-record-trace-restricted')['spec']['widgetData']
    expect(p, 'the restricted note', (note['text'], note['textKey']),
           ('A trace is kept. Traces are limited to platform admins.', 'app.audit.drawer.trace-restricted'))
    rp = lambda o: tbi.resolved_widget(c, 'Paragraph', 'audit-record-reason', o, {}, 'record reason')['spec']['widgetData']
    expect(p, 'the reason paragraph carries the key of its code, and the params of the composed ones',
           (rp(drawer(c, dict(row, recDenial='rbac_not_allowed'), ADMIN))['textKey'],
            rp(drawer(c, dict(row403, recStatus='Forbidden'), ADMIN))['textKey'],
            rp(drawer(c, dict(row403, recStatus='Forbidden'), ADMIN))['textParams'],
            rp(drawer(c, dict(row, recOutcome='failure', recStatus='<b>x</b>'), ADMIN))['textKey'],
            rp(drawer(c, dict(row, recStatus='<b>x</b>'), ADMIN))['textKey']),
           ('app.audit.drawer.reason-denial-rbac-not-allowed', 'app.audit.drawer.reason-status-forbidden',
            {'action': 'delete', 'resource': 'secrets', 'namespace': 'team-a'}, 'app.audit.drawer.reason-status-failed',
            'app.audit.drawer.reason-denial-none'))
    comp = tbi.resolved_widget(c, 'Paragraph', 'audit-completeness', {}, {}, 'completeness')['spec']['widgetData']
    expect(p, 'the completeness line carries no internal reference', ('AUDIT-5' in comp['text'] or 'installer#' in comp['text'], comp['textKey']),
           (False, 'app.audit.records.completeness-identity'))
    expect(p, 'the completeness line says an administrator\'s changes to links and accounts are not in the trail, and the Italian-keyed text is one sentence pair', ('administrator' in comp['text'] and 'links and accounts' in comp['text'], comp['text'].count('. ')), (True, 1))
    return p


def check_row_count_check(c):
    p = []
    _, out, _ = records(c, {}, ADMIN)
    expect(p, 'consistent: the check passes', out['check'], True)
    expect(p, 'incomplete records (no namespace; a snowplow record with no user), classified and counted alike',
           (out['counts']['unread'], out['counts']['classifiedUnread']), (2, 2))
    if 'Row-count check' in out['note'] + out['noteDetail']:
        p.append(f'a passing check is in the note: {out["note"]!r} {out["noteDetail"]!r}')
    if '2 records lack a field this page reads, or don’t say whether it applies' not in out['noteDetail']:
        p.append(f'the incomplete records are not named: {out["noteDetail"]!r}')
    # The note says some records are incomplete; the drawer of such a record must say which: every row that does not conform names what it lacks (the
    # row's `incomplete`, shown as "Missing facts"), and every row that conforms names nothing of its own.
    expect(p, 'a row that does not conform names the facts it lacks, in the words of the rules (user, namespace, target, outcome)',
           [bool(set(r['incomplete'].split(', ')) & {'user', 'namespace', 'namespace not known', 'target', 'outcome'}) for r in out['rows'] if not r['conforming']], [True] * 2)
    expect(p, 'a row that conforms names none of them', [r['incomplete'] for r in out['rows'] if r['conforming'] and set(r['incomplete'].split(', ')) & {'user', 'namespace', 'target', 'outcome'}], [])
    # What stands under the records is ONE sentence (audit finding 62: a ten-line paragraph of arithmetic):
    # the count, and that some records are incomplete when so. The rest is the detail, behind a disclosure.
    expect(p, 'the note is one sentence: the count, and that some records are incomplete', out['note'],
           '11 records in the last 24 hours. Some records are incomplete or can’t be judged; the details say which.')
    if len(out['note']) > 140:
        p.append(f'the note is not one short sentence: {out["note"]!r}')
    # The two queries disagree: a record the table query did not match. Surface it, never hide it.
    responses, ch = served()
    real = responses['summary']

    def summary_plus_one(path):
        body = real(path)
        if 'AS total' in sql_of(path) and 'AS previews' in sql_of(path):
            body['data'][0]['total'] = str(int(body['data'][0]['total']) + 1)
        return body
    responses['summary'] = summary_plus_one
    _, _, out = resolve(c.get('RESTAction', 'audit-records'), {}, responses, ADMIN)
    expect(p, 'a discrepancy fails the check', out['check'], False)
    if 'Row-count check: the window holds 12 records, the table query matched 11' not in out['noteDetail']:
        p.append(f'the discrepancy is not in the note detail: {out["noteDetail"]!r}')
    expect(p, 'a discrepancy is still said in the note, in one sentence', out['note'],
           '12 records in the last 24 hours. The counts disagree; the details say how.')
    # ClickHouse unreachable: said, not shown as an empty trail.
    responses, _ = served()
    responses['rows'] = responses['summary'] = lambda path: None
    _, _, out = resolve(c.get('RESTAction', 'audit-records'), {}, responses, ADMIN)
    expect(p, 'ClickHouse down', (out['failed'], out['note'], out['check']),
           (True, 'The audit trail couldn’t be read.', None))
    table(c, out, {}, 'audit-records (ClickHouse down)')
    tbi.resolved_widget(c, 'Paragraph', 'audit-note', out, {}, 'audit-note (ClickHouse down)')
    return p


def check_requests_are_encoded_exactly_once(c):
    p = []
    oidc = 'CgVhZG1pbhIF+bG9j/YWw='
    cases = [
        ('default view (admin)', {}, ADMIN, ROWS_SQL.format(window='24 HOUR', access='', cond='')),
        ('namespace filter', {'auditNamespace': 'team-a', 'range': '7d'}, ADMIN,
         ROWS_SQL.format(window='7 DAY', access='', cond=" AND LogAttributes['k8s.namespace.name'] = 'team-a'")),
        ('user filter', {'auditUser': oidc}, ADMIN,
         ROWS_SQL.format(window='24 HOUR', access='', cond=f" AND {ACTOR} = '{oidc}'")),
        ('outcome filter, 1h', {'auditOutcome': 'failure', 'range': '1h'}, ADMIN,
         ROWS_SQL.format(window='1 HOUR', access='', cond=" AND " + OUTCOME + " = 'failure'")),
        ('non-admin [team-a]', {}, TEAM_A, ROWS_SQL.format(window='24 HOUR', access=acc('team-a'), cond='')),
        ('all three filters, non-admin, 30d', {'auditNamespace': 'team-a', 'auditUser': 'system:serviceaccount:krateo-system:x',
                                               'auditOutcome': 'denied', 'range': '30d'}, TEAM_A,
         ROWS_SQL.format(window='30 DAY', access=acc('team-a'),
                         cond=" AND LogAttributes['k8s.namespace.name'] = 'team-a' AND "
                              + ACTOR + " = 'system:serviceaccount:krateo-system:x' AND " + OUTCOME + " = 'denied'")),
    ]
    for label, extras, caller, want in cases:
        reqs, _, _ = records(c, extras, caller)
        if len(reqs) != 2:
            p.append(f'{label}: {len(reqs)} requests, want 2 (rows, summary)')
            continue
        for _, raw in reqs:
            once = sql_of(raw)
            if unquote(once) != once:
                p.append(f'{label}: an escape survived one decode (encoded twice): {once!r}')
            for bad, why in [('%25', 'an escaped %'), (' ', 'a space'), ('+', 'a bare +')]:
                if bad in raw:
                    p.append(f'{label}: the request carries {why}')
        expect(p, f'{label}: decoded once', sql_of(reqs[0][1]), want)
    for label, extras, caller in [('facets (admin)', {}, ADMIN), ('facets (team-a, 7d)', {'range': '7d'}, TEAM_A)]:
        reqs, _ = facets(c, extras, caller)
        raw = reqs[0][1]
        expect(p, f'{label}: decoded once', sql_of(raw),
               facets_sql('7 DAY' if extras else '24 HOUR', acc('team-a') if caller is TEAM_A else ''))
        if unquote(sql_of(raw)) != sql_of(raw) or '%25' in raw or ' ' in raw or '+' in raw:
            p.append(f'{label}: not encoded exactly once')
    return p


INJECTIONS = ["x' OR '1'='1", "a'b", "team a", "admin'--", "admin%27", "1; DROP TABLE krateo_audit",
              "team-a') OR (1=1", "’quote", "Team-A", "a" * 64]


def check_injection_is_refused(c):
    p = []
    for bad in INJECTIONS:
        for key, name in [('auditNamespace', 'namespace'), ('auditUser', 'user'), ('auditOutcome', 'outcome')]:
            if key == 'auditUser' and re.fullmatch(r'[A-Za-z0-9._@:+=/-]{1,256}', bad):
                continue                                   # a legitimate user name
            reqs, out, _ = records(c, {key: bad}, ADMIN)
            expect(p, f'{key}={bad!r}: requests', reqs, [])
            expect(p, f'{key}={bad!r}: rows', out['rows'], [])
            expect(p, f'{key}={bad!r}: rejected', out['rejected'], [name])
            freqs, fout = facets(c, {key: bad}, ADMIN)
            expect(p, f'{key}={bad!r}: facets requests', freqs, [])
    # The range is a four-way match: request text never reaches the SQL.
    for rng in ["24h' OR 1=1", '365d', '', 'all']:
        reqs, _, _ = records(c, {'range': rng}, ADMIN)
        expect(p, f'range={rng!r}: falls back to 24 HOUR', sql_of(reqs[0][1]), ROWS_SQL.format(window='24 HOUR', access='', cond=''))
    return p


def check_clear_all_and_no_access(c):
    """"Clear all" beside the filters while one is set; the page of a caller with no namespace at all is only the sentence."""
    p = []
    items = lambda ex, caller=ADMIN: [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Flex', 'audit-filters', scope_of(c, ex, caller), ex, 'filters')['spec']['widgetData']['items']]
    base = ['audit-range-group', 'audit-namespace-group', 'audit-user-group']
    expect(p, 'no filter set: no Clear all (the range and the search are not filters of it)', (items({}), items({'range': '7d', 'q': 'x'})), (base, base))
    for key, value in [('auditNamespace', 'team-a'), ('auditUser', 'j.doe'), ('auditOutcome', 'failure')]:
        expect(p, f'{key} set: Clear all', items({key: value}), base + ['audit-clear-all'])
    ex = {'range': '7d', 'auditNamespace': 'team-a', 'auditUser': 'j.doe', 'auditOutcome': 'failure', 'auditKind': 'secrets', 'q': 'x', 'view': 'table', 'projects': 'team-a'}
    btn = tbi.resolved_widget(c, 'Button', 'audit-clear-all', facets(c, ex, ADMIN)[1], ex, 'clear all')['spec']['widgetData']
    expect(p, 'Clear all drops the namespace, user and outcome and keeps the range, the kind, the search, the view and the project',
           (btn['label'], btn['labelKey'], btn['actions']['navigate'][0]['path']),
           ('Clear all', 'app.shared.filters.clear-all', '/audit?range=7d&auditKind=secrets&projects=team-a&view=table&q=x'))
    page = lambda caller, ex={}: [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Flex', 'page-audit', records(c, ex, caller)[1], ex, 'page')['spec']['widgetData']['items']]
    full = ['audit-page-header', 'audit-scope-bar', 'audit-toolbar', 'audit-active-search', 'audit-stats', 'audit-main', 'audit-side']
    expect(p, 'a caller with no namespace: the header, the scope and the sentence, no figures, filters, search or records',
           page(NOBODY), ['audit-page-header', 'audit-scope-bar', 'audit-no-access'])
    expect(p, 'a caller with a namespace and an administrator: the whole page', (page(TEAM_A), page(ADMIN)), (full, full))
    sentence = tbi.resolved_widget(c, 'Paragraph', 'audit-no-access', {}, {}, 'no access')['spec']['widgetData']
    expect(p, 'the sentence is the one the records line gave, with its catalog key', (sentence['text'], sentence['textKey']), (NO_GRANT_NOTE, 'app.audit.note.no-access'))
    acts = tbi.resolved_widget(c, 'Flex', 'audit-record-actions-plain', {}, {}, 'plain actions')['spec']['widgetData']
    expect(p, 'Copy record and Close side by side, in one row', ([i['resourceRefId'] for i in acts['items']], acts.get('vertical')), (['audit-record-copy', 'audit-record-close'], None))
    return p


def check_read_at(c):
    """"Records read": the time ClickHouse gave with the OLDEST query of audit-records; no line where nothing was read."""
    p = []
    responses, ch = served()

    def older(step, seconds):
        def answer(path):
            out = copy.deepcopy(ch(path))
            for row in out.get('data', []):
                row['now_s'] = seconds
            return out
        return answer
    widget = lambda o: tbi.resolved_widget(c, 'Descriptions', 'audit-read-at', o, {}, 'records read')['spec']['widgetData']['items']
    card = lambda o: [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Card', 'audit-list-card', o, {}, 'list card')['spec']['widgetData']['items']]
    _, out, _ = records(c, {}, ADMIN)
    expect(p, 'a read trail says when it was read', bool(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', out.get('readAt') or '')), True)
    for step in ('rows', 'summary', 'breakdown'):
        mixed = dict(responses, **{step: older(step, 1000000000)})
        out2 = resolve(c.get('RESTAction', 'audit-records'), {}, mixed, ADMIN)[2]
        expect(p, f'the oldest query decides ({step} is older)', out2['readAt'], '2001-09-09T01:46:40Z')
    line = widget(out2)
    expect(p, 'the line: its key, the ISO time and the format the browser words', [(i['label'], i['labelKey'], i['value'], i['format']) for i in line],
           [('Records read', 'app.audit.records.read-at', '2001-09-09T01:46:40Z', 'ago')])
    expect(p, 'the records card draws it', 'audit-read-at' in card(out2), True)
    for step in ('rows', 'summary', 'trend', 'breakdown'):
        for label, answer in (('failed', Failure({'code': 500, 'message': 'x'})), ('answered a row without a time', older(step, 0))):
            got = resolve(c.get('RESTAction', 'audit-records'), {}, dict(responses, **{step: answer}), ADMIN)[2]
            expect(p, f'{step} {label}: no time, no line', (got['readAt'], widget(got)), ('', []))
    expect(p, 'the line is the first thing under the card title', card(out2)[0], 'audit-read-at')
    _, none, _ = records(c, {}, NOBODY)
    expect(p, 'nothing read: no time, no line, not drawn', (none['readAt'], widget(none), 'audit-read-at' in card(none)), ('', [], False))
    return p


def check_no_portal_changes(c):
    """"No changes made in the portal were recorded in this period": counted on the server, within the caller's namespaces, over the period, without the chips and the search."""
    p = []
    key, own = 'app.audit.records.no-portal-changes-cluster', 'app.audit.records.no-portal-changes'
    signin = rec(5 * 60 * 1000, 'team-a', 'j.doe', '', '', '', 'success', 200, action='authn.login.oidc', scope='github.com/krateo-platformops/authn/audit')
    change = rec(6 * 60 * 1000, 'team-a', 'j.doe', 'PATCH', 'githubrepos', 'r', 'success', 200, group='github.krateo.io')
    other = rec(7 * 60 * 1000, 'team-b', 'ada', 'PATCH', 'githubrepos', 'r', 'success', 200, group='github.krateo.io')
    wide = rec(8 * 60 * 1000, '', 'admin', 'PATCH', 'clusterroles', 'x', 'success', 200, group='rbac.authorization.k8s.io')

    def said(stored, caller, extras=None, **override):
        ch = FakeClickHouse(rows=stored)
        responses, _ = served(ch)
        responses.update(override)
        out = resolve(c.get('RESTAction', 'audit-records'), extras or {}, responses, caller)[2]
        items = [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Card', 'audit-list-card', out, extras or {}, 'list card')['spec']['widgetData']['items']]
        para = tbi.resolved_widget(c, 'Paragraph', 'audit-no-changes', out, extras or {}, 'no changes')['spec']['widgetData']
        return out['noChangesKey'], items.count('audit-no-changes'), items.count('audit-empty'), para
    k, n, _, para = said([signin], TEAM_A)
    expect(p, 'only sign-ins: said once, with the caller\'s own namespaces', (k, n, para['textKey'], para['type'], 'namespaces you can see' in para['text']), (own, 1, own, 'secondary', True))
    k, n, _, para = said([signin], ADMIN)
    expect(p, 'only sign-ins, a reader of everything: its own key, no word about namespaces', (k, n, 'namespaces' in para['text']), (key, 1, False))
    expect(p, 'one portal change: not said', said([signin, change], TEAM_A)[:2], ('', 0))
    expect(p, 'a change only in a namespace the caller may not see: said', said([signin, other], TEAM_A)[:2], (own, 1))
    expect(p, 'the same change for a reader of everything: not said', said([signin, other], ADMIN)[:2], ('', 0))
    for extras in ({'auditUser': 'nobody'}, {'auditOutcome': 'denied'}, {'q': 'zzz'}):
        expect(p, f'{extras} hides everything although changes exist: not said', said([change], TEAM_A, extras)[:3], ('', 0, 1))
    expect(p, 'the only change is cluster-wide, a reader of everything: not said', said([wide], ADMIN)[:2], ('', 0))
    expect(p, 'the only change is cluster-wide, a restricted reader: said', said([signin, wide], TEAM_A)[:2], (own, 1))
    expect(p, 'no records at all: one sentence, not two', said([], TEAM_A)[:3], (own, 1, 0))
    expect(p, 'the count refused: never said', said([signin], TEAM_A, portalChanges=Failure({'code': 403, 'message': 'forbidden'}))[:2], ('', 0))
    expect(p, 'the count failed, no records: the page\'s own sentence stays', said([], TEAM_A, portalChanges=Failure({'code': 500, 'message': 'x'}))[:3], ('', 0, 1))
    expect(p, 'the records could not be read: never said', said([signin], TEAM_A, rows=Failure({'code': 500, 'message': 'x'}))[:2], ('', 0))
    expect(p, 'nothing may be read: never said', said([signin], NOBODY)[:2], ('', 0))
    return p


def check_filter_chips(c):
    p = []
    ex = {'range': '7d', 'auditUser': 'j.doe', 'projects': 'team-a'}
    _, fac = facets(c, ex, ADMIN)
    ns = tbi.resolved_widget(c, 'Listy', 'audit-namespace-chips', fac, ex, 'namespace chips')['spec']['widgetData']['dataSource']
    # The chips follow the OTHER filters: with the user j.doe chosen (all of whose records are in team-a, 4 of them in the 7 days) the namespace chips
    # name only team-a and count 4, and the outcome chips count the same 4 between them (2 + 1 + 1). That the two add up to one number is the check
    # that a chip never counts what the filters beside it have taken away.
    expect(p, 'namespace chips with counts', [(x['label'], x['active'], x.get('count')) for x in ns],
           [('All', True, None), ('team-a', False, 4)])
    expect(p, 'a namespace chip keeps the other filters', ns[1]['route'], '/audit?range=7d&auditNamespace=team-a&auditUser=j.doe&projects=team-a')
    expect(p, '"All" clears only its own filter', ns[0]['route'], '/audit?range=7d&auditUser=j.doe&projects=team-a')
    users = tbi.resolved_widget(c, 'Listy', 'audit-user-chips', fac, ex, 'user chips')['spec']['widgetData']['dataSource']
    expect(p, 'user chips', [(x['label'], x['active']) for x in users][:3], [('All', False), ('admin', False), ('j.doe', True)])
    oc = tbi.resolved_widget(c, 'Listy', 'audit-outcome-chips', fac, {'auditOutcome': 'failure'}, 'outcome chips')['spec']['widgetData']['dataSource']
    expect(p, 'outcome chips, in the library\'s order', [(x['label'], x['active'], x.get('count')) for x in oc],
           [('All', False, None), ('Success', False, 2), ('Failure', True, 1), ('Denied', False, 1)])
    expect(p, 'the namespace chips and the outcome chips count the same records (the user filter narrows both)',
           sum(x['count'] for x in ns if x.get('count')), sum(x['count'] for x in oc if x.get('count')))
    expect(p, 'the closed outcome words and All name a catalog key beside the English label',
           [(x['label'], x.get('labelKey')) for x in oc],
           [('All', 'app.audit.outcome.all'), ('Success', 'app.audit.outcome.success'), ('Failure', 'app.audit.outcome.failure'), ('Denied', 'app.audit.outcome.denied')])
    expect(p, 'an outcome chip route', oc[3]['route'], '/audit?range=24h&auditOutcome=denied')
    plus = tbi.widget(c, 'Listy', 'audit-user-chips', 'dataSource', fac, {'auditUser': 'a+b/c='})[-1]
    expect(p, 'a user value with + / = is @uri-encoded in the route', (plus['label'], plus['route']),
           ('a+b/c=', '/audit?range=24h&auditUser=a%2Bb%2Fc%3D'))
    bad = tbi.widget(c, 'Listy', 'audit-namespace-chips', 'dataSource', fac, {'auditNamespace': "x' OR 1=1"})
    expect(p, 'a refused value gets no chip', "x' OR 1=1" in [x['label'] for x in bad], False)
    # The range is a URL-bound Segmented: the frontend writes ?range= and keeps every other param, so
    # there is no route to build here; what the chart owns is the param, the options and the default.
    rng = tbi.resolved_widget(c, 'Segmented', 'audit-range', {}, ex, 'range')['spec']['widgetData']
    expect(p, 'the range: ?range=, 1h 24h 7d 30d, 24h when absent',
           (rng['queryParam'], [o['value'] for o in rng['options']], rng['defaultValue'], rng['ariaLabel']),
           ('range', ['1h', '24h', '7d', '30d'], '24h', 'Range'))
    _, rec_admin, _ = records(c, ex, ADMIN)
    pill = tbi.resolved_widget(c, 'Tag', 'audit-scope-pill', rec_admin, ex, 'scope pill (admin)')['spec']['widgetData']
    expect(p, 'admin scope pill', (pill['label'], pill['labelKey'], pill['color']),
           ('Your scope', 'app.audit.scope.all', 'gray'))
    expect(p, 'admin: no Ask for another namespace, nothing to ask for',
           [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Flex', 'audit-scope-bar', rec_admin, ex, 'scope bar (admin)')['spec']['widgetData']['items']],
           ['audit-scope-pill'])
    _, rec_ab, _ = records(c, {}, TEAM_AB)
    pill = tbi.resolved_widget(c, 'Tag', 'audit-scope-pill', rec_ab, {}, 'scope pill (member)')['spec']['widgetData']
    expect(p, 'member scope pill names their namespaces', (pill['label'], pill['labelKey'], pill['labelParams']),
           ('Your scope', 'app.audit.scope.namespaces', {'count': 2, 'names': 'team-a, team-b', 'more': 0}))
    expect(p, 'member: the bar is the pill and the flex that offers another namespace, whatever the menu says',
           [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Flex', 'audit-scope-bar', rec_ab, {}, 'scope bar (member)')['spec']['widgetData']['items']],
           ['audit-scope-pill', 'audit-scope-ask-namespace'])
    expect(p, 'member without Raise a request in the menu: the sentence that an administrator can grant another namespace, no button to nowhere',
           drawn(c, 'audit-scope-ask-namespace', raise_page(c, TEAM_AB), 'ask for another namespace (member, no menu)'), ['audit-scope-ask-administrator'])
    sentence = tbi.resolved_widget(c, 'Paragraph', 'audit-scope-ask-administrator', {}, {}, 'ask the administrator (member)')['spec']['widgetData']
    expect(p, 'the sentence and its key', (sentence['text'], sentence['textKey']),
           ('An administrator can grant you another namespace.', 'app.audit.scope.ask-administrator'))
    rec_sd = raise_page(c, TEAM_A_SD)
    req = tbi.resolved_widget(c, 'Button', 'audit-scope-ask-namespace', {}, {}, 'ask for another namespace (member, menu)')['spec']['widgetData']
    expect(p, 'member with Raise a request in the menu: Ask for another namespace, to the service desk form with its topic',
           (req['labelKey'], req['actions']['navigate'][0]['path'], drawn(c, 'audit-scope-ask-namespace', rec_sd, 'ask for another namespace (member, menu)')),
           ('app.audit.scope.ask-namespace', '/service-desk/new?topic=another-namespace', ['audit-scope-ask-namespace']))
    # The menu read has four answers: yes, no because the page is not installed, no because the apiserver refused, and a read that failed without saying (not a no: the way stays).
    expect(p, 'the menu read: yes, a page that is not installed (NotFound) and a refusal are "no", a failed read is "unchecked", never "no"',
           [raise_page(c, TEAM_A_SD, page)['raiseState'] for page in ('yes', 'missing', 'refused', 'error')], ['yes', 'no', 'no', 'unchecked'])
    expect(p, 'a read that failed is not a missing page: the member still gets the button, never the sentence that says an administrator grants it',
           (drawn(c, 'audit-scope-ask-namespace', raise_page(c, TEAM_A_SD, 'error'), 'ask (member, read failed)'),
            drawn(c, 'audit-scope-ask-namespace', raise_page(c, TEAM_A_SD, 'missing'), 'ask (member, page missing)')),
           (['audit-scope-ask-namespace'], ['audit-scope-ask-administrator']))
    expect(p, 'a caller who may not read the page root is told "no" by the apiserver\'s own rule (the filter on the caller), whatever the page', raise_page(c, NOBODY)['raiseState'], 'no')
    expect(p, 'no grant, the read failed: the way to request access stays', drawn(c, 'audit-scope-ask-access', raise_page(c, NOBODY_SD, 'error'), 'ask for access (read failed)'), ['audit-scope-request'])
    # CONTROL: a flex that does not look at the answer gives the sentence-case member the button too (the cases above would fail)
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'audit-page')
        shutil.copytree(CHART, staged)
        path = os.path.join(staged, 'templates', 'flex.audit-scope-ask-namespace.yaml')
        text = open(path, encoding='utf-8').read()
        assert text.count('if .raiseState == "no" then') == 1, 'the control text is not in the flex'
        open(path, 'w', encoding='utf-8').write(text.replace('if .raiseState == "no" then', 'if false then'))
        old_flex = drawn(render(chart=staged), 'audit-scope-ask-namespace', raise_page(c, TEAM_AB), 'ask for another namespace (control)')
    expect(p, 'CONTROL: without the rule a member with no menu is offered a button to nowhere', old_flex, ['audit-scope-ask-namespace'])
    # THE SPLIT: the way to ask for more is read by RESTActions and widgets of its own. No widget reads both the audit trail and the menu, no RESTAction that reads the page root reads
    # outside data too, and audit-records has no step that reads a page.
    ra = c.get('RESTAction', 'audit-raise-page')
    expect(p, 'audit-raise-page reads the page root and nothing else, with no outside data',
           ([(s_['name'], s_.get('continueOnError'), 'endpointRef' in s_) for s_ in ra['spec']['api']]), [('raisePage', True, False)])
    for name in ('audit-records', 'audit-facets', 'audit-recent-by-resource', 'audit-unknown-sources'):
        expect(p, f'{name} reads no page root for the menu', [s_['name'] for s_ in c.get('RESTAction', name)['spec']['api'] if s_['name'] == 'raisePage'], [])
    readers = {}
    for w in [d for d in c.docs if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/')]:
        ref = (w.get('spec') or {}).get('apiRef') or {}
        if ref.get('name'):
            readers.setdefault(ref['name'], []).append(w['metadata']['name'])
    expect(p, 'only the two flexes that draw the way to ask read audit-raise-page', sorted(readers.get('audit-raise-page', [])), ['audit-scope-ask-access', 'audit-scope-ask-namespace'])
    outside = {n for n in readers if any('endpointRef' in s_ for s_ in c.get('RESTAction', n)['spec']['api'])}
    both = [w for w in readers.get('audit-raise-page', []) if any(w in readers[n] for n in outside)]
    expect(p, 'no widget reads the audit trail and the menu both', both, [])
    try:
        records(c, {'raisePage': True}, TEAM_A)
    except PermissionError:
        p.append('extras raisePage refused on audit-records although it is no stage of it any more')
    try:
        resolve(ra, {'raisePage': True}, dict(APISERVER), TEAM_A)
        p.append('extras raisePage resolved on audit-raise-page: a request can stand in for the stage')
    except PermissionError:
        pass
    many = dict(rec_ab, namespaces=[f'ns-{i}' for i in range(10)])
    pill = tbi.resolved_widget(c, 'Tag', 'audit-scope-pill', many, {}, 'scope pill (ten namespaces)')['spec']['widgetData']
    expect(p, 'ten namespaces: eight named, then "and 2 more"', (pill['label'], pill['labelKey'], pill['labelParams']['more'], pill['labelParams']['count']),
           ('Your scope', 'app.audit.scope.namespaces-more', 2, 10))
    _, fac_none = facets(c, {}, NOBODY)
    tbi.resolved_widget(c, 'PageHeader', 'audit-page-header', {}, {}, 'header')
    for name in ('audit-namespace-chips', 'audit-user-chips', 'audit-outcome-chips'):
        tbi.resolved_widget(c, 'Listy', name, fac_none, {}, f'{name} (no namespace)')
    return p


def check_records_with_no_user(c):
    """rest-dynamic-controller writes no user.name (2 rows on the demo cluster). Such a record reads "—"
    in the User column, its chip reads "—" and filters to exactly those records, and no chip is ever
    empty."""
    p = []
    _, fac = facets(c, {}, ADMIN)
    expect(p, 'the user facet counts them under (none)', [(x['name'], x['count']) for x in fac['facets']['users']],
           [('admin', 4), ('j.doe', 4), ('(none)', 2), ('ci-bot', 1)])
    users = tbi.resolved_widget(c, 'Listy', 'audit-user-chips', fac, {}, 'user chips (no user)')['spec']['widgetData']['dataSource']
    expect(p, 'user chips', [(x['label'], x.get('count')) for x in users],
           [('All', None), ('admin', 4), ('j.doe', 4), ('— (no user name)', 2), ('ci-bot', 1)])
    expect(p, 'the no-user chip is keyed as the top users line is (same words, same key)', (users[3].get('labelKey'), users[3]['label']), ('app.audit.top.no-user', '— (no user name)'))
    expect(p, 'the no-user chip route', users[3]['route'], '/audit?range=24h&auditUser=%28none%29')
    for name in ('audit-namespace-chips', 'audit-user-chips', 'audit-outcome-chips'):
        labels = [x['label'] for x in tbi.widget(c, 'Listy', name, 'dataSource', fac, {})]
        if any(lbl.strip() == '' for lbl in labels):
            p.append(f'{name}: an empty chip {labels}')
    reqs, out, _ = records(c, {'auditUser': '(none)'}, ADMIN)
    expect(p, '?auditUser=(none): accepted', out['rejected'], [])
    expect(p, '?auditUser=(none): decoded once', sql_of(reqs[0][1]) if reqs else None,
           ROWS_SQL.format(window='24 HOUR', access='', cond=" AND " + ACTOR + " = ''"))
    if reqs and (unquote(sql_of(reqs[0][1])) != sql_of(reqs[0][1]) or '%25' in reqs[0][1]):
        p.append('?auditUser=(none): not encoded exactly once')
    rows = table(c, out, {'auditUser': '(none)'}, 'audit-records (no user)')
    expect(p, '?auditUser=(none): exactly the records with no user', sorted(cells(r)['name']['stringValue'] for r in rows),
           ['nameless', 'storefront-web'])
    expect(p, 'their User cells', col(rows, 'user'), ['—', '—'])
    rdc = [cells(r) for r in rows if cells(r)['resource']['stringValue'].startswith('Repo ')]
    expect(p, 'the rest-dynamic-controller row: no trace', [x['trace']['stringValue'] for x in rdc],
           ['No trace arrived'])
    # A controller writing to an external system acts for no person: its blank user is expected
    # (installer#415). On the demo cluster's shape — 2 complete snowplow rows, 2 rest-dynamic-controller
    # rows with no user — the note says nothing about missing fields, and the check passes.
    shape_demo = [
        rec(10 * 60 * 1000, 'team-a', 'admin', 'PATCH', 'alerts', 'a1', 'success', 200, group='observability.krateo.io',
            trace=TRACE_KEPT_SYS),
        rec(20 * 60 * 1000, 'team-a', 'admin', 'POST', 'githubrepos', 'r1', 'success', 201, group='github.krateo.io'),
        rec(30 * 60 * 1000, 'team-a', '', 'POST', '', 'r1', 'success', 201, group='github.krateo.io', kind='Repo',
            action='rest.write', scope=RDC, extra={'server.address': 'api.github.com'}),
        rec(40 * 60 * 1000, 'team-a', '', 'PATCH', '', 'r1', 'success', 200, group='github.krateo.io', kind='Repo',
            action='rest.write', scope=RDC, extra={'server.address': 'api.github.com'}),
    ]
    _, out_demo, _ = records(c, {}, ADMIN, FakeClickHouse(rows=shape_demo))
    expect(p, "the demo cluster's shape: nothing counted incomplete", (out_demo['counts']['unread'], out_demo['counts']['classifiedUnread'],
                                                         out_demo['check']), (0, 0, True))
    if 'lack' in out_demo['noteDetail'] or 'Row-count check' in out_demo['noteDetail'] or 'incomplete' in out_demo['note']:
        p.append(f"the demo cluster's shape: the note speaks of the rest-dynamic-controller rows: {out_demo['note']!r} {out_demo['noteDetail']!r}")
    expect(p, "the demo cluster's shape: their User cells", col(table(c, out_demo, {}, 'audit-records (demo-cluster shape)'), 'user'),
           ['admin', 'admin', '—', '—'])
    # A blank user on a SNOWPLOW record is a real gap: a caller always exists there.
    gap = shape_demo + [rec(50 * 60 * 1000, 'team-a', '', 'PATCH', 'alerts', 'a2', 'success', 200,
                          group='observability.krateo.io')]
    _, outgap, _ = records(c, {}, ADMIN, FakeClickHouse(rows=gap))
    expect(p, 'a snowplow record with no user: counted', (outgap['counts']['unread'], outgap['counts']['classifiedUnread'],
                                                          outgap['check']), (1, 1, True))
    if '1 record lacks a field this page reads' not in outgap['noteDetail']:
        p.append(f'a snowplow record with no user is not named in the note detail: {outgap["noteDetail"]!r}')
    act = tbi.widget(c, 'Listy', 'audit-user-chips', 'dataSource', fac, {'auditUser': '(none)'})
    expect(p, 'the no-user chip is active while it filters', [x['label'] for x in act if x['active']], ['— (no user name)'])
    reqs, out, _ = records(c, {'auditUser': '(none)'}, TEAM_A)
    expect(p, 'a member filtering to no user stays narrowed', sql_of(reqs[0][1]) if reqs else None,
           ROWS_SQL.format(window='24 HOUR', access=acc('team-a'), cond=" AND " + ACTOR + " = ''"))
    return p


def check_64bit_integers_quoted_or_not(c):
    p = []
    views = []
    for quoted in (True, False):
        ch = FakeClickHouse(quoted=quoted)
        _, out, _ = records(c, {}, ADMIN, ch)
        _, fac = facets(c, {}, ADMIN, FakeClickHouse(quoted=quoted))
        _, full, _ = records_all(c, {}, ADMIN, FakeClickHouse(quoted=quoted))
        views.append((table(c, out, {}, f'audit-records (quoted={quoted})'), out['note'], out['check'],
                      tbi.widget(c, 'Listy', 'audit-namespace-chips', 'dataSource', fac, {}),
                      full['stats'], full['trend'], full['byOutcome'], full['topUsers'], full['topNamespaces']))
    expect(p, 'unquoted == quoted', views[1], views[0])
    # The fixtures really are the two shapes, for rows, summary and facets: ClickHouse's default quotes
    # 64-bit integers, the demo cluster's 26.8 sends bare numbers.
    for quoted, kind in ((True, str), (False, int)):
        ch = FakeClickHouse(quoted=quoted)
        _, out, _ = records(c, {}, ADMIN, ch)
        raw_rows = ch('/?query=' + quote(ch.queries[0], safe=''))['data'] if ch.queries else []
        raw_sum = ch('/?query=' + quote(ch.queries[1], safe=''))['data'] if len(ch.queries) > 1 else []
        shapes = {type(raw_rows[0]['ts_ms']), type(raw_rows[0]['matched']), type(raw_sum[0]['total'])} if raw_rows and raw_sum else set()
        expect(p, f'quoted={quoted}: the fixture sends ts_ms, matched and total as {kind.__name__}', shapes, {kind})
        expect(p, f'quoted={quoted}: read as numbers', (type(out['rows'][0]['tsMs']), type(out['counts']['total'])), (int, int))
        fch = FakeClickHouse(quoted=quoted)
        _, fac = facets(c, {}, ADMIN, fch)
        raw_fac = fch('/?query=' + quote(fch.queries[0], safe=''))['data'] if fch.queries else []
        expect(p, f'quoted={quoted}: the facets fixture sends n as {kind.__name__}', {type(r['n']) for r in raw_fac}, {kind})
        expect(p, f'quoted={quoted}: facet counts read as numbers', {type(x['count']) for d in fac['facets'].values() for x in d}, {int})
    return p


def check_chart_conventions(c):
    p = []
    widgets = [d for d in c.docs if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/')]
    ras = [d for d in c.docs if d.get('kind') == 'RESTAction']
    for d in widgets + ras:
        expect(p, f'{d["kind"]} {d["metadata"]["name"]} namespace', d['metadata']['namespace'], NS)
    for d in widgets:
        want = KEY_EXTRAS + (REC_EXTRAS if (d['metadata']['name'] == 'audit-record' or d['metadata']['name'].startswith('audit-record-')) else [])
        if (d['spec'].get('keyExtras') or []) != want:
            p.append(f'{d["kind"]} {d["metadata"]["name"]}: keyExtras {d["spec"].get("keyExtras")}, want {want} in that order')
        if 'krateo.io/external-cache-ttl-seconds' in (d['metadata'].get('annotations') or {}):
            p.append(f'{d["kind"]} {d["metadata"]["name"]} opts into the external-TTL cache')
    for ra in ras:
        for step in ra['spec']['api']:
            if step.get('endpointRef'):
                expect(p, f'{ra["metadata"]["name"]}/{step["name"]} endpoint', step['endpointRef'],
                       {'name': 'clickhouse-portal-endpoint', 'namespace': RELEASE_NS})
                expect(p, f'{ra["metadata"]["name"]}/{step["name"]} verb', step.get('verb'), 'GET')
            elif not step.get('userAccessFilter') and not step.get('access'):
                p.append(f'{ra["metadata"]["name"]}/{step["name"]}: an apiserver stage with no userAccessFilter')
    ann = c.get('Flex', 'page-audit')['metadata']['annotations']
    expect(p, 'nav', {k: v for k, v in ann.items() if k.startswith('krateo.io/nav-')},
           {'krateo.io/nav-path': '/audit', 'krateo.io/nav-label': 'Audit', 'krateo.io/nav-label-key': 'app.audit.header.title', 'krateo.io/nav-icon': 'fa-clipboard-list',
            'krateo.io/nav-group': 'Observability', 'krateo.io/nav-group-key': 'app.portal.nav-group.observability', 'krateo.io/nav-order': '16'})
    expect(p, 'the page root names every param its widgets receive (krateo.io/filter-keys)',
           ann.get('krateo.io/filter-keys'), ','.join(KEY_EXTRAS))
    expect(p, 'and declares them itself', c.get('Flex', 'page-audit')['spec']['keyExtras'], KEY_EXTRAS)
    kinds = sorted((d['kind'], d['metadata'].get('namespace', ''), d['metadata']['name'])
                   for d in c.docs if not d.get('apiVersion', '').startswith(('widgets.', 'templates.')))
    expect(p, 'every non-page object the chart creates', kinds, [
        ('Namespace', '', NS),
        ('Role', NS, 'admins-read-audit-pages'), ('Role', NS, 'devs-read-audit-pages'),
        ('RoleBinding', NS, 'admins-read-audit-pages'), ('RoleBinding', NS, 'devs-read-audit-pages')])
    # decided 2026-11-10: the table caption is a sentence in plain text, like the Traces tab's; the eyebrow
    # (uppercase since frontend#654) is for the four short chip-group labels only.
    expect(p, 'paragraph variants', {n: c.get('Paragraph', n)['spec']['widgetData'].get('variant') for n in
                                     ['audit-table-caption', 'audit-range-label', 'audit-namespace-label',
                                      'audit-user-label']},
           {'audit-table-caption': None, 'audit-range-label': 'eyebrow', 'audit-namespace-label': 'eyebrow',
            'audit-user-label': 'eyebrow'})
    expect(p, 'the caption is muted, like the Traces caption (type: secondary)',
           c.get('Paragraph', 'audit-table-caption')['spec']['widgetData'].get('type'), 'secondary')
    role = c.get('Role', 'devs-read-audit-pages')
    expect(p, 'what a reader group may do there', role['rules'], [
        {'apiGroups': ['widgets.templates.krateo.io'], 'resources': ['*'], 'verbs': ['get', 'list']},
        {'apiGroups': ['templates.krateo.io'], 'resources': ['restactions'], 'verbs': ['get']}])
    other = render(values={'readerGroups': ['admins', 'devs', 'tenants'], 'namespace': 'audit-x', 'traceNamespace': 'obs-x'})
    expect(p, 'readerGroups replaces the default', sorted(s['name'] for d in other.docs if d['kind'] == 'RoleBinding'
                                                         for s in d['subjects']), ['admins', 'devs', 'tenants'])
    expect(p, 'traceNamespace reaches the trace page check (a list of that one name, in both RESTActions that decide the trace link)',
           [[s_['path'] for s_ in other.get('RESTAction', n)['spec']['api'] if s_['name'] == 'tracePage'] for n in ('audit-records', 'audit-record')],
           [['/apis/widgets.templates.krateo.io/v1beta1/namespaces/obs-x/flexes?fieldSelector=metadata.name%3Dpage-trace-detail']] * 2)
    expect(p, 'namespace reaches the cluster-scope check',
           [s['path'] for s in other.get('RESTAction', 'audit-facets')['spec']['api'] if s['name'] == 'allNamespaces'],
           ['/api/v1/namespaces/audit-x'])
    for bad in ["x/../y", 'Bad_NS', '']:
        try:
            render(values={'traceNamespace': bad})
            p.append(f'traceNamespace={bad!r} rendered')
        except SystemExit as exc:
            if 'traceNamespace' not in str(exc):
                p.append(f'traceNamespace={bad!r} failed for another reason: {str(exc)[-200:]}')
    return p


def ask(href):
    """(the path and query the link opens with ?ask removed, the decoded prompt)."""
    path, _, query = href.partition('?')
    pairs = [kv.split('=', 1) for kv in query.split('&') if kv]
    prompt = unquote(dict(pairs).get('ask', ''))
    kept = '&'.join(f'{k}={v}' for k, v in pairs if k != 'ask')
    return (path + ('?' + kept if kept else ''), prompt)


ASK_TAIL = (' Point out anything unusual — failures, denials, one user changing far more than the rest — '
            'and what I should check.')


def check_agentiko_ask(c):
    """"Ask Agentiko →" in the header: /audit with every current filter kept, and a prompt about the
    window the facets count. Each count follows the chips beside it, and a chosen filter is NAMED. A refused filter, no granted namespace and a failed read each say what happened."""
    p = []
    _, out = facets(c, {}, ADMIN)
    href, prompt = ask(out['askHref'])
    expect(p, 'admin: self page, the window', href, '/audit?range=24h')
    expect(p, 'admin: the window\'s counts, users and namespaces', prompt,
           'Summarise the audit trail for the last 24 hours: 8 success, 2 failure, 1 denied; the most active users are '
           'admin (4), j.doe (4), records with no user name (2), ci-bot (1), in team-a (5), team-b (2), demo-system (1), '
           'krateo-system (1), old-team (1).' + ASK_TAIL)
    # The prompt talks about what the person is looking at: with the user j.doe chosen the outcome and namespace numbers are j.doe's own (the same
    # 2 + 1 + 1 and team-a 4 the chips show), and the user is named.
    _, out = facets(c, {'range': '7d', 'auditUser': 'j.doe'}, ADMIN)
    _, prompt = ask(out['askHref'])
    expect(p, 'a user chosen: the prompt counts their records and names the filter',
           ('7 days: 2 success, 1 failure, 1 denied;' in prompt, 'in team-a (4).' in prompt, 'user "j.doe"' in prompt), (True, True, True))
    ex = {'range': '7d', 'auditNamespace': 'team-a', 'auditOutcome': 'failure', 'auditUser': 'a+b/c=', 'projects': 'team-a'}
    _, out = facets(c, ex, ADMIN)
    href, prompt = ask(out['askHref'])
    expect(p, 'filtered: every filter kept, in the chips\' order, a + / = encoded',
           href, '/audit?range=7d&auditNamespace=team-a&auditOutcome=failure&auditUser=a%2Bb%2Fc%3D&projects=team-a')
    expect(p, 'filtered: the window is the chosen range', prompt.startswith('Summarise the audit trail for the last 7 days: '), True)
    expect(p, 'filtered: the chosen filters are named', prompt.endswith(
        ' On the page I am looking at the records for namespace "team-a", user "a+b/c=" and outcome "failure".' + ASK_TAIL), True)
    _, out = facets(c, {'range': '1h'}, TEAM_AB)
    expect(p, 'member: says whose records', ask(out['askHref'])[1],
           'Summarise the audit trail for the last hour in the namespaces whose audit trail I can read: 1 success, '
           '1 failure, 0 denied; the most active users are j.doe (2), in team-a (2).' + ASK_TAIL)
    # Empty: a window with no record in it.
    _, out = facets(c, {}, ADMIN, FakeClickHouse(rows=[]))
    expect(p, 'empty window', ask(out['askHref'])[1],
           'The audit trail holds no records for the last 24 hours. Tell me whether that is expected on this platform, '
           'or whether audit records are not being written.')
    # A FAILED READ IS NOT AN EMPTY TRAIL.
    responses, _ = served()
    responses['facets'] = lambda path: None
    _, _, out = resolve(c.get('RESTAction', 'audit-facets'), {'range': '30d'}, responses, ADMIN)
    href, prompt = ask(out['askHref'])
    expect(p, 'failed read: still the same page', href, '/audit?range=30d')
    expect(p, 'failed read: says so', prompt.startswith('The audit trail for the last 30 days could not be read from ClickHouse ('), True)
    expect(p, 'failed read: the error, and what to do', prompt.endswith('). Explain what that means and what to check.'), True)
    expect(p, 'failed read: no claim about records', 'no records' in prompt or 'Summarise' in prompt, False)
    _, out = facets(c, {}, NOBODY)
    expect(p, 'no namespace', ask(out['askHref'])[1],
           "No namespace's audit trail has been shared with me, so the audit page shows me no records. "
           'Explain what access I need to read it and who can grant it.')
    reqs, out = facets(c, {'auditNamespace': "x' OR 1=1", 'auditOutcome': 'failure'}, ADMIN)
    href, prompt = ask(out['askHref'])
    expect(p, 'refused filter: no request', reqs, [])
    expect(p, 'refused filter: says which, never the value', prompt,
           'This audit page refused the namespace filter in its address, because it holds characters the page does '
           'not accept, so nothing was read. Explain which values that filter takes.')
    expect(p, 'refused filter: the link keeps the address, encoded', href,
           '/audit?range=24h&auditNamespace=x%27%20OR%201%3D1&auditOutcome=failure')
    # The Button: the RA's link, or the page; and the header carries it.
    _, out = facets(c, {}, ADMIN)
    btn = tbi.resolved_widget(c, 'Button', 'audit-ask-agentiko', out, {}, 'ask button')['spec']['widgetData']
    expect(p, 'button: the RA\'s link', btn['actions']['navigate'][0]['path'], out['askHref'])
    expect(p, 'button: label and intent', (btn['label'], btn['intent']), ('Ask Agentiko →', 'agentiko'))
    expect(p, 'button, no data: the page', tbi.widget(c, 'Button', 'audit-ask-agentiko', 'actions', {}, {})['navigate'][0]['path'], '/audit')
    hdr = tbi.resolved_widget(c, 'PageHeader', 'audit-page-header', out, {}, 'header with ask')['spec']['widgetData']
    expect(p, 'header carries the button', [i['resourceRefId'] for i in hdr['items']], ['audit-ask-agentiko'])
    expect(p, 'button keyExtras', c.get('Button', 'audit-ask-agentiko')['spec']['keyExtras'], KEY_EXTRAS)
    return p


# ---------------------------------------------------------------------------------------------
# The A4 dashboard: layout, figures, cards, charts, search
# ---------------------------------------------------------------------------------------------

def wd(c, kind, name, out, extras=None, label=None):
    return tbi.resolved_widget(c, kind, name, out, extras or {}, label or f'{kind} {name}')['spec']['widgetData']


def ids(items):
    return [i['resourceRefId'] for i in items]


def figures(out):
    return [(s['title'], s['value'], s['detail'], s['tone']) for s in out['stats']]


def looks(out):
    """Each figure's computed colour and border (portal.tileDefs)."""
    return [(s['color'], s['highlight']) for s in out['stats']]


def check_dashboard_layout(c):
    """Mockup A4: header, toolbar (filters 18/24, search 6/24), the five figures, then the records card over the full width (its
    table has eight columns) and the charts in a row of their own beneath it."""
    p = []
    _, out, _ = records_all(c, {}, ADMIN)
    expect(p, 'the page', ids(wd(c, 'Flex', 'page-audit', out)['items']),
           ['audit-page-header', 'audit-scope-bar', 'audit-toolbar', 'audit-active-search', 'audit-stats', 'audit-main', 'audit-side'])
    bar = wd(c, 'Row', 'audit-toolbar', out)
    expect(p, 'the toolbar: the filters left, the search in a quarter, stacked when narrow',
           (bar['alignment'], [(i['resourceRefId'], i['size'], i['xs'], i['xxl']) for i in bar['items']]),
           ('middle', [('audit-filters', 18, 24, 18), ('audit-search-wrap', 6, 24, 6)]))
    expect(p, 'the filters: range, namespace and user (the outcome chips head the records card)',
           ids(wd(c, 'Flex', 'audit-filters', out)['items']), ['audit-range-group', 'audit-namespace-group', 'audit-user-group'])
    expect(p, 'the filters wrap', wd(c, 'Flex', 'audit-filters', out).get('wrap'), True)
    expect(p, 'the search wrap holds the search', ids(wd(c, 'Flex', 'audit-search-wrap', out)['items']), ['audit-search'])
    search = wd(c, 'Input', 'audit-search', out)
    expect(p, 'the search writes ?q= on Enter, at the standard size',
           (search['name'], search['queryParam'], search['allowClear'], search['size'], search['placeholder']),
           ('q', 'q', True, 'middle', 'Search records · press Enter'))
    row = wd(c, 'Row', 'audit-main', out)
    expect(p, 'the records over the full width',
           (row['alignment'], [(i['resourceRefId'], i['size'], i['xs']) for i in row['items']]),
           ('top', [('audit-list-card', 24, 24)]))
    card = wd(c, 'Card', 'audit-list-card', out)
    expect(p, 'the records card: the unknown-sources line (an administrator only), outcome chips, the cards, then the note, whose records, completeness; Summary | Full list top right',
           (card['title'], card['titleVariant'], card['extraRefId'], ids(card['items'])),
           ('Records', 'eyebrow', 'audit-view',
            ['audit-read-at', 'audit-unknown-sources', 'audit-outcome-chips', 'audit-signins-chip', 'audit-cards', 'audit-note-keyed', 'audit-note-detail-collapse', 'audit-completeness']))
    _, tbl, _ = records_all(c, {'view': 'table'}, ADMIN)
    expect(p, '?view=table: the table under its caption instead of the cards',
           ids(wd(c, 'Card', 'audit-list-card', tbl, {'view': 'table'})['items']),
           ['audit-read-at', 'audit-unknown-sources', 'audit-outcome-chips', 'audit-signins-chip', 'audit-table-caption', 'audit-records', 'audit-note-keyed', 'audit-note-detail-collapse', 'audit-completeness'])
    view = tbi.resolved_widget(c, 'Segmented', 'audit-view', {}, {'view': 'table'}, 'view')['spec']['widgetData']
    expect(p, 'the view: exactly "Summary" and "Full list" on ?view=, Summary when absent',
           (view['queryParam'], [(o['value'], o['label']) for o in view['options']], view['defaultValue']),
           ('view', [('summary', 'Summary'), ('table', 'Full list')], 'summary'))
    expect(p, 'the records answer no longer builds view routes', 'viewChips' in tbl, False)
    side = wd(c, 'Row', 'audit-side', out)
    expect(p, 'the charts: four, a quarter each on a wide screen, two to a row on a tablet, one under another on a phone',
           (side['alignment'], [(i['resourceRefId'], i['size'], i['xs'], i['md'], i['xxl']) for i in side['items']]),
           ('stretch', [(n, 6, 24, 12, 6) for n in ('audit-activity-card', 'audit-outcomes-card', 'audit-users-card', 'audit-namespaces-card')]))
    for name, title, child in (('audit-activity-card', 'Activity', 'audit-activity'), ('audit-outcomes-card', 'Outcomes', 'audit-outcomes'),
                               ('audit-users-card', 'Top users', 'audit-top-users'),
                               ('audit-namespaces-card', 'Top namespaces', 'audit-top-namespaces')):
        w = wd(c, 'Card', name, out)
        expect(p, f'{name}', (w['title'], w['titleVariant'], ids(w['items'])), (title, 'eyebrow', [child]))
    _, empty, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=[]))
    expect(p, 'an empty window: no chart card', ids(wd(c, 'Row', 'audit-side', empty, {}, 'side (empty window)')['items']), [])
    _, notrend, _ = records_all(c, {}, ADMIN, broken=('trend',))
    expect(p, 'the trend unread: its card left out, the rest stay', ids(wd(c, 'Row', 'audit-side', notrend, {}, 'side (trend failed)')['items']),
           ['audit-outcomes-card', 'audit-users-card', 'audit-namespaces-card'])
    _, nobd, _ = records_all(c, {}, ADMIN, broken=('breakdown',))
    expect(p, 'the breakdown unread: only the activity stays, over the whole row', [(i['resourceRefId'], i['size'], i['md'], i['lg'], i['xxl']) for i in wd(c, 'Row', 'audit-side', nobd, {}, 'side (breakdown failed)')['items']],
           [('audit-activity-card', 24, 24, 24, 24)])
    expect(p, 'three charts share the row, a third each from 1600 px, two and one below (a chart is never squeezed to a quarter of 1240)', [(i['lg'], i['xxl']) for i in wd(c, 'Row', 'audit-side', notrend, {}, 'side (trend failed)')['items']], [(12, 8)] * 3)
    hdr = wd(c, 'PageHeader', 'audit-page-header', {})
    expect(p, 'header: the sentence under the title (a literal and its key, the same for everyone) and the button alone', (hdr.get('subtitle'), hdr.get('subtitleKey'), ids(hdr['items'])),
           ('Sign-ins, and changes made through the portal when their recording is switched on: who, which object, and the outcome.', 'app.audit.header.subtitle-recorded', ['audit-ask-agentiko']))
    # Every container accepts the kinds it holds (a Row takes no inputs: hence the search wrap).
    for d in c.docs:
        if not d.get('apiVersion', '').startswith('widgets.templates.krateo.io/'):
            continue
        allowed = (d['spec'].get('widgetData') or {}).get('allowedResources')
        for ref in (d['spec'].get('resourcesRefs') or {}).get('items') or []:
            # [] is unconstrained (the Table's own enum lists what a CELL holds, not the Card an action opens), absent is not.
            # A Listy has no such field (Listy.schema.json): the refs it lists are only ever opened by an action, never drawn in it.
            if d['kind'] == 'Listy':
                continue
            if allowed is None or (allowed and ref['resource'] not in allowed):
                p.append(f'{d["kind"]} {d["metadata"]["name"]}: allowedResources {allowed} misses {ref["resource"]} ({ref["id"]})')
    return p


def check_figures(c):
    p = []
    _, out, _ = records_all(c, {}, ADMIN)
    # THE "UNTRACED" FIGURE IS THE TABLE'S OWN WORD: as many as the rows the table says "No trace arrived" for (a record with no kept trace), whatever its writer declared.
    nt = lambda o, extras={}: sum(cells(r)['trace']['stringValue'] == 'No trace arrived' for r in table(c, o, extras, 'audit-records (untraced figure)'))
    expect(p, 'the Untraced figure equals the table rows that say "No trace arrived" (all records fit on the page)', (figures(out)[4][1], nt(out)), (str(nt(out)), nt(out)))
    old_rule = with_file('restaction.audit-records.yaml', 'value: ([$shown - $c.linked, 0] | max), detail:', 'value: $c.untraced, detail:')
    _, oo, _ = records_all(old_rule, {}, ADMIN)
    expect(p, 'CONTROL: with the old rule (the writers\' flag) the figure is 6 and no longer the rows that say "No trace arrived"', (figures(oo)[4][1], figures(oo)[4][1] == str(nt(out))), ('6', False))
    expect(p, 'the five figures (admin, 24h)', figures(out),
           [('Records', '11', 'in the last 24 hours', 'records'), ('Success', '8', '73% of records', 'success'),
            ('Failure', '2', '18% of records', 'failure'), ('Denied', '1', '9% of records', 'denied'),
            ('Untraced', str(nt(out)), 'no trace has arrived for them', 'untraced')])
    stats = wd(c, 'Listy', 'audit-stats', out)
    cards = wd(c, 'Listy', 'audit-cards', out)
    cmap = cards['itemTemplate']['color']
    reqb = tbi.resolved_widget(c, 'Button', 'audit-scope-request', out, {}, 'request access button')['spec']['widgetData']
    expect(p, 'Request access is outlined: Ask Agentiko in the header is the one filled button', reqb.get('type'), 'default')
    expect(p, 'figures are statistic tiles, colour and border from the data (portal.tileDefs)',
           (stats['itemTemplate']['rowVariant'], stats['itemTemplate']['color'], stats['itemTemplate'].get('highlight')),
           ('statistic', {'value': '{color}'}, '{highlight}'))
    # Colour marks the exceptions (decided 2026-11-26): a success is gray, only Failure and Denied are coloured.
    expect(p, '... which is the outcome tag\'s', cmap['map'], {'success': 'gray', 'failure': 'red', 'denied': 'orange', 'unknown': 'violet', 'started': 'blue'})
    expect(p, 'above 0, Failure and Denied wear their card colour, highlighted; Records, Success and Untraced neutral',
           looks(out), [('', False), ('', False), (cmap['map']['failure'], True), (cmap['map']['denied'], True), ('', False)])
    # A chart is read by telling its series apart (audit finding 55): Success is green in the donut and the bars (the tag and
    # the figures leave it uncoloured), Failure and Denied keep the tag's colours, and Other is a gray of its own.
    charts = {'success': 'green', 'failure': 'red', 'denied': 'orange'}
    pm = c.get('PieChart', 'audit-outcomes')['spec']['widgetData']['colorMap']
    expect(p, 'the donut\'s colour map lists only the outcomes that occur (the legend shows what the map names)', sorted(wd(c, 'PieChart', 'audit-outcomes', out)['colorMap']), sorted({x['outcome'] for x in out['byOutcome']}))
    expect(p, 'the donut and the activity bars use the same colours',
           ({k.lower(): v for k, v in pm.items() if k in ('Success', 'Failure', 'Denied')},
            {k.lower(): v for k, v in wd(c, 'BarChart', 'audit-activity', out)['colorMap'].items()},
            pm['Other']),
           (charts, charts, 'gray'))
    expect(p, 'Not known and Started have a colour of their own in the donut (violet, blue)',
           {k: pm[k] for k in ('Not known', 'Started')}, {'Not known': 'violet', 'Started': 'blue'})
    expect(p, 'no two slices share a colour', len(set(pm.values())), 6)
    # The legend lists only the outcomes that occur (a legend entry with no slice says something that is not there).
    occurring = [x['outcome'] for x in out['byOutcome']]
    expect(p, 'the donut legend lists exactly the outcomes that occur, with their keys',
           [x['value'] for x in wd(c, 'PieChart', 'audit-outcomes', out)['legendLabels']], [v for v in ('Success', 'Failure', 'Denied', 'Not known', 'Started', 'Other') if v in occurring])
    expect(p, 'CONTROL: with every outcome present the legend has all six', len(wd(c, 'PieChart', 'audit-outcomes', dict(out, byOutcome=[{'outcome': v, 'count': 1} for v in ('Success', 'Failure', 'Denied', 'Not known', 'Started', 'Other')]))['legendLabels']), 6)
    _, fo, _ = records_all(c, {'auditOutcome': 'failure'}, ADMIN)
    expect(p, 'the figures follow the chips', [x[1] for x in figures(fo)], ['2', '0', '2', '0', str(nt(fo, {'auditOutcome': 'failure'}))])
    _, kept_only, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=[rec(60 * 1000, 'krateo-system', 'admin', 'PATCH', 'alerts', 'example-alert', 'success', 200, group='observability.krateo.io', trace=TRACE_KEPT_SYS)]))
    expect(p, 'every record with a kept trace: Untraced is 0 and says nothing', figures(kept_only)[4][1:], ('0', '', 'untraced'))
    expect(p, 'previews (dry runs) are in neither the table nor the figure', (out['counts']['previews'] > 0, figures(out)[4][1]), (True, str(nt(out))))
    expect(p, 'a zero figure keeps its tone', [x[3] for x in figures(fo)], ['records', 'success', 'failure', 'denied', 'untraced'])
    expect(p, 'Denied at 0: neutral and plain, never orange (at 1 above: orange, highlighted)', looks(fo)[3], ('', False))
    _, o30, _ = records_all(c, {'range': '30d'}, ADMIN)
    expect(p, '30d: the window widens', [x[1] for x in figures(o30)][:2], ['12', '9'])
    expect(p, '30d: records older than the 7 days traces are kept for count as "no trace", as the table says', (figures(o30)[4][1], nt(o30, {'range': '30d'}) > nt(out)), (str(nt(o30, {'range': '30d'})), True))
    _, bad, _ = records_all(c, {}, ADMIN, broken=('summary',))
    expect(p, 'summary unread: Records and Untraced say so; the outcomes stand', figures(bad),
           [('Records', '', 'could not be read', 'unread'), ('Success', '8', '', 'success'), ('Failure', '2', '', 'failure'),
            ('Denied', '1', '', 'denied'), ('Untraced', '', 'could not be read', 'unread')])
    expect(p, 'summary unread: the unread figures orange and highlighted', [looks(bad)[0], looks(bad)[4]], [('orange', True)] * 2)
    _, bad, _ = records_all(c, {}, ADMIN, broken=('breakdown',))
    expect(p, 'breakdown unread: the outcome figures say so', [x[1:] for x in figures(bad)][1:4],
           [('', 'could not be read', 'unread')] * 3)
    _, none, _ = records_all(c, {}, NOBODY)
    expect(p, 'no namespace: nothing read, never 0', {x[1:] for x in figures(none)}, {('', 'nothing was read', 'unread')})
    expect(p, 'no namespace: every figure orange and highlighted', set(looks(none)), {('orange', True)})
    wd(c, 'Listy', 'audit-stats', none, {}, 'figures (no namespace)')
    return p


def check_figure_routes(c):
    """A state tile (Success, Failure, Denied) opens the list filtered to that outcome: the outcome
    chip's own route, keeping every other filter, the view and the search. Records (a total),
    Untraced (not an outcome, no filter value) and a failed read are plain tiles (route "")."""
    p = []
    ex = {'range': '7d', 'auditUser': 'j.doe', 'auditNamespace': 'team-a', 'projects': 'team-a', 'view': 'table',
          'q': 'team', 'auditOutcome': 'failure'}
    _, out, _ = records_all(c, ex, ADMIN)
    _, fac = facets(c, ex, ADMIN)
    chips = {x['label']: x['route'] for x in
             tbi.resolved_widget(c, 'Listy', 'audit-outcome-chips', fac, ex, 'outcome chips (routes)')['spec']['widgetData']['dataSource']}
    tiles = {s['title']: s['route'] for s in out['stats']}
    for t in ('Success', 'Failure', 'Denied'):
        expect(p, f'{t} tile routes as its chip', tiles[t], chips.get(t, f'<no {t} chip>'))
    expect(p, 'the tile keeps range, filters, projects, view and search', tiles['Denied'],
           '/audit?range=7d&auditNamespace=team-a&auditOutcome=denied&auditUser=j.doe&projects=team-a&view=table&q=team')
    expect(p, 'an active tile still routes to its filter (no toggle)', tiles['Failure'],
           '/audit?range=7d&auditNamespace=team-a&auditOutcome=failure&auditUser=j.doe&projects=team-a&view=table&q=team')
    expect(p, 'Records and Untraced are not clickable', (tiles['Records'], tiles['Untraced']), ('', ''))
    _, z, _ = records_all(c, {'auditOutcome': 'failure'}, ADMIN)
    expect(p, 'a zero tile is still clickable', [s['route'] for s in z['stats'] if s['title'] == 'Success'],
           ['/audit?range=24h&auditOutcome=success'])
    for broken in (('summary',), ('breakdown',)):
        _, bad, _ = records_all(c, ex, ADMIN, broken=broken)
        expect(p, f'{broken[0]} unread: no route on an unread tile',
               [s['title'] for s in bad['stats'] if s['tone'] == 'unread' and s['route'] != ''], [])
    _, none, _ = records_all(c, {}, NOBODY)
    expect(p, 'nothing read: no tile clickable', {s['route'] for s in none['stats']}, {''})
    stats = wd(c, 'Listy', 'audit-stats', out, ex, 'figures (routes)')
    expect(p, 'the figures Listy navigates to {route}', stats['itemTemplate'].get('navigateTo'), '{route}')
    return p


def check_cards(c):
    p = []
    _, out, _ = records_all(c, {}, ADMIN)
    cards = wd(c, 'Listy', 'audit-cards', out)
    tpl = cards['itemTemplate']
    expect(p, 'card template', (tpl['rowVariant'], tpl['primaryText'], tpl['secondaryText'], tpl['subPrimaryText'],
                                tpl['subSecondaryText'], tpl['description'], tpl['navigateTo'], tpl['cardCta']),
           ('card', '{title}', '{outcome}', '{user}', '{when}', '{resourceShown}', '{href}', 'Open trace'))
    expect(p, 'the card\'s words are catalog messages by item field (title, outcome, resource)',
           [tpl[k] for k in ('primaryTextKeyField', 'primaryTextParamsField', 'secondaryTextKeyField', 'secondaryTextParamsField', 'descriptionKeyField', 'descriptionParamsField')],
           ['titleKey', 'titleParams', 'outcomeKey', 'outcomeParams', 'resourceKey', 'resourceParams'])
    ds = cards['dataSource']
    expect(p, 'one card per record, newest first', len(ds), 11)
    expect(p, 'a card leaves out what is not there: no dash in any text it draws', [(x['title'], k) for x in ds for k in ('title', 'user', 'when', 'resourceShown') if x[k] == '—' or x[k].startswith('— ') or x[k].endswith(' —') or ' — ' in x[k]], [])
    want0 = {'title': 'Update example-new-alert-check', 'titleKey': 'app.audit.cards.title-update', 'titleParams': {'target': 'example-new-alert-check', 'code': 'update'},
            'outcome': 'success · 200', 'outcomeKey': 'app.audit.table.outcome-success', 'outcomeParams': {'suffix': ' · 200'},
            'tone': 'success', 'user': 'admin', 'userKey': '', 'userParams': {}, 'when': 'krateo-system · {moment:' + '2026-11-09T10:04:12Z' + '}',
            'resourceShown': 'alerts · observability.krateo.io', 'resourceKey': '', 'resourceParams': ds[0]['resourceParams'],
            'href': f'/observability/traces/{TRACE_KEPT_SYS}'}
    expect(p, 'the newest: what, outcome, who, where and when (ISO: the browser writes it in the viewer\'s zone), the resource, the kept trace',
           {k: ds[0].get(k) for k in want0}, want0)
    by = {(x['title'], x['outcome']): x for x in ds}
    fail = by.get(('Create storefront-web', 'failure · 409'), {})
    expect(p, 'a failure is red; its trace was not kept: no link', (fail.get('tone'), fail.get('href')), ('failure', ''))
    rdc = [x for x in ds if x['resource'].endswith('on api.github.com')]
    expect(p, 'the rest-dynamic-controller write', [(x['title'], x['user'], x['resource']) for x in rdc],
           [('Create storefront-web', '', 'Repo · github.krateo.io, on api.github.com')])
    den = by.get(('storefront-web', 'denied'), {})
    expect(p, 'denied is orange; no method, no verb guessed', den.get('tone'), 'denied')
    expect(p, 'a cluster-scoped record: no namespace and no dash, only the time', [by.get(('Create audit-reader', 'success · 201'), {}).get('when')], ['{moment:' + '2026-11-09T05:04:12Z' + '}'])
    expect(p, 'the rest-dynamic-controller write is worded by message, resource and server as params',
           [(x['resourceKey'], x['resourceParams']) for x in rdc], [('app.audit.table.resource-on-server', {'server': 'api.github.com', 'resource': 'Repo · github.krateo.io'})])
    expect(p, 'a word the page does not know stays as the record has it: no key', by.get(('storefront-web', 'denied'), {}).get('titleKey'), '')
    _, ab, _ = records_all(c, {}, TEAM_AB)
    expect(p, 'kept but the trace page is not theirs: no link', {x['href'] for x in wd(c, 'Listy', 'audit-cards', ab)['dataSource']}, {''})
    # The cap: 48 cards, the Full list has the rest (all of them, or the latest 200).
    for n, more in ((60, '48 of 60 shown here. Full list has all 60.'), (250, '48 of 250 shown here. Full list has the latest 200.')):
        many = [rec(i * 60 * 1000, 'team-a', 'j.doe', 'PATCH', 'githubrepos', f'r{i}', 'success', 200, group='github.krateo.io')
                for i in range(n)]
        _, big, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=many))
        expect(p, f'{n} records: 48 cards', len(wd(c, 'Listy', 'audit-cards', big, {}, f'cards ({n})')['dataSource']), 48)
        expect(p, f'{n} records: the line under them', (big['more'], wd(c, 'Paragraph', 'audit-more', big, {}, f'more ({n})')['text']), (more, more))
        expect(p, f'{n} records: the card includes it', ids(wd(c, 'Card', 'audit-list-card', big, {}, f'records card ({n})')['items'])[:6],
               ['audit-read-at', 'audit-unknown-sources', 'audit-outcome-chips', 'audit-signins-chip', 'audit-cards', 'audit-more'])
        expect(p, f'{n} records: the table', len(table(c, big, {'view': 'table'}, f'table ({n})')), min(n, 200))
    expect(p, '11 records: no line', out['more'], '')
    return p


PAM_USER = 'krateo:pam:user:ana'
USER_KEY = 'app.audit.user.privileged-access'
USER_EN = {PAM_USER: 'ana (privileged access)', 'ana': 'ana'}


def shown(text, key, params):
    """What a viewer reads in English: the catalog message (the one the catalog holds) filled with its
    params where the item names a key, else the item's own text."""
    if key:
        assert key == USER_KEY, f'unexpected key {key!r}'
        return '{name} (privileged access)'.replace('{name}', (params or {}).get('name', '{name}'))
    return text


def user_places(c, ch):
    """How each of the five places that show a user reads each of the two identities: {place: {full value: (shown, key, params)}}."""
    got = {}
    _, fac = facets(c, {}, ADMIN, ch)
    chips = tbi.resolved_widget(c, 'Listy', 'audit-user-chips', fac, {}, 'user chips (identities)')['spec']['widgetData']
    tpl = chips['itemTemplate']
    full = lambda route: unquote(route.split('auditUser=')[1].split('&')[0])
    got['chip'] = {full(i['route']): (shown(i['label'], i.get(tpl['primaryTextKeyField']), i.get(tpl['primaryTextParamsField'])), i.get(tpl['primaryTextKeyField']) or '', i.get(tpl['primaryTextParamsField']) or {})
                   for i in chips['dataSource'] if 'auditUser=' in i['route'] and i['label'] != 'All'}
    _, out, _ = records_all(c, {}, ADMIN, ch)
    top = wd(c, 'Listy', 'audit-top-users', out)
    tpl = top['itemTemplate']
    got['top'] = {full(i['href']): (shown(i['label'], i.get(tpl['primaryTextKeyField']), i.get(tpl['primaryTextParamsField'])), i.get(tpl['primaryTextKeyField']) or '', i.get(tpl['primaryTextParamsField']) or {})
                  for i in top['dataSource'] if i['href']}
    rows = table(c, out, {}, 'audit-records (identities)')
    got['cell'] = {}
    got['card'] = {}
    got['drawer'] = {}
    od = c.get('Table', 'audit-records')['spec']['widgetData']['actions']['openDrawer'][0]['extras']
    for r in rows:
        x = cells(r)
        k = x['user'].get('stringValueKey') or ''
        pr = x['user'].get('stringValueParams') or {}
        got.setdefault('csv', {})[x['userFull']['stringValue']] = x['user']['stringValue']
        got['cell'][x['userFull']['stringValue']] = (shown(x['user']['stringValue'], k, pr), k, pr)
        fact = next(f for f in drawer(c, {e: cells(r)[v]['stringValue'] for e, v in od.items()}, ADMIN)['facts'] if f['labelKey'] == 'app.audit.table.column-user')
        got['drawer'][x['userFull']['stringValue']] = (shown(fact['value'], fact.get('valueKey') or '', fact.get('valueParams')), fact.get('valueKey') or '', fact.get('valueParams') or {})
    cards = wd(c, 'Listy', 'audit-cards', out)
    tpl = cards['itemTemplate']
    for i in cards['dataSource']:
        k, pr = i.get(tpl['subPrimaryTextKeyField']) or '', i.get(tpl['subPrimaryTextParamsField']) or {}
        got['card'][i['userFull']] = (shown(i['user'], k, pr), k, pr)
    return got


def user_identity_problems(c):
    ch = FakeClickHouse(rows=[
        rec(0, 'team-a', PAM_USER, 'POST', 'githubrepos', 'a1', 'success', 201, group='github.krateo.io'),
        rec(60 * 1000, 'team-a', 'ana', 'POST', 'githubrepos', 'a2', 'success', 201, group='github.krateo.io'),
    ])
    p = []
    got = user_places(c, ch)
    # The CSV export reads each column's cell as `.stringValue` (the Table's EXPORT_PATH), never its key: so the User column holds the English label.
    csv = got.pop('csv')
    expect(p, 'csv: the User column holds the English label, and the two identities differ', csv, USER_EN)
    for place, by in got.items():
        expect(p, f'{place}: both identities are there', sorted(by), sorted(USER_EN))
        for value, (text, key, params) in by.items():
            expect(p, f'{place}: {value!r} reads', text, USER_EN.get(value))
            expect(p, f'{place}: {value!r} is keyed only for the proxy\'s', (key, params), (USER_KEY, {'name': 'ana'}) if value == PAM_USER else ('', {}))
        if len({v[0] for v in by.values()}) != len(by):
            p.append(f'{place}: two different users read the same: {sorted(v[0] for v in by.values())}')
    return p


def check_user_identities(c):
    """The privileged-access proxy's `krateo:pam:user:ana` and a plain `ana` are two users: they never read the same, the
    same value reads the same in the five places that show one (chip, Top users, table cell, Summary card, drawer), and the
    filters still route on the full value."""
    p = user_identity_problems(c)
    ch = FakeClickHouse(rows=[rec(0, 'team-a', PAM_USER, 'POST', 'githubrepos', 'a1', 'success', 201, group='github.krateo.io')])
    _, fac = facets(c, {}, ADMIN, ch)
    chip = next(i for i in tbi.widget(c, 'Listy', 'audit-user-chips', 'dataSource', fac, {}) if i['label'] != 'All')
    expect(p, 'the chip routes on the full value', chip['route'], '/audit?range=24h&auditUser=' + quote(PAM_USER, safe=''))
    _, out, _ = records_all(c, {}, ADMIN, ch)
    expect(p, 'Top users routes on the full value', [i['href'] for i in wd(c, 'Listy', 'audit-top-users', out)['dataSource']],
           ['/audit?range=24h&auditUser=' + quote(PAM_USER, safe='')])
    reqs, out, _ = records(c, {'auditUser': PAM_USER}, ADMIN, ch)
    expect(p, 'the filter is accepted and reads the full value', (out['rejected'], PAM_USER in unquote(sql_of(reqs[0][1])) if reqs else None), ([], True))
    # The control: each place, put back to the plain strip, must make the check fail.
    # The old behaviour: no key, and the text is the prefix stripped. (The text alone is not it: a viewer's catalog message wins over it.)
    swaps = (('def auditUserPam: type == "string" and startswith("krateo:pam:user:");', 'def auditUserPam: false;'),
             ('def auditUserText: if auditUserPam then auditUserName + " (privileged access)" elif . == "krateo:platform" then "The platform" elif . == "krateo:unknown" then "Not known" else . end;', 'def auditUserText: auditUserName;'))
    for label, doc, path in (('chip', c.get('Listy', 'audit-user-chips'), ('widgetDataTemplate', 0, 'expression')),
                             ('Top users', c.get('RESTAction', 'audit-records'), ('filter',)),
                             ('table cell', c.get('Table', 'audit-records'), ('widgetDataTemplate', 0, 'expression')),
                             ('Summary card', c.get('Listy', 'audit-cards'), ('widgetDataTemplate', 0, 'expression')),
                             ('drawer', c.get('RESTAction', 'audit-record'), ('filter',))):
        holder = doc['spec']
        for step in path[:-1]:
            holder = holder[step]
        text = holder[path[-1]]
        mutated = text
        for was, now in swaps:
            assert was in mutated, f'{label}: the shared define is not in the rendered widget'
            mutated = mutated.replace(was, now)
        holder[path[-1]] = mutated
        try:
            if not user_identity_problems(c):
                p.append(f'control: {label} back to the plain strip, and the check still passes')
        finally:
            holder[path[-1]] = text
    return p


def check_view_record_on_cards(c):
    """The Summary cards open the same record drawer as a table row, with the same extras for the same record."""
    p = []
    _, out, _ = records_all(c, {}, ADMIN)
    tbl = c.get('Table', 'audit-records')['spec']['widgetData']
    crd = wd(c, 'Listy', 'audit-cards', out)
    same = lambda a: {k: v for k, v in a[0].items() if k not in ('title', 'titleKeyField', 'titleParamsField')}
    expect(p, 'the cards\' action is the table\'s, id, drawer and extras (the head differs: the card gives its own words)', same(crd['actions']['openDrawer']), same(tbl['actions']['openDrawer']))
    expect(p, 'each card has the View record row action, by key', crd['itemTemplate']['rowActions'],
           [{'actionId': 'view-record', 'label': 'View record', 'labelKey': 'app.audit.drawer.view-record', 'icon': 'fa-eye', 'type': 'default'}])
    refs = [r['id'] for r in c.get('Listy', 'audit-cards')['spec']['resourcesRefs']['items']]
    expect(p, 'the drawer the action opens is a resource of the cards', (crd['actions']['openDrawer'][0]['resourceRefId'] in refs), True)
    extras = tbl['actions']['openDrawer'][0]['extras']

    def agree(rows, items):
        q = []
        expect(q, 'one card per row', len(items), len(rows))
        for n, (r, item) in enumerate(zip(rows, items)):
            want = {e: cells(r)[v]['stringValue'] for e, v in extras.items()}
            got = {e: item.get(v) for e, v in extras.items()}
            if got != want:
                q.append(f'record {n}: a card passes {got}, a table row passes {want}')
        return q

    rows = table(c, out, {}, 'audit-records (extras)')
    items = crd['dataSource']
    p += agree(rows, items)
    expect(p, 'the records have something to compare', (len(items) > 5, any(i['traceId'] for i in items), any(i['group'] for i in items)), (True, True, True))
    # The control: a card that drops one field must not pass.
    for field in set(extras.values()):
        dropped = [{k: v for k, v in i.items() if k != field} for i in items]
        if not agree(rows, dropped):
            p.append(f'control: a card without {field} still agrees with the table')
    return p



def bucket_starts(size, n):
    now = NOW_MS // 1000
    start = (now // size) * size - (n - 1) * size
    return [start + i * size for i in range(n)]


def pair_rec(ago_ms, action, phase, rid, outcome='', user='admin', uid='', affected='', group='', ns='', extra=None):
    """One record of a change written as intent/result (portal#1058): an identity-lifecycle record, as the group writes are."""
    at = {'krateo.audit.request_id': rid} if rid else {}
    if phase:
        at['krateo.audit.record_phase'] = phase
    if uid:
        at['krateo.audit.affected_user.uid'] = uid
    if affected:
        at['krateo.audit.affected_user.name'] = affected
    if group:
        at['krateo.audit.membership.group'] = group
    at.update(extra or {})
    return rec(ago_ms, ns, user, 'POST', '', 'team' if action.startswith('group.') else 'kim', outcome, 0,
               kind='Group' if action.startswith('group.') else 'KeycloakUserGroupMembership', scope=ACTION, action=action, extra=at)


def paired_ch(*rows):
    return FakeClickHouse(rows=list(rows), traces=[])


def check_group_refusal_words(c):
    """The ten refusals of the groups service that an audit record can carry (the list is final) each read as one true sentence, the paragraph carries
    the same key, and a reason this page does not know yet still reads well: the raw word beside a general sentence, never silence and never markup."""
    p = []
    WORDS = {
        'group_protected': 'The group is protected by the installation, or its name is reserved for the platform.',
        'group_declared': 'The group is set by the installation, so it cannot be changed here.',
        'group_in_use': 'The group is still in use.',
        'group_changed': 'The group has more people than were confirmed.',
        'group_too_large': 'The group has more than 10,000 people, too many to delete in one step.',
        'group_names_not_full': "Groups cannot be changed here yet: this installation’s sign-in sends short group names.",
        'not_administrator': 'Only an administrator may do this.',
        'human_required': 'Only a person who has signed in themselves may change groups; a service or an agent asked.',
        'step_up_required': 'This action needs a fresh, stronger sign-in.',  # the library's own sentence, an existing key
        'origin_not_allowed': 'The request came from another site.',
    }
    row = {'recTime': '2026-12-14 09:30:11', 'recUser': 'ana', 'recAction': 'group.delete', 'recResource': 'Group', 'recName': 'team-a',
           'recNamespace': '', 'recOutcome': 'denied'}
    rp = lambda o: tbi.resolved_widget(c, 'Paragraph', 'audit-record-reason', o, {}, 'record reason')['spec']['widgetData']
    for d, want in WORDS.items():
        r = drawer(c, dict(row, recDenial=d), ADMIN)['reason']
        expect(p, f'{d}: the sentence and the key', (r['text'], r['key']), (want, 'app.audit.drawer.reason-denial-' + d.replace('_', '-')))
        expect(p, f'{d}: the paragraph carries the same key', rp(drawer(c, dict(row, recDenial=d), ADMIN))['textKey'], 'app.audit.drawer.reason-denial-' + d.replace('_', '-'))
    # a reason nobody mapped yet: the raw word and a general sentence, with the word as the parameter of a keyed sentence
    r = drawer(c, dict(row, recDenial='quota_exceeded'), ADMIN)['reason']
    expect(p, 'an unknown reason reads as the raw word beside a general sentence', (r['text'], r['key'], r['params']),
           ('The request was refused. Reason given: quota_exceeded.', 'app.audit.drawer.reason-denial-unknown', {'code': 'quota_exceeded'}))
    w = rp(drawer(c, dict(row, recDenial='quota_exceeded'), ADMIN))
    expect(p, 'and the paragraph shows that keyed sentence with the word', (w['textKey'], w['textParams']),
           ('app.audit.drawer.reason-denial-unknown', {'code': 'quota_exceeded'}))
    # EVERY known denial word: the paragraph says exactly the sentence and the key of the RESTAction's own table (a copy of the table in the paragraph
    # fell behind: the break-glass reasons read "The request failed."), and a denial never reads as a failure.
    here = os.path.dirname(os.path.abspath(__file__))
    ra_text = open(os.path.join(here, '..', 'helm', 'audit-page', 'templates', 'restaction.audit-record.yaml')).read()
    for d in re.findall(r'"([a-z_]+)": \["app\.audit\.drawer\.reason-denial-', ra_text):
        r = drawer(c, dict(row, recDenial=d), ADMIN)['reason']
        w = rp(drawer(c, dict(row, recDenial=d), ADMIN))
        expect(p, f'{d}: the paragraph says the table\'s key (the sentence is the catalog\'s), never "failed"', (w['textKey'], 'reason-status-failed' in w['textKey']), (r['key'], False))
    for label, o in (('denied with no word and no status', dict(row, recDenial='', recStatus='')), ('denied with an unmapped status', dict(row, recDenial='', recStatus='Gone')),
                     ('denied by a status the page maps to Other', dict(row, recDenial='', recStatus='Other'))):
        w = rp(drawer(c, o, ADMIN))
        expect(p, f'{label}: a refusal sentence of its own, not the failure one', w['textKey'], 'app.audit.drawer.reason-denial-none')
        expect(p, f'{label}: and the RESTAction\'s English sentence says refused', drawer(c, o, ADMIN)['reason']['text'], 'The request was refused. The record does not say why.')
    w = rp(drawer(c, dict(row, recOutcome='failure', recDenial='', recStatus='Other'), ADMIN))
    expect(p, 'a FAILURE with an unmapped status still says it failed (the control)', w['textKey'], 'app.audit.drawer.reason-status-failed')
    for bad in ('<b>x</b>', 'Quota Exceeded', 'a' * 80, "x'y"):
        expect(p, f'a refusal word that is not a plain word is never echoed ({bad[:12]!r}): a denied record says refused, a failed one has no reason',
               (drawer(c, dict(row, recDenial=bad), ADMIN)['reason']['key'], bad in json.dumps(drawer(c, dict(row, recDenial=bad), ADMIN)['reason']),
                drawer(c, dict(row, recOutcome='failure', recDenial=bad), ADMIN)['reason']['key']),
               ('app.audit.drawer.reason-denial-none', False, ''))
    # the action words read well with no group named (a refused add with no name to show)
    M = 60000
    for act, want in (('membership.join', 'Added to group'), ('membership.leave', 'Removed from group'), ('group.create', 'Group created'),
                      ('group.delete', 'Group deleted'), ('group.describe', 'Group described')):
        _, out, _ = records(c, {}, ADMIN, paired_ch(pair_rec(20 * M, act, 'result', 'e1', 'denied', affected='kim', uid='u-kim', group='', extra={'krateo.audit.object_ref.name': ''})))
        cs = cells(table(c, out, {}, 'no group named')[0])
        expect(p, f'{act} with no group named: the word alone, and no dangling "group"', (cs['action']['stringValue'], 'group ' in cs['name']['stringValue'] + ' ', cs['name']['stringValue'].strip().endswith('group')), (want, False, False))
    return p


def otlp_rows(path, end_ago_ms=30 * 60 * 1000, scope=None):
    """The rows an OTLP export request (audit's own examples) becomes in krateo_audit: the scope each file carries itself (or `scope`, to prove a
    control), the attributes flattened as the collector flattens them (booleans as 'true'/'false'), one second apart, the last record the newest."""
    d = json.load(open(path))
    recs = []
    for rl in d['resourceLogs']:
        for sl in rl['scopeLogs']:
            for r in sl['logRecords']:
                at = {}
                for a in r['attributes']:
                    v = a['value']
                    at[a['key']] = str(v['boolValue']).lower() if 'boolValue' in v else str(list(v.values())[0])
                recs.append({'ScopeName': scope or sl['scope']['name'], 'LogAttributes': at, 'TraceId': ''})
    for i, r in enumerate(recs):
        r['Timestamp'] = NOW_MS - end_ago_ms - (len(recs) - 1 - i) * 1000
    return recs


GROUP_EXAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'group-records-v0.25.0')


def check_group_records_as_the_service_writes_them(c):
    """audit v0.25.0's own example files (examples/group-records, copied with their version), loaded under the scope each file carries itself,
    never one this page chooses: the page shows each case, a file delivered twice shows the same, and the control proves the scope is what lets the
    records in (the same files under a scope the page does not read show nothing)."""
    p = []
    names = ('pair', 'lone-intent', 'unknown', 'refusal', 'deletion-three-people', 'self-join')
    want = {'pair': [('group.create', 'result', 'success')], 'lone-intent': [('membership.join', 'intent', 'started')],
            'unknown': [('membership.leave', 'result', 'unknown')], 'refusal': None, 'deletion-three-people': [('group.delete', 'result', 'success')],
            'self-join': None}
    got = {}
    for n in names:
        rows = otlp_rows(os.path.join(GROUP_EXAMPLES, n + '.json'))
        scopes = sorted({r['ScopeName'] for r in rows})
        expect(p, f'{n}: the file carries the group service\'s own scope', scopes, [ACTION])
        _, out, _ = records_all(c, {}, ADMIN, ch=paired_ch(*rows))
        once = [(x['action'], x['phase'], x['outcome']) for x in out['rows']]
        _, out2, _ = records_all(c, {}, ADMIN, ch=paired_ch(*(rows + [dict(r) for r in rows])))
        twice = [(x['action'], x['phase'], x['outcome']) for x in out2['rows']]
        expect(p, f'{n}: delivered twice shows the same rows and counts', (twice, out2['counts']['total']), (once, out['counts']['total']))
        expect(p, f'{n}: one row, counted once, nothing unread', (len(once), out['counts']['total'], out['counts']['unread'], out['check']), (1, 1, 0, True))
        if want[n]:
            expect(p, f'{n}: its row', once, want[n])
        got[n] = out
        _, none, _ = records_all(c, {}, ADMIN, ch=paired_ch(*otlp_rows(os.path.join(GROUP_EXAMPLES, n + '.json'), scope=ACTION + 'x')))
        expect(p, f'{n}: CONTROL, under a scope the page does not read the same records show nothing', none['rows'], [])
    r = got['refusal']['rows'][0]
    expect(p, 'refusal: denied, with the reason the writer gave, and no person and no group named', (r['outcome'], r['denial'], r.get('affected', ''), r.get('mgroup', '')), ('denied', 'not_administrator', '', ''))
    # a deletion's row names the group, with no dangling dash for the person that is not named
    cs = cells(table(c, got['deletion-three-people'], {}, 'deletion')[0])
    expect(p, 'deletion: the name cell is the group alone, keyed', (cs['name']['stringValue'], cs['name'].get('stringValueKey'), cs['name'].get('stringValueParams')),
           ('Group /tenants/test', 'app.audit.table.name-group-only', {'group': '/tenants/test'}))
    expect(p, 'deletion: the Object cell takes the same name over, with no empty second line (the resource is a dash)', (cs['object']['stringValue'], cs['object'].get('stringValueKey'), cs['object'].get('stringValueParams'), cs['object'].get('secondaryText')),
           ('Group /tenants/test', 'app.audit.table.name-group-only', {'group': '/tenants/test'}, None))
    # the drawer of the deletion says how many people were in the group (member_count), as a plural key; another record says nothing of it
    rows = otlp_rows(os.path.join(GROUP_EXAMPLES, 'deletion-three-people.json'))
    rid = rows[0]['LogAttributes']['krateo.audit.request_id']
    responses, _chs = served(paired_ch(*rows))
    responses.update({'moments': _chs, 'people': _chs})
    d = resolve(c.get('RESTAction', 'audit-record'), {'recRid': rid, 'recAction': 'Group deleted', 'recName': '—', 'recMemberGroup': '/tenants/test'}, responses, ADMIN)[2]
    f = [x for x in d['facts'] if x.get('labelKey') == 'app.audit.drawer.field-members']
    expect(p, 'deletion drawer: how many people were in the group', [(x['value'], x['valueKey'], x['valueParams']) for x in f], [('3 people', 'app.audit.drawer.members-count', {'count': 3})])
    expect(p, 'deletion drawer: and the name is the group alone', [x['value'] for x in d['facts'] if x['label'] == 'Name'], ['Group /tenants/test'])
    rows = otlp_rows(os.path.join(GROUP_EXAMPLES, 'pair.json'))
    responses, _chs = served(paired_ch(*rows))
    responses.update({'moments': _chs, 'people': _chs})
    d = resolve(c.get('RESTAction', 'audit-record'), {'recRid': rows[0]['LogAttributes']['krateo.audit.request_id'], 'recAction': 'Group created'}, responses, ADMIN)[2]
    expect(p, 'control: a record with no member count says nothing of one', [x for x in d['facts'] if x.get('labelKey') == 'app.audit.drawer.field-members'], [])
    return p


def check_rights_in_the_drawer(c):
    """A change to rights, from the table row to the drawer: the role, the recipients and the groups before AND after an update, the recipients a deleted binding had,
    the permissions added and removed, the approval, the decision on an account request; what the record does not hold is "Not recorded", and a list cut by its writer says so."""
    p = []
    A = 'krateo.audit.access.'

    def lines(chart, method, group, resource, extra, action='call', scope=SNOW, body=''):
        r = rec(5 * 60 * 1000, 'team-a', 'admin', method, resource, 'the-object', 'success', 200, group=group, action=action, scope=scope, extra=extra)
        r['Body'] = body
        ch = paired_ch(r)
        _, out, _ = records_all(chart, {}, ADMIN, ch=ch)
        w = tbi.resolved_widget(chart, 'Table', 'audit-records', out, {}, 'audit-records (rights)')['spec']['widgetData']
        x = cells(w['dataSource'][0])
        ex = {k: x.get(v, {}).get('stringValue', '') for k, v in w['actions']['openDrawer'][0]['extras'].items()}
        responses, _ = served(ch)
        responses.update({'record': ch, 'moments': ch, 'people': ch})
        d = resolve(chart.get('RESTAction', 'audit-record'), ex, responses, ADMIN)[2]
        return [(f['label'], [y['text'] for y in f['lines']] if f.get('lines') else f.get('value'), f.get('note')) for f in d['facts']
                if f.get('valueStyle') == 'text'], x['object'].get('secondaryText'), d['peopleRead']
    RB = 'rbac.authorization.k8s.io'
    role = {A + 'role_kind': 'ClusterRole', A + 'role_name': 'view', A + 'basis': 'result', 'krateo.audit.approval.state': 'no_approval_step',
            A + 'recipients': '["Group/devs","User/ada"]', A + 'recipients_count': '2'}
    noStep = ('Approval', 'No approval step on the platform', None)
    expect(p, 'a grant: the role, all recipients, the approval', lines(c, 'POST', RB, 'rolebindings', role),
           ([('Role', 'ClusterRole view', None), ('Recipients: 2', ['Group devs', 'User ada'], None), noStep], 'ClusterRole view · 2 recipients', True))
    before = dict(role, **{A + 'recipients_before': '["User/ada"]', A + 'recipients_before_count': '1'})
    want = [('Role', 'ClusterRole view', None), ('Recipients: 2', ['Group devs', 'User ada'], None), ('Recipients before', ['User ada'], None), noStep]
    expect(p, 'an update: the recipients before it as well', lines(c, 'PATCH', RB, 'rolebindings', before)[0], want)
    expect(p, 'a deletion: whose rights ended', lines(c, 'DELETE', RB, 'rolebindings', role)[0][1][0], 'Recipients before the deletion: 2')
    expect(p, 'an older record: not recorded, never empty', lines(c, 'POST', RB, 'rolebindings', {})[0], [(k, 'Not recorded', None) for k in ('Role', 'Recipients', 'Approval')])
    perms = {A + 'rules_added': '["get apps/deployments","list apps/deployments"]', A + 'rules_added_count': '312', A + 'rules_removed': '[]', A + 'rules_removed_count': '0', A + 'basis': 'result'}
    expect(p, 'a role: permissions added and removed, and how many are not listed', lines(c, 'PATCH', RB, 'roles', perms),
           ([('Permissions added: 312', ['get, list deployments.apps'], '310 more aren’t listed.'), ('Permissions removed', 'None', None)], 'Permissions: 312 added, 0 removed', True))
    # the file reads the counts only: it says how many and where the list is, never "Not recorded" for a list the record has
    def filed(attrs):
        rows = [rec(5 * 60 * 1000, 'team-a', 'user-one', 'PATCH', 'roles', 'thing', 'success', 200, group=RB, extra=attrs)]
        out = records_all(c, {}, ADMIN, ch=FakeClickHouse(rows=rows))[1]
        x = cells(tbi.resolved_widget(c, 'Table', 'audit-records', out, {}, 'audit-records (file)')['spec']['widgetData']['dataSource'][0])
        return tuple(x[k]['stringValue'] for k in ('permissionsAdded', 'permissionsRemoved', 'recipients'))
    expect(p, 'the file: how many permissions, and where they are listed', filed(perms), ('312, listed in the opened record', 'None', '—'))
    expect(p, 'the file, an older record', filed({}), ('Not recorded', 'Not recorded', '—'))
    G = 'krateo.audit.account.'
    expect(p, 'the groups of an account, after and before', lines(c, 'PATCH', 'basic.authn.krateo.io', 'users', {G + 'groups': '["devs","ops"]', G + 'groups_count': '2', G + 'groups_before': '["devs"]', G + 'groups_before_count': '1'})[0],
           [('Groups', ['devs', 'ops'], None), ('Groups before', ['devs'], None)])
    for word in ('approved', 'rejected'):
        expect(p, f'an account request {word}', lines(c, 'PUT', 'identity.krateo.io', 'accessrequests', {}, action='accessrequest.decision', scope=IDENT, body=f'access request {word}')[0], [])
    expect(p, 'a decision the record does not hold is said', lines(c, 'PUT', 'identity.krateo.io', 'accessrequests', {}, action='accessrequest.decision', scope=IDENT)[0], [('Decision', 'Not recorded', None)])
    wrong = with_file('restaction.audit-record.yaml', 'rxFacts($verb)', 'rxFacts("Create")')
    expect(p, 'CONTROL: without the verb the list before an update is lost', len(lines(wrong, 'PATCH', RB, 'rolebindings', before)[0]), 3)
    return p


def check_the_opened_record_is_the_row_s_own(c):
    """Records written at the same instant to objects of one name (a role and its binding; one name in two namespaces): each opened record shows its own details. Where two different
    records match in everything (two writes to one object at one instant), the drawer says some details couldn't be read and shows those of neither. Delivered twice is one record."""
    p = []
    A, RB = 'krateo.audit.access.', 'rbac.authorization.k8s.io'
    DETAILS = ('Role', 'Recipients', 'Permissions added', 'Permissions removed', 'Recipients before', 'Recipients before the deletion')
    one = lambda res, extra, ns='team-a', method='POST': rec(5 * 60 * 1000, ns, 'user-one', method, res, 'storefront-edit', 'success', 201, group=RB, extra=extra)
    role = one('roles', {A + 'basis': 'result', A + 'rules_added': '["get /pods"]', A + 'rules_added_count': '1', A + 'rules_removed': '[]', A + 'rules_removed_count': '0'})
    to = lambda who: {A + 'basis': 'result', A + 'role_kind': 'Role', A + 'role_name': 'storefront-edit', A + 'recipients': json.dumps([f'User/{who}']), A + 'recipients_count': '1'}
    binding = one('rolebindings', to('ada'))

    def opened(chart, *rows):
        """{(resource, namespace): what the drawer opened from that row says}"""
        ch = paired_ch(*rows)
        _, out, _ = records_all(chart, {}, ADMIN, ch=ch)
        w = tbi.resolved_widget(chart, 'Table', 'audit-records', out, {}, 'audit-records (one instant)')['spec']['widgetData']
        got = []
        for row in w['dataSource']:
            x = cells(row)
            ex = {k: x.get(v, {}).get('stringValue', '') for k, v in w['actions']['openDrawer'][0]['extras'].items()}
            responses, _ = served(ch)
            responses.update({'record': ch, 'moments': ch, 'people': ch})
            d = resolve(chart.get('RESTAction', 'audit-record'), ex, responses, ADMIN)[2]
            card = tbi.resolved_widget(chart, 'Card', 'audit-record', d, ex, 'record drawer')['spec']['widgetData']['items']
            facts = {f['label'].split(':')[0]: [y['text'] for y in f['lines']] if f.get('lines') else f.get('value') for f in d['facts']}
            got.append((ex['recResourceBase'].split(' ')[0], ex['recNamespace'], {k: facts[k] for k in DETAILS if k in facts}, 'audit-record-unread' in [i['resourceRefId'] for i in card]))
        return sorted(got, key=str)
    of_role = ('roles', 'team-a', {'Permissions added': ['get pods'], 'Permissions removed': 'None'}, False)
    of_binding = lambda who='ada', ns='team-a': ('rolebindings', ns, {'Role': 'Role storefront-edit', 'Recipients': [f'User {who}']}, False)
    pair = sorted([of_role, of_binding()], key=str)
    # Two such pairs, and both orders of arrival: which of the two a server finds first is not ours to say.
    for order, rows in (('the role first', (role, binding)), ('the binding first', (binding, role))):
        expect(p, f'a role and its binding of one name and one instant, {order}: each shows its own details', opened(c, *rows), pair)
    later = [dict(r, Timestamp=r['Timestamp'] + 60 * 1000) for r in (role, binding)]
    expect(p, 'two such pairs of the same names', opened(c, role, binding, *later), sorted(pair * 2, key=str))
    there = one('rolebindings', to('grace'), ns='team-b')
    two_ns = sorted([of_binding(), of_binding('grace', 'team-b')], key=str)
    expect(p, 'one name in two namespaces at one instant: each its own recipients', opened(c, binding, there), two_ns)
    expect(p, 'delivered twice: one record, its details are shown', [g for g in opened(c, binding, copy.deepcopy(binding))][:1], [of_binding()])
    twin = one('rolebindings', to('grace'))
    both = opened(c, binding, twin)
    expect(p, 'two different records that match in everything: the details of neither, and the drawer says so', (len(both) > 0, [g for g in both if g[2] or not g[3]]), (True, []))
    for what, old, rows, want in (('resource', ' AND {res:String} IN (%s, %s)', (role, binding), pair), ('namespace', " AND LogAttributes['k8s.namespace.name'] = {nsp:String}", (binding, there), two_ns)):
        text = open(os.path.join(CHART, 'templates', 'restaction.audit-record.yaml'), encoding='utf-8').read()
        always = {'resource': ' AND ({res:String} IN (%s, %s) OR 1 = 1)', 'namespace': " AND (LogAttributes['k8s.namespace.name'] = {nsp:String} OR 1 = 1)"}[what]
        assert text.count(old) == 1, what
        expect(p, f'CONTROL: without the {what} the details are not the row\'s own', opened(staged_text('restaction.audit-record.yaml', old, always), *rows) == want, False)
    picks = staged_text('restaction.audit-record.yaml', 'if length == 1 then .[0] else null end', '.[0]')
    expect(p, 'CONTROL: taking the first of several shows details that may be the other record\'s', any(g[2] for g in opened(picks, binding, twin)), True)
    return p


USER_EXAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'user-access-v0.37.0')


def check_user_access_records(c):
    """Ending and restoring a person's access, and a refused read of people (audit v0.37.0, examples/user-access: the four files as they are, under the action writer's scope;
    the scope in the files is made up). One change is one row with a word of its own; a refusal says why; a person whose name is missing is shown by id and one the record does
    not name is "No person named"; what such a refusal leaves out on purpose is not a gap. The controls take each rule away."""
    p = []
    NOBODY_NAMED = ('No person named', 'app.audit.table.no-person-named')
    M = 60 * 1000

    def seen(chart, rows, extras=None):
        """The one row of `rows` as the page shows it: the table's cells, the card, the drawer opened from the row, and the figures."""
        _, out, _ = records_all(chart, extras or {}, ADMIN, ch=paired_ch(*rows))
        if len(out['rows']) != 1:
            return {'rows': len(out['rows'])}
        wd_ = tbi.resolved_widget(chart, 'Table', 'audit-records', out, {}, 'audit-records (people)')['spec']['widgetData']
        x = cells(wd_['dataSource'][0])
        ex = {k: x.get(v, {}).get('stringValue', '') for k, v in wd_['actions']['openDrawer'][0]['extras'].items()}
        responses, ch = served(paired_ch(*rows))
        responses.update({'moments': ch, 'people': ch})
        d = resolve(chart.get('RESTAction', 'audit-record'), ex, responses, ADMIN)[2]
        card = tbi.resolved_widget(chart, 'Listy', 'audit-cards', out, {}, 'audit-cards (people)')['spec']['widgetData']['dataSource'][0]
        word = lambda k, n='stringValue': (x[k].get(n), x[k].get(n + 'Key'))
        return {'rows': 1, 'total': out['counts']['total'], 'unread': out['counts']['unread'], 'check': out['check'], 'action': word('action'), 'object': word('object'),
                'second': word('object', 'secondaryText'), 'title': word('nameBase'), 'outcome': word('outcome'), 'drawer': d, 'card': card,
                'facts': {f['label']: (f.get('value'), f.get('valueKey')) for f in d['facts']}, 'reason': d['reason']['key']}
    files = {n: otlp_rows(os.path.join(USER_EXAMPLES, n + '.json'), scope=ACTION) for n in ('pair', 'refusal', 'own-access', 'read-refused')}
    got = {n: seen(c, rows) for n, rows in files.items()}
    for n, g in got.items():
        expect(p, f'{n}: one row, counted once, nothing unread, the two counts agree', (g['rows'], g.get('total'), g.get('unread'), g.get('check')), (1, 1, 0, True))
        expect(p, f'{n}: nothing is called missing in the drawer', g['facts'].get('Missing facts'), None)
        expect(p, f'{n}: delivered twice is still one row', seen(c, files[n] + [dict(r) for r in files[n]]).get('total'), 1)
        expect(p, f'{n}: CONTROL, the scope written in the file is not one the page reads', seen(c, otlp_rows(os.path.join(USER_EXAMPLES, n + '.json')))['rows'], 0)
    g = got['pair']
    expect(p, 'pair: the word, the outcome of the result, the person alone (no object, no second line)', (g['action'], g['outcome'], g['object'], g['second'][0]),
           (('User deactivated', 'app.audit.action.deactivate-user'), ('success', 'app.audit.table.outcome-success'), ('example-user', None), None))
    expect(p, 'pair: the drawer names the person and the object apart, and both moments', (g['facts'].get('Person'), g['facts'].get('Name'), 'Started (UTC)' in g['facts'], 'Result recorded (UTC)' in g['facts']),
           (('example-user', None), ('example-object', None), True, True))
    expect(p, 'pair: the card', (g['card']['titleKey'], g['card']['titleParams']['target']), ('app.audit.cards.title-deactivate-user', 'example-user'))
    expect(p, 'pair: the card has no line for the resource; the file keeps person and object', (g['card']['resourceShown'], g['title']), ('', ('example-user · example-object', None)))
    g = seen(c, files['pair'][:1])
    expect(p, 'an intent with no result: one row, "No result" in the table, the whole sentence in the drawer', (g['rows'], g.get('outcome'), g.get('facts', {}).get('Outcome')),
           (1, ('No result', 'app.audit.table.outcome-started-short'), ('Started, no result recorded', 'app.audit.table.outcome-started')))
    # a result also carries the uid, the resourceVersion and the generation of the object it wrote (its intent does not): it is still one settled row, and the page leaves them out
    written = {'krateo.audit.object_ref.uid': 'uid-of-the-object', 'krateo.audit.object_ref.resource_version': 'rv-90210', 'krateo.audit.object_ref.generation': '777'}
    full = [files['pair'][0], dict(files['pair'][1], LogAttributes=dict(files['pair'][1]['LogAttributes'], **written))]
    g = seen(c, full)
    expect(p, 'a result with the uid and the generation of the object: the same row, card and drawer as without', {k: v for k, v in g.items()}, got['pair'])
    expect(p, '... and none of the three is on the page', [v for v in written.values() if v in json.dumps(g)], [])
    # a refusal and a read are ONE record: never "started", with no word of a missing result, whether or not the record names its phase or its request
    for n in ('refusal', 'own-access', 'read-refused'):
        for label, drop in (('as written', ()), ('with no phase', ('krateo.audit.record_phase',)), ('with no request id', ('krateo.audit.request_id',))):
            g = seen(c, [dict(r, LogAttributes={k: v for k, v in r['LogAttributes'].items() if k not in drop}) for r in files[n]])
            expect(p, f'{n}, {label}: one row, denied, not an unfinished change', (g['rows'], g.get('outcome'), 'Result' in g.get('facts', {}), g.get('unread'), 'outcome-started' in g.get('reason', '')),
                   (1, ('denied', 'app.audit.table.outcome-denied'), False, 0, False))
    g = got['refusal']
    expect(p, 'refusal before the lookup: nobody named, in the table, the title, the drawer and the card; why',
           (g['object'], g['title'], g['facts'].get('Person'), g['card']['resourceKey'], g['card']['titleKey'], g['second'], 'Name' in g['facts'], g['reason']),
           (NOBODY_NAMED, NOBODY_NAMED, NOBODY_NAMED, NOBODY_NAMED[1], 'app.audit.action.deactivate-user', (None, None), False, 'app.audit.drawer.reason-denial-not-administrator'))
    expect(p, 'own access: the person and the reason', (got['own-access']['facts'].get('Person'), got['own-access']['reason']), (('example-admin', None), 'app.audit.drawer.reason-denial-own-access'))
    g = got['read-refused']
    expect(p, 'a refused read: its own word, nobody named', (g['action'], g['object'], g['card']['titleKey']), (('Read of people', 'app.audit.action.user-read'), NOBODY_NAMED, 'app.audit.action.user-read'))

    def one(action='user.deactivate', outcome='denied', reason='', incomplete='', uid='', name='', obj=True, scope=ACTION):
        at = {'krateo.audit.record_phase': 'result', 'krateo.audit.request_id': 'q-1', 'krateo.audit.verb': 'patch'}
        at.update({k: v for k, v in (('krateo.audit.denial_reason', reason), ('krateo.audit.incomplete', incomplete), ('krateo.audit.affected_user.uid', uid), ('krateo.audit.affected_user.name', name)) if v})
        at.update({'krateo.audit.object_ref.api_group': 'example.org', 'krateo.audit.object_ref.resource': 'examples', 'krateo.audit.object_ref.name': 'example-object'} if obj else {'server.address': 'idp.example.com'})
        return [rec(5 * M, '', 'example-admin', '', '', '', outcome, 0, scope=scope, action=action, extra=at)]
    g = seen(c, one('user.reactivate', 'success', uid='u-1', name='example-user'))
    expect(p, 'restored: its own word, in the table and on the card', (g['action'], g['card']['titleKey']), (('User reactivated', 'app.audit.action.user-reactivate'), 'app.audit.cards.title-user-reactivate'))
    g = seen(c, one(reason='account_protected', uid='u-1', incomplete='affected_user_name'))
    expect(p, 'the name could not be found out: the id stands in, and the record says a detail is missing', (g['object'], g['facts'].get('Person'), g['facts'].get('Missing facts', ('',))[-1], g['unread'], g['check']),
           (('u-1', None), ('u-1', None), 'app.audit.drawer.details-not-recorded', 1, True))
    expect(p, 'the id shown is found by the search', seen(c, one(reason='account_protected', uid='u-1', incomplete='affected_user_name'), {'q': 'u-1'})['rows'], 1)
    g = seen(c, one(reason='protection_unknown', incomplete='affected_user_name,affected_user_uid'))
    expect(p, 'neither name nor id: nobody named, and the object keeps its line', (g['object'], g['facts'].get('Person'), g['facts'].get('Name')), (NOBODY_NAMED, NOBODY_NAMED, ('example-object', None)))
    g = one(reason='protection_unknown', incomplete='affected_user_name,affected_user_uid')
    g[0]['LogAttributes']['krateo.audit.object_ref.uid'] = 'uid-of-the-object'
    expect(p, 'the uid of the object is never taken for the person', seen(c, g)['object'], NOBODY_NAMED)
    left = one(reason='not_administrator', incomplete='refused_value', obj=False)
    gap = lambda chart, rows: (lambda g: (g['unread'], 'Missing facts' in g['facts'], g['check']))(seen(chart, rows))
    expect(p, 'a value left out on purpose is not a gap, in the count and in the drawer', gap(c, left), (0, False, True))
    expect(p, 'beside another word it is', gap(c, one(reason='state_conflict', incomplete='affected_user_name,refused_value', uid='u-1')), (1, True, True))
    expect(p, 'on a change that was made it is', gap(c, one(outcome='success', incomplete='refused_value', uid='u-1', name='example-user')), (1, True, True))
    expect(p, 'on another action it is', gap(c, one('group.delete', reason='not_administrator', incomplete='refused_value')), (1, True, True))
    SAME = ('not_administrator', 'step_up_required', 'origin_not_allowed', 'subject_not_a_person', 'own_access', 'last_administrator', 'account_protected', 'protection_unknown', 'state_conflict')
    want = dict({r: r.replace('_', '-') for r in SAME}, human_required='human-required-person', group_names_not_full='group-names-not-full-person')
    for a in ('user.deactivate', 'user.reactivate', 'user.read'):
        have = {r: drawer(c, {'recTime': 't', 'recOutcome': 'denied', 'recRawAction': a, 'recDenial': r, 'recName': 'x'})['reason'] for r in want}
        expect(p, f'{a}: every reason in a sentence of its own', {r: v['key'] for r, v in have.items()}, {r: 'app.audit.drawer.reason-denial-' + k for r, k in want.items()})
        expect(p, f'{a}: no sentence speaks of changing groups', [r for r, v in have.items() if 'change groups' in v['text'] or 'Groups cannot' in v['text']], [])
    expect(p, 'a group action keeps the sentence about groups', drawer(c, {'recTime': 't', 'recOutcome': 'denied', 'recRawAction': 'group.delete', 'recDenial': 'human_required'})['reason']['key'], 'app.audit.drawer.reason-denial-human-required')
    # CONTROLS: without each rule the same record is drawn wrong
    raw = with_text(('"user.deactivate": "User deactivated", "user.reactivate": "User reactivated", "user.read": "Read of people", ', ''))
    expect(p, 'CONTROL: without the words the raw names show', [seen(raw, files[n])['action'] for n in ('pair', 'read-refused')], [('user.deactivate', None), ('user.read', None)])
    strict = with_text((" AND NOT ({{ include \"audit.attr.leftOut\" . }})", ''))
    expect(p, 'CONTROL: without the rule the left-out value counts as a gap, and the two counts disagree', gap(strict, left)[::2], (1, False))
    noid = with_file('restaction.audit-records.yaml', 'then (.affected_uid // "") else', 'then "" else')
    expect(p, 'CONTROL: without the id a person with no name reads as nobody', seen(noid, one(reason='account_protected', uid='u-1', incomplete='affected_user_name'))['object'], NOBODY_NAMED)
    return p


def check_controller_changes(c):
    """A controller's change is ONE row too: the beginning and the result it writes under one id. Two changes may share an id (an expiry and the deletion after it): each keeps its own
    result and its own times. One beginning may have several results (a failure per try, the success last): the newest one counts, once, in the list, the figures, the chips and under a filter."""
    p = []
    M = 60 * 1000

    def one(ago, action, phase, rid, outcome='', person='', method='DELETE'):
        return rec(ago, 'team-a', 'system:serviceaccount:krateo-system:identity-lifecycle', method, 'accessrequests', '', outcome, {'success': 200, 'failure': 503}.get(outcome, 0), group='identity.krateo.io', action=action, scope=IDENT,
                   extra={**({'krateo.audit.record_phase': phase, 'krateo.audit.request_id': rid} if phase else {}), **({'krateo.audit.affected_user.name': person, 'krateo.audit.affected_user.uid': 'u-' + person} if person else {})})

    def seen(rows, extras=None, chart=c):
        ch = paired_ch(*rows)
        _, out, _ = records_all(chart, extras or {}, ADMIN, ch=ch)
        _, fac = facets(chart, extras or {}, ADMIN, ch)
        chips = {x['label']: x['count'] for x in wd(chart, 'Listy', 'audit-outcome-chips', fac)['dataSource'] if x.get('count')}
        return sorted((x['action'], x['outcome']) for x in out['rows']), out['counts']['total'], {x['titleKey'].rsplit('.', 1)[1].removeprefix('title-'): x['value'] for x in out['stats'] if x['value'] != '0' and 'records' not in x['titleKey'] and 'untraced' not in x['titleKey']}, chips, out['check']

    def times(rows, action, chart=c):
        """What the opened record says of the two moments of its change."""
        ch = paired_ch(*rows)
        _, out, _ = records_all(chart, {}, ADMIN, ch=ch)
        w = tbi.resolved_widget(chart, 'Table', 'audit-records', out, {}, 'audit-records (controllers)')['spec']['widgetData']
        row = next(cells(r) for r in w['dataSource'] if cells(r)['rawAction']['stringValue'] == action)
        ex = {k: row.get(v, {}).get('stringValue', '') for k, v in w['actions']['openDrawer'][0]['extras'].items()}
        responses, _ = served(ch)
        responses.update({'record': ch, 'moments': ch, 'people': ch})
        facts = {f['label']: f['value'] for f in resolve(chart.get('RESTAction', 'audit-record'), ex, responses, ADMIN)[2]['facts']}
        return facts.get('Started (UTC)'), facts.get('Result recorded (UTC)'), facts['Time (UTC)']
    DEL, EXP = 'accessrequest.retention_delete', 'accessrequest.expire'
    done = [one(20 * M, DEL, 'intent', 'k1'), one(19 * M, DEL, 'result', 'k1', 'success')]
    expect(p, 'beginning and result: one row, counted once', seen(done), ([(DEL, 'success')], 1, {'success': '1'}, {'Success': 1}, True))
    expect(p, 'a beginning alone: started, no result recorded', seen(done[:1])[:3], ([(DEL, 'started')], 1, {'started': '1'}))
    expect(p, 'the filter "started" does not find the finished one', seen(done, {'auditOutcome': 'started'})[0], [])
    # two changes, one id
    open_del = [one(20 * M, EXP, 'result', 'k2', 'success', method='PATCH'), one(10 * M, DEL, 'intent', 'k2')]
    expect(p, 'an expiry and the unfinished deletion after it: the deletion does not get the expiry\'s result', seen(open_del)[:2], ([(EXP, 'success'), (DEL, 'started')], 2))
    both = open_del + [one(5 * M, DEL, 'result', 'k2', 'failure')]
    expect(p, 'both finished: each its own outcome', seen(both)[:2], ([(EXP, 'success'), (DEL, 'failure')], 2))
    began, ended, when = times(both, DEL)
    expect(p, 'the opened deletion: its own beginning and result', (began is not None, ended, began != ended), (True, when, True))
    expect(p, 'the opened expiry has no beginning of the deletion and not its result', times(both, EXP)[0::2] + (times(both, EXP)[1] in (None, times(both, EXP)[2]),), (None, times(both, EXP)[2], True))
    # several results
    tries = [one(50 * M, 'user.delete', 'intent', 'k3', person='kim'), *(one(a * M, 'user.delete', 'result', 'k3', 'failure', person='kim') for a in (40, 30, 20))]
    last = one(10 * M, 'user.delete', 'result', 'k3', 'success', person='kim')
    for order, rows in (('in order', tries + [last]), ('the newest first', [last] + tries[::-1])):
        expect(p, f'three failed tries and a success, {order}: one change, a success', seen(rows), ([('user.delete', 'success')], 1, {'success': '1'}, {'Success': 1}, True))
    expect(p, 'the newest delivered twice: still one', seen(tries + [last, copy.deepcopy(last)])[:3], ([('user.delete', 'success')], 1, {'success': '1'}))
    expect(p, 'the filter "failure" does not bring a try back', (seen(tries + [last], {'auditOutcome': 'failure'})[0], seen(tries + [last], {'auditOutcome': 'success'})[0]), ([], [('user.delete', 'success')]))
    expect(p, 'failures only so far: one change, a failure', seen(tries), ([('user.delete', 'failure')], 1, {'failure': '1'}, {'Failure': 1}, True))
    other = [one(45 * M, 'user.delete', 'intent', 'k4', person='ada'), one(44 * M, 'user.delete', 'result', 'k4', 'failure', person='ada')]
    expect(p, 'another person\'s change beside it keeps its own outcome', seen(tries + [last] + other)[:2], ([('user.delete', 'failure'), ('user.delete', 'success')], 2))
    began, ended, when = times(tries + [last], 'user.delete')
    expect(p, 'the opened change: the result\'s time is the newest one\'s', (began is not None, ended), (True, when))
    # the rules taken out, one at a time
    unpaired = staged_text('_audit.tpl', """'{{ include "audit.scope.identityAction" . }}', '{{ include "audit.scope.identity" . }}'\n{{- end }}""", """'{{ include "audit.scope.identityAction" . }}'\n{{- end }}""")
    expect(p, 'CONTROL: without the controllers\' pairs a finished change is two rows, one of them "no result"', seen(done, chart=unpaired)[:2], ([(DEL, 'started'), (DEL, 'success')], 2))
    by_id = staged_text('_audit.tpl', """concat({{ include "audit.attr.requestId" . }}, '|', LogAttributes['krateo.action']), {{ include""", """{{ include "audit.attr.requestId" . }}, {{ include""")
    expect(p, 'CONTROL: by the id alone the unfinished deletion is settled by the expiry\'s result', seen(open_del, chart=by_id)[:2], ([(EXP, 'success')], 1))
    every = staged_text('_audit.tpl', 's[i + 1].1 = x.1', '1 = 2')
    expect(p, 'CONTROL: without "the newest counts" the filter "failure" finds a change that succeeded', seen(tries + [last], {'auditOutcome': 'failure'}, chart=every)[0], [('user.delete', 'failure')])
    return p


def check_what_two_runs_must_agree_on(c):
    """The comparison with the recorded answers: how much the server read may differ, a figure, a row or a column may not."""
    p = []
    one = {'meta': [{'name': 'n'}], 'data': [{'n': '7'}], 'rows': 1, 'statistics': {'rows_read': 5, 'bytes_read': 366}}
    for what, change, equal in (('as much read', {}, True), ('more read', {'statistics': {'rows_read': 7, 'bytes_read': 402}}, True), ('another figure', {'data': [{'n': '8'}]}, False),
                                ('no row', {'data': [], 'rows': 0}, False), ('another number of rows', {'rows': 2}, False), ('another column', {'meta': [{'name': 'm'}]}, False)):
        expect(p, f'two answers, {what}: equal', comparable(one) == comparable({**one, **change}), equal)
    reads = [os.path.basename(f) for f in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm', '*', 'templates', '*')) if re.search(r'rows_read|bytes_read|\.statistics\b', open(f).read())]
    expect(p, 'no page reads how much the server read', reads, [])
    return p


def check_bars_count_a_record_once(c):
    """A record that is delivered twice, a minute before and a minute after the turn of a bar: one record, in the bar of its first delivery, and the bars add up to the total."""
    p = []
    M = 60 * 1000
    turn = {'1h': 300, '24h': 3600, '7d': 86400, '30d': 86400}
    RA = 'restaction.audit-records.yaml'
    per_bar = staged_text(RA, "GROUP BY change_key, if(change_key != '', 0, toUnix", "GROUP BY change_key, if(change_key = 'x', 0, toUnix")

    def bars(rows, rng, chart=c):
        _, out, _ = records_all(chart, {'range': rng, 'auditSignins': 'all'}, ADMIN, ch=paired_ch(*rows))
        held = {}
        for x in out['trend']:
            if x['v']:
                held[x['t']] = held.get(x['t'], 0) + x['v']
        return held, out['counts']['total']
    for rng, size in turn.items():
        start = NOW_MS // 1000 // size * size          # the newest bar begins here
        ago = NOW_MS - start * 1000
        before, after = ago + M, ago - M
        label = (lambda t: time_label(t)) if rng == '1h' else (lambda t: t)
        for what, one in (('a change with an id', lambda a: pair_rec(a, 'group.create', 'result', 'b1', 'success')),
                          ('a record of the identity provider', lambda a: idp_rec(a, 'idp.signin', 'failure', 'r1', ev='ev-b1'))):
            twice = [one(before), one(after)]
            other = pair_rec(after, 'group.create', 'result', 'b2', 'success')
            expect(p, f'{rng}, {what}, a minute before and after the turn: once, in the first bar', bars(twice, rng), ({label(start - size): 1}, 1))
            expect(p, f'{rng}, {what}, and the newest first', bars(twice[::-1], rng), ({label(start - size): 1}, 1))
            expect(p, f'{rng}, {what}, beside another record: the bars add up to the total', bars(twice + [other], rng), ({label(start - size): 1, label(start): 1}, 2))
        plain = rec(before, 'team-a', 'j.doe', 'POST', 'githubrepos', 'a', 'success', 201), rec(after, 'team-a', 'j.doe', 'POST', 'githubrepos', 'a', 'success', 201), rec(after, 'team-a', 'j.doe', 'POST', 'githubrepos', 'a', 'success', 201)
        expect(p, f'{rng}: records without an id are never one', bars(plain, rng), ({label(start - size): 1, label(start): 2}, 3))
    begun = [pair_rec(3 * M, 'group.create', 'intent', 'b3'), pair_rec(6 * M, 'group.create', 'intent', 'b3')]
    ch = paired_ch(*begun)
    reqs, out, _ = records_all(c, {'range': '24h'}, ADMIN, ch=ch)
    expect(p, 'a beginning with no result, written twice: once in the answer for the bars (the chart draws results only) and in the total',
           ([(r['outcome'], int(r['n'])) for r in ch(reqs['trend'])['data']], out['counts']['total']), ([('started', 1)], 1))
    a, b = idp_rec(6 * M, 'idp.signin', 'failure', 'r1', ev='ev-b1'), idp_rec(3 * M, 'idp.signin', 'failure', 'r1', ev='ev-b1')
    expect(p, 'CONTROL: counted bar by bar the same record is two, and the total is one', [sum(bars([a, b], '24h', per_bar)[0].values()), bars([a, b], '24h', per_bar)[1]], [2, 1])
    return p


def check_the_servers_own_clock(c):
    """The requests as the page writes them, `now()` and all, on a real server, with the records at the server's own time: nothing is refused, and each period holds what it holds on the fixed clock."""
    p = []
    for rng in ('1h', '24h', '7d', '30d'):
        seen = []
        for own in (False, True):
            ch = FakeClickHouse(rows=AUDIT, traces=[])
            ch.unrecorded, ch.own_clock = True, own
            _, out, _ = records_all(c, {'range': rng}, ADMIN, ch=ch)
            seen.append((len(out['rows']), out['counts']['total'], sum(x['v'] for x in out['trend'])))
        expect(p, f'{rng}: rows, total and bars, on the server\'s clock and on the fixed one', seen[1], seen[0])
        expect(p, f'{rng}: there is something to compare', seen[0][0] > 0, True)
    return p


def check_paired_records(c):
    p = []
    M = 60 * 1000

    def seen(rows, extras=None):
        _, out, _ = records_all(c, extras or {}, ADMIN, ch=paired_ch(*rows))
        return out

    def words(out):
        return [(x['action'], x['phase'], x['outcome']) for x in out['rows']]

    pair = [pair_rec(20 * M, 'group.create', 'intent', 'r1'), pair_rec(19 * M, 'group.create', 'result', 'r1', 'success')]
    out = seen(pair)
    expect(p, 'a pair: ONE row, the result, and the figure counts one', (words(out), out['counts']['total'], out['counts']['shown']),
           ([('group.create', 'result', 'success')], 1, 1))
    expect(p, 'a pair: the row-count check agrees', out['check'], True)

    out = seen([pair_rec(20 * M, 'group.create', 'intent', 'r2')])
    expect(p, 'a lone intent: one row, started, counted once', (words(out), out['counts']['total']), ([('group.create', 'intent', 'started')], 1))
    tbl = table(c, out, {}, 'lone intent')
    expect(p, 'a lone intent reads "No result" in the outcome cell, with its own time', (cells(tbl[0])['outcome']['stringValue'], cells(tbl[0])['time']['stringValue'] != ''),
           ('No result', True))
    expect(p, 'a lone intent is complete, not "incomplete"', out['counts']['unread'], 0)

    out = seen([pair_rec(19 * M, 'group.create', 'result', 'r3', 'success')])
    expect(p, 'a lone result: one row', (words(out), out['counts']['total']), ([('group.create', 'result', 'success')], 1))

    out = seen([pair_rec(19 * M, 'group.describe', '', '', 'success')])
    expect(p, 'a record with no phase and no id counts as it always did', (words(out), out['counts']['total']), ([('group.describe', '', 'success')], 1))

    out = seen([pair_rec(20 * M, 'group.delete', 'intent', 'r4'), pair_rec(19 * M, 'group.delete', 'result', 'r4', 'unknown')])
    tbl = table(c, out, {}, 'unknown')
    expect(p, 'unknown: its own word, not an incomplete record, and its own figure',
           (words(out), cells(tbl[0])['outcome']['stringValue'], out['counts']['unread'], [x for x in out['stats'] if x['title'] == 'Not known'][0]['value']),
           ([('group.delete', 'result', 'unknown')], 'Not known', 0, '1'))
    _, fout = facets(c, {}, ADMIN, paired_ch(pair_rec(19 * M, 'group.delete', 'result', 'r4', 'unknown'), pair_rec(18 * M, 'group.create', 'intent', 'r7')))
    expect(p, 'the outcome chips offer "Not known" and "Started, no result recorded" where the window holds them',
           [x['label'] for x in wd(c, 'Listy', 'audit-outcome-chips', fout)['dataSource']], ['All', 'Not known', 'Started, no result recorded'])

    # An intent whose result no filter of the page reaches: still settled, never "no result recorded".
    settled = [pair_rec(30 * M, 'membership.join', 'intent', 'r5', affected='kim', uid='u-kim', user='admin'),
               pair_rec(29 * M, 'membership.join', 'result', 'r5', 'success', user='system:serviceaccount:krateo-system:identity-lifecycle', affected='kim', uid='u-kim')]
    expect(p, 'a filter that excludes the result does not turn its intent into "never recorded" (outcome)',
           words(seen(settled, {'auditOutcome': 'started'})), [])
    expect(p, '... nor does a user filter', words(seen(settled, {'auditUser': 'admin'})), [])
    expect(p, '... nor a range that holds the intent only (1h, result 29 min ago: the pair is one row)',
           words(seen(settled, {'range': '1h'})), [('membership.join', 'result', 'success')])

    def deletion(result, n=3, dup=False):
        rows = [pair_rec(20 * M, 'group.delete', 'intent', 'd1', affected='', group='')]
        rows += [pair_rec((19 * M) - i * 1000, 'membership.leave', 'intent', 'd1', affected=f'person-{i}', uid=f'u-{i}', group='/org/team') for i in range(n)]
        if dup:
            rows.append(pair_rec((19 * M) - 500, 'membership.leave', 'intent', 'd1', affected='person-1', uid='u-1', group='/org/team'))
            rows.append(pair_rec(10 * M, 'group.delete', 'result', 'd1', 'success'))
        if result:
            rows.append(pair_rec(10 * M, 'group.delete', 'result', 'd1', result))
        return rows

    out = seen(deletion('success'))
    expect(p, 'a deletion with three people: ONE row (the result)', (words(out), out['counts']['total']), ([('group.delete', 'result', 'success')], 1))
    out = seen(deletion('unknown'))
    expect(p, '... the same with an unknown outcome: one row', (words(out), out['counts']['total']), ([('group.delete', 'result', 'unknown')], 1))
    out = seen(deletion(''))
    expect(p, '... the same without a result: ONE row, the group.* intent (not the people), "started"',
           (words(out), out['counts']['total']), ([('group.delete', 'intent', 'started')], 1))
    out = seen(deletion('success', dup=True))
    expect(p, '... a repeated delivery of one of its records counts once', (words(out), out['counts']['total'], out['check']),
           ([('group.delete', 'result', 'success')], 1, True))

    # A lone membership intent with no group.* intent of its id is its own row; two of them (no group intent): both are counted (one id, two people).
    out = seen([pair_rec(20 * M, 'membership.join', 'intent', 'r9', affected='kim', uid='u-kim')])
    expect(p, 'a person added, no result yet: one row, started', (words(out), out['counts']['total']), ([('membership.join', 'intent', 'started')], 1))

    # A change by an administrator to their own membership is never filtered out, and says so.
    selfchange = [pair_rec(20 * M, 'membership.join', 'intent', 'r6', affected='admin', uid='u-admin', group='/org/team'),
                  pair_rec(19 * M, 'membership.join', 'result', 'r6', 'success', affected='admin', uid='u-admin', group='/org/team')]
    out = seen(selfchange)
    tbl = table(c, out, {}, 'self')
    expect(p, 'an administrator who adds themselves: shown, and the action says "themselves"',
           (len(out['rows']), cells(tbl[0])['action']['stringValue'], cells(tbl[0])['action']['stringValueKey']),
           (1, 'Added themselves to group', 'app.audit.action.membership-join-self'))

    # The detail: the moments and the people under the deletion, paged by the table, the count the real one.
    def detail(rows, **extra):
        responses, _ = served(paired_ch(*rows))
        responses['moments'] = responses['people'] = responses['rows']
        ex = {'recTime': '2026-11-09 09:54:12', 'recRid': 'd1', 'recPhase': 'result', 'recOutcome': 'success', 'recAction': 'Group deleted'}
        ex.update(extra)
        reqs, _, o = resolve(c.get('RESTAction', 'audit-record'), ex, responses, ADMIN)
        return reqs, o
    reqs, o = detail(deletion('success', dup=True))
    expect(p, 'the drawer: three people (the repeated one once), their count, the two moments',
           (o['peopleCount'], sorted(x['name'] for x in o['people']), [f['label'] for f in o['facts'] if f['label'] in ('Started (UTC)', 'Result recorded (UTC)', 'People')]),
           (3, ['person-0', 'person-1', 'person-2'], ['Started (UTC)', 'Result recorded (UTC)', 'People']))
    expect(p, 'the drawer: both queries are bound to the id and narrowed like the list',
           (len(reqs), all('param_rid=d1' in r[1] for r in reqs if r[0] in ('moments', 'people'))), (len([r for r in reqs if r[0] in ('moments', 'people')]) + len([r for r in reqs if r[0] not in ('moments', 'people')]), True))
    reqs, o = detail(deletion(''), recPhase='intent', recOutcome='started')
    expect(p, 'the drawer of a change with no result: the start, no result, said once',
           ([f['value'] for f in o['facts'] if f['label'] in ('Outcome', 'Result')], [f['label'] for f in o['facts'] if f['label'] == 'Result recorded (UTC)'], o['reason']['code']),
           (['Started, no result recorded'], [], 'outcome_started'))
    reqs, o = detail(deletion('unknown'), recOutcome='unknown')
    expect(p, 'the drawer of an unknown outcome explains it', (o['reason']['code'], 'check the object' in o['reason']['text']), ('outcome_unknown', True))
    reqs, o = detail(deletion('success'), recRid='bad id; DROP')
    expect(p, 'an id that is not an id reads nothing', [r[0] for r in reqs if r[0] in ('moments', 'people')], [])
    return p


def check_trend(c):
    p = []
    for rng, window, bucket, unit, size, n in (('1h', '1 HOUR', '5 MINUTE', 'minute', 300, 12), ('24h', '24 HOUR', '1 HOUR', 'hour', 3600, 24),
                                               ('7d', '7 DAY', '1 DAY', 'day', 86400, 7), ('30d', '30 DAY', '1 DAY', 'day', 86400, 30)):
        reqs, out, _ = records_all(c, {'range': rng}, ADMIN)
        expect(p, f'{rng}: the activity SQL', sql_of(reqs['trend']), TREND_SQL.format(bucket=bucket, window=window, access='', cond=''))
        pts = out['trend']
        series = {s: [x for x in pts if x['series'] == s] for s in ('Success', 'Failure', 'Denied')}
        expect(p, f'{rng}: one point per bucket and outcome, per {unit}', ([len(v) for v in series.values()], out['trendUnit']), ([n, n, n], unit))
        starts = bucket_starts(size, n)
        want_t = [time_label(t) for t in starts] if unit == 'minute' else starts
        expect(p, f'{rng}: consecutive buckets ending in the current one', [x['t'] for x in series['Success']], want_t)
        figs = {x[0]: x[1] for x in figures(out)}
        expect(p, f'{rng}: the lines sum to the figures', [str(sum(x['v'] for x in v)) for v in series.values()],
               [figs['Success'], figs['Failure'], figs['Denied']])
        card = wd(c, 'Card', 'audit-activity-card', out, {'range': rng}, f'activity card ({rng})')
        chart = 'audit-activity-minutes' if unit == 'minute' else 'audit-activity'
        expect(p, f'{rng}: the card draws {chart}', (ids(card['items']), card['extra']),
               ([chart], {'minute': 'per 5 minutes · UTC', 'hour': 'per hour', 'day': 'per day'}[unit]))
        expect(p, f'{rng}: the card\'s words are a catalog message of the same unit', card['extraKey'],
               {'minute': 'app.audit.cards.activity-per-5-minutes', 'hour': 'app.audit.cards.activity-per-hour', 'day': 'app.audit.cards.activity-per-day'}[unit])
        lc = wd(c, 'BarChart', chart, out, {'range': rng}, f'{chart} ({rng})')
        expect(p, f'{rng}: the chart\'s data and time unit', (len(lc['data']), lc.get('xTimeUnit')),
               (3 * n, None if unit == 'minute' else unit))
        p += counts.problems(f'{rng}: Activity', lc, title='records', colors={'Success': 'green', 'Failure': 'red', 'Denied': 'orange'},
                             resolve_rows=lambda rows, out=out, chart=chart, rng=rng: wd(c, 'BarChart', chart, dict(out, trend=rows), {'range': rng}, f'{chart} ({rng}, counts)'))
        expect(p, f'{rng}: the legend and the axis are catalog messages',
               ([(x['value'], x['labelKey']) for x in lc['legendLabels']], lc['axis']['y']['titleKey']),
               ([('Success', 'app.audit.outcome.success'), ('Failure', 'app.audit.outcome.failure'), ('Denied', 'app.audit.outcome.denied')], 'app.audit.cards.activity-axis'))
        other = wd(c, 'BarChart', 'audit-activity' if unit == 'minute' else 'audit-activity-minutes', out, {'range': rng}, f'other chart ({rng})')
        expect(p, f'{rng}: the other chart is empty', other['data'], [])
    _, out, _ = records_all(c, {'range': '24h'}, ADMIN)
    hour = {x['t']: x['v'] for x in out['trend'] if x['series'] == 'Success'}
    # read from the rows of the same read, an independent query: the successes dated at or after the start of the current hour
    start = bucket_starts(3600, 24)[-1]
    expect(p, '24h: the current hour holds the newest success (and the successes of the rows dated in it)', hour[start],
           sum(1 for r in out['rows'] if r['outcome'] == 'success' and int(r['tsMs']) // 1000 >= start))
    _, bad, _ = records_all(c, {}, ADMIN, broken=('trend',))
    expect(p, 'trend unread: no points (the card is left out)', (bad['trend'], bad['trendFailed']), ([], True))
    return p


def time_label(t):
    import datetime
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime('%H:%M')


def check_side_charts(c):
    p = []
    _, out, _ = records_all(c, {}, ADMIN)
    expect(p, 'outcomes donut', wd(c, 'PieChart', 'audit-outcomes', out)['data'],
           [{'outcome': 'Success', 'count': 8}, {'outcome': 'Failure', 'count': 2}, {'outcome': 'Denied', 'count': 1}])
    # the legend lists the outcomes that occur (checked with the outcomes page); here every one occurs, so each one's wording is seen
    expect(p, 'the donut\'s legend is worded by catalog messages, Other included',
           [(x['value'], x['labelKey']) for x in wd(c, 'PieChart', 'audit-outcomes', dict(out, byOutcome=[{'outcome': v, 'count': 1} for v in ('Success', 'Failure', 'Denied', 'Not known', 'Started', 'Other')]))['legendLabels']],
           [('Success', 'app.audit.outcome.success'), ('Failure', 'app.audit.outcome.failure'), ('Denied', 'app.audit.outcome.denied'), ('Not known', 'app.audit.outcome.unknown'), ('Started', 'app.audit.outcome.started-short'), ('Other', 'app.audit.outcome.other')])
    expect(p, 'top users: bars against the first, a row filters to the user',
           [(x['label'], x['count'], x['percent'], x['href']) for x in wd(c, 'Listy', 'audit-top-users', out)['dataSource']],
           [('admin', '4', 100, '/audit?range=24h&auditUser=admin'), ('j.doe', '4', 100, '/audit?range=24h&auditUser=j.doe'),
            ('— (no user name)', '2', 50, '/audit?range=24h&auditUser=%28none%29'), ('ci-bot', '1', 25, '/audit?range=24h&auditUser=ci-bot')])
    expect(p, 'top namespaces: six, a cluster-scoped row does not navigate',
           [(x['label'], x['count'], x['href']) for x in wd(c, 'Listy', 'audit-top-namespaces', out)['dataSource']],
           [('team-a', '5', '/audit?range=24h&auditNamespace=team-a'), ('team-b', '2', '/audit?range=24h&auditNamespace=team-b'),
            ('— (no namespace)', '1', ''), ('demo-system', '1', '/audit?range=24h&auditNamespace=demo-system'),
            ('krateo-system', '1', '/audit?range=24h&auditNamespace=krateo-system'),
            ('old-team', '1', '/audit?range=24h&auditNamespace=old-team')])
    reqs, ta, _ = records_all(c, {'auditNamespace': 'team-a'}, ADMIN)
    expect(p, 'the breakdown SQL carries the chips', sql_of(reqs['breakdown']),
           breakdown_sql(cond=" AND LogAttributes['k8s.namespace.name'] = 'team-a'"))
    expect(p, 'the charts follow the chips', ([(x['label'], x['count']) for x in ta['topUsers']], [x['label'] for x in ta['topNamespaces']], ta['byOutcome']),
           ([('j.doe', '4'), ('— (no user name)', '1')], ['team-a'],
            [{'outcome': 'Success', 'count': 3}, {'outcome': 'Failure', 'count': 1}, {'outcome': 'Denied', 'count': 1}]))
    _, member, _ = records_all(c, {}, TEAM_A)
    expect(p, 'a member\'s charts count their namespaces only', [x['label'] for x in member['topNamespaces']], ['team-a'])
    odd = AUDIT + [rec(30 * 60 * 1000, 'team-a', 'j.doe', 'PATCH', 'githubrepos', 'odd', 'partial', 200, group='github.krateo.io')]
    _, o, _ = records_all(c, {}, ADMIN, FakeClickHouse(rows=odd))
    expect(p, 'an outcome the library does not write is Other (gray)', o['byOutcome'][-1], {'outcome': 'Other', 'count': 1})
    expect(p, '... and its card is gray', [x['tone'] for x in wd(c, 'Listy', 'audit-cards', o, {}, 'cards (odd)')['dataSource'] if x['title'] == 'Update odd'], ['other'])
    for name in ('audit-top-users', 'audit-top-namespaces'):
        tpl = wd(c, 'Listy', name, out)['itemTemplate']
        expect(p, f'{name}: a percent bar per row', (tpl['bar']['percent'], tpl['bar']['label'], tpl['navigateTo']), ('{percent}', '{count}', '{href}'))
    return p


QUOTE_AND_BACKSLASH = "it's\\a"


def check_emergency_access_records(c):
    """EMERGENCY ACCESS RECORDS. Only a reader of every namespace reads them, even one written in a namespace a team member may read. The person who took the step is named
    (never the controller); the platform's own step and a step with no person are keyed in the chips AND in the top users panel; and another source's record that names an
    affected person keeps its "person · object" name."""
    p = []
    act = {'kind': 'Grant', 'group': 'breakglass.krateo.io', 'scope': BREAKGLASS}
    def emergency(n, action, **who):
        r = rec(n * 60 * 1000, 'team-a', 'system:serviceaccount:krateo-system:break-glass-controller', 'PATCH', 'grants', f'grant-{n}', 'success', 200, action=action, **act)
        del r['LogAttributes']['http.response.status_code']      # it is not an HTTP request
        r['LogAttributes'].update({'krateo.audit.affected_user.name': 'anna.rossi', 'krateo.audit.grant.scope_name': 'view-orders', **{f'krateo.audit.{k.replace("__", ".")}': v for k, v in who.items()}})
        return r
    mine = [emergency(1, 'grant.approve', acted_by__name='marta.verdi'), emergency(2, 'grant.expire'), emergency(3, 'grant.revoke')]
    rows = AUDIT + mine
    _, out, _ = records_all(c, {}, ADMIN, ch=FakeClickHouse(rows=rows))
    def objects(o, label):
        drawn = [cells(r) for r in table(c, o, {}, label)]
        return sorted(x['object']['stringValue'] for x in drawn if x['object']['stringValue'].endswith('view-orders'))
    expect(p, 'an administrator reads all three, each named by the affected person and the right', objects(out, 'audit-records (emergency)'), ['anna.rossi · view-orders'] * 3)
    _, member, _ = records_all(c, {}, TEAM_A, ch=FakeClickHouse(rows=rows))
    expect(p, 'a member of the namespace reads none of them', [r['grantId'] for r in member['rows'] if r['scope'] == BREAKGLASS], [])
    expect(p, 'CONTROL: the same member does read other records of the namespace', bool(member['rows']), True)
    keys = {x['label']: x.get('labelKey') for x in out['topUsers']}
    expect(p, 'top users: the platform and the unknown person are keyed', (keys.get('The platform'), keys.get('Not known'), 'system:serviceaccount:krateo-system:break-glass-controller' in keys),
           ('app.audit.user.platform', 'app.audit.outcome.unknown', False))
    # The file: who, which, where, from, until and what it allows, for emergency records only; every other row has no such cell.
    def filed(row):
        o = records_all(c, {}, ADMIN, ch=FakeClickHouse(rows=[row]))[1]
        x = cells(tbi.resolved_widget(c, 'Table', 'audit-records', o, {}, 'audit-records (emergency file)')['spec']['widgetData']['dataSource'][0])
        return [x.get(k, {}).get('stringValue') for k in ('emergencyFor', 'emergencyName', 'emergencyWhere', 'emergencyFrom', 'emergencyUntil', 'emergencyRight')]
    period = {'grant__not_before': '2027-01-05T08:10:00Z', 'grant__expires_at': '2027-01-05T10:10:00Z'}
    expect(p, 'the file, an approval in one namespace', filed(emergency(5, 'grant.approve', grant__scope='change', grant__target_namespace='team-a', **period)),
           ['anna.rossi', 'view-orders', 'Namespace team-a', '2027-01-05 08:10:00', '2027-01-05 10:10:00', 'Can make changes'])
    expect(p, 'the file, a refusal: it never had a period', filed(emergency(6, 'grant.deny', grant__scope='view')), ['anna.rossi', 'view-orders', 'The whole cluster', None, None, 'Read only'])
    expect(p, 'the file, an approval that does not say', filed(emergency(7, 'grant.approve')), ['anna.rossi', 'view-orders'] + ['Not recorded'] * 4)
    expect(p, 'the file, any other record: empty', filed(AUDIT[0]), [None] * 6)
    # A refused request is a success of the refusal: a dash, never the word "none", and nothing is called missing. The page as it was says both.
    def refused(chart):
        rows = [emergency(4, 'grant.deny', acted_by__name='marta.verdi')]
        _, o, _ = records_all(chart, {}, ADMIN, ch=FakeClickHouse(rows=rows))
        wd_ = tbi.resolved_widget(chart, 'Table', 'audit-records', o, {}, 'audit-records (refused)')['spec']['widgetData']
        x = cells(wd_['dataSource'][0])
        ex = {k: x.get(v, {}).get('stringValue', '') for k, v in wd_['actions']['openDrawer'][0]['extras'].items()}
        facts = {f['label']: f.get('value') for f in drawer(chart, ex)['facts']}
        return x['outcome']['stringValue'], facts.get('Outcome'), 'Missing facts' in facts
    expect(p, 'a refused request: a dash in the table and in the drawer, nothing missing', refused(c), ('—', '—', False))
    # BOTH KINDS OF REFUSED REQUEST TOGETHER, beside an approved one: a dash, in the total, under no outcome, never incomplete.
    def request(n, word, attr=''):
        r = rec(n * 60 * 1000, 'krateo-system', 'marta.verdi', 'PUT', 'accessrequests', f'req-{n}', 'success', 200, group='identity.krateo.io', action='accessrequest.decision', scope=IDENT)
        del r['LogAttributes']['http.response.status_code']
        r['LogAttributes']['krateo.audit.affected_user.name'] = 'anna.rossi'
        r['Body'] = f'access request {word}'
        if attr:
            r['LogAttributes']['krateo.audit.decision'] = attr
        return r
    both = [emergency(8, 'grant.deny', acted_by__name='marta.verdi'), request(9, 'rejected'), request(10, 'approved')]
    ch = FakeClickHouse(rows=both)
    def told(extras):
        o = records_all(c, extras, ADMIN, ch=ch)[1]
        return o, {cells(r)['action']['stringValue']: cells(r)['outcome']['stringValue'] for r in table(c, o, extras, 'audit-records (refusals)')}
    o, seen = told({})
    dash, ok = '—', 'success'
    expect(p, 'both refusals show a dash, the approval its success', seen, {'Emergency access refused': dash, 'Request rejected': dash, 'Request approved': ok})
    expect(p, 'the tiles: three records in all, one success, no failure, none denied', [x[1] for x in figures(o)][:4], ['3', '1', '0', '0'])
    expect(p, 'the donut holds the approval alone', [(x['outcome'], str(x['count'])) for x in o['byOutcome']], [('Success', '1')])
    expect(p, 'nothing is called incomplete', ([r['incomplete'] for r in o['rows']], [r['conforming'] for r in o['rows']], o['noteParams']['caveat']), ([''] * 3, [True] * 3, 'none'))
    expect(p, 'the filter by success leaves both out', told({'auditOutcome': 'success'})[1], {'Request approved': ok})
    chips = tbi.widget(c, 'Listy', 'audit-outcome-chips', 'dataSource', facets(c, {}, ADMIN, ch=ch)[1], {})
    expect(p, 'the chips offer success once and no word for the refusals', [x['label'] for x in chips], ['All', 'Success'])
    detail_ = {f['label']: f.get('value') for f in drawer(c, {'recTime': '2027-01-05 08:00:00', 'recUser': 'marta.verdi', 'recAction': 'Request rejected', 'recOutcome': 'none'})['facts']}
    expect(p, 'the opened record: a dash', detail_['Outcome'], dash)
    # The decision: the record's own attribute first, whatever the text says; the text alone on an older record; with neither the decision is not guessed, the action is
    # "Request decided", the outcome is the record's own, and nothing fails.
    def decided(*a):
        out = records_all(c, {}, ADMIN, ch=FakeClickHouse(rows=[request(11, *a)]))[1]
        x = cells(table(c, out, {}, 'audit-records (decision)')[0])
        return (x['action']['stringValue'], x['action'].get('stringValueKey'), x['outcome']['stringValue'], x['decision']['stringValue'], out['noteParams']['caveat'], [t[1] for t in figures(out)][:2])
    no = ('Request rejected', 'app.audit.action.request-rejected', dash, 'Rejected', 'none', ['1', '0'])
    yes = ('Request approved', 'app.audit.action.request-approved', ok, 'Approved', 'none', ['1', '1'])
    expect(p, 'the attribute alone, beside a text not known', (decided('turned down', 'rejected'), decided('let in', 'approved')), (no, yes))
    expect(p, 'the attribute wins over a text that says otherwise', decided('approved', 'rejected'), no)
    expect(p, 'the text alone', (decided('rejected'), decided('approved')), (no, yes))
    expect(p, 'neither: request decided, the outcome as recorded, the decision not recorded, no error', decided('turned down'),
           ('Request decided', 'app.audit.action.request-decided', ok, 'Not recorded', 'none', ['1', '1']))
    texts = [n for n in sorted(os.listdir(os.path.join(CHART, 'templates'))) for line in open(os.path.join(CHART, 'templates', n), encoding='utf-8') if 'access request rejected' in line]
    expect(p, 'the text of a rejection stands in one place', texts, ['_audit.tpl'])
    expect(p, 'CONTROL: without the word for it the drawer says "none"', refused(with_file('restaction.audit-record.yaml', ', "none": "—"}[', '}['))[1], 'none')
    expect(p, 'CONTROL: without it in the list of outcomes the drawer says a detail is missing', refused(with_file('restaction.audit-records.yaml', '"started", "none")) then empty', '"started")) then empty'))[2], True)
    return p


def check_search(c):
    p = []
    reqs, out, ch = records_all(c, {'q': '  STOREFRONT  '}, ADMIN)
    expect(p, 'every query carries the search predicate, the value never in the SQL',
           {k: sql_of(v) for k, v in reqs.items()},
           {'rows': ROWS_SQL.format(window='24 HOUR', access='', cond=SEARCH),
            'summary': SUMMARY_SQL.format(window='24 HOUR', access='', cond=SEARCH),
            'trend': TREND_SQL.format(bucket='1 HOUR', window='24 HOUR', access='', cond=SEARCH),
            'breakdown': breakdown_sql(cond=SEARCH)})
    expect(p, 'the value is a bound parameter, trimmed', {split_request(v)[1].get('q') for v in reqs.values()}, {'STOREFRONT'})
    expect(p, 'case-insensitive: the records that match', (out['q'], sorted({r['name'] for r in out['rows']}), len(out['rows'])),
           ('STOREFRONT', ['storefront-web'], 4))
    nt_rows = sum(cells(r)['trace']['stringValue'] == 'No trace arrived' for r in table(c, out, {'q': 'STOREFRONT'}, 'audit-records (search, untraced)'))
    expect(p, 'the figures follow it (Untraced: the rows that say "No trace arrived", 3 of the 4, one has a kept trace)', ([x[1] for x in figures(out)], nt_rows), (['4', '2', '1', '1', '3'], 3))
    expect(p, 'the lines follow it', sum(x['v'] for x in out['trend']), 4)
    expect(p, 'the charts follow it', [(x['label'], x['count']) for x in out['topUsers']], [('j.doe', '3'), ('— (no user name)', '1')])
    expect(p, 'only the placeholder row names a key', [x.get('labelKey') for x in out['topUsers']], [None, 'app.audit.top.no-user'])
    for q, want in (('ci-bot', ['release-tag']), ('create', ['audit-reader', 'storefront-web', 'storefront-web', 'storefront-web']),
                    ('Denied', ['storefront-web']), ('api.github', ['storefront-web']), ('RBAC.authorization', ['audit-reader']),
                    ('export', ['audit-records'])):
        _, o, _ = records_all(c, {'q': q}, ADMIN)
        expect(p, f'?q={q}: by what the record shows', sorted(r['name'] for r in o['rows']), want)
    _, o, _ = records_all(c, {'q': '   '}, ADMIN)
    expect(p, 'a blank search is no search', (sql_of(records_all(c, {'q': '   '}, ADMIN)[0]['rows']), o['q']),
           (ROWS_SQL.format(window='24 HOUR', access='', cond=''), ''))
    # Every route keeps it.
    ex = {'q': 'STOREFRONT'}
    expect(p, 'a bar keeps it', out['topUsers'][0]['href'], '/audit?range=24h&auditUser=j.doe&q=STOREFRONT')
    freqs, fac = facets(c, ex, ADMIN)
    expect(p, 'the chips count the records the search finds (the facets SQL)', sql_of(freqs[0][1]),
           facets_sql(access=SEARCH))
    expect(p, '... their counts', [(x['name'], x['count']) for x in fac['facets']['users']], [('j.doe', 3), ('(none)', 1)])
    oc = tbi.widget(c, 'Listy', 'audit-outcome-chips', 'dataSource', fac, ex)
    expect(p, 'an outcome chip keeps it', oc[1]['route'], '/audit?range=24h&auditOutcome=success&q=STOREFRONT')
    for name in ('audit-namespace-chips', 'audit-user-chips'):
        expect(p, f'{name} keep it', tbi.widget(c, 'Listy', name, 'dataSource', fac, ex)[1]['route'].endswith('&q=STOREFRONT'), True)
    href, prompt = ask(fac['askHref'])
    expect(p, 'Ask Agentiko keeps it and says the view is searched', (href, prompt.split(':')[0]),
           ('/audit?range=24h&q=STOREFRONT', 'Summarise the audit trail for the last 24 hours, only the records matching the search "STOREFRONT"'))
    # Nothing matches: said.
    _, none, _ = records_all(c, {'q': 'zzz'}, ADMIN)
    expect(p, 'nothing matches: the card says so', (ids(wd(c, 'Card', 'audit-list-card', none, {'q': 'zzz'})['items']),
                                                    wd(c, 'Paragraph', 'audit-empty', none, {'q': 'zzz'})['text'],
                                                    wd(c, 'Paragraph', 'audit-empty', none, {'q': 'zzz'})['type']),
           (['audit-read-at', 'audit-unknown-sources', 'audit-outcome-chips', 'audit-signins-chip', 'audit-empty', 'audit-completeness'], 'No record matches "zzz".', 'secondary'))
    expect(p, 'nothing matches: figures are 0, not unread', [x[1] for x in figures(none)], ['0'] * 5)
    _, fz = facets(c, {'q': 'zzz'}, ADMIN)
    expect(p, 'nothing matches: the prompt says so', ask(fz['askHref'])[1].startswith(
        'The audit trail holds no records for the last 24 hours, only the records matching the search "zzz".'), True)
    return p


SEARCH_INJECTIONS = ["x' OR '1'='1", "') OR 1=1 --", "storefront' --", "\\' OR 1=1 --", "\\", "{q:String}",
                     "a&param_q=b", "%27", "1; DROP TABLE krateo_audit", "admin'--", "' UNION ALL SELECT 1 --"]


UNKNOWN_KNOWN = ['github.com/krateo-platformops/snowplow/audit', 'rest-dynamic-controller/audit', 'github.com/krateo-platformops/rest-dynamic-controller/audit',
                 'github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/action',
                 'github.com/krateo-platformops/access-review/audit', 'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/idp',
                 BREAKGLASS, 'github.com/krateo-platformops/authn/audit',
                 'github.com/krateo-platformops/authn/audit/controller', 'github.com/krateo-platformops/observability/gateway-audit',
                 'github.com/krateo-platformops/composition-dynamic-controller/audit', 'github.com/krateo-platformops/audit',
                 'github.com/krateo-platformops/core-provider/audit', 'github.com/krateo-platformops/oasgen-provider/audit', 'request']


def unknown_sql(window='24 HOUR'):
    """The one read of audit-unknown-sources, written out independently of the chart: every scope in none of the page's lists, counted by source."""
    return ("SELECT ScopeName, count() AS n, toUnixTimestamp(min(Timestamp)) AS first, toUnixTimestamp(max(Timestamp)) AS last FROM krateo_audit "
            f"WHERE Timestamp > now() - INTERVAL {window} AND ScopeName NOT IN (" + ', '.join(f"'{x}'" for x in UNKNOWN_KNOWN) + ") GROUP BY ScopeName ORDER BY n DESC, ScopeName LIMIT 50 FORMAT JSON")


def unknown(c, extras=None, caller=ADMIN, rows=None, broken=False, ra=None):
    ch = FakeClickHouse(rows=AUDIT if rows is None else rows)
    responses, _ = served(ch)
    responses['unknown'] = (lambda path: None) if broken else ch
    reqs, _, out = resolve(ra or c.get('RESTAction', 'audit-unknown-sources'), extras or {}, responses, caller)
    return [r for r in reqs if r[0] == 'unknown'], out


def check_unknown_sources(c):
    """THE LINE ABOUT RECORDS FROM A SOURCE THE PAGE DOES NOT KNOW. An administrator sees how many records each source holds that is in none of the page's lists;
    the sources the page leaves out on purpose (audit.scopes.excluded), the authn scope and the read scopes are never named; the range is followed; a read that fails
    says so; nobody else triggers a request. The control removes the administrator gate and shows a member's request would then go out."""
    p = []
    extra = [rec(H, 'team-a', 'x', 'POST', 'things', f'n{i}', 'success', 201, scope=sc) for sc, k in
             (('vendor/a/audit', 3), ('vendor/b/audit', 2), ('vendor/d/audit', 1), ('vendor/e/audit', 1), ('vendor/f/audit', 1), ('vendor/g/audit', 1)) for i in range(k)]
    extra += [rec(30 * H, 'team-a', 'x', 'POST', 'things', 'old', 'success', 201, scope='vendor/c/audit')]                       # 30 hours ago: only in 7d
    extra += [rec(H, 'team-a', 'x', 'POST', 'things', f'q{i}', 'success', 201, scope='request') for i in range(4)]            # excluded, with its reason
    extra += [rec(H, 'team-a', 'x', 'POST', 'things', f'r{i}', 'success', 201, scope='github.com/krateo-platformops/authn/audit/controller', action='authn.renew') for i in range(2)]
    extra += [rec(H, 'team-a', 'x', 'POST', 'things', f'u{i}', 'success', 201, scope=AUTHN, action='authn.refresh') for i in range(2)]      # authn: known, read in part
    # 1. the stock fixture holds one record of a source nobody listed: the singular, in the words of the catalog's English text
    reqs, out = unknown(c)
    expect(p, 'one source: the request is the one query, encoded once', [sql_of(pth) for _, pth in reqs], [unknown_sql()])
    expect(p, 'one source: the source and its number', [(s['name'], s['count']) for s in out['sources']], [('krateo-example/c8', 1)])
    expect(p, 'one source: the line', (out['line']['key'], out['line']['params'], out['line']['text']),
           ('app.audit.unknown.one', {'count': 1, 'source': 'krateo-example/c8'}, '1 record from a source this page doesn’t know isn’t shown: krateo-example/c8.'))
    expect(p, 'one source: not failed, scope all', (out['failed'], out['scope']), (False, 'all'))
    # 2. several: the top 5 by number then name, "and 2 more", every source in the opened part; excluded, authn and the out-of-range one are not named
    reqs, out = unknown(c, rows=AUDIT + extra)
    expect(p, 'several: the sources by number, then name; none of the excluded, authn or the old one',
           [(s['name'], s['count']) for s in out['sources']],
           [('vendor/a/audit', 3), ('vendor/b/audit', 2), ('krateo-example/c8', 1), ('vendor/d/audit', 1), ('vendor/e/audit', 1), ('vendor/f/audit', 1), ('vendor/g/audit', 1)])
    expect(p, 'several: the line', (out['line']['key'], out['line']['params']),
           ('app.audit.unknown.many', {'count': 10, 'sources': 7, 'list': 'vendor/a/audit (3), vendor/b/audit (2), krateo-example/c8 (1), vendor/d/audit (1), vendor/e/audit (1)', 'more': 2}))
    expect(p, 'several: the English text', out['line']['text'],
           '10 records from 7 sources this page doesn’t know aren’t shown: vendor/a/audit (3), vendor/b/audit (2), krateo-example/c8 (1), vendor/d/audit (1), vendor/e/audit (1) and 2 more.')
    coll = wd(c, 'Collapse', 'audit-unknown-sources', out)
    item = coll['items'][0]
    expect(p, 'the panel: closed, the line is its title, the sources open under it, the closing sentence below',
           (coll['defaultActiveKey'], len(coll['items']), item['labelKey'], item['labelParams']['more'], len(item['dataSource']), item['footerKey'], item['footer']),
           ([], 1, 'app.audit.unknown.many', 2, 7, 'app.audit.unknown.detail-note-who', 'They aren’t in the list or in the totals. Ask a platform administrator to add each source to the Audit page.'))
    expect(p, 'the opened part: name, number, first and last time', item['dataSource'][0], {'name': 'vendor/a/audit', 'detail': '3 · ' + '2026-11-09 09:04:12'[:16] + ' – ' + '2026-11-09 09:04:12'[:16]})
    # 3. the range is followed
    reqs, out = unknown(c, {'range': '7d'}, rows=AUDIT + extra)
    expect(p, '7d: the request reads 7 days and the source of 30 hours ago appears', ([sql_of(pth) for _, pth in reqs], 'vendor/c/audit' in [s['name'] for s in out['sources']]),
           ([unknown_sql('7 DAY')], True))
    # 4. nothing unknown: nothing is drawn
    known_only = [r for r in AUDIT if r['ScopeName'] != 'krateo-example/c8']
    reqs, out = unknown(c, rows=known_only)
    expect(p, 'nothing unknown: no line, no panel', (out['line'], wd(c, 'Collapse', 'audit-unknown-sources', out)['items']), (None, []))
    # 5. the read fails: said, never read as none
    reqs, out = unknown(c, broken=True)
    coll = wd(c, 'Collapse', 'audit-unknown-sources', out)
    expect(p, 'a failed read says it could not check', (out['failed'], out['line']['key'], [(i['labelKey'], i.get('collapsible'), 'dataSource' in i) for i in coll['items']]),
           (True, 'app.audit.unknown.failed', [('app.audit.unknown.failed', 'disabled', False)]))
    expect(p, 'a failed read: the English text', out['line']['text'], 'Couldn’t check whether other sources have records.')
    # 6. nobody else triggers a request, and the card mounts the line only for `all`
    for who, caller in (('a member of one namespace', TEAM_A), ('a member of two', TEAM_AB), ('someone with no grant', NOBODY)):
        reqs, out = unknown(c, rows=AUDIT + extra, caller=caller)
        expect(p, f'{who}: no ClickHouse request and no line', (reqs, out['line'], out['scope']), ([], None, 'other'))
    _, mine, _ = records_all(c, {}, TEAM_A)
    expect(p, 'a member of one namespace: the records card has no unknown-sources line', 'audit-unknown-sources' in ids(wd(c, 'Card', 'audit-list-card', mine, {})['items']), False)
    _, adm, _ = records_all(c, {}, ADMIN)
    expect(p, 'an administrator: the records card starts with it', ids(wd(c, 'Card', 'audit-list-card', adm, {})['items'])[:3], ['audit-read-at', 'audit-unknown-sources', 'audit-outcome-chips'])
    # CONTROL: without the administrator gate a member's request goes out, so the checks above can see it
    loose = copy.deepcopy(c.get('RESTAction', 'audit-unknown-sources'))
    step = next(x for x in loose['spec']['api'] if x['name'] == 'unknown')
    assert '| select(.all) ]' in step['dependsOn']['iterator']
    step['dependsOn']['iterator'] = step['dependsOn']['iterator'].replace('| select(.all) ]', '| select(.all or (.acc | length) > 0) ]')
    reqs, _ = unknown(c, rows=AUDIT + extra, caller=TEAM_A, ra=loose)
    expect(p, 'CONTROL: without the gate a member of one namespace would trigger the read', len(reqs), 1)
    return p


def check_narrowed_on_a_real_server(c):
    """Every way to narrow the page, on the platform's own table and as the page's login: no query is refused, and the list holds what the stand-in says it should. A real server only."""
    p = []
    def refusal(call):
        try:
            return '' if call() is not None else 'nothing'
        except RuntimeError as exc:
            return (re.findall(r'Code: \d+', str(exc)) or [str(exc)[:200]])[0]
    who = lambda r: r['LogAttributes'].get('user.name', '')
    for caller in (ADMIN, TEAM_A):
        for case in ({'auditUser': 'j.doe'}, {'auditUser': '(none)'}, {'auditUser': 'nobody.here'}, {'auditOutcome': 'failure'}, {'auditUser': 'j.doe', 'auditOutcome': 'failure'},
                     {'auditNamespace': 'team-a', 'auditUser': 'j.doe', 'auditOutcome': 'success'}, {'q': 'storefront'}, {'q': 'DOE', 'auditUser': 'j.doe'}, {'auditUser': 'j.doe', 'auditSignins': 'all'}):
            ch = FakeClickHouse(rows=AUDIT, traces=[])
            ch.unrecorded = True
            got = {}
            expect(p, f'{caller.name} {case}: the list, the figures and the charts are answered', refusal(lambda: got.update(out=records_all(c, case, caller, ch=ch)[1]) or got), '')
            expect(p, f'{caller.name} {case}: the filter buttons are answered', refusal(lambda: facets(c, case, caller, ch=ch)), '')
            if case == {'auditUser': 'j.doe'} and got:
                day = [r for r in AUDIT if who(r) == 'j.doe' and r['ScopeName'] in (SNOW, RDC, IDENT) and NOW_MS - r['Timestamp'] < 24 * H and not r['LogAttributes'].get('krateo.action', '').endswith('.dryRun')
                       and r['LogAttributes'].get('krateo.audit.dry_run') != 'true' and (caller is ADMIN or r['LogAttributes'].get('k8s.namespace.name') == 'team-a')]
                expect(p, f'{caller.name}: the list by user holds that user\'s records', (len(got['out']['rows']), {r['user'] for r in got['out']['rows']}), (len(day), {'j.doe'}))
    ch = FakeClickHouse(rows=AUDIT, traces=[])
    ch.unrecorded = True
    version = ch._run('SELECT version()').strip()
    if version.startswith('26.10.3.'):      # the server this setting is for; on one that takes the query without it there is nothing to show
        bare = copy.deepcopy(c.get('RESTAction', 'audit-records'))
        for step in bare['spec']['api']:
            step['path'] = step.get('path', '').replace(quote(SQL_SETTINGS, safe=''), '')
        responses, _ = served(ch)
        expect(p, 'CONTROL: without the setting this server refuses the list by user', refusal(lambda: resolve(bare, {'auditUser': 'j.doe'}, responses, ADMIN)), 'Code: 8')
    return p


def check_every_pair_of_filters_on_a_real_server(c):
    """Every filter of the page and every combination of two, for both readers: a real server answers the list and the filter buttons, and the list of two filters is what the lists of each have in common.
    The user filter with the page's own two values too: 'krateo:platform' (the platform ended an emergency access) and 'krateo:unknown' (nobody is named). A real server only."""
    p = []
    def emergency(minutes, action, attrs):
        return rec(minutes * 60000, 'krateo-system', 'system:serviceaccount:krateo-system:break-glass', 'PATCH', 'grants', f'grant-{minutes}', 'success', 200, group='breakglass.krateo.io', action=action, scope=BREAKGLASS, extra=attrs)
    rows = AUDIT + [emergency(7, 'grant.approve', {'krateo.audit.acted_by.name': 'j.doe'}), emergency(8, 'grant.expire', {}), emergency(9, 'grant.revoke', {'krateo.audit.acted_by.program': 'true'}), emergency(10, 'grant.request', {})]
    filters = [('auditUser', v) for v in ('j.doe', '(none)', 'krateo:platform', 'krateo:unknown', 'nobody.here')] + [('auditOutcome', v) for v in ('success', 'failure', 'denied', 'unknown', 'started')] + [
        ('auditNamespace', 'team-a'), ('auditNamespace', 'krateo-system'), ('auditKind', 'githubrepos'), ('auditName', 'storefront-web'), ('q', 'storefront'), ('q', 'DOE')]
    for caller in (ADMIN, TEAM_A):
        held = {}
        def ask(case):
            ch = FakeClickHouse(rows=rows, traces=[])
            ch.unrecorded = True
            try:
                out = records_all(c, case, caller, ch=ch)[1]
                facets(c, case, caller, ch=ch)
            except RuntimeError as exc:
                p.append(f'{caller.name} {case}: refused, {(re.findall(r"Code: [0-9]+", str(exc)) or [str(exc)[:200]])[0]}')
                return None
            return {json.dumps({k: v for k, v in r.items() if k != 'matched'}, sort_keys=True) for r in out['rows']}      # `matched` is the length of the whole list, the same on every row
        for f in filters:
            held[f] = ask(dict([f]))
        for a, b in itertools.combinations(filters, 2):
            if a[0] == b[0]:
                continue
            both = ask(dict([a, b]))
            if None not in (both, held[a], held[b]):
                expect(p, f'{caller.name} {dict([a, b])}: what both lists hold', len(both ^ (held[a] & held[b])), 0)
        if caller is ADMIN:
            expect(p, 'the platform\'s and the unnamed emergency records are found by their own values', [len(held[('auditUser', v)] or ()) for v in ('krateo:platform', 'krateo:unknown')], [2, 1])
    return p


def check_search_injection(c):
    """The search is the one free-text input that reaches ClickHouse. It is a bound parameter: the SQL
    text is the same for every value, the value arrives exactly as typed (after ClickHouse reads the
    escaped format), and sqlite EXECUTES the query with it, so an injection that worked would show
    rows or break the table here."""
    p = []
    for bad in SEARCH_INJECTIONS:
        reqs, out, ch = records_all(c, {'q': bad}, ADMIN)
        expect(p, f'q={bad!r}: four queries', sorted(reqs), ['breakdown', 'rows', 'summary', 'trend'])
        expect(p, f'q={bad!r}: the SQL is the fixed text', sql_of(reqs.get('rows', '/?query=')), ROWS_SQL.format(window='24 HOUR', access='', cond=SEARCH))
        expect(p, f'q={bad!r}: ClickHouse binds exactly the value', {ch_param(split_request(v)[1].get('q', '')) for v in reqs.values()}, {bad.strip()})
        for name, raw in reqs.items():
            if unquote(sql_of(raw)) != sql_of(raw):
                p.append(f'q={bad!r}: {name} SQL encoded twice')
        want = [r for r in AUDIT if r['ScopeName'] in (SNOW, RDC) and bad.strip().lower() in ' '.join(r['LogAttributes'].values()).lower()]
        expect(p, f'q={bad!r}: rows (none of the trail holds it)', (out['rows'], len(want)), ([], 0))
        expect(p, f'q={bad!r}: not refused', (out['rejected'], out['failed']), ([], False))
        expect(p, f'q={bad!r}: the trail is intact', ch.audit_rows(), len(AUDIT))
    # A value with a quote AND a backslash is found exactly: the backslash is doubled for ClickHouse's
    # escaped format, so it is searched for as itself.
    odd = AUDIT + [rec(60 * 1000, 'team-a', 'j.doe', 'PATCH', 'githubrepos', QUOTE_AND_BACKSLASH, 'success', 200, group='github.krateo.io')]
    reqs, out, _ = records_all(c, {'q': QUOTE_AND_BACKSLASH}, ADMIN, FakeClickHouse(rows=odd))
    expect(p, 'a quote and a backslash: the one record that holds them', [r['name'] for r in out['rows']], [QUOTE_AND_BACKSLASH])
    expect(p, '... sent with the backslash doubled', split_request(reqs['rows'])[1]['q'], "it's\\\\a")
    # Refused: a control character, or more than 200 characters. No request, said.
    for bad in ('a\nb', 'tab\there', 'x' * 201):
        reqs, out, _ = records_all(c, {'q': bad}, ADMIN)
        expect(p, f'q={bad[:12]!r}…: no request', reqs, {})
        expect(p, f'q={bad[:12]!r}…: refused, said', (out['rejected'], out['note']),
               (['search'], 'The search is longer than 200 characters or holds a control character, so nothing was read.'))
        expect(p, f'q={bad[:12]!r}…: the empty line is a warning', tbi.widget(c, 'Paragraph', 'audit-empty', 'type', out, {'q': bad}), 'warning')
        freqs, _ = facets(c, {'q': bad}, ADMIN)
        expect(p, f'q={bad[:12]!r}…: facets make no request', freqs, [])
    reqs, _, _ = records_all(c, {'q': 'x' * 200}, ADMIN)
    expect(p, '200 characters: accepted', sorted(reqs), ['breakdown', 'rows', 'summary', 'trend'])
    # A member's search stays narrowed to their namespaces.
    reqs, out, _ = records_all(c, {'q': 'storefront'}, TEAM_A)
    expect(p, 'a member searching: the access predicate is still there', sql_of(reqs['rows']),
           ROWS_SQL.format(window='24 HOUR', access=acc('team-a'), cond=SEARCH))
    _, out, _ = records_all(c, {'q': 'ci-bot'}, TEAM_A)
    expect(p, 'a member searching for a team-b user finds nothing', out['rows'], [])
    return p


def check_authored_widgets_validate(c):
    for d in c.docs:
        if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/'):
            tbi.RESOLVED.append((f'{d["kind"]} {d["metadata"]["name"]} as rendered', copy.deepcopy(d)))
    return []


def print_sql(c):
    """The decoded SQL of the PR body's four cases, as snowplow dials them."""
    for label, extras, caller in [('Default view (admin, 24h)', {}, ADMIN),
                                  ('Namespace filter (admin, ?auditNamespace=team-a)', {'auditNamespace': 'team-a'}, ADMIN),
                                  ('User filter (admin, ?auditUser=j.doe)', {'auditUser': 'j.doe'}, ADMIN),
                                  ('Non-admin whose namespaces are [team-a]', {}, TEAM_A)]:
        reqs, _, _ = records(c, extras, caller)
        print(f'### {label}')
        for name, raw in reqs:
            print(f'-- {name}\n{sql_of(raw)}\n')
    reqs, _ = facets(c, {}, TEAM_A)
    print('### Facets, non-admin [team-a]\n' + sql_of(reqs[0][1]) + '\n')


ROLE_ROWS = (
    [rec(1 * H, 'team-a', 'j.doe', 'POST', 'rolebindings', 'dev-access', 'success', 201, group='rbac.authorization.k8s.io'),
     rec(2 * H, 'team-b', 'ci-bot', 'PATCH', 'rolebindings', 'b-access', 'success', 200, group='rbac.authorization.k8s.io'),
     rec(3 * H, '', 'admin', 'POST', 'clusterroles', 'audit-reader', 'success', 201, group='rbac.authorization.k8s.io'),
     rec(4 * H, 'team-a', 'j.doe', 'POST', 'roles', 'a-role', 'success', 201, group='rbac.authorization.k8s.io'),
     rec(5 * H, 'team-a', 'j.doe', 'POST', 'rolebindings', 'refused', 'failure', 403, group='rbac.authorization.k8s.io'),
     rec(6 * H, 'team-a', 'j.doe', 'POST', 'rolebindings', 'preview', 'success', 201, group='rbac.authorization.k8s.io',
         action='call.dryRun'),
     rec(8 * 24 * H, 'team-a', 'j.doe', 'POST', 'rolebindings', 'last-week', 'success', 201, group='rbac.authorization.k8s.io')]
    + [rec(20 * H + i * 60000, 'team-a', 'j.doe', 'PATCH', 'clusterroles', f'cr-{i}', 'success', 200,
           group='rbac.authorization.k8s.io') for i in range(25)])


def recent_by_resource(c, extras, caller=ADMIN, broken=False):
    """(requests, output, stand-in) of audit-recent-by-resource over ROLE_ROWS."""
    ch = FakeClickHouse(rows=ROLE_ROWS)
    responses = dict(APISERVER)
    responses['recent'] = (lambda path: None) if broken else ch
    reqs, _, out = resolve(c.get('RESTAction', 'audit-recent-by-resource'), extras, responses, caller)
    return [r for r in reqs if r[0] == 'recent'], out, ch


def check_recent_user_labels(c):
    """audit-recent-by-resource keeps `user` (a route) and adds the label a person reads, beside it."""
    p = []
    want = [(PAM_USER, 'ana (privileged access)', USER_KEY, {'name': 'ana'}), ('ana', 'ana', '', {})]
    ra = c.get('RESTAction', 'audit-recent-by-resource')

    def rows():
        ch = FakeClickHouse(rows=[rec(0, 'team-a', PAM_USER, 'POST', 'rolebindings', 'b1', 'success', 201, group='rbac.authorization.k8s.io'),
                                  rec(60 * 1000, 'team-a', 'ana', 'POST', 'rolebindings', 'b2', 'success', 201, group='rbac.authorization.k8s.io')])
        responses = dict(APISERVER)
        responses['recent'] = ch
        out = resolve(ra, {'resources': 'rolebindings'}, responses, ADMIN)[2]
        return [(r['user'], r['userLabel'], r['userLabelKey'], r['userLabelParams']) for r in out['rows']]
    expect(p, 'user is the record\'s own; the label, key and params ride beside it', rows(), want)
    swaps = (('def auditUserPam: type == "string" and startswith("krateo:pam:user:");', 'def auditUserPam: false;'),
             ('def auditUserText: if auditUserPam then auditUserName + " (privileged access)" elif . == "krateo:platform" then "The platform" elif . == "krateo:unknown" then "Not known" else . end;', 'def auditUserText: auditUserName;'))
    text = ra['spec']['filter']
    for was, now in swaps:
        assert was in ra['spec']['filter'], 'the shared define is not in the rendered RESTAction'
        ra['spec']['filter'] = ra['spec']['filter'].replace(was, now)
    try:
        if rows() == want:
            p.append('control: the label removed, and the check still passes')
    finally:
        ra['spec']['filter'] = text
    return p


def check_recent_by_resource(c):
    p = []
    two = {'resources': 'rolebindings,clusterroles', 'limit': '3'}
    reqs, out, _ = recent_by_resource(c, two)
    sql = sql_of(reqs[0][1])
    expect(p, 'two plurals: one IN list', "AND LogAttributes['k8s.resource.resource'] IN ('rolebindings', 'clusterroles') AND NOT" in sql, True)
    expect(p, 'two plurals: the limit is the one asked', ' '.join(sql.rsplit(' ', 4)[-4:]), 'LIMIT 3 FORMAT JSON')
    expect(p, 'two plurals: only those resources, newest first, three rows',
           [(r['resource'], r['name']) for r in out['rows']], [('rolebindings', 'dev-access'), ('rolebindings', 'b-access'), ('clusterroles', 'audit-reader')])
    expect(p, 'two plurals: total counts every match in the week, not the limit (2 rolebindings + 26 clusterroles; failed, preview and old left out)', out['total'], 28)
    expect(p, 'two plurals: states', (out['scope'], out['failed'], out['invalid'], out['resources'], out['limit'], out['auditHref']),
           ('all', False, False, ['rolebindings', 'clusterroles'], 3, '/audit?range=7d'))
    expect(p, 'a row has the Dashboard shape', sorted(out['rows'][0]), sorted(
        ['tsMs', 'scope', 'user', 'action', 'method', 'resource', 'kind', 'group', 'name', 'namespace', 'outcome', 'code', 'server', 'matched', 'verb', 'target', 'at',
         'userLabel', 'userLabelKey', 'userLabelParams']))
    expect(p, 'a row reads as on /audit', (out['rows'][0]['verb'], out['rows'][0]['target']), ('Create', 'rolebindings · rbac.authorization.k8s.io'))
    # A member sees their namespace's rows only: the access predicate is the page's.
    reqs, out, _ = recent_by_resource(c, {'resources': 'rolebindings,clusterroles', 'limit': '20'}, TEAM_A)
    expect(p, 'a team-a member: rows of team-a only', {r['namespace'] for r in out['rows']}, {'team-a'})
    expect(p, 'a team-a member: scope', out['scope'], 'namespaces')
    expect(p, 'a team-a member: the access predicate is in the SQL', "IN ('team-a')" in sql_of(reqs[0][1]), True)
    # The injection attempts: no request, said as invalid, never failed.
    for bad in ["rolebindings' OR '1'='1", "roles') OR (1=1", 'rolebindings,', ',roles', 'role bindings', 'Roles', 'roles;DROP TABLE krateo_audit',
                'roles%27', 'a' * 64, 'roles,roles', ','.join(f'r{i}' for i in range(11)), '', "roles\\", 'roles\n', '../x', 'roles/status']:
        reqs, out, ch = recent_by_resource(c, {'resources': bad})
        expect(p, f'resources={bad!r}: no request', (reqs, ch.queries), ([], []))
        expect(p, f'resources={bad!r}: invalid, not failed, nothing shown', (out['invalid'], out['failed'], out['rows'], out['resources'], out['total']), (True, False, [], [], 0))
    reqs, out, _ = recent_by_resource(c, {})
    expect(p, 'no resources: refused', (reqs, out['invalid']), ([], True))
    reqs, out, _ = recent_by_resource(c, {'resources': ['roles']})
    expect(p, 'a list for resources: refused', (reqs, out['invalid']), ([], True))
    # The limit: clamped to 1..20, 5 when absent or not an integer.
    for given, want in [({}, 5), ({'limit': '0'}, 1), ({'limit': '-4'}, 1), ({'limit': '1'}, 1), ({'limit': '7'}, 7), ({'limit': '20'}, 20),
                        ({'limit': '21'}, 20), ({'limit': '1000'}, 20), ({'limit': '999999999'}, 5), ({'limit': 'abc'}, 5), ({'limit': '1.5'}, 5),
                        ({'limit': "5; DROP TABLE x"}, 5), ({'limit': ''}, 5), ({'limit': 12}, 12)]:
        reqs, out, _ = recent_by_resource(c, dict(given, resources='clusterroles'))
        expect(p, f'limit={given.get("limit")!r}', (' '.join(sql_of(reqs[0][1]).rsplit(' ', 4)[-4:]), len(out['rows']), out['limit']), (f'LIMIT {want} FORMAT JSON', want, want))
    # Not shared: no namespace's audit trail is granted, so no call and the scope says so.
    for who in (NOBODY, COMPOSITIONS_ONLY):
        reqs, out, ch = recent_by_resource(c, two, who)
        expect(p, f'{who.name}: no request', (reqs, ch.queries), ([], []))
        expect(p, f'{who.name}: not shared, not failed, not invalid', (out['scope'], out['failed'], out['invalid'], out['rows'], out['total']), ('none', False, False, [], 0))
    # Failed: the call was made and nothing came back.
    reqs, out, _ = recent_by_resource(c, two, ADMIN, broken=True)
    expect(p, 'a failed read: made, failed, not an empty week', (len(reqs), out['failed'], out['invalid'], out['rows']), (1, True, False, []))
    responses = dict(APISERVER)
    responses['namespaces'] = lambda path: None
    reqs, _, out = resolve(c.get('RESTAction', 'audit-recent-by-resource'), two, responses, TEAM_A)
    # The read is still closed (no call), but a stage that FAILED is no answer, not a no: scope "unread" and failed, never "none" (not shared with the caller).
    # The control, an answered no, is "none" and not failed: the cases above.
    expect(p, 'the namespaces stage failing closes the read, and says it could not check', ([r for r in reqs if r[0] == 'recent'], out['scope'], out['failed']), ([], 'unread', True))
    return p


def main():
    args = sys.argv[1:]
    crds_dir, source = None, ''
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
        source = crds_dir
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('audit-page')
        source = f'frontend-crds {version} (the floor audit-page declares)'
    c = render()
    if '--print-sql' in args:
        print_sql(c)
        return 0
    checks = [
        ('NEGATIVE TEST: a team-a member sees no team-b or krateo-system row; the admin sees all; '
         'no namespace sees nothing', lambda: check_negative_test(c)),
        ('each namespace has its own start of records (none without one, none for every-namespace readers)',
         lambda: check_namespace_since(c)),
        ('the namespace predicate is the caller\'s own, and every access stage fails closed',
         lambda: check_access_predicate_is_the_callers_own(c)),
        ('the scope is the explicit audit grant: compositions or other reads count for nothing',
         lambda: check_scope_is_the_explicit_audit_grant(c)),
        ('the portal chart grants devs list auditrecords in demo-system, and nothing broader',
         lambda: check_portal_grants_devs_the_demo_audit_trail(c)),
        ('only the two audit scopes, no previews, bounded windows', lambda: check_population_and_previews(c)),
        ('identity-lifecycle: offboarding rows for cluster-wide readers only, not unread, readable',
         lambda: check_identity_lifecycle_scope(c)),
        ('authn: sign-ins and step-ups read as words, a refusal is a sentence, tenants see none',
         lambda: check_authn_scope(c)),
        ('authn: one real record per action is complete where authn says so, a gap still counts, the SQL and the table agree',
         lambda: check_authn_real_records(c)),
        ('the page reads a fixed list of row fields (table and opened detail): a rows answer cut to that list gives the same page', lambda: check_rows_fields(c)),
        ('access-review: revocations, a cluster-scoped one has no namespace by design, readable',
         lambda: check_access_review_scope(c)),
        ('authn grant.exchange and the PAM hop are in the population; every new denial reason has its key', lambda: check_pam_scopes(c)),
        ('a member sees a privileged request of their namespace with who, what, when and result only: no grant, no reason, no approver (three negatives, a positive and an administrator control)', lambda: check_members_see_privileged_requests_without_the_grant(c)),
        ('six tiles stand three and three, five in one row; the people of a change name their action by key and drop a time that repeats the record\'s', lambda: check_stats_grid_and_people_table(c)),
        ('an administrator adds or removes another person, each succeeding: one line each and the same details', lambda: check_administrator_adds_and_removes_a_person(c)),
        ('group service, privileged-access proxy and grant.exchange: nobody outside the caller\'s namespaces reads any, an administrator reads all', lambda: check_three_kinds_visibility(c)),
        ('every scope of the audit library is read here or excluded with a reason', lambda: check_scopes_follow_the_library(c)),
        ('every denial reason of the writers this page reads has a sentence', lambda: check_reasons_follow_the_library(c)),
        ('rest-dynamic-controller: both scope spellings are read, and exempt from the user.name rule',
         lambda: check_rest_dynamic_controller_both_spellings(c)),
        ('columns map to the record as approved', lambda: check_columns_map_to_the_record(c)),
        ('a trace links only when it is kept and openable', lambda: check_trace_link_only_when_kept(c)),
        ('the table\'s action, resource and outcome words are keyed', lambda: check_cell_words_are_keyed(c)),
        ('the row-count check passes when it should and speaks when it does not', lambda: check_row_count_check(c)),
        ('each request is encoded exactly once, as snowplow dials it', lambda: check_requests_are_encoded_exactly_once(c)),
        ('a quote or SQL fragment in any input makes no request', lambda: check_injection_is_refused(c)),
        ('how old the records are: the oldest query, said only where something was read', lambda: check_read_at(c)),
        ('no portal change recorded in the period: said once, and only when the count answered', lambda: check_no_portal_changes(c)),
        ('filter chips, counts and the header', lambda: check_filter_chips(c)),
        ('Clear all while a filter is set; a caller with no namespace sees only the sentence; Copy and Close side by side', lambda: check_clear_all_and_no_access(c)),
        ('a record with no user reads "—", and its chip filters to exactly those', lambda: check_records_with_no_user(c)),
        ('64-bit integers read the same quoted or not', lambda: check_64bit_integers_quoted_or_not(c)),
        ('the record drawer, export and trace status', lambda: check_record_drawer(c)),
        ('the object of a record: object_ref first, the deprecated attributes else, with or without a server', lambda: check_object_ref_shapes(c)),
        ('per-resource filters: auditKind and auditName', lambda: check_kind_and_name_filters(c)),
        ('keyed note, share tiles and All chips', lambda: check_keyed_text(c)),
        ('every note, detail, empty and more line is a catalog key with params, English round-trips', lambda: check_notes_are_keyed(c)),
        ('Ask Agentiko: the window, the filters kept, and every failure said', lambda: check_agentiko_ask(c)),
        ('chart conventions: namespace, RBAC, endpoint, keyExtras, nav, values', lambda: check_chart_conventions(c)),
        ('A4 layout: header, toolbar (filters 18, search 6), figures, records 16 beside charts 8', lambda: check_dashboard_layout(c)),
        ('A4 figures: Records, Success, Failure, Denied, Untraced; Failure and Denied in the outcome tag colour, highlighted, above 0 only', lambda: check_figures(c)),
        ('A4 figures: a state tile opens the outcome chip\'s route; totals and unread tiles do not', lambda: check_figure_routes(c)),
        ('A4 cards: one per record, the outcome colour, the trace link, 48 and the Full list', lambda: check_cards(c)),
        ('two users who share a name never share a label: the proxy\'s reads "(privileged access)" in all five places, routes stay on the full value',
         lambda: check_user_identities(c)),
        ('Summary cards open the record drawer with the table row\'s extras', lambda: check_view_record_on_cards(c)),
        ('A4 activity: buckets per range, consecutive, ending now, summing to the figures', lambda: check_trend(c)),
        ('which namespaces may be read failed: the audit trail could not be read, not "no namespace has been shared with you"; both stages answering and naming nothing still says the latter',
         lambda: check_access_read_failed(c)),
        ('a read that failed is never none, 0 or no namespace: the pill, the drawer; the double sign-in line only with the button on', lambda: check_failed_reads_are_not_none(c)),
        ('a cluster-scoped record (the library\'s mark) is complete without a namespace; the same without the mark, and a namespaced object with none, are not; older records keep the old rule',
         lambda: check_cluster_scoped_key(c)),
        ('the Action is the audit library\'s verb first (all twelve words, both languages by key), then the HTTP method as before, then a dash',
         lambda: check_action_comes_from_the_verb(c)),
        ('the button All sign-in records: off by default; on, both records are in the list, the figures and the facets; any other value is off; the chip flips only this filter',
         lambda: check_all_signins_button(c)),
        ('identity-provider events: a sign-in the platform already shows is left out, only when everything matches; nothing else is; a refused one has no person',
         lambda: check_identity_provider_events(c)),
        ('identity-provider example records: written twice once, no session no hiding, the failure stays, the same session again after four minutes stays',
         lambda: check_identity_provider_samples(c)),
        ('a period that holds too many records says so with a shorter one on offer; the figures follow their own source; another failure keeps its sentence',
         lambda: check_period_too_many(c)),
        ('an answer the page cannot read is "could not be read", never an empty list; the figures follow their own read',
         lambda: check_unreadable_answers(c)),
        ('identity-provider example records, all 28: a word of its own for each, who is named, a refusal in a sentence',
         lambda: check_identity_provider_all_samples(c)),
        ('identity-provider cards: the application where other cards name the resource; none, no line',
         lambda: check_identity_provider_cards(c)),
        ('identity-provider drawer: application, method, changed fields, outside provider and account as plain text; a refusal in a sentence',
         lambda: check_identity_provider_drawer(c)),
        ('identity-provider records, table row to drawer: the Action word, no empty object lines; the table folds under the first column on a phone',
         lambda: check_identity_table_to_drawer(c)),
        ('refusals of the groups service and an unknown one in words (portal#1058)', lambda: check_group_refusal_words(c)),
        ('the group service\'s own example records (audit v0.25.0), under the scope they carry', lambda: check_group_records_as_the_service_writes_them(c)),
        ('a change to rights in the drawer: role, recipients and groups before and after, permissions, approval, decision; not recorded is said', lambda: check_rights_in_the_drawer(c)),
        ('records of one instant and one name: the opened record is the row\'s own, and two that cannot be told apart are said', lambda: check_the_opened_record_is_the_row_s_own(c)),
        ('a person\'s access ended and restored, and a refused read of people (audit v0.37.0\'s own examples): words, one row, who, why, and what is not a gap',
         lambda: check_user_access_records(c)),
        ('a controller\'s change: one row, its own result by id and action, the newest of several results, its own times', lambda: check_controller_changes(c)),
        ('two runs of a request must agree on the answer, not on how much the server read for it', lambda: check_what_two_runs_must_agree_on(c)),
        ('the bars count a record once: two deliveries on both sides of a full hour are one, in the bar of the first', lambda: check_bars_count_a_record_once(c)),
        ('paired records (portal#1058): one change is one row; intent, result, unknown, a deletion with people', lambda: check_paired_records(c)),
        ('A4 side charts: outcomes, top users, top namespaces, following the chips', lambda: check_side_charts(c)),
        ('emergency access records: readers of every namespace only; the person, the platform and "not known" keyed; other sources keep "person · object"',
         lambda: check_emergency_access_records(c)),
        *([('the page\'s own requests on the server\'s own clock hold what they hold on the clock of these tests', lambda: check_the_servers_own_clock(c)),
           ('every way to narrow the page is answered by a real server, with the platform\'s table and the page\'s login', lambda: check_narrowed_on_a_real_server(c)),
           ('every filter and every pair of filters is answered by a real server, and a pair holds what both hold', lambda: check_every_pair_of_filters_on_a_real_server(c))]
          if os.environ.get('AUDIT_TEST_CLICKHOUSE') and os.environ.get('AUDIT_TEST_ALL_REAL') else []),
        ('A4 search: the whole page follows ?q=, every route keeps it, nothing matching is said', lambda: check_search(c)),
        ('A4 search is a bound parameter: injections find nothing and break nothing', lambda: check_search_injection(c)),
        ('unknown sources: one line for an administrator, the excluded and the read scopes never named, a failed read said, nobody else asks', lambda: check_unknown_sources(c)),
        ('audit-recent-by-resource: `user` unchanged, the label beside it, a control that removes it', lambda: check_recent_user_labels(c)),
        ('audit-recent-by-resource: a plural filter, strict input, the limit clamped, the not-shared and failed states', lambda: check_recent_by_resource(c)),
    ]
    if crds_dir:
        checks.append(('(authored widgets queued for validation)', lambda: check_authored_widgets_validate(c)))
    only = os.environ.get('AUDIT_ONLY')
    if only:
        checks = [ck for ck in checks if only in ck[0]]
    failed = 0
    for label, run in checks:
        try:
            problems = run()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError,
                sqlite3.Error, PermissionError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {label}')
        for prob in dict.fromkeys(problems):
            print(f'        {prob}')
        failed += bool(problems)
    total = len(checks)
    if RECORD:
        for prob in dict.fromkeys(REAL_MISMATCH):
            print(f'        {prob}')
        failed += bool(REAL_MISMATCH)
        json.dump({'answers': dict(sorted(RECORDED.items()))}, open(ANSWERS_FILE, 'w'), separators=(',', ':'), sort_keys=True)
        print(f'recorded the answers to {len(RECORDED)} requests of the real server in {ANSWERS_FILE}')
    elif os.environ.get('AUDIT_TEST_CLICKHOUSE') and os.environ.get('AUDIT_TEST_ALL_REAL'):
        # the recorded answers are what the plain run stands on: they must still be what the real server says, and each must still be asked for
        total += 1
        _load_recorded()
        problems = list(dict.fromkeys(REAL_MISMATCH))
        if not only:
            problems += [f'a recorded answer nobody asks for any more ({k[:12]}): re-record with --clickhouse --record' for k in sorted(set(RECORDED) - REAL_SEEN)]
        print(f'[{"FAIL" if problems else "PASS"}] the recorded answers of the real server (scripts/fixtures/audit-clickhouse-answers.json) are what the real server answers now')
        for prob in problems[:20]:
            print(f'        {prob}')
        failed += bool(problems)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} widgets (rendered and resolved) validate against {source}')
        for prob in dict.fromkeys(problems):
            print(f'        {prob}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}; paths rendered by snowplow '
          f'{spath.renderer().source}'
          f'{"" if crds_dir else "; widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
