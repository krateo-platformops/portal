#!/usr/bin/env python3
"""One planted fault per rendering lint, in a COPY of the repository, run in the side by side form the ref-namespace job uses.

    python3 scripts/ci/plant-faults.py [--only LINT]       (from the repo root; needs helm, python3 with pyyaml; a few minutes per fault)

The unmodified copy must pass all six (the control that the harness can be green). Then, for each lint, one small edit of a chart that THAT lint
exists to refuse is made, the six are run side by side, and the lint must be red (the others may be red too, which is reported); the edit is undone.
Prints one line per fault and exits with the number of faults NOT caught. Not run by CI: it takes about as long as the job, once per fault.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # scripts/, where _args.py lives: started as scripts/ci/plant-faults.py, python puts scripts/ci on the path
if __name__ == '__main__':
    import _args
    _args.check(valued=('--only',))
REPO = os.path.dirname(os.path.dirname(HERE))
LINTS = ['lint-dangling-refs', 'lint-k8s-names', 'lint-yaml11-booleans', 'lint-duplicate-keys', 'lint-clickhouse-reader', 'lint-credential-gate']
# lint -> (file, text that must be there once, its replacement)
FAULTS = {
    'lint-dangling-refs': ('helm/search-page/templates/flex.search-no-results-actions.yaml', '      name: search-clear\n', '      name: search-clear-gone\n'),
    'lint-k8s-names': ('helm/search-page/templates/button.search-clear.yaml', '  name: search-clear\n', '  name: Search_Clear\n'),
    'lint-yaml11-booleans': ('helm/search-page/templates/button.search-clear.yaml', '    size: middle\n', '    size: middle\n    zzProbe: n\n'),
    'lint-duplicate-keys': ('helm/search-page/templates/button.search-clear.yaml', '    size: middle\n', '    size: middle\n    size: large\n'),
    'lint-clickhouse-reader': ('helm/alerts-page/templates/restaction.alerts-services.yaml', '        name: clickhouse-portal-endpoint\n', '        name: clickhouse-endpoint\n'),
    'lint-credential-gate': ('helm/alerts-page/templates/restaction.alerts-services.yaml',
                             "        iterator: '[ select(((.createNamespaces // []) | length) > 0) | {} ]'\n", "        iterator: '[ {} ]'\n"),
}


def side_by_side(root):
    """{lint: exit code} of the six run side by side in `root`, from the runner's own log."""
    args = []
    for lint in LINTS:
        args += [lint, f'python3 scripts/{lint}.py']
    p = subprocess.run([sys.executable, 'scripts/ci/run-side-by-side.py', *args], cwd=root, capture_output=True, text=True)
    codes = {}
    for line in p.stdout.splitlines():
        if line.startswith('::group::'):
            label, _, rest = line[len('::group::'):].partition(' (exit ')
            codes[label] = int(rest.split(',')[0])
    return codes, p.returncode


def main():
    only = sys.argv[sys.argv.index('--only') + 1] if '--only' in sys.argv else None
    root = tempfile.mkdtemp(prefix='plant-')
    import shutil
    shutil.rmtree(root)
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns('.git', '__pycache__', 'node_modules'))
    missed = 0
    codes, rc = side_by_side(root)
    print('control (nothing planted): ' + ', '.join(f'{k}={v}' for k, v in codes.items()), '-> ' + ('green' if rc == 0 else 'RED, the harness is not clean'), flush=True)
    if rc:
        return 99
    for lint, (rel, old, new) in FAULTS.items():
        if only and lint != only:
            continue
        path = os.path.join(root, rel)
        text = open(path, encoding='utf-8').read()
        if text.count(old) != 1:
            print(f'{lint}: the planted text is not there exactly once in {rel}'); missed += 1
            continue
        open(path, 'w', encoding='utf-8').write(text.replace(old, new))
        try:
            codes, rc = side_by_side(root)
        finally:
            open(path, 'w', encoding='utf-8').write(text)
        red = sorted(k for k, v in codes.items() if v)
        caught = codes.get(lint, 0) != 0 and rc == 1
        print(f'{lint}: planted in {rel}: {"CAUGHT" if caught else "NOT CAUGHT"}; red: {", ".join(red) or "none"}', flush=True)
        missed += 0 if caught else 1
    return missed


if __name__ == '__main__':
    sys.exit(main())
