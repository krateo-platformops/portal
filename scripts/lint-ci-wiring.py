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
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1)
import glob
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# script -> why it does not run in CI.
EXEMPT = {}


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


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else REPO
    bad = controls()
    if bad:
        print('\n'.join(bad))
        return len(bad)
    scripts = {os.path.basename(p) for pat in ('test-*.py', 'lint-*.py') for p in glob.glob(os.path.join(root, 'scripts', pat))}
    texts = [open(p, encoding='utf-8').read() for p in glob.glob(os.path.join(root, '.github', 'workflows', '*.y*ml'))]
    findings = check(scripts, texts, EXEMPT)
    for f in findings:
        print(f'FAIL: {f}')
    print(f'{"FAIL" if findings else "ok"}: {len(scripts)} test/lint scripts, {len(findings)} not wired')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
