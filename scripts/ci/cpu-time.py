#!/usr/bin/env python3
"""cpu-time.py COMMAND [ARGS...]: run a command and print, on stderr, its wall seconds and the CPU seconds (user + system) of it and
everything it started. Used by measure-side-by-side.sh to show that side by side costs no more CPU than one after another."""
import resource
import subprocess
import sys
import time

t0 = time.time()
rc = subprocess.run(sys.argv[1:]).returncode
r = resource.getrusage(resource.RUSAGE_CHILDREN)
print(f'cpu-time: wall {time.time() - t0:.0f}s cpu {r.ru_utime + r.ru_stime:.0f}s exit {rc}', file=sys.stderr)
sys.exit(rc)
