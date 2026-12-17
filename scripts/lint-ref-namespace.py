#!/usr/bin/env python3
"""
lint-ref-namespace — in a page chart, a resourcesRefs item pointing at a WIDGET is a location; one
pointing at anything else is DATA, and the two must not share a namespace value.

THE RULE, and why it needs a machine. When the portal's pages were split into per-namespace charts
(#261) every `namespace:` key had to be classified: does it say where this object LIVES, or where
the data it touches lives? The first becomes `.Values.namespace` (the page namespace, which is the
RBAC boundary); the second stays `.Release.Namespace`, because a page chart's RELEASE lives in the
portal's namespace while only its objects move — the chart already knows where the shell is.

I got that distinction right for RESTAction paths —
and wrong for resourcesRefs. A ref pointing at a sibling widget is a location. A ref pointing at
`compositiondefinitions`, `secrets`, `proposals`, `deployments`, `kubernetestargets` is a WRITE OR
READ TARGET, and repointing it at the page namespace sends the write to the wrong place.

WHAT IT COST. marketplace-page 1.8.78 shipped and rolled to the demo cluster with:

    {{/* POST target — create a CompositionDefinition in the release namespace. */}}
    - id: create-compdef
      namespace: {{ $.Values.namespace }}        # krateo-marketplace. The comment says otherwise.
      resource: compositiondefinitions
      verb: POST

The Marketplace Install flow would have created a CompositionDefinition in krateo-marketplace
instead of krateo-system. It never fired — zero compositiondefinitions in that namespace — so
nothing was damaged, but it was live.

Eleven such refs existed across the eight page charts. **One** was caught by a test
(test-platform-review noticed a Reject PATCH targeting the wrong namespace). The other ten were
silent, including both shipped ones, because test-builder-install asserts that the flow WORKS and
not WHERE IT WRITES — a suite that exercises a POST without asserting its namespace cannot see this
class at all. Hence a lint rather than another fixture.

HOW. Each page chart is rendered with sentinel namespaces (`namespace=NSPAGE`,
`--namespace` as the shell) so the two are distinguishable in the output whatever the defaults
are. Then every resourcesRefs item is classified by its `resource`:

    resource is a widget plural      -> expect NSPAGE (or the shell, for one the portal keeps)
    resource is anything else        -> expect the shell namespace; NSPAGE is a finding

A RESTAction's `endpointRef` is governed by the same question and gets the same answer. It names a
SECRET holding a backend's URL and credentials -- clickhouse-endpoint, sse-proxy-internal-endpoint,
blueprint-render-endpoint -- and those are infrastructure the shell and the installer create in the
RELEASE namespace. A page chart never ships one. So an endpointRef is always DATA and may never
name the page namespace.

That check was missing because this lint walked only widget docs, and an endpointRef lives on a
RESTAction (`templates.krateo.io/v1`). The loop skipped those documents outright, so the field was
never visited -- the same shape of blind spot as the resourcesRefs one above, one API group over.
It cost 37 endpointRefs across five charts, live on the demo cluster at 1.8.83 and measured in a 6h
snowplow window: 364 failures for clickhouse-endpoint @ krateo-observability (the whole
Observability page), 28 for blueprint-render-endpoint, 27 for clickhouse-endpoint @ krateo-agents,
and 51 for sse-proxy-internal-endpoint, which is the live event feed on both Compositions and
Dashboard.

Widget plurals come from the released frontend-crds chart, so the lint tracks the real widget set
rather than a hand-kept list. Charts declaring no `namespace` (portal,
portal-agents) are skipped: they have one namespace and the distinction does not arise.

Usage: lint-ref-namespace.py. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NSPAGE, NSSHELL = 'zz-sentinel-page', 'zz-sentinel-shell'
WIDGET_GROUP = 'widgets.templates.krateo.io'

# A ref whose namespace is deliberately neither sentinel: an object another chart owns. Keyed by
# (chart, ref id) -> the value expected and why.
# A WIDGET ref that legitimately resolves to the SHELL: an object the page points at but does
# NOT own, because the portal keeps it (the tenant-facing Dashboard uses it too). Keyed by
# (chart, ref id) -> why. Anything not listed here follows the plain rule.
CROSS_CHART = {
    # A widget ref that legitimately resolves to the SHELL: an object a page points at but does not
    # own, because TWO pages use it and neither chart can own it. The shell is readable by anything
    # holding the chrome grant, which is the floor beneath every page grant, so this resolves for
    # any group that can see the page at all.
    ('compositions-page', 'new-composition'): 'the New-composition Button, shared with the Dashboard',
    ('dashboard-page', 'new-composition'): 'the New-composition Button, shared with Compositions',
    # The tenant Theme (app-theme) is the shell's: the app-shell mounts it as an effect, and the portal
    # chart no longer ships it, so Settings > Platform is its writer. The settings form PATCHes it and
    # Reset PUTs it, in the release namespace, where the shell reads it from.
    ('settings-page', 'theme-update'): 'the tenant Theme, which the shell reads and Settings writes',
    ('settings-page', 'theme-replace'): 'the tenant Theme, which the shell reads and Settings writes',
    # The first save creates it, in the same namespace (a create ref needs it: `allowed` is a create check there).
    ('settings-page', 'theme-create'): 'the tenant Theme, which the shell reads and Settings creates',
    # REMOVED, and the reason is worth keeping: ('observability-page', 'stat-healthy') and
    # ('observability-page', 'stat-failed') were exempted here as "a Dashboard Statistic that stays
    # with the portal" -- which was never true. That Statistic moved to dashboard-page/
    # krateo-dashboard with the Dashboard, so the exemption REQUIRED the refs to name the release
    # namespace and thereby ENFORCED two permanently dangling refs: obs-stat-card-healthy and
    # obs-stat-card-failed were broken live on the demo cluster for the whole 1.8.78-1.8.81 window. An exemption
    # written from belief rather than measurement does not merely fail to catch a bug, it protects
    # it from the rule that would have caught it. The page owns its own obs-stat-healthy /
    # obs-stat-failed now, exactly as it always owned obs-stat-pending and obs-stat-total.
}


def widget_plurals():
    out = set()
    for d in ('/tmp/crdslatest/frontend-crds', os.environ.get('FRONTEND_CRDS_DIR') or ''):
        if not d or not os.path.isdir(d):
            continue
        for p in glob.glob(os.path.join(d, 'templates', '*.crd.yaml')):
            doc = yaml.safe_load(open(p, encoding='utf-8'))
            if doc and (doc.get('spec') or {}).get('group') == WIDGET_GROUP:
                out.add(doc['spec']['names']['plural'])
        if out:
            return out
    # no local copy: pull the released chart
    tmp = tempfile.mkdtemp()
    r = subprocess.run(['helm', 'pull', 'oci://ghcr.io/krateo-platformops/charts/frontend-crds',
                        '--untar', '-d', tmp], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f'could not obtain frontend-crds to learn the widget plurals:\n{r.stderr[-500:]}')
    for p in glob.glob(os.path.join(tmp, 'frontend-crds', 'templates', '*.crd.yaml')):
        doc = yaml.safe_load(open(p, encoding='utf-8'))
        if doc and (doc.get('spec') or {}).get('group') == WIDGET_GROUP:
            out.add(doc['spec']['names']['plural'])
    return out


def page_charts():
    """The split page charts: those declaring `namespace` (their RBAC boundary) and
    `readerGroups` (who may read it). The portal and portal-agents declare neither."""
    out = []
    for cy in sorted(glob.glob(os.path.join(REPO, 'helm', '*', 'Chart.yaml'))):
        d = os.path.dirname(cy)
        vf = os.path.join(d, 'values.yaml')
        if not os.path.exists(vf):
            continue
        v = yaml.safe_load(open(vf, encoding='utf-8')) or {}
        if 'namespace' in v and 'readerGroups' in v:
            out.append(d)
    return out


def render(chart_dir):
    tmp = tempfile.mkdtemp()
    dst = os.path.join(tmp, 'c')
    shutil.copytree(chart_dir, dst)
    meta = os.path.join(dst, 'Chart.yaml')
    t = open(meta, encoding='utf-8').read()
    open(meta, 'w', encoding='utf-8').write(
        t.replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0'))
    # The SHELL namespace is the RELEASE namespace: a page chart's release stays where the
    # composition is created (the portal's namespace) while its own objects render into
    # .Values.namespace. The two are therefore distinguishable by setting --namespace and
    # `namespace` to different sentinels; no third value is needed and none exists.
    cmd = ['helm', 'template', 'x', dst, '--namespace', NSSHELL,
           '--set', f'namespace={NSPAGE}',
           '--set', 'observability.snowplowSli=true']
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f'helm template {chart_dir} failed:\n{r.stderr[-800:]}')
    return [d for d in yaml.safe_load_all(r.stdout) if d]


def find_endpoint_refs(node):
    """Every endpointRef mapping anywhere in a RESTAction spec (one per api step)."""
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == 'endpointRef' and isinstance(v, dict):
                out.append(v)
            else:
                out.extend(find_endpoint_refs(v))
    elif isinstance(node, list):
        for i in node:
            out.extend(find_endpoint_refs(i))
    return out


def main():
    plurals = widget_plurals()
    if not plurals:
        print('  lint-ref-namespace: learned NO widget plurals — refusing to report a pass')
        return 1
    findings, checked = [], 0
    charts = page_charts()
    if not charts:
        print('  lint-ref-namespace: found no page chart (one declaring namespace AND '
              'the release namespace) — refusing to report a pass on an empty set')
        return 1
    for cd in charts:
        chart = os.path.basename(cd)
        docs = render(cd)
        # A RESTAction this chart SHIPS lives in the page namespace, and a ref to it there resolves: the
        # rule below is about refs that name where DATA is, and an object that is rendered right where
        # the ref says is not that. (Settings > Platform's "Try again" re-reads its own RESTAction.)
        shipped_restactions = {((d.get('metadata') or {}).get('name'), (d.get('metadata') or {}).get('namespace'))
                               for d in docs if d.get('kind') == 'RESTAction'}
        for doc in docs:
            # endpointRef lives on RESTActions, a different API group, so it has to be read
            # before the widget-only filter below -- which is exactly why it went unchecked.
            if doc.get('kind') == 'RESTAction':
                ra = f"RESTAction/{(doc.get('metadata') or {}).get('name')}"
                for ep in find_endpoint_refs(doc.get('spec') or {}):
                    ns = ep.get('namespace')
                    if ns is None:
                        continue
                    checked += 1
                    if ns == NSPAGE:
                        findings.append(
                            f'{chart}: {ra} endpointRef {ep.get("name")} names the PAGE '
                            f'namespace. An endpointRef names a Secret, and endpoint Secrets are '
                            f'created by the shell and the installer in the release namespace -- '
                            f'no page chart ships one. Use .Release.Namespace (or a dedicated '
                            f'value, as clusters-page does for spoke readback).')
            if not str(doc.get('apiVersion', '')).startswith(WIDGET_GROUP + '/'):
                continue
            owner = f"{doc.get('kind')}/{(doc.get('metadata') or {}).get('name')}"
            for item in (((doc.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []):
                res, ns, rid = item.get('resource'), item.get('namespace'), item.get('id')
                if not res or ns is None:
                    continue
                checked += 1
                is_widget = res in plurals
                if (chart, rid) in CROSS_CHART:
                    if ns != NSSHELL:
                        findings.append(f'{chart}: {owner} ref {rid} ({res}) is declared a '
                                        f'portal-owned ref ({CROSS_CHART[(chart, rid)]}) so it must '
                                        f'resolve to the release namespace, not {ns}')
                    continue
                if is_widget and ns == NSSHELL:
                    findings.append(f'{chart}: {owner} ref {rid} points at the WIDGET {res} but in '
                                    f'the release namespace. A widget this chart SHIPS lives in '
                                    f'.Values.namespace; only one the portal KEEPS (see '
                                    f'CROSS_CHART) resolves to the shell.')
                if res == 'restactions' and (item.get('name'), ns) in shipped_restactions:
                    continue
                if not is_widget and ns == NSPAGE:
                    findings.append(f'{chart}: {owner} ref {rid} points at {res} (verb '
                                    f'{item.get("verb", "GET")}), which is NOT a widget — so this '
                                    f'names where the DATA is, not where the page lives. Use '
                                    f'.Release.Namespace — the portal namespace, which is the shell. Pointing it at the page namespace '
                                    f'sends the read or write to a namespace that holds no such '
                                    f'object (portal#319 shipped exactly this for the Marketplace '
                                    f'Install POST).')
    for f in findings:
        print(f'  {f}')
    print(f'\nlint-ref-namespace: {len(charts)} page chart(s), {checked} resourcesRefs item(s) '
          f'+ endpointRef(s), '
          f'{len(plurals)} widget plural(s), {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
