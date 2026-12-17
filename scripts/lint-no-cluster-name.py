#!/usr/bin/env python3
"""The repository never names the old demo cluster.

A comment, a fixture note or a test value that says which cluster something was measured on ties a public repository to a
cluster that no longer exists and tells a reader nothing they can use. Write "the demo cluster" or "a cluster", or a
placeholder such as <cluster>, never a real cluster name.

    python3 scripts/lint-no-cluster-name.py      every tracked text file; exits 1 and names each file:line that has the name

The control (run first, every time): a file that holds the name is refused, and one that does not is not. A lint that cannot
see the name would pass on a tree full of it.
"""
import os
import re
import subprocess
import sys

NAME = re.compile(r'krateo-0\s?57', re.I)
SELF = 'scripts/lint-no-cluster-name.py'


def hits(text):
    return [i for i, line in enumerate(text.split('\n'), 1) if NAME.search(line)]


def control():
    return hits('a clean line\nmeasured on krateo-057 once\n') == [2] and hits('the demo cluster\n') == []


def main():
    if not control():
        print('control FAILED: the pattern does not see the name it is meant to refuse')
        return 1
    files = subprocess.run(['git', 'ls-files', '-z'], capture_output=True, check=True).stdout.decode().split('\0')
    bad = []
    for path in files:
        if not path or path == SELF:
            continue
        try:
            with open(path, encoding='utf-8') as handle:
                text = handle.read()
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        bad.extend(f'{path}:{n}' for n in hits(text))
    for entry in bad:
        print(f'FAIL {entry}: names the old demo cluster; write "the demo cluster" or a placeholder')
    print(f'lint-no-cluster-name: {len(bad)} hit(s) in {len(files)} tracked files (control: ok)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _args
    _args.check()
    sys.exit(main())
