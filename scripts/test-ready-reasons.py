#!/usr/bin/env python3
"""The portal's Ready-reason classification matches core-provider's reason JSON.

core-provider publishes the complete, closed list of a composition's condition reasons as JSON
generated from its code (docs/ready-reasons.json, core-provider#667), one entry per (condition,
status, reason) with how a parent's rollup reads it (`verdict`). The portal classifies reasons in
several charts from ONE definition, portal.readyReasonDefs (helm/portal/templates/_ready-reasons.tpl,
copied byte-identical into the page charts that need it), whose readyFalseConverging map
scripts/gen-reason-defs.py generates from the JSON at the core-provider ref it pins. Two reasons sat
red NotReady for exactly the lack of this check: HelmOperationInProgress and Deleting are converging,
and the portal only knew Creating.

The generator's --check says the .tpl is what it would write; this says, reading the .tpl on its own,
that what is there means what the JSON says. Checks, in order:
  1. The keys of readyFalseConverging are exactly the JSON's Ready entries with status False and
     verdict `converging`, and every label is a non-empty string.
  2. Every Ready entry's (status, verdict) is one the portal's states express. The portal reads a
     composition by Ready's status and its class (portal.compositionStateDefs): True must be healthy,
     False converging or failed, Unknown any class, because an Unknown reason is read through the
     generated lists readyUnknownHealthy/Converging/Failed and readyUnevaluated, never by name.
  2b. Those three lists are exactly the JSON's Ready=Unknown reasons of each class.
  2c. No consumer (the state define, the resources RESTAction, the header pill) names an Unknown
     reason the JSON classes failed or converging: they read the lists.
  3. Every Ready reason portal.compositionStateDefs names (paused, unreadable, unknown) is in the JSON.
  4. portal.reasonActionsDefs (helm/portal/templates/_reason-actions.tpl, generated, included by no
     page yet), rendered by helm inside a single-quoted YAML string as a page would, and run by jq:
     each entry of both tables returns its top-level action, control, annotation and actors; a
     composition's ApiResolved=False with a reason authn sent falls back to the reasonFrom entry, and a
     condition the table does not list returns null.

Usage: test-ready-reasons.py [--json-dir DIR]   (default: fetch the JSON at the generator's pin)
Exit code = number of failures. Runs its controls first: a reclassified reason, an added converging
reason, an Unknown reason that is failed, a removed named reason and a definition missing a converging
key must each be caught.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--json-dir',))
import copy
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PAGEHEADER = os.path.join(REPO, 'helm', 'compositions-page', 'templates', 'pageheader.composition-detail.yaml')
RESOURCES = os.path.join(REPO, 'helm', 'compositions-page', 'templates', 'restaction.composition-resources.yaml')
RESOURCES_SHARED = os.path.join(REPO, 'helm', 'portal', 'templates', '_composition-resources.tpl')
DEFS = os.path.join(REPO, 'helm', 'portal', 'templates', '_ready-reasons.tpl')
STATE = os.path.join(REPO, 'helm', 'portal', 'templates', '_composition-state.tpl')
JQ = os.environ.get('JQ', 'jq')

_spec = importlib.util.spec_from_file_location('gen_reason_defs', os.path.join(HERE, 'gen-reason-defs.py'))
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

# What each Ready status can mean in the portal's states (check 2).
EXPRESSIBLE = {'True': {'healthy'}, 'False': {'converging', 'failed'}, 'Unknown': {'healthy', 'converging', 'failed', 'unevaluated'}}  # every class: the generated readyUnknown* lists carry them


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def converging_keys(defs_text):
    m = re.search(r'def readyFalseConverging:\s*(\{.*?\});', defs_text)
    return json.loads(m.group(1)) if m else None


def unevaluated_list(defs_text):
    m = re.search(r'def readyUnevaluated:\s*(\[.*?\]);', defs_text)
    return json.loads(m.group(1)) if m else None


def check_unevaluated(doc, listed):
    """readyUnevaluated is every Ready reason the JSON calls unevaluated, no more and no fewer."""
    if listed is None:
        return ['_ready-reasons.tpl: no readyUnevaluated definition found']
    want = sorted({e['reason'] for e in doc['reasons'] if e['condition'] == 'Ready' and e['verdict'] == 'unevaluated' and e.get('reason')})
    if not want:
        return ['ready-reasons.json lists no unevaluated Ready reason, so readyUnevaluated tests nothing']
    return [] if sorted(listed) == want else [f'readyUnevaluated {sorted(listed)} != the JSON\'s unevaluated Ready reasons {want}']


# The resources RESTAction's one arm for the RUNTIMES' NotObserved and ObserveFailed (provider-runtime, unstructured-runtime), the
# reading of every krateo kind that is not a composition. The table's NotObserved row is the composition's own, a different fact
# with the same word, so this arm may name them; the composition arms read the generated lists.
RUNTIME_ARM = 'elif $rr == "NotObserved" or $rr == "ObserveFailed" then'


def unknown_lists(defs_text):
    m = re.search(r'def readyUnknownHealthy:\s*(\[.*?\]); def readyUnknownConverging:\s*(\[.*?\]); def readyUnknownFailed:\s*(\[.*?\]);', defs_text)
    return None if not m else {'healthy': json.loads(m.group(1)), 'converging': json.loads(m.group(2)), 'failed': json.loads(m.group(3))}


def check_unknown(doc, listed):
    """readyUnknown{Healthy,Converging,Failed} are the JSON's Ready=Unknown reasons of each class, no more and no fewer."""
    if listed is None:
        return ['_ready-reasons.tpl: no readyUnknownHealthy/Converging/Failed definitions found']
    out = []
    for verdict in ('healthy', 'converging', 'failed'):
        want = sorted({e['reason'] for e in doc['reasons']
                       if e['condition'] == 'Ready' and e['status'] == 'Unknown' and e['verdict'] == verdict and e.get('reason')})
        if sorted(listed[verdict]) != want:
            out.append(f'readyUnknown{verdict.title()} {sorted(listed[verdict])} != the JSON\'s Ready=Unknown reasons classed {verdict} {want}')
    return out


def check_consumers_name_no_class(doc, texts):
    """No consumer names, as a quoted string, an Unknown reason the JSON classes failed or converging: it reads the lists."""
    names = sorted({e['reason'] for e in doc['reasons'] if e['condition'] == 'Ready' and e['status'] == 'Unknown'
                    and e['verdict'] in ('failed', 'converging') and e.get('reason')})
    return [f'{label} names the Unknown reason "{n}", which the JSON classes failed or converging: read readyUnknown* instead'
            for label, text in texts.items() for n in names if f'"{n}"' in text or f"'{n}'" in text]


# The classes core-provider 2.13.162 gave the reasons that moved or arrived (issue #713), written out so a
# regenerate that silently moved one fails here by name instead of passing because the JSON and the lists
# moved together. (status, reason) -> the class, and the generated list that must hold it.
PINNED = {
    ('Unknown', 'ChildrenForbidden'): ('failed', 'readyUnknownFailed'),
    ('False', 'CreateOutcomeUnknown'): ('converging', 'readyFalseConverging'),
    ('Unknown', 'ChildrenNotObserved'): ('converging', 'readyUnknownConverging'),
    ('Unknown', 'NotObserved'): ('converging', 'readyUnknownConverging'),
    ('Unknown', 'ReconcileGracefullyPaused'): ('healthy', 'readyUnknownHealthy'),
}


def check_pinned(doc, defs_text, pinned=PINNED):
    """Each PINNED reason is that class in the JSON, in its generated list, and in no other class's list."""
    lists = {'readyFalseConverging': set(converging_keys(defs_text) or {})}
    for name in ('readyFalseFailed', 'readyUnknownHealthy', 'readyUnknownConverging', 'readyUnknownFailed'):
        m = re.search(r'def %s:\s*(\[.*?\]);' % name, defs_text)
        lists[name] = set(json.loads(m.group(1))) if m else set()
    out = []
    for (status, reason), (verdict, listname) in pinned.items():
        got = [e['verdict'] for e in doc['reasons'] if e['condition'] == 'Ready' and e['status'] == status and e.get('reason') == reason]
        if got != [verdict]:
            out.append(f'Ready={status}/{reason}: the JSON classes it {got}, the portal pins {verdict}')
        if reason not in lists[listname]:
            out.append(f'Ready={status}/{reason}: not in generated {listname}')
        out += [f'Ready={status}/{reason}: also in generated {n}, which is another class' for n, v in lists.items()
                if n != listname and reason in v and (n.startswith('readyFalse') == (status == 'False'))]
    return out


def named_reasons(state_text):
    """The Ready reasons portal.compositionStateDefs names (`.reason == "X"` / `.reason != "X"`)."""
    return sorted(set(re.findall(r'\.reason [!=]= "([A-Za-z]+)"', state_text)))


def check(doc, defs, named):
    out = []
    ready = [e for e in doc['reasons'] if e['condition'] == 'Ready']
    if not ready:
        return ['ready-reasons.json: no Ready entries (a table that lists nothing must not pass)']
    if defs is None:
        return out + ['_ready-reasons.tpl: no readyFalseConverging definition found']
    want = {e['reason'] for e in ready if e['status'] == 'False' and e['verdict'] == 'converging'}
    if set(defs) != want:
        out.append(f'readyFalseConverging keys {sorted(defs)} != the JSON\'s converging Ready=False reasons {sorted(want)}')
    out += [f'readyFalseConverging[{k!r}] maps to {v!r}, not a label' for k, v in defs.items() if not (isinstance(v, str) and v)]
    out += [f'Ready={e["status"]}/{e["reason"]} has verdict {e["verdict"]!r}, which the portal\'s states cannot show for '
            f'status {e["status"]} (they show {sorted(EXPRESSIBLE[e["status"]])}): decide how it reads, then change the portal'
            for e in ready if e['verdict'] not in EXPRESSIBLE[e['status']]]
    listed = {e['reason'] for e in ready}
    out += [f'portal.compositionStateDefs names Ready reason {r!r}, which ready-reasons.json does not list' for r in named if r not in listed]
    return out


# ---- portal.reasonActionsDefs, as a page would run it --------------------------------------------

def render_actions_defs():
    """The define's text, rendered by helm inside a single-quoted YAML string (as '${ ... }' is)."""
    with tempfile.TemporaryDirectory() as tmp:
        chart = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', 'portal'), chart], check=True)
        meta = os.path.join(chart, 'Chart.yaml')
        text = read(meta)
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        with open(os.path.join(chart, 'templates', 'zz-reason-actions-probe.yaml'), 'w', encoding='utf-8') as fh:
            fh.write("apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: reason-actions-probe\n"
                     "data:\n  defs: '{{ include \"portal.reasonActionsDefs\" . }}'\n")
        proc = subprocess.run(['helm', 'template', 'c', chart, '--show-only', 'templates/zz-reason-actions-probe.yaml'],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template portal failed:\n{proc.stderr.strip()}')
        return yaml.safe_load(proc.stdout)['data']['defs']


def run_jq(program, data):
    proc = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)


def step(e, kind):
    # a step with an action carries its shared catalog key (actionKey) beside it
    key = {'actionKey': gen.reason_key(kind, e['condition'], e['status'], e.get('reason'))} if e.get('action') else {}
    return {'action': e.get('action', ''), **key, **{k: e[k] for k in ('control', 'annotation', 'actors') if e.get(k) is not None}}


def check_actions(defs, tables):
    out, cases = [], []
    for fn, name in (('compositionReasonAction', gen.COMPOSITION), ('cdReasonAction', gen.CD)):
        for e in tables[name]['reasons']:
            kind = gen.KINDS[name]
            if e['reason'] is not None:
                cases.append((fn, f'{name} {e["condition"]}={e["status"]}/{e["reason"]}',
                              {'type': e['condition'], 'status': e['status'], 'reason': e['reason']}, step(e, kind)))
            else:
                cases.append((fn, f'{name} {e["condition"]}={e["status"]} with a reason {e["reasonFrom"]} sent',
                              {'type': e['condition'], 'status': e['status'], 'reason': 'SomethingAuthnSent'}, step(e, kind)))
        cases.append((fn, f'{name}: a condition the table does not list', {'type': 'NoSuchCondition2028', 'status': 'False', 'reason': 'X'}, None))
    if not any(e['reason'] is None for e in tables[gen.COMPOSITION]['reasons']):
        out.append('ready-reasons.json has no reasonFrom entry, so the fallback is untested')
    got = run_jq(f'{defs} [ .[] | .fn as $f | .c | if $f == "cd" then cdReasonAction else compositionReasonAction end ]',
                 [{'fn': 'cd' if fn == 'cdReasonAction' else 'composition', 'c': c} for fn, _, c, _ in cases])
    for (fn, label, _, want), have in zip(cases, got):
        if have != want:
            out.append(f'{fn}, {label}: got {have}, want {want}')
    return out


def check_next_step_keys(tables):
    """compositionNextStepKey (the compositions page's catalog key of a next step): every listed composition reason with an action reads
    app.compositions.next-step.<type>-<status>-<reason>, lowercased; one with no action, an unlisted reason and an unlisted condition read null."""
    text = read(os.path.join(REPO, 'helm', 'compositions-page', 'templates', '_reason-next-step-keys.tpl'))
    defs = text.split('{{- define "portal.nextStepKeysDefs" -}}\n', 1)[1].rsplit('\n{{- end -}}', 1)[0]
    cases = []
    for e in tables[gen.COMPOSITION]['reasons']:
        if e['reason'] is None:
            continue
        want = ('app.compositions.next-step.' + '-'.join(x.lower() for x in (e['condition'], e['status'], e['reason']))) if e.get('action') else None
        cases.append(({'type': e['condition'], 'status': e['status'], 'reason': e['reason']}, want))
    cases += [({'type': 'Ready', 'status': 'False', 'reason': 'ANewerCoreProviderReason2028'}, None), ({'type': 'NoSuchCondition2028', 'status': 'False', 'reason': 'X'}, None), ({}, None)]
    got = run_jq(f'{defs} [ .[] | compositionNextStepKey ]', [c for c, _ in cases])
    return [f'next-step key of {c}: got {g}, want {w}' for (c, w), g in zip(cases, got) if g != w]


def controls(doc, named):
    """Each mutant of the JSON must be caught. The definitions they are checked against are built from
    the JSON itself, and each mutant picks an entry the JSON has, so the controls mean the same whatever
    the JSON lists and whether or not the .tpl agrees with it. When even the definitions built from the
    JSON are refused, the JSON is one the portal cannot express: the real check after this says how."""
    ready = [e for e in doc['reasons'] if e['condition'] == 'Ready']
    defs = {e['reason']: 'Label' for e in ready if e['status'] == 'False' and e['verdict'] == 'converging'}
    if check(doc, defs, named):
        return []
    problems = []

    def first(pred):
        return next((i for i, e in enumerate(doc['reasons']) if e['condition'] == 'Ready' and pred(e)), None)

    def mutant(label, at, fn):
        if at is None:
            problems.append(f'control: {label}: the JSON has no entry to mutate, so it tests nothing')
            return
        d = copy.deepcopy(doc)
        fn(d['reasons'], at)
        if not check(d, defs, named):
            problems.append(f'control: {label} was NOT caught')

    mutant('a converging Ready=False reason reclassified failed', first(lambda e: e['reason'] in defs),
           lambda rs, i: rs[i].update(verdict='failed'))
    mutant('a converging Ready=False reason added', 0,
           lambda rs, i: rs.append({'condition': 'Ready', 'status': 'False', 'reason': 'NewReason2028', 'verdict': 'converging'}))
    unk = unknown_lists(read(DEFS))
    built = {v: sorted({e['reason'] for e in ready if e['status'] == 'Unknown' and e['verdict'] == v and e.get('reason')})
             for v in ('healthy', 'converging', 'failed')}
    if check_unknown(doc, built):
        problems.append('control: the Unknown lists built from the JSON are refused')
    for label, pred in (('a failed', lambda e: e['status'] == 'Unknown' and e['verdict'] == 'failed'),
                        ('a converging', lambda e: e['status'] == 'Unknown' and e['verdict'] == 'converging'),
                        ('a healthy', lambda e: e['status'] == 'Unknown' and e['verdict'] == 'healthy')):
        at = first(pred)
        if at is None:
            problems.append(f'control: the JSON has no {label} Ready=Unknown reason to reclassify, so it tests nothing')
            continue
        for new in ('healthy', 'converging', 'failed', 'unevaluated'):
            if new == doc['reasons'][at]['verdict']:
                continue
            d = copy.deepcopy(doc)
            d['reasons'][at]['verdict'] = new
            if not check_unknown(d, built):
                problems.append(f'control: {label} Ready=Unknown reason reclassified {new}, against the lists built from the unchanged JSON, was NOT caught')
    if not check_unknown(doc, {**built, 'failed': built['failed'][1:]}) or not check_unknown(doc, {**built, 'healthy': built['healthy'] + ['Extra2028']}):
        problems.append('control: an Unknown list missing or adding a reason was NOT caught')
    if check_consumers_name_no_class(doc, {'t': ''}) or not check_consumers_name_no_class(doc, {'t': 'x == "' + (built['failed'] or ['?'])[0] + '"'}):
        problems.append('control: a consumer naming a failed Unknown reason was NOT caught')
    mutant('a reason the state rule names removed', first(lambda e: e['reason'] in named),
           lambda rs, i: rs.__setitem__(slice(None), [e for e in rs if not (e['condition'] == 'Ready' and e['reason'] == rs[i]['reason'])]))
    mutant('no Ready entries', 0, lambda rs, i: rs.__setitem__(slice(None), [e for e in rs if e['condition'] != 'Ready']))
    if not defs or not check(doc, dict(list(defs.items())[1:]), named):
        problems.append('control: a definition missing a converging key was NOT caught')
    want_un = sorted({e['reason'] for e in ready if e['verdict'] == 'unevaluated' and e.get('reason')})
    if check_unevaluated(doc, want_un):
        problems.append('control: the unevaluated list built from the JSON is refused')
    elif not check_unevaluated(doc, want_un[1:]) or not check_unevaluated(doc, want_un + ['Extra2028']):
        problems.append('control: a readyUnevaluated list missing or adding a reason was NOT caught')
    if not named:
        problems.append('control: no Ready reason found named in portal.compositionStateDefs, so check 3 reads nothing')
    return problems


def main():
    args = sys.argv[1:]
    json_dir = args[args.index('--json-dir') + 1] if '--json-dir' in args else None
    where = json_dir or f'core-provider {gen.CORE_PROVIDER_REF[:12]} (the pin)'
    try:
        tables = gen.load_tables(json_dir)
    except ValueError as exc:
        print(f'[FAIL] {exc}')
        return 1
    doc = tables[gen.COMPOSITION]
    defs = converging_keys(read(DEFS))
    named = named_reasons(read(STATE))
    problems = controls(doc, named)
    actions_defs = render_actions_defs()
    _moved = copy.deepcopy(doc)
    for e in _moved['reasons']:
        if e['reason'] == 'ChildrenForbidden':
            e['verdict'] = 'converging'
    if not check_pinned(_moved, read(DEFS)):
        problems.append('control: ChildrenForbidden reclassified to converging was NOT caught by the pinned classes')
    if not check_pinned(doc, read(DEFS).replace('"CreateOutcomeUnknown": "Pending", ', '')):
        problems.append('control: CreateOutcomeUnknown dropped from readyFalseConverging was NOT caught by the pinned classes')
    broken = {**tables, gen.CD: copy.deepcopy(tables[gen.CD])}
    broken[gen.CD]['reasons'][0]['action'] = 'not what the defs say'
    if not check_actions(actions_defs, broken):
        problems.append('control: a reason-actions entry that differs from the JSON was NOT caught')
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] controls: a reclassified Unknown reason (each class to each other), a consumer naming one, a reclassified reason, an added converging reason, an Unknown reason that is failed, a removed '
          'named reason, an empty table, a missing converging key and a reason action that differs are caught')
    failures = (check(doc, defs, named) + check_unevaluated(doc, unevaluated_list(read(DEFS))) + check_unknown(doc, unknown_lists(read(DEFS))) + check_pinned(doc, read(DEFS))
                + check_consumers_name_no_class(doc, {'_composition-state.tpl': read(STATE), 'pageheader.composition-detail.yaml': read(PAGEHEADER),
                                                      'restaction.composition-resources.yaml': read(RESOURCES).replace(RUNTIME_ARM, ''),
                                                      '_composition-resources.tpl': read(RESOURCES_SHARED).replace(RUNTIME_ARM, '')})
                + check_actions(actions_defs, tables) + check_next_step_keys(tables))
    for f in failures:
        print(f'[FAIL] {f}')
    if not failures:
        ready = sum(1 for e in doc['reasons'] if e['condition'] == 'Ready')
        n = sum(len(t['reasons']) for t in tables.values())
        print(f'[PASS] {ready} Ready reasons match the reason JSON from {where}; converging Ready=False: '
              f'{", ".join(sorted(defs))}; named by the state rule: {", ".join(named)}; the reason actions of all {n} '
              'entries, the reasonFrom fallback and an unlisted condition read right through jq')
    return min(len(failures), 125)


if __name__ == '__main__':
    sys.exit(main())
