#!/usr/bin/env python3
"""
lint-jq-snowplow: every jq program a chart renders must COMPILE in snowplow's own jq, not in jq.

WHAT HAPPENED. A def used `keys_unsorted`. jq has it; the gojq fork snowplow runs (krateo-platformops/gojq, the `replace` in snowplow's
go.mod) does not, and objects there are always sorted. The query failed to compile on the cluster ("unable to compile jq query") and every
Marketplace widget drew that, while every test that ran the filter with ordinary jq passed. The same class is in scripts/lint-jq-syntax.py's
own words "jq is not gojq": it compiles with jq. This lint closes it.

WHAT IT DOES. Every chart in helm/ is rendered as CI renders it (scripts/lint-jq-time.py render(), the same values), every jq program in it is
extracted with that file's programs() (RESTAction filters, stage filters, iterators, userAccessFilter expressions, every `${ }`, every
widgetDataTemplate expression, resourcesRefsTemplate), and each is compiled by snowplow's own jq.Compile (internal/support/jq: its gojq fork,
its builtin functions, its module loader with `quantity` and the other built-in modules), built from the snowplow checkout the installer pins
(scripts/snowplow-path.py: SNOWPLOW_SRC, else SNOWPLOW_VERSION, else the pin). The gojq version is whatever that checkout's go.mod resolves to;
nothing here names it. Compiled, never run. Needs `helm`, `git` and `go`.

CONTROLS, run first: `keys_unsorted` must FAIL, a plain program, a definition followed by its body and an include of a built-in module must pass.
Usage: lint-jq-snowplow.py [--list]. Exit code = findings. LINT_JQ_SNOWPLOW_REPO=<tree> lints another tree.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--list',))
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('LINT_JQ_SNOWPLOW_REPO') or os.path.dirname(HERE)
DRIVER = os.path.join(HERE, 'snowplow-jqcompile', 'main.go')
OVERLAY_AS = 'zz_portal_jqcompile_main.go'
# The frontend, not snowplow, evaluates the `${ ... }` of a widget's row actions (`actions.navigate[].path`, `actions.rest[]...`): it reads a
# row's fields as bare names (`${ name }`), which is no jq program. Every other `${ }` is snowplow's jq (same split as lint-jq-syntax).
FRONTEND_TEMPLATES = ('spec.widgetData.actions',)
os.environ.setdefault('LINT_JQ_TIME_REPO', REPO)


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


jqtime = _load('lint_jq_time_for_snowplow', 'lint-jq-time.py')
sp = _load('snowplow_path_for_jq', 'snowplow-path.py')


class Compiler:
    def __init__(self):
        if not shutil.which('go'):
            raise SystemExit('lint-jq-snowplow: `go` is not on PATH (it builds snowplow\'s compiler driver)')
        root, self.source = sp.source()
        module = os.path.realpath(os.path.join(root, sp.MODULE))
        if not os.path.isfile(os.path.join(module, 'go.mod')):
            raise SystemExit(f'lint-jq-snowplow: {module} holds no go.mod; SNOWPLOW_SRC names the repo root')
        work = tempfile.mkdtemp(prefix='snowplow-jqcompile-')
        atexit.register(shutil.rmtree, work, True)
        overlay = os.path.join(work, 'overlay.json')
        with open(overlay, 'w', encoding='utf-8') as fh:
            json.dump({'Replace': {os.path.join(module, OVERLAY_AS): DRIVER}}, fh)
        binary = os.path.join(work, 'jqcompile')
        out = sp._run(['go', 'build', '-overlay', overlay, '-o', binary, './' + OVERLAY_AS], cwd=module, timeout=900)
        if out.returncode:
            raise SystemExit(f'lint-jq-snowplow: building the compiler against {self.source} failed:\n{out.stderr.strip()[-1500:]}')
        self._proc = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        atexit.register(self._proc.kill)

    def compile(self, program):
        """None when snowplow compiles it, else snowplow's own error text."""
        self._proc.stdin.write(json.dumps({'program': program}) + '\n')
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError('lint-jq-snowplow: the compiler process exited')
        res = json.loads(line)
        return None if res.get('ok') else res.get('error', 'unknown error')


def _short(err):
    """snowplow's error quotes the whole program before the reason: keep the start of the program and the reason, which comes last."""
    return err if len(err) <= 400 else err[:120] + ' ... ' + err[-260:]


def controls(comp):
    problems = []
    if comp.compile('{b: 1, a: 2} | keys_unsorted') is None:
        problems.append('control: keys_unsorted compiled: snowplow\'s jq has it, or this lint is not using snowplow\'s jq')
    for label, program in (('a plain program', '.a // "x"'), ('a definition and its body', 'def f: . + 1; f'),
                           ('an include of a built-in module', 'include "quantity"; 1')):
        err = comp.compile(program)
        if err is not None:
            problems.append(f'control: {label} did not compile: {err[:200]}')
    return problems


def main():
    comp = Compiler()
    bad = controls(comp)
    if bad:
        print('\n'.join(bad))
        print('FAIL: the lint\'s own controls')
        return len(bad)
    helm = os.path.join(REPO, 'helm')
    findings, total, charts = [], 0, 0
    for name in sorted(os.listdir(helm)):
        d = os.path.join(helm, name)
        if not os.path.isfile(os.path.join(d, 'Chart.yaml')):
            continue
        charts += 1
        for doc in jqtime.render(d, jqtime.EXTRA_VALUES.get(name, [])):
            ident = f'{name}: {doc.get("kind")}/{(doc.get("metadata") or {}).get("name")}'
            for where, program in jqtime.programs(doc):
                if where.startswith(FRONTEND_TEMPLATES):
                    continue
                total += 1
                err = comp.compile(program)
                if err is not None:
                    findings.append(f'{ident} {where}: {_short(err)}')
    for f in findings:
        print('FAIL:', f)
    print(f'{"FAIL" if findings else "ok"}: {total} jq programs in {charts} charts compiled by snowplow ({comp.source}), {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
