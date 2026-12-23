#!/usr/bin/env bash
# bench-audit-pairing — what the audit pairing (portal#1058) costs, on a table of a realistic size. NOT for the Mac and NOT for the demo cluster:
# it runs on the OVH test machine (see the ovh-test-machines skill), with clickhouse-local, as the last step after the audit pictures.
#
#   bench-audit-pairing.sh <new-tree> <old-tree> [records]     (old-tree: a checkout of the commit before the change, e.g. portal 332e17a6)
#   BEFORE=<tree> bench-audit-pairing.sh ...                    also compares, for the whole window, a rare namespace (<200 matches) and one that does not exist, the list, chips and breakdown of that tree with the new one
#
# It fabricates RECORDS (default 5,000,000) audit records over 30 days in a MergeTree table `krateo_audit` shaped as the page reads it
# (ScopeName, Timestamp DateTime64(3), TraceId, LogAttributes Map(String,String)): 0.1% of them paired (an intent and a result sharing krateo.audit.request_id),
# among them one deletion of a group with 10,000 people (one group.delete intent, 10,000 membership.leave intents, one group.delete result). Then it times, for the OLD and
# the NEW chart, the list (rows), the figures, the chips (facets) and, new only, the drawer's two reads, REPEATS times each (default 5), and prints min/median seconds
# and the NEW/OLD ratio. The agreed limit: no more than a quarter slower than before (ratio <= 1.25) for the list, the figures and the chips; the script exits 1 when one is over.
# The table has the real krateo_audit shape and index, and is merged (OPTIMIZE FINAL) before timing. RANGE (default 24h, the page's own default; 30d, 7d, 1h) is the window the reads are
# rendered for: the pairing lookups read the same window as the rows. For a trail with no paired records at all, leave out the second and third INSERT of the data.
# CLICKHOUSE_IMAGE note: use the ClickHouse version the platform ships (clickhouse-local of that version); 24.8 is what the SQL was checked on.
# It also checks correctness on the fabricated data: the NEW figure counts the deletion once, and the drawer reads 10,000 people.
set -euo pipefail
NEW=${1:?new tree}; OLD=${2:?old tree}; RECORDS=${3:-5000000}; REPEATS=${REPEATS:-5}
HERE=$(cd "$(dirname "$0")" && pwd)
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
for t in clickhouse-local bc awk; do command -v $t >/dev/null || { echo "$t is required" >&2; exit 2; }; done
[ "$(date +%N)" != N ] && [ -n "$(date +%N)" ] || { echo "GNU date (%N) is required" >&2; exit 2; }
# clickhouse-local does not keep its default database between two calls on --path: the table lives in a named one, and every call selects it.
clickhouse-local --path "$W/db" --query "CREATE DATABASE bench ENGINE = Atomic"
cat > "$W/chb" <<'WRAP'
#!/bin/bash
a=(); q=0; while [ $# -gt 0 ]; do case $1 in --query) a+=(--multiquery --query "USE bench; $2"); q=1; shift 2;; --multiquery) shift;; *) a+=("$1"); shift;; esac; done
if [ $q = 1 ]; then exec clickhouse-local "${a[@]}" </dev/null; else { echo "USE bench;"; cat; } | clickhouse-local "${a[@]}" --multiquery; fi
WRAP
chmod +x "$W/chb"
CH="$W/chb --path $W/db"

echo "== rendering the SQL (new, old)"
python3 "$HERE/bench-audit-pairing-sql.py" "$NEW" "$W/new" >/dev/null
python3 "$HERE/bench-audit-pairing-sql.py" "$OLD" "$W/old" >/dev/null

echo "== fabricating $RECORDS records over 30 days"
$CH --multiquery <<SQL
-- the shape of the real table (observability's tests/fixtures/krateo_audit.sql): partitioned by day, sorted by time then service, with the text index on the map's keys
CREATE TABLE krateo_audit (Timestamp DateTime64(9) CODEC(Delta(8), ZSTD(1)), TraceId String CODEC(ZSTD(1)), ServiceName LowCardinality(String), ScopeName String CODEC(ZSTD(1)), LogAttributes Map(LowCardinality(String), String) CODEC(ZSTD(1)), INDEX idx_log_attr_key mapKeys(LogAttributes) TYPE text(tokenizer = 'array') GRANULARITY 100000000)
ENGINE = MergeTree PARTITION BY toDate(Timestamp) ORDER BY (toStartOfFiveMinutes(Timestamp), ServiceName, Timestamp);
-- plain records: the page's population, mostly snowplow calls and some identity-lifecycle writes, 20 namespaces, 50 users
INSERT INTO krateo_audit (ScopeName, Timestamp, TraceId, LogAttributes)
SELECT if(number % 10 = 0, 'github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/snowplow/audit') AS s,
       now64(3) - toIntervalMillisecond(rand64() % (30 * 86400 * 1000)) AS t,
       if(number % 3 = 0, hex(rand64()), '') AS tr,
       map('user.name', concat('user-', toString(number % 50)), 'k8s.namespace.name', concat('ns-', toString(number % 20)),
           'krateo.action', if(number % 10 = 0, 'membership.join', 'call'), 'http.request.method', ['GET','POST','PATCH','DELETE'][1 + number % 4],
           'krateo.audit.outcome', ['success','success','success','failure','denied'][1 + number % 5],
           'krateo.audit.object_ref.resource', ['compositions','secrets','pods','widgets'][1 + number % 4], 'krateo.audit.object_ref.name', concat('obj-', toString(number % 5000)))
FROM numbers($RECORDS);
-- a RARE namespace: 150 records spread over the 30 days (fewer than the page's 200; the filter cases below read it, and 'ns-none' which does not exist)
INSERT INTO krateo_audit (ScopeName, Timestamp, TraceId, LogAttributes)
SELECT 'github.com/krateo-platformops/snowplow/audit', now64(3) - toIntervalSecond(number * 17000), '',
       map('user.name', concat('user-', toString(number % 50)), 'k8s.namespace.name', 'ns-rare', 'krateo.action', 'call', 'http.request.method', 'GET',
           'krateo.audit.outcome', 'success', 'krateo.audit.object_ref.resource', 'pods', 'krateo.audit.object_ref.name', concat('rare-', toString(number)))
FROM numbers(150);
-- the paired ones: 0.1% of the records, an intent and a result per change, one id each; the results are 90% success, 5% failure, 5% unknown
INSERT INTO krateo_audit (ScopeName, Timestamp, TraceId, LogAttributes)
SELECT 'github.com/krateo-platformops/identity-lifecycle/audit', t + toIntervalMillisecond(p * 1000), '',
       map('user.name', 'admin', 'k8s.namespace.name', '', 'krateo.action', 'group.create', 'krateo.audit.object_ref.kind', 'Group', 'krateo.audit.object_ref.name', concat('team-', toString(n)),
           'krateo.audit.request_id', concat('bench-', toString(n)), 'krateo.audit.record_phase', ph, 'krateo.audit.outcome', if(ph = 'intent', '', ['success','success','success','success','success','success','success','success','success','failure','unknown'][1 + n % 11]))
FROM (SELECT number AS n, now64(3) - toIntervalMillisecond(rand64() % (30 * 86400 * 1000)) AS t FROM numbers(intDiv($RECORDS, 1000))) ARRAY JOIN ['intent', 'result'] AS ph, [0, 1] AS p WHERE (ph = 'intent') = (p = 0);
-- one deletion of a group with 10,000 people
INSERT INTO krateo_audit (ScopeName, Timestamp, TraceId, LogAttributes)
SELECT 'github.com/krateo-platformops/identity-lifecycle/audit', now64(3) - toIntervalHour(2) + toIntervalMillisecond(number), '',
       map('user.name', 'admin', 'k8s.namespace.name', '', 'krateo.action', if(number = 0, 'group.delete', 'membership.leave'), 'krateo.audit.object_ref.kind', if(number = 0, 'Group', 'KeycloakUserGroupMembership'),
           'krateo.audit.object_ref.name', 'big-group', 'krateo.audit.request_id', 'bench-del-1', 'krateo.audit.record_phase', 'intent',
           'krateo.audit.affected_user.name', if(number = 0, '', concat('person-', toString(number))), 'krateo.audit.affected_user.uid', if(number = 0, '', concat('uid-', toString(number))),
           'krateo.audit.membership.group', if(number = 0, '', '/org/big-group'))
FROM numbers(10001);
INSERT INTO krateo_audit (ScopeName, Timestamp, TraceId, LogAttributes) VALUES ('github.com/krateo-platformops/identity-lifecycle/audit', now64(3) - toIntervalHour(2) + toIntervalSecond(30), '',
  map('user.name', 'admin', 'k8s.namespace.name', '', 'krateo.action', 'group.delete', 'krateo.audit.object_ref.kind', 'Group', 'krateo.audit.object_ref.name', 'big-group',
      'krateo.audit.request_id', 'bench-del-1', 'krateo.audit.record_phase', 'result', 'krateo.audit.outcome', 'success'));
OPTIMIZE TABLE krateo_audit FINAL;
SELECT count() AS records, uniqExact(LogAttributes['krateo.audit.request_id']) - 1 AS change_ids FROM krateo_audit;
SQL

# The list and the figures also read otel_traces (is a record's trace kept): half the traces of the records are.
$CH --query "CREATE TABLE otel_traces (Timestamp DateTime64(9), TraceId String) ENGINE = MergeTree ORDER BY (Timestamp, TraceId); INSERT INTO otel_traces SELECT Timestamp, TraceId FROM krateo_audit WHERE TraceId != '' AND cityHash64(TraceId) % 2 = 0"

timeit() {   # timeit <sql file> [param_rid]  -> prints seconds of the median of REPEATS
  local f=$1 prm=${2:-} ts=()
  for _ in $(seq "$REPEATS"); do
    local a b; a=$(date +%s.%N)
    $CH ${prm:+--param_rid="$prm"} --query "$(cat "$f") FORMAT Null" >/dev/null 2>"$W/err" || { cat "$W/err" >&2; return 1; }
    b=$(date +%s.%N); ts+=("$(echo "$b - $a" | bc -l)")
  done
  printf '%s\n' "${ts[@]}" | sort -n | awk '{a[NR]=$1} END {printf "%.3f %.3f", a[1], a[int((NR+1)/2)]}'
}
status=0
printf '\n%-12s %18s %18s %8s\n' read "old min/med (s)" "new min/med (s)" ratio
for q in list summary facets trend breakdown; do
  o=$(timeit "$W/old/$q.sql"); n=$(timeit "$W/new/$q.sql")
  r=$(echo "${n##* } / ${o##* }" | bc -l)
  printf '%-12s %18s %18s %8.2f\n' "$q" "$o" "$n" "$r"
  if [[ $q =~ ^(list|summary|facets)$ ]] && (( $(echo "$r > 1.25" | bc -l) )); then echo "  OVER THE AGREED LIMIT (1.25): $q" >&2; status=1; fi
done
for q in moments people; do printf '%-12s %18s %18s\n' "$q" "-" "$(timeit "$W/new/$q.sql" bench-del-1)"; done
if [[ -f "$W/new/unknown.sql" ]]; then printf '%-12s %18s %18s\n' unknown "-" "$(timeit "$W/new/unknown.sql")"; fi

echo; echo "== correctness on the fabricated data"
count() { $CH --query "SELECT count() FROM ($(cat "$1" | sed 's/ LIMIT 200$//' | sed 's/^SELECT \*, count() OVER () AS matched FROM/SELECT * FROM/')) FORMAT TSV" 2>&1 | tail -1; }
echo "new summary total (the 10,000-person deletion is ONE record in it):"; $CH --query "$(cat "$W/new/summary.sql") FORMAT Vertical" | head -3
echo "old summary total (every record counted):"; $CH --query "$(cat "$W/old/summary.sql") FORMAT Vertical" | head -3
echo "people read for bench-del-1 (want 10000):"; $CH --param_rid=bench-del-1 --query "SELECT count() FROM ($(cat "$W/new/people.sql"))"
# BEFORE=<tree>: the list as it was (a checkout of the commit before the page-first change) against the list as it is: the SAME rows, in the same order, with the same
# `matched`, over the same data, for the window RANGE; plus a repeated delivery (the same id, phase, action and person twice) which must still count once.
if [ -n "${BEFORE:-}" ]; then
  echo; echo "== the list before and after the page-first change (RANGE=${RANGE:-24h}): same rows, same order, same number"
  python3 "$HERE/bench-audit-pairing-sql.py" "$BEFORE" "$W/before" >/dev/null
  $CH --query "INSERT INTO krateo_audit SELECT * FROM krateo_audit WHERE LogAttributes['krateo.audit.request_id'] = 'bench-del-1' AND LogAttributes['krateo.audit.record_phase'] = 'result'"
  same=0
  # One case = the lists, the chips and the breakdown of the before tree and the new tree for the same view (NS: the namespace filter, empty for none), compared and timed.
  # Cases: the whole window (more than 200 matches), a RARE namespace (150 records: fewer than 200, T is the oldest of them) and one that does not exist (nothing: the list must
  # be EMPTY, not everything and not the 1970 of a minimum over nothing).
  compare_case() {
    local label=$1 ns=$2
    echo; echo "-- case: $label"
    NS=$ns python3 "$HERE/bench-audit-pairing-sql.py" "$BEFORE" "$W/before" >/dev/null
    NS=$ns python3 "$HERE/bench-audit-pairing-sql.py" "$NEW" "$W/new" >/dev/null
    for t in before new; do
      $CH --query "$(cat "$W/$t/list.sql") FORMAT TSV" > "$W/$t.rows" 2>"$W/err" || { cat "$W/err" >&2; exit 1; }
      wc -l < "$W/$t.rows" | tr -d ' ' | sed "s/^/  $t rows: /"
      cut -f1 "$W/$t.rows" > "$W/$t.order"; sort "$W/$t.rows" > "$W/$t.sorted"
    done
    # rows with the same millisecond may swap places (the order inside a tie was never defined): the order is compared on the time column, the rows as sets
    cmp -s "$W/before.order" "$W/new.order" && echo "  same order (time column): yes" || { echo "  same order (time column): NO" >&2; same=1; }
    cmp -s "$W/before.sorted" "$W/new.sorted" && echo "  same rows and same matched: yes" || { echo "  same rows and same matched: NO" >&2; diff "$W/before.sorted" "$W/new.sorted" | head -10 >&2; same=1; }
    # The chips and the breakdown: three SELECTs joined by UNION ALL before, ONE read with GROUPING SETS now: the same (dimension, value, count) rows, each dimension's 12 largest.
    # (test-audit-page.py only checks the TEXT of these queries and the shape of the answer; this is where the equality is proven, on the real ClickHouse.)
    for q in facets breakdown; do
      for t in before new; do
        $CH --query "$(cat "$W/$t/$q.sql") FORMAT TSV" 2>"$W/err" | sort > "$W/$t.$q" || { cat "$W/err" >&2; exit 1; }
      done
      wc -l < "$W/new.$q" | tr -d ' ' | sed "s/^/  $q rows: /"
      cmp -s "$W/before.$q" "$W/new.$q" && echo "  $q: same (dimension, value, count) rows: yes" || { echo "  $q: same rows: NO" >&2; diff "$W/before.$q" "$W/new.$q" | head -10 >&2; same=1; }
    done
    printf '\n%-12s %18s %18s %8s\n' "read" "before min/med (s)" "new min/med (s)" ratio
    for q in list facets breakdown; do
      o=$(timeit "$W/before/$q.sql"); n=$(timeit "$W/new/$q.sql")
      printf '%-12s %18s %18s %8.2f\n' "$q" "$o" "$n" "$(echo "${n##* } / ${o##* }" | bc -l)"
    done

    if [ "$ns" = ns-none ]; then
      [ "$(wc -l < "$W/new.rows" | tr -d ' ')" = 0 ] && echo "  no match: the list is empty: yes" || { echo "  no match: the list is empty: NO" >&2; same=1; }
    fi
  }
  compare_case "the window, no filter (more than 200 matches)" ""
  compare_case "a rare namespace (150 records, fewer than 200)" ns-rare
  compare_case "a namespace that does not exist (no match)" ns-none
  [ $same = 0 ] || status=1
fi
exit $status
