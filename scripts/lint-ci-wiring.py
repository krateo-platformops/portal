#!/usr/bin/env python3
"""
lint-ci-wiring — every scripts/test-*.py and scripts/lint-*.py is run by a workflow.

WHAT HAPPENED. A merge-conflict resolution of .github/workflows/lint.yaml (the #630 merge, bd42998) kept only the
top of the file: 1413 lines became 728 and 57 test steps and their jobs were gone. CI stayed green, because a test
nothing runs cannot fail; the loss was found two days later, when a drift one of those tests would have caught
(the dashboard's copy of compositions-list's stages) was noticed by hand. So the check is on the wiring itself.

WHAT THIS CHECKS: each scripts/test-*.py and scripts/lint-*.py is named, as `scripts/<name>`, in at least one file under
.github/workflows/ (a path under a `run:`, not a comment). A script that is meant not to run in CI is listed in
EXEMPT below with its reason. An EXEMPT entry whose script is wired, or that no longer exists, is an error.

Runs its own controls first: a script no workflow names fails, a script named only in a comment fails, an exempt one
passes, a stale exemption fails. Usage: lint-ci-wiring.py [root]. Exit code = findings.

ALSO: every workflow that runs in the merge queue (merge_group) and has two or more jobs ends in `<name>-result`, a
job that needs EVERY other job of the workflow. The merge queue's required checks are those result jobs; a job added
without being put in that `needs:` would run, not be required, and nothing would say so. Same controls style: a job
missing from needs fails, a missing result job fails, a result job without always() fails.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1)
import glob
import os
import re
import sys

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# script -> why it does not run in CI.
EXEMPT = {
    'lint-compdef-list-review.py': 'runs locally until no ALLOWED entry in it says unreviewed or open; then it gets a step in lint.yaml and this entry goes',
}


def referenced(workflow_text):
    """The scripts a workflow runs: `scripts/<name>` outside comment lines."""
    names = set()
    for line in workflow_text.splitlines():
        code = line.split('#', 1)[0] if re.match(r'\s*#', line) else re.sub(r'\s#\s.*$', '', line)
        names.update(re.findall(r'scripts/([A-Za-z0-9_.-]+\.(?:py|sh|mjs))', code))
    return names


def check(scripts, workflow_texts, exempt):
    wired = set()
    for t in workflow_texts:
        wired |= referenced(t)
    findings = []
    for s in sorted(scripts):
        if s not in wired and s not in exempt:
            findings.append(f'{s} is run by no workflow: wire it into .github/workflows/lint.yaml, or list it in EXEMPT with the reason')
    for s in sorted(exempt):
        if s not in scripts:
            findings.append(f'EXEMPT {s}: the script no longer exists, delete the entry')
        elif s in wired:
            findings.append(f'EXEMPT {s}: a workflow runs it now, delete the entry')
    return findings


def controls():
    problems = []
    scripts = {'test-a.py', 'lint-b.py'}
    if check(scripts, ['run: python3 scripts/test-a.py\nrun: python3 scripts/lint-b.py\n'], {}):
        problems.append('control: every script wired should pass')
    if not any('test-a.py' in f for f in check(scripts, ['run: python3 scripts/lint-b.py\n'], {})):
        problems.append('control: a script no workflow names should fail')
    if not any('lint-b.py' in f for f in check(scripts, ['run: python3 scripts/test-a.py\n    # python3 scripts/lint-b.py\n'], {})):
        problems.append('control: a script named only in a comment should fail')
    if check(scripts, ['run: python3 scripts/test-a.py\n'], {'lint-b.py': 'a reason'}):
        problems.append('control: an exempt script should pass')
    if not any('delete the entry' in f for f in check(scripts, ['run: python3 scripts/test-a.py\nrun: python3 scripts/lint-b.py\n'], {'lint-b.py': 'x'})):
        problems.append('control: a stale exemption should fail')
    return problems


def triggers(doc):
    on = doc.get('on', doc.get(True))
    return set(on) if isinstance(on, (dict, list)) else {on}


def result_job_findings(path, doc):
    """A workflow that runs in the merge queue and has two or more jobs must end in `<name>-result`: it needs
    EVERY other job, runs `if: always()`, and judges `toJSON(needs)`. Else a job added later runs but is not
    required, and nothing says so."""
    if 'merge_group' not in triggers(doc):
        return []
    jobs = doc.get('jobs') or {}
    result = f"{doc['name']}-result"
    others = [j for j in jobs if j != result]
    if result not in jobs and len(others) < 2:
        return []   # a single-job workflow: that job's own name is its required check
    if result not in jobs:
        return [f'{path}: no job `{result}` (a merge_group workflow with {len(others)} jobs needs one that needs: {", ".join(others)})']
    job, found = jobs[result], []
    needs = job.get('needs') or []
    needs = {needs} if isinstance(needs, str) else set(needs)
    for j in sorted(set(others) - needs):
        found.append(f'{path}: job `{j}` is not in `{result}` needs: it would run but never be required')
    for j in sorted(needs - set(others)):
        found.append(f'{path}: `{result}` needs `{j}`, which is not a job of this workflow')
    if 'always()' not in str(job.get('if')):
        found.append(f'{path}: `{result}` must be `if: always()`, or a failed job leaves it skipped (a pass)')
    if 'toJSON(needs)' not in str(job.get('steps')):
        found.append(f'{path}: `{result}` must judge `toJSON(needs)` so every needed job is read, and printed')
    if 'name' in job:
        found.append(f'{path}: `{result}` must not set `name:`: the required check is the job id')
    return found


GOOD = {'name': 'w', 'on': {'merge_group': None, 'pull_request': None}, 'jobs': {
    'a': {}, 'b': {}, 'w-result': {'if': 'always()', 'needs': ['a', 'b'], 'steps': [{'env': {'N': '${{ toJSON(needs) }}'}}]}}}


def result_controls():
    import copy
    bad = []
    if result_job_findings('c', GOOD):
        bad.append('control: a complete result job must pass')
    planted = copy.deepcopy(GOOD); planted['jobs']['c'] = {}
    if not any('`c` is not in' in f for f in result_job_findings('c', planted)):
        bad.append('control: a job missing from needs must fail')
    nores = copy.deepcopy(GOOD); del nores['jobs']['w-result']
    if not result_job_findings('c', nores):
        bad.append('control: a missing result job must fail')
    noalways = copy.deepcopy(GOOD); noalways['jobs']['w-result']['if'] = 'success()'
    if not result_job_findings('c', noalways):
        bad.append('control: a result job without always() must fail')
    nopr = copy.deepcopy(GOOD); nopr['on'] = {'pull_request': None}; del nopr['jobs']['w-result']
    if result_job_findings('c', nopr):
        bad.append('control: a workflow outside the merge queue is not judged')
    return bad


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else REPO
    bad = controls() + result_controls()
    if bad:
        print('\n'.join(bad))
        return len(bad)
    scripts = {os.path.basename(p) for pat in ('test-*.py', 'lint-*.py') for p in glob.glob(os.path.join(root, 'scripts', pat))}
    texts = [open(p, encoding='utf-8').read() for p in glob.glob(os.path.join(root, '.github', 'workflows', '*.y*ml'))]
    findings = check(scripts, texts, EXEMPT)
    for p in sorted(glob.glob(os.path.join(root, '.github', 'workflows', '*.y*ml'))):
        findings += result_job_findings(os.path.relpath(p, root), yaml.safe_load(open(p, encoding='utf-8')))
    for f in findings:
        print(f'FAIL: {f}')
    print(f'{"FAIL" if findings else "ok"}: {len(scripts)} test/lint scripts, {len(findings)} findings')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
