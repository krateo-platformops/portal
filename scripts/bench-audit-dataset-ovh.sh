#!/bin/bash
# bench-audit-dataset-ovh.sh: the audit page's reads on observability's data set, for ONE run on a throwaway machine (never on a laptop).
#   data in:  the data set scripts (table.sql, generate.sql) in $DATASET, and the decoded queries of each tree in $QUERIES/<name>/*.sql
#             (written by scripts/bench-audit-pairing-sql.py <tree> <outdir>, once per tree and per RANGE=24h|30d)
#   table out: one line per tree and query: bytes read (MB), rows read (million), seconds (median of 5 runs), peak memory (MB)
# Needs docker. Starts ONE ClickHouse container, loads the data once, removes the container at the end.
# Usage: DATASET=./audit-dataset QUERIES=./queries ./bench-audit-dataset-ovh.sh > result.tsv
set -euo pipefail
DATASET=${DATASET:?}; QUERIES=${QUERIES:?}
IMAGE=${CH_IMAGE:-clickhouse/clickhouse-server:26.10.3.7}
NAME=audit-bench-$$
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
ch() { docker exec -i "$NAME" clickhouse-client "$@"; }
docker run -d --name "$NAME" "$IMAGE" >/dev/null
for _ in $(seq 60); do ch -q 'SELECT 1' >/dev/null 2>&1 && break; sleep 2; done
ch --multiquery < "$DATASET/table.sql"
ch --multiquery < "$DATASET/generate.sql"
# The list asks which records have a trace. The data set has no traces, so an empty table answers that.
ch -q 'CREATE TABLE IF NOT EXISTS otel_traces (Timestamp DateTime64(9), TraceId String) ENGINE = MergeTree ORDER BY (TraceId, Timestamp)'
echo "# records: $(ch -q 'SELECT count() FROM krateo_audit')" >&2
RID=$(ch -q "SELECT LogAttributes['krateo.audit.request_id'] FROM krateo_audit WHERE LogAttributes['krateo.audit.group.member_count'] = '10000' LIMIT 1")
for dir in "$QUERIES"/*/; do
  tree=$(basename "$dir")
  for f in list facets summary trend breakdown moments people; do
    [ -f "$dir/$f.sql" ] || continue
    for r in 1 2 3 4 5 6; do   # the first run warms the cache and is dropped below
      ch --log_comment "bench|$tree|$f" --param_rid="$RID" --format Null -q "$(cat "$dir/$f.sql")" >/dev/null
    done
  done
done
ch -q "SYSTEM FLUSH LOGS"
printf 'tree\tquery\tread_MB\tread_Mrows\tseconds_median\tpeak_MB\n'
ch --format TSV -q "
SELECT splitByChar('|', log_comment)[2] AS tree, splitByChar('|', log_comment)[3] AS q,
       round(max(read_bytes)/1048576), round(max(read_rows)/1e6, 2), round(median(query_duration_ms)/1000, 2), round(max(memory_usage)/1048576)
FROM (SELECT *, row_number() OVER (PARTITION BY log_comment ORDER BY event_time_microseconds) AS n FROM system.query_log
      WHERE type = 'QueryFinish' AND log_comment LIKE 'bench|%') WHERE n > 1
GROUP BY log_comment ORDER BY tree, q"
