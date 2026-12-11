"""Shared helpers for the admin-write derivation: render a helm/ chart and parse a RESTAction path.

Used by scripts/_admin_writes.py / derive-admin-writes.py / test-admins-write.py and by tests that render the
portal chart. The READ side no longer derives anything: `admins` reads everything (rbac.admins-read.yaml,
enforced by scripts/test-admins-read.py), so there is no read set to compute.

Builder-publish is excluded from charts(): a blueprint chart rendered with a composition's own values.
"""
import glob
import os
import re
import shutil
import subprocess
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
# Flag states under which every stage is rendered (the same ones lint-caller-cluster-reads uses).
EXTRA_VALUES = {'portal': ['observability.snowplowSli=true', 'enableIncidentResponse=true'],
                'observability-page': ['observability.reconcileTracing=true'],
                # The Agent clients tab (and its decision table) exists only with the flag on: render it.
                'access-requests-page': ['agentClients.enabled=true']}
EXCLUDED_CHARTS = ('builder-publish',)


def charts():
    return sorted(os.path.basename(os.path.dirname(p))
                  for p in glob.glob(os.path.join(REPO, 'helm', '*', 'Chart.yaml'))
                  if os.path.basename(os.path.dirname(p)) not in EXCLUDED_CHARTS)


def render(chart, repo=REPO, extra=()):
    d = tempfile.mkdtemp()
    try:
        dst = os.path.join(d, 'c')
        shutil.copytree(os.path.join(repo, 'helm', chart), dst)
        cy = os.path.join(dst, 'Chart.yaml')
        txt = open(cy).read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0')
        open(cy, 'w').write(txt)
        cmd = ['helm', 'template', 'x', dst, '--namespace', NS]
        for v in list(EXTRA_VALUES.get(chart, [])) + list(extra):
            cmd += ['--set', v]
        out = subprocess.run(cmd, capture_output=True, text=True)
        if out.returncode:
            raise SystemExit(f'helm template {chart} failed:\n{out.stderr[-2000:]}')
        return [x for x in yaml.safe_load_all(out.stdout) if x]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _terms(expr):
    """Split a jq expression on its top-level `+` (outside quotes and brackets)."""
    out, cur, depth, q, i = [], '', 0, False, 0
    while i < len(expr):
        c = expr[i]
        if q:
            cur += c
            if c == '\\':
                cur += expr[i + 1]
                i += 1
            elif c == '"':
                q = False
        elif c == '"':
            q = True
            cur += c
        elif c in '([{':
            depth += 1
            cur += c
        elif c in ')]}':
            depth -= 1
            cur += c
        elif c == '+' and depth == 0:
            out.append(cur.strip())
            cur = ''
        else:
            cur += c
        i += 1
    out.append(cur.strip())
    return out


def skeleton(path):
    """A stage path as a string with every non-literal piece replaced by `{}`."""
    path = (path or '').strip()
    if path.startswith('${'):
        expr = path[2:].rstrip()
        expr = expr[:-1] if expr.endswith('}') else expr
        parts = []
        for t in _terms(expr):
            m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', t)
            parts.append(re.sub(r'\\\([^)]*\)', '{}', m.group(1)) if m else '{}')
        path = ''.join(parts)
        if path.startswith('{}') or path.replace('{}', '') == '':
            return '/{}'              # the whole path is computed (generic discovery)
    return path.split('?')[0]


def parse(path):
    """-> (group, resource, namespace, name) with None for the unknown / absent parts, or None if the path is
    not a resource read (discovery, `/apis`, `/apis/g/v`)."""
    s = skeleton(path)
    parts = [p for p in s.split('/') if p != '']
    if not parts:
        return None
    if parts[0] == 'api':
        group, rest = '', parts[2:]
        if len(parts) < 2:
            return None
    elif parts[0] == 'apis':
        if len(parts) < 3:
            return None
        group, rest = parts[1], parts[3:]
    else:
        return ('?', '?', '?', '?')
    ns = None
    if rest and rest[0] == 'namespaces' and len(rest) >= 3:
        ns, rest = rest[1], rest[2:]
    if not rest:
        return None
    res = rest[0]
    name = rest[1] if len(rest) > 1 else None
    if rest[0] == 'namespaces' and ns is None:     # /api/v1/namespaces[/<name>]
        res, name = 'namespaces', (rest[1] if len(rest) > 1 else None)
    if len(rest) > 2:
        res = res + '/' + rest[2]                  # subresource
    return (group, res, ns, name)
