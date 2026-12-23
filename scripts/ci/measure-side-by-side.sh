#!/bin/bash
# Same findings, less wall time, no more CPU: the lint jobs that now run side by side, measured against one after another.
#   usage: nice bash scripts/ci/measure-side-by-side.sh <results-dir>      (from the repo root)
# Needs what the jobs install: helm, jq, python3 with pyyaml and jsonschema (and go + node for pinned-crds, as that job installs them).
set -u
R=${1:?results dir}; mkdir -p "$R"; R=$(cd "$R" && pwd)
RENDER="lint-dangling-refs lint-k8s-names lint-yaml11-booleans lint-duplicate-keys lint-clickhouse-reader lint-credential-gate"
APPROVE="test-blueprint-approve test-blueprint-usage test-blueprint-sandbox test-onboarding-label-keys test-onboarding-alerts-schema test-blueprint-contract test-blueprint-contract-proof"
echo "cpus: $(nproc)"
for group in RENDER APPROVE; do
  list=${!group}; echo "== $group one after another"; mkdir -p "$R/$group/serial"
  for s in $list; do
    python3 scripts/ci/cpu-time.py python3 scripts/$s.py > "$R/$group/serial/$s.out" 2> "$R/$group/serial/$s.err"; echo $? > "$R/$group/serial/$s.rc"
    echo "$s $(tail -1 "$R/$group/serial/$s.err")"
  done
  echo "== $group side by side"; args=()
  for s in $list; do args+=("$s" "python3 scripts/$s.py"); done
  python3 scripts/ci/cpu-time.py python3 scripts/ci/run-side-by-side.py "${args[@]}" > "$R/$group/side.out" 2> "$R/$group/side.err"; echo $? > "$R/$group/side.rc"
  tail -3 "$R/$group/side.out"; tail -1 "$R/$group/side.err"
  # the same findings: each group of the side-by-side log must equal the single run's output, and its exit code must match
  python3 - "$R/$group" $list <<'PY'
import re,sys,os
d=sys.argv[1]; names=sys.argv[2:]
log=open(os.path.join(d,'side.out')).read()
bad=0
for n in names:
    single=open(os.path.join(d,'serial',n+'.out')).read().rstrip('\n')
    rc=open(os.path.join(d,'serial',n+'.rc')).read().strip()
    m=re.search(r'::group::[^\n]*%s[^\n]*\(exit (\d+), \d+s\)\n(.*?)\n::endgroup::'%re.escape(n),log,re.S) or re.search(r'::group::%s \(exit (\d+), \d+s\)\n(.*?)\n::endgroup::'%re.escape(n),log,re.S)
    if not m: print('MISSING',n); bad+=1; continue
    same=(m.group(2).strip()==single.strip() or re.sub(r'\d+(\.\d+)?s','Ns',m.group(2))==re.sub(r'\d+(\.\d+)?s','Ns',single)) and m.group(1)==rc
    print(('same   ' if same else 'DIFFER ')+n); bad+=0 if same else 1
print('findings identical' if not bad else '%d differ'%bad)
PY
done
echo "== pinned-crds: serial against pool"; mkdir -p "$R/pinned"
PINNED_TRACE_WORKERS=1 python3 scripts/ci/cpu-time.py python3 scripts/lint-pinned-crds.py > "$R/pinned/serial.out" 2> "$R/pinned/serial.err"; echo "serial: $(tail -1 "$R/pinned/serial.err")"
python3 scripts/ci/cpu-time.py python3 scripts/lint-pinned-crds.py > "$R/pinned/pool.out" 2> "$R/pinned/pool.err"; echo "pool:   $(tail -1 "$R/pinned/pool.err")"
cmp -s "$R/pinned/serial.out" "$R/pinned/pool.out" && echo "pinned: same output" || { echo "pinned: DIFFER"; diff "$R/pinned/serial.out" "$R/pinned/pool.out" | head -20; }
