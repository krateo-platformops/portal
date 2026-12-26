#!/usr/bin/env python3
"""
lint-compdef-list-review — a RESTAction that lists CompositionDefinitions (blueprints) through a
userAccessFilter stage must say what an EMPTY answer means, or say why it does not matter.

WHAT THIS GUARDS. A userAccessFilter stage is dialled by snowplow's own service account and then narrowed to
what the caller may `list`. A person who may list none of them therefore gets 200 and an EMPTY list with no
error: the same answer as a platform with nothing installed. A page that turns "empty" into a sentence
("There is no blueprint ... yet", "0 blueprints", "No blueprint targets this cluster") tells that person
something that was never read. The way out used in this repo is the caller's own access review, a stage of
kind `access` with verb `list` on compositiondefinitions (blueprints-page's blueprints-list-state,
clusters-page's cluster-detail and clusters-list, compositions-page's createable-blueprints): a clear NO with an
empty list is "refused", never "none".

WHAT IT CHECKS. For every chart rendered with its defaults, each RESTAction that has a stage whose
userAccessFilter names resource `compositiondefinitions` must ALSO have an `access` stage with verb `list` on
`compositiondefinitions`, or be named in ALLOWED below with a reason, in one of three states:
  reviewed  - someone read how the page uses the list and no sentence or count is built from its emptiness;
  decided   - an owner decided the gap stays (and why);
  unreviewed - listed by a scan, not read yet. Counted and printed, never silently passed;
  open      - read and a real gap, repair pending: the reason says what and how. Counted and printed.
An ALLOWED entry whose RESTAction no longer has the stage, or now has the review, is a finding too (remove it).

WHAT IT CANNOT SEE. It reads stage declarations, not what a filter does with an empty list; "reviewed" is a
person's claim, which is why the reason is mandatory. It does not cover compositions listed per kind
(resourcesFrom): a review there is one question per kind and namespace.

Usage: lint-compdef-list-review.py. Exit code = findings.
"""
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
RES = 'compositiondefinitions'

MAPS_KIND = ('maps a composition kind to its definition (plural, version, schema); no sentence or count is built from the list '
             'being empty')
MARKET = ('Marketplace is the administrators\' page; "not installed" for a person who may list none is a state, not a sentence '
          '(decided: note only)')
ALLOWED = {
    ('compositions-page', 'composition-share'): ('reviewed', 'the share form unions the definitions with the kinds found by discovery (share.api), so a person who may list none still finds the kind (read, 25 Dec)'),
    ('dashboard-page', 'dashboard-guide'): ('open', 'KNOWN GAP (tested 25 Dec): the plural of the first composition comes only from `crds` (_first-targets.tpl, `$served`), so for a person who may list no definition the patch/delete reviews get no target and first.may stays null: "Change its values" is NOT left out for a read-only share. Repair: take the plural from the discovered kinds (with their kind) as share.api does'),
    ('dashboard-page', 'dashboard-layout'): ('reviewed', 'its composition rows are portal.compositionRows (the stage listing what the caller may list, plus the shared kinds found by discovery and read by name), so a person who may list no definition still gets their compositions; the `crds` stage only narrows the first of the two reads (read, 25 Dec)'),
    ('dashboard-page', 'dashboard-pin-options'): ('reviewed', 'its composition rows are portal.compositionRows (the stage listing what the caller may list, plus the shared kinds found by discovery and read by name), so a person who may list no definition still gets their compositions; the `crds` stage only narrows the first of the two reads (read, 25 Dec)'),
    ('dashboard-page', 'dashboard-pinned'): ('reviewed', 'its composition rows are portal.compositionRows (the stage listing what the caller may list, plus the shared kinds found by discovery and read by name), so a person who may list no definition still gets their compositions; the `crds` stage only narrows the first of the two reads (read, 25 Dec)'),
    ('dashboard-page', 'dashboard-returning'): ('reviewed', 'its composition rows are portal.compositionRows (the stage listing what the caller may list, plus the shared kinds found by discovery and read by name), so a person who may list no definition still gets their compositions; the `crds` stage only narrows the first of the two reads (read, 25 Dec)'),
    ('dashboard-page', 'dashboard-since'): ('reviewed', 'its composition rows are portal.compositionRows (the stage listing what the caller may list, plus the shared kinds found by discovery and read by name), so a person who may list no definition still gets their compositions; the `crds` stage only narrows the first of the two reads (read, 25 Dec)'),
    ('dashboard-page', 'dashboard-tenants'): ('reviewed', 'the definitions only narrow a namespaces list that is read for administrators (adminAccessGate); everybody else gets no data from it (read, 25 Dec)'),
    ('settings-page', 'access-share'): ('reviewed', 'same share.api as composition-share (read, 25 Dec)'),
    ('alerts-page', 'obs-alerts'): ('reviewed', 'the definitions only give the version of the link from an alert to a composition; no sentence or count is built from them being empty (read, 25 Dec)'),
    ('blueprints-page', 'blueprint-detail'): ('reviewed', '`peers` are the other definitions of the blueprint being looked at, which the person can already see to be on this page; an empty list leaves the one read directly (read, 25 Dec)'),
    ('clusters-page', 'cluster-register-formdef'): ('reviewed', 'the definitions only choose the default namespace; no sentence is built from an empty list (read, 25 Dec)'),
    ('compositions-page', 'composition-detail'): ('reviewed', MAPS_KIND + '; the page says when the schema could not be read'),
    ('compositions-page', 'composition-detail-catalog'): ('reviewed', MAPS_KIND),
    ('compositions-page', 'composition-editdef'): ('reviewed', MAPS_KIND),
    ('compositions-page', 'composition-events'): ('reviewed', MAPS_KIND),
    ('compositions-page', 'composition-reconcile-perf'): ('reviewed', MAPS_KIND),
    ('compositions-page', 'composition-resources'): ('reviewed', MAPS_KIND),
    ('compositions-page', 'composition-values'): ('reviewed', MAPS_KIND + '; values are withheld with "the schema could not be read"'),
    ('dashboard-page', 'createable-blueprints'): ('reviewed', 'an empty list shows the first-visit card "No blueprints are shared with you yet", '
                                                    'true whether none exist or none are shared'),
    ('dashboard-page', 'dashboard-first-composition-health'): ('reviewed', 'an unknown kind leaves the card without its "lagging" line: nothing is claimed (read, 25 Dec)'),
    ('dashboard-page', 'dashboard-first-creates'): ('reviewed', 'a definition not found leaves the card without its "creates" line: nothing is claimed (read, 25 Dec)'),
    ('dashboard-page', 'dashboard-inbox'): ('reviewed', "the compositions read adds the shared kinds after allCompositions (same as compositions-list); the `definitions` read only feeds the blueprint cards, which the inbox shows with its own unread state (read, 25 Dec; the blueprint cards' empty sentence was not traced)"),
    ('marketplace-page', 'marketplace-detail'): ('decided', MARKET),
    ('marketplace-page', 'blueprint-install-formdef'): ('decided', MARKET),
    ('marketplace-page', 'blueprint-install-origin'): ('decided', MARKET),
    ('marketplace-page', 'blueprints-catalog'): ('decided', MARKET),
    ('portal', 'blueprints-cards'): ('reviewed', 'the Blueprints page root chooses list / empty / refused from blueprints-list-state, '
                                       'which asks the review'),
    ('portal', 'projects'): ('reviewed', 'kinds are the union of the definitions and the discovered shared kinds (`resourcesFrom`), so the namespace menu does not depend on the definitions alone (read, 25 Dec; the m-1 shape)'),
    ('resources-page', 'resource-detail'): ('reviewed', "`maskCds` finds the schema that decides which values are secret; without it the page says the values are not shown because the schema could not be read (seen on a read-only person's composition page)"),
    ('search-page', 'global-search'): ('reviewed', 'an empty result says "Nothing matches" with "You can only find what you are allowed to see", '
                                         'not that nothing exists'),
    ('settings-page', 'marketplace-registries'): ('decided', 'Settings > Marketplace is an administrators\' page; "affected: 0 blueprints" over a silently empty list is the same state as the Marketplace\'s, note only (to be confirmed)'),
}


# a chart that cannot be rendered with its defaults (it needs install-level values) and has no RESTAction of this kind
SKIP = {'builder-publish': 'needs install-level values (name, builder, branch, target); it declares no RESTAction'}


def render(chart):
    d = tempfile.mkdtemp()
    try:
        dst = os.path.join(d, 'c')
        shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        cy = open(os.path.join(dst, 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0')
        open(os.path.join(dst, 'Chart.yaml'), 'w').write(cy)
        out = subprocess.run(['helm', 'template', 'x', dst, '--namespace', NS], capture_output=True, text=True)
        if out.returncode:
            raise SystemExit(f'helm template {chart} failed:\n{out.stderr[-2000:]}')
        return [x for x in yaml.safe_load_all(out.stdout) if x]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    findings, seen, listed, counts = [], set(), 0, {}
    for chart in sorted(os.listdir(os.path.join(REPO, 'helm'))):
        if chart in SKIP or not os.path.exists(os.path.join(REPO, 'helm', chart, 'Chart.yaml')):
            continue
        for doc in render(chart):
            if doc.get('kind') != 'RESTAction':
                continue
            stages = (doc.get('spec') or {}).get('api') or []
            lists = [s for s in stages if ((s.get('userAccessFilter') or {}).get('resource') == RES)]
            if not lists:
                continue
            listed += 1
            name = doc['metadata']['name']
            reviewed = any((s.get('access') or {}).get('verb') == 'list' and (s.get('access') or {}).get('resource') == RES for s in stages)
            key = (chart, name)
            if key in ALLOWED:
                seen.add(key)
                state, reason = ALLOWED[key]
                if reviewed:
                    findings.append(f'{chart}/{name}: now asks the list review itself; remove its ALLOWED entry')
                elif not reason.strip() or state not in ('reviewed', 'decided', 'unreviewed', 'open'):
                    findings.append(f'{chart}/{name}: ALLOWED entry without a state or a reason')
                else:
                    counts[state] = counts.get(state, 0) + 1
                continue
            if not reviewed:
                findings.append(f'{chart}/{name}: lists CompositionDefinitions through a userAccessFilter stage ({", ".join(s["name"] for s in lists)}) '
                                f'and never asks whether the caller may list them: an empty list reads as "none". Add an `access` stage '
                                f'(verb list, resource {RES}) and say "refused" for a clear no, or name it in ALLOWED with a reason.')
    for key in sorted(set(ALLOWED) - seen):
        findings.append(f'{key[0]}/{key[1]}: in ALLOWED but no longer lists CompositionDefinitions through a userAccessFilter stage; remove the entry')
    for f in findings:
        print('FAIL', f)
    print(f'lint-compdef-list-review: {listed} RESTAction(s) list CompositionDefinitions through a userAccessFilter, '
          f'by state of the ones named in ALLOWED: {dict(sorted(counts.items()))}, {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    import _args
    _args.check()
    sys.exit(1 if main() else 0)
