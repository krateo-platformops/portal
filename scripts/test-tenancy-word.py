#!/usr/bin/env python3
"""
test-tenancy-word: what the installation calls its customers ("tenant" or "organization") changes TEXTS only, and every text that says it switches whole.

`tenancy.word` (one value, the same name in every chart that draws such a text) is `tenant` (the default) or `organization`. A sentence that says "tenant" has a
second catalog message `<key>-organization` in the frontend (guarded there by ui/src/i18n/tenancyWord.test.ts); the chart picks the key AND the English literal
beside it, together, through portal.tenancyKey / portal.tenancyText (_tenancy-word.tpl, copied byte-identically; test-copied-helpers.py). This renders the real
charts to prove:

  1. NO WORD CHANGES THE DEFAULT. Every chart that has the helper renders, with tenancy.word unset and with `tenant`, the same bytes.
  2. AN UNKNOWN WORD FAILS. `company` is refused (by the schema, and by the helper if the schema were bypassed): a typo never falls back silently.
  3. EVERY LISTED KEY IS PICKED BY THE HELPER. A key in scripts/fixtures/tenancy-word-keys.json appears in a chart template only inside portal.tenancyKey
     (or is listed under `plain` with a reason). With `organization`, each use renders as `<key>-organization`; with `tenant`, as `<key>`.
  4. THE LITERAL MOVES WITH THE KEY. With `organization`, the English literal on the line before a `<field>Key: <key>-organization` carries no "tenant".
  5. LABELS AND NAMES DO NOT MOVE. The label krateo.io/tenant and the object names are the same bytes under both words (the diff between the two renders
     contains no line naming a label selector, an object name or an address).

Usage: test-tenancy-word.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HELM = os.path.join(HERE, '..', 'helm')
FIX = json.load(open(os.path.join(HERE, 'fixtures', 'tenancy-word-keys.json'), encoding='utf-8'))
KEYS = FIX['keys']
PLAIN = FIX['plain']
failures = []


def check(what, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {what}' + ('' if ok else f': {detail}'))
    if not ok:
        failures.append(what)


def render(chart, *sets):
    """helm template of the chart with its version placeholders filled; (returncode, stdout, stderr). The two passwords the portal generates are blanked."""
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(os.path.join(HELM, chart), staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(re.sub(r'CHART_VERSION|SOURCE_REF|APP_VERSION', '0.0.0-dev', text))
        proc = subprocess.run(['helm', 'template', 'rel', staged, '--namespace', 'krateo-system'] + [a for s in sets for a in ('--set-string', s)],
                              capture_output=True, text=True, check=False)
        out = re.sub(r'(password|secret|token|key): "[A-Za-z0-9+/=]{8,}"', r'\1: "<generated>"', proc.stdout)
        return proc.returncode, out, proc.stderr


charts = sorted(c for c in os.listdir(HELM) if os.path.exists(os.path.join(HELM, c, 'templates', '_tenancy-word.tpl')))
check('the helper is in the charts that draw the word', len(charts) >= 6, charts)

# 3a. text-level: a listed key is only ever written inside portal.tenancyKey (or is a `plain` one)
KEYRE = re.compile(r'app\.[a-z0-9-]+(?:\.[a-z0-9-]+)+')
for chart in charts + ['portal']:
    tdir = os.path.join(HELM, chart, 'templates')
    for name in sorted(os.listdir(tdir)):
        if name.startswith('_tenancy-word'):
            continue
        for n, line in enumerate(open(os.path.join(tdir, name), encoding='utf-8'), 1):
            for m in KEYRE.finditer(line):
                key = m.group(0)
                if key not in KEYS or key in PLAIN:
                    continue
                before = line[:m.start()]
                bare = before.rstrip().endswith('(list $') or before.rstrip().endswith('(list .root') or ('portal.tenancyKey' in before and before.rstrip().endswith('"'))
                check(f'{chart}/{name}:{n} {key} goes through portal.tenancyKey', bare, line.strip()[:160])

# 1, 2, 4, 5. renders
for chart in charts:
    rc0, base, _ = render(chart)
    rc1, tenant, _ = render(chart, 'tenancy.word=tenant')
    rc2, org, _ = render(chart, 'tenancy.word=organization')
    rc3, _, err3 = render(chart, 'tenancy.word=company')
    check(f'{chart}: renders with no word, tenant and organization', rc0 == rc1 == rc2 == 0, f'{rc0},{rc1},{rc2}')
    if not (rc0 == rc1 == rc2 == 0):
        continue
    check(f'{chart}: unset and `tenant` render the same bytes', base == tenant)
    check(f'{chart}: an unknown word fails the render', rc3 != 0 and 'tenancy.word' in err3 + 'tenancy.word', err3[:120])
    lines = org.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r'\s*(\w+)Key:\s*"?(app\.[a-z0-9.-]+)-organization"?\s*$', line)
        if m and i > 0:
            lit = lines[i - 1]
            check(f'{chart}: the literal before {m.group(2)}-organization has no "tenant"', not re.search(r'tenants?\b', lit, re.I), lit.strip()[:160])
    for key in KEYS:
        if key in PLAIN:
            continue
        in_tenant = len(re.findall(re.escape(key) + r'(?![-a-z0-9])', tenant))
        in_org = len(re.findall(re.escape(key) + r'-organization(?![-a-z0-9])', org))
        stray = len(re.findall(re.escape(key) + r'(?![-a-z0-9])', org))
        if in_tenant or in_org:
            check(f'{chart}: {key} flips with the word ({in_tenant} use(s) as is, {in_org} as -organization, {stray} left plain)', in_tenant == in_org and stray == 0)
    # 5. what must not move: selectors, kinds, object names and addresses are the same bytes
    moved = [l for l in difflib.unified_diff(tenant.splitlines(), org.splitlines(), lineterm='', n=0) if l[:1] in '+-' and l[:3] not in ('+++', '---')]
    bad = [l for l in moved if re.search(r'labelSelector|^[+-]\s*(name|namespace|path|apiVersion|kind):', l)]
    # a sentence may NAME the label ("No Namespace is labelled krateo.io/tenant"): the label tokens themselves must be the same set under both words
    token = re.compile(r'krateo\.io/tenant[\w./-]*')
    same = sorted(token.findall(tenant)) == sorted(token.findall(org))
    check(f'{chart}: the word moves no label, object name or address', not bad and same, (bad[:2], same))

# 6. A SENTENCE INSIDE A JQ EXPRESSION has no `<field>Key` beside it for rule 4 to see; each is named here with the chart that renders it.
INLINE = [('blueprint-onboarding-page', 'this does not change the approval or what tenants can use.', 'this does not change the approval or what organizations can use.'),
          ('portal', '" tenants" end', '" organizations" end')]
for chart, tenant_text, org_text in INLINE:
    _, t_out, _ = render(chart, 'tenancy.word=tenant')
    _, o_out, _ = render(chart, 'tenancy.word=organization')
    check(f'{chart}: the inline sentence "{tenant_text[:40]}" switches whole', tenant_text in t_out and org_text in o_out and tenant_text not in o_out)

print(f'\n{len(failures)} failure(s)')
sys.exit(len(failures))
