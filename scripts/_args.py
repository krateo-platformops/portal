"""Argument check shared by scripts/test-*.py and scripts/lint-*.py.

These scripts read sys.argv by hand (`'--crds' in args`), which accepts anything: a typo or a flag the script
does not implement is ignored, and the script then runs WITHOUT the check the flag asked for and prints a pass
(`test-settings-platform.py --floor`, when it had no --floor, validated nothing and said "passed"). Each script
calls check() first thing, under `if __name__ == '__main__'`, naming what it accepts; anything else exits 2.
"""
import sys


def check(flags=(), valued=(), positionals=0, argv=None):
    """flags: switches. valued: options taking one value (`--crds DIR`). positionals: how many bare arguments."""
    args = list(sys.argv[1:] if argv is None else argv)
    bare = 0
    i = 0
    while i < len(args):
        a = args[i]
        if a in valued:
            if i + 1 >= len(args):
                _fail(f'{a} needs a value')
            i += 2
            continue
        if a in flags:
            i += 1
            continue
        if a.startswith('-') or bare >= positionals:
            _fail(f'unknown argument {a!r}')
        bare += 1
        i += 1


def _fail(why):
    name = sys.argv[0].split('/')[-1]
    sys.stderr.write(f'{name}: {why}\n')
    raise SystemExit(2)
