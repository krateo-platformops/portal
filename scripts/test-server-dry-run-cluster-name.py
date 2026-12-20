#!/usr/bin/env python3
"""test-server-dry-run.py names its kind cluster per run.

A fixed default name (`portal-server-dry-run`) let two runs on one machine create and delete each other's cluster
("node(s) already exist", then a bootstrap error). The default must differ between processes, KIND_CLUSTER_NAME must
still override it, and the finally-block delete must name the cluster this run created (the same CLUSTER value).

Usage: test-server-dry-run-cluster-name.py. Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, os.environ.get('DRY_RUN_SCRIPT', 'test-server-dry-run.py'))


def cluster_name(env_name=None):
    env = {k: v for k, v in os.environ.items() if k != 'KIND_CLUSTER_NAME'}
    if env_name:
        env['KIND_CLUSTER_NAME'] = env_name
    code = ("import importlib.util,sys;sys.path.insert(0,%r);"
            "s=importlib.util.spec_from_file_location('m',%r);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
            "print(m.CLUSTER)") % (HERE, SCRIPT)
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
    return out.stdout.strip() if out.returncode == 0 else 'ERROR: ' + out.stderr[-300:]


fails = []
a, b = cluster_name(), cluster_name()
if a == b or a.startswith('ERROR'):
    fails.append('default names of two processes are not distinct: %r %r' % (a, b))
if not re.fullmatch(r'portal-server-dry-run-\d+', a):
    fails.append('default name %r is not portal-server-dry-run-<pid>' % a)
if cluster_name('mine') != 'mine' or cluster_name('mine') != 'mine':
    fails.append('KIND_CLUSTER_NAME is not honoured')
src = open(SCRIPT).read()
if src.count("'--name', CLUSTER") != 2:
    fails.append('create and delete must both use CLUSTER')
for f in fails:
    print('FAIL', f)
print('server-dry-run cluster name: %d failures' % len(fails))
sys.exit(len(fails))
