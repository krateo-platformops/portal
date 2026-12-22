#!/usr/bin/env python3
"""
render-diff — every chart renders byte-identical to a base ref at its default values.

A change that makes a hard-coded name a value (a group, a namespace) must change NOTHING at the default: `helm template` of each
chart under helm/, with the chart's own default values, must be the same bytes before and after. This renders every chart of the
working tree and of the base ref (default origin/main) and compares the text; `--set KEY=VALUE` is applied to the working tree
only, so a test can show a value DOES change the render (and then the diff must name exactly the charts and objects it should).

Usage: render-diff.py [--base REF] [--set KEY=VALUE]... [--show]
Exit code: 1 when any chart differs (with --set, the expected outcome is a difference: read it with --show).
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--show',), valued=('--base', '--set'))
import difflib
import os
import re
import shutil
import subprocess
import sys
import _chart_values
import tempfile

# What a render writes anew each time (nothing a person chose), masked so it cannot be read as a difference.
RANDOM = (
    (re.compile(r'(?m)^(\s+password: )"[^"]*"$'), r'\1"<random>"', 'portal admin-password: randAlphaNum when no Secret exists to preserve'),
)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..'))


def mask(text):
    for pattern, replacement, _why in RANDOM:
        text = pattern.sub(replacement, text)
    return text


def render(helm_dir, name, sets=()):
    """`helm template` of one chart staged with its CHART_VERSION placeholders filled, as test-builder-install does."""
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(os.path.join(helm_dir, name), staged)
        meta = os.path.join(staged, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        args = ['helm', 'template', 'rel', staged, '--namespace', 'krateo-system'] + _chart_values.ci_values_args(staged) + [a for s in sets for a in ('--set', s)]
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f'helm template {name} failed:\n{proc.stderr.strip()}')
        return mask(proc.stdout)


def charts(helm_dir):
    return sorted(d for d in os.listdir(helm_dir) if os.path.exists(os.path.join(helm_dir, d, 'Chart.yaml')))


def main():
    argv = sys.argv[1:]
    base = argv[argv.index('--base') + 1] if '--base' in argv else 'origin/main'
    sets = [argv[i + 1] for i, a in enumerate(argv) if a == '--set']
    show = '--show' in argv
    with tempfile.TemporaryDirectory() as tmp:
        archive = subprocess.run(['git', '-C', REPO, 'archive', base, 'helm'], capture_output=True, check=False)
        if archive.returncode != 0:
            raise SystemExit(f'git archive {base} failed: {archive.stderr.decode().strip()}')
        subprocess.run(['tar', '-x', '-C', tmp], input=archive.stdout, check=True)
        before_dir, after_dir = os.path.join(tmp, 'helm'), os.path.join(REPO, 'helm')
        names = charts(after_dir)
        differing = 0
        for name in names:
            old = render(before_dir, name) if os.path.exists(os.path.join(before_dir, name, 'Chart.yaml')) else ''
            new = render(after_dir, name, sets)
            if old == new:
                continue
            differing += 1
            print(f'[DIFF] {name}: {sum(1 for _ in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0))} diff lines')
            if show:
                for line in difflib.unified_diff(old.splitlines(), new.splitlines(), f'{base}/{name}', f'tree/{name}', lineterm='', n=0):
                    print(line)
        print(f'render-diff: {len(names)} chart(s) rendered against {base}, {differing} differ' + (f' (with {sets})' if sets else ''))
        return 1 if differing else 0


if __name__ == '__main__':
    sys.exit(main())
