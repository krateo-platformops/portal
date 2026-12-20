#!/usr/bin/env python3
"""
lint-ra-write-readers — a RESTAction that a widget reads must not declare a stage that is not a GET.

WHY. snowplow never stores, and so never pushes, a RESTAction that declares ANY non-GET stage (the write rule reads
each stage's `verb`). A widget whose apiRef names such a RESTAction is read afresh on every request and is never
refreshed in place when what it shows changes; a page that used to refresh by itself stops, and nothing fails. Three
pages lost their live refresh this way when a SelfSubjectAccessReview POST stage was added to a RESTAction the page
reads. Since snowplow 1.12.92 a permission is asked with an `access` stage (spec.api[].access), which is answered from
the caller's own RBAC with no POST and keeps the RESTAction stored and pushed.

WHAT THIS CHECKS, over every chart rendered the way lint-dangling-refs renders the fleet (the default state, then each
feature flag turned on alone, so a RESTAction that exists only behind a flag is read too):

  1. A stage with an `access` block carries none of `verb`, `path`, `payload`, `endpointRef`. A stage that still carries
     `verb: POST` beside its `access` block silently makes the RESTAction uncacheable, and nothing else would say so.
  2. A RESTAction that at least one widget reads (an apiRef) declares no non-GET stage, unless it is listed in
     scripts/fixtures/ra-write-readers.json with its EXACT readers and a written reason. An entry is debt or a
     deliberate exception (a RESTAction whose content IS the result of a POST); it is never a way to silence a finding:
     the readers are listed, so a widget added later that reads the same RESTAction is a finding again, and an entry
     whose RESTAction no longer qualifies is a finding too (a stale exemption).

A RESTAction no widget reads is not reported: nothing is waiting for a push from it.

Usage: lint-ra-write-readers.py [--write]
  --write   rewrite the fixture from what the fleet shows now: readers are refreshed, entries that no longer qualify
            are dropped, existing reasons are kept. A RESTAction with no reason on file is NOT added: the script lists
            it and exits 1, because a reason is written by a person who knows why the write is there.
Runs its own controls first (a mutation that adds a POST stage to a GET-only RESTAction a widget reads must fail; a
RESTAction nothing reads must not be reported; an access stage with a verb must fail). Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write',))
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, 'fixtures', 'ra-write-readers.json')
WIDGET_GROUP = 'widgets.templates.krateo.io'
ACCESS_FORBIDS = ('verb', 'path', 'payload', 'endpointRef')


def _fleet_module():
    """lint-dangling-refs renders the fleet (stamps CHART_VERSION, sweeps the flags); reuse it, do not copy it."""
    spec = importlib.util.spec_from_file_location('lint_dangling_refs', os.path.join(HERE, 'lint-dangling-refs.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def is_write(stage):
    """A stage snowplow's write rule counts: one that declares a verb other than GET. An access stage has no verb."""
    verb = stage.get('verb')
    return verb is not None and str(verb).upper() != 'GET'


def api_refs(node):
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == 'apiRef' and isinstance(v, dict):
                out.append(v)
            else:
                out.extend(api_refs(v))
    elif isinstance(node, list):
        for i in node:
            out.extend(api_refs(i))
    return out


def analyse(docs):
    """From the rendered documents of the fleet (all states pooled) -> (access_findings, qualifying) where
    qualifying maps 'namespace/name' of a RESTAction to {'writes': [stage names], 'readers': [owner ids]} for every
    RESTAction that has a non-GET stage AND at least one widget reading it."""
    access_findings = []
    ras = {}
    readers = {}
    for d in docs:
        meta = d.get('metadata') or {}
        key = f"{meta.get('namespace')}/{meta.get('name')}"
        if d.get('kind') == 'RESTAction':
            for st in (d.get('spec') or {}).get('api') or []:
                if not isinstance(st, dict):
                    continue
                if 'access' in st:
                    bad = [k for k in ACCESS_FORBIDS if k in st]
                    if bad:
                        access_findings.append(f"{key}: stage {st.get('name')} has an access block and also carries {', '.join(bad)}")
                if is_write(st):
                    ras.setdefault(key, set()).add(st.get('name'))
        elif WIDGET_GROUP in str(d.get('apiVersion', '')):
            for ref in api_refs(d.get('spec') or {}):
                if ref.get('name'):
                    target = f"{ref.get('namespace', meta.get('namespace'))}/{ref['name']}"
                    readers.setdefault(target, set()).add(f"{d.get('kind')}/{meta.get('namespace')}/{meta.get('name')}")
    qualifying = {k: {'writes': sorted(v, key=str), 'readers': sorted(readers[k])} for k, v in ras.items() if k in readers}
    return sorted(set(access_findings)), qualifying


def judge(access_findings, qualifying, fixture):
    """The findings, as sorted lines. `fixture` maps the RESTAction to {'readers': [...], 'reason': str}."""
    out = list(access_findings)
    for key, q in sorted(qualifying.items()):
        entry = fixture.get(key)
        stages = ', '.join(str(s) for s in q['writes'])
        if entry is None:
            out.append(f"{key}: declares non-GET stage(s) {stages} and is read by {len(q['readers'])} widget(s) ({', '.join(q['readers'][:3])}"
                       f"{', ...' if len(q['readers']) > 3 else ''}); snowplow never stores or pushes it. Ask the permission with an `access` stage, or move "
                       f"the write to a RESTAction no widget reads; or list it in the fixture with its readers and a reason")
            continue
        if not str(entry.get('reason', '')).strip():
            out.append(f'{key}: listed in the fixture without a reason')
        if sorted(entry.get('readers', [])) != q['readers']:
            added = sorted(set(q['readers']) - set(entry.get('readers', [])))
            gone = sorted(set(entry.get('readers', [])) - set(q['readers']))
            out.append(f"{key}: its readers are not the ones the fixture lists (new: {added or 'none'}; no longer reading: {gone or 'none'})")
    for key in sorted(set(fixture) - set(qualifying)):
        out.append(f'{key}: listed in the fixture but no longer a RESTAction with a non-GET stage that a widget reads (stale entry; --write drops it)')
    return out


def controls():
    """The lint's own controls, on synthetic documents; returns failures."""
    def ra(name, verbs, extra=None):
        stages = [dict({'name': f's{i}', 'verb': v} if v else {'name': f's{i}', 'access': {'verb': 'get'}}, **(extra or {})) for i, v in enumerate(verbs)]
        return {'kind': 'RESTAction', 'metadata': {'name': name, 'namespace': 'n'}, 'spec': {'api': stages}}

    def widget(name, ref):
        return {'kind': 'Card', 'apiVersion': WIDGET_GROUP + '/v1', 'metadata': {'name': name, 'namespace': 'n'}, 'spec': {'apiRef': {'name': ref, 'namespace': 'n'}}}

    f = []

    def expect(label, got, want):
        if got != want:
            f.append(f'control: {label}: got {got!r}, want {want!r}')
    clean = [ra('a', ['GET', 'GET']), widget('w', 'a')]
    expect('a GET-only RESTAction a widget reads is clean', judge(*analyse(clean), {}), [])
    mutated = [ra('a', ['GET', 'POST']), widget('w', 'a')]
    expect('adding a POST stage to a GET-only RESTAction a widget reads is a finding', len(judge(*analyse(mutated), {})), 1)
    expect('a POST RESTAction no widget reads is not reported', judge(*analyse([ra('a', ['GET', 'POST'])]), {}), [])
    expect('a POST RESTAction a widget in another namespace names is not the one read', judge(*analyse([ra('a', ['POST']), dict(widget('w', 'a'), spec={'apiRef': {'name': 'a', 'namespace': 'other'}})]), {}), [])
    ok = {'n/a': {'readers': ['Card/n/w'], 'reason': 'its content is the POST result'}}
    expect('a listed RESTAction with its exact readers and a reason passes', judge(*analyse(mutated), ok), [])
    expect('a second widget reading a listed RESTAction is a finding again', len(judge(*analyse(mutated + [widget('w2', 'a')]), ok)), 1)
    expect('a listed entry with no reason is a finding', len(judge(*analyse(mutated), {'n/a': {'readers': ['Card/n/w'], 'reason': ' '}})), 1)
    expect('a stale entry is a finding', len(judge(*analyse(clean), ok)), 1)
    both = [ra('a', ['GET'], {'access': {'verb': 'get'}}), widget('w', 'a')]
    both[0]['spec']['api'][0]['verb'] = 'POST'
    expect('an access stage that still carries a verb is a finding, naming the stage', [x for x in judge(*analyse(both), ok | {'n/a': ok['n/a']})][:1], ['n/a: stage s0 has an access block and also carries verb'])
    expect('an access stage with no verb, path, payload or endpointRef is clean', judge(*analyse([ra('a', [None, 'GET']), widget('w', 'a')]), {}), [])
    return f


def fleet_docs():
    """Every rendered document of the fleet: each chart in its default state and, for each of its feature flags, with
    that flag alone on (the way lint-dangling-refs sweeps them). A chart is re-rendered only for its own flags."""
    m = _fleet_module()
    docs = []
    for chart in m.CHARTS:
        states = [()] + [(f'{flag}={on}',) for flag, on in m.gate_flags(chart)]
        for sets in states:
            d = m.render(chart, sets)
            if d is None:
                return None
            docs.extend(d)
    return docs


def main():
    write = '--write' in sys.argv[1:]
    failed = controls()
    if failed:
        print('\n'.join(failed), file=sys.stderr)
        print('lint-ra-write-readers: FAILED its own controls', file=sys.stderr)
        return 1
    docs = fleet_docs()
    if not docs:
        print('lint-ra-write-readers: FAILED, the fleet did not render (a run that checked nothing is not a clean run)', file=sys.stderr)
        return 1
    access_findings, qualifying = analyse(docs)
    fixture = json.load(open(FIXTURE, encoding='utf-8')) if os.path.isfile(FIXTURE) else {}
    if write:
        new, missing = {}, []
        for key, q in sorted(qualifying.items()):
            reason = str((fixture.get(key) or {}).get('reason', '')).strip()
            if not reason:
                missing.append(f"{key} (stages {', '.join(str(s) for s in q['writes'])}; readers {', '.join(q['readers'])})")
                continue
            new[key] = {'readers': q['readers'], 'reason': reason}
        if missing:
            print('lint-ra-write-readers --write: not written. These need a reason, which only a person who knows why the write is there can give:', file=sys.stderr)
            print('\n'.join('  ' + x for x in missing), file=sys.stderr)
            return 1
        with open(FIXTURE, 'w', encoding='utf-8') as fh:
            json.dump(new, fh, indent=2, sort_keys=True)
            fh.write('\n')
        print(f'lint-ra-write-readers: wrote {len(new)} entr(ies) to {os.path.relpath(FIXTURE)}')
        return 0
    findings = judge(access_findings, qualifying, fixture)
    for x in findings:
        print('  ' + x)
    print(f'lint-ra-write-readers: {sum(1 for d in docs if d.get("kind") == "RESTAction")} RESTAction document(s) over the fleet, '
          f'{len(qualifying)} with a non-GET stage a widget reads ({len(fixture)} listed), {len(findings)} finding(s)')
    return 1 if findings else 0


if __name__ == '__main__':
    sys.exit(main())
