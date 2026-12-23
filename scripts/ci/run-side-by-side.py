#!/usr/bin/env python3
"""Run several checks at the same time and report them as if they had run one after another.

    run-side-by-side.py LABEL COMMAND [LABEL COMMAND ...]

Each COMMAND is one shell command line, run in its own process, its stdout and stderr kept together. When all are done, the log shows each
in the order given: a group named LABEL with its exit code, its seconds and its output (as the run of that one step would have shown it).
The exit code is 1 if any command failed, and each failure is also named by an ::error:: line, so a failing check is never hidden in a
folded group. Nothing is dropped or reordered, and a command that cannot start is a failure.
WORKERS (env, default the number of CPUs) limits how many run at once. The checks must not share anything they write.
"""
import concurrent.futures
import os
import subprocess
import sys
import time


def run_all(pairs, workers=None):
    """[(label, returncode, seconds, output)] in the order of `pairs`."""
    workers = workers or int(os.environ.get('WORKERS') or os.cpu_count() or 1)

    def one(pair):
        label, command = pair
        t0 = time.time()
        try:
            p = subprocess.run(['bash', '-c', 'set -o pipefail; ' + command], capture_output=True, text=True)
            out, rc = p.stdout + p.stderr, p.returncode
        except OSError as e:
            out, rc = f'could not start: {e}\n', 127
        return label, rc, time.time() - t0, out

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(one, pairs))


def main(argv):
    if not argv or len(argv) % 2:
        print(__doc__)
        return 2
    pairs = list(zip(argv[0::2], argv[1::2]))
    workers = int(os.environ.get('WORKERS') or os.cpu_count() or 1)
    print(f'{len(pairs)} check(s) side by side, {min(workers, len(pairs))} at a time on {os.cpu_count()} CPU(s)', flush=True)
    t0 = time.time()
    results = run_all(pairs, workers)
    failed = []
    for label, rc, sec, out in results:
        print(f'::group::{label} (exit {rc}, {sec:.0f}s)')
        print(out.rstrip('\n'))
        print('::endgroup::')
        if rc:
            failed.append(label)
    for label in failed:
        print(f'::error::{label} failed')
    print(f'{len(results)} check(s), {len(failed)} failed, {time.time() - t0:.0f}s in all (the sum of the single times is {sum(r[2] for r in results):.0f}s)')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
